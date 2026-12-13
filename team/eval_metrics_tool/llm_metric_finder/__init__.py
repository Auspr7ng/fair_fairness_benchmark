"""Paper text -> the metrics an LLM reports, with cited evidence (any LiteLLM provider)."""

from .llm import (API_BASE_ENV, MODEL_ENV, LLMError, ProposedMetric, ask_llm, ask_llm_detailed,
                  resolve_model)

__all__ = ["API_BASE_ENV", "MODEL_ENV", "LLMError", "ProposedMetric", "ask_llm",
           "ask_llm_detailed", "resolve_model"]
