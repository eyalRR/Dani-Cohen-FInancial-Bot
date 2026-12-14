"""Optional Langfuse + OpenTelemetry tracing for Dani Cohen Financial Bot.

Tracing activates only when LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set.
When disabled or unavailable, all helpers act as safe no-ops so bot execution
is never blocked by observability failures.
"""

import atexit
from contextlib import contextmanager
import logging
import os
from threading import Lock
from typing import Any, Iterator

logger = logging.getLogger(__name__)

_lock = Lock()
_initialized = False
_enabled = False
_langfuse_client = None
_propagate_attributes = None


class _NoOpObservation:
    """Fallback observation object returned when Langfuse tracing is disabled."""

    def update(self, **kwargs: Any) -> "_NoOpObservation":
        return self


def is_tracing_configured() -> bool:
    """Return True when required Langfuse credentials are present in env."""
    return bool(
        os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
        and os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    )


def is_tracing_enabled() -> bool:
    """Return True if Langfuse tracing was successfully initialized."""
    return _enabled


def init_tracing() -> bool:
    """Initialize Langfuse client and Anthropic OpenTelemetry instrumentation once.

    Must be called AFTER load_dotenv() so credentials are already in os.environ.
    """
    global _initialized, _enabled, _langfuse_client, _propagate_attributes
    with _lock:
        if _initialized:
            return _enabled
        _initialized = True

        if not is_tracing_configured():
            logger.info(
                "Langfuse tracing disabled (LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set)."
            )
            return False

        # Support LANGFUSE_HOST alias if LANGFUSE_BASE_URL is not explicitly set.
        if not os.getenv("LANGFUSE_BASE_URL") and os.getenv("LANGFUSE_HOST"):
            os.environ["LANGFUSE_BASE_URL"] = os.environ["LANGFUSE_HOST"]
        os.environ.setdefault("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

        try:
            from langfuse import get_client, propagate_attributes
            from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor

            client = get_client()
            instrumentor = AnthropicInstrumentor()
            if not getattr(instrumentor, "is_instrumented_by_opentelemetry", False):
                instrumentor.instrument()

            _langfuse_client = client
            _propagate_attributes = propagate_attributes
            _enabled = True
            logger.info(
                "Langfuse tracing enabled (base_url=%s).",
                os.getenv("LANGFUSE_BASE_URL"),
            )
        except Exception as exc:
            logger.warning("Failed to initialize Langfuse tracing (continuing without it): %s", exc)
            _enabled = False
            _langfuse_client = None
            _propagate_attributes = None

        return _enabled


@contextmanager
def trace_span(
    name: str,
    *,
    as_type: str = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    tags: list[str] | None = None,
) -> Iterator[Any]:
    """Open a nested Langfuse observation (or a no-op if tracing is disabled)."""
    if not _enabled or _langfuse_client is None:
        yield _NoOpObservation()
        return

    kwargs: dict[str, Any] = {"as_type": as_type, "name": name}
    if input is not None:
        kwargs["input"] = input
    if metadata is not None:
        kwargs["metadata"] = metadata

    try:
        cm = _langfuse_client.start_as_current_observation(**kwargs)
    except Exception as exc:
        logger.warning("Could not start Langfuse span %s: %s", name, exc)
        yield _NoOpObservation()
        return

    with cm as observation:
        if tags and _propagate_attributes is not None:
            with _propagate_attributes(tags=tags):
                yield observation
        else:
            yield observation


def flush_tracing() -> None:
    """Flush pending Langfuse spans before one-shot script exit."""
    if _enabled and _langfuse_client is not None:
        try:
            _langfuse_client.flush()
        except Exception as exc:
            logger.warning("Failed to flush Langfuse traces: %s", exc)


def reset_tracing_for_tests() -> None:
    """Reset module state for offline unit tests."""
    global _initialized, _enabled, _langfuse_client, _propagate_attributes
    with _lock:
        _initialized = False
        _enabled = False
        _langfuse_client = None
        _propagate_attributes = None


atexit.register(flush_tracing)
