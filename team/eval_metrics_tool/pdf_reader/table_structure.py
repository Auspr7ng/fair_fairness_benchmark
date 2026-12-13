"""Interpret table rows as (row label, column header, value) cells.

Pure functions over lists of strings, so every tool that reads tables (ranker,
selector, record initializer) relates headers, row labels, and values the
same way. No PDF library is needed here.
"""

import re
from dataclasses import dataclass

# A number as printed in a result cell: "92.0", ".87", "−3.1", "85.1%",
# "85.1 ± 0.3", "85.1 (0.3)", "**85.1**", "85.1†", "85.1 ↑".
_NUMBER = r"[-+−–]?(?:\d+(?:[.,]\d+)?|\.\d+)(?:[eE][-+]?\d+)?"
_CELL_NUMBER = re.compile(
    rf"^\s*[*_]*\s*(?P<value>{_NUMBER})\s*(?P<pct>%)?\s*[*_]*"
    rf"(?:\s*(?:±|\+/-|\+-)\s*{_NUMBER}\s*%?|\s*\(\s*±?\s*{_NUMBER}\s*%?\s*\))?"
    r"\s*[*_†‡§¶⋆★∗]*\s*[↑↓]?\s*$"
)


def parse_number(cell: str) -> float | None:
    """The main value printed in a cell, or None if the cell is not a number.

    The central estimate of "85.1 ± 0.3" is returned; percentages keep their
    printed scale (85.1% -> 85.1). Thousands separators are not supported:
    "1,234" is read as 1.234 only when it has exactly one comma and decimals.
    """
    match = _CELL_NUMBER.match(cell or "")
    if not match:
        return None
    raw = match.group("value").replace("−", "-").replace("–", "-")
    if "," in raw:
        whole, _, frac = raw.partition(",")
        if len(frac) == 3:  # 1,234 is a thousands separator, not a decimal
            raw = whole + frac
        else:
            raw = whole + "." + frac
    try:
        return float(raw)
    except ValueError:
        return None


def is_numeric(cell: str) -> bool:
    return parse_number(cell) is not None


def header_row_count(rows: list[list[str]], limit: int = 3) -> int:
    """Leading rows without numeric cells (at most ``limit``), but at least 1."""
    n = 0
    for row in rows[:limit]:
        if any(is_numeric(c) for c in row):
            break
        n += 1
    return max(n, 1)


def label_column_count(rows: list[list[str]], header_rows: int) -> int:
    """Leading columns whose body cells are mostly text (method, dataset, ...)."""
    body = rows[header_rows:]
    if not body:
        return 1
    width = max(len(r) for r in rows)
    n = 0
    for c in range(width - 1):  # the last column is never only a label
        cells = [r[c] for r in body if c < len(r) and r[c]]
        if cells and sum(not is_numeric(x) for x in cells) >= 0.6 * len(cells):
            n += 1
        else:
            break
    return max(n, 1)


@dataclass(frozen=True)
class TableCell:
    """One value cell with the labels that give it meaning."""
    row: int                     # 1-based row index in the table
    column: int                  # 1-based column index
    text: str
    value: float | None
    row_label: str               # e.g. "Adult / Ours"
    row_labels: tuple[str, ...]
    column_header: str           # e.g. "COMPAS / Acc"
    column_headers: tuple[str, ...]
    group: str = ""              # a spanning body row such as "Adult dataset"

    def describe(self) -> str:
        parts = [f"row {self.row_label!r}" if self.row_label else f"row {self.row}",
                 f"column {self.column_header!r}" if self.column_header else f"column {self.column}"]
        if self.group:
            parts.append(f"group {self.group!r}")
        return ", ".join(parts)


def _fill_right(row: list[str], width: int) -> list[str]:
    """Spread a spanning header ("Adult" over two columns) to the empty cells after it."""
    out, last = [], ""
    for c in range(width):
        cell = row[c] if c < len(row) else ""
        if cell:
            last = cell
            out.append(cell)
        else:
            out.append(last)
    return out


def column_headers(rows: list[list[str]], header_rows: int | None = None) -> list[tuple[str, ...]]:
    """Header path for each column, top to bottom ("COMPAS", "Acc")."""
    if not rows:
        return []
    n = header_rows or header_row_count(rows)
    width = max(len(r) for r in rows)
    grid = []
    for i, row in enumerate(rows[:n]):
        padded = [row[c] if c < len(row) else "" for c in range(width)]
        # Group rows above the last header row span columns; the leaf row does not.
        grid.append(_fill_right(padded, width) if i < n - 1 else padded)
    paths = []
    for c in range(width):
        parts: list[str] = []
        for row in grid:
            if row[c] and row[c] not in parts:
                parts.append(row[c])
        paths.append(tuple(parts))
    return paths


def table_cells(rows: list[list[str]], header_rows: int | None = None) -> list[TableCell]:
    """Every non-empty body cell outside the label columns, with its labels.

    Empty label cells inherit the label above (a dataset written once for a
    block of rows). A body row with text only in its first cell is a group
    label for the rows below it.
    """
    if not rows:
        return []
    n = header_rows or header_row_count(rows)
    headers = column_headers(rows, n)
    n_labels = label_column_count(rows, n)
    width = max(len(r) for r in rows)
    cells: list[TableCell] = []
    previous = [""] * n_labels
    group = ""
    for r in range(n, len(rows)):
        row = [rows[r][c] if c < len(rows[r]) else "" for c in range(width)]
        if row[0] and not any(row[1:]):
            group = row[0]
            previous = [""] * n_labels
            continue
        body = [x for x in row[n_labels:] if x]
        leaf = rows[n - 1] if n else []
        repeats_labels = n_labels > 0 and all(
            row[c] and c < len(leaf) and row[c] == leaf[c] for c in range(n_labels))
        if body and not any(is_numeric(x) for x in row) and (len(body) >= 2 or repeats_labels):
            # A repeated header row starts a new block with its own columns.
            headers = [(*headers[c][:-1], row[c]) if row[c] and c < len(headers) and headers[c]
                       else ((row[c],) if row[c] else (headers[c] if c < len(headers) else ()))
                       for c in range(width)]
            continue
        labels = []
        for c in range(n_labels):
            # Inherit only for outer label columns (dataset written once).
            label = row[c] or (previous[c] if c < n_labels - 1 else "")
            labels.append(label)
        previous = labels
        label_parts = tuple(x for x in labels if x)
        for c in range(n_labels, width):
            if not row[c]:
                continue
            path = headers[c] if c < len(headers) else ()
            cells.append(TableCell(
                row=r + 1, column=c + 1, text=row[c], value=parse_number(row[c]),
                row_label=" / ".join(label_parts), row_labels=label_parts,
                column_header=" / ".join(path), column_headers=path, group=group,
            ))
    return cells


def table_as_text(rows: list[list[str]], caption: str = "", label: str = "",
                  header_rows: int | None = None) -> str:
    """Render a table as pipe-separated rows that keep headers next to values."""
    if not rows:
        return ""
    n = header_rows or header_row_count(rows)
    headers = column_headers(rows, n)
    lines = []
    if label or caption:
        lines.append(" ".join(x for x in (f"[{label}]" if label else "", caption) if x))
    lines.append("| " + " | ".join(" / ".join(h) for h in headers) + " |")
    lines.append("|" + "---|" * len(headers))
    for row in rows[n:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)
