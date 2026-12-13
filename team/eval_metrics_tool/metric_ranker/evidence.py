"""Conservative, inspectable rules for whether a mention reports a result.

These rules are not a general language-understanding system. Keep rejected
contexts local to a clause so negating BLEU does not also discard a reported F1.
"""
import re
from dataclasses import dataclass

from team.eval_metrics_tool.metric_matcher.matcher import Match
from team.eval_metrics_tool.section_splitter import RESULTS

_BREAK = re.compile(
    r"(?<!et al\.)(?<=[.!?;])\s+|\s+(?:but(?!\s+also)|whereas|while|however)\s+"
    r"|,\s*(?=(?:we\b|our\b|prior\b|earlier\b|previous\b))"
    r"|\s+and\s+(?=(?:we\s+|then\s+)?(?:report|evaluate|measure|minimi[sz]e|optimi[sz]e|train|"
    r"achieve|obtain|attain|reach|yield|select|tune|choose)\w*\b)",
    re.I,
)
_REPORT = re.compile(
    r"\b(?:report(?:s|ed|ing)?|measur(?:e[ds]?|ing)|evaluat(?:e[ds]?|ing|ion)|"
    r"assess(?:ed|ing)?|achiev(?:e[ds]?|ing)|obtain(?:ed|s)?|scor(?:e[ds]?|ing)|"
    r"metric(?:s)?|performance|improv(?:e[ds]?|ing)|outperform(?:s|ed|ing)?|"
    r"in\s+terms\s+of|shown?\s+in\s+(?:table|tab\.|fig)|(?:table|tab\.)\s*[IVX\d]+\s+"
    r"(?:reports?|shows?|lists?|summari[sz]es|presents?|compares?|gives?))\b", re.I,
)
_OWN = re.compile(r"\b(?:we|our|this (?:paper|work|study|model))\b", re.I)
_OWN_REPORT = re.compile(
    r"\bwe\s+(?:(?:also|explicitly|actually|directly|further)\s+)*"
    r"(?:report\w*|measur\w*|evaluat\w*|achiev\w*|obtain\w*|assess\w*|use|used|get)\b"
    r"|\bour\s+(?:evaluation\s+)?(?:metrics?|results?|scores?)\b"
    r"|\bour\s+(?:model|method|system|approach)\s+(?:reports?|achieves?|obtains?|scores?|improves?)\b",
    re.I,
)
_OTHER_WORK = re.compile(
    r"\b(?:prior|previous|earlier|other|existing|related)\s+"
    r"(?:(?:\w+[- ]?){0,2}\s+)?(?:work|author|stud(?:y|ies)|research|method|system|model|paper)s?\b"
    r"|\bet\s+al\b|\baccording to\b|\b(?:baseline|competitor)\s+(?:reports?|achieves?)\b"
    r"|\b(?:(?:was|were|been|is|are)\s+)?(?:originally\s+)?(?:proposed|introduced|defined|"
    r"popularized|coined|studied)\s+(?:by|in)\s+(?:(?-i:[A-Z])|\[|\()"
    r"|\b(?:as\s+in|following|cf\.)\s+(?:\[\d|(?-i:[A-Z])[a-z]+\s+(?:et\s+al|\(|and\s+(?-i:[A-Z])))",
    re.I,
)
# Numbered ([12], [3-5]) and author-year ("(Hardt, 2016)", "Smith and Lee (2019)") citations.
_CITATION = re.compile(
    r"\[\d+(?:[\s,;\u2013-]+\d+)*\]"
    r"|\(\s*[A-Z][\w'’\-]+(?:\s+(?:and|&)\s+[A-Z][\w'’\-]+)?(?:\s+et\s+al\.?)?,?\s*(?:19|20)\d{2}[a-z]?"
    r"|\b[A-Z][\w'’\-]+(?:\s+(?:and|&)\s+[A-Z][\w'’\-]+)?\s+\(\s*(?:19|20)\d{2}[a-z]?\s*\)")
_NEGATED_USE = re.compile(
    r"\b(?:not|never|no longer)\s+(?:(?:explicitly|actually|directly|also)\s+)?"
    r"(?:report\w*|use[ds]?|using|measur\w*|evaluat\w*|includ\w*|comput\w*|calculat\w*|available)\b"
    r"|\b(?:don't|doesn't|didn't|can't|cannot|won't)\s+"
    r"(?:report\w*|use[ds]?|measur\w*|evaluat\w*|includ\w*)\b"
    r"|\b(?:exclude[ds]?|exclud(?:ing|ed)|omit(?:ted|s|ting)?)\b", re.I,
)
_NOT_REPORTED = re.compile(
    r"^\s*(?:results?\s+|scores?\s+)?(?:is|are|was|were|has been|have been)?\s*"
    r"(?:not\s+(?:reported|used|measured|evaluated|available)|unreported|unused|unavailable|omitted)\b",
    re.I,
)
_PASSIVE_NEGATION = re.compile(
    r"\b(?:is|are|was|were|has been|have been)\s+not\s+"
    r"(?:reported|used|measured|evaluated|available)\b"
    r"|\b(?:is|are|was|were)\s+(?:omitted|excluded|unreported|unavailable)\b",re.I,
)
_LOSS = re.compile(r"\b(?:loss(?:es)?|objective|minimi[sz]\w*|optimi[sz]\w*)\b", re.I)
# Training methods: the metric shapes training rather than measuring the result.
_TRAINING = re.compile(
    r"\b(?:regulari[sz](?:er|ers|ation|ed|ing)|penalt(?:y|ies)|penali[sz]\w*|constraints?|"
    r"constrained|surrogate|relaxation|fine[- ]?tun\w*|pre[- ]?train\w*|reward|"
    r"trained\s+(?:with|using|to|on)|train(?:ing)?\s+(?:with|using)|enforc\w*|"
    r"debias\w*\s+(?:with|using)|reweigh\w*|re-?weight\w*)\b", re.I)
# Experimental procedure: model selection, tuning, stopping, thresholds.
_PROCEDURE = re.compile(
    r"\b(?:early[- ]stopping|stopping\s+criteri\w*|hyper-?parameters?\s+(?:are\s+|were\s+)?"
    r"(?:tun\w*|search\w*|select\w*|chosen)|tun(?:e|ed|ing)\b|grid[- ]search|model\s+selection|"
    r"select(?:s|ed|ing)?\s+(?:the\s+)?(?:best|checkpoint|model|threshold|hyper)|"
    r"(?:checkpoint|threshold|model)s?\s+(?:is\s+|are\s+|was\s+|were\s+)?(?:chosen|selected|picked)|"
    r"to\s+(?:choose|select|pick)|monitor(?:ed|ing|s)?|selection\s+criteri\w*|"
    r"(?:cross|k-fold)[- ]validat\w*\s+(?:to|for)\s+(?:choose|select|tune))", re.I)
_EVAL_STRONG = re.compile(r"\b(?:test(?:ing)?\s+set|held[- ]out|we\s+report|report(?:ed|s)?\s+on|evaluat\w*\s+on)\b", re.I)
_EVALUATION = re.compile(r"\b(?:eval(?:uation)?|evaluat\w*|test(?:ing)?|held[- ]out|validation|benchmark)\b", re.I)
_BACKGROUND = re.compile(r"\b(?:background|hypothetical|for illustration|not (?:an?|the|our) (?:evaluation )?metric)\b", re.I)
_NOT_FOR_EVAL = re.compile(
    r"\bnot\s+(?:(?:used|reported|measured|evaluated)\s+)?(?:for|on|in|during)\s+"
    r"(?:evaluation|test(?:ing)?|validation)\b",re.I,
)
_PREVIOUS_USE = re.compile(r"\bwe\s+(?:previously|formerly|earlier)\s+(?:report\w*|measur\w*|evaluat\w*)\b",re.I)
_NON_METRIC_PRECISION = re.compile(r"\bprecision\s+(?:machining|engineering|instruments?|microscopes?)\b", re.I)
_VALUE = re.compile(r"^\s*(?:[:=]|of\b|is\b|was\b|at\b|score(?:\s+of)?\b)?\s*[-+]?\d+(?:\.\d+)?\s*%?")
# A result number shortly after the metric: "improves accuracy from 85.1 to 87.3".
_NEARBY_VALUE = re.compile(r"^[^.;]{0,60}?(?<![\w.±])(?:\d+\.\d+|\d+(?:\.\d+)?\s*%)(?!\s*(?:x|×|epochs?|samples?|layers?)\b)")


@dataclass(frozen=True)
class MetricEvidence:
    text: str
    matched_name: str
    section: str
    location: str
    reported: bool
    basis: str
    page: int | None = None
    row: int | None = None
    column: int | None = None
    table: str | None = None          # "Table 2" (or "T3" without a caption)
    row_label: str | None = None      # e.g. "Ours" for a table row
    column_header: str | None = None  # e.g. "Adult / Acc" for a table column


# Reasons a mention is not evidence of a reported result. Stable codes so
# developers can count recurring rejections.
REJECTION_REASONS = {
    "negated": "explicitly not reported, used, or measured",
    "other_work": "attributed to prior or other work (citation or attribution)",
    "training_only": "a training loss, objective, constraint, or regularizer",
    "procedure": "used for model selection, tuning, early stopping, or thresholds",
    "previous_use": "the authors' earlier, not current, results",
    "background": "explicitly described as background or illustration",
    "non_metric": "a non-metric sense of the word",
}


@dataclass(frozen=True)
class Rejection:
    metric: str
    reason: str          # a key of REJECTION_REASONS
    text: str
    section: str
    location: str
    page: int | None = None


def use_evidence(text: str, match: Match, section: str, location: str,
                 *, page=None, row=None, column=None,
                 table_has_values: bool = False, **extra) -> MetricEvidence | None:
    """Accepted evidence, or None for an explicitly irrelevant/negated use.

    A bare background mention may be retained for rank_metrics inspection,
    with reported=False. It is excluded by select_metrics from normal output.
    """
    evidence, _ = classify_use(text, match, section, location, page=page, row=row,
                               column=column, table_has_values=table_has_values, **extra)
    return evidence


def classify_use(text: str, match: Match, section: str, location: str,
                 *, page=None, row=None, column=None, table_has_values: bool = False,
                 table=None, row_label=None, column_header=None
                 ) -> tuple[MetricEvidence | None, str | None]:
    """(evidence, None) for an accepted mention, else (None, rejection reason code)."""
    lo, hi = 0, len(text)
    for boundary in _BREAK.finditer(text):
        if boundary.end() <= match.start:
            lo = boundary.end()
        elif boundary.start() >= match.end:
            hi = boundary.start()
            break
    clause = text[lo:hi].strip()
    prefix = text[lo:match.start]
    suffix = text[match.end:hi]
    is_table = location.startswith("table_")
    own_report = bool(_OWN.search(clause) and _REPORT.search(clause))
    value = bool(_VALUE.match(suffix))
    nearby = not value and not is_table and bool(_NEARBY_VALUE.match(suffix))
    if (_NEGATED_USE.search(prefix) or _NOT_REPORTED.search(suffix)
            or _PASSIVE_NEGATION.search(clause)):
        return None, "negated"
    if re.search(r"\bwithout\s+(?:(?:using|reporting|measuring|evaluating)\s+)?(?:any\s+)?$",prefix,re.I):
        return None, "negated"
    if re.search(r"\b(?:not|rather than|instead of)\s*$",prefix,re.I):
        return None, "negated"
    if re.search(r"\bno\s+(?:results?\s+(?:for|on)\s+)?$",prefix,re.I):
        return None, "negated"
    own_claim = bool(_OWN_REPORT.search(clause) or (_OWN.search(clause) and value))
    if (_OTHER_WORK.search(clause) or _CITATION.search(clause)) and not own_claim:
        return None, "other_work"
    if _LOSS.search(clause) and (not _EVALUATION.search(clause) or _NOT_FOR_EVAL.search(clause)):
        return None, "training_only"
    if not is_table and _TRAINING.search(clause) and not (value or _EVAL_STRONG.search(clause)):
        return None, "training_only"
    if not is_table and _PROCEDURE.search(clause) and not (value or _EVAL_STRONG.search(clause)):
        return None, "procedure"
    if _PREVIOUS_USE.search(clause):
        return None, "previous_use"
    if _BACKGROUND.search(clause) and not own_claim:
        return None, "background"
    if match.metric == "Precision" and _NON_METRIC_PRECISION.search(clause):
        return None, "non_metric"
    reported = table_has_values if is_table else (
        own_report or value or nearby or section == RESULTS or location == "caption"
    )
    if is_table and reported:
        basis = "table with values"
    elif own_report:
        basis = "report statement"
    elif value:
        basis = "reported value"
    elif nearby:
        basis = "nearby value"
    else:
        basis = "results context" if reported else "unconfirmed mention"
    return MetricEvidence(clause, match.text, section, location, reported,
                          basis, page, row, column, table, row_label, column_header), None
