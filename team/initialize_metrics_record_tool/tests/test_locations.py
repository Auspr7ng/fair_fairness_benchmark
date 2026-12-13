"""Values tied to datasets, conditions, row labels, headers, and cited locations."""

import unittest
from pathlib import Path
import tempfile

from team.eval_metrics_tool.section_splitter import PaperContent, Table, split_sections
from team.initialize_metrics_record_tool import (SourceLocation, initialize_metrics_record,
                                                 initialize_metrics_record_with_sources)
from team.initialize_metrics_record_tool import records

ROWS = [["", "Adult", "", "COMPAS", ""],
        ["Method", "Acc", "ΔDP", "Acc", "ΔDP"],
        ["ERM", "85.1", "0.18", "66.0", "0.12"],
        ["FairMixup", "84.2", "0.06", "65.3", "0.05"],
        ["Ours", "84.9", "0.03", "65.8", "0.02"]]
TEXT = ("Experiments\nTable 2: Accuracy and ΔDP on Adult and COMPAS.\n"
        "Our method attains the lowest ΔDP on both datasets.\n"
        "On Adult our accuracy reaches 84.9 while ERM reaches 85.1.\n")


def content():
    table = Table(ROWS, section="results", page=6, caption="Table 2: Accuracy and ΔDP on Adult and COMPAS.",
                  header_rows=2, index=1)
    return PaperContent(split_sections(TEXT), [table])


class LocationTests(unittest.TestCase):
    def setUp(self):
        # Use the structured fixture in place of a PDF.
        self.original = records.extract_paper
        records.extract_paper = lambda path, **_: content()
        self.addCleanup(setattr, records, "extract_paper", self.original)

    def init(self, metrics, **kwargs):
        return initialize_metrics_record_with_sources("paper.pdf", metrics, **kwargs)

    def test_multi_result_table_abstains_and_explains_why(self):
        result = self.init(["Accuracy", "ΔDP"], row_label="ERM")
        self.assertEqual(result.values, {"Accuracy": None, "Demographic Parity": None})
        self.assertIn("ambiguous", result.unresolved["Accuracy"])

    def test_dataset_selects_columns_and_caption_does_not_match_every_column(self):
        result = self.init(["Accuracy", "ΔDP"], row_label="Ours", dataset="COMPAS")
        self.assertEqual(result.values, {"Accuracy": 65.8, "Demographic Parity": 0.02})
        source = result.sources["Accuracy"]
        self.assertEqual((source["table"], source["row"], source["column"], source["page"]),
                         ("Table 2", "Ours", "COMPAS / Acc", 6))
        self.assertEqual(source["dataset"], "COMPAS")

    def test_cited_table_locations_are_read_directly(self):
        result = self.init(["Acc (%)", "ΔDP ↓"], locations={
            "Acc (%)": {"table": "Table 2", "row": "FairMixup", "column": "Adult / Acc"},
            "ΔDP ↓": SourceLocation(table="Table 2", row="Ours", dataset="COMPAS"),
        })
        self.assertEqual(result.values, {"Accuracy": 84.2, "Demographic Parity": 0.02})
        self.assertEqual(result.sources["Accuracy"]["method"], "location")

    def test_cited_quote_is_read_and_proposed_value_is_never_stored_unverified(self):
        quoted = self.init(["Accuracy"], locations={
            "Accuracy": {"quote": "On Adult our accuracy reaches 84.9", "value": 84.9}})
        self.assertEqual(quoted.values, {"Accuracy": 84.9})
        self.assertEqual(quoted.sources["Accuracy"]["quote"], "On Adult our accuracy reaches 84.9")
        # Row "Ours" has two accuracy cells; the proposed 99.9 matches neither, so the
        # location is ambiguous and the value comes from the general crawl instead.
        invented = self.init(["Accuracy"], locations={
            "Accuracy": {"table": "Table 2", "row": "Ours", "value": 99.9}})
        self.assertNotEqual(invented.values["Accuracy"], 99.9)
        self.assertNotEqual(invented.sources.get("Accuracy", {}).get("method"), "location")

    def test_location_objects_from_the_selector_are_accepted(self):
        from team.eval_metrics_tool.metric_ranker import MetricEvidence
        evidence = MetricEvidence("Ours | 84.9", "Acc", "results", "table_cell", True,
                                  "table with values", 6, 5, 2, "Table 2", "Ours", "Adult / Acc")
        self.assertEqual(SourceLocation.parse(evidence).row, "Ours")
        self.assertEqual(self.init(["Accuracy"], locations={"Accuracy": evidence}).values,
                         {"Accuracy": 84.9})

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            self.init(["Accuracy"], dataset=" ")
        with self.assertRaises(TypeError):
            self.init(["Accuracy"], locations=["Table 2"])


class TextPaperTests(unittest.TestCase):
    def test_wrapped_and_hyphenated_text_with_paper_abbreviation(self):
        with tempfile.TemporaryDirectory() as folder:
            paper = Path(folder) / "paper.txt"
            paper.write_text("Results\nWe use the statistical parity difference (SPD). Our method "
                             "achieves an SPD of 0.04 and an ac-\ncuracy of 91.2%.\n", encoding="utf-8")
            self.assertEqual(initialize_metrics_record(str(paper), ["SPD", "Accuracy"]),
                             {"Demographic Parity": 0.04, "Accuracy": 91.2})


if __name__ == "__main__":
    unittest.main()
