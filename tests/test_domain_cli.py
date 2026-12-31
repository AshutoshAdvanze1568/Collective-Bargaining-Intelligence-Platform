"""Regression tests for canonical Level 3 CLI output."""

import json
import sys

import pytest

from app.services import domain_cli
from app.services.domain_assembler import DomainAssembler


def test_cli_persists_canonical_v2(monkeypatch, tmp_path):
    content_path = tmp_path / "content.json"
    content_path.write_text("{}", encoding="utf-8")
    output_dir = tmp_path / "output"

    class FakeExtractor:
        def __init__(self, checkpoint_dir):
            self.checkpoint_dir = checkpoint_dir

        def extract(self, content, name, quality):
            assert content == {}
            assert name == "fixture.pdf"
            assert quality == "failed"

            return {
                "schema_version": "1.1",
                "agreement_metadata": {
                    "agreement_id": "cli-fixture"
                },
                "benefits": [],
                "quality_validation": {
                    "overall_status": "incomplete",
                    "generation_status": "completed"
                }
            }

    monkeypatch.setattr(
        domain_cli, "DomainExtractor", FakeExtractor
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "domain_cli",
            str(content_path),
            "--pdf-name", "fixture.pdf",
            "--output-dir", str(output_dir),
            "--authorize-openai",
            "--upstream-quality", "failed"
        ]
    )

    domain_cli.main()

    target = output_dir / "fixture_structured.json"
    assert target.exists()

    result = json.loads(
        target.read_text(encoding="utf-8")
    )

    assert result["schema_version"] == "2.0"

    quality = result["quality_validation"]
    diagnostics = quality["extraction_diagnostics"]

    assert quality["status"] == "needs_review"
    assert diagnostics["upstream_quality_status"] == "failed"
    assert diagnostics["source_pdf_available"] is False

    DomainAssembler().validate(result)

    assert len(list(output_dir.glob("*.json"))) == 1

    # Existing output must not be overwritten.
    original = target.read_bytes()

    with pytest.raises(SystemExit):
        domain_cli.main()

    assert target.read_bytes() == original


def test_cli_requires_openai_authorization(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "domain_cli",
            str(tmp_path / "content.json"),
            "--pdf-name", "fixture.pdf"
        ]
    )

    with pytest.raises(SystemExit) as exc:
        domain_cli.main()

    assert exc.value.code == 2