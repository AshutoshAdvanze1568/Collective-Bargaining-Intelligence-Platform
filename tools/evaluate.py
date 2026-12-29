"""Measure precision and recall of approved records against a hand-verified reference.

Reference format: {"wages": [{"job_title": "Clerk", "effective_date": "2025-01-01", "rate": 25.75}], ...}
Each reference row lists only the fields that must match. List every row of a category you include.
"""
import argparse
import json
from pathlib import Path


def _matches(expected: dict, record: dict) -> bool:
    def same(a, b) -> bool:
        return a.casefold() == b.casefold() if isinstance(a, str) and isinstance(b, str) else a == b

    return all(same(value, record.get(name)) for name, value in expected.items())


def score(structured: dict, reference: dict) -> dict:
    report = {}
    for category, expected in reference.items():
        records = structured.get(category, [])
        row: dict = {"expected": len(expected)}
        for label, pool in (("approved", [r for r in records if r.get("approved_for_benchmarking")]),
                            ("all", records)):
            unused = list(pool)
            missed = []
            for item in expected:
                found = next((r for r in unused if _matches(item, r)), None)
                if found is None:
                    missed.append(item)
                else:
                    unused.remove(found)
            hits = len(expected) - len(missed)
            row[label] = {"records": len(pool), "correct": hits,
                          "precision": round(hits / len(pool), 4) if pool else None,
                          "recall": round(hits / len(expected), 4) if expected else None}
            if label == "all":
                row["missed"] = missed
        report[category] = row
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("structured_json", type=Path)
    parser.add_argument("reference_json", type=Path)
    args = parser.parse_args()
    structured, reference = (json.loads(p.read_text(encoding="utf-8-sig"))
                             for p in (args.structured_json, args.reference_json))
    print(json.dumps(score(structured, reference), indent=2))


if __name__ == "__main__":
    main()
