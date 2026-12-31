"""Convert Level 3 V1.1 records to canonical V2.0 without re-extraction.

Requires jsonschema and schemas/collective_bargaining_schema_v2.json.
The API keeps V1.1 in memory only and persists the validated V2.0 result.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


WORKPLACE_CATEGORIES = (
    "working_conditions", "hours_of_work", "staffing_and_workload",
    "seniority_and_promotion", "job_security", "grievance_and_arbitration",
    "health_and_safety", "union_rights", "management_rights",
    "training_and_development", "probation", "discipline",
    "contract_duration", "other_provisions",
)
RECORD_TYPES = {
    "job_classifications": ("classification", "JOB"),
    "wages": ("wage", "WAGE"),
    "wage_adjustments": ("adjustment", "ADJ"),
    "benefits": ("benefit", "BEN"),
    "pension_and_retirement": ("pension", "PEN"),
    "leave_entitlements": ("leave", "LEV"),
    "vacation_entitlements": ("vacation", "VAC"),
    "premiums_and_allowances": ("premium", "PREM"),
    "overtime": ("overtime", "OT"),
    "workplace_provisions": ("workplace", "WRK"),
    "supplemental_agreements": ("supplement", "SUP"),
}


def first(*values):
    """First non-null value; preserve zero and False."""
    return next((v for v in values if v is not None), None)


def text(value):
    if isinstance(value, list):
        return "; ".join(str(v) for v in value if v is not None) or None
    return value if isinstance(value, str) else None


def unique(values):
    return list(dict.fromkeys(values))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


class DomainAssembler:
    SCHEMA_VERSION = "2.0"

    def __init__(self, schema_path: str | Path | None = None):
        if schema_path is None:
            schema_path = (Path(__file__).resolve().parents[2] / "schemas" /
                           "collective_bargaining_schema_v2.json")
        self.schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(self.schema)
        self.validator = Draft202012Validator(self.schema, format_checker=FormatChecker())

    def assemble(self, extracted: dict[str, Any], *,
                 document_context: dict[str, Any] | None = None) -> dict[str, Any]:
        if extracted.get("schema_version") == "2.0":
            result = deepcopy(extracted)
            self.validate(result)
            return result
        if extracted.get("schema_version", "1.1") != "1.1":
            raise ValueError("Unsupported input schema version")
        return _Assembly(self.schema, deepcopy(extracted), document_context or {}).run(self)

    def validate(self, result: dict[str, Any]) -> None:
        self.validator.validate(result)
        # JSON Schema does not enforce references across collections.
        for key, field in (("sources", "source_id"), ("job_classifications", "classification_id"),
                           ("contractual_clauses", "clause_id"), ("source_tables", "table_id")):
            ids = [r[field] for r in result[key]]
            if len(ids) != len(set(ids)):
                raise ValueError(f"Duplicate identifiers in {key}")
        source_ids = {r["source_id"] for r in result["sources"]}
        jobs = {r["classification_id"] for r in result["job_classifications"]}
        clauses = {r["clause_id"] for r in result["contractual_clauses"]}
        tables = {r["table_id"] for r in result["source_tables"]}
        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == "source_refs" and not set(v) <= source_ids:
                        raise ValueError("Unresolved source reference")
                    if k == "field_sources":
                        if any(not set(refs) <= source_ids for refs in v.values()):
                            raise ValueError("Unresolved field source reference")
                    if k == "classification_ids" and not set(v) <= jobs:
                        raise ValueError("Unresolved scope classification reference")
                    if k in ("parent_clause_id", "clause_id") and v is not None and v not in clauses:
                        raise ValueError("Unresolved clause reference")
                    if k == "table_ids" and not set(v) <= tables:
                        raise ValueError("Unresolved table reference")
                    if k == "table_id" and v is not None and v not in tables:
                        raise ValueError("Unresolved table reference")
                    if k == "replaced_by_classification_id" and v is not None and v not in jobs:
                        raise ValueError("Unresolved replacement classification reference")
                    walk(v)
            elif isinstance(node, list):
                for item in node:
                    walk(item)
        # The internal diagnostic report is not a canonical business record.
        # Its rejected candidates/conflicts may reference original source IDs.
        # Validate all other canonical references exactly as before.
        for key, value in result.items():
            if key == "quality_validation":
                walk({k: v for k, v in value.items() if k != "extraction_diagnostics"})
            else:
                walk({key: value})
        for wage in result["wages"]:
            if wage["classification_id"] not in jobs:
                if wage["classification_id"] != "" or wage["verification_status"] != "needs_review":
                    raise ValueError("Unresolved wage classification reference")
        record_ids = [r["record_id"] for k in RECORD_TYPES if k != "job_classifications" for r in result[k]]
        if len(record_ids) != len(set(record_ids)):
            raise ValueError("Duplicate business record identifiers")


class _Assembly:
    """Per-document state. No shared mutable registry between API requests."""
    def __init__(self, schema, data, context):
        self.schema = schema
        self.defs = schema["$defs"]
        self.data = data
        self.context = context
        self.meta = data.get("agreement_metadata") or {}
        self.registry = {}
        self.issues = []
        self.jobs = {r.get("classification_id") for r in data.get("job_classifications", []) if r.get("classification_id")}
        self.clauses = {r.get("clause_id") for r in data.get("contractual_clauses", []) if r.get("clause_id")}
        self.tables = {r.get("table_id"): r for r in data.get("source_tables", []) if r.get("table_id")}
        self.table_by_location = {(r.get("page_number"), r.get("block_index")): k for k, r in self.tables.items()}
        self.namespace = self.meta.get("agreement_id")
        if not self.namespace:
            raise ValueError("agreement_metadata.agreement_id is required")

    def issue(self, reason, record_id=None, field=None, refs=None):
        item = {"record_id": record_id, "field": field, "reason": str(reason), "source_refs": refs or []}
        if item not in self.issues:
            self.issues.append(item)

    def project(self, spec, data):
        """Project records and nested values into the canonical schema."""
        output = {}
        for name, rule in spec["properties"].items():
            value = data.get(name)
            if value is None:
                if rule.get("type") == "array":
                    value = []
                elif rule.get("type") == "object":
                    value = {}
                elif "enum" in rule and None not in rule["enum"] and "unknown" in rule["enum"]:
                    value = "unknown"
            if rule.get("type") == ["string", "null"] and isinstance(value, list):
                value = text(value)
            if isinstance(value, list):
                reference = rule.get("items", {}).get("$ref")
                if reference and reference.startswith("#/$defs/"):
                    nested_spec = self.defs.get(reference.rsplit("/", 1)[-1])
                    if nested_spec and "properties" in nested_spec:
                        value = [self.project(nested_spec, item) if isinstance(item, dict) else item
                                 for item in value]
            output[name] = value
        return output


    def register(self, evidence, parent=None):
        parent = parent or {}
        cell_ref = evidence.get("cell")
        if isinstance(cell_ref, dict) and not evidence.get("quote"):
            table = self.tables.get(cell_ref.get("table_id") or evidence.get("table_id"))
            if table and isinstance(table.get("page_number"), int):
                evidence = {**evidence, "page_number": table["page_number"],
                            "page_start": table["page_number"], "page_end": table["page_number"],
                            "block_index": table.get("block_index"),
                            "clause_id": table.get("clause_id")}
        p = first(evidence.get("page_number"), evidence.get("page_start"), parent.get("page_start"))
        if not isinstance(p, int) or isinstance(p, bool) or p < 1:
            return None
        end = first(evidence.get("page_end"), p)
        if not isinstance(end, int) or end < p:
            end = p
        block = evidence.get("source_id")
        match = re.match(r"^(P\d+-B\d+)", block or "")
        blocks = [match.group(1)] if match else []
        if not blocks and isinstance(evidence.get("block_index"), int):
            blocks = [f"P{p:03d}-B{evidence['block_index']:03d}"]
        clause = first(evidence.get("clause_id"), parent.get("clause_id"))
        table = evidence.get("table_id") or self.table_by_location.get((p, evidence.get("block_index")))
        cell = evidence.get("cell")
        if isinstance(cell, dict):
            table = cell.get("table_id") or table
            if all(isinstance(cell.get(k), int) and cell[k] >= 0 for k in ("row", "column")) and table in self.tables:
                cell = {k: cell[k] for k in ("row", "column")}
            else:
                cell = None
        else:
            cell = None
        entry = {"clause_id": clause if clause in self.clauses else None,
                 "page_start": p, "page_end": end, "block_ids": blocks,
                 "table_id": table if table in self.tables else None, "cell": cell,
                 "quote": evidence.get("quote") if isinstance(evidence.get("quote"), str) else None}
        sid = "SRC-" + digest([self.namespace, entry])[:24]
        self.registry[sid] = {"source_id": sid, **entry}
        return sid

    def refs(self, record):
        """Register row quotations and every preserved source location."""
        parent = record.get("source") or {}
        refs = [self.register(e, parent) for e in record.get("source_evidence") or []
                if isinstance(e, dict)]
        locations = [parent] if parent else []
        locations.extend(record.get("source_references") or [])
        if not locations and not any(refs):
            locations = [{"page_start": record.get("source_page")}]
        for location in locations:
            if not isinstance(location, dict):
                continue
            if location.get("cell"):
                refs.append(self.register(location))
            elif location.get("table_ids"):
                for table_id in location["table_ids"]:
                    refs.append(self.register({**location, "table_id": table_id}))
            elif location:
                refs.append(self.register(location))
        return unique(r for r in refs if r)


    def field_refs(self, record):
        return {k: unique(s for e in entries if isinstance(e, dict) if (s := self.register(e)))
                for k, entries in (record.get("field_sources") or {}).items() if isinstance(entries, list)}

    def scope(self, r, classification=None):
        scope = r.get("scope") or {}
        return {"classification_ids": unique(v for v in (scope.get("classification_ids") or ([classification] if classification else [])) if v in self.jobs),
                "job_groups": scope.get("job_groups") or [], "employment_types": scope.get("employment_types") or [],
                "applies_to": first(scope.get("applies_to"), r.get("applies_to"), r.get("job_title"))}

    def measure(self, metric, value, unit=None, **kwargs):
        return self.project(self.defs["measure"], {"metric": metric, "value": value, "unit": unit, **kwargs})

    def record(self, category, r, index, workplace_category=None):
        definition, prefix = RECORD_TYPES[category]
        spec = self.defs[definition]
        v = dict(r)
        rid = r.get("classification_id") if category == "job_classifications" else r.get("record_id") or f"{prefix}-{index:04d}"
        if not rid:
            raise ValueError(f"Missing classification ID at record {index}; repair upstream before migration")
        refs = self.refs(r)
        problems = list(r.get("validation_issues") or [])
        if r.get("record_validation_status") == "requires_review" and not problems:
            problems.append("Legacy extraction requires review")
        if not refs:
            problems.append("No source evidence available")
        if any(x not in self.jobs for x in (r.get("scope") or {}).get("classification_ids", [])):
            problems.append("Unresolved classification in scope")
        v.update(record_id=rid, scope=self.scope(r), source_refs=refs,
                 conditions=text(r.get("conditions")), exceptions=text(first(r.get("exceptions"), r.get("exclusions"))))
        if category == "job_classifications":
            if r.get("replaced_by_classification_id") not in self.jobs:
                if r.get("replaced_by_classification_id"):
                    problems.append("Unresolved replacement classification")
                v["replaced_by_classification_id"] = None
        elif category == "wages":
            cid = r.get("classification_id")
            if cid not in self.jobs:
                cid = ""  # Existing formal V2 contract requires a string; review sentinel only.
                problems.append("Unresolved wage classification; not eligible for benchmarking")
            v.update(classification_id=cid, scope=self.scope(r, cid), currency=first(r.get("currency"), self.meta.get("currency")))
            if v.get("rate_unit") not in spec["properties"]["rate_unit"]["enum"]:
                problems.append(f"Unsupported wage rate unit: {v['rate_unit']}")
                v["rate_unit"] = None
            for key in ("rate", "rate_unit", "effective_date", "currency"):
                if v.get(key) is None:
                    problems.append(f"Missing wage {key}")
            if r.get("wage_year") is not None and not v.get("effective_date"):
                v["conditions"] = text([v.get("conditions"), f"Legacy wage year: {r['wage_year']}"])
        elif category == "wage_adjustments":
            if not v.get("adjustment_type"):
                label = (r.get("category") or "").lower()
                v["adjustment_type"] = "general_increase" if re.fullmatch(r"year \w+ wage increase", label) else "other"
                if v["adjustment_type"] == "other":
                    problems.append("Legacy adjustment type requires classification")
            if v.get("adjustment_amount") is not None:
                v["currency"] = first(r.get("currency"), self.meta.get("currency"))
            if not v.get("effective_date") or (v.get("adjustment_amount") is None and v.get("adjustment_percentage") is None):
                problems.append("Adjustment amount/percentage or effective date missing")
        elif category == "benefits":
            period = r.get("coverage_period") or {}
            v["coverage_period_value"] = first(r.get("coverage_period_value"), period.get("value"))
            v["coverage_period_unit"] = first(r.get("coverage_period_unit"), period.get("unit"))
        elif category == "leave_entitlements":
            measures = list(r.get("additional_measures") or [])
            for field, unit in (("entitlement_working_days", "working_day"), ("firefighter_hours", "hour")):
                if r.get(field) is not None:
                    if v.get("entitlement") is None:
                        v.update(entitlement=r[field], entitlement_unit=unit)
                    elif (v.get("entitlement"), v.get("entitlement_unit")) != (r[field], unit):
                        measures.append(self.measure(field, r[field], unit))
            if r.get("minimum_service_weeks") is not None:
                if v.get("minimum_service_value") is None:
                    v.update(minimum_service_value=r["minimum_service_weeks"], minimum_service_unit="week")
                else:
                    measures.append(self.measure("minimum_service_weeks", r["minimum_service_weeks"], "week"))
            v["additional_measures"] = measures
        elif category == "vacation_entitlements":
            if v.get("entitlement") is None and r.get("entitlement_weeks") is not None:
                v.update(entitlement=r["entitlement_weeks"], entitlement_unit="week")
            elif r.get("entitlement_weeks") is not None and (v.get("entitlement"), v.get("entitlement_unit")) != (r["entitlement_weeks"], "week"):
                v["additional_measures"] = list(r.get("additional_measures") or []) + [self.measure("entitlement_weeks", r["entitlement_weeks"], "week")]
        elif category == "workplace_provisions":
            v["category"] = workplace_category or r.get("category") or "other_provisions"
            v["topic"] = r.get("topic") or r.get("category") or "Unclassified provision"
            v["summary"] = r.get("summary") or ""
            if not v["summary"]:
                problems.append("Missing provision summary")
            v["measures"] = list(r.get("measures") or [])
            for field, unit in (("minimum_staffing", "person"), ("staffing_count", "person"), ("standard_weekly_hours", "hour")):
                if r.get(field) is not None:
                    v["measures"].append(self.measure(field, r[field], unit))
        # Internal extraction allows these descriptive labels to be absent.
        # Preserve the unknown value and evidence; never guess a business label.
        optional_label = {"premiums_and_allowances": "premium_type",
                          "benefits": "benefit_name"}.get(category)
        if optional_label:
            label = v.get(optional_label)
            if label is None or (isinstance(label, str) and not label.strip()):
                v[optional_label] = None
                problems.append(f"Missing {optional_label}; classification requires review")
        # Preserve legacy time limits in a structured measure where supported.
        if r.get("time_limit_value") is not None:
            field = "measures" if category == "workplace_provisions" else "additional_measures"
            if field in spec["properties"]:
                v[field] = list(v.get(field) or []) + [self.measure("time_limit", r["time_limit_value"], r.get("time_limit_unit"))]
            else:
                v["conditions"] = text([v.get("conditions"), f"Time limit: {r['time_limit_value']} {r.get('time_limit_unit') or ''}".strip()])
        for name, rule in spec["properties"].items():
            if "enum" in rule and v.get(name) is not None and v[name] not in rule["enum"]:
                problems.append(f"Unsupported {name}: {v[name]}")
                v[name] = "unknown" if "unknown" in rule["enum"] else "other" if "other" in rule["enum"] else None
        # Never promote an evidence match to independent PDF verification.
        v["verification_status"] = "needs_review" if problems else "unverified"
        for problem in unique(str(p) for p in problems):
            field = optional_label if optional_label and problem == (
                f"Missing {optional_label}; classification requires review"
            ) else None
            self.issue(problem, rid, field=field, refs=refs)
        return self.project(spec, v)

    def run(self, assembler):
        props = self.schema["properties"]
        meta = dict(self.meta)
        meta["field_sources"] = self.field_refs(meta)
        if meta.get("document_type") not in props["agreement_metadata"]["properties"]["document_type"]["enum"]:
            meta["document_type"] = "unknown"
        result = {"schema_version": "2.0", "agreement_metadata": self.project(props["agreement_metadata"], meta)}
        version = {**(self.data.get("document_version") or {}), **self.context}
        if not version.get("version_id"):
            # Deliberately provisional; not a PDF hash or authoritative revision ID.
            version["version_id"] = "unresolved:" + self.namespace
            self.issue("Authoritative document version ID not supplied", field="document_version.version_id")
        for field in ("visibility", "reuse_permission_status"):
            if version.get(field) not in props["document_version"]["properties"][field]["enum"]:
                version[field] = "unknown"
        result["document_version"] = self.project(props["document_version"], version)
        unit = dict(self.data.get("bargaining_unit") or {})
        unit["source_refs"] = unique(s for refs in self.field_refs(unit).values() for s in refs)
        result["bargaining_unit"] = self.project(props["bargaining_unit"], unit)
        for category in RECORD_TYPES:
            if category == "workplace_provisions":
                records = [(r, None) for r in self.data.get(category) or []]
                records += [(r, k) for k in WORKPLACE_CATEGORIES for r in self.data.get(k) or []]
            else:
                records = [(r, None) for r in self.data.get(category) or []]
            result[category] = [self.record(category, r, i, group) for i, (r, group) in enumerate(records, 1)]
        award = self.data.get("arbitration_award")
        result["arbitration_award"] = self.project(props["arbitration_award"]["anyOf"][1], {**award, "source_refs": self.refs(award)}) if award else None
        clauses = []
        for raw in self.data.get("contractual_clauses") or []:
            r = dict(raw)
            r["kind"] = {"article_heading": "article", "numbered": "clause", "unclassified": "other"}.get(r.get("kind"), r.get("kind"))
            if r.get("kind") not in self.defs["clause"]["properties"]["kind"]["enum"]:
                r["kind"] = "other"
            if r.get("parent_clause_id") not in self.clauses:
                r["parent_clause_id"] = None
            r["table_ids"] = [t for t in r.get("table_ids") or [] if t in self.tables]
            clauses.append(self.project(self.defs["clause"], r))
        result["contractual_clauses"] = clauses
        result["source_tables"] = [self.project(self.defs["table"], {**r, "clause_id": r.get("clause_id") if r.get("clause_id") in self.clauses else None, "requires_review": bool(r.get("requires_review", True))}) for r in self.tables.values()]
        quality = self.data.get("quality_validation") or {}
        fields = list(quality.get("missing_critical_fields") or [])
        for name, section in (("agreement_metadata", self.meta), ("bargaining_unit", unit)):
            fields.extend(f"{name}.{f}" for f in section.get("fields_requiring_review") or [])
        for conflict in quality.get("conflicts") or []:
            if isinstance(conflict, dict):
                refs = unique(s for e in conflict.get("sources") or [] if isinstance(e, dict) if (s := self.register(e)))
                self.issue("Legacy conflict: " + json.dumps(conflict.get("values", []), ensure_ascii=False), field=".".join(str(conflict.get(k) or "") for k in ("category", "field")).strip("."), refs=refs)
        # Preserve execution diagnostics independently of factual verification.
        # No historical metrics are inferred or defaulted to zero.
        if quality.get("upstream_quality_status") not in (None, "passed"):
            self.issue(f"Upstream extraction quality: {quality['upstream_quality_status']}",
                       field="extraction_diagnostics.upstream_quality_status")
        if quality.get("overall_status") == "incomplete":
            self.issue("Level 3 extraction incomplete", field="extraction_diagnostics.overall_status")
        if quality.get("generation_status") == "partial" or quality.get("failed_chunks"):
            self.issue("Level 3 generation partial or failed chunks present",
                       field="extraction_diagnostics.failed_chunks")
        if quality.get("rejected_record_count") or quality.get("rejected_records"):
            self.issue("Level 3 rejected records present", field="extraction_diagnostics.rejected_records")
        if quality.get("source_pdf_available") is False:
            self.issue("Original PDF not retained in local storage",
                       field="extraction_diagnostics.source_pdf_available")
        coverage = quality.get("category_coverage") or {}
        category_status = {}
        for k in RECORD_TYPES:
            records = result[k]
            # A missing legacy category is not proof of absence. Combine the
            # workplace subcategories conservatively, retaining raw coverage.
            names = (k, *WORKPLACE_CATEGORIES) if k == "workplace_provisions" else (k,)
            states = {coverage.get(name) for name in names}
            if "conflicting" in states:
                category_status[k] = "conflict"
            elif states.intersection({"not_extracted", "requires_verification"}) or any(
                r["verification_status"] == "needs_review" for r in records
            ):
                category_status[k] = "needs_review"
            else:
                category_status[k] = "unverified"
        needs_review = bool(self.issues or fields or quality.get("requires_manual_review")
                            or quality.get("overall_status") in ("incomplete", "requires_review")
                            or quality.get("conflicts")
                            or any(v in ("needs_review", "conflict") for v in category_status.values()))
        result["sources"] = list(self.registry.values())
        result["quality_validation"] = {"status": "needs_review" if needs_review else "unverified",
                                        "fields_requiring_review": unique(fields),
                                        "issues": self.issues, "category_status": category_status}
        if quality:
            result["quality_validation"]["extraction_diagnostics"] = deepcopy(quality)
        assembler.validate(result)
        return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--schema", type=Path, default=None)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("Use a different output file to preserve the original extraction")
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    result = DomainAssembler(args.schema).assemble(data)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Validated V2.0 response written to {args.output}")
