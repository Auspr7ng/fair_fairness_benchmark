"""Rank metrics from sections and tables. Pure functions over plain data."""

import re
from collections import Counter
from dataclasses import dataclass, field

from team.eval_metrics_tool.metric_matcher import (METRICS, discover_metric_names, find_metrics,
                                                   find_requested_metrics, learn_abbreviations)
from team.eval_metrics_tool.pdf_reader.table_structure import (column_headers, header_row_count,
                                                               is_numeric)
from .evidence import MetricEvidence, Rejection, classify_use
from team.eval_metrics_tool.section_splitter import (ABSTRACT, RELATED, REFERENCES, RESULTS,
                                                     PaperContent, Section, Table)

# Heuristic weights, meant to be tuned. Higher = stronger evidence that a metric
# is one the paper actually reports. A weight of 0 ignores that location.
WEIGHTS = {
    "table_header": 5,    # column/row label of a table
    "table_cell": 3,      # any other table cell
    "caption": 3,         # "Table 2: ..." / "Figure 3: ..." lines
    "abstract": 3,
    "results": 2,         # Experiments / Results / Evaluation sections
    "other": 1,           # anywhere else
    RELATED: 0,           # Related Work: other people's metrics
    REFERENCES: 0,
}

# Section kind -> weights key for ordinary prose.
_SECTION_KEY = {ABSTRACT: "abstract", RESULTS: "results",
                RELATED: RELATED, REFERENCES: REFERENCES}

_CAPTION = re.compile(r"^\s*(?:table|fig\.?|figure)\s*\d+\s*[:.|—-]", re.I)
# Sentence ends, but not after "et al.", "e.g.", "Fig.", "Tab.", "Eq.", "vs.".
_SENTENCE = re.compile(
    r"(?<!\bet al)(?<!\be\.g)(?<!\bi\.e)(?<!\bFig)(?<!\bTab)(?<!\bEq)(?<!\bvs)(?<!\bcf)"
    r"(?<=[.!?])\s+(?=[A-Z\[(“\"])")


@dataclass
class MetricScore:
    name: str
    score: int = 0
    where: Counter = field(default_factory=Counter)  # location -> mention count
    example: str = ""
    reported: bool = False
    evidence: list[MetricEvidence] = field(default_factory=list)


@dataclass
class MetricAnalysis:
    """Ranked candidates plus every mention that was rejected, and why."""
    scores: list[MetricScore]
    rejections: dict[str, list[Rejection]] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)  # abbreviations the paper defines


class _State:
    def __init__(self, requested, aliases, content):
        self.scores: dict[str, MetricScore] = {}
        self.rejections: dict[str, list[Rejection]] = {}
        self.requested = tuple(requested)
        self.aliases = aliases
        self.content = content

    def page(self, offset):
        return self.content.page_of(offset) if self.content.page_starts else None

    def find(self, text, context_given):
        if self.requested:
            return find_requested_metrics(text, self.requested, context_given=context_given,
                                          aliases=self.aliases)
        found = find_metrics(text, context_given=context_given, aliases=self.aliases)
        if not context_given:
            taken = [(m.start, m.end) for m in found]
            found += [m for m in discover_metric_names(text)
                      if all(m.end <= a or m.start >= b for a, b in taken)]
        return found

    def judge(self, text, match, section_kind, location, weight, **where):
        evidence, reason = classify_use(text, match, section_kind, location, **where)
        if evidence is None:
            self.rejections.setdefault(match.metric, []).append(Rejection(
                match.metric, reason, text.strip(), section_kind, location, where.get("page")))
            return
        if match.metric not in self.requested and match.metric not in self.aliases.values() \
                and _is_discovered(match) and not (
                evidence.reported and evidence.basis in ("reported value", "report statement")):
            return  # a discovered custom name needs a direct value or report statement
        _record(self.scores, match.metric, location, weight, evidence)


_DICTIONARY_NAMES = frozenset(spec.name for spec in METRICS)


def _is_discovered(match) -> bool:
    return match.metric not in _DICTIONARY_NAMES


def _record(scores: dict, metric: str, location: str, weight: int, evidence: MetricEvidence):
    if weight <= 0:
        return
    s = scores.setdefault(metric, MetricScore(metric))
    s.score += weight
    s.where[location] += 1
    s.example = s.example or evidence.text
    s.reported = s.reported or evidence.reported
    if evidence not in s.evidence:
        s.evidence.append(evidence)


def _units(section: Section):
    """(text, location kind, start offset) for captions and for each sentence.

    Lines are joined (and end-of-line hyphenation undone) so a metric name or
    its value wrapped onto the next line is still read in one sentence.
    """
    lines = section.text.splitlines(keepends=True)
    offsets, pos = [], section.start
    for line in lines:
        offsets.append(pos)
        pos += len(line)
    buffer, starts = "", []  # starts: (buffer index, text offset) per joined line

    def flush():
        nonlocal buffer, starts
        out = []
        if buffer.strip():
            cursor = 0
            for piece in _SENTENCE.split(buffer):
                at = buffer.find(piece, cursor)
                cursor = at + len(piece)
                origin = max((o for b, o in starts if b <= at), default=section.start)
                base = max((b for b, _ in starts if b <= at), default=0)
                out.append((piece, "prose", origin + (at - base)))
        buffer, starts = "", []
        return out

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\n")
        if _CAPTION.match(line):
            yield from flush()
            block, start = [line], offsets[i]
            while not block[-1].rstrip().endswith(".") and len(block) < 3 and i + 1 < len(lines):
                i += 1
                block.append(lines[i].rstrip("\n"))
            yield " ".join(block), "caption", start
            i += 1
            continue
        if not line.strip():
            yield from flush()
            i += 1
            continue
        if buffer.endswith("-") and line[:1].islower() and buffer[-2:-1].isalpha():
            buffer = buffer[:-1]  # "demo-" + "graphic"
        elif buffer:
            buffer += " "
        starts.append((len(buffer), offsets[i]))
        buffer += line.strip()
        i += 1
    yield from flush()


def _score_prose(section: Section, state: _State):
    key = _SECTION_KEY.get(section.kind, "other")
    for text, kind, offset in _units(section):
        loc, weight = ("caption", WEIGHTS["caption"]) if kind == "caption" else (key, WEIGHTS[key])
        if WEIGHTS[key] == 0:
            weight = 0
        for m in state.find(text, context_given=False):
            state.judge(text, m, section.kind, loc, weight, page=state.page(offset))


def _score_table(table: Table, state: _State):
    if WEIGHTS[_SECTION_KEY.get(table.section, "other")] == 0:
        return
    rows = table.rows
    n_header = table.header_rows or header_row_count(rows)
    headers = column_headers(rows, n_header)
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if not cell:
                continue
            is_header = r < n_header or (c == 0 and len(rows) > 1)
            loc, weight = (("table_header", WEIGHTS["table_header"]) if is_header
                           else ("table_cell", WEIGHTS["table_cell"]))
            for m in state.find(cell, context_given=True):
                # Row labels (first column) only count if the cell *is* the metric.
                if c == 0 and r >= n_header and len(cell) > m.end - m.start + 12:
                    continue
                values = any(is_numeric(data[c]) for data in rows[n_header:] if c < len(data))
                row_label = column_header = None
                if c == 0 and r >= n_header:
                    values = any(is_numeric(v) for v in row[1:])
                    row_label = cell
                elif r < n_header and c < len(headers):
                    column_header = " / ".join(headers[c]) or None
                state.judge(cell, m, table.section, loc, weight, page=table.page or None,
                            row=r + 1, column=c + 1, table_has_values=values,
                            table=table.label or None, row_label=row_label,
                            column_header=column_header)


def analyze_metrics(content: PaperContent, *, requested=()) -> MetricAnalysis:
    """Rank candidates and keep the reason for every rejected mention.

    Abbreviations the paper defines ("Statistical Parity Difference (SPD)")
    are learned first, so later bare uses ("SPD 0.04") count as that metric.
    """
    aliases = learn_abbreviations(content.text, requested)
    state = _State(requested, aliases, content)
    for section in content.sections:
        _score_prose(section, state)
    for table in content.tables:
        _score_table(table, state)
    ranked = sorted(state.scores.values(), key=lambda s: (-s.reported, -s.score, s.name))
    return MetricAnalysis(ranked, state.rejections, aliases)


def rank_metrics(content: PaperContent, *, requested=()) -> list[MetricScore]:
    """Candidates with evidence; reported uses precede unconfirmed mentions.

    Within each group, sort by weighted score then name. ``requested`` allows
    evidence checks for exact custom metric names proposed by a model.
    """
    return analyze_metrics(content, requested=requested).scores
