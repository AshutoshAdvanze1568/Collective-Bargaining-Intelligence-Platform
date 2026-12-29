# Collective agreement extraction API

Three levels: Level 1 (Adobe Extract, `_adobe.json`), Level 2 (content only, `_content_only.json`),
Level 3 (source-linked structured facts, `_structured.json`). No RAG, embeddings or database.

## Setup (Python 3.11+)

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements-dev.txt
copy .env.example .env
```

Set `PDF_SERVICES_CLIENT_ID`, `PDF_SERVICES_CLIENT_SECRET` and `OPENAI_API_KEY` in `.env`.

**Upgrading:** keep your `.venv` and `storage`; replace `app`, `tests`, `tools`. Delete
`app/services/storage_service01.py` and `tests/domain_extractor.py` if they remain. Check your `.env`:
set `LEVEL3_MODEL=gpt-6-luna` (an old `gpt-4.1-mini` line would override the new default).

## Run

```cmd
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Swagger: http://127.0.0.1:8000/docs. In `POST /api/v1/extract` set `authorize_adobe_processing=true`,
`authorize_level3_processing=true`, `metadata_only=true`, then open the returned `structured_url`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/extract`, `/api/v1/extract/batch` | Upload one or several PDFs |
| GET | `/api/v1/documents/{id}` (`/content`, `/structured`, plus `/download`) | Read stored output |
| POST | `/api/v1/documents/{id}/structured` | **New.** Re-run Level 3 without Adobe; `replace=true` keeps the old file as `.v<n>.json` |

## Level 3 from a Level 2 file

```cmd
python -m app.services.domain_cli "storage\...\Name_content_only.json" --pdf-name "Name.pdf" ^
  --output-dir storage\level3 --authorize-openai --upstream-quality needs_review
```

A Level 2 file written by the previous release has no quality block or suspect-page list. Level 2 is
rebuilt only when a PDF is extracted again; the API route takes what it can from Level 1.

## Recover earlier rejected records (no model calls, no cost)

```cmd
python -m app.services.record_recovery old_structured.json content_only.json --output replay.json
```

## Test and measure

```cmd
python -m pytest -q
python -m tools.evaluate Name_structured.json reference.json
```

`reference.json` is checked by hand against the PDF, for example:

```json
{"wages": [{"job_title": "Clerk", "effective_date": "2025-01-01", "rate": 25.75}],
 "benefits": [{"category": "vision", "coverage_amount": 400}]}
```

## Reading the result

- Use only records with `approved_for_benchmarking: true` for comparisons. Approval means the automated
  checks passed; it does not prove the value was interpreted correctly.
- `quality_validation.overall_status`: `incomplete`, `requires_review` or `automated_checks_passed`.
- `category_coverage`: `extracted`, `requires_verification`, `conflicting`, `not_extracted`, `not_found`.
  `not_found` means no keyword signal, not that the agreement has no such entitlement.
- `suspect_numeric_pages`: amounts there are never auto-approved. **This includes every scanned page with
  amounts**, because there is no second OCR engine to confirm them.
- If some model requests fail, the file is saved as `incomplete`. Re-run with `replace=true`; finished
  chunks are reused from checkpoints.

## Limits

One Level 3 run is bounded by `LEVEL3_MAX_CONCURRENCY`; the limit is per document, not global. Rate limits
are handled by retry and pause, not by token-per-minute pacing. Wage grids with layouts the parser does not
recognize are sent to the model and always require review. The API is for localhost: it has no user
authentication. Stored JSON (and `source.pdf` if enabled) contains agreement content.
