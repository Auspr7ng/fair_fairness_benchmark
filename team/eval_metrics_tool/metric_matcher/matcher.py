"""Find canonical metric mentions in a string (no PDFs involved)."""

import re
from dataclasses import dataclass
from functools import lru_cache

from .metrics_dictionary import METRICS

# In running text, a context-only acronym counts only if a number follows:
# "EM = 85.2", "AP of 41", "EM 85.2", "EM 85%", "EM 85 on SQuAD".
# Not "it IS shown", "R2 region", "AP 2 times".
_NUMBER_AFTER = (
    r"(?=\s*(?:[:=]|\b(?:of|is|was|at|score(?:\s+of)?)\b)\s*[-+]?\.?\d"
    r"|\s+[-+]?\d+\.\d+"
    r"|\s+[-+]?\d+(?:\.\d+)?\s*%"
    r"|\s+[-+]?\d{1,3}(?=\s*(?:[,;)]|$|\s(?:on|in|for|and|vs\.?|versus|with|at|over|compared)\b)))"
)
# "Statistical Parity Difference (SPD)", "mean flip rate (mFR)".
_DEFINITION = re.compile(
    r"(?P<long>[A-Za-z][\w’'\- ]{1,80}?)\s*\(\s*(?P<abbr>[A-Za-zΔ∆][\w@%\-Δ∆]{0,11})\s*\)")


@dataclass(frozen=True)
class Match:
    metric: str
    start: int
    end: int
    text: str


def _bounded(patterns, suffix=""):
    return "(?<!\\w)(?:" + "|".join(patterns) + ")(?!\\w)" + suffix


@lru_cache(maxsize=1)
def _compiled():
    """[(metric, regex, needs_context)] built once from the dictionary."""
    out = []
    for spec in METRICS:
        if spec.patterns:
            out.append((spec.name, re.compile(_bounded(spec.patterns), re.I), False))
        if spec.cs_patterns:
            out.append((spec.name, re.compile(_bounded(spec.cs_patterns)), False))
        if spec.context_patterns:
            out.append((spec.name, re.compile(_bounded(spec.context_patterns)), True))
    return out


@lru_cache(maxsize=256)
def _alias_regex(aliases: tuple[tuple[str, str], ...]):
    return [(metric, re.compile(_bounded([re.escape(abbr)]))) for abbr, metric in aliases]


def _freeze(aliases) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((aliases or {}).items()))


def find_metrics(text: str, context_given: bool = False, aliases=None) -> list[Match]:
    """Return non-overlapping metric mentions in ``text``, in text order.

    ``context_given=True`` (table cells) accepts short acronyms without a
    following number. ``aliases`` maps abbreviations the paper defines itself
    ("SPD" -> "Demographic Parity", see ``learn_abbreviations``); they count
    without a following number. Overlaps go to the longest match.
    """
    candidates = []
    for name, regex, needs_context in _compiled():
        if needs_context and not context_given:
            # Rebuild with the number lookahead; cheap relative to PDF work.
            regex = _with_context(regex)
        for m in regex.finditer(text):
            candidates.append(Match(name, m.start(), m.end(), m.group()))
    if aliases:
        for name, regex in _alias_regex(_freeze(aliases)):
            for m in regex.finditer(text):
                candidates.append(Match(name, m.start(), m.end(), m.group()))
    candidates.sort(key=lambda m: (-(m.end - m.start), m.start))
    chosen: list[Match] = []
    for c in candidates:
        if all(c.end <= k.start or c.start >= k.end for k in chosen):
            chosen.append(c)
    return sorted(chosen, key=lambda m: m.start)


@lru_cache(maxsize=None)
def _with_context(regex: re.Pattern) -> re.Pattern:
    return re.compile(regex.pattern + _NUMBER_AFTER, regex.flags)


def normalize_metric(name: str) -> str | None:
    """Map a metric alias ("F-measure", "macro-F1") to its canonical name.

    Returns None unless the whole string is a single known metric mention.
    """
    s = name.strip()
    matches = find_metrics(s, context_given=True)
    if len(matches) == 1 and matches[0].start == 0 and matches[0].end == len(s):
        return matches[0].metric
    return None


def _squash(text: str) -> str:
    return re.sub(r"[\s\-_]+", " ", text.casefold()).strip()


def learn_abbreviations(text: str, wanted=()) -> dict[str, str]:
    """Abbreviations a paper defines for metrics: {"SPD": "Demographic Parity"}.

    A definition is "<metric name> (<ABBR>)". The long form must end with a
    dictionary metric or with one of the ``wanted`` custom names, and the
    abbreviation must contain a capital letter. An abbreviation that the
    dictionary already maps to a different metric is ignored.
    """
    out: dict[str, str] = {}
    wanted = [w for w in wanted if w and w.strip()]
    for m in _DEFINITION.finditer(text):
        abbr, long = m.group("abbr"), m.group("long").rstrip()
        if not any(ch.isupper() for ch in abbr) or abbr.isdigit():
            continue
        metric = None
        matches = find_metrics(long, context_given=True)
        if matches and matches[-1].end >= len(long) - 1:
            metric = matches[-1].metric
        else:
            tail = _squash(long)
            for name in wanted:
                base = _squash(re.sub(r"\s*\([^)]*\)\s*$", "", name))
                if base and tail.endswith(base):
                    metric = name
                    break
        if metric is None:
            continue
        known = normalize_metric(abbr)
        if known is None or known == metric:
            out.setdefault(abbr, metric)
    return out


_ARROWS = re.compile(r"[↑↓⇑⇓]|\((?:in\s+)?%\)|\[%\]|\(\s*(?:higher|lower)\s+is\s+better\s*\)", re.I)
_QUALIFIER = re.compile(r"^(?:test|testing|validation|val\.?|held[- ]out|overall|average|avg\.?|"
                        r"mean|reported|final|absolute|relative)\s+", re.I)
_SUFFIX = re.compile(r"\s+(?:score|scores|metric|metrics|value|values|measure|\(%\)|%)$", re.I)


def alternative_names(name: str) -> list[str]:
    """Spellings to try for a proposed metric name, most specific first.

    "Equalized Odds Difference (EOD) ↓" -> ["Equalized Odds Difference (EOD)",
    "Equalized Odds Difference", "EOD", ...]. The original wording comes
    first so a distinct metric ("mean average precision") is never reduced
    to a different, shorter one when the original already resolves.
    """
    out: list[str] = []

    def add(value: str):
        value = " ".join(value.replace("*", "").split()).strip(" .:;,")
        if value and value not in out:
            out.append(value)

    add(name)
    cleaned = _ARROWS.sub(" ", name)
    add(cleaned)
    for match in re.finditer(r"^(.*?)\s*\(([^()]{1,40})\)\s*(.*)$", cleaned):
        add(match.group(1) + " " + match.group(3))
        add(match.group(2))
    for value in list(out):
        add(value.replace("-", " "))
        add(re.sub(r"\s+", "-", value))
        add(_SUFFIX.sub("", value))
        add(_QUALIFIER.sub("", value))
    return out


def resolve_metric_name(name: str, aliases=None, partial: bool = True) -> str | None:
    """Canonical dictionary metric for a proposed name, trying alternatives.

    Returns None if no spelling resolves to exactly one known metric. With
    ``partial=False`` only whole-name spellings count, so a different metric
    that merely contains a known one ("worst-class accuracy") is not collapsed.
    """
    aliases = aliases or {}
    for variant in alternative_names(name):
        if variant in aliases:
            return aliases[variant]
        canonical = normalize_metric(variant)
        if canonical:
            return canonical
    if not partial:
        return None
    # A single dictionary mention that covers most of the name ("macro-averaged
    # F1 on the test split" -> F1). Two different metrics are ambiguous.
    cleaned = _ARROWS.sub(" ", name).strip()
    matches = find_metrics(cleaned, context_given=True, aliases=aliases)
    metrics = {m.metric for m in matches}
    if len(metrics) == 1 and sum(m.end - m.start for m in matches) >= 0.4 * len(cleaned):
        return metrics.pop()
    return None


def _custom_variants(name: str) -> list[str]:
    """The custom name, without arrows/units, its long form, and its abbreviation."""
    base = " ".join(_ARROWS.sub(" ", name).split())
    out = [name.strip(), base]
    split = re.match(r"^(.*?)\s*\(([^()]{1,40})\)\s*(.*)$", base)
    if split:
        out += [" ".join((split.group(1) + " " + split.group(3)).split()), split.group(2).strip()]
    return [v for i, v in enumerate(out) if v and v not in out[:i]
            and (i == 0 or len(v) >= 2) and not (i > 0 and normalize_metric(v))]


def find_requested_metrics(text: str, wanted, context_given: bool = True,
                           aliases=None) -> list[Match]:
    """Match known aliases plus exact custom names explicitly requested by callers.

    Custom names also match without their parenthetical abbreviation and with
    hyphens or spaces swapped ("mean flip rate (mFR)" matches "mean flip rate").
    """
    matches = find_metrics(text, context_given=context_given, aliases=aliases)
    for name in wanted:
        if normalize_metric(name):
            continue
        variants = _custom_variants(name)
        for variant in variants:
            tokens = re.split(r"[\s\-]+", variant.strip())
            tokens = [t for t in tokens if t]
            if not tokens:
                continue
            pattern = r"(?<!\w)" + r"[\s\-]+".join(map(re.escape, tokens)) + r"(?!\w)"
            flags = 0 if len(variant) <= 5 else re.I  # short abbreviations are case-sensitive
            for found in re.finditer(pattern, text, flags):
                if not any(found.start() < m.end and found.end() > m.start for m in matches):
                    matches.append(Match(name, found.start(), found.end(), found.group()))
    return sorted(matches, key=lambda m: m.start)


# Unconventional metric names outside the dictionary: a Title Case phrase that
# ends in a measurement noun and is immediately given a value ("We report a
# Quantum Consistency Index of 0.80").
_HEADS = (r"(?:Index|Score|Rate|Ratio|Error|Distance|Gap|Coefficient|Divergence|Similarity|"
          r"Accuracy|Disparity|Difference|Measure|Metric|Parity|Consistency|Fidelity|"
          r"Discrepancy|Deviation|Violation|Utility)")
_NOVEL = re.compile(
    rf"(?<![\w-])(?P<name>(?:[A-Z][\w\-]*\s+){{1,4}}{_HEADS})"
    r"(?=\s*(?:\([^)]{1,12}\)\s*)?(?:[:=]|\b(?:of|is|was|at|reaches|equals)\b)\s*[-+]?\.?\d)")
_LEADING = re.compile(r"^(?:(?:The|Our|This|That|These|Its|Their|A|An|We|Each|Overall|Final|"
                      r"Test|Mean|Average)\s+)+")
_NOT_METRICS = {"learning rate", "dropout rate", "decay rate", "sampling rate", "standard error",
                "standard deviation", "weight decay", "error bar", "noise rate", "label noise rate",
                "warmup rate", "momentum rate", "mixing rate", "response rate", "frame rate",
                "bit rate", "acceptance rate", "growth rate"}


def discover_metric_names(text: str) -> list[Match]:
    """Candidate custom metric names given a value in ``text``, as written.

    Only Title Case phrases of at least two words that end in a measurement
    noun ("Index", "Score", "Gap", ...) and are followed by a number count, and
    phrases the dictionary already covers are skipped. These are candidates:
    the ranker still requires reported-use evidence.
    """
    out = []
    for m in _NOVEL.finditer(text):
        name = m.group("name")
        stripped = _LEADING.sub("", name)
        start = m.start("name") + (len(name) - len(stripped))
        if len(stripped.split()) < 2 or stripped.casefold() in _NOT_METRICS:
            continue
        known = find_metrics(stripped, context_given=True)
        if any(k.end >= len(stripped) - 1 for k in known):
            continue  # the dictionary names this metric (e.g. "Top-1 Accuracy")
        out.append(Match(stripped, start, start + len(stripped), stripped))
    return out
