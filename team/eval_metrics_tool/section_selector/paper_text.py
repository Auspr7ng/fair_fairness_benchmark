"""Choose paper text for model input without calling a model.

Two views of the same choice:

* ``llm_text``: plain text (results sections, or the body without references).
* ``model_input``: what is actually sent to the model. It adds page and section
  markers, renders every result table with its caption and column headers next
  to the values, adds paragraphs elsewhere that discuss a table, removes
  bibliography-like blocks, and is bounded to ``max_chars`` so a long paper
  does not overflow a small model's context window.
"""

import os
import re

from team.eval_metrics_tool.pdf_reader.table_structure import table_as_text
from team.eval_metrics_tool.section_splitter import (ABSTRACT, REFERENCES, RELATED, RESULTS,
                                                     PaperContent, Section)

MAX_MODEL_CHARS = 40_000
MAX_CHARS_ENV = "EVAL_METRICS_MAX_CHARS"  # overrides MAX_MODEL_CHARS (e.g. for a small local model)

# Reference-list entries: "[12] A. Author ...", "12. Smith, J., ...", or a line
# with a publication year and a venue word.
_NUMBERED_REF = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}\.)\s+(?:[A-Z][\w'’\-]+,?\s+)+")
_AUTHOR_LIST = re.compile(r"^\s*(?:[A-Z][\w'’\-]+,\s+(?:[A-Z]\.\s*)+(?:,|and|&)\s*){1,}")
_YEAR = re.compile(r"(?:\(|,\s|\.\s)(?:19|20)\d{2}[a-z]?(?:\)|\.|,)")
_VENUE = re.compile(
    r"\b(?:proceedings|proc\.|conference|journal|arxiv|preprint|transactions|workshop|"
    r"symposium|neurips|nips|icml|iclr|cvpr|iccv|eccv|acl|emnlp|naacl|aaai|ijcai|kdd|"
    r"facct|aies|ieee|acm|springer|elsevier|pp\.|vol\.|doi|https?://|in\s+advances\s+in)\b", re.I)
_TABLE_MENTION = re.compile(r"\b(?:table|tab\.)\s*[IVX\d]+", re.I)
_CAPTION_LINE = re.compile(r"^\s*(?:table|tab\.|fig\.?|figure)\s*[IVX\d]+[a-z]?\s*[:.|—–-]", re.I)
_OWN_RESULT = re.compile(
    r"\b(?:we|our)\b.*\b(?:report\w*|achiev\w*|obtain\w*|evaluat\w*|measur\w*|results?|outperform\w*)\b",
    re.I)


def looks_like_reference(line: str) -> bool:
    """Heuristic: does this line read like a bibliography entry?"""
    if _NUMBERED_REF.match(line) and (_YEAR.search(line) or _VENUE.search(line)):
        return True
    if _AUTHOR_LIST.match(line) and (_YEAR.search(line) or _VENUE.search(line)):
        return True
    return bool(_YEAR.search(line) and len(_VENUE.findall(line)) >= 1
                and re.search(r"\b[A-Z]\.\s", line))


def strip_bibliography(text: str, min_entries: int = 3) -> str:
    """Remove runs of reference-like lines (and the wrapped lines between them).

    A bibliography can survive section splitting when its heading is missed or
    when references follow an appendix; such runs only consume model context.
    """
    lines = text.splitlines(keepends=True)
    flags = [looks_like_reference(line) for line in lines]
    drop = [False] * len(lines)
    i = 0
    while i < len(lines):
        if not flags[i]:
            i += 1
            continue
        j, last, count = i, i, 0
        while j < len(lines) and j - last <= 3:
            if flags[j]:
                last, count = j, count + 1
            j += 1
        if count >= min_entries:
            for k in range(i, last + 1):
                drop[k] = True
            # A wrapped final entry continues for a line or two.
            for k in range(last + 1, min(last + 3, len(lines))):
                if lines[k].strip() and not lines[k].strip()[0].isupper() or _VENUE.search(lines[k]):
                    drop[k] = True
                else:
                    break
        i = last + 1
    return "".join(line for line, d in zip(lines, drop) if not d)


def _related_own_lines(section: Section) -> str:
    """From Related Work, keep only lines about the paper's own results."""
    lines = section.text.splitlines(keepends=True)
    return "".join(line for line in lines if _OWN_RESULT.search(line) or _TABLE_MENTION.search(line))


def experiments_section(content: PaperContent) -> str:
    """Text of the Experiments section ("" if no such heading was found).

    Headings like "Experiments", "Results", "Evaluation" all count; if the paper
    has several (e.g. "5 Experiments" then "5.2 Results"), they are joined.
    """
    return "\n".join(s.text for s in content.sections if s.kind == RESULTS).strip()


def _body_sections(content: PaperContent) -> list[tuple[Section, str]]:
    """Fallback body: no references; Related Work keeps only own-result lines."""
    out = []
    for s in content.sections:
        if s.kind == REFERENCES:
            continue
        text = _related_own_lines(s) if s.kind == RELATED else s.text
        out.append((s, text))
    return out


def llm_text(content: PaperContent) -> str:
    """Plain text for the model: the Experiments section, or else the paper body.

    Without an Experiments heading, every section except References is used;
    Related Work keeps only lines about the paper's own results, so other
    papers' metrics are not presented as this paper's. Bibliography-like runs
    are removed in both cases.
    """
    results = experiments_section(content)
    if results:
        return strip_bibliography(results).strip()
    body = "\n".join(text for _, text in _body_sections(content) if text.strip())
    return strip_bibliography(body).strip()


def _annotated(content: PaperContent, section: Section, text: str) -> str:
    """Section text with "[page N]" markers wherever the page changes."""
    title = section.heading or section.kind.replace("_", " ").title()
    out = [f"[Section: {title}]"]
    if not content.page_starts:
        out.append(text.strip())
        return "\n".join(out)
    kept = {line.rstrip("\n") for line in text.splitlines()}
    offset, page = section.start, None
    for line in section.text.splitlines(keepends=True):
        if line.rstrip("\n") in kept:
            current = content.page_of(offset)
            if current != page:
                out.append(f"[page {current}]")
                page = current
            out.append(line.rstrip("\n"))
        offset += len(line)
    return "\n".join(out)


def _table_blocks(content: PaperContent) -> list[str]:
    tables = [t for t in content.tables if t.section not in (REFERENCES, RELATED)]
    tables.sort(key=lambda t: (t.section != RESULTS, t.page, t.index))
    blocks = []
    for t in tables:
        where = f"page {t.page}" if t.page else ""
        label = ", ".join(x for x in (t.label, where) if x)
        blocks.append(table_as_text(t.rows, t.caption, label, t.header_rows or None))
    return blocks


def _context_windows(content: PaperContent, window: int = 2) -> list[str]:
    """Captions and paragraphs outside results sections that discuss a table."""
    blocks = []
    for s in content.sections:
        if s.kind in (RESULTS, REFERENCES, RELATED, ABSTRACT):
            continue
        lines = s.text.splitlines()
        keep: set[int] = set()
        for i, line in enumerate(lines):
            if _CAPTION_LINE.match(line) or _TABLE_MENTION.search(line):
                keep.update(range(max(0, i - window), min(len(lines), i + window + 1)))
        if keep:
            page = content.page_of(s.start) if content.page_starts else None
            marker = f"[Context from {s.heading or s.kind}" + (f", page {page}]" if page else "]")
            blocks.append(marker + "\n" + "\n".join(lines[i] for i in sorted(keep)))
    return blocks


def _fit(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", 0, limit)
    cut = cut if cut > limit // 2 else limit
    return text[:cut] + f"\n[... {len(text) - cut} characters omitted ...]"


def model_input(content: PaperContent, max_chars: int | None = None) -> str:
    """The annotated, bounded text sent to the model ("" if the paper has no text).

    Order: results sections (or the body fallback) with page markers, then
    tables with captions and headers, then table-related context from other
    sections. Tables get up to 35% of the budget and context up to 15%;
    unused budget passes to the main text.
    """
    if max_chars is None:
        max_chars = int(os.environ.get(MAX_CHARS_ENV) or MAX_MODEL_CHARS)
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    results = [s for s in content.sections if s.kind == RESULTS]
    if results:
        main = [_annotated(content, s, strip_bibliography(s.text)) for s in results if s.text.strip()]
    else:
        main = [_annotated(content, s, strip_bibliography(text))
                for s, text in _body_sections(content) if text.strip()]
    if not any(block.strip() for block in main) and not content.tables:
        return ""
    tables = "\n\n".join(_table_blocks(content))
    context = "\n\n".join(_context_windows(content)) if results else ""
    tables = _fit(tables, int(max_chars * 0.35))
    context = _fit(context, int(max_chars * 0.15))
    body = _fit("\n".join(main), max_chars - len(tables) - len(context) - 40)
    parts = [body]
    if tables:
        parts.append("[Tables]\n" + tables)
    if context:
        parts.append(context)
    return _fit("\n\n".join(p for p in parts if p.strip()), max_chars)
