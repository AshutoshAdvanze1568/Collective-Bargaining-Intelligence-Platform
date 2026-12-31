"""Level 3 orchestration: source-grounded extraction that never modifies Level 1 or 2."""
import asyncio
import hashlib
import json
import logging
import shutil
from pathlib import Path
from time import perf_counter

from app.config import Level3Settings
from app.services.domain_merger import merge
from app.services.domain_prompt import build_system_prompt
from app.services.domain_schema import CATEGORIES, DomainDocument, response_schema
from app.services.domain_segmenter import Chunk, segment, split_chunk
from app.services.domain_validator import Rejection, validate
from app.services.extraction_quality import build_report
from app.services.llm_client import DomainExtractionError, FatalModelError, OpenAIClient, TruncatedOutput
from app.services.source_index import SourceError, SourceIndex, build_index
from app.services.wage_extractor import (
    WageParse,
    extract_wages,
    build_wage_cell_index,
)

logger = logging.getLogger(__name__)
__all__ = ["DomainExtractionError", "DomainExtractor"]


class _Run:
    """State of one document extraction."""

    def __init__(self, index: SourceIndex) -> None:
        self.index = index
        self.wage_cell_index: dict | None = None
        self.accepted: list[tuple[str, dict]] = []
        self.rejected: list[dict] = []
        self.warnings: list[str] = []
        self.failed: list[dict] = []
        self.processed: set[str] = set()
        self.usage = {
            "llm_calls": 0,
            "cached_chunks": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def check(
        self, candidate: dict, chunk: Chunk | None = None
    ) -> Rejection | None:
        try:
            allowed = chunk.unit_ids if chunk else None
            primary = {u.sid for u in chunk.primary} if chunk else None

            record = validate(
                self.index,
                candidate,
                allowed,
                primary,
                wage_cell_index=self.wage_cell_index,
            )
        except Rejection as rejection:
            return rejection

        self.accepted.append((candidate["category"], record))
        return None

    def check(self, candidate: dict, chunk: Chunk | None = None) -> Rejection | None:
        try:
            allowed = chunk.unit_ids if chunk else None
            primary = {u.sid for u in chunk.primary} if chunk else None
            record = validate(self.index, candidate, allowed, primary)
        except Rejection as rejection:
            return rejection
        self.accepted.append((candidate["category"], record))
        return None


class DomainExtractor:
    def __init__(self, settings: Level3Settings | None = None, client=None,
                 checkpoint_dir: Path | None = None) -> None:
        self.settings = settings or Level3Settings.from_env()
        self.client = client or OpenAIClient(self.settings)
        self.checkpoint_dir = checkpoint_dir if self.settings.enable_checkpoints else None

    def extract(self, content: dict, filename: str, upstream_quality: str = "not_checked") -> dict:
        """Blocking entry point; call from a worker thread, not from the event loop."""
        return asyncio.run(self.extract_async(content, filename, upstream_quality))

    async def extract_async(self, content: dict, filename: str, upstream_quality: str = "not_checked") -> dict:
        started = perf_counter()
        try:
            index = build_index(content)
        except SourceError as exc:
            raise DomainExtractionError(str(exc)) from exc
        run = _Run(index)
        timings = {"indexing": perf_counter() - started}

        mark = perf_counter()
        wages = extract_wages(index) if self.settings.enable_wage_parser else WageParse()

        if self.settings.enable_wage_parser:
            run.wage_cell_index = build_wage_cell_index(wages)

        run.warnings.extend(wages.warnings)
        for candidate in wages.candidates:
            rejection = run.check(candidate)
            if rejection:
                run.rejected.append(self._rejected(candidate, rejection, "wage_parser"))
        run.processed |= {u.sid for u in index.units if u.table_id in wages.mapped_tables}
        timings["wage_parser"] = perf_counter() - mark

        mark = perf_counter()
        chunks = segment(index, self.settings.target_chunk_tokens, wages.mapped_tables)
        limiter = asyncio.Semaphore(self.settings.max_concurrency)
        recovered = 0
        async with self.client:
            groups = await asyncio.gather(*(self._extract_chunk(run, c, limiter) for c in chunks))
            retry: list[tuple[Chunk, list[dict]]] = []
            for chunk, output in (pair for group in groups for pair in group):  # document order
                run.warnings.extend(str(w)[:1000] for w in output.get("warnings", []))
                failures = []
                for candidate in output.get("records", []):
                    rejection = run.check(candidate, chunk)
                    if rejection:
                        failures.append(self._rejected(candidate, rejection, "extraction"))
                run.rejected.extend(failures)
                if failures:
                    retry.append((chunk, failures))
            if self.settings.enable_record_recovery and retry:
                before = len(run.accepted)
                await asyncio.gather(*(self._recover(run, c, f, limiter) for c, f in retry))
                recovered = len(run.accepted) - before
        timings["model_and_validation"] = perf_counter() - mark
        if run.failed and not any(groups):
            raise DomainExtractionError(f"All model requests failed: {run.failed[0]['reason']}")

        mark = perf_counter()
        document = self._assemble(run, filename, upstream_quality, content, wages, chunks, recovered)
        timings["merge_and_report"] = perf_counter() - mark
        timings["total"] = perf_counter() - started
        report = document["quality_validation"]
        report["stage_timings_seconds"] = {k: round(v, 3) for k, v in timings.items()}
        if self.checkpoint_dir and not run.failed:
            shutil.rmtree(self.checkpoint_dir, ignore_errors=True)
        logger.info("Level 3 finished pages=%d approved=%d review=%d rejected=%d calls=%d status=%s",
                    len(index.page_numbers), report["approved_record_count"], report["records_requiring_review"],
                    report["rejected_record_count"], run.usage["llm_calls"], report["overall_status"])
        return document

    @staticmethod
    def _rejected(candidate, rejection: Rejection, stage: str) -> dict:
        return {"kind": rejection.kind, "reason": rejection.reason, "stage": stage, "candidate": candidate}

    async def _ask(self, run: _Run, user: str, categories: tuple[str, ...],
                   limiter: asyncio.Semaphore) -> dict:
        system, schema = build_system_prompt(categories), response_schema(categories)
        path = None
        if self.checkpoint_dir:
            digest = hashlib.sha256(json.dumps([self.settings.model, self.settings.reasoning_effort,
                                                system, user, schema]).encode()).hexdigest()
            path = self.checkpoint_dir / f"{digest}.json"
            if path.is_file():
                try:
                    output = json.loads(path.read_text(encoding="utf-8"))
                    run.usage["cached_chunks"] += 1
                    return output
                except (OSError, ValueError):
                    logger.warning("Ignoring unreadable Level 3 checkpoint")
        async with limiter:
            output, usage = await self.client.complete(system, user, schema)
        run.usage["llm_calls"] += 1
        run.usage["input_tokens"] += usage.get("prompt_tokens", 0)
        run.usage["output_tokens"] += usage.get("completion_tokens", 0)
        if not isinstance(output, dict) or not isinstance(output.get("records"), list):
            raise DomainExtractionError("Model did not return a records array")
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(output), encoding="utf-8")
            temporary.replace(path)
        return output

    async def _extract_chunk(self, run: _Run, chunk: Chunk,
                             limiter: asyncio.Semaphore) -> list[tuple[Chunk, dict]]:
        try:
            output = await self._ask(run, chunk.render(), chunk.categories, limiter)
        except FatalModelError:
            raise
        except TruncatedOutput as exc:
            halves = split_chunk(run.index, chunk)
            if halves:
                results = await asyncio.gather(*(self._extract_chunk(run, h, limiter) for h in halves))
                return [pair for group in results for pair in group]
            return self._failed(run, chunk, exc)
        except DomainExtractionError as exc:
            return self._failed(run, chunk, exc)
        run.processed |= {u.sid for u in chunk.primary}
        return [(chunk, output)]

    @staticmethod
    def _failed(run: _Run, chunk: Chunk, exc: Exception) -> list:
        run.failed.append({"pages": sorted({u.page for u in chunk.primary}), "categories": list(chunk.categories),
                           "reason": str(exc)[:300]})
        return []

    async def _recover(self, run: _Run, chunk: Chunk, failures: list[dict], limiter: asyncio.Semaphore) -> None:
        """One bounded correction request for a chunk's rejected candidates."""
        items = [{"record": f["candidate"], "error": f["reason"][:300]} for f in failures]
        user = (f"{chunk.render()}\n\nCORRECT THESE REJECTED RECORDS using only the lines above. "
                f"Omit any that the lines do not support.\n{json.dumps(items, ensure_ascii=False)}")
        for failure in failures:
            failure["recovery_attempted"] = True
        try:
            output = await self._ask(run, user, chunk.categories, limiter)
        except DomainExtractionError as exc:
            run.warnings.append(f"Record recovery request failed: {exc}")
            return
        for candidate in output["records"]:
            if isinstance(candidate, dict):
                run.check({**candidate, "origin": "llm_recovery"}, chunk)

    def _assemble(self, run: _Run, filename: str, upstream_quality: str, content: dict, wages: WageParse,
                  chunks: list[Chunk], recovered: int) -> dict:
        index = run.index
        merged = merge(index, run.accepted)
        if upstream_quality != "passed":
            run.warnings.append(f"Upstream PDF extraction quality: {upstream_quality}")
        if content.get("unassigned_content"):
            run.warnings.append("Unassigned Level 2 content has no page and was not extracted")
        routed = {c for chunk in chunks for c in chunk.categories}
        if wages.candidates:
            routed |= {"wages", "job_classifications"}
        report = build_report(
            index, merged, routed=routed & set(CATEGORIES), failed_chunks=run.failed, rejected=run.rejected,
            recovered=recovered, warnings=run.warnings, upstream_quality=upstream_quality,
            processed_units=run.processed, wage_tables=(len(wages.mapped_tables), len(wages.unmapped_tables)))
        report.update(run.usage, model=self.settings.model, estimated_cost_usd=round(
            (run.usage["input_tokens"] * self.settings.input_cost_per_million
             + run.usage["output_tokens"] * self.settings.output_cost_per_million) / 1_000_000, 6))
        merged.metadata.update(agreement_id=Path(filename.replace("\\", "/")).stem, source_document=filename,
                               total_pages=len(index.page_numbers))
        document = DomainDocument.model_validate({
            **merged.records, "agreement_metadata": merged.metadata, "bargaining_unit": merged.bargaining_unit,
            "contractual_clauses": index.clauses, "source_tables": index.tables, "quality_validation": report})
        return document.model_dump(mode="json", exclude_none=False)
