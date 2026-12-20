"""Offline unit tests for src/llm_client.py."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import BaseModel

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import llm_client  # noqa: E402
from config import Settings  # noqa: E402


class _SampleOutput(BaseModel):
    name: str
    value: int


def _fake_usage(input_tokens=100, output_tokens=50, reasoning_tokens=None):
    usage = SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens)
    if reasoning_tokens is not None:
        usage.reasoning_tokens = reasoning_tokens
    return usage


def _fake_message(content, stop_reason="end_turn", model="claude-test", usage=None):
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model=model,
        usage=usage or _fake_usage(),
    )


class TestLLMClient(unittest.TestCase):
    """Verify safe block extraction, stop_reason guards, and request shaping."""

    def tearDown(self):
        llm_client.reset_llm_client_for_tests()

    def test_extract_text_skips_thinking_and_joins_multiple_text_blocks(self):
        msg = _fake_message(
            [
                SimpleNamespace(type="thinking", thinking="internal thoughts"),
                SimpleNamespace(type="redacted_thinking", data="..."),
                SimpleNamespace(type="server_tool_use", name="web_search"),
                SimpleNamespace(type="text", text="שלום "),
                SimpleNamespace(type="text", text="עולם"),
            ]
        )
        self.assertEqual(llm_client.extract_text(msg), "שלום עולם")

    def test_check_stop_reason_raises_on_truncation_and_records_span_metadata(self):
        span = MagicMock()
        msg = _fake_message(
            [SimpleNamespace(type="text", text="half...")],
            stop_reason="max_tokens",
            model="claude-sonnet-5-5",
            usage=_fake_usage(1200, 2048, reasoning_tokens=900),
        )
        with self.assertRaises(llm_client.LLMResponseError) as ctx:
            llm_client.check_stop_reason(msg, context="chart", span=span)

        self.assertEqual(ctx.exception.stop_reason, "max_tokens")
        self.assertEqual(ctx.exception.usage["reasoning_tokens"], 900)
        span.update.assert_called_once()
        meta = span.update.call_args.kwargs["metadata"]["llm"]
        self.assertEqual(meta["stop_reason"], "max_tokens")
        self.assertEqual(meta["output_tokens"], 2048)

    def test_check_stop_reason_raises_on_refusal(self):
        msg = _fake_message([], stop_reason="refusal")
        with self.assertRaises(llm_client.LLMResponseError) as ctx:
            llm_client.check_stop_reason(msg, context="macro")
        self.assertEqual(ctx.exception.stop_reason, "refusal")

    def test_generate_text_disables_thinking_by_default_and_ignores_thinking_block(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _fake_message(
            [
                SimpleNamespace(type="thinking", thinking="ignore me"),
                SimpleNamespace(type="text", text="  פוסט מסודר  "),
            ]
        )
        span = MagicMock()
        with patch.object(llm_client, "get_anthropic_client", return_value=mock_client), patch.object(
            Settings, "get_anthropic_model", return_value="claude-haiku-5-5"
        ):
            result = llm_client.generate_text(
                tier="fast",
                system="sys",
                messages=[{"role": "user", "content": "hi"}],
                context="fix_hebrew_text",
                span=span,
            )

        self.assertEqual(result, "פוסט מסודר")
        call_kwargs = mock_client.messages.create.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "claude-haiku-5-5")
        self.assertEqual(call_kwargs["thinking"], {"type": "disabled"})
        self.assertEqual(call_kwargs["max_tokens"], llm_client.DEFAULT_TEXT_MAX_TOKENS)
        span.update.assert_called_once()

    def test_generate_text_raises_when_no_text_blocks_present(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _fake_message(
            [SimpleNamespace(type="thinking", thinking="only thoughts")]
        )
        with patch.object(llm_client, "get_anthropic_client", return_value=mock_client), patch.object(
            Settings, "get_anthropic_model", return_value="claude-haiku-5-5"
        ):
            with self.assertRaises(llm_client.LLMResponseError):
                llm_client.generate_text(
                    tier="fast",
                    system="sys",
                    messages=[{"role": "user", "content": "hi"}],
                )

    def test_generate_structured_validates_after_stop_reason_check(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _fake_message(
            [
                SimpleNamespace(type="thinking", thinking="analyzing chart"),
                SimpleNamespace(type="text", text='{"name":"NDX","value":27826}'),
            ]
        )
        fake_anthropic = SimpleNamespace(
            transform_schema=lambda cls: {"type": "object", "title": cls.__name__}
        )
        with patch.dict(sys.modules, {"anthropic": fake_anthropic}), patch.object(
            llm_client, "get_anthropic_client", return_value=mock_client
        ), patch.object(
            Settings, "get_anthropic_model", return_value="claude-sonnet-5-5"
        ):
            parsed = llm_client.generate_structured(
                tier="balanced",
                system="sys",
                messages=[{"role": "user", "content": "chart"}],
                output_format=_SampleOutput,
            )

        self.assertEqual(parsed, _SampleOutput(name="NDX", value=27826))
        call_kwargs = mock_client.messages.create.call_args.kwargs
        self.assertEqual(call_kwargs["max_tokens"], llm_client.DEFAULT_STRUCTURED_MAX_TOKENS)
        self.assertNotIn("thinking", call_kwargs)
        self.assertEqual(call_kwargs["output_config"]["format"]["type"], "json_schema")

    def test_generate_structured_surfaces_max_tokens_before_json_validation(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _fake_message(
            [SimpleNamespace(type="text", text='{"name":"SPX","val')],
            stop_reason="max_tokens",
        )
        fake_anthropic = SimpleNamespace(
            transform_schema=lambda cls: {"type": "object", "title": cls.__name__}
        )
        with patch.dict(sys.modules, {"anthropic": fake_anthropic}), patch.object(
            llm_client, "get_anthropic_client", return_value=mock_client
        ), patch.object(
            Settings, "get_anthropic_model", return_value="claude-sonnet-5-5"
        ):
            with self.assertRaises(llm_client.LLMResponseError) as ctx:
                llm_client.generate_structured(
                    tier="balanced",
                    system="sys",
                    messages=[{"role": "user", "content": "chart"}],
                    output_format=_SampleOutput,
                )
        self.assertEqual(ctx.exception.stop_reason, "max_tokens")

    def test_generate_with_web_search_returns_raw_message(self):
        raw_msg = _fake_message(
            [
                SimpleNamespace(type="thinking", thinking="searching"),
                SimpleNamespace(type="web_search_tool_result", content=[]),
                SimpleNamespace(type="text", text="סיכום מאקרו"),
            ]
        )
        mock_client = MagicMock()
        mock_client.messages.create.return_value = raw_msg
        with patch.object(llm_client, "get_anthropic_client", return_value=mock_client), patch.object(
            Settings, "get_anthropic_model", return_value="claude-sonnet-5-5"
        ):
            returned = llm_client.generate_with_web_search(
                tier="balanced",
                system="sys",
                user_prompt="macro",
                max_uses=5,
            )

        self.assertIs(returned, raw_msg)
        call_kwargs = mock_client.messages.create.call_args.kwargs
        self.assertEqual(call_kwargs["max_tokens"], llm_client.DEFAULT_WEB_SEARCH_MAX_TOKENS)
        self.assertEqual(call_kwargs["tools"][0]["type"], "web_search_20260209")
        self.assertEqual(call_kwargs["tools"][0]["max_uses"], 5)

    def test_date_filter_ignores_web_search_tool_result_error(self):
        import date_filter

        raw_msg = _fake_message(
            [
                SimpleNamespace(
                    type="web_search_tool_result",
                    content=SimpleNamespace(type="web_search_tool_result_error", error_code="max_uses_exceeded"),
                )
            ]
        )
        valid_urls, stats, all_results = date_filter.filter_search_results(raw_msg)
        self.assertEqual(valid_urls, set())
        self.assertEqual(stats["total"], 0)
        self.assertEqual(all_results, [])


if __name__ == "__main__":
    unittest.main()
