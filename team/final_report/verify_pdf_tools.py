"""Download/check the five test PDFs and reproduce the rule-only tool results.

Run from anywhere with ``python team/final_report/verify_pdf_tools.py --download``.
PDFs are kept outside Git because the repository ignores *.pdf.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

from team.eval_metrics_tool.metric_extractor import extract_paper  # noqa: E402
from team.eval_metrics_tool.metric_selector import select_metrics  # noqa: E402
from team.initialize_metrics_record_tool import initialize_metrics_record  # noqa: E402


def prepare_papers(folder: Path, download: bool = False) -> list[dict]:
    sources = json.loads((HERE / "paper_sources.json").read_text())
    folder.mkdir(parents=True, exist_ok=True)
    for source in sources:
        path = folder / source["file"]
        if not path.exists() and download:
            with urllib.request.urlopen(source["url"], timeout=60) as response:
                path.write_bytes(response.read())
        if not path.exists():
            raise FileNotFoundError(f"Missing {path}; pass --download")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != source["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {path.name}: {actual}")
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--papers-dir", type=Path, default=HERE / "papers")
    parser.add_argument("--download", action="store_true", help="Download official publisher PDFs")
    args = parser.parse_args()
    sources = prepare_papers(args.papers_dir, args.download)
    expected = {p["pdf"]: p for p in json.loads((HERE / "tool_results.json").read_text())["papers"]}
    all_match = True
    for source in sources:
        pdf = source["file"]
        path = args.papers_dir / pdf
        selected = select_metrics(extract_paper(str(path)), top_k=5, use_llm=False)
        record = initialize_metrics_record(str(path), selected.names)
        matches = selected.names == expected[pdf]["names"] and record == expected[pdf]["record"]
        all_match &= matches
        print(json.dumps({"pdf": pdf, "source": selected.source, "metrics": selected.names,
                          "record": record, "matches_saved_result": matches}, ensure_ascii=False))
    return 0 if all_match else 1


if __name__ == "__main__":
    raise SystemExit(main())
