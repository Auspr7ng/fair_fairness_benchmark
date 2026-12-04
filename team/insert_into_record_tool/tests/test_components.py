"""Boundary checks for record validation, storage failures, and compatibility."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from team.insert_into_record_tool import MetricsRecord, update_record_file
from team.insert_into_record_tool.record_storage import read_json, write_json
from team.insert_into_record_tool.record_validator import validate_record


class TestRecordComponents(unittest.TestCase):
    def test_original_imports_still_resolve_to_the_same_implementation(self):
        from team.insert_into_record_tool.insert_into_record import (
            MetricsRecord as OriginalRecord,
            update_record_file as original_update,
        )

        self.assertIs(OriginalRecord, MetricsRecord)
        self.assertIs(original_update, update_record_file)

    def test_validation_copies_record_and_allows_unresolved_entries(self):
        supplied = {"Accuracy": 92, "F1": None}
        validated = validate_record(supplied)
        self.assertEqual(validated, supplied)
        self.assertIsNot(validated, supplied)
        record = MetricsRecord(supplied)
        self.assertIs(record.insert_into_record("F1", 0.87), record.record)
        self.assertIsNone(supplied["F1"])

    def test_invalid_records_are_rejected_before_use(self):
        cases = [
            ([], TypeError),
            ({"": 1}, ValueError),
            ({1: 0.5}, ValueError),
            ({"F1": True}, TypeError),
            ({"F1": "0.87"}, TypeError),
            ({"F1": float("inf")}, ValueError),
        ]
        for supplied, error in cases:
            with self.subTest(record=supplied):
                with self.assertRaises(error):
                    validate_record(supplied)

    def test_failed_storage_operations_preserve_destination_and_clean_temporary_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.json"
            write_json({"F1": None}, path)
            original = path.read_bytes()
            for operation in ("fsync", "replace", "link"):
                with self.subTest(operation=operation):
                    with patch(f"team.insert_into_record_tool.record_storage.storage.os.{operation}",
                               side_effect=OSError("simulated disk failure")):
                        with self.assertRaises(OSError):
                            write_json({"F1": 0.87}, path, overwrite=operation != "link")
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(set(Path(folder).iterdir()), {path})

    def test_failed_serialization_creates_no_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.json"
            with self.assertRaises(ValueError):
                write_json({"F1": float("nan")}, path)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_existing_record_is_preserved_when_overwrite_is_disabled(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "record.json"
            write_json({"F1": None}, path)
            with self.assertRaises(FileExistsError):
                write_json({"F1": 0.87}, path)
            self.assertEqual(read_json(path), {"F1": None})
            self.assertEqual(set(Path(folder).iterdir()), {path})


if __name__ == "__main__":
    unittest.main()
