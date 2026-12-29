# Validation report (24 December 2026)

No real agreement, Level 1/2/3 output or live Adobe/OpenAI call was available. **Accuracy and processing
time on real agreements are not measured.**

## Automated checks
- Tests: 96 passed, 1 skipped (live Adobe test), Python 3.12. Adobe and the model are faked.
- ruff (E, F, W, B): clean on all new Level 3 files and the API package. Older files keep some long lines.
- mypy: no findings in the new Level 3 modules; 3 older findings remain (json_normalizer, adobe service).

## Previously reproduced defects, rechecked
| Case | Before | After |
|---|---|---|
| Level 3 through the API | failed, endpoints 500 | completes (fake services) |
| Missing `data.category` | rejected | approved |
| Quote across two blocks | rejected | approved |
| Cross-page clause reported from its second page | rejected | approved |
| "three weeks" in words | review | approved |
| "Article 12.01" reference | review | approved |
| `rate_unit: "hourly"` | rejected | accepted; review, because the sample has no date |
| Complementary bargaining unit values | null | both kept |

## Synthetic 48-page comparison (generated text, not your agreement)
| Measure | Before | After |
|---|---|---|
| Model calls | 24 | 4 |
| Request characters, including instructions and schema | 309,929 | about 135,000 (56% fewer) |
| Wage cells read by Python (180 present) | none (all went to the model) | 180, without model calls |

The call count depends on text length, so your agreement will differ. The fake model returns no records,
so this says nothing about model recall.

## Not yet verified
1. That OpenAI accepts the strict schema and `reasoning_effort=none` for `gpt-6-luna` as sent.
2. Recall, precision, rejection rate, time and cost on a real agreement.
3. Wage parser on real Adobe tables.
4. Numeric mismatch checks on real PDFs (false flags would reduce approvals).

Status: tested on synthetic data; ready for a controlled PoC run. Not ready for pilot or production.
