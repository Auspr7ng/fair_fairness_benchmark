import pytest
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.pdfgen import canvas

from team.eval_metrics_tool.metric_extractor import extract_eval_metrics, extract_paper, rank_pdf
from team.eval_metrics_tool.pdf_reader import PDFReadError, PdfPage, read_pdf
from team.eval_metrics_tool.section_selector import llm_text
from team.eval_metrics_tool.section_splitter import PaperContent, build_paper, split_sections


def build_pdf(path):
    st = getSampleStyleSheet()
    h, body = st["Heading2"], st["BodyText"]
    grid = Table([["Model", "F1", "BLEU"], ["Baseline", "70.1", "20.3"], ["Ours", "75.4", "24.8"]])
    grid.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    story = [
        Paragraph("Abstract", h), Paragraph("We propose a model and report F1.", body),
        Paragraph("1 Introduction", h), Paragraph("Machine translation is hard.", body),
        Paragraph("2 Related Work", h), Paragraph("Earlier systems used METEOR and CIDEr.", body),
        Paragraph("3 Experiments", h), Paragraph("Table 1: F1 and BLEU on the test set.", body),
        Spacer(1, 6), grid, Spacer(1, 6),
        Paragraph("Our model improves F1 over the baseline. Accuracy is also given.", body),
        Paragraph("4 Conclusion", h), Paragraph("We are done.", body),
        Paragraph("References", h), Paragraph("[1] A. Author. ROUGE: a package. 2004.", body),
    ]
    SimpleDocTemplate(str(path), pagesize=letter).build(story)


@pytest.fixture
def pdf(tmp_path):
    p = tmp_path / "paper.pdf"
    build_pdf(p)
    return str(p)


@pytest.fixture(autouse=True)
def no_default_model(monkeypatch):
    monkeypatch.delenv("EVAL_METRICS_MODEL", raising=False)


def test_read_pdf_returns_raw_pages(pdf):
    pages = read_pdf(pdf)
    assert len(pages) == 1
    assert "3 Experiments" in pages[0].text
    assert pages[0].tables == [[["Model", "F1", "BLEU"], ["Baseline", "70.1", "20.3"],
                                ["Ours", "75.4", "24.8"]]]


def test_build_paper_tags_each_table_with_the_section_covering_its_page():
    rows = [["Model", "F1"], ["Ours", "75.4"]]
    paper = build_paper([PdfPage("Introduction\nBackground.", [rows]),
                         PdfPage("Experiments\nWe report F1 on the test set.", [rows])])
    assert [s.kind for s in paper.sections] == ["introduction", "results"]
    assert [(t.section, t.page, t.rows) for t in paper.tables] == [
        ("introduction", 1, rows), ("results", 2, rows)]


def test_end_to_end_ranking(pdf):
    result = extract_eval_metrics(pdf, top_k=5, use_llm=False)
    assert result[:2] == ["F1", "BLEU"]
    assert "Accuracy" in result
    assert not {"METEOR", "CIDEr", "ROUGE"} & set(result)


def test_tables_were_extracted_and_scored_as_headers(pdf):
    scores = {s.name: s for s in rank_pdf(pdf)}
    assert scores["BLEU"].where["table_header"] == 1
    assert scores["F1"].where["table_header"] == 1


def test_top_k_limits(pdf):
    assert len(extract_eval_metrics(pdf, top_k=1, use_llm=False)) == 1


def test_pdf_without_metrics(tmp_path):
    p = tmp_path / "plain.pdf"
    SimpleDocTemplate(str(p)).build([Paragraph("Nothing to see here.", getSampleStyleSheet()["BodyText"])])
    assert extract_eval_metrics(str(p), use_llm=False) == []


def test_missing_file():
    with pytest.raises(FileNotFoundError):
        extract_eval_metrics("/nonexistent/paper.pdf")


def test_not_a_pdf(tmp_path):
    p = tmp_path / "fake.pdf"
    p.write_text("this is not a pdf")
    with pytest.raises(PDFReadError):
        extract_eval_metrics(str(p))


def test_cli(pdf, capsys):
    from team.eval_metrics_tool.metric_extractor.__main__ import main
    assert main([pdf, "--top-k", "2", "--no-llm"]) == 0
    assert capsys.readouterr().out.split() == ["F1", "BLEU"]
    assert main([pdf, "--verbose", "--top-k", "1", "--no-llm"]) == 0
    assert "score=" in capsys.readouterr().out
    assert main(["/nonexistent.pdf"]) == 1


def test_no_model_warns_and_uses_dictionary(pdf):
    with pytest.warns(UserWarning, match="no LLM model set"):
        assert extract_eval_metrics(pdf, top_k=2) == ["F1", "BLEU"]


def test_llm_path_returns_raw_names(pdf, fake_litellm):
    fake_litellm.reply = '["F1 score", "BLEU-4"]'
    assert extract_eval_metrics(pdf, model="ollama/test") == ["F1 score", "BLEU-4"]
    call = fake_litellm.calls[0]
    assert call["model"] == "ollama/test"
    sent = call["messages"][1]["content"]
    assert "Table 1: F1 and BLEU" in sent and "Our model improves F1" in sent
    assert "We propose a model" not in sent and "METEOR" not in sent and "ROUGE" not in sent


def test_model_from_env(pdf, fake_litellm, monkeypatch):
    monkeypatch.setenv("EVAL_METRICS_MODEL", "gpt-test")
    fake_litellm.reply = '["Accuracy"]'
    assert extract_eval_metrics(pdf) == ["Accuracy"]
    assert fake_litellm.calls[0]["model"] == "gpt-test"


def test_llm_failure_falls_back(pdf, fake_litellm):
    fake_litellm.error = RuntimeError("connection refused")
    with pytest.warns(UserWarning, match="connection refused"):
        assert extract_eval_metrics(pdf, top_k=2, model="ollama/test") == ["F1", "BLEU"]


def test_no_experiments_section_sends_body(tmp_path, fake_litellm):
    p = tmp_path / "noexp.pdf"
    SimpleDocTemplate(str(p)).build([Paragraph("We report accuracy.", getSampleStyleSheet()["BodyText"])])
    fake_litellm.reply = '["accuracy"]'
    assert extract_eval_metrics(str(p), model="ollama/test") == ["accuracy"]
    assert "We report accuracy." in fake_litellm.calls[0]["messages"][1]["content"]


def test_topic_heading_after_related_work_is_selected_as_results():
    # "4 Benchmarking ..." names no standard section but is a results topic.
    content = PaperContent(split_sections(
        "Abstract\nWe report bias score.\n2 Related Work\nOthers used BLEU.\n"
        "4 Benchmarking Fairness Methods\nTable 2: DP and accuracy.\nReferences\n[1] ROUGE.\n"))
    sent = llm_text(content)
    assert "Table 2: DP" in sent
    assert "Others used BLEU" not in sent and "ROUGE" not in sent


def test_body_fallback_drops_other_work_from_related_work_and_skips_references():
    content = PaperContent(split_sections(
        "Abstract\nWe report bias score.\n2 Related Work\nOthers used BLEU.\n"
        "Unlike them, we report accuracy in Table 2.\nReferences\n[1] ROUGE.\n"))
    sent = llm_text(content)
    assert "bias score" in sent and "we report accuracy in Table 2" in sent
    assert "Others used BLEU" not in sent and "ROUGE" not in sent


def test_pdf_without_text_falls_back(tmp_path, fake_litellm):
    p = tmp_path / "blank.pdf"
    SimpleDocTemplate(str(p)).build([Spacer(1, 6)])
    with pytest.warns(UserWarning, match="no text found"):
        assert extract_eval_metrics(str(p), model="ollama/test") == []
    assert fake_litellm.calls == []


def test_tightly_spaced_words_stay_apart(tmp_path):
    p = tmp_path / "tight.pdf"
    c = canvas.Canvas(str(p))
    c.setFont("Helvetica", 10)
    x = 72
    for word in ["We", "report", "average", "precision."]:
        c.drawString(x, 700, word)
        x += c.stringWidth(word, "Helvetica", 10) + 2  # under pdfplumber's default 3pt gap
    c.save()
    assert "We report average precision." in extract_paper(str(p)).sections[0].text


def test_cli_llm_and_show_section(pdf, fake_litellm, capsys):
    from team.eval_metrics_tool.metric_extractor.__main__ import main
    fake_litellm.reply = '["F1", "BLEU"]'
    assert main([pdf, "--model", "ollama/test", "--api-base", "http://host:11434"]) == 0
    assert capsys.readouterr().out.split() == ["F1", "BLEU"]
    assert fake_litellm.calls[0]["api_base"] == "http://host:11434"
    assert main([pdf, "--show-section"]) == 0
    out = capsys.readouterr().out
    assert "Our model improves F1" in out and "Abstract" not in out
