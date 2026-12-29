"""Clause-aware, token-budgeted chunks with category routing."""
import re
from dataclasses import dataclass

from app.services.domain_schema import CATEGORIES
from app.services.source_index import SourceIndex, Unit

_ROUTES = {
    "agreement_metadata": r"between|effective|expir|term of|ratif|dated",
    "bargaining_unit": r"bargaining unit|recogni[sz]|bargaining agent",
    "job_classifications": r"classification|job title|position|grade",
    "wages": r"wage|salar|rate of pay|hourly rate|pay schedule",
    "wage_adjustments": r"increase|adjustment|retroactiv",
    "benefits": r"benefit|insurance|dental|drug|vision|health care|eyeglass|physio|disability",
    "pension_and_retirement": r"pension|retire|omers",
    "leave_entitlements": r"leave|sick|bereavement|parental|pregnancy|jury|holiday",
    "vacation_entitlements": r"vacation",
    "premiums_and_allowances": r"premium|allowance|shift|standby|boot|clothing|mileage|tool",
    "working_conditions": r"hours of work|work ?week|schedul|rest period|meal",
    "overtime": r"overtime|call[- ]?(?:in|out|back)|standby|double time",
    "seniority_and_promotion": r"seniority|promot|vacanc|posting",
    "job_security": r"lay[- ]?off|recall|contracting|redeploy|severance|job security",
    "staffing_and_workload": r"staffing|workload|minimum (?:number|complement)|full[- ]time employees",
    "grievance_and_arbitration": r"grievance|arbitrat|disciplin",
    "health_and_safety": r"health and safety|safety|wsib|workplace injur",
    "union_rights": r"union dues|steward|union representat|union business|union leave|deduction",
    "management_rights": r"management rights|rights of management|management functions",
    "training_and_development": r"training|tuition|apprentic|course|development",
    "supplemental_agreements": r"letter of|memorandum of",
}


@dataclass
class Chunk:
    primary: list[Unit]
    context: list[Unit]
    categories: tuple[str, ...]

    def render(self) -> str:
        lines = ["CONTEXT"] + [f"[{u.sid}] {u.text}" for u in self.context] if self.context else []
        return "\n".join(lines + ["CONTENT"] + [f"[{u.sid}] {u.text}" for u in self.primary])

    @property
    def unit_ids(self) -> set[str]:
        return {u.sid for u in self.primary + self.context}


def estimate_tokens(units: list[Unit]) -> int:
    return sum(len(u.text) + len(u.sid) + 4 for u in units) // 4


def _route(units: list[Unit]) -> tuple[str, ...]:
    text = " ".join(u.text for u in units).casefold()
    return tuple(c for c in CATEGORIES
                 if c == "other_provisions" or (c in _ROUTES and re.search(_ROUTES[c], text)))


def make_chunk(index: SourceIndex, primary: list[Unit]) -> Chunk:
    """Add the article heading, clause opening and table header rows as minimal context."""
    included = {u.sid for u in primary}
    context: dict[str, Unit] = {}
    first = primary[0]
    position = index.order[first.sid]
    clause = index.clause_by_id.get(first.clause_id, {})
    heading = next((u for u in reversed(index.units[:position])
                    if u.clause_id and index.clause_by_id[u.clause_id]["kind"] in
                    ("article_heading", "supplement")), None)
    opening = next((u for u in index.units if u.clause_id == clause.get("clause_id")), None)
    tables = {u.table_id for u in primary if u.table_id}
    headers = [u for u in index.units if u.table_id in tables and u.row == 1]
    for unit in [heading, opening, *headers]:
        if unit and unit.sid not in included:
            context[unit.sid] = unit
    ordered = sorted(context.values(), key=lambda u: index.order[u.sid])
    return Chunk(primary, ordered, _route(ordered + primary))


def segment(index: SourceIndex, target_tokens: int,
            skip_tables: set[str] | frozenset[str] = frozenset()) -> list[Chunk]:
    """Pack whole clauses together. Only a clause larger than the budget is split, between units."""
    groups: list[list[Unit]] = []
    for unit in index.units:
        if unit.is_toc or unit.table_id in skip_tables:
            continue
        if groups and groups[-1][-1].clause_id == unit.clause_id:
            groups[-1].append(unit)
        else:
            groups.append([unit])
    # A heading travels with the clause that follows it.
    for position in range(len(groups) - 2, -1, -1):
        clause = index.clause_by_id[groups[position][0].clause_id]
        if clause["kind"] in ("article_heading", "supplement") and len(groups[position]) == 1:
            groups[position] += groups.pop(position + 1)
    chunks: list[list[Unit]] = []
    current: list[Unit] = []
    for group in groups:
        pieces = [group]
        if estimate_tokens(group) > target_tokens:
            pieces = [[]]
            for unit in group:
                if pieces[-1] and estimate_tokens(pieces[-1] + [unit]) > target_tokens:
                    pieces.append([])
                pieces[-1].append(unit)
        for piece in pieces:
            if current and estimate_tokens(current + piece) > target_tokens:
                chunks.append(current)
                current = []
            current = current + piece
    if current:
        chunks.append(current)
    return [make_chunk(index, units) for units in chunks]


def split_chunk(index: SourceIndex, chunk: Chunk) -> list[Chunk]:
    """Halve a chunk whose response was truncated."""
    middle = len(chunk.primary) // 2
    return [make_chunk(index, chunk.primary[:middle]), make_chunk(index, chunk.primary[middle:])] if middle else []
