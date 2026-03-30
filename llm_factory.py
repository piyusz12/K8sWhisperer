"""
llm_factory.py — Central LLM provider with Gemini primary, Anthropic fallback.

Priority:
  1. Google Gemini     — if GOOGLE_API_KEY is set (primary)
  2. Anthropic Claude  — if ANTHROPIC_API_KEY is set (fallback)

Usage in any node:
    from llm_factory import get_llm
    _llm = get_llm(temperature=0, max_tokens=1024)
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import structlog

from config import settings

log = structlog.get_logger(__name__)


def get_llm(temperature: float = 0, max_tokens: int = 1024) -> Any:
    """
    Return the best available LLM.
    Tries Gemini first; falls back to Anthropic if no Gemini key is set.
    Raises RuntimeError if neither provider is configured.
    """
    if settings.google_api_key:
        return _make_gemini(temperature, max_tokens)

    if settings.anthropic_api_key:
        return _make_anthropic(temperature, max_tokens)

    raise RuntimeError(
        "No LLM provider configured. Set GOOGLE_API_KEY in your .env file."
    )


def _make_anthropic(temperature: float, max_tokens: int) -> Any:
    from langchain_anthropic import ChatAnthropic
    log.info("llm_provider", provider="anthropic", model=settings.claude_model)
    return ChatAnthropic(
        model=settings.claude_model,
        api_key=settings.anthropic_api_key,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def _make_gemini(temperature: float, max_tokens: int) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI
    log.info("llm_provider", provider="gemini", model=settings.gemini_model)
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.google_api_key,
        temperature=temperature,
        max_output_tokens=max_tokens,
    )
