# macro_analyzer.py
import logging
from date_filter import filter_search_results, log_filtering_report, extract_filtered_text
from llm_client import (
    DEFAULT_TEXT_MAX_TOKENS,
    DEFAULT_WEB_SEARCH_MAX_TOKENS,
    THINKING_DISABLED,
    generate_text,
    generate_with_web_search,
)
from observability import trace_span

logger = logging.getLogger(__name__)


class MacroAnalyzer:
    def __init__(self):
        pass

    async def get_macro_analysis(self, system_prompt, user_prompt):
        """Get macro economic analysis using Claude web search with date filtering."""
        with trace_span(
            "fetch-macro-analysis",
            input={"prompt_preview": user_prompt[:300]},
            metadata={"provider": "anthropic", "tier": "balanced"},
        ) as span:
            try:
                response = generate_with_web_search(
                    tier="balanced",
                    system=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=DEFAULT_WEB_SEARCH_MAX_TOKENS,
                    max_uses=5,
                    thinking=None,
                    context="fetch_macro_analysis",
                    span=span,
                )

                # Filter search results by date (keep only results from last month)
                valid_urls, stats, all_results = filter_search_results(response)

                # Log filtering report
                log_filtering_report(stats, all_results)

                # Extract text with citation validation
                text_content = extract_filtered_text(response, valid_urls)

                if not text_content:
                    span.update(output={"status": "empty_after_filter", "stats": stats})
                    logger.warning("No recent content found after filtering")
                    return None

                span.update(
                    output={"chars": len(text_content), "valid_urls": len(valid_urls)},
                    metadata={"date_filter_stats": stats},
                )
                logger.info("Successfully got macro analysis from Claude web search")
                return text_content
            except Exception as e:
                span.update(output={"error": str(e)})
                logger.error(f"Error in macro analysis: {e}")
                return None

    def fix_hebrew_text(self, text: str, character_description: str) -> str:
        """Fix Hebrew text formatting using Claude (thinking disabled for formatting)."""
        with trace_span(
            "format-hebrew-report",
            input={"chars": len(text)},
            metadata={"provider": "anthropic", "tier": "fast"},
        ) as span:
            try:
                formatted = generate_text(
                    tier="fast",
                    system=character_description,
                    messages=[{"role": "user", "content": self._create_hebrew_prompt(text)}],
                    max_tokens=DEFAULT_TEXT_MAX_TOKENS,
                    thinking=THINKING_DISABLED,
                    context="fix_hebrew_text",
                    span=span,
                )
                span.update(output={"chars": len(formatted)})
                logger.info("Successfully formatted Hebrew text")
                return formatted
            except Exception as e:
                span.update(output={"error": str(e)})
                logger.error(f"Error fixing Hebrew text: {e}")
                return None

    @staticmethod
    def _create_hebrew_prompt(text: str) -> str:
        """Create a prompt for fixing Hebrew text formatting."""
        return f"""
        מצורף פוסט שלך עם שגיאות בעברית, ערוך אותו שיהיה מוכן לחלוטין ללא כותרות מוזרות באופן אותנטי ומקצועי,
        .אין צורך להציג את עצמך מחדש, אך משפט פתיחה השואל לשלומם של האנשים הטובים בקבוצה שלך בקשר לנושא יהיה נחמד,
        נסה לשלב משל או מוסר השכל קצר בהקשר החודשי בסוף הפוסט.
        :

        {text}
        
        FORMAT RULES (MANDATORY):
        - Be precise and concise.
        - American stocks should be written in english
        - Start with one personal opening line
        - Present exactly 5 key points
        - NO line numbering, bullet points, or hashtags.
        - Numbers and symbols (%, $) are allowed only as part of the text content.
        - Separate points with exactly one blank line
        - Each point: up to 4 lines maximum
        - Write naturally in first person
        - NO structural formatting symbols (like bolding or headers).
        - NO self-introduction
        """
