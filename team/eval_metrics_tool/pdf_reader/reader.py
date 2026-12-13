"""PDF -> per-page text and tables. No section splitting or scoring here.

Tables come from two detectors:

* ``ruled``: pdfplumber's line-based detector, for tables drawn with a grid.
* ``text``: rows of words aligned into columns by large horizontal gaps. Most
  academic tables are borderless ("booktabs"), which the line detector misses.

Each table keeps its rows exactly as read, plus a ``TableInfo`` that records
its caption, position, detector, and header row count, so later tools can tie
every value to its column header and row label (see ``table_structure``).
"""

import os
import re
import statistics
from dataclasses import dataclass, field

import pdfplumber

from .table_structure import header_row_count, is_numeric

# Word gap as a fraction of font size. pdfplumber's default fixed 3pt gap glues
# words in tightly set papers ("averageprecision", "8 RelatedWork"). Passing
# x_tolerance_ratio=None to read_pdf keeps that default.
X_TOLERANCE_RATIO = 0.15

# Aligned-text tables: a gap wider than this many font heights separates
# columns; ordinary word spacing is about a third of the font height.
COLUMN_GAP_RATIO = 0.9
_MAX_CELL_CHARS = 40  # longer chunks are prose (e.g. the other column of a page)
_CAPTION = re.compile(r"^\s*(?:table|tab\.)\s*([IVX\d]+[a-z]?)\s*[:.|—–-]?", re.I)


class PDFReadError(Exception):
    """The file exists but could not be read as a PDF."""


@dataclass
class TableInfo:
    """Where a table came from and how to read its rows."""
    caption: str = ""
    bbox: tuple[float, float, float, float] | None = None  # x0, top, x1, bottom
    source: str = "ruled"   # "ruled" (grid lines) or "text" (aligned words)
    header_rows: int = 0    # 0 = infer from the rows

    @property
    def label(self) -> str:
        """"Table 2" from a caption such as "Table 2: Results ..."; else ""."""
        match = _CAPTION.match(self.caption)
        return f"Table {match.group(1)}" if match else ""


@dataclass
class PdfPage:
    text: str
    tables: list[list[list[str]]]  # each table is a list of rows of cleaned cells
    table_info: list[TableInfo] = field(default_factory=list)  # parallel to tables


# pdfplumber emits NUL for glyphs without a Unicode mapping (often symbols
# such as Δ); show them as the replacement character instead of a control code.
_UNMAPPED = str.maketrans({"\x00": "\ufffd"})


def _clean(cell) -> str:
    return " ".join((cell or "").translate(_UNMAPPED).split())


def _lines(words: list[dict]) -> list[list[dict]]:
    """Group words into visual lines by vertical position."""
    lines: list[list[dict]] = []
    for word in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines:
            last = lines[-1]
            height = max(1.0, last[0]["bottom"] - last[0]["top"])
            if abs(word["top"] - last[0]["top"]) <= 0.4 * height:
                last.append(word)
                continue
        lines.append([word])
    return [sorted(line, key=lambda w: w["x0"]) for line in lines]


def _chunks(line: list[dict]) -> list[dict]:
    """Split one line into cells wherever the gap is much wider than a space."""
    height = statistics.median(w["bottom"] - w["top"] for w in line) or 10.0
    gap = max(COLUMN_GAP_RATIO * height, 6.0)
    chunks, current = [], [line[0]]
    for word in line[1:]:
        if word["x0"] - current[-1]["x1"] > gap:
            chunks.append(current)
            current = [word]
        else:
            current.append(word)
    chunks.append(current)
    return [{"text": " ".join(w["text"] for w in c), "x0": c[0]["x0"], "x1": c[-1]["x1"],
             "top": min(w["top"] for w in c), "bottom": max(w["bottom"] for w in c)}
            for c in chunks]


def _overlaps(a0, a1, b0, b1, slack=0.0) -> bool:
    return a0 < b1 + slack and b0 < a1 + slack


def _columns(body: list[list[dict]]) -> list[list[float]]:
    """Column x-ranges: merged x-ranges of the body cells."""
    spans = sorted([c["x0"], c["x1"]] for line in body for c in line)
    merged: list[list[float]] = []
    for x0, x1 in spans:
        if merged and x0 <= merged[-1][1] + 2:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])
    return merged


def _assign(line: list[dict], columns: list[list[float]]) -> list[str]:
    cells = [""] * len(columns)
    for chunk in line:
        hits = [i for i, (x0, x1) in enumerate(columns) if _overlaps(chunk["x0"], chunk["x1"], x0, x1)]
        if hits:
            i = hits[0]  # a spanning header sits in its first column
        else:
            centre = (chunk["x0"] + chunk["x1"]) / 2
            i = min(range(len(columns)), key=lambda k: abs(centre - sum(columns[k]) / 2))
        cells[i] = f"{cells[i]} {chunk['text']}".strip()
    return cells


def _aligned_tables(words: list[dict], exclude: list[tuple]) -> list[tuple[list[list[str]], tuple]]:
    """Borderless tables: runs of lines whose words form aligned columns."""
    lines = _lines(words)
    candidates = []
    for line in lines:
        chunks = _chunks(line)
        tabular = len(chunks) >= 2 and all(len(c["text"]) <= _MAX_CELL_CHARS for c in chunks)
        candidates.append(chunks if tabular else None)
    tables = []
    i = 0
    while i < len(lines):
        if candidates[i] is None:
            i += 1
            continue
        block = [candidates[i]]
        j = i + 1
        while j < len(lines) and candidates[j] is not None:
            height = max(1.0, block[-1][0]["bottom"] - block[-1][0]["top"])
            if candidates[j][0]["top"] - block[-1][0]["bottom"] > 2.5 * height:
                break
            block.append(candidates[j])
            j += 1
        i = j
        numeric_lines = [ln for ln in block if sum(is_numeric(c["text"]) for c in ln[1:]) >= 1]
        if len(block) < 2 or not numeric_lines or sum(
                is_numeric(c["text"]) for ln in block for c in ln) < 2:
            continue
        top = min(c["top"] for ln in block for c in ln)
        bottom = max(c["bottom"] for ln in block for c in ln)
        x0 = min(c["x0"] for ln in block for c in ln)
        x1 = max(c["x1"] for ln in block for c in ln)
        if any(_overlaps(top, bottom, b[1], b[3]) and _overlaps(x0, x1, b[0], b[2]) for b in exclude):
            continue  # already read as a ruled table
        first_body = next(k for k, ln in enumerate(block) if ln in numeric_lines)
        columns = _columns(block[first_body:])
        if len(columns) < 2:
            continue
        rows = [_assign(ln, columns) for ln in block]
        tables.append((rows, (x0, top, x1, bottom)))
    return tables


def _caption_for(lines: list[list[dict]], bbox: tuple | None) -> str:
    """The "Table N: ..." text nearest above (else below) a table's box."""
    if bbox is None:
        return ""
    x0, top, x1, bottom = bbox
    best, best_distance = "", None
    for k, line in enumerate(lines):
        text = " ".join(w["text"] for w in line)
        if not _CAPTION.match(text):
            continue
        line_top, line_bottom = line[0]["top"], max(w["bottom"] for w in line)
        if line_bottom <= top + 1:
            distance = top - line_bottom
        elif line_top >= bottom - 1:
            distance = (line_top - bottom) * 1.5  # captions are usually above tables
        else:
            continue
        if distance > 120:
            continue
        # A caption continues until a line ends with a full stop (max 3 lines).
        parts = [text]
        for follow in lines[k + 1:k + 3]:
            if parts[-1].rstrip().endswith("."):
                break
            if follow[0]["top"] >= top - 1 and line_bottom <= top + 1:
                break  # do not run into the table itself
            parts.append(" ".join(w["text"] for w in follow))
        if best_distance is None or distance < best_distance:
            best, best_distance = " ".join(parts), distance
    return best


def _read_page(page, x_tolerance_ratio) -> PdfPage:
    text = (page.extract_text(x_tolerance_ratio=x_tolerance_ratio) or "").translate(_UNMAPPED)
    tables: list[list[list[str]]] = []
    info: list[TableInfo] = []
    ruled_boxes = []
    try:
        found = page.find_tables()
    except Exception:  # a bad table must not sink the whole paper
        found = []
    for table in found:
        try:
            rows = [[_clean(c) for c in row] for row in table.extract()]
        except Exception:
            continue
        if not rows:
            continue
        tables.append(rows)
        ruled_boxes.append(tuple(table.bbox))
        info.append(TableInfo(bbox=tuple(table.bbox), source="ruled"))
    try:
        words = page.extract_words(x_tolerance_ratio=x_tolerance_ratio)
        for word in words:
            word["text"] = word["text"].translate(_UNMAPPED)
    except Exception:
        words = []
    lines = _lines(words) if words else []
    if words:
        for rows, bbox in _aligned_tables(words, ruled_boxes):
            tables.append(rows)
            info.append(TableInfo(bbox=bbox, source="text"))
    for rows, item in zip(tables, info):
        item.caption = _caption_for(lines, item.bbox)
        item.header_rows = header_row_count(rows)
    return PdfPage(text, tables, info)


def read_pdf(pdf_path: str,
             x_tolerance_ratio: float | None = X_TOLERANCE_RATIO) -> list[PdfPage]:
    """One PdfPage per page, in order.

    Raises FileNotFoundError if the file is missing and PDFReadError if it is
    not a readable PDF.
    """
    if not os.path.isfile(pdf_path):
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    pages: list[PdfPage] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                pages.append(_read_page(page, x_tolerance_ratio))
    except Exception as exc:
        raise PDFReadError(f"Could not read {pdf_path!r} as a PDF: {exc}") from exc
    return pages
