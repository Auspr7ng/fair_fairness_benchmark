"""Heading-based section splitting, and assembling pages into a structured paper."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

# Section kinds. Anything not recognised is "other".
ABSTRACT, INTRO, RELATED, METHOD, RESULTS, CONCLUSION, REFERENCES, OTHER = (
    "abstract", "introduction", "related_work", "method", "results",
    "conclusion", "references", "other",
)

_ROMAN = r"[IVX]+"
_NUM = r"(?:(?:\d+(?:\.\d+)*|[IVX]+)\.?\s+)?"
# An appendix title is a few plain words ("Appendix B: Modeling Details"), so a
# wrapped sentence ("Appendix D for details). We also ...") is not a heading.
_APPENDIX = (r"appendix(?:\s+(?-i:[A-Z])(?:\.\d+)*\b)?"
             r"(?:\s*[:.—–-]?\s+(?-i:[A-Z])[\w-]+(?:\s+[\w-]+){0,8})?")
# Words that title an experiments/results section. Papers use many variants
# ("Experimental Study", "Empirical Analysis", "Ablation Studies", "Main
# Results", "Performance Comparison", "Benchmarking ...").
_RESULT_WORD = (
    r"(?:experiments?|experimental\s+(?:results|evaluations?|setups?|settings?|stud(?:y|ies)"
    r"|analys[ie]s|design|protocols?|details|comparisons?|validation|findings)"
    r"|results?|evaluations?|empirical\s+(?:results|evaluations?|stud(?:y|ies)|analys[ie]s"
    r"|validation|findings|comparisons?)|main\s+results|discussions?|analys[ie]s|findings"
    r"|performance(?:\s+(?:evaluation|analysis|comparisons?|results))?"
    r"|benchmark(?:s|ing)?(?:\s+results)?|ablations?(?:\s+(?:stud(?:y|ies)|analys[ie]s|experiments))?"
    r"|comparisons?|quantitative\s+(?:results|evaluations?|analys[ie]s|comparisons?)"
    r"|qualitative\s+(?:results|evaluations?|analys[ie]s)|case\s+stud(?:y|ies)"
    r"|numerical\s+(?:results|experiments|evaluations?)|simulations?(?:\s+(?:results|stud(?:y|ies)))?"
    r"|evaluation\s+(?:setup|protocols?|metrics|methodology|framework|results)"
    r"|user\s+stud(?:y|ies)|human\s+evaluations?)"
)
_HEADINGS = [
    (ABSTRACT, r"abstract"),
    (INTRO, r"introduction"),
    (RELATED, r"(?:related\s+works?|literature\s+review|prior\s+work|previous\s+work"
              r"|background\s+and\s+related\s+work|related\s+literature)"),
    (METHOD, r"(?:methods?|methodology|approach|proposed\s+(?:method|approach|model|framework)"
             r"|model|problem\s+(?:formulation|setup|setting|statement|definition)|preliminar(?:y|ies)"
             r"|framework|our\s+(?:method|approach|framework))"),
    (RESULTS, _RESULT_WORD + r"(?:\s*(?:and|&)\s*" + _RESULT_WORD + r")?"),
    (CONCLUSION, r"(?:conclusions?(?:\s+and\s+(?:future\s+work|outlook|discussion))?"
                 r"|concluding\s+remarks|limitations(?:\s+and\s+future\s+work)?|future\s+work"
                 r"|summary(?:\s+and\s+conclusions?)?)"),
    (REFERENCES, r"(?:references|bibliography|works\s+cited|literature\s+cited)"),
    (OTHER, r"(?:" + _APPENDIX + r"|appendices|supplementary\s+\w+(?:\s+[\w-]+){0,6}"
            r"|acknowledge?ments?|ethics\s+statement|broader\s+impacts?(?:\s+statement)?"
            r"|reproducibility\s+statement|author\s+contributions)"),
]
_HEADING_RES = [(kind, re.compile(rf"^\s*{_NUM}{pat}\s*[:.]?\s*$", re.I))
                for kind, pat in _HEADINGS]
# "Abstract—We propose..." / "Abstract. We ..." on a single line.
_INLINE_ABSTRACT = re.compile(r"^\s*abstract\s*[—–:.\-]+\s*\S", re.I)
# Two-column PDFs can place a short equation fragment before the heading in
# the adjacent column (e.g. "i n 5. Experiments"). Accept only single-letter
# fragments and a complete numbered result heading, not prose mentioning it.
_COLUMN_RESULTS = re.compile(
    rf"^(?:[A-Za-z]\s+){{1,6}}\d+(?:\.\d+)*\.?\s+{_RESULT_WORD}\s*[:.]?\s*$",
    re.I,
)
# A bibliography heading can share a line with the other column's citation.
_COLUMN_REFERENCES = re.compile(r"^\s*(?:references|bibliography)\s+\[\d+\](?:\s|$)", re.I)
# Small caps are often extracted letter-spaced: "E XPERIMENTAL R ESULTS".
_SPACED_CAPS = re.compile(r"\b([A-Z]) (?=[A-Z]{2,}\b)")

# Topic headings: "4 Benchmarking Fairness Methods", "5 Additional Findings",
# "Experiments on Image Classification". A results keyword anywhere in a short
# title-case line marks results; other numbered title-case lines start a new,
# unclassified section (so Related Work does not swallow the rest of a paper).
_NUMBERED = re.compile(rf"^\s*(?P<num>\d+(?:\.\d+)*|{_ROMAN}(?:\.\d+)*)\.?\s+(?P<title>\S.*?)\s*[:.]?\s*$")
_RESULT_KEYWORD = re.compile(
    r"\b(?:experiment\w*|results?|evaluat\w*|benchmark\w*|findings?|ablations?|empirical"
    r"|comparisons?|comparing|performance|quantitative|qualitative|case\s+stud\w*|analys[ie]s)\b", re.I)
_STRONG_RESULT_KEYWORD = re.compile(
    r"\b(?:experiment\w*|results|evaluation|benchmark\w*|findings|ablations?)\b", re.I)
_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on",
                "or", "over", "the", "to", "under", "via", "vs", "vs.", "with", "without",
                "against", "across", "between", "beyond", "through", "using", "versus"}
# Internal markers: a numbered title that is a heading only if numbering fits,
# and an unnumbered results-topic title, accepted only after the first heading
# (so a paper title such as "Benchmarking Group Fairness" is not a section).
_GENERIC = "__generic__"
_TOPIC_RESULTS = "__topic_results__"


@dataclass
class Section:
    kind: str
    heading: str
    text: str
    start: int  # character offsets into the full text
    end: int


@dataclass
class Table:
    rows: list[list[str]]
    section: str = OTHER  # section kind the table belongs to
    page: int = 0
    caption: str = ""      # "Table 2: Results on Adult ..." when found
    header_rows: int = 0   # 0 = infer from the rows
    source: str = "ruled"  # "ruled" grid or aligned "text"
    index: int = 0         # 1-based order of the table in the paper

    @property
    def label(self) -> str:
        """"Table 2" from the caption, else "T<index>" so it can still be cited."""
        match = re.match(r"^\s*(?:table|tab\.)\s*([IVX\d]+[a-z]?)", self.caption, re.I)
        if match:
            return f"Table {match.group(1)}"
        return f"T{self.index}" if self.index else ""


@dataclass
class PaperContent:
    sections: list[Section]
    tables: list[Table] = field(default_factory=list)
    page_starts: list[int] = field(default_factory=list)  # text offset of each page

    def page_of(self, offset: int) -> int | None:
        """1-based page that contains a character offset of the full text."""
        if not self.page_starts:
            return None
        return bisect_right(self.page_starts, offset)

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.sections)


def _title_case(title: str, max_words: int = 9) -> bool:
    words = title.split()
    if not words or len(words) > max_words or any(ch.isdigit() for ch in title):
        return False
    if not (words[0][0].isupper() or words[0][0] in "“\"'("):
        return False
    if title.rstrip().endswith((",", ";")) or re.search(r"[.!?]\s+\S", title):
        return False
    content = [w for w in words if w.lower().strip("():,") not in _SMALL_WORDS]
    return bool(content) and all(w[0].isupper() or not w[0].isalpha() for w in content)


def _roman(value: str) -> int | None:
    numerals = {"I": 1, "V": 5, "X": 10}
    if not re.fullmatch(_ROMAN, value):
        return None
    total = 0
    for i, ch in enumerate(value):
        n = numerals[ch]
        total += -n if i + 1 < len(value) and numerals[value[i + 1]] > n else n
    return total


def heading_number(line: str) -> tuple[int, ...] | None:
    """(5, 1) for "5.1 Datasets", (4,) for "IV. RESULTS"; None if unnumbered."""
    match = re.match(rf"^\s*(?:[A-Za-z]\s+){{0,6}}(\d+(?:\.\d+)*|{_ROMAN})(?:\.\d+)*\.?\s", line)
    if not match:
        return None
    raw = match.group(1)
    if raw[0].isdigit():
        return tuple(int(x) for x in raw.split("."))
    value = _roman(raw)
    return (value,) if value else None


def _classify(line: str) -> str | None:
    if _COLUMN_REFERENCES.match(line):
        return REFERENCES
    if len(line) > 70:
        return None
    if _COLUMN_RESULTS.match(line):
        return RESULTS
    if _INLINE_ABSTRACT.match(line):
        return ABSTRACT
    for kind, regex in _HEADING_RES:
        if regex.match(line):
            return kind
    numbered = _NUMBERED.match(line)
    if numbered and _title_case(numbered.group("title")):
        if _RESULT_KEYWORD.search(numbered.group("title")):
            return RESULTS
        return _GENERIC
    words = line.split()
    if (not numbered and 2 <= len(words) <= 8 and _title_case(line, 8)
            and _STRONG_RESULT_KEYWORD.search(line)):
        return _TOPIC_RESULTS
    return None


def classify_heading(line: str) -> str | None:
    """Section kind if ``line`` looks like a heading, else None.

    Numbered title-case lines that name no known section return OTHER here;
    ``split_sections`` accepts them only when their number continues the
    paper's numbering, so stray numbered lines are not taken as headings.
    """
    if line.isupper() or re.search(r"\b[A-Z] [A-Z]{2,}\b", line):
        line = _SPACED_CAPS.sub(r"\1", line)
    kind = _classify(line)
    return {_GENERIC: OTHER, _TOPIC_RESULTS: RESULTS}.get(kind, kind)


def split_sections(text: str) -> list[Section]:
    """Split ``text`` into sections; falls back to one "other" section.

    Numbered subsections inherit their parent's kind where the title alone is
    ambiguous ("5.1 Model" inside "5 Experiments" stays results), and an
    unrecognised numbered heading that continues the numbering ("4 Fairness
    Definitions" after "3 Related Work") starts an "other" section.
    """
    sections: list[Section] = []
    kind, heading, start = OTHER, "", 0
    pos = 0
    top_kinds: dict[int, str] = {}
    last_top: int | None = None
    lines = text.splitlines(keepends=True)
    # Running heads repeat on every page; they are never section headings.
    counts: dict[str, int] = {}
    for line in lines:
        if line.strip():
            counts[line.strip()] = counts.get(line.strip(), 0) + 1
    for line in lines:
        stripped = line.strip()
        candidate = stripped
        if candidate.isupper() or re.search(r"\b[A-Z] [A-Z]{2,}\b", candidate):
            candidate = _SPACED_CAPS.sub(r"\1", candidate)
        found = _classify(candidate) if stripped else None
        if found in (_GENERIC, _TOPIC_RESULTS) and counts.get(stripped, 0) >= 3:
            found = None
        if found == _TOPIC_RESULTS:
            found = RESULTS if heading else None
        if found is not None:
            number = heading_number(candidate)
            if number is not None and found == _GENERIC:
                if len(number) == 1:
                    fits = (number[0] == last_top + 1) if last_top is not None else number[0] <= 2
                    found = OTHER if fits else None
                else:
                    found = top_kinds.get(number[0], kind) if number[0] == last_top else None
            elif found == _GENERIC:
                found = None
            elif number is not None and len(number) > 1 and number[0] == last_top:
                parent = top_kinds.get(number[0])
                if parent == RESULTS and found in (METHOD, INTRO, ABSTRACT, OTHER):
                    found = RESULTS
                elif parent == RELATED and found not in (RESULTS, REFERENCES):
                    found = RELATED
            if found is not None and number is not None and len(number) == 1:
                last_top = number[0]
                top_kinds[number[0]] = found
        if found is not None:
            if pos > start:
                sections.append(Section(kind, heading, text[start:pos], start, pos))
            kind, heading, start = found, stripped, pos
        pos += len(line)
    if pos > start or not sections:
        sections.append(Section(kind, heading, text[start:pos], start, pos))
    return sections


def _section_at(sections: list[Section], offset: int) -> Section | None:
    for section in sections:
        if section.start <= offset < section.end:
            return section
    return None


def _anchor(page_text: str, rows: list[list[str]], caption: str) -> int | None:
    """Position of the table on its page: its caption, else its first row."""
    if caption:
        words = caption.split()[:6]
        found = re.search(r"\s+".join(map(re.escape, words)), page_text)
        if found:
            return found.start()
    for row in rows[:2]:
        cells = [c for c in row if c]
        if len(cells) >= 2:
            pattern = r"\s+".join(re.escape(w) for c in cells for w in c.split())
            found = re.search(pattern, page_text)
            if found:
                return found.start()
    return None


def build_paper(pages) -> PaperContent:
    """Split a list of pages into sections and tag each table with its section.

    Each page needs ``.text`` and ``.tables`` (see ``pdf_reader.PdfPage``);
    ``.table_info`` (caption, header rows, detector) is used when present.
    A table belongs to the section where its caption or first row appears in
    the page text. Otherwise a results section on that page wins (tables in
    Related Work are rare), then the section covering most of the page.
    """
    full_text = "\n".join(page.text for page in pages)
    sections = split_sections(full_text)

    tables: list[Table] = []
    page_starts: list[int] = []
    offset = 0
    for i, page in enumerate(pages):
        lo, hi = offset, offset + len(page.text)
        page_starts.append(lo)
        offset = hi + 1
        if not page.tables:
            continue
        overlapping = [s for s in sections if min(hi, s.end) - max(lo, s.start) > 0]
        majority = max(sections, key=lambda s: max(0, min(hi, s.end) - max(lo, s.start))).kind
        infos = list(getattr(page, "table_info", None) or [])
        for k, rows in enumerate(page.tables):
            if not rows:
                continue
            info = infos[k] if k < len(infos) else None
            caption = getattr(info, "caption", "") if info else ""
            position = _anchor(page.text, rows, caption)
            located = _section_at(sections, lo + position) if position is not None else None
            if located is not None:
                kind = located.kind
            elif any(s.kind == RESULTS for s in overlapping):
                kind = RESULTS
            else:
                kind = majority
            tables.append(Table(rows=rows, section=kind, page=i + 1, caption=caption,
                                header_rows=getattr(info, "header_rows", 0) if info else 0,
                                source=getattr(info, "source", "ruled") if info else "ruled",
                                index=len(tables) + 1))
    return PaperContent(sections=sections, tables=tables, page_starts=page_starts)
