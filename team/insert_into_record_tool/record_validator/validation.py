"""Shared validation for metric names, numeric updates, initial records, and evidence."""

import math

# Reserved top-level key under which a saved record keeps each value's evidence.
# Records saved without evidence keep the original flat {"metric": value} form.
EVIDENCE_KEY = "__evidence__"

# Evidence fields and their types. "page" is a positive integer; the rest are text.
EVIDENCE_FIELDS = {
    "source": str,     # paper file name or identifier
    "method": str,     # "location", "table", "text", "agent correction", ...
    "page": int,
    "table": str,      # "Table 2"
    "row": str,        # row label, e.g. "Ours"
    "column": str,     # column header, e.g. "Adult / Acc"
    "dataset": str,
    "condition": str,  # experimental condition, e.g. "sensitive attribute: race"
    "group": str,      # group row of a table
    "caption": str,
    "quote": str,      # verbatim supporting text
    "section": str,
    "note": str,
}
_MAX_TEXT = 1000


def validate_metric(metric: str) -> None:
    """Require an existing metric's name to be nonempty text."""
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("Metric must be a non-empty string.")
    if metric == EVIDENCE_KEY:
        raise ValueError(f"{EVIDENCE_KEY!r} is reserved for evidence and cannot be a metric name.")


def validate_value(value: float | int) -> None:
    """Require a finite number, excluding booleans and numeric strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("Metric value must be numeric.")
    if not math.isfinite(value):
        raise ValueError("Metric value must be finite.")


def validate_record(record: dict[str, float | int | None]) -> dict[str, float | int | None]:
    """Validate and copy a record; None is allowed for unresolved entries."""
    if not isinstance(record, dict):
        raise TypeError("Record must be a dictionary.")
    result = {}
    for metric, value in record.items():
        validate_metric(metric)
        if value is not None:
            validate_value(value)
        result[metric] = value
    return result


def validate_evidence(evidence: dict) -> dict:
    """Validate one value's evidence and return a cleaned copy without empty fields.

    Unknown fields, wrong types, non-positive pages, and over-long text are
    rejected so a record never stores evidence that later readers misread.
    """
    if not isinstance(evidence, dict):
        raise TypeError("Evidence must be a dictionary.")
    unknown = set(evidence) - EVIDENCE_FIELDS.keys()
    if unknown:
        raise ValueError(f"Unknown evidence fields: {sorted(map(str, unknown))}; "
                         f"allowed: {sorted(EVIDENCE_FIELDS)}")
    cleaned = {}
    for key, value in evidence.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        expected = EVIDENCE_FIELDS[key]
        if expected is int:
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"Evidence field {key!r} must be a positive integer.")
            cleaned[key] = value
        else:
            if not isinstance(value, str):
                raise TypeError(f"Evidence field {key!r} must be text.")
            text = " ".join(value.split())
            if len(text) > _MAX_TEXT:
                raise ValueError(f"Evidence field {key!r} exceeds {_MAX_TEXT} characters.")
            cleaned[key] = text
    return cleaned


def validate_evidence_map(evidence: dict, record: dict) -> dict:
    """Validate {metric: evidence} for metrics that exist in ``record``."""
    if not isinstance(evidence, dict):
        raise TypeError("Evidence must map metric names to evidence dictionaries.")
    result = {}
    for metric, item in evidence.items():
        validate_metric(metric)
        if metric not in record:
            raise KeyError(f"Evidence given for metric {metric!r}, which is not in the record")
        cleaned = validate_evidence(item)
        if cleaned:
            result[metric] = cleaned
    return result
