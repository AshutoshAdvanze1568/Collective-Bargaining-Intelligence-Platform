"""Offline salary schedule evaluator for the East Gwillimbury reference agreement."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re


def normalize(title):
    return re.sub(r'\s+', '', (title or '').casefold())


def key(title, row):
    return (normalize(title), row.get('effective_date'), row.get('rate'), row.get('rate_unit'))


def evaluate(reference, actual):
    if actual['agreement_metadata']['agreement_id'] != Path(reference['document']).stem:
        raise ValueError('Output is not for the reference agreement')
    jobs = {j['classification_id']: j['job_title'] for j in actual['job_classifications']}
    expected = Counter(key(r['job_title'], r) for r in reference['expected_wages'])
    predicted = Counter(key(jobs.get(r.get('classification_id')), r) for r in actual['wages'])
    matched = sum((expected & predicted).values())
    total = sum(predicted.values())
    required = sum(expected.values())
    print(f'Expected: {required}\nGenerated: {total}\nMatched: {matched}')
    print(f'Unexpected: {total-matched}\nMissing: {required-matched}')
    print(f'Precision: {100*matched/total if total else 0:.2f}%')
    print(f'Recall: {100*matched/required:.2f}%')
    print('\nMissing records:')
    for item, count in (expected - predicted).items():
        print(count, item)
    print('\nUnexpected records:')
    for item, count in (predicted - expected).items():
        print(count, item)
    return expected == predicted


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('reference', type=Path)
    parser.add_argument('actual', type=Path)
    args = parser.parse_args()
    passed = evaluate(json.loads(args.reference.read_text(encoding='utf-8')), json.loads(args.actual.read_text(encoding='utf-8')))
    raise SystemExit(0 if passed else 1)
