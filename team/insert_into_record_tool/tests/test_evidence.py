"""Values and their supporting evidence are read, updated, and saved together."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from team.insert_into_record_tool import MetricsRecord, update_record_file
from team.insert_into_record_tool.langchain_tool import create_record_tools
from team.insert_into_record_tool.record_validator import EVIDENCE_KEY, validate_evidence

REPO = Path(__file__).resolve().parents[3]
SOURCE = {"source": "paper.pdf", "method": "location", "page": 6, "table": "Table 2",
          "row": "Ours", "column": "Adult / Acc", "dataset": "Adult"}


class EvidenceRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "record.json"

    def test_flat_records_are_unchanged_on_disk(self):
        MetricsRecord({"Accuracy": 92.0, "F1": None}).save_json(self.path)
        self.assertEqual(json.loads(self.path.read_text()), {"Accuracy": 92.0, "F1": None})

    def test_evidence_round_trips_and_readers_see_values_with_locations(self):
        MetricsRecord({"Accuracy": 84.9, "F1": None}, evidence={"Accuracy": SOURCE}).save_json(self.path)
        loaded = MetricsRecord.load_json(self.path)
        self.assertEqual(loaded.record, {"Accuracy": 84.9, "F1": None})
        self.assertEqual(loaded.evidence, {"Accuracy": SOURCE})
        self.assertEqual(loaded.entries()["Accuracy"], {"value": 84.9, **SOURCE})
        self.assertEqual(loaded.entries()["F1"], {"value": None})

    def test_correction_updates_value_and_evidence_atomically(self):
        MetricsRecord({"Accuracy": 85.1}, evidence={"Accuracy": SOURCE}).save_json(self.path)
        fixed = {"page": 6, "table": "Table 2", "row": "Ours", "column": "COMPAS / Acc",
                 "note": "row was misread"}
        record = update_record_file(self.path, "Accuracy", 65.8, fixed)
        self.assertEqual(record.evidence["Accuracy"], fixed)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["Accuracy"], 65.8)
        self.assertEqual(saved[EVIDENCE_KEY]["Accuracy"]["column"], "COMPAS / Acc")

    def test_changed_value_without_evidence_drops_stale_evidence(self):
        record = MetricsRecord({"Accuracy": 85.1}, evidence={"Accuracy": SOURCE})
        record.insert_into_record("Accuracy", 85.1)
        self.assertIn("Accuracy", record.evidence)  # unchanged value keeps its evidence
        record.insert_into_record("Accuracy", 84.9)
        self.assertNotIn("Accuracy", record.evidence)

    def test_invalid_evidence_changes_nothing(self):
        MetricsRecord({"Accuracy": 85.1}, evidence={"Accuracy": SOURCE}).save_json(self.path)
        original = self.path.read_bytes()
        cases = [({"page": 0}, ValueError), ({"page": True}, ValueError), ({"table": 2}, TypeError),
                 ({"made_up": "x"}, ValueError), ({"quote": "x" * 1001}, ValueError), ("Table 2", TypeError)]
        for evidence, error in cases:
            with self.subTest(evidence=evidence):
                with self.assertRaises(error):
                    update_record_file(self.path, "Accuracy", 84.9, evidence)
                self.assertEqual(self.path.read_bytes(), original)

    def test_existing_validation_still_applies_and_reserved_key_is_rejected(self):
        record = MetricsRecord({"Accuracy": 85.1})
        for metric, value, error in [("Accuracy", True, TypeError), ("Accuracy", float("nan"), ValueError),
                                     ("Unknown", 1.0, KeyError), (EVIDENCE_KEY, 1.0, ValueError)]:
            with self.subTest(metric=metric, value=value):
                with self.assertRaises(error):
                    record.insert_into_record(metric, value, {"page": 2})
        self.assertEqual(record.record, {"Accuracy": 85.1})
        self.assertEqual(record.evidence, {})
        with self.assertRaises(KeyError):
            MetricsRecord({"Accuracy": 1.0}, evidence={"F1": {"page": 1}})

    def test_validate_evidence_drops_empty_fields(self):
        self.assertEqual(validate_evidence({"page": 3, "row": " ", "quote": None, "table": " Table  2 "}),
                         {"page": 3, "table": "Table 2"})

    def test_agent_tools_read_and_write_evidence(self):
        MetricsRecord({"Accuracy": 85.1, "F1": None}, evidence={"Accuracy": SOURCE}).save_json(self.path)
        show, update = create_record_tools(self.path)
        shown = json.loads(show.invoke({}))
        self.assertEqual(shown["metrics"], {"Accuracy": 85.1, "F1": None})
        self.assertEqual(shown["evidence"]["Accuracy"]["row"], "Ours")
        result = json.loads(update.invoke({"metric": "F1", "value": 0.91,
                                           "evidence": {"page": 7, "quote": "our F1 is 0.91"}}))
        self.assertEqual(result["updated"]["evidence"],
                         {"page": 7, "quote": "our F1 is 0.91", "method": "agent update"})
        self.assertEqual(json.loads(show.invoke({}))["evidence"]["F1"]["page"], 7)
        original = self.path.read_bytes()
        bad = update.invoke({"metric": "F1", "value": 0.5, "evidence": {"page": 0}})
        self.assertIn("error", bad.lower())
        self.assertEqual(self.path.read_bytes(), original)

    def test_cli_accepts_evidence(self):
        MetricsRecord({"F1": None}).save_json(self.path)
        out = subprocess.run([sys.executable, "-m", "team.insert_into_record_tool", str(self.path),
                              "F1", "0.87", "--page", "4", "--table", "Table 1", "--row", "Ours"],
                             cwd=REPO, capture_output=True, text=True, check=True)
        printed = json.loads(out.stdout)
        self.assertEqual(printed["F1"], 0.87)
        self.assertEqual(printed[EVIDENCE_KEY]["F1"]["table"], "Table 1")


class PipelineEvidenceTests(unittest.TestCase):
    def test_pipeline_saves_values_with_their_evidence(self):
        from team.paper_pipeline import run_pipeline
        with tempfile.TemporaryDirectory() as folder:
            paper = Path(folder) / "paper.txt"
            paper.write_text("Results\nOur method achieves F1 = 0.87 on Adult.\n", encoding="utf-8")
            output = Path(folder) / "record.json"
            result = run_pipeline(paper, output, metrics=["F1"], dataset="Adult")
            self.assertEqual(result["metrics"], {"F1": 0.87})
            stored = MetricsRecord.load_json(output)
            self.assertEqual(stored.evidence["F1"]["quote"], "Our method achieves F1 = 0.87 on Adult")
            self.assertEqual(stored.evidence["F1"]["dataset"], "Adult")
            self.assertEqual(result["evidence"], stored.evidence)


if __name__ == "__main__":
    unittest.main()
