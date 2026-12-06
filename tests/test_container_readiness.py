"""Offline unit tests for container readiness helpers in src/main.py."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import main as bot_main  # noqa: E402
from config import Settings  # noqa: E402


class TestContainerReadiness(unittest.TestCase):
    """Verify runtime guards and CLI environment checks."""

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


if __name__ == "__main__":
    unittest.main()
