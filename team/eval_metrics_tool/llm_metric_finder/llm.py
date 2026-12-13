"""Ask an LLM which metrics a paper reports (any LiteLLM provider).

The model is a LiteLLM model string, e.g. "ollama/qwen3:4b", "gpt-4o-mini",
"anthropic/claude-haiku-5-5", "openrouter/...". API keys are read by LiteLLM
from the provider's usual environment variable (OPENAI_API_KEY,
ANTHROPIC_API_KEY, ...); local models such as Ollama need none.

All of these can live in a .env file: the nearest one above the current
directory (or above this package) is loaded once. Variables already set in the
shell win over .env.
"""

import json
import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MODEL_ENV = "EVAL_METRICS_MODEL"
API_BASE_ENV = "EVAL_METRICS_API_BASE"


def find_env_file() -> Path | None:
    """Nearest .env walking up from the cwd, then from this package."""
    for start in (Path.cwd(), Path(__file__).resolve().parent):
        for d in (start, *start.parents):
            if (d / ".env").is_file():
                return d / ".env"
    return None


@lru_cache(maxsize=1)
def load_env() -> Path | None:
    """Load .env into os.environ (once, without overriding). Returns the file used."""
    path = find_env_file()
    if path is not None:
        from dotenv import load_dotenv
        load_dotenv(path, override=False)
    return path

SYSTEM_PROMPT = (
    "You read text from an AI/ML research paper (its Experiments section, or the "
    "whole paper body when it has no such section, plus its tables) and identify "
    "the evaluation metrics the paper itself uses to report its results (e.g. "
    "accuracy, F1, BLEU, demographic parity difference). Ignore metrics that "
    "are only mentioned when discussing other people's work. "
    "Do not list negated or unused metrics, training-only losses, or quantities "
    "used only for model selection or early stopping. Keep error "
    "rates distinct from accuracy, and average precision distinct from mean "
    "average precision. Use a name supported by a result statement or table.\n"
    "Reply with only a JSON array, most important first. Each item is an object:\n"
    '{"metric": the name as the paper writes it, '
    '"evidence": a short verbatim quote (under 200 characters) copied exactly from the '
    "text or table that shows the paper reporting this metric, "
    '"page": the page number from the nearest [page N] marker, or null, '
    '"table": the table label such as "Table 2", or null, '
    '"row": the table row label of the paper\'s main result (e.g. its method name), or null, '
    '"column": the table column header for this metric, or null, '
    '"dataset": the dataset or experimental condition of that result, or null, '
    '"value": the reported number for that result, or null}\n'
    "Copy quotes and labels exactly; use null instead of guessing a location or value. "
    "Reply [] if the text reports no metrics."
)

_FIELDS = ("evidence", "page", "table", "row", "column", "dataset", "value")


@dataclass(frozen=True)
class ProposedMetric:
    """A metric name proposed by the model, with the support it cited.

    Nothing here is verified: ``metric_selector`` checks the quote and
    location against the paper before the name or value is used.
    """
    name: str
    evidence: str = ""
    page: int | None = None
    table: str | None = None
    row: str | None = None
    column: str | None = None
    dataset: str | None = None
    value: float | None = None

    def location(self) -> dict:
        """The non-empty location fields, e.g. {"page": 6, "table": "Table 2"}."""
        out = {}
        for key in ("page", "table", "row", "column", "dataset"):
            value = getattr(self, key)
            if value not in (None, ""):
                out[key] = value
        return out


class LLMError(Exception):
    """The LLM could not be reached or gave an unusable answer."""


def resolve_model(model: str | None) -> str | None:
    load_env()
    return model or os.environ.get(MODEL_ENV) or None


def _arrays(reply: str) -> list[list]:
    """Every top-level JSON array in the reply, in order."""
    decoder = json.JSONDecoder()
    found, i = [], reply.find("[")
    while i != -1:
        try:
            value, end = decoder.raw_decode(reply, i)
        except json.JSONDecodeError:
            i = reply.find("[", i + 1)
            continue
        if isinstance(value, list):
            found.append(value)
        i = reply.find("[", end)
    return found


def _text(value) -> str | None:
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _page(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str):
        match = re.search(r"\d+", value)
        if match and int(match.group()) > 0:
            return int(match.group())
    return None


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        match = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?)\s*%?\s*", value)
        if match:
            return float(match.group(1))
    return None


def _item(item) -> ProposedMetric | None:
    if isinstance(item, str):
        name = _text(item)
        return ProposedMetric(name) if name else None
    if not isinstance(item, dict):
        return None
    name = _text(item.get("metric") or item.get("name"))
    if not name:
        return None
    evidence = _text(item.get("evidence") or item.get("quote")) or ""
    return ProposedMetric(
        name=name, evidence=evidence[:400], page=_page(item.get("page")),
        table=_text(item.get("table")), row=_text(item.get("row")),
        column=_text(item.get("column")), dataset=_text(item.get("dataset")),
        value=_number(item.get("value")),
    )


def _parse_detailed(reply: str) -> list[ProposedMetric]:
    # Reasoning models (qwen3, deepseek-r1) may wrap thoughts in <think> tags.
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
    arrays = _arrays(reply)
    if not arrays:
        if re.search(r"\[.*\]", reply, re.S):
            raise LLMError(f"invalid JSON in LLM reply: {reply[:200]!r}")
        raise LLMError(f"no JSON array in LLM reply: {reply[:200]!r}")
    # The final answer is the last array with a usable item ("Example: [..].
    # Final answer: [..]"); an explicit empty final array means "none".
    for items in reversed(arrays):
        if not items:
            if items is arrays[-1]:
                return []
            continue
        proposals, seen = [], set()
        for item in items:
            proposed = _item(item)
            if proposed and proposed.name.lower() not in seen:
                seen.add(proposed.name.lower())
                proposals.append(proposed)
        if proposals:
            return proposals
    raise LLMError(f"no usable metric names in LLM reply: {reply[:200]!r}")


def _parse(reply: str) -> list[str]:
    return [p.name for p in _parse_detailed(reply)]


def ask_llm_detailed(section: str, model: str, top_k: int = 5, api_base: str | None = None,
                     api_key: str | None = None, timeout: float = 120) -> list[ProposedMetric]:
    """Metrics the LLM finds in ``section`` with its cited evidence (<= top_k)."""
    try:
        import litellm  # imported lazily: slow to import, unused by --no-llm
    except ImportError as exc:
        raise LLMError("litellm is not installed: pip install -r requirements.txt") from exc
    litellm.suppress_debug_info = True  # no "Give Feedback" banners on errors
    load_env()  # API keys / EVAL_METRICS_API_BASE may come from .env
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"List at most {top_k} metrics.\n\nPaper text:\n{section}"},
    ]
    try:
        # Some models reject temperature=0 (Claude 5, OpenAI reasoning models);
        # drop_params makes LiteLLM omit it for them instead of failing.
        resp = litellm.completion(
            model=model, messages=messages, temperature=0, drop_params=True, timeout=timeout,
            api_base=api_base or os.environ.get(API_BASE_ENV), api_key=api_key,
        )
        reply = resp.choices[0].message.content or ""
    except Exception as exc:  # litellm raises many provider-specific types
        raise LLMError(f"LLM call to {model!r} failed: {exc}") from exc
    return _parse_detailed(reply)[:top_k]


def ask_llm(section: str, model: str, top_k: int = 5, api_base: str | None = None,
            api_key: str | None = None, timeout: float = 120) -> list[str]:
    """Metric names the LLM finds in ``section``, most important first (<= top_k)."""
    return [p.name for p in ask_llm_detailed(section, model, top_k, api_base, api_key, timeout)]
