# Validation report (31 December 2026)

**Status: development baseline candidate. Not certified for pilot or production.**

The initial synthetic validation has been extended with real-document extraction, reference wage evaluation, a 17-document audit and targeted canonical V2.0 fixes. These are different validation scopes. Passing automated tests, producing schema-valid JSON and recovering source-linked facts do not independently establish factual accuracy or production readiness.

## 1. Automated checks — current baseline

Latest reported local Windows regression run (31 December 2026):

```cmd
python -m pytest -q
```

```text
210 passed, 1 skipped, 2 warnings in 9.88s
```

- Zero test failures. The skip is the existing skipped test; the original report identifies it as the live Adobe test.
- Existing warnings: Starlette TestClient/httpx deprecation and the intentional duplicate `structuredData.json` ZIP member in `test_archive_duplicate_and_unsafe_members`.
- `python -m pip check`: no broken requirements found in the installed environment.
- Regression coverage includes extraction endpoints, archive safety, wage reconciliation, canonical schema compatibility, source references, quality propagation and CLI persistence/authorization/overwrite protection.
- The CLI tests simulate the extractor and use the real canonical assembler; they do not call Adobe or OpenAI.
- A fresh-environment installation, current lint/type-check runs and representative live validation of the final merge candidate are still pending. The installed-environment dependency check is not a clean installation test.

## 2. Historical synthetic validation — 24 December 2026

The original report recorded 96 passed, 1 skipped on Python 3.12, with fake Adobe and model services. At that stage no real agreement or live output was available.

Historical lint and type checks: ruff (E, F, W, B) was clean on the then-new Level 3 and API modules; older files retained long lines. Mypy had no findings in the then-new Level 3 modules and three older findings in the normalizer/Adobe service. These checks have not been rerun against the current baseline.

### Previously reproduced defects (historical synthetic tests)

| Case | Before | After |
|---|---|---|
| Level 3 through the API | failed, endpoints 500 | completes (fake services) |
| Missing `data.category` | rejected | approved |
| Quote across two blocks | rejected | approved |
| Cross-page clause reported from its second page | rejected | approved |
| "three weeks" in words | review | approved |
| "Article 12.01" reference | review | approved |
| `rate_unit: "hourly"` | rejected | accepted; review because sample has no date |
| Complementary bargaining unit values | null | both kept |

### Synthetic 48-page comparison (generated text, not a real agreement)

| Measure | Before | After |
|---|---:|---:|
| Model calls | 24 | 4 |
| Request characters, including instructions and schema | 309,929 | about 135,000 (56% fewer) |
| Wage cells read by Python (180 present) | 0 | 180 without model calls |

The fake model returned no records. The comparison measures synthetic request workload, not semantic recall, factual accuracy or live cost savings. The historical internal record statuses are not equivalent to human verification of canonical business records.

## 3. Real-document reference wage evaluation

Reference: `191106_2026.pdf` (East Gwillimbury, 42 pages). Ground truth: `tests/ground_truth/191106_2026_wages.json`.

```cmd
python tools/evaluate_wages.py tests/ground_truth/191106_2026_wages.json "PATH_TO_REFERENCE_STRUCTURED_JSON"
```

Replace the path placeholder with the actual stored structured JSON path.

| Metric | Original reference output | Improved reference output |
|---|---:|---:|
| Expected records | 21 | 21 |
| Generated records | 32 | 21 |
| Matched records | 15 | 21 |
| Unexpected records | 17 | 0 |
| Missing records | 6 | 0 |
| Precision | 46.88% | 100% |
| Recall | 71.43% | 100% |
| F1 | 56.60% | 100% |

The saved original and improved outputs were re-evaluated with the wage evaluator during documentation review. Matching uses normalized job title, effective date, wage amount and rate unit, including record multiplicity. Precision is matches/generated; recall is matches/expected; F1 is their harmonic mean.

This is a limited ground-truth comparison, not a measure of all wage attributes, currencies, business categories or other agreements. The improved reference output still has canonical quality status `needs_review`. No claim of 100% overall extraction accuracy is made.

## 4. Initial multi-document audit (before Step 4A/4B)

Scope: 17 unique PDFs across five sample groups (public works/outside crews, general employee units, firefighters, part-time recreation/culture and arbitration awards). The sample contains 735 pages. The figures below are from the saved initial audit, not a rerun of all documents using the final code.

### Level 1 and Level 2

| Measure | Result |
|---|---:|
| PDF / Level 1 / Level 2 pages | 735 / 735 / 735 |
| Level 1 status `needs_review` | 11/17 |
| Level 1 status `failed` | 6/17 |
| Level 1 → Level 2 non-empty blocks retained | 14,557/14,557 |
| Tables retained | 150/150 |
| Source-cell counts retained | 4,474/4,474 |
| Approximate PDF text-layer token recall | 95.05% (105,445/110,935 tokens) |
| Pages without extractable PDF text layer | 332/735 |

Preservation checks compare Level 2 with already-extracted Level 1 content. They do not establish that Adobe extracted every fact from the PDF. Page counts do not establish page-content completeness. Text-layer token matching excludes pages with no extractable text and is not an OCR-accuracy measurement. Cell-count retention is not proof of correct cell-to-header association.

### Level 3

| Measure | Initial result |
|---|---:|
| Canonical outputs available | 15/17 |
| Available outputs passing the then-current schema | 15/15 |
| Available outputs with `needs_review` | 15/15 |
| Business records generated | 3,033 |
| Wage records generated | 752 |
| Wage records missing rate unit | 315/752 |
| Wage records with unresolved classification | 208/752 |
| Wage records missing currency | 106/752 |
| Wage records missing effective date | 10/752 |
| Recorded validation issues | 4,478 |
| Unresolved source references in audited records | 0 |
| Audited business records without source references | 0 |

Record counts are not counts of verified facts. Missing-field categories overlap. A resolvable source reference does not establish that its associated business fact is correct.

### Per-document initial status

| Document | Pages | Level 1 | Level 3 | Generated wages |
|---|---:|---|---|---:|
| `179344_2025.pdf` | 93 | failed | missing | — |
| `180049_2025.pdf` | 39 | needs_review | needs_review | 196 |
| `180064_2025.pdf` | 48 | needs_review | needs_review | 39 |
| `188313_2026.pdf` | 65 | needs_review | needs_review | 8 |
| `188557_2026.pdf` | 62 | needs_review | needs_review | 38 |
| `188656_2026.pdf` | 30 | needs_review | needs_review | 80 |
| `189552 - AA_2026.pdf` | 5 | needs_review | needs_review | 6 |
| `190703_2026.pdf` | 30 | failed | needs_review | 16 |
| `190965 - AA_2026.pdf` | 13 | failed | needs_review | 0 |
| `191025_2026.pdf` | 30 | needs_review | missing | — |
| `191089_2026.pdf` | 35 | failed | needs_review | 32 |
| `191106_2026.pdf` | 42 | needs_review | needs_review | 21 |
| `191190_2026.pdf` | 79 | failed | needs_review | 84 |
| `191206_2026.pdf` | 41 | failed | needs_review | 44 |
| `38048_2026.pdf` | 30 | needs_review | needs_review | 20 |
| `40863_2024.pdf` | 46 | needs_review | needs_review | 96 |
| `41481_2025.pdf` | 47 | needs_review | needs_review | 72 |

Recurring problems observed in the initial audit include complex multi-year wage table headers, date-to-column and job-to-row alignment, duplicate or incomplete wage scopes, ambiguous department/grade/band relationships, OCR and numeric uncertainty, missing metadata and incomplete classification of arbitration awards. These problems remain generalized improvement priorities rather than document-specific fixes.

## 5. Targeted fixes following the audit

### Step 4A — Schema compatibility

- Permit missing premium and benefit labels as null while requiring review instead of inventing labels or discarding supported facts.
- Regression checks cover missing labels and compatible schema validation.
- The two initially missing Level 3 outputs (`179344_2025.pdf` and `191025_2026.pdf`) were subsequently reported regenerated successfully from stored Level 2 content, without repeating Adobe extraction. This brings reported generation coverage to 17/17 across the initial run and targeted retries, not 17/17 independently verified agreements.

### Step 4B — Quality propagation

Canonical output preserves available upstream quality information and internal Level 3 diagnostics under `quality_validation.extraction_diagnostics`. Blocking diagnostics cannot be treated as verified. Missing source PDFs, incomplete generation, failed upstream quality, rejected candidates and incomplete critical fields must remain visible for review.

A subsequent live Level 3 rerun of `179344_2025.pdf` (Regional Municipality of Peel) produced the following saved output. Its JSON was checked against the supplied Step 4B schema during this documentation review (zero schema errors).

| Measure | Observed result |
|---|---|
| Canonical schema version | 2.0 |
| Canonical quality status | `needs_review` |
| Upstream quality | `failed` |
| Generation status | `completed` |
| Overall extraction status | `incomplete` |
| Source PDF available to the service | false |
| Source pages / pages processed by Level 3 | 93 / 87 |
| Accepted internal records | 357 |
| Internally approved / requiring review | 45 / 312 |
| Rejected internal records | 0 |
| Generated wage records | 60 |
| Unmapped wage tables | 2 |
| Reported LLM calls | 8 |

The saved output confirms that successful generation and schema validity can coexist with upstream failures and incomplete coverage. Internal approvals are not independent factual certifications. The missing retained source PDF refers to the service's storage context, not whether a separate audit PDF exists.

## 6. API, CLI and persistence consistency

- API extraction and regeneration use the shared Level 3 service and the canonical assembler. The extraction response reads `quality_validation.status`; the internal report's `validation_status` is not the canonical status.
- The standalone CLI converts internal extraction output to V2.0 and validates before saving. Tests cover output schema, upstream quality status, missing source PDF flag, mandatory authorization and existing-output protection.
- Canonical V2.0 is the final Level 3 persisted format; Level 1 schema versioning is separate. Internal extraction records and checkpoints are not canonical final business output.
- API replacement is explicit (`replace=true`) and does not automatically retain a backup of the prior final output. The CLI refuses to overwrite existing output.
- The single canonical schema resides at `schemas/collective_bargaining_schema_v2.json`. The duplicate schema directory was removed, leaving `app/schemas.py` unchanged.
- Automated regression checks passed after cleanup and API/CLI changes. Full latest-baseline live testing is pending; stored historical outputs are not automatically converted by a code update.

## 7. Remaining validation and improvement priorities

| Priority | Work remaining |
|---|---|
| Pre-merge | Verify clean-environment installation, final tests, configuration and representative live API behavior; review Git diff and credential/data exclusions. |
| P1 | Improve generalized wage header/date/row mapping, classification identity, source-cell reconciliation, coverage and numerical checks. |
| P2 | Address Level 1 OCR/content gaps, agreement versus award recognition, metadata, currency/unit resolution and non-wage business-field accuracy. |
| P3 | Expand ground truth across all five sample groups; measure repeatability, field-level precision/recall, coverage, processing time, API cost and failure recovery; evaluate scale for 2,000+ PDFs. |

Historical live requests show that the configured cloud extraction path has been exercised. Model configuration acceptance across other deployments, current API/model behavior and sustained throughput/cost are not certified. No corpus-wide factual accuracy percentage or production performance SLA is established.

## 8. Release decision and usage constraints

- **Development baseline:** candidate for merge into `main` after the remaining pre-merge gates pass. Continue generalized accuracy improvements on top of this baseline.
- **Pilot / production:** not approved by this report. Require agreed accuracy thresholds, representative ground truth, security/authentication, operational monitoring, data handling and scale testing.
- **Business use:** review canonical `quality_validation.status`, category statuses, issues, diagnostics and record verification status. Verify values and their contextual associations against the original PDF before benchmarking or contractual decisions.
- **Cloud processing:** explicit Adobe and OpenAI authorization is required. It is not a substitute for authentication or data governance. Keep credentials, original confidential PDFs, output files and internal checkpoints outside version control.

## 9. Evidence and reproducibility

The report combines the original 24 December synthetic report, the reported local regression/dependency logs, saved reference wage ground truth and outputs, the saved initial multi-document audit (`audit_results.json`), and the targeted Step 4A/4B regeneration evidence. Historical and current observations are labeled separately. The audit/output files may contain confidential document content; retain them in approved storage rather than automatically adding them to Git. No new live cloud extraction was performed while updating this report.
