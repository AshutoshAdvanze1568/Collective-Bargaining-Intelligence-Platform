"""Replay rejected candidates from an earlier Level 3 file through the current validator (no model calls)."""
import argparse
import json
from collections import Counter
from pathlib import Path

from app.services.domain_validator import Rejection, validate
from app.services.source_index import SourceIndex, build_index


def replay(structured: dict, content: dict) -> dict:
    index: SourceIndex = build_index(content)
    rejected = structured["quality_validation"].get("rejected_records", [])
    records, unresolved = [], []
    for item in rejected:
        try:
            record = validate(index, item["candidate"])
        except Rejection as rejection:
            unresolved.append({"original": item, "kind": rejection.kind, "reason": rejection.reason})
        else:
            records.append({"category": item["candidate"]["category"], "record": record, "original": item})
    approved = sum(r["record"]["approved_for_benchmarking"] for r in records)
    return {"total_rejected": len(rejected), "recovered_approved": approved,
            "recovered_requiring_review": len(records) - approved, "still_rejected": len(unresolved),
            "still_rejected_by_kind": dict(Counter(u["kind"] for u in unresolved)),
            "recovered": records, "unresolved": unresolved}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("structured_json", type=Path)
    parser.add_argument("content_json", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    structured, content = (json.loads(p.read_text(encoding="utf-8-sig"))
                           for p in (args.structured_json, args.content_json))
    report = replay(structured, content)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in report.items() if k not in ("recovered", "unresolved")}, indent=2))


if __name__ == "__main__":
    main()
