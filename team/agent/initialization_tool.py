"""Initialization tool bound to the record explicitly selected at startup."""
import json
from langchain_core.tools import tool
from team.paper_pipeline import run_pipeline
from team.eval_metrics_tool.pdf_reader import PDFReadError


def create_initialization_tool(record_path):
    @tool
    def initialize_current_record(pdf_path: str, metrics: list[str], row_label: str | None = None,
                                  dataset: str | None = None, condition: str | None = None,
                                  locations: dict[str, dict] | None = None) -> str:
        """Replace the selected record from paper evidence only when explicitly requested.

        Supply names found by find_eval_metrics, and pass its "locations" (or
        locations you verified: page, table, row, column, dataset, condition,
        quote) so each value is read directly from that place. Optional
        row_label, dataset, and condition select one result in multi-result
        tables. Unresolved values remain null, with the reason in "unresolved".
        """
        try:
            return json.dumps(run_pipeline(pdf_path, record_path, metrics=metrics,
                                           row_label=row_label, dataset=dataset,
                                           condition=condition, locations=locations,
                                           overwrite=True), ensure_ascii=False)
        except (OSError, ValueError, TypeError, KeyError, PDFReadError) as exc:
            return json.dumps({'record': str(record_path), 'error': str(exc)})
    return initialize_current_record
