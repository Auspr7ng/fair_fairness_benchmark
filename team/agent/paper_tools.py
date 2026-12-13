"""LangChain tool that lists the evaluation metrics a paper PDF reports."""

import json
from pathlib import Path

from langchain_core.tools import tool

from team.eval_metrics_tool.metric_extractor import extract_paper
from team.eval_metrics_tool.metric_selector import select_metrics
from team.eval_metrics_tool.pdf_reader import PDFReadError


@tool
def find_eval_metrics(pdf_path: str, top_k: int = 5) -> str:
    """List the main evaluation metrics a research paper PDF reports, most important first.

    Returns the names, where each is reported ("locations": page, table, row,
    column, quote), and any rejected model suggestions with the reason.

    Args:
        pdf_path: Path to the paper's PDF file.
        top_k: Maximum number of metric names to return.
    """
    try:
        if top_k < 1:
            raise ValueError("top_k must be >= 1")
        content = extract_paper(pdf_path)
    except (FileNotFoundError, PDFReadError, ValueError) as exc:
        return json.dumps({"pdf": pdf_path, "error": str(exc)})

    selection = select_metrics(content, top_k)
    result = {"pdf": Path(pdf_path).name, "source": selection.source,
              "metrics": selection.names}
    # Verified source locations let initialize_current_record read each value
    # directly, and let the agent check a stored value against the paper.
    locations = {name: where for name, where in selection.locations.items() if where}
    if locations:
        result["locations"] = locations
    if selection.rejections:
        result["rejected"] = [{"name": r.name, "reason": r.reason} for r in selection.rejections]
    if selection.reason:
        result["note"] = selection.reason
    return json.dumps(result, ensure_ascii=False)
