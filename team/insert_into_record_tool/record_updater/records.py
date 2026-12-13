"""Update existing metric entries and coordinate validation and storage."""

from pathlib import Path

from ..record_storage import read_json, write_json
from ..record_validator import (EVIDENCE_KEY, validate_evidence, validate_evidence_map,
                                validate_metric, validate_record, validate_value)


class MetricsRecord:
    """Manage a validated, independent copy of a metric record and its evidence.

    ``record`` maps metric names to values (``None`` while unresolved).
    ``evidence`` maps metric names to where each value was found (page, table,
    row, column, dataset, condition, quote, ...). A saved record that has
    evidence stores it under the reserved ``"__evidence__"`` key; records
    without evidence keep the original flat JSON form.
    """

    def __init__(self, record: dict[str, float | int | None], evidence: dict | None = None):
        if isinstance(record, dict) and EVIDENCE_KEY in record:
            record = dict(record)
            stored = record.pop(EVIDENCE_KEY)
            if evidence is None:
                evidence = stored
        self.record = validate_record(record)
        self.evidence = validate_evidence_map(evidence or {}, self.record)

    # Preserve the previous helper names without duplicating validation logic.
    _validate_metric = staticmethod(validate_metric)
    _validate_value = staticmethod(validate_value)

    def insert_into_record(self, metric: str, value: float | int, evidence: dict | None = None):
        """Update an initialized metric with a validated value (and its evidence).

        Everything is validated before anything changes. Supplied evidence
        replaces the stored evidence for that metric. If the value changes and
        no evidence is supplied, the old evidence is removed, because it
        described the previous value; an unchanged value keeps its evidence.
        """
        self._validate_metric(metric)
        self._validate_value(value)
        cleaned = validate_evidence(evidence) if evidence is not None else None
        if metric not in self.record:
            raise KeyError(f"Metric {metric!r} is not initialized in the record")
        previous = self.record[metric]
        self.record[metric] = value
        if cleaned:
            self.evidence[metric] = cleaned
        elif cleaned is not None or previous != value:
            self.evidence.pop(metric, None)
        return self.record

    def entries(self) -> dict[str, dict]:
        """Each metric's value together with its evidence, for readers and agents."""
        return {metric: {"value": value, **self.evidence.get(metric, {})}
                for metric, value in self.record.items()}

    def to_json_data(self) -> dict:
        data = dict(self.record)
        if self.evidence:
            data[EVIDENCE_KEY] = {m: dict(e) for m, e in self.evidence.items()}
        return data

    def save_json(self, file_path: str | Path, overwrite: bool = False):
        """Save the record without accidentally overwriting an existing file."""
        write_json(self.to_json_data(), file_path, overwrite=overwrite)

    @classmethod
    def load_json(cls, file_path: str | Path):
        """Read and validate a previously saved metrics record."""
        return cls(read_json(file_path))


def update_record_file(file_path: str | Path, metric: str, value: float | int,
                       evidence: dict | None = None) -> MetricsRecord:
    """Load the selected record, validate an update, and atomically save it.

    The value and its evidence are written in one atomic replacement, so a
    reader never sees a new value with the old value's evidence.
    """
    record = MetricsRecord.load_json(file_path)
    record.insert_into_record(metric, value, evidence)
    record.save_json(file_path, overwrite=True)
    return record
