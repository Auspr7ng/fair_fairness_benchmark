"""Find reported metric values in tables and selected plain-text rows.

Each value cell is read together with its column header path ("Adult / Acc"),
row labels ("Ours"), and any group row above it, so a value is tied to the
metric, method, dataset, and condition it belongs to.
"""

import math
import re

from team.eval_metrics_tool.metric_matcher import find_requested_metrics, normalize_metric, resolve_metric_name
from team.eval_metrics_tool.pdf_reader.table_structure import table_cells
from .evidence import _NUMBER, _Evidence, _context_features, _section_features

_TABLE_VALUE = re.compile(
    rf'(?<![\w.])(?P<value>{_NUMBER})(?:\s*(?:±|\+/-)\s*{_NUMBER})?\s*%?(?!\w)'
)
# Common compact headers in ML result tables, including FFB Table 4. The
# teammate's matcher deliberately treats short acronyms more conservatively in
# prose, so table header aliases are handled here without changing that rule.
_TABLE_HEADERS = {
    'acc': 'Accuracy', 'auc': 'AUC', 'ap': 'mAP', 'f1': 'F1',
    'dp': 'Demographic Parity', 'abcc': 'ABCC', 'prule': 'p%-rule',
    'eodd': 'Equalized Odds', 'eopp': 'Equal Opportunity',
}


def _squash(text) -> str:
    return re.sub(r'[\s\-_./]+', ' ', (text or '').casefold()).strip()


def mentions(needle, *haystacks) -> bool:
    """Whether a dataset/condition name appears in any of the label strings."""
    want = _squash(needle)
    return bool(want) and any(want in _squash(h) for h in haystacks if h)


def cell_mentions(needle, table, cell, cells) -> bool:
    """Whether a cell's own labels name a dataset/condition. The caption counts
    only when no header, row label, or group in the table names it: a caption
    such as "Results on Adult and COMPAS" covers every column."""
    if mentions(needle, cell.column_header, cell.row_label, cell.group):
        return True
    in_labels = any(mentions(needle, c.column_header, c.row_label, c.group) for c in cells)
    return not in_labels and mentions(needle, table.caption)


def label_matches(want, cell) -> bool:
    """A requested row label equals one of the cell's row labels (or their join);
    a longer label may also match by containment ("Ours" in "Ours (FairMixup)")."""
    target = _squash(want)
    labels = [_squash(x) for x in (*cell.row_labels, cell.row_label)]
    if target in labels:
        return True
    return len(target) >= 3 and any(target in x.split() or x.startswith(target) for x in labels)


def header_metric(text, wanted, aliases=None):
    """The wanted metric a header (or row label) names, else None."""
    if not text:
        return None
    matches = find_requested_metrics(text, wanted, aliases=aliases)
    names = {m.metric for m in matches if m.metric in wanted}
    if len(names) == 1:
        return names.pop()
    alias = _TABLE_HEADERS.get(text.strip().lower().rstrip('.'))
    if alias in wanted:
        return alias
    resolved = resolve_metric_name(text, aliases)
    return resolved if resolved in wanted else None


def cell_metric(cell, wanted, aliases=None):
    """Metric for a value cell: its column header, else its row label (transposed tables)."""
    for part in reversed(cell.column_headers):
        metric = header_metric(part, wanted, aliases)
        if metric:
            return metric
    if cell.row_labels:
        return header_metric(cell.row_labels[-1], wanted, aliases)
    return None


def table_source(table, cell):
    return {k: v for k, v in {
        'page': table.page or None, 'table': table.label or None,
        'row': cell.row_label or None, 'column': cell.column_header or None,
        'group': cell.group or None, 'caption': table.caption or None,
    }.items() if v is not None}


def _crawl_tables(paper, wanted, weights, row_label, dataset=None, condition=None, aliases=None):
    """Values aligned with a metric header, optionally restricted to a row,
    dataset, or experimental condition (matched in headers, labels, groups, or caption)."""
    evidence = []
    found = False
    for table in paper.tables:
        cells = table_cells(table.rows, table.header_rows or None)
        for cell in cells:
            if cell.value is None or not math.isfinite(cell.value):
                continue
            raw_row = table.rows[cell.row - 1]
            if row_label is not None:
                if not any(c.strip().casefold() == row_label.strip().casefold() for c in raw_row):
                    continue
                found = True
            if dataset and not cell_mentions(dataset, table, cell, cells):
                continue
            if condition and not cell_mentions(condition, table, cell, cells):
                continue
            metric = cell_metric(cell, wanted, aliases)
            if metric is None or metric not in wanted:
                continue
            context = ' | '.join(raw_row)
            features = ['table_alignment'] + _section_features(table.section) + _context_features(context)
            if dataset or condition:
                features.append('condition_match')
            score = sum(weights[f] for f in features)
            evidence.append(_Evidence(metric, cell.value, score, context, tuple(features),
                                      table_source(table, cell)))
    return evidence, found


def _crawl_unruled_table_row(paper, wanted, weights, row_label):
    """Read a selected row when PDF extraction leaves a table as plain text.

    A preceding whitespace-separated metric header supplies the column order.
    The caller must specify the row label: guessing a row from a paper with
    several datasets or methods would produce an arbitrary baseline.
    """
    evidence = []
    label = re.compile(
        r'^\s*' + r'\s+'.join(map(re.escape, row_label.split())) + r'\s+(?=[-+]?\d)',
        re.I,
    )
    for section in paper.sections:
        if section.kind == 'references':
            continue
        headers = []
        header_line = -100
        for line_number, line in enumerate(section.text.splitlines()):
            tokens = line.strip().split()
            recognized = [(_TABLE_HEADERS.get(token.lower()) or normalize_metric(token))
                          for token in tokens]
            recognized = [name for name in recognized if name]
            if recognized and len(recognized) >= len(tokens) - 2:
                headers = recognized
                header_line = line_number
                continue
            match = label.match(line)
            if not match or not headers or line_number - header_line > 40:
                continue
            values = [float(m.group('value')) for m in _TABLE_VALUE.finditer(line[match.end():])]
            if len(values) < len(headers):
                continue
            context = line.strip()
            features = ['table_alignment'] + _section_features(section.kind)
            score = sum(weights[f] for f in features)
            for metric, value in zip(headers, values):
                if metric in wanted and math.isfinite(value):
                    evidence.append(_Evidence(metric, value, score, context,
                                              tuple(features), {'row': row_label, 'quote': context}))
    return evidence
