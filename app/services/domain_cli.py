"""Generate canonical Level 3 V2.0 JSON from an existing Level 2 file."""

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from app.services.domain_assembler import DomainAssembler
from app.services.domain_extractor import DomainExtractor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("content_json", type=Path)
    parser.add_argument(
        "--pdf-name",
        required=True,
        help="Original uploaded PDF filename"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("storage/level3")
    )
    parser.add_argument(
        "--authorize-openai",
        action="store_true",
        required=True
    )
    parser.add_argument(
        "--upstream-quality",
        default="not_checked"
    )

    args = parser.parse_args()
    load_dotenv()

    name = Path(args.pdf_name.replace("\\", "/")).name

    if Path(name).suffix.lower() != ".pdf":
        parser.error("--pdf-name must end in .pdf")

    target = args.output_dir / f"{Path(name).stem}_structured.json"

    if target.exists():
        parser.error(
            f"{target} already exists; choose a new output directory"
        )

    content = json.loads(
        args.content_json.read_text(encoding="utf-8-sig")
    )

    checkpoints = (
        args.output_dir / f".checkpoints_{Path(name).stem}"
    )

    # Generate internal Level 3 extraction.
    extracted = DomainExtractor(
        checkpoint_dir=checkpoints
    ).extract(
        content,
        name,
        args.upstream_quality
    )

    # Preserve available extraction diagnostics.
    report = extracted["quality_validation"]
    report["upstream_quality_status"] = args.upstream_quality
    report["source_pdf_available"] = False

    # Convert and validate canonical V2.0 output.
    result = DomainAssembler().assemble(extracted)

    # Serialize before creating the output file.
    payload = json.dumps(
        result,
        ensure_ascii=False,
        indent=2,
        allow_nan=False
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)

    # Persist only canonical V2.0 JSON.
    with target.open("x", encoding="utf-8") as handle:
        handle.write(payload)

    print(f"Output: {target}")
    print(f"Schema version: {result['schema_version']}")
    print(
        f"Quality status: "
        f"{result['quality_validation']['status']}"
    )


if __name__ == "__main__":
    main()