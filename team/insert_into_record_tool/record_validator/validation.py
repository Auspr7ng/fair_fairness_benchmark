"""Shared validation for metric names, numeric updates, and initial records."""

import math


def validate_metric(metric: str) -> None:
    """Require an existing metric's name to be nonempty text."""
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("Metric must be a non-empty string.")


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
