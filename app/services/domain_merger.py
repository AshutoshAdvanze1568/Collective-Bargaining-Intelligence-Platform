"""Consolidate records without overwriting values or merging different groups or periods."""
import json
from dataclasses import dataclass, field
from typing import Any

from app.services.domain_schema import ARRAY_CATEGORIES
from app.services.domain_validator import set_status
from app.services.source_index import SourceIndex
from app.services.text_values import normalize

_PROVENANCE = {"source", "source_clause", "source_page", "source_pages", "source_evidence", "extraction_method",
               "validation_issues", "record_validation_status", "approved_for_benchmarking",
               "classification_id", "source_references", "rate_text", "currency"}
_JOB_KEYS = ("job_title", "job_code", "pay_grade", "job_group", "employment_type")


@dataclass
class Merged:
    records: dict[str, list[dict]]
    metadata: dict
    bargaining_unit: dict
    conflicts: list[dict] = field(default_factory=list)


def _key(*values) -> str:
    return json.dumps([normalize(v) if isinstance(v, str) else v for v in values], sort_keys=True, default=str)


def _combine(target: dict, other: dict) -> None:
    known = {e["source_id"] for e in target["source_evidence"]}
    target["source_evidence"] += [e for e in other["source_evidence"] if e["source_id"] not in known]
    target["source_pages"] = sorted(set(target["source_pages"]) | set(other["source_pages"]))
    target["source_page"] = target["source_pages"][0]
    if "source_references" in target and other["source"] not in target["source_references"]:
        target["source_references"].append(other["source"])


def _flag(record: dict, issue: str) -> None:
    if issue not in record["validation_issues"]:
        record["validation_issues"].append(issue)
    set_status(record)


def _deduplicate(rows: list[dict], category: str) -> list[dict]:
    """Identical data citing overlapping text is one record. Repeated provisions elsewhere stay."""
    kept: dict[str, list[dict]] = {}
    for record in rows:
        if category == "wages":
            fields: list = [record.get(k) for k in ("job_title", "pay_grade", "pay_step", "effective_date",
                                              "rate_unit", "rate")]
        else:
            fields = sorted((k, v) for k, v in record.items() if k not in _PROVENANCE)
        group = kept.setdefault(_key(*fields), [])
        ids = {e["source_id"] for e in record["source_evidence"]}
        twin = next((k for k in group if ids & {e["source_id"] for e in k["source_evidence"]}), None)
        if twin is None:
            group.append(record)
            continue
        # A clean extraction of the same fact outranks a flagged one (e.g. parser over model).
        if not record["validation_issues"] and twin["validation_issues"]:
            _combine(record, twin)
            group[group.index(twin)] = record
        else:
            _combine(twin, record)
    return [r for group in kept.values() for r in group]


def _merge_scalar(rows: list[dict], category: str, conflicts: list[dict]) -> tuple[dict, dict]:
    values: dict[str, dict[str, list]] = {}
    for record in rows:
        for name, value in record.items():
            if name not in _PROVENANCE - {"currency"}:
                values.setdefault(name, {}).setdefault(
                    _key(value.removeprefix("The ").removeprefix("THE ") if isinstance(value, str) else value),
                    []).append((value, record))
    merged: dict[str, Any] = {}
    sources: dict[str, list] = {}
    for name, variants in values.items():
        entries = [entry for group in variants.values() for entry in group]
        sources[name] = [e for _, record in entries for e in record["source_evidence"]]
        approved = all(record["approved_for_benchmarking"] for _, record in entries)
        if name in ("inclusions", "exclusions"):
            merged[name] = list(dict.fromkeys(item for value, _ in entries for item in value))
        elif len(variants) == 1:
            merged[name] = entries[0][0]
        elif category == "bargaining_unit" and name == "description":
            merged[name] = "\n".join(dict.fromkeys(value for value, _ in entries))
        else:
            merged[name] = None
            conflicts.append({"category": category, "field": name, "values": [g[0][0] for g in variants.values()],
                              "sources": sources[name]})
        if not approved:
            merged.setdefault("fields_requiring_review", []).append(name)
    merged["field_sources"] = sources
    return merged, sources


def _link_jobs(records: dict[str, list[dict]]) -> None:
    jobs: dict[str, dict] = {}
    listed = records["job_classifications"]
    # Wage rows also establish classifications, with the same evidence and status.
    derived = [{**{k: w[k] for k in _JOB_KEYS if w.get(k)},
                **{k: w[k] for k in _PROVENANCE - {"rate_text", "currency", "classification_id",
                                                   "source_references"} if k in w}}
               for w in records["wages"]]
    for job in listed + [dict(j, source_evidence=list(j["source_evidence"]),
                              validation_issues=[i for i in j["validation_issues"] if "Wage" not in i])
                         for j in derived]:
        set_status(job)
        identity = _key(*(job.get(k) or "" for k in _JOB_KEYS))
        if identity in jobs:
            _combine(jobs[identity], job)
            continue
        job.update(classification_id=f"JOB-{len(jobs) + 1:03d}", source_references=[job["source"]])
        jobs[identity] = job
    records["job_classifications"] = list(jobs.values())
    for wage in records["wages"]:
        matches = [j for j in jobs.values() if _key(j["job_title"]) == _key(wage["job_title"]) and
                   all(not wage.get(k) or _key(wage[k]) == _key(j.get(k) or "") for k in _JOB_KEYS[1:])]
        wage["classification_id"] = matches[0]["classification_id"] if len(matches) == 1 else None
        if len(matches) != 1:
            _flag(wage, "Job classification is ambiguous; no ID guessed")


def merge(index: SourceIndex, accepted: list[tuple[str, dict]]) -> Merged:
    records: dict[str, list[dict]] = {name: [] for name in ARRAY_CATEGORIES}
    scalar: dict[str, list[dict]] = {"agreement_metadata": [], "bargaining_unit": []}
    conflicts: list[dict] = []
    for category, record in sorted(accepted, key=lambda item: index.order[item[1]["source_evidence"][0]["source_id"]]):
        if category == "agreement_metadata":
            clause = index.clause_by_id.get(index.by_id[record["source_evidence"][0]["source_id"]].clause_id, {})
            if clause.get("in_supplement"):
                continue  # A letter's own dates and parties are not the agreement's.
        target = scalar[category] if category in scalar else records[category]
        target.append(record)
    records = {name: _deduplicate(rows, name) for name, rows in records.items()}
    wage_groups: dict[str, list[dict]] = {}
    for wage in records["wages"]:
        wage_groups.setdefault(_key(*(wage.get(k) for k in ("job_title", "pay_grade", "pay_step",
                                                             "effective_date", "rate_unit"))), []).append(wage)
    for group in wage_groups.values():
        if len({w["rate"] for w in group}) > 1:
            conflicts.append({"category": "wages", "field": "rate", "values": [w["rate"] for w in group],
                              "sources": [e for w in group for e in w["source_evidence"]]})
            for wage in group:
                _flag(wage, "Conflicting rates for the same classification, step and date")
    _link_jobs(records)
    metadata, _ = _merge_scalar(scalar["agreement_metadata"], "agreement_metadata", conflicts)
    unit, _ = _merge_scalar(scalar["bargaining_unit"], "bargaining_unit", conflicts)
    return Merged(records, metadata, unit, conflicts)
