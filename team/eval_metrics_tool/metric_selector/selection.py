"""Shared metric selection and model-to-dictionary fallback policy.

A model-proposed name is rejected only after every check fails:

1. its alternative spellings ("Equalized Odds Difference (EOD) ↓" -> EOD,
   Equalized Odds) and abbreviations the paper defines are matched against
   the dictionary ranking's reported-use evidence;
2. the quote the model cited is looked up in the paper text and tables, and
   accepted if it shows a reported use of that metric;
3. the table location the model cited (table, column) is checked for a
   matching column header with numeric values.

Each rejection records a stable reason code (see ``REJECTION_REASONS``) so
recurring errors can be counted; set ``EVAL_METRICS_REJECTION_LOG`` to a file
path to append every rejection there as one JSON line.
"""

import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from team.eval_metrics_tool.llm_metric_finder import (LLMError, ProposedMetric, ask_llm_detailed,
                                                      resolve_model)
from team.eval_metrics_tool.metric_matcher import (alternative_names, find_requested_metrics,
                                                   resolve_metric_name)
from team.eval_metrics_tool.metric_ranker import (REJECTION_REASONS as RANKER_REASONS,
                                                  MetricAnalysis, MetricScore, analyze_metrics)
from team.eval_metrics_tool.metric_ranker.evidence import MetricEvidence, classify_use
from team.eval_metrics_tool.pdf_reader.table_structure import column_headers, is_numeric, header_row_count
from team.eval_metrics_tool.section_selector import model_input
from team.eval_metrics_tool.section_splitter import REFERENCES, PaperContent

REJECTION_LOG_ENV = "EVAL_METRICS_REJECTION_LOG"
REJECTION_REASONS = {
    **RANKER_REASONS,
    "not_found": "no spelling of the name occurs in the paper's text or tables",
    "unconfirmed": "mentioned, but never in a results statement, value, or table",
    "evidence_not_found": "the model's quoted evidence does not occur in the paper",
    "evidence_unsupported": "the quoted evidence is in the paper but does not show this metric reported",
}


@dataclass(frozen=True)
class MetricRejection:
    """Why one model-proposed name was not returned."""
    name: str
    reason: str                  # a key of REJECTION_REASONS
    detail: str
    tried: tuple[str, ...] = ()  # spellings checked
    cited_evidence: str = ""
    cited_location: dict = field(default_factory=dict)


def llm_metrics(content: PaperContent, top_k: int, model: str | None,
                api_base: str | None = None, api_key: str | None = None
                ) -> tuple[list[ProposedMetric] | list[str] | None, str | None]:
    """(proposals, None) from the LLM, or (None, reason) when the dictionary should be used."""
    model = resolve_model(model)
    if not model:
        return None, ("no LLM model set (pass model= / --model or set "
                      "EVAL_METRICS_MODEL); using dictionary ranking")
    text = model_input(content)
    if not text:
        return None, "no text found in the PDF; using dictionary ranking"
    try:
        return ask_llm_detailed(text, model, top_k, api_base=api_base, api_key=api_key), None
    except LLMError as exc:
        return None, f"{exc}; using dictionary ranking"


@dataclass
class MetricSelection:
    """One shared extraction decision, with evidence for every returned name."""
    names: list[str]
    source: str
    reason: str | None = None
    scores: list[MetricScore] | None = None
    evidence: dict[str, list[MetricEvidence]] = field(default_factory=dict)
    rejections: list[MetricRejection] = field(default_factory=list)
    # Verified source of each returned name, for the record initializer:
    # {"page", "table", "row", "column", "dataset", "quote", "section"}.
    locations: dict[str, dict] = field(default_factory=dict)

    def rejection_summary(self) -> Counter:
        return Counter(r.reason for r in self.rejections)


# --- verifying the model's cited evidence --------------------------------------

def _norm(text: str) -> str:
    text = text.replace("−", "-").replace("–", "-").replace("—", "-").replace("∆", "Δ")
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    return " ".join(text.casefold().split())


_TOKEN = re.compile(r"[\w.%Δ]+")


def _find_quote(quote: str, haystack: str) -> int | None:
    """Character position of ``quote`` in ``haystack`` (exact, else 85% of tokens in order-free window)."""
    q, h = _norm(quote), _norm(haystack)
    if len(q) < 4:
        return None
    exact = h.find(q)
    if exact != -1:
        return exact
    q_tokens = _TOKEN.findall(q)
    if len(q_tokens) < 3:
        return None
    tokens = [(m.group(), m.start()) for m in _TOKEN.finditer(h)]
    needed = set(q_tokens)
    width = len(q_tokens) + 3
    for i, (tok, pos) in enumerate(tokens):
        if tok not in needed:
            continue
        window = {t for t, _ in tokens[i:i + width]}
        if sum(t in window for t in q_tokens) >= 0.85 * len(q_tokens):
            return pos
    return None


def _table_strings(content: PaperContent):
    for table in content.tables:
        for r, row in enumerate(table.rows):
            yield table, r, " ".join(c for c in row if c)


def _verify_quote(proposal: ProposedMetric, metric_key: str, content: PaperContent,
                  aliases: dict) -> tuple[MetricEvidence | None, str | None, dict]:
    """(evidence, None, location) if the cited quote shows a reported use."""
    quote = proposal.evidence
    if not quote:
        return None, None, {}
    for section in content.sections:
        position = _find_quote(quote, section.text)
        if position is None:
            continue
        if section.kind == REFERENCES:
            return None, "other_work", {}
        matches = [m for m in find_requested_metrics(quote, [proposal.name], context_given=True,
                                                     aliases=aliases)
                   if m.metric in (metric_key, proposal.name)]
        if not matches:
            return None, "evidence_unsupported", {}
        evidence, reason = classify_use(quote, matches[0], section.kind, "model_quote")
        if evidence is None:
            return None, reason, {}
        if not (evidence.reported or re.search(r"\d", quote)):
            return None, "evidence_unsupported", {}
        page = proposal.page
        if content.page_starts:
            ratio = len(section.text) / max(1, len(_norm(section.text)))
            page = content.page_of(section.start + int(position * ratio))
        evidence = MetricEvidence(evidence.text, evidence.matched_name, section.kind, "model_quote",
                                  True, "model evidence verified", page)
        return evidence, None, {"quote": quote, "section": section.kind, "page": page}
    for table, r, row_text in _table_strings(content):
        if table.section == REFERENCES:
            continue
        if _find_quote(quote, row_text) is not None or _find_quote(row_text, quote) is not None:
            row_label = table.rows[r][0] if table.rows[r] and table.rows[r][0] else None
            location = {"quote": quote, "table": table.label or None, "page": table.page or None,
                        "row": proposal.row or row_label}
            evidence = MetricEvidence(row_text, proposal.name, table.section, "model_quote", True,
                                      "model evidence verified (table)", table.page or None, r + 1,
                                      None, table.label or None, row_label)
            return evidence, None, location
    return None, "evidence_not_found", {}


def _table_matches(proposal: ProposedMetric, table) -> bool:
    if proposal.table:
        want = _norm(proposal.table)
        if table.label and _norm(table.label) == want:
            return True
        if table.caption and _norm(table.caption).startswith(want):
            return True
        # An uncaptioned table can still be identified by its page.
        return not table.caption and proposal.page is not None and table.page == proposal.page
    return proposal.page is None or table.page == proposal.page


def _verify_table_location(proposal: ProposedMetric, metric_key: str, content: PaperContent,
                           aliases: dict) -> tuple[MetricEvidence | None, dict]:
    """Check a cited table/column: a header naming the metric over numeric values."""
    if not (proposal.table or proposal.column):
        return None, {}
    for table in content.tables:
        if table.section == REFERENCES or not _table_matches(proposal, table):
            continue
        rows = table.rows
        n = table.header_rows or header_row_count(rows)
        for c, path in enumerate(column_headers(rows, n)):
            header = " / ".join(path)
            if not header:
                continue
            names = {resolve_metric_name(h, aliases) for h in path} | {
                m.metric for m in find_requested_metrics(header, [proposal.name], aliases=aliases)}
            column_ok = proposal.column is None or _norm(proposal.column) in _norm(header) \
                or resolve_metric_name(proposal.column, aliases) in names - {None}
            # A cited column may abbreviate the name ("Gap" for "Fairness Gap") when
            # the caption or the name itself confirms it.
            named = metric_key in names or proposal.name in names or (
                proposal.column is not None and column_ok and (
                    _norm(path[-1]) in _norm(proposal.name).split()
                    or _norm(proposal.name) in _norm(table.caption)))
            if named and column_ok:
                if any(c < len(row) and is_numeric(row[c]) for row in rows[n:]):
                    location = {"table": table.label or None, "page": table.page or None,
                                "column": header, "row": proposal.row, "dataset": proposal.dataset}
                    evidence = MetricEvidence(header, proposal.name, table.section, "table_header",
                                              True, "model table location verified",
                                              table.page or None, None, c + 1, table.label or None,
                                              None, header)
                    return evidence, location
    return None, {}


def _location_from(evidence: list[MetricEvidence]) -> dict:
    """The strongest table location, else the first reported statement.

    A column (or row) is named only when the metric occupies exactly one in
    that table; otherwise naming the first would pick a value arbitrarily.
    """
    reported = [e for e in evidence if e.reported]
    for e in reported:
        if e.location.startswith("table"):
            same = [x for x in reported if x.location.startswith("table")
                    and (x.table, x.page) == (e.table, e.page)]
            columns = {x.column_header for x in same if x.column_header}
            rows = {x.row_label for x in same if x.row_label}
            return {k: v for k, v in {
                "table": e.table, "page": e.page, "section": e.section,
                "column": columns.pop() if len(columns) == 1 and not rows else None,
                "row": rows.pop() if len(rows) == 1 and not columns else None,
            }.items() if v is not None}
    if reported:
        e = reported[0]
        return {k: v for k, v in {"page": e.page, "quote": e.text, "section": e.section}.items()
                if v is not None}
    return {}


def _log_rejections(rejections: list[MetricRejection], source: str):
    path = os.environ.get(REJECTION_LOG_ENV)
    if not path or not rejections:
        return
    stamp = datetime.now(timezone.utc).isoformat()
    try:
        with open(path, "a", encoding="utf-8") as stream:
            for r in rejections:
                stream.write(json.dumps({"time": stamp, "source": source, **asdict(r),
                                         "tried": list(r.tried)}, ensure_ascii=False) + "\n")
    except OSError:
        pass  # logging must never break extraction


def check_proposals(content: PaperContent, proposals: list[ProposedMetric]
                    ) -> tuple[list[str], dict, dict, list[MetricRejection], MetricAnalysis]:
    """Accepted names (model wording), their evidence and locations, and rejections."""
    analysis = analyze_metrics(content, requested=[p.name for p in proposals])
    supported = {s.name: s for s in analysis.scores if s.reported}
    mentioned = {s.name for s in analysis.scores}
    accepted, evidence, locations, rejections = [], {}, {}, []
    for p in proposals:
        canonical = resolve_metric_name(p.name, analysis.aliases)
        key = canonical or p.name
        tried = tuple(alternative_names(p.name))
        if key in supported or p.name in supported:
            score = supported.get(key) or supported[p.name]
            accepted.append(p.name)
            evidence[p.name] = score.evidence
            locations[p.name] = {**_location_from(score.evidence),
                                 **{k: v for k, v in p.location().items() if k in ("row", "dataset")}}
            if p.evidence:
                locations[p.name].setdefault("quote", p.evidence)
            continue
        table_evidence, table_location = _verify_table_location(p, key, content, analysis.aliases)
        quote_evidence, quote_reason, quote_location = _verify_quote(p, key, content, analysis.aliases)
        if quote_evidence or table_evidence:
            accepted.append(p.name)
            evidence[p.name] = [e for e in (table_evidence, quote_evidence) if e]
            locations[p.name] = {**quote_location, **table_location,
                                 **{k: v for k, v in p.location().items()
                                    if k not in table_location and k not in quote_location}}
            continue
        ranker_reasons = Counter(r.reason for r in analysis.rejections.get(key, []))
        ranker_reasons += Counter(r.reason for r in analysis.rejections.get(p.name, []))
        if ranker_reasons:
            reason = ranker_reasons.most_common(1)[0][0]
            example = next(r.text for name in (key, p.name)
                           for r in analysis.rejections.get(name, []) if r.reason == reason)
            detail = f"{REJECTION_REASONS[reason]}: {example[:160]!r}"
        elif key in mentioned or p.name in mentioned:
            reason, detail = "unconfirmed", REJECTION_REASONS["unconfirmed"]
        elif quote_reason:
            reason, detail = quote_reason, REJECTION_REASONS[quote_reason]
        else:
            reason, detail = "not_found", REJECTION_REASONS["not_found"]
        if quote_reason and reason != quote_reason:
            detail += f"; cited quote: {REJECTION_REASONS[quote_reason]}"
        rejections.append(MetricRejection(p.name, reason, detail, tried, p.evidence, p.location()))
    return accepted, evidence, locations, rejections, analysis


def _as_proposals(names) -> list[ProposedMetric]:
    return [n if isinstance(n, ProposedMetric) else ProposedMetric(str(n)) for n in names]


def select_metrics(content: PaperContent, top_k: int = 5, model: str | None = None,
                   api_base: str | None = None, api_key: str | None = None,
                   use_llm: bool = True) -> MetricSelection:
    """Select names once for the Python API, CLI, and agent tool."""
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    reason = None
    rejections: list[MetricRejection] = []
    if use_llm:
        proposed, reason = llm_metrics(content, top_k, model, api_base, api_key)
        if proposed is not None:
            if not proposed:
                reason = ("the LLM returned no evaluation metrics; this does not confirm "
                          "the paper has none. Check the extracted text and section "
                          "selection before using this result")
                return MetricSelection([], "llm", reason)
            proposals = _as_proposals(proposed)
            accepted, evidence, locations, rejections, _ = check_proposals(content, proposals)
            _log_rejections(rejections, "llm")
            if rejections:
                reason = "rejected model names: " + "; ".join(
                    f"{r.name} ({r.reason})" for r in rejections)
            if accepted:
                return MetricSelection(accepted, "llm", reason, evidence=evidence,
                                       rejections=rejections, locations=locations)
            reason = (reason or "no supported model names") + "; using dictionary ranking"
    elif not any(s.text.strip() for s in content.sections):
        reason = ("no text was extracted from the PDF; it may be scanned or image-only "
                  "(OCR is needed), so an empty result does not mean the paper reports no metrics")
    analysis = analyze_metrics(content)
    scores = [s for s in analysis.scores if s.reported][:top_k]
    return MetricSelection([s.name for s in scores], "dictionary", reason, scores,
                           {s.name: s.evidence for s in scores}, rejections,
                           {s.name: _location_from(s.evidence) for s in scores})
