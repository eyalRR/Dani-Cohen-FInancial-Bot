# macro_analyzer.py
from anthropic import Anthropic
from config import Settings
import logging
from date_filter import filter_search_results, log_filtering_report, extract_filtered_text

logger = logging.getLogger(__name__)

class MacroAnalyzer:
    def __init__(self):
        self.anthropic = Anthropic(api_key=Settings.ANTHROPIC_API_KEY)

    async def get_macro_analysis(self, system_prompt, user_prompt):
        """Get macro economic analysis using Claude web search with date filtering."""
        try:
            response = self.anthropic.messages.create(
                model=Settings.get_anthropic_model("balanced"),
                max_tokens=4096,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]
            )
            
            # Filter search results by date (keep only results from last month)
            valid_urls, stats, all_results = filter_search_results(response)
            
            # Log filtering report
            log_filtering_report(stats, all_results)
            
            # Extract text with citation validation
            text_content = extract_filtered_text(response, valid_urls)
            
            if not text_content:
                logger.warning("No recent content found after filtering")
                return None
            
            logger.info("Successfully got macro analysis from Claude web search")
            return text_content
        except Exception as e:
            logger.error(f"Error in macro analysis: {e}")
            return None

    def fix_hebrew_text(self, text: str, character_description: str) -> str:
        """Fix Hebrew text formatting using Claude."""
        try:
            message = self.anthropic.messages.create(
                model=Settings.get_anthropic_model("fast"),
                max_tokens=4096,
                system=character_description,
                messages=[{"role": "user", "content": self._create_hebrew_prompt(text)}]
            )
            
            logger.info("Successfully formatted Hebrew text")
            return message.content[0].text.strip()
        except Exception as e:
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
