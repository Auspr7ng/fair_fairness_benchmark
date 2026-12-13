"""LangChain tools bound to one explicitly selected metric record."""

import json
from pathlib import Path

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from team.insert_into_record_tool import MetricsRecord, update_record_file


class MetricEvidenceInput(BaseModel):
    """Where a value is reported in the paper. Give the fields you used."""
    model_config = ConfigDict(extra="forbid")

    page: StrictInt | None = Field(None, ge=1, description="Page number of the value")
    table: str | None = Field(None, description='Table label, e.g. "Table 2"')
    row: str | None = Field(None, description='Table row label, e.g. "Ours"')
    column: str | None = Field(None, description='Table column header, e.g. "Adult / Acc"')
    dataset: str | None = Field(None, description="Dataset of the result")
    condition: str | None = Field(None, description="Experimental condition, e.g. a sensitive attribute")
    quote: str | None = Field(None, description="Verbatim text from the paper that states the value")
    note: str | None = Field(None, description="Why the value was corrected")


def create_record_tools(record_path: str | Path):
    """Return read/update tools that cannot choose a different record path."""
    selected = Path(record_path).expanduser().resolve(strict=True)
    MetricsRecord.load_json(selected)  # Fail before starting the agent if invalid.

    @tool
    def show_current_record() -> str:
        """Show metric names, current values, and where each value was found.

        "metrics" maps names to values; "evidence" gives each value's source
        location (page, table, row, column, dataset, condition, quote) when known,
        so the value can be checked against the paper.
        """
        try:
            record = MetricsRecord.load_json(selected)
            return json.dumps({"record": selected.name, "metrics": record.record,
                               "evidence": record.evidence})
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return json.dumps({"record": selected.name, "error": str(exc)})

    @tool
    def update_metric(metric: str, value: StrictFloat,
                      evidence: MetricEvidenceInput | None = None) -> str:
        """Set an existing metric to a supplied numeric value in the selected record.

        When correcting an extracted value, also pass ``evidence`` saying where
        the paper reports it; value and evidence are saved together. Without
        evidence, a changed value's old evidence is removed.
        """
        try:
            supplied = None
            if evidence is not None:
                supplied = {k: v for k, v in evidence.model_dump().items() if v is not None}
                supplied.setdefault("method", "agent update")
            record = update_record_file(selected, metric, value, supplied)
            updated = {"metric": metric, "value": record.record[metric]}
            if metric in record.evidence:
                updated["evidence"] = record.evidence[metric]
            return json.dumps({"record": selected.name, "updated": updated,
                               "metrics": record.record})
        except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return json.dumps({"record": selected.name, "error": str(exc)})

    update_metric.handle_validation_error = "Error: value must be a number, not a boolean or string."
    return [show_current_record, update_metric]


# Compatibility entry point for existing callers. The agent registers only the
# selected-record factory's tools; validation and persistence live there.
REPO_ROOT = Path(__file__).resolve().parents[2]
RECORD_PATH = REPO_ROOT / "metrics_record.json"


@tool
def update_metric_record(metric: str, value: StrictFloat) -> str:
    """Compatibility tool: update a metric in the default repository record."""
    try:
        _, update = create_record_tools(RECORD_PATH)
        result = json.loads(update.invoke({"metric": metric, "value": value}))
    except FileNotFoundError:
        return "Error: No active metrics record exists."
    except (TypeError, ValueError, OSError) as error:
        return f"Error: {error}"
    if "error" in result:
        return f"Error: {result['error']}"
    return f"Successfully updated {metric} to {value}."


update_metric_record.handle_validation_error = "Error: value must be a number, not a boolean or string."
