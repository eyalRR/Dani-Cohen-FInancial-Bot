"""Offline unit tests for container readiness helpers in src/main.py."""

import csv
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import main as bot_main  # noqa: E402
from config import Settings, close_model_registry  # noqa: E402
import observability  # noqa: E402


class TestContainerReadiness(unittest.TestCase):
    """Verify runtime guards, CLI environment checks, and model registry resolution."""

    def tearDown(self):
        close_model_registry()
        observability.reset_tracing_for_tests()

    def test_update_requirements_skipped_when_disabled(self):
        with patch.dict(os.environ, {"DISABLE_AUTO_UPDATE": "true"}), patch.object(
            bot_main.subprocess, "run"
        ) as mock_run:
            bot_main.update_requirements()
            mock_run.assert_not_called()

    def test_check_environment_fails_when_required_missing(self):
        with patch.object(Settings, "TELEGRAM_BOT_TOKEN", None), patch.object(
            Settings, "CHANNEL_ID_PRIVATE", None
        ), patch.object(Settings, "ANTHROPIC_API_KEY", None):
            self.assertEqual(bot_main.check_environment(require_env=True), 1)
            self.assertEqual(bot_main.check_environment(require_env=False), 0)

    def test_check_environment_passes_when_required_present(self):
        with patch.object(Settings, "TELEGRAM_BOT_TOKEN", "tok"), patch.object(
            Settings, "CHANNEL_ID_PRIVATE", "-100"
        ), patch.object(Settings, "ANTHROPIC_API_KEY", "sk"):
            self.assertEqual(bot_main.check_environment(require_env=True), 0)

    def test_model_registry_resolves_bundled_anthropic_tiers_offline(self):
        close_model_registry()
        with patch.dict(
            os.environ,
            {
                "MODELS_URL": "",
                "MODELS_CACHE": "",
                "ANTHROPIC_SONNET_MODEL": "",
                "ANTHROPIC_HAIKU_MODEL": "",
            },
        ):
            balanced = Settings.get_anthropic_model("balanced")
            fast = Settings.get_anthropic_model("fast")
            self.assertTrue(balanced.startswith("claude-"))
            self.assertTrue(fast.startswith("claude-"))
            self.assertNotEqual(balanced, fast)

    def test_model_registry_respects_env_overrides(self):
        with patch.dict(
            os.environ,
            {
                "ANTHROPIC_SONNET_MODEL": "claude-custom-sonnet",
                "ANTHROPIC_HAIKU_MODEL": "claude-custom-haiku",
            },
        ):
            self.assertEqual(
                Settings.get_anthropic_model("balanced"), "claude-custom-sonnet"
            )
            self.assertEqual(
                Settings.get_anthropic_model("fast"), "claude-custom-haiku"
            )

    def test_save_analysis_to_csv_writes_bom_only_once(self):
        sample = SimpleNamespace(
            future_name="S&P 500",
            entry_price="5000",
            target_price="5100",
            stop_loss="4950",
            trade_direction="long",
            analysis_summary="ניתוח לדוגמה\nשורה שנייה",
        )
        with tempfile.TemporaryDirectory() as tmpdir, patch.object(
            Settings, "OUTPUT_DIR", tmpdir
        ):
            bot_main.save_analysis_to_csv(sample, "S&P 500")
            bot_main.save_analysis_to_csv(sample, "S&P 500")

            csv_path = os.path.join(tmpdir, "analysis_history.csv")
            raw = open(csv_path, "rb").read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.count(b"\xef\xbb\xbf"), 1)

            with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(len(rows), 3)
            self.assertFalse(rows[1][0].startswith("\ufeff"))
            self.assertFalse(rows[2][0].startswith("\ufeff"))

    def test_langfuse_tracing_is_safe_noop_without_credentials(self):
        observability.reset_tracing_for_tests()
        with patch.dict(
            os.environ,
            {"LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": ""},
        ):
            self.assertFalse(observability.init_tracing())
            self.assertFalse(observability.is_tracing_enabled())
            with observability.trace_span(
                "test-span", input={"k": "v"}, tags=["feature:test"]
            ) as span:
                span.update(output={"ok": True})
            observability.flush_tracing()

    def test_format_technical_telegram_message_composes_levels_and_rr(self):
        sample = SimpleNamespace(
            future_name="NASDAQ-100",
            entry_price="27,826.76",
            target_price="29,400",
            stop_loss="26,650",
            trade_direction="long",
            analysis_summary="פריצה נקייה מעל קו התעלה בנפח גבוה.",
        )
        text = bot_main.format_technical_telegram_message(sample)
        self.assertIn("פריצה נקייה מעל קו התעלה בנפח גבוה.", text)
        self.assertIn("כיוון מועדף: לונג", text)
        self.assertIn("כניסה: 27,826.76", text)
        self.assertIn("יעד: 29,400", text)
        self.assertIn("סטופ (הגנה): 26,650", text)
        self.assertIn("יחס סיכון/סיכוי: 1:1.3", text)
        self.assertTrue(text.endswith("— דני כהן"))

    def test_format_technical_telegram_message_short_and_non_numeric_price(self):
        sample = SimpleNamespace(
            future_name="S&P 500",
            entry_price="market",
            target_price="5,800",
            stop_loss="6,100",
            trade_direction="short",
            analysis_summary="שבירה מתחת לתמיכה.",
        )
        text = bot_main.format_technical_telegram_message(sample)
        self.assertIn("כיוון מועדף: שורט", text)
        self.assertNotIn("יחס סיכון/סיכוי", text)
        self.assertTrue(text.endswith("— דני כהן"))


if __name__ == "__main__":
    unittest.main()
