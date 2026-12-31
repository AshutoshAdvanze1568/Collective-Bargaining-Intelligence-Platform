# Collective Bargaining Intelligence Platform

A FastAPI-based document intelligence pipeline designed to extract collective bargaining agreements into source-linked, structured business data for wage benchmarking, benefits comparison and contractual analysis.

The platform combines Adobe PDF Services API, deterministic Python processing and OpenAI-powered semantic extraction.

The current implementation focuses exclusively on document extraction, content preservation, business information extraction and validation.

**RAG, embeddings, vector databases and production database integration are not implemented at this stage.**

**Release readiness:** Development baseline candidate, not a production-certified extraction system. Initial multi-document evaluation is complete; factual accuracy, generalization and production-scale throughput still require validation.

## 1. Project Objective

- Extract textual and tabular information from collective bargaining agreements.
- Preserve original contractual content and source references.
- Convert unstructured document content into structured business information.
- Improve extraction accuracy, completeness and numerical correctness.
- Support future benchmarking, comparative analysis and bargaining intelligence.
- Establish a scalable extraction foundation for large document collections.

## 2. End-to-End Architecture

```mermaid
flowchart TD
    A[Collective Agreement PDF] --> B[PDF Validation]
    B --> C[Adobe PDF Services API]
    C --> D[Raw Adobe JSON]
    D --> E[Level 1: Normalization and Quality Assessment]
    E --> F[Normalized Adobe JSON]
    F --> G[Level 2: Content Preservation]
    G --> H[Content-only JSON]
    H --> I[Source Indexing: Pages, Clauses and Tables]

    I --> J[Deterministic Python Wage Extraction]
    I --> K[LLM Semantic Extraction]

    J --> L[Record and Evidence Validation]
    K --> L

    L --> M[Reconciliation and Deduplication]
    M --> N[Canonical V2.0 Assembly]
    E -. Upstream quality diagnostics .-> N
    N --> O[Schema and Quality Validation]
    O --> P[Level 3: Structured JSON]

    P --> Q[Future Business Intelligence Platform]
```

## 3. Three-Level Extraction Pipeline

| Level | Output | Primary responsibility |
|---|---|---|
| Level 1 | `<name>_adobe.json` | PDF extraction and normalization |
| Level 2 | `<name>_content_only.json` | Content preservation and organization |
| Level 3 | `<name>_structured.json` | Business information extraction and validation |

The original PDF remains the single source of truth throughout the extraction pipeline.

### Level 1 — Adobe PDF Extraction and Normalization

Level 1 extracts document content using the Adobe PDF Services Extract API.

#### Responsibilities

- Validate the uploaded PDF.
- Extract text, paragraphs, headings and tables.
- Capture page numbers and document layout information.
- Process raw Adobe extraction results.
- Normalize Adobe's nested JSON structure.
- Preserve table headers, rows and source-cell information.
- Generate extraction metadata and processing statistics.
- Identify potential OCR, numerical and structural extraction issues.
- Support both digital and scanned documents, with uncertain results flagged for review.

#### Output

```text
<document_name>_adobe.json
```

The raw Adobe JSON provides the original extraction reference, while the normalized Adobe JSON provides a consistent representation for downstream processing.

#### Technology

- Adobe PDF Services SDK
- pypdf
- Python
- FastAPI

#### Current status

Implemented and tested across multiple collective bargaining agreements.

OCR accuracy and complex table structures remain areas requiring continued evaluation.

### Level 2 — Content Preservation and Organization

Level 2 converts normalized Adobe JSON into a lightweight, content-focused representation suitable for downstream business extraction.

#### Responsibilities

- Preserve extracted textual content.
- Maintain original page numbers and reading order.
- Preserve table headers, rows and cell values.
- Remove unnecessary Adobe-specific formatting metadata.
- Generate consistent source block identifiers.
- Retain extraction quality warnings.
- Prepare content for deterministic processing and LLM extraction.

Level 2 does not perform contractual interpretation or generate new business facts.

#### Output

```text
<document_name>_content_only.json
```

#### Current status

Implemented and validated against the three initial reference agreements and a subsequent 17-document audit.

The initial assessment confirmed:

| Validation parameter | Result |
|---|---:|
| Documents evaluated | 3 |
| Pages preserved | 107/107 |
| Non-empty text blocks retained | 1,963/1,963 |
| Tables preserved | 38/38 |
| Source-cell counts preserved | 876/876 |
| Level 1 to Level 2 text retention | 100% |

The subsequent 17-document audit retained 14,557/14,557 non-empty text blocks, 150/150 tables and 4,474/4,474 source-cell counts. These results measure content preservation from Level 1, not absolute PDF extraction accuracy or correctness of every table cell.

### Level 3 — Structured Business Information Extraction

Level 3 transforms preserved document content into machine-readable business information aligned with collective bargaining requirements.

The implementation uses a hybrid extraction approach combining deterministic Python processing and LLM-based semantic extraction.

#### Deterministic Python Extraction

Responsible for:

- Wage and salary table interpretation.
- Job classification relationships.
- Numerical value extraction.
- Effective-date mapping.
- Salary units and progression.
- Table-based business facts.

#### LLM Semantic Extraction

Responsible for:

- Agreement metadata.
- Employee benefits.
- Pension and retirement provisions.
- Vacation and leave entitlements.
- Premiums and allowances.
- Overtime provisions.
- Working conditions.
- Contractual eligibility and exceptions.
- Supplemental agreements.
- Business facts requiring contextual understanding.

#### Source Indexing

Creates references between extracted business information and its supporting document content:

- Page numbers.
- Contractual clauses.
- Source blocks.
- Table rows and cells.
- Supporting quotations.

#### Record Validation and Reconciliation

Responsible for:

- Schema validation.
- Source evidence validation.
- Numerical and contextual consistency checks.
- Duplicate detection.
- Record reconciliation.
- Identification of uncertain or conflicting information.
- Quality reporting and manual review flags.

#### Canonical JSON Assembly

Combines business records, contractual clauses, source tables, references and quality information into the canonical V2.0 structured JSON format.

- The canonical schema is `schemas/collective_bargaining_schema_v2.json`.
- `DomainExtractor` produces an internal V1.1 result; `DomainAssembler` converts it to V2.0 and validates the schema and cross-record references before final output is saved.
- Both API and standalone CLI produce canonical V2.0 final JSON. Internal extraction checkpoints are not final business outputs.
- Level 1 retains its independent V1.1 normalized document schema. Level 2 remains content-only.
- Uncertain values remain null or flagged for review where permitted by the schema.
- `quality_validation.extraction_diagnostics` preserves available upstream quality information and extraction diagnostics, including incomplete generation, failed chunks, rejected records, coverage and source PDF availability. The API also retains the upstream quality details.
- When a retained PDF is available to the API service, its SHA-256 hash is recorded in the document version. Without the source PDF, provenance remains incomplete. Automated checks do not confer manual verification.

#### Output

```text
<document_name>_structured.json
```

#### Current status

Implemented with improved wage extraction, canonical schema compatibility, quality-status propagation and API/CLI regression tests. Initial multi-document evaluation exposed additional wage-table and OCR limitations.

Overall business-field accuracy and generalization across different agreement formats remain under evaluation.

## 4. Business Information Extracted

| Business category | Extracted information |
|---|---|
| Agreement metadata | Employer, union, sector, municipality and agreement duration |
| Bargaining units | Covered employee groups and exclusions |
| Job classifications | Job titles, grades and progression |
| Wages | Salary amounts, rate units and effective dates |
| Wage adjustments | Percentage and monetary increases |
| Benefits | Insurance, dental, vision and other entitlements |
| Vacation | Service-based vacation entitlements |
| Leave | Sick leave, bereavement and other leave provisions |
| Pension | Retirement and pension-related provisions |
| Premiums | Shift, acting and other compensation allowances |
| Overtime | Rates, eligibility and applicable conditions |
| Workplace provisions | Working conditions and contractual requirements |
| Supplemental agreements | Additional agreements and provisions |
| Arbitration awards | Award-related information where extracted; classification and award completeness remain under evaluation |
| Source evidence | Supporting clauses, pages and table references |
| Quality validation | Verification status, conflicts and review requirements |

## 5. Project Structure

```text
app/
  api/
    documents.py
    extraction.py

  services/
    adobe_extraction_service.py
    archive_reader.py
    pdf_validator.py
    json_normalizer.py
    table_processor.py
    quality.py
    content_cleaner.py
    extraction_pipeline.py
    source_index.py
    wage_extractor.py
    domain_prompt.py
    domain_schema.py
    domain_segmenter.py
    domain_extractor.py
    domain_validator.py
    domain_merger.py
    domain_assembler.py
    domain_cli.py
    extraction_quality.py
    record_recovery.py
    level3_service.py
    llm_client.py
    storage_service.py
    text_values.py

  config.py
  dependencies.py
  exceptions.py
  schemas.py
  main.py

schemas/
  collective_bargaining_schema_v2.json

storage/
  documents/

tests/
  ground_truth/
  test_domain_cli.py
  test_domain_reconciliation.py
  test_domain_assembler_measures.py
  test_quality_status_propagation.py
  test_schema_compatibility.py
  ...

tools/
  evaluate_wages.py

.env.example
.gitignore
README.md
VALIDATION.md
requirements.txt
requirements-dev.txt
pyproject.toml
```

## 6. Technology Stack

| Technology | Purpose |
|---|---|
| Python 3.11+ | Core application development |
| FastAPI | REST API framework |
| Adobe PDF Services API | PDF text and table extraction |
| pypdf | PDF inspection, validation and text-layer quality checks |
| OpenAI API | Semantic business information extraction |
| Pydantic | Data modelling and validation |
| JSON Schema | Canonical structured output validation |
| Pytest | Unit and regression testing |
| Local file storage | Document and extraction output persistence |
| Git and GitHub | Version control |

## 7. Setup — Windows CMD

### Create a virtual environment

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
```

### Install dependencies

```cmd
python -m pip install -r requirements-dev.txt
python -m pip check
```

For API runtime dependencies only, use `python -m pip install -r requirements.txt`. `requirements-dev.txt` includes the runtime requirements and pytest. `jsonschema` is already declared in the runtime requirements.

The latest local regression suite ran successfully in the existing environment; a fresh-environment install remains a pre-merge validation task.

### Configure environment variables

Create `.env` only if it does not already exist:

```cmd
if not exist .env copy .env.example .env
```

Configure `.env`:

```dotenv
PDF_SERVICES_CLIENT_ID=<your-client-id>
PDF_SERVICES_CLIENT_SECRET=<your-client-secret>
OPENAI_API_KEY=<your-api-key>
LEVEL3_MODEL=<configured-model-id>
SAVE_SOURCE_PDF=true
```

Use the model configured for your deployment.

Retaining source PDFs is recommended for accuracy audits, subject to applicable data handling and storage requirements.

Never commit credentials or confidential agreement files. When upgrading, preserve your existing `.env` and `storage/`.

## 8. Run the API

```cmd
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Swagger UI:

http://127.0.0.1:8000/docs

For complete extraction, use `POST /api/v1/extract` with the PDF and the following form fields:

```text
authorize_adobe_processing=true
authorize_level3_processing=true
metadata_only=true
```

The `metadata_only` option returns a smaller API response while preserving the full extraction output in storage.

## 9. API Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Application health and Adobe credential configuration flag |
| POST | `/api/v1/extract` | Extract one PDF |
| POST | `/api/v1/extract/batch` | Extract multiple PDFs |
| GET | `/api/v1/documents/{id}` | Retrieve Level 1 JSON |
| GET | `/api/v1/documents/{id}/content` | Retrieve Level 2 JSON |
| GET | `/api/v1/documents/{id}/structured` | Retrieve Level 3 JSON |
| POST | `/api/v1/documents/{id}/structured` | Regenerate Level 3 |

Append `/download` to the GET document endpoints to download the corresponding JSON.

For extraction responses, `quality_status` describes Level 1 quality; `structured_status` describes Level 3 generation (`not_requested`, `completed` or `failed`), and `structured_quality_status` reports the canonical `quality_validation.status`. A completed generation does not imply complete or verified business data. For batch responses, the main success/failure counts describe PDF extraction; inspect each result for Level 3 failures and quality status. Level 3 failures do not invalidate previously saved Levels 1 and 2.

## 10. Regenerate Level 3

Level 3 can be regenerated using previously stored Level 2 content without calling the Adobe API again.

```cmd
curl.exe -X POST "http://127.0.0.1:8000/api/v1/documents/DOCUMENT_ID/structured" -F "authorize_level3_processing=true" -F "replace=true"
```

Replace `DOCUMENT_ID` with the corresponding document identifier.

- Only canonical V2.0 Level 3 output is persisted.
- `replace=true` replaces the existing structured JSON; no automatic backup of the previous final output is retained.
- Replacement requires explicit authorization; without `replace=true`, existing Level 3 output is protected.
- Level 1 and Level 2 remain unchanged.
- Preserve a separate copy of the existing structured JSON before regeneration when historical comparison is required.

### Standalone CLI (existing Level 2 file)

```cmd
python -m app.services.domain_cli "PATH_TO_CONTENT_JSON" --pdf-name "ORIGINAL.pdf" --output-dir "storage\level3" --authorize-openai --upstream-quality not_checked
```

Replace the input path and filename with actual values. If the upstream quality status is known, supply it instead of `not_checked`. The CLI requires explicit OpenAI authorization, does not call Adobe, validates the canonical V2.0 result before saving, and refuses to overwrite an existing final output. Choose a different output directory for a new run. It has no original PDF or complete Level 1 quality report, so those details cannot be independently verified.

## 11. Implementation History

### Stage 1 — Initial PDF Extraction

- Integrated Adobe PDF Services API.
- Implemented PDF upload and validation.
- Extracted raw textual and tabular content.
- Implemented normalized Adobe JSON output.
- Established Level 1 extraction architecture.

### Stage 2 — Content Preservation

- Implemented content-only JSON generation.
- Preserved document pages, text and tables.
- Established source block identification.
- Validated content retention across reference documents.
- Established Level 2 architecture.

### Stage 3 — Initial Business Information Extraction

- Implemented domain-specific structured extraction.
- Introduced LLM-based contractual information extraction.
- Implemented structured business categories.
- Established source evidence validation.
- Identified limitations in wage extraction and document completeness.

### Stage 4 — Hybrid Extraction Optimization

- Introduced deterministic Python wage extraction.
- Improved document segmentation.
- Implemented controlled LLM concurrency.
- Added record reconciliation and deduplication.
- Improved validation and quality reporting.
- Tested three collective bargaining agreements.
- Identified recurring extraction and business-schema limitations.
- Prepared an initial ground truth validation dataset.

### Stage 5 — Business Requirements and Schema Optimization

- Reviewed business requirements for collective bargaining intelligence.
- Prepared Business-to-Data Requirements Mapping.
- Conducted structured JSON schema gap analysis.
- Improved wage table interpretation and numerical relationships.
- Introduced canonical V2.0 structured JSON assembly.
- Added wage-specific ground truth evaluation and regression tests.
- Retained source clauses, tables and validation issues.

### Stage 6 — Multi-Document Validation

- Conducted initial evaluation of 17 sample PDFs across five document groups, including arbitration awards.
- Identified complex wage-table mapping, classification identity, numerical uncertainty and missing-field issues.
- Addressed nullable premium and benefit labels in the canonical schema while requiring review for missing labels (Step 4A).
- Preserved upstream quality and extraction diagnostics in canonical output (Step 4B).
- Regenerated the two documents whose initial Level 3 assembly failed; generation was reported successful for all 17 documents after targeted retries, not factual certification.

### Stage 7 — Development Baseline Stabilization (current stage)

- Removed temporary schema migration scripts and the duplicate canonical schema.
- Verified declared dependencies against the existing installed environment.
- Aligned API and CLI output with canonical V2.0; added CLI regression coverage.
- Update documentation, validate a fresh environment and complete Git/security checks before merging into `main`.

## 12. Testing and Accuracy

### Run regression tests

```cmd
python -m pytest -q
```

Latest reported local regression run (2026-12-31):

```text
210 passed
1 skipped
2 warnings
```

The existing warnings are a Starlette TestClient/httpx deprecation and an intentional duplicate ZIP member in an archive regression test. The suite includes canonical schema, reconciliation, quality propagation and CLI output/authorization/overwrite checks. Simulated extraction tests do not certify live cloud extraction accuracy.

### Run wage accuracy evaluation

```cmd
python tools/evaluate_wages.py tests/ground_truth/191106_2026_wages.json "storage\documents\191106_2026_55370fa1-313b-479f-abff-e8754590c32f\191106_2026_structured.json"
```

Reference agreement:

```text
Document: 191106_2026.pdf
Municipality: East Gwillimbury
Pages: 42
```

### Wage Extraction Accuracy Comparison

| Metric | Original | Improved reference run |
|---|---:|---:|
| Correct records | 15/21 | 21/21 |
| Unexpected records | 17 | 0 |
| Missing records | 6 | 0 |
| Precision | 46.88% | 100% |
| Recall | 71.43% | 100% |
| F1 score | 56.60% | 100% |

The wage evaluator checks:

- Job title.
- Effective date.
- Wage amount.
- Wage rate unit.
- Duplicate record counts.

These results apply only to the reference agreement and the evaluated wage fields. They do not establish complete structured JSON accuracy or performance across all agreements.

### Initial multi-document audit (before targeted Step 4A/4B fixes)

| Measure | Initial audit result |
|---|---:|
| PDFs | 17 |
| Level 1 quality: needs_review / failed | 11 / 6 |
| Level 1 to Level 2 non-empty text blocks retained | 14,557/14,557 |
| Tables retained | 150/150 |
| Source-cell counts retained | 4,474/4,474 |
| Initial Level 3 outputs available | 15/17 |
| Initial Level 3 outputs requiring review | 15/15 |

The two missing Level 3 outputs were subsequently regenerated after schema compatibility fixes. A targeted live rerun also checked quality diagnostic propagation. These are historical results, not a full rerun of all 17 documents against the latest 210-test baseline. Complex multi-year wage tables, department/grade/band associations, rate units and award metadata remain accuracy priorities. No corpus-wide factual accuracy percentage is established.

See `VALIDATION.md` for validation scope and evidence.

## 13. Output Quality and Limitations

- Review `quality_validation.status`, `category_status`, `issues`, available `extraction_diagnostics` and each record's `verification_status` before benchmarking.
- Check diagnostic fields such as `upstream_quality_status`, `overall_status`, `generation_status`, `failed_chunks`, `missing_critical_fields`, coverage and `source_pdf_available`. A schema-valid, completed output can still require manual review.
- Original PDF retention is configurable; when unavailable, do not treat source-level factual verification as complete.
- The current reference output has a `needs_review` quality status.
- Use `source_refs`, `sources`, `source_tables` and `contractual_clauses` to verify extracted facts against the original PDF.
- Schema validity does not establish factual accuracy.
- Missing or uncertain values must remain unverified.
- Unsupported table layouts, OCR uncertainty and unresolved conflicts require review.
- Adobe processes PDFs and OpenAI processes extracted content only with explicit authorization.
- The API is currently intended for local use and has no user authentication.
- Batch size and per-document LLM concurrency are configurable.
- Production-scale throughput has not been validated.

## 14. Current Project Status

| Component | Status |
|---|---|
| Adobe PDF API integration | Implemented |
| Level 1 extraction and normalization | Implemented |
| Level 2 content preservation | Implemented |
| Level 3 hybrid extraction | Implemented |
| Canonical V2.0 JSON assembly | Implemented |
| Source traceability | Implemented |
| Record validation and reconciliation | Implemented |
| Reference wage accuracy improvement | Completed |
| Reference regression testing | Completed |
| Initial multi-document evaluation | Completed for 17 samples; defects remain |
| Targeted schema and quality propagation fixes | Implemented and regression-tested |
| API and CLI canonical output | Implemented and regression-tested |
| Fresh environment and full final validation | Pending |
| Cross-sector factual validation | In progress |
| Overall business-field accuracy evaluation | Pending |
| Production-scale validation | Pending |
| RAG and vector database | Not implemented |
| Business intelligence dashboard | Future development |

## 15. Next Steps

1. Complete documentation, fresh-environment testing, representative live validation and final Git/security checks.
2. Merge the reviewed feature branch into `main` as a development baseline, not a production release.
3. Improve complex wage-table header/date/row mapping and classification identity, with source-cell reconciliation and generalized tests.
4. Expand ground truth and validate accuracy, completeness and source traceability across representative wage structures and business categories.
5. Address Level 1 OCR/content gaps and agreement versus arbitration award classification.
6. Re-evaluate the 17-document sample set after accuracy improvements; report quality, coverage and factual accuracy separately.
7. Evaluate scalability for processing 2,000+ PDFs, including throughput, costs, reliability and data handling.
8. Establish the foundation for future search, benchmarking and business intelligence capabilities.

## 16. Security and Confidentiality

- Never commit `.env` or API credentials.
- Use placeholder values in `.env.example`.
- Keep confidential agreements, extraction outputs, internal checkpoints and local storage outside version control.
- Explicit consent flags authorize cloud processing but are not authentication or a substitute for data-handling approvals. Keep the current API bound to localhost unless appropriate security controls are implemented.
- Maintain appropriate access controls for project repositories.
- Confirm document processing and reuse permissions before large-scale ingestion.

---

**Current development focus:** Reliable, accurate and scalable extraction of source-linked business information from collective bargaining agreements.

**Project stage:** Development baseline stabilization following initial multi-document evaluation; production readiness is not established.

**Future direction:** Collective agreement search, wage benchmarking, benefits comparison, trend analysis and bargaining intelligence.
