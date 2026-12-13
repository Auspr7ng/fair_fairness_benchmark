"""Read a metric's value at a cited source location.

A location names where a value is reported: a table (and its row and column),
a page, a dataset or experimental condition, and/or a verbatim quote. The
metric selector produces locations from verified evidence; agents can pass
the locations they cite. A value is taken only from the paper itself: a
number proposed alongside a location is used to choose between candidates at
that location, never stored on its own.
"""

import math
import re
from dataclasses import asdict, dataclass

from team.eval_metrics_tool.pdf_reader.table_structure import table_cells
from team.eval_metrics_tool.section_splitter import PaperContent, Section
from .evidence import _Evidence, _context_features, _section_features
from .table_values import cell_mentions, cell_metric, label_matches, table_source
from .text_values import _crawl_text

LOCATION_FIELDS = ("page", "table", "row", "column", "dataset", "condition", "quote", "section", "value")


@dataclass(frozen=True)
class SourceLocation:
    page: int | None = None
    table: str | None = None      # "Table 2"
    row: str | None = None        # row label, e.g. "Ours"
    column: str | None = None     # column header, e.g. "Acc" or "Adult / Acc"
    dataset: str | None = None
    condition: str | None = None  # e.g. "sensitive attribute: race", "ε = 0.1"
    quote: str | None = None      # verbatim text that states the value
    section: str | None = None
    value: float | None = None    # a proposed value; only used to choose among candidates

    @classmethod
    def parse(cls, location) -> "SourceLocation":
        """From a SourceLocation, a dict, an object with matching attributes, or a quote string."""
        if isinstance(location, cls):
            return location
        if isinstance(location, str):
            return cls(quote=location)
        if isinstance(location, dict):
            data = {k: location.get(k) for k in LOCATION_FIELDS}
            data["quote"] = data["quote"] or location.get("evidence") or location.get("text")
        else:
            data = {k: getattr(location, k, None) for k in LOCATION_FIELDS}
            data["quote"] = data["quote"] or getattr(location, "evidence", None)
            # MetricEvidence keeps 1-based indexes in row/column and labels separately.
            for key, label in (("row", "row_label"), ("column", "column_header")):
                text = getattr(location, label, None)
                if text or not isinstance(data[key], str):
                    data[key] = text
        page = data.get("page")
        if isinstance(page, str) and page.strip().isdigit():
            page = int(page)
        data["page"] = page if isinstance(page, int) and not isinstance(page, bool) and page > 0 else None
        value = data.get("value")
        data["value"] = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(value) else None
        for key in ("table", "row", "column", "dataset", "condition", "quote", "section"):
            text = data.get(key)
            data[key] = " ".join(str(text).split()) if text not in (None, "") else None
        return cls(**data)

    def is_empty(self) -> bool:
        return not any(v is not None for v in asdict(self).values())


def _norm(text) -> str:
    return " ".join((text or "").replace("−", "-").casefold().split())


def _table_matches(location: SourceLocation, table) -> bool:
    if location.table:
        want = _norm(location.table)
        if _norm(table.label) == want or _norm(table.caption).startswith(want):
            return True
        return not table.caption and location.page is not None and table.page == location.page
    return location.page is None or table.page == location.page


def _column_matches(location: SourceLocation, cell) -> bool:
    if not location.column:
        return True
    want = _norm(location.column)
    header = _norm(cell.column_header)
    return bool(header) and (want == header or want in header
                             or any(want == _norm(p) for p in cell.column_headers))


def _from_tables(paper, metric, location, weights, aliases):
    out = []
    for table in paper.tables:
        if not _table_matches(location, table):
            continue
        cells = table_cells(table.rows, table.header_rows or None)
        for cell in cells:
            if cell.value is None or not math.isfinite(cell.value):
                continue
            named = cell_metric(cell, [metric], aliases)
            if named != metric and not (location.column and _column_matches(location, cell)
                                        and named is None):
                continue
            if not _column_matches(location, cell):
                continue
            if location.row and not label_matches(location.row, cell):
                continue
            if location.dataset and not cell_mentions(location.dataset, table, cell, cells):
                continue
            if location.condition and not cell_mentions(location.condition, table, cell, cells):
                continue
            context = " | ".join(table.rows[cell.row - 1])
            features = (["location_match", "table_alignment"] + _section_features(table.section)
                        + _context_features(context))
            score = sum(weights[f] for f in features)
            out.append(_Evidence(metric, cell.value, score, context, tuple(features),
                                 {**table_source(table, cell), "method": "location"}))
    return out


def _find_quote_section(paper, quote):
    want = _norm(quote)
    for section in paper.sections:
        if want and want[:60] in _norm(section.text):
            return section
    tokens = set(re.findall(r"[\w.%]+", want))
    best, best_hits = None, 0
    for section in paper.sections:
        hits = len(tokens & set(re.findall(r"[\w.%]+", _norm(section.text))))
        if hits > best_hits:
            best, best_hits = section, hits
    return best if tokens and best_hits >= 0.85 * len(tokens) else None


def _from_quote(paper, metric, location, weights, window, aliases):
    section = _find_quote_section(paper, location.quote)
    if section is None or section.kind == "references":
        return []
    mini = PaperContent([Section(section.kind, section.heading, location.quote, 0, len(location.quote))])
    found = _crawl_text(mini, [metric], weights, window, aliases=aliases)
    page = paper.page_of(section.start) if paper.page_starts else None
    out = []
    for item in found:
        # The number must be printed in the paper, not only in the quote.
        if not any(re.search(rf"(?<![\d.]){re.escape(t)}(?!\d)", section.text.replace("−", "-"))
                   for t in _number_texts(item.value)):
            continue
        source = {"quote": location.quote, "section": section.kind, "method": "location"}
        if page:
            source["page"] = location.page or page
        out.append(_Evidence(metric, item.value, item.score + weights["location_match"], item.context,
                             item.features + ("location_match",), source))
    return out


def _number_texts(value: float) -> list[str]:
    """How a value may be printed: 0.87 as "0.87" or ".87"; 92.0 as "92"."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    out = [text]
    if text.startswith("0."):
        out.append(text[1:])
    elif text.startswith("-0."):
        out.append("-" + text[2:])
    return out


def evidence_at_location(paper, metric, location, weights, *, window=140, aliases=None):
    """Candidate values for ``metric`` read at ``location`` (empty if none)."""
    location = SourceLocation.parse(location)
    if location.is_empty():
        return []
    items = []
    if location.table or location.column or location.row:
        items.extend(_from_tables(paper, metric, location, weights, aliases))
    if location.quote:
        items.extend(_from_quote(paper, metric, location, weights, window, aliases))
    if location.value is not None and len({i.value for i in items}) > 1:
        agreeing = [i for i in items if math.isclose(i.value, location.value, rel_tol=1e-9, abs_tol=1e-9)]
        items = agreeing or items
    return items
