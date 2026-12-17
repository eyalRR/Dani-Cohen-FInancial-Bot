# config.py
import atexit
import logging
import os
from pathlib import Path
import sys
from threading import Lock
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ai_models.model_registry import Registry  # noqa: E402

DEFAULT_MODELS_URL = (
    "https://github.com/eyalRR/ai-model-registry/releases/latest/download/models.json"
)
DEFAULT_MODELS_CACHE = str(ROOT_DIR / ".cache" / "models.json")

_TIER_OVERRIDE_ENV = {
    "balanced": "ANTHROPIC_SONNET_MODEL",
    "fast": "ANTHROPIC_HAIKU_MODEL",
}

_registry_lock = Lock()
_registry = None


def get_model_registry() -> Registry:
    """Return the process-wide Registry instance, initialized lazily on first use."""
    global _registry
    with _registry_lock:
        if _registry is None:
            url = os.getenv("MODELS_URL", DEFAULT_MODELS_URL).strip() or None
            cache = os.getenv("MODELS_CACHE", DEFAULT_MODELS_CACHE).strip() or None
            _registry = Registry(url, cache=cache)
        return _registry


def close_model_registry() -> None:
    """Stop background polling and reset the singleton registry."""
    global _registry
    with _registry_lock:
        if _registry is not None:
            _registry.close()
            _registry = None


atexit.register(close_model_registry)


class Settings:
    # Telegram Configuration
    TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
    TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID')
    CHANNEL_ID_PUBLIC = os.getenv('CHANNEL_ID_PUBLIC')
    CHANNEL_ID_PRIVATE = os.getenv('CHANNEL_ID_PRIVATE')
    
    # API Keys
    ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY')
    REPLICATE_API_TOKEN = os.getenv('REPLICATE_API_TOKEN')

    # Shared AI Model Registry Configuration
    MODELS_URL = os.getenv('MODELS_URL', DEFAULT_MODELS_URL)
    MODELS_CACHE = os.getenv('MODELS_CACHE', DEFAULT_MODELS_CACHE)

    # Optional Langfuse Observability Configuration
    LANGFUSE_PUBLIC_KEY = os.getenv('LANGFUSE_PUBLIC_KEY')
    LANGFUSE_SECRET_KEY = os.getenv('LANGFUSE_SECRET_KEY')
    LANGFUSE_BASE_URL = os.getenv('LANGFUSE_BASE_URL', 'https://cloud.langfuse.com')

    @classmethod
    def get_anthropic_model(cls, tier: str) -> str:
        """Resolve an Anthropic model ID per request via the shared registry.

        Respects optional ANTHROPIC_SONNET_MODEL / ANTHROPIC_HAIKU_MODEL env overrides.
        """
        override_var = _TIER_OVERRIDE_ENV.get(tier)
        if override_var:
            override = os.getenv(override_var, "").strip()
            if override:
                logger.info("AI model anthropic/%s: %s (from %s)", tier, override, override_var)
                return override
        registry = get_model_registry()
        model = registry.model("anthropic", tier)
        logger.info("AI model anthropic/%s: %s (registry %s)", tier, model,
                    registry.version or "unversioned")
        return model

    # Where run_history.log and analysis_history.csv are written.
    # Defaults to src/ for local runs; in Docker this is mounted to a persistent volume.
    OUTPUT_DIR = os.getenv('OUTPUT_DIR', os.path.dirname(os.path.abspath(__file__)))

    # Instagram Configuration
    INSTAGRAM_USERNAME = os.getenv('INSTAGRAM_USERNAME')
    INSTAGRAM_PASSWORD = os.getenv('INSTAGRAM_PASSWORD')
    
    # Market Data Configuration
    INDICES = {
        '^GSPC': 'S&P 500',
        '^NDX': 'NASDAQ-100'
    }
    
    # Schedule Configuration
    MACRO_ANALYSIS_DAY = 18  # Day of month for macro analysis
    TECHNICAL_ANALYSIS_DAY = 6  # Sunday (0 = Monday, 6 = Sunday)
    MOTIVATION_POST_TIMES = ["09:00", "15:00", "19:00"]  # Times for motivation posts