"""Generate Level 3 from an existing Level 2 file without re-extracting the PDF."""
import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from app.services.domain_extractor import DomainExtractor


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("content_json", type=Path)
    parser.add_argument("--pdf-name", required=True, help="Original uploaded PDF filename")
    parser.add_argument("--output-dir", type=Path, default=Path("storage/level3"))
    parser.add_argument("--authorize-openai", action="store_true", required=True)
    parser.add_argument("--upstream-quality", default="not_checked")
    args = parser.parse_args()
    load_dotenv()
    name = Path(args.pdf_name.replace("\\", "/")).name
    if Path(name).suffix.lower() != ".pdf":
        parser.error("--pdf-name must end in .pdf")
    target = args.output_dir / f"{Path(name).stem}_structured.json"
    if target.exists():
        parser.error(f"{target} already exists; choose a new output directory")
    content = json.loads(args.content_json.read_text(encoding="utf-8-sig"))
    checkpoints = args.output_dir / f".checkpoints_{Path(name).stem}"
    result = DomainExtractor(checkpoint_dir=checkpoints).extract(content, name, args.upstream_quality)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as handle:  # never replace a prior result
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
    print(target)


if __name__ == "__main__":
    main()
