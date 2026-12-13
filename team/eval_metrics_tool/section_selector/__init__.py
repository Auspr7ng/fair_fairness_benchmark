"""Structured paper -> the text to send to a model."""

from .paper_text import (MAX_MODEL_CHARS, experiments_section, llm_text, looks_like_reference,
                         model_input, strip_bibliography)

__all__ = ["MAX_MODEL_CHARS", "experiments_section", "llm_text", "looks_like_reference",
           "model_input", "strip_bibliography"]
