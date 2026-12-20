"""Centralized, thin Anthropic client wrapper for Dani Cohen Financial Bot.

Provides:
- One lazily initialized Anthropic client (created after init_tracing()).
- Safe text extraction across ThinkingBlock / tool / multi-text responses.
- Consistent stop_reason and usage logging (and failure on truncation/refusal).
- Structured output via messages.create + output_config so Langfuse records
  usage and stop_reason even when Pydantic validation fails.
- Explicit thinking control and generous token budgets per call pattern.
"""

from __future__ import annotations

import logging
from threading import Lock
from typing import Any, TypeVar

from pydantic import BaseModel

from config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Explicit thinking configurations accepted by Anthropic Messages API.
THINKING_DISABLED: dict[str, Any] = {"type": "disabled"}

# Default output token budgets (you are billed only for tokens actually generated).
DEFAULT_TEXT_MAX_TOKENS = 4096
DEFAULT_STRUCTURED_MAX_TOKENS = 8192
DEFAULT_WEB_SEARCH_MAX_TOKENS = 8192
WEB_SEARCH_TOOL_TYPE = "web_search_20260209"

_BLOCKING_STOP_REASONS = {"max_tokens", "refusal"}

_client_lock = Lock()
_client: Any = None


class LLMResponseError(RuntimeError):
    """Raised when an LLM response is incomplete, refused, or unparseable."""

    def __init__(
        self,
        message: str,
        *,
        stop_reason: str | None = None,
        model: str | None = None,
        usage: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.stop_reason = stop_reason
        self.model = model
        self.usage = usage or {}


def get_anthropic_client() -> Any:
    """Return the process-wide Anthropic client, created lazily on first use."""
    global _client
    with _client_lock:
        if _client is None:
            from anthropic import Anthropic

            _client = Anthropic(api_key=Settings.ANTHROPIC_API_KEY)
        return _client


def reset_llm_client_for_tests() -> None:
    """Reset the cached Anthropic client (for offline unit tests)."""
    global _client
    with _client_lock:
        _client = None


def extract_text(response: Any) -> str:
    """Concatenate all text content blocks, safely ignoring thinking/tool blocks."""
    content = getattr(response, "content", None) or []
    parts: list[str] = []
    for block in content:
        if getattr(block, "type", None) == "text":
            text = getattr(block, "text", None)
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def get_usage_summary(response: Any) -> dict[str, Any]:
    """Extract normalized token/stop metadata from an Anthropic Message."""
    usage = getattr(response, "usage", None)
    summary: dict[str, Any] = {
        "model": getattr(response, "model", None),
        "stop_reason": getattr(response, "stop_reason", None),
        "input_tokens": getattr(usage, "input_tokens", None) if usage else None,
        "output_tokens": getattr(usage, "output_tokens", None) if usage else None,
    }
    if usage is not None:
        # Include reasoning/thinking token counts if exposed by the SDK version.
        for attr in ("reasoning_tokens", "thinking_tokens"):
            val = getattr(usage, attr, None)
            if val is not None:
                summary["reasoning_tokens"] = val
                break
        output_details = getattr(usage, "output_tokens_details", None)
        if output_details is not None and "reasoning_tokens" not in summary:
            val = getattr(output_details, "reasoning_tokens", None)
            if val is not None:
                summary["reasoning_tokens"] = val
    return summary


def check_stop_reason(
    response: Any, *, context: str = "llm_call", span: Any = None
) -> dict[str, Any]:
    """Log usage/stop metadata and raise LLMResponseError on truncation or refusal."""
    summary = get_usage_summary(response)
    _attach_span_metadata(span, summary)
    stop_reason = summary.get("stop_reason")
    logger.info(
        "LLM response [%s]: model=%s stop_reason=%s in=%s out=%s%s",
        context,
        summary.get("model"),
        stop_reason,
        summary.get("input_tokens"),
        summary.get("output_tokens"),
        f" reasoning={summary['reasoning_tokens']}"
        if "reasoning_tokens" in summary
        else "",
    )
    if stop_reason in _BLOCKING_STOP_REASONS:
        raise LLMResponseError(
            f"{context} stopped early with stop_reason={stop_reason!r} "
            f"(model={summary.get('model')}, out={summary.get('output_tokens')})",
            stop_reason=stop_reason,
            model=summary.get("model"),
            usage=summary,
        )
    return summary


def _build_request_kwargs(
    *,
    model: str,
    max_tokens: int,
    system: str,
    messages: list[dict[str, Any]],
    thinking: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    output_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": messages,
    }
    if thinking is not None:
        kwargs["thinking"] = thinking
    if tools is not None:
        kwargs["tools"] = tools
    if output_config is not None:
        kwargs["output_config"] = output_config
    return kwargs


def _attach_span_metadata(span: Any, summary: dict[str, Any]) -> None:
    """Best-effort attach LLM metadata to an active Langfuse span."""
    if span is None:
        return
    try:
        span.update(metadata={"llm": summary})
    except Exception:
        pass


def generate_text(
    *,
    tier: str,
    system: str,
    messages: list[dict[str, Any]],
    max_tokens: int = DEFAULT_TEXT_MAX_TOKENS,
    thinking: dict[str, Any] | None = THINKING_DISABLED,
    context: str = "generate_text",
    span: Any = None,
) -> str:
    """Generate plain text with safe block extraction and stop_reason checks."""
    model = Settings.get_anthropic_model(tier)
    kwargs = _build_request_kwargs(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
        thinking=thinking,
    )
    response = get_anthropic_client().messages.create(**kwargs)
    summary = check_stop_reason(response, context=context, span=span)

    text = extract_text(response).strip()
    if not text:
        raise LLMResponseError(
            f"{context} returned no text blocks (model={summary.get('model')}, "
            f"stop_reason={summary.get('stop_reason')})",
            stop_reason=summary.get("stop_reason"),
            model=summary.get("model"),
            usage=summary,
        )
    return text


def generate_structured(
    *,
    tier: str,
    system: str,
    messages: list[dict[str, Any]],
    output_format: type[T],
    max_tokens: int = DEFAULT_STRUCTURED_MAX_TOKENS,
    thinking: dict[str, Any] | None = None,
    context: str = "generate_structured",
    span: Any = None,
) -> T:
    """Generate and validate a Pydantic model via Anthropic JSON schema output.

    Calls messages.create directly (instead of messages.parse) so stop_reason and
    token usage are recorded before Pydantic validation runs.
    """
    from anthropic import transform_schema

    model = Settings.get_anthropic_model(tier)
    schema = transform_schema(output_format)
    kwargs = _build_request_kwargs(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
        thinking=thinking,
        output_config={
            "format": {
                "type": "json_schema",
                "schema": schema,
            }
        },
    )
    response = get_anthropic_client().messages.create(**kwargs)
    summary = check_stop_reason(response, context=context, span=span)

    raw_text = extract_text(response).strip()
    if not raw_text:
        raise LLMResponseError(
            f"{context} returned empty text for {output_format.__name__} "
            f"(model={summary.get('model')}, stop_reason={summary.get('stop_reason')})",
            stop_reason=summary.get("stop_reason"),
            model=summary.get("model"),
            usage=summary,
        )
    return output_format.model_validate_json(raw_text)


def generate_with_web_search(
    *,
    tier: str,
    system: str,
    user_prompt: str,
    max_tokens: int = DEFAULT_WEB_SEARCH_MAX_TOKENS,
    max_uses: int = 5,
    thinking: dict[str, Any] | None = None,
    context: str = "generate_with_web_search",
    span: Any = None,
) -> Any:
    """Call Claude with the Anthropic web_search tool and return the raw Message.

    Returns the raw response so callers (e.g. date_filter.py) can inspect
    web_search_tool_result blocks, page_age timestamps, and citations.
    """
    model = Settings.get_anthropic_model(tier)
    kwargs = _build_request_kwargs(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_prompt}],
        thinking=thinking,
        tools=[
            {
                "type": WEB_SEARCH_TOOL_TYPE,
                "name": "web_search",
                "max_uses": max_uses,
            }
        ],
    )
    response = get_anthropic_client().messages.create(**kwargs)
    check_stop_reason(response, context=context, span=span)
    return response
