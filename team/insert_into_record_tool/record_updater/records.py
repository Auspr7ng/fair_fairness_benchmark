"""Update existing metric entries and coordinate validation and storage."""

from pathlib import Path

from ..record_storage import read_json, write_json
from ..record_validator import validate_metric, validate_record, validate_value


class MetricsRecord:
    """Manage a validated, independent copy of a metric record."""

    def __init__(self, record: dict[str, float | int | None]):
        self.record = validate_record(record)

    # Preserve the previous helper names without duplicating validation logic.
    _validate_metric = staticmethod(validate_metric)
    _validate_value = staticmethod(validate_value)

    def insert_into_record(self, metric: str, value: float | int):
        """Update an initialized metric with a validated value."""
        self._validate_metric(metric)
        self._validate_value(value)
        if metric not in self.record:
            raise KeyError(f"Metric {metric!r} is not initialized in the record")
        self.record[metric] = value
        return self.record

    def save_json(self, file_path: str | Path, overwrite: bool = False):
        """Save the record without accidentally overwriting an existing file."""
        write_json(self.record, file_path, overwrite=overwrite)

    @classmethod
    def load_json(cls, file_path: str | Path):
        """Read and validate a previously saved metrics record."""
        return cls(read_json(file_path))


def update_record_file(file_path: str | Path, metric: str, value: float | int) -> MetricsRecord:
    """Load the selected record, validate an update, and atomically save it."""
    record = MetricsRecord.load_json(file_path)
    record.insert_into_record(metric, value)
    record.save_json(file_path, overwrite=True)
    return record
