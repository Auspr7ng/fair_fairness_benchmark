"""Weighted crawling of metric/value evidence across academic papers.

Scores are transparent heuristics, not calibrated probabilities. Repeated
independent mentions provide statistical support; no training data is required.
"""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

from team.insert_into_record_tool import MetricsRecord

from team.eval_metrics_tool.metric_extractor import extract_paper
from team.eval_metrics_tool.metric_matcher import learn_abbreviations, resolve_metric_name
from team.eval_metrics_tool.metric_ranker import rank_metrics
from team.eval_metrics_tool.section_splitter import PaperContent, split_sections

from .evidence import VALUE_WEIGHTS
from .locations import SourceLocation, evidence_at_location
from .text_values import _crawl_text
from .table_values import _crawl_tables, _crawl_unruled_table_row
from .value_ranking import _rank_values

MetricValue = Optional[Union[int, float]]
# Evidence keys stored with each value (see insert_into_record_tool's validator).
_SOURCE_KEYS = ("method", "page", "table", "row", "column", "dataset", "condition",
                "group", "caption", "quote", "section")


@dataclass
class InitializedRecord:
    """Values plus where each one was read, and why any value is missing."""
    values: dict[str, MetricValue]
    sources: dict[str, dict] = field(default_factory=dict)
    unresolved: dict[str, str] = field(default_factory=dict)


def _source(item, paper_name, dataset, condition, method):
    out = {"source": paper_name, "method": item.source.get("method", method)}
    for key in _SOURCE_KEYS[1:]:
        value = item.source.get(key)
        if value not in (None, ""):
            out[key] = value if key == "page" else str(value)[:500]
    if dataset and "dataset" not in out:
        out["dataset"] = dataset
    if condition and "condition" not in out:
        out["condition"] = condition
    return out


def _decide(values, min_score, min_margin):
    """(value, evidence item, None) or (None, None, reason)."""
    if not values:
        return None, None, "no candidate value found"
    if values[0][1] < min_score:
        return None, None, f"best candidate {values[0][0]} scored {values[0][1]:.1f} < min_score {min_score}"
    if len(values) > 1 and values[0][1] - values[1][1] < min_margin:
        return None, None, (f"ambiguous: {values[0][0]} and {values[1][0]} scored within "
                            f"min_margin {min_margin}; give a row label, dataset, condition, or location")
    return values[0][0], values[0][2], None


def initialize_metrics_record_with_sources(
    pdf_path: str,
    metrics: Optional[Iterable[str]] = None,
    *,
    top_k: int = 5,
    row_label: Optional[str] = None,
    dataset: Optional[str] = None,
    condition: Optional[str] = None,
    locations: Optional[Mapping[str, object]] = None,
    weights: Optional[Mapping[str, float]] = None,
    window: int = 140,
    min_score: float = 4.0,
    min_margin: float = 1.0,
) -> InitializedRecord:
    """Initialize values and record the evidence for each one.

    ``locations`` maps a metric name to where the paper reports it: a dict
    with any of page, table ("Table 2"), row ("Ours"), column ("Acc"),
    dataset, condition, quote, and value (a proposed number, used only to
    choose among values found there), or a ``MetricEvidence`` / proposal
    object with those attributes. A located value is read directly from that
    table cell or quote; the general crawl is the fallback.

    ``dataset`` and ``condition`` restrict table values to cells whose column
    header, row label, group row, or caption names them, and favour sentences
    that name them. See ``create_eval_metrics_record`` for the other options.
    """
    if metrics is None and top_k < 1:
        raise ValueError('top_k must be >= 1')
    if isinstance(metrics, str):
        raise TypeError('metrics must be a collection of names, not a string')
    if window < 1 or not math.isfinite(min_score) or not math.isfinite(min_margin) or min_margin < 0:
        raise ValueError('window must be positive and thresholds must be finite; min_margin must be nonnegative')
    if row_label is not None and not row_label.strip():
        raise ValueError('row_label must not be empty')
    for name, value in (("dataset", dataset), ("condition", condition)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{name} must be a non-empty string')
    if locations is not None and not isinstance(locations, Mapping):
        raise TypeError('locations must map metric names to source locations')
    scoring = dict(VALUE_WEIGHTS)
    if weights is not None:
        unknown = set(weights) - scoring.keys()
        if unknown:
            raise ValueError(f'Unknown weight features: {sorted(unknown)}')
        if any(not math.isfinite(v) for v in weights.values()):
            raise ValueError('weights must be finite')
        scoring.update(weights)
    path = Path(pdf_path)
    # pdfplumber's default spacing: the value weights were tuned on it, and the
    # finer spacing exposes figure numbers that the text crawl mistakes for results.
    paper = (PaperContent(split_sections(path.read_text(encoding='utf-8')))
             if path.suffix.lower() == '.txt' else extract_paper(str(path), x_tolerance_ratio=None))
    if metrics is None:
        original = [score.name for score in rank_metrics(paper)[:top_k]]
    else:
        original = list(metrics)
    # "F1-score" and "Acc (%)" become dictionary names; custom names stay as given.
    names = [resolve_metric_name(name, partial=False) or name for name in original]
    record = dict.fromkeys(names, None)
    aliases = learn_abbreviations(paper.text, names)
    sources: dict[str, dict] = {}
    unresolved: dict[str, str] = {}

    # 1. Values at cited locations.
    located_notes = {}
    for given, metric in zip(original, names):
        raw = (locations or {}).get(given, (locations or {}).get(metric))
        if raw is None:
            continue
        location = SourceLocation.parse(raw)
        if row_label and not location.row:
            location = SourceLocation(**{**location.__dict__, "row": row_label})
        if dataset and not location.dataset:
            location = SourceLocation(**{**location.__dict__, "dataset": dataset})
        if condition and not location.condition:
            location = SourceLocation(**{**location.__dict__, "condition": condition})
        items = evidence_at_location(paper, metric, location, scoring, window=window, aliases=aliases)
        value, item, reason = _decide(_rank_values(items, scoring, with_sources=True).get(metric, []),
                                      min_score, min_margin)
        if item is not None:
            record[metric] = value
            sources[metric] = _source(item, path.name, location.dataset, location.condition, "location")
        else:
            located_notes[metric] = f"cited location: {reason}"

    # 2. General crawl for the rest.
    remaining = {m: None for m in record if record[m] is None}
    if remaining:
        evidence, found_row = _crawl_tables(paper, remaining, scoring, row_label, dataset, condition, aliases)
        if row_label is None:
            evidence.extend(_crawl_text(paper, remaining, scoring, window, dataset, condition, aliases))
        elif not evidence:
            evidence.extend(_crawl_unruled_table_row(paper, remaining, scoring, row_label))
            if not found_row and not evidence:
                raise ValueError(f'No table row labeled {row_label!r} was found')
        ranked = _rank_values(evidence, scoring, with_sources=True)
        for metric in remaining:
            value, item, reason = _decide(ranked.get(metric, []), min_score, min_margin)
            if item is not None:
                record[metric] = value
                method = "table" if "table_alignment" in item.features else "text"
                sources[metric] = _source(item, path.name, dataset, condition, method)
            else:
                unresolved[metric] = "; ".join(x for x in (located_notes.get(metric), reason) if x)
    return InitializedRecord(record, sources, unresolved)


def create_eval_metrics_record(
    pdf_path: str,
    metrics: Optional[Iterable[str]] = None,
    *,
    top_k: int = 5,
    row_label: Optional[str] = None,
    weights: Optional[Mapping[str, float]] = None,
    window: int = 140,
    min_score: float = 4.0,
    min_margin: float = 1.0,
    dataset: Optional[str] = None,
    condition: Optional[str] = None,
    locations: Optional[Mapping[str, object]] = None,
) -> dict[str, MetricValue]:
    """Crawl a PDF or UTF-8 .txt paper and initialize weighted metric values.

    Use supplied metric names (including extract_eval_metrics' output), or
    the existing top_k metric-name ranking. Score nearby numeric candidates
    using proximity, linguistic cues, table alignment, optional section hints
    and logarithmic repetition support. All sections are crawled; headings
    and exact metric/value wording are not required.

    Return None when no candidate meets min_score or the top two candidates
    are separated by less than min_margin. This is heuristic ranking, not a
    calibrated confidence probability or a guarantee of the intended model.
    Optional row_label restricts evidence to exact matching table rows;
    dataset/condition restrict table cells to matching headers, labels, or
    captions; locations reads cited table cells or quotes directly (see
    ``initialize_metrics_record_with_sources``, which also returns evidence).
    weights overrides entries in VALUE_WEIGHTS. Percentages retain their
    printed scale; the central estimate of an uncertainty interval is used.
    """
    return initialize_metrics_record_with_sources(
        pdf_path, metrics, top_k=top_k, row_label=row_label, dataset=dataset,
        condition=condition, locations=locations, weights=weights, window=window,
        min_score=min_score, min_margin=min_margin,
    ).values


def insert_eval_metric(
    record: dict[str, MetricValue], metric: str, value: Union[int, float]
) -> dict[str, MetricValue]:
    """Compatibility adapter for the dedicated record updater.

    Preserve the caller's dictionary identity. Updates require finite numeric
    values; missing values may remain None during initialization only.
    """
    validated = MetricsRecord(record)
    record.update(validated.insert_into_record(metric, value))
    return record
