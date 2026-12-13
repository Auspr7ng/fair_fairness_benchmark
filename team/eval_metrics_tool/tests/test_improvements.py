"""Regression checks for the structure-, evidence-, and location-preserving changes.

Grouped by tool. Each test states one behavior a downstream tool relies on.
"""
import json
from pathlib import Path

import pytest

from team.eval_metrics_tool.llm_metric_finder.llm import LLMError, SYSTEM_PROMPT, _parse_detailed
from team.eval_metrics_tool.metric_matcher import (alternative_names, discover_metric_names,
                                                   find_metrics, learn_abbreviations,
                                                   normalize_metric, resolve_metric_name)
from team.eval_metrics_tool.metric_ranker import analyze_metrics
from team.eval_metrics_tool.metric_selector import REJECTION_LOG_ENV, select_metrics
from team.eval_metrics_tool.pdf_reader import (PdfPage, column_headers, parse_number, read_pdf,
                                               table_cells)
from team.eval_metrics_tool.section_selector import (llm_text, looks_like_reference, model_input,
                                                     strip_bibliography)
from team.eval_metrics_tool.section_splitter import (PaperContent, Table, build_paper,
                                                     classify_heading, split_sections)

MULTI = [["", "Adult", "", "COMPAS", ""],
         ["Method", "Acc", "DP", "Acc", "DP"],
         ["ERM", "85.1", "0.18", "66.0", "0.12"],
         ["Ours", "84.9 ± 0.2", "0.03", "65.8", "0.02*"]]


def paper(text, tables=()):
    return PaperContent(split_sections(text), list(tables))


def booktabs_pdf(path):
    """A borderless table (rules above and below only), as most papers print them."""
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table as RLTable, TableStyle
    st = getSampleStyleSheet()
    grid = RLTable(MULTI, colWidths=[90, 60, 60, 60, 60])
    grid.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 1, colors.black),
                              ("LINEBELOW", (0, 1), (-1, 1), 0.5, colors.black),
                              ("LINEBELOW", (0, -1), (-1, -1), 1, colors.black)]))
    SimpleDocTemplate(str(path)).build([
        Paragraph("1 Introduction", st["Heading2"]), Paragraph("Fairness matters.", st["BodyText"]),
        Paragraph("2 Related Work", st["Heading2"]),
        Paragraph("Hardt et al. (2016) proposed equalized odds.", st["BodyText"]),
        Paragraph("3 Benchmarking Fair Classifiers", st["Heading2"]),
        Paragraph("Table 2: Accuracy and DP on Adult and COMPAS.", st["BodyText"]),
        Spacer(1, 6), grid, Spacer(1, 6),
        Paragraph("Our method attains the lowest DP on both datasets.", st["BodyText"]),
    ])


# --- PDF reader: table structure ------------------------------------------------

@pytest.mark.parametrize("cell,value", [
    ("85.1", 85.1), (".87", 0.87), ("−3.1", -3.1), ("92%", 92.0), ("85.1 ± 0.3", 85.1),
    ("85.1 (0.3)", 85.1), ("**85.1**", 85.1), ("0.02*", 0.02), ("85.1†", 85.1), ("71.2 ↑", 71.2),
    ("Ours", None), ("3a", None), ("", None),
])
def test_parse_number(cell, value):
    assert parse_number(cell) == value


def test_spanning_headers_and_row_labels_stay_attached_to_values():
    assert column_headers(MULTI) == [("Method",), ("Adult", "Acc"), ("Adult", "DP"),
                                     ("COMPAS", "Acc"), ("COMPAS", "DP")]
    cells = {(c.row_label, c.column_header): c.value for c in table_cells(MULTI)}
    assert cells[("Ours", "COMPAS / DP")] == 0.02
    assert cells[("ERM", "Adult / Acc")] == 85.1
    assert cells[("Ours", "Adult / Acc")] == 84.9


def test_group_rows_inherited_labels_and_repeated_headers():
    rows = [["Data", "Method", "F1"],
            ["Adult", "ERM", "0.70"], ["", "Ours", "0.75"],
            ["Speech", "", ""],
            ["Data", "Method", "WER"], ["Bank", "Ours", "12.0"]]
    cells = table_cells(rows)
    ours = next(c for c in cells if c.row_labels == ("Adult", "Ours"))
    assert ours.value == 0.75 and ours.column_header == "F1"
    bank = next(c for c in cells if c.row_label == "Bank / Ours")
    assert bank.column_header == "WER" and bank.group == "Speech"


def test_borderless_table_is_read_with_caption_and_header_rows(tmp_path):
    path = tmp_path / "booktabs.pdf"
    booktabs_pdf(path)
    page = read_pdf(str(path))[0]
    assert page.tables == [MULTI]
    info = page.table_info[0]
    assert info.source == "text" and info.header_rows == 2
    assert info.caption.startswith("Table 2:") and info.label == "Table 2"


def test_prose_is_not_mistaken_for_a_borderless_table(tmp_path):
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    path = tmp_path / "prose.pdf"
    body = getSampleStyleSheet()["BodyText"]
    SimpleDocTemplate(str(path)).build([Paragraph(
        "We report accuracy of 92.1 and F1 of 0.87 on the test set. " * 8, body)])
    assert read_pdf(str(path))[0].tables == []


# --- Section splitter -----------------------------------------------------------

@pytest.mark.parametrize("heading", [
    "4 Benchmarking Fairness Methods", "5 Additional Findings", "6 Ablation Studies",
    "Experimental Study", "4.2 Empirical Analysis", "E XPERIMENTS", "V. E XPERIMENTAL R ESULTS",
    "5 Performance Comparison", "Experiments on Image Classification", "7 Case Study",
])
def test_unconventional_results_headings(heading):
    assert classify_heading(heading) == "results"


def test_prose_and_table_rows_are_not_headings():
    for line in ("Results on the test set are shown in Table 3.", "We discuss 5. Experiments",
                 "1 Adult 0.85 0.91"):
        assert classify_heading(line) is None, line


def test_numbered_topic_heading_ends_related_work_and_subsections_inherit():
    kinds = [(s.kind, s.heading) for s in split_sections(
        "Benchmarking Group Fairness\nAbstract\nx\n1 Introduction\ny\n2 Related Work\nOthers.\n"
        "3 Fairness Definitions\nDefs.\n4 Experiments\n4.1 Model\nWe report F1 = 0.9.\n"
        "4.2 Datasets\nAdult.\n5 Conclusion\nDone.\n")]
    assert kinds == [("other", ""), ("abstract", "Abstract"), ("introduction", "1 Introduction"),
                     ("related_work", "2 Related Work"), ("other", "3 Fairness Definitions"),
                     ("results", "4 Experiments"), ("results", "4.1 Model"),
                     ("results", "4.2 Datasets"), ("conclusion", "5 Conclusion")]


def test_numbering_gaps_and_running_heads_are_not_headings():
    text = ("1 Introduction\nA.\n" + "Fairness Benchmark Evaluation\nmore text\n" * 3
            + "7 Totally Unrelated Line\nB.\n")
    kinds = [s.kind for s in split_sections(text)]
    assert kinds == ["introduction"]


def test_table_on_mixed_page_belongs_to_the_section_where_it_appears():
    related = "Related Work\n" + "Background from earlier work. " * 30
    page = PdfPage(related + "\nExperiments\nOur scores follow.\nModel F1\nOurs 0.91",
                   [[["Model", "F1"], ["Ours", "0.91"]]])
    assert build_paper([page]).tables[0].section == "results"


# --- Section selector -----------------------------------------------------------

def test_bibliography_runs_are_removed_even_without_a_heading():
    refs = ("[1] M. Hardt, E. Price. Equality of opportunity. In NeurIPS, 2016.\n"
            "[2] A. Smith, B. Lee. Fair ranking. In Proceedings of KDD, 2019.\n"
            "[3] C. Wu. BLEU revisited. arXiv preprint, 2020.\n")
    assert looks_like_reference(refs.splitlines()[0])
    text = "We report F1 = 0.9.\n" + refs + "A closing remark.\n"
    assert strip_bibliography(text) == "We report F1 = 0.9.\nA closing remark.\n"
    assert "Hardt" not in llm_text(paper("Experiments\n" + text))


def test_model_input_has_page_markers_tables_and_context_and_is_bounded():
    pages = [PdfPage("1 Introduction\nWe study fairness.\n3 Method\nSee Table 2 for scores.",
                     []),
             PdfPage("4 Experiments\nWe report accuracy.", [MULTI])]
    content = build_paper(pages)
    sent = model_input(content)
    assert "[Section: 4 Experiments]" in sent and "[page 2]" in sent
    assert "Adult / Acc" in sent and "| Ours | 84.9 ± 0.2 |" in sent  # header next to value
    assert "See Table 2 for scores." in sent                          # discussion elsewhere
    long = paper("Introduction\n" + "Background material. " * 8000)
    assert len(model_input(long, max_chars=5000)) <= 5000


def test_body_fallback_keeps_own_results_from_related_work_only():
    text = llm_text(paper("Introduction\nOWN.\nRelated Work\nOTHER_PAPER used BLEU.\n"
                          "Unlike them, we report accuracy.\n"))
    assert "OWN" in text and "we report accuracy" in text and "OTHER_PAPER" not in text


# --- LLM metric finder ----------------------------------------------------------

def test_prompt_asks_for_evidence_and_locations():
    for word in ('"evidence"', '"page"', '"table"', '"row"', '"column"', '"dataset"', '"value"'):
        assert word in SYSTEM_PROMPT


def test_parse_objects_with_evidence_and_locations():
    reply = json.dumps([{"metric": "Acc", "evidence": "Ours 84.9", "page": "6", "table": "Table 2",
                         "row": "Ours", "column": "Acc", "dataset": "Adult", "value": "84.9%"},
                        "F1", {"metric": "acc"}, {"value": 3}])
    first, second = _parse_detailed(reply)
    assert (first.name, first.page, first.table, first.row, first.value) == ("Acc", 6, "Table 2", "Ours", 84.9)
    assert first.location() == {"page": 6, "table": "Table 2", "row": "Ours", "column": "Acc",
                                "dataset": "Adult"}
    assert second.name == "F1" and second.evidence == ""


def test_parse_takes_final_array_and_rejects_arrays_without_names():
    assert [p.name for p in _parse_detailed('Example: ["BLEU"]. Final answer: ["F1"]')] == ["F1"]
    assert [p.name for p in _parse_detailed('["F1"]\nNote: see [1].')] == ["F1"]
    assert _parse_detailed("Nothing: []") == []
    with pytest.raises(LLMError):
        _parse_detailed('[17, null, {"value": 3}]')


# --- Metric matcher -------------------------------------------------------------

@pytest.mark.parametrize("alias,expected", [
    ("mIoU", "mIoU"), ("mean IoU", "mIoU"), ("IoU", "IoU"), ("AP", "Average Precision"),
    ("mAP@[.5:.95]", "mAP"), ("AP_{50}", "Average Precision"), ("balanced accuracy", "Balanced Accuracy"),
    ("TPR", "True Positive Rate"), ("specificity", "Specificity"), ("MCC", "MCC"),
    ("∆DP", "Demographic Parity"), ("ΔEOpp", "Equal Opportunity"), ("DEO", "Equal Opportunity"),
    ("F1-macro", "F1"), ("BERTScore", "BERTScore"), ("Kendall's tau", "Kendall Tau"),
    ("test error", "Error Rate"), ("top-1 error rate", "Top-1 Error"),
])
def test_expanded_dictionary_keeps_distinct_metrics_apart(alias, expected):
    assert normalize_metric(alias) == expected


def test_sensitivity_analysis_is_not_a_metric():
    assert find_metrics("A sensitivity analysis of the learning rate.") == []


@pytest.mark.parametrize("name,expected", [
    ("Equalized Odds Difference (EOD) ↓", "Equalized Odds"), ("Test Accuracy (%)", "Accuracy"),
    ("macro-averaged F1 score", "F1"), ("Acc. ↑", "Accuracy"), ("DP gap", "Demographic Parity"),
    ("mean average precision (mAP)", "mAP"), ("Invented Super Score", None),
])
def test_resolve_alternative_names(name, expected):
    assert resolve_metric_name(name) == expected


def test_alternatives_keep_original_wording_first():
    assert alternative_names("Equalized Odds Difference (EOD) ↓")[:3] == [
        "Equalized Odds Difference (EOD) ↓", "Equalized Odds Difference (EOD)",
        "Equalized Odds Difference"]


def test_abbreviations_defined_by_the_paper_are_learned():
    text = ("We use Statistical Parity Difference (SPD), average odds difference (AOD), "
            "and a mean flip rate (mFR). The EM (Expectation Maximization) step is standard.")
    aliases = learn_abbreviations(text, ["mean flip rate"])
    assert aliases == {"SPD": "Demographic Parity", "AOD": "Equalized Odds", "mFR": "mean flip rate"}
    assert [m.metric for m in find_metrics("SPD is low", aliases=aliases)] == ["Demographic Parity"]


def test_integer_scores_after_short_acronyms():
    assert [m.metric for m in find_metrics("We report EM 85 on SQuAD.")] == ["Exact Match"]
    assert find_metrics("AP 2 times") == []


def test_discovered_names_skip_hyperparameters_and_dictionary_metrics():
    found = [m.metric for m in discover_metric_names(
        "We report a Quantum Consistency Index of 0.8. The Learning Rate of 0.001. "
        "Top-1 Accuracy of 76.1.")]
    assert found == ["Quantum Consistency Index"]


# --- Metric ranker --------------------------------------------------------------

@pytest.mark.parametrize("text,metric,reason", [
    ("Hyperparameters are tuned to maximize F1 on the validation set.", "F1", "procedure"),
    ("We use early stopping based on validation AUC.", "AUC", "procedure"),
    ("We add a demographic parity regularizer during training.", "Demographic Parity", "training_only"),
    ("Equalized odds was proposed by Hardt et al. to measure fairness.", "Equalized Odds", "other_work"),
    ("Equalized odds (Hardt, 2016) is widely used.", "Equalized Odds", "other_work"),
    ("We do not report BLEU.", "BLEU", "negated"),
])
def test_rejections_carry_reason_codes(text, metric, reason):
    analysis = analyze_metrics(paper("Experiments\n" + text))
    assert not [s for s in analysis.scores if s.reported]
    assert [r.reason for r in analysis.rejections[metric]] == [reason]


@pytest.mark.parametrize("text,expected,basis", [
    ("Our demographic\nparity difference is 0.10.", "Demographic Parity", "reported value"),
    ("The method improves accuracy from 85.1 to 87.3 on Adult.", "Accuracy", "nearby value"),
    ("We select the best checkpoint by validation F1 and report test F1 = 0.81.", "F1", "reported value"),
    ("We report a Quantum Consistency Index of 0.80.", "Quantum Consistency Index", "report statement"),
])
def test_reported_uses_are_recognized_in_context(text, expected, basis):
    scores = [s for s in analyze_metrics(paper("Introduction\n" + text)).scores if s.reported]
    assert scores[0].name == expected
    assert basis in {e.basis for e in scores[0].evidence}


def test_learned_abbreviation_counts_later_bare_use():
    analysis = analyze_metrics(paper("Method\nWe define Average Odds Difference (AOD).\n"
                                     "Experiments\nOur AOD is lowest across datasets."))
    assert analysis.aliases == {"AOD": "Equalized Odds"}
    assert [s.name for s in analysis.scores if s.reported] == ["Equalized Odds"]


def test_table_evidence_names_table_row_and_column():
    table = Table(MULTI, section="results", page=4, caption="Table 2: Results.", index=1)
    evidence = analyze_metrics(paper("Experiments\nScores.", [table])).scores[0].evidence[0]
    assert (evidence.table, evidence.page, evidence.column_header) == ("Table 2", 4, "Adult / Acc")


# --- Metric selector ------------------------------------------------------------

def test_alternative_names_and_cited_quotes_are_checked_before_rejecting(fake_litellm):
    fake_litellm.reply = json.dumps([
        {"metric": "Equalized Odds Difference (EOD) ↓"},
        {"metric": "Calibration Consistency", "evidence": "calibration consistency reaches 0.91 on Adult"},
        {"metric": "Invented Fairness Score", "evidence": "a sentence absent from the paper"},
        {"metric": "BLEU"},
    ])
    content = paper("Experiments\nOur equalized odds difference is 0.04.\n"
                    "Our calibration consistency reaches 0.91 on Adult.\nWe do not report BLEU.")
    result = select_metrics(content, top_k=5, model="audit/fake")
    assert result.names == ["Equalized Odds Difference (EOD) ↓", "Calibration Consistency"]
    reasons = {r.name: r.reason for r in result.rejections}
    assert reasons == {"Invented Fairness Score": "evidence_not_found", "BLEU": "negated"}
    assert result.rejection_summary() == {"evidence_not_found": 1, "negated": 1}
    assert "0.91" in result.locations["Calibration Consistency"]["quote"]


def test_cited_table_location_is_verified(fake_litellm):
    fake_litellm.reply = json.dumps([{"metric": "Fairness Gap", "table": "Table 3", "column": "Gap"}])
    table = Table([["Method", "Gap"], ["Ours", "0.02"]], section="results", page=5,
                  caption="Table 3: Fairness Gap per method.", index=1)
    result = select_metrics(paper("Experiments\nSee below.", [table]), model="audit/fake")
    assert result.names == ["Fairness Gap"]
    assert result.locations["Fairness Gap"]["table"] == "Table 3"
    assert result.evidence["Fairness Gap"][0].basis == "model table location verified"


def test_rejections_are_logged_for_developers(fake_litellm, tmp_path, monkeypatch):
    log = tmp_path / "rejections.jsonl"
    monkeypatch.setenv(REJECTION_LOG_ENV, str(log))
    fake_litellm.reply = '["F1", "Invented Super Score"]'
    select_metrics(paper("Experiments\nWe report F1 = 0.9."), model="audit/fake")
    entry = json.loads(log.read_text().splitlines()[0])
    assert (entry["name"], entry["reason"]) == ("Invented Super Score", "not_found")
    assert entry["tried"][0] == "Invented Super Score"


def test_dictionary_selection_explains_an_image_only_pdf():
    result = select_metrics(PaperContent(split_sections("")), use_llm=False)
    assert result.names == [] and "OCR" in result.reason


def test_dictionary_selection_reports_locations():
    table = Table([["Model", "F1"], ["Ours", "0.91"]], section="results", page=3, index=1)
    result = select_metrics(paper("Experiments\nScores follow.", [table]), use_llm=False)
    assert result.locations == {"F1": {"table": "T1", "page": 3, "section": "results", "column": "F1"}}
