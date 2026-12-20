# main.py
import argparse
import csv
import asyncio
import logging
from datetime import datetime
import os
import re
import sys
import subprocess
import random
from config import Settings
from observability import init_tracing, flush_tracing, trace_span
from market_analysis import MarketAnalysis
from chart_analyzer import ChartAnalyzer
from macro_analyzer import MacroAnalyzer
from telegram_bot import TelegramBot
from instagram_service import InstagramService
from characters_and_prompts import *

# Set up logging (write UTF-8 to run_history.log and keep console/Docker logs)
os.makedirs(Settings.OUTPUT_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(
            os.path.join(Settings.OUTPUT_DIR, 'run_history.log'),
            mode='a',
            encoding='utf-8',
        ),
        logging.StreamHandler(),
    ],
)
# Prevent httpx from logging full Telegram bot API URLs (which contain the token).
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

def update_requirements():
    """Update all packages from requirements.txt on the 1st of each month."""
    if os.getenv("DISABLE_AUTO_UPDATE", "").lower() in ("1", "true", "yes"):
        logger.info("Skipping runtime pip update (DISABLE_AUTO_UPDATE is enabled).")
        return

    if datetime.now().day == 1:
        print("Updating libraries from requirements.txt...")
        try:
            req_path = os.path.join(os.path.dirname(__file__), 'requirements.txt')
            subprocess.run(["pip", "install", "--upgrade", "-r", req_path], check=True)
            print("Libraries updated successfully.")
        except subprocess.CalledProcessError as e:
            print(f"Failed to update libraries: {e}")


def check_environment(require_env: bool = True) -> int:
    """Validate runtime imports and environment configuration without side effects."""
    required_vars = [
        "TELEGRAM_BOT_TOKEN",
        "CHANNEL_ID_PRIVATE",
        "ANTHROPIC_API_KEY",
    ]
    optional_vars = [
        "TELEGRAM_CHAT_ID",
        "CHANNEL_ID_PUBLIC",
        "REPLICATE_API_TOKEN",
        "INSTAGRAM_USERNAME",
        "INSTAGRAM_PASSWORD",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
    ]

    missing_required = [name for name in required_vars if not getattr(Settings, name, None)]
    missing_optional = [name for name in optional_vars if not getattr(Settings, name, None)]

    logger.info("Runtime imports OK (TZ=%s)", os.getenv("TZ", "system default"))
    if missing_optional:
        logger.info("Optional env vars not set: %s", ", ".join(missing_optional))

    if missing_required:
        msg = f"Missing required env vars: {', '.join(missing_required)}"
        if require_env:
            logger.error(msg)
            return 1
        logger.warning(msg)
    else:
        logger.info("All required env vars are configured.")
    return 0

def save_analysis_to_csv(analysis, name):
    """Save structured analysis results to a CSV file."""
    os.makedirs(Settings.OUTPUT_DIR, exist_ok=True)
    csv_file = os.path.join(Settings.OUTPUT_DIR, "analysis_history.csv")
    is_new_or_empty = not os.path.isfile(csv_file) or os.path.getsize(csv_file) == 0

    try:
        # Write UTF-8 BOM only when creating a new/empty file so Excel reads Hebrew
        # without injecting a BOM prefix into subsequent appended rows.
        encoding = 'utf-8-sig' if is_new_or_empty else 'utf-8'
        with open(csv_file, mode='a', newline='', encoding=encoding) as f:
            writer = csv.writer(f)
            if is_new_or_empty:
                writer.writerow([
                    "Date", "Future Name", "Entry Price", "Target Price", 
                    "Stop Loss", "Trade Direction", "Analysis Summary"
                ])
            
            writer.writerow([
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                analysis.future_name,
                analysis.entry_price,
                analysis.target_price,
                analysis.stop_loss,
                analysis.trade_direction,
                analysis.analysis_summary.replace('\n', '\\n')
            ])
        logger.info(f"Analysis for {name} saved to {csv_file}")
    except Exception as e:
        logger.error(f"Failed to save analysis to CSV for {name}: {e}")

def _parse_price(value: str) -> float | None:
    """Extract a numeric price from a formatted string like '27,826.76'."""
    cleaned = re.sub(r"[^0-9.\-]", "", str(value or ""))
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def format_technical_telegram_message(analysis) -> str:
    """Compose the Telegram technical post from analysis_summary + structured trade levels."""
    direction_he = "לונג" if str(analysis.trade_direction).lower() == "long" else "שורט"
    lines = [
        analysis.analysis_summary.strip(),
        "",
        "השורה התחתונה:",
        f"כיוון מועדף: {direction_he}",
        f"כניסה: {analysis.entry_price}",
        f"יעד: {analysis.target_price}",
        f"סטופ (הגנה): {analysis.stop_loss}",
    ]
    entry = _parse_price(analysis.entry_price)
    target = _parse_price(analysis.target_price)
    stop = _parse_price(analysis.stop_loss)
    if entry is not None and target is not None and stop is not None:
        risk = abs(entry - stop)
        reward = abs(target - entry)
        if risk > 0 and reward > 0:
            lines.append(f"יחס סיכון/סיכוי: 1:{reward / risk:.1f}")
    lines.extend(["", "— דני כהן"])
    return "\n".join(lines)


async def run_macro_analysis(macro_analyzer, telegram):
    """Run monthly macro-economic analysis."""
    logger.info("Running monthly macro-economic analysis...")
    with trace_span(
        "generate-macro-report",
        input={"schedule": "monthly", "day": datetime.now().day},
        metadata={"schedule": "monthly"},
        tags=["feature:macro-analysis"],
    ) as root_span:
        macro_response = await macro_analyzer.get_macro_analysis(
            dani_financial_description,
            dani_perplexity_prompt_v2
        )
        if not macro_response:
            root_span.update(output={"status": "failed", "stage": "macro_analysis"})
            return

        formatted_report = macro_response.strip()

        with trace_span(
            "send-telegram-message",
            as_type="tool",
            input={"chars": len(formatted_report)},
        ) as tg_span:
            await telegram.send_text(formatted_report)
            tg_span.update(output={"sent": True})

        root_span.update(
            output={"status": "ok", "report_preview": formatted_report[:300]}
        )
        logger.info("Monthly macro analysis completed and sent")

async def run_technical_analysis(market, chart_analyzer, telegram):
    """Run technical analysis for all indices."""
    logger.info("Running technical analysis...")
    for symbol, name in Settings.INDICES.items():
        with trace_span(
            "analyze-index-technical",
            input={"symbol": symbol, "index_name": name},
            metadata={"symbol": symbol, "index_name": name, "schedule": "weekly"},
            tags=["feature:technical-analysis"],
        ) as root_span:
            with trace_span(
                "fetch-market-data",
                as_type="tool",
                input={"symbol": symbol, "index_name": name},
            ) as fetch_span:
                data = market.fetch_data(symbol)
                if data is None:
                    fetch_span.update(output={"status": "failed"})
                    root_span.update(output={"status": "failed", "stage": "fetch_data"})
                    logger.error(f"Failed to fetch data for {name}")
                    continue
                last_price = float(data['Close'].iloc[-1])
                fetch_span.update(
                    output={"rows": len(data), "last_price": round(last_price, 2)}
                )

            with trace_span(
                "render-technical-chart",
                as_type="tool",
                input={"index_name": name, "rows": len(data)},
            ) as chart_span:
                long_term_channel, intermediate_channels = market.identify_channels(data)

                if long_term_channel is None and not intermediate_channels:
                    print("No significant trends detected")
                else:
                    if long_term_channel:
                        print("Long-term channel detected")
                    print(f"Number of intermediate channels detected: {len(intermediate_channels)}")

                if not market.plot_with_channels(data, name, long_term_channel, intermediate_channels):
                    chart_span.update(output={"status": "failed"})
                    root_span.update(output={"status": "failed", "stage": "plot_chart"})
                    logger.error(f"Failed to create chart for {name}")
                    continue

                image_path = f"{name}_analysis.png"
                chart_span.update(
                    output={
                        "image_path": image_path,
                        "has_long_term_channel": long_term_channel is not None,
                        "intermediate_channels": len(intermediate_channels),
                    }
                )

            prompt = dani_financial_balanced_prompt_v2 + f"\nAdded Knowledge:\nLast Price: {last_price:.2f}"
            print(f"\n--- Technical Analysis for {name} ---")

            analysis_structured = chart_analyzer.analyze_chart_structured(
                image_path,
                dani_financial_description,
                prompt
            )

            if analysis_structured:
                print(f"\n[Analysis Result]:\n{analysis_structured}")

                with trace_span(
                    "save-analysis-csv",
                    as_type="tool",
                    input={"index_name": name},
                ) as csv_span:
                    save_analysis_to_csv(analysis_structured, name)
                    csv_span.update(output={"saved": True})

                with trace_span(
                    "send-telegram-chart",
                    as_type="tool",
                    input={"image_path": image_path},
                ) as img_span:
                    await telegram.send_image(image_path)
                    img_span.update(output={"sent": True})

                telegram_report = format_technical_telegram_message(analysis_structured)
                with trace_span(
                    "send-telegram-report",
                    as_type="tool",
                    input={"chars": len(telegram_report)},
                ) as tg_span:
                    await telegram.send_text(telegram_report)
                    tg_span.update(output={"sent": True})

                root_span.update(
                    output={
                        "status": "ok",
                        "future_name": analysis_structured.future_name,
                        "trade_direction": analysis_structured.trade_direction,
                        "entry_price": analysis_structured.entry_price,
                        "target_price": analysis_structured.target_price,
                        "stop_loss": analysis_structured.stop_loss,
                    }
                )
                logger.info(f"Analysis for {name} completed and sent to Telegram")
            else:
                root_span.update(output={"status": "failed", "stage": "chart_analysis"})
                logger.error(f"Analysis for {name} failed")

async def run_motivation_post(instagram):
    """Generate and post motivational content."""
    logger.info("Generating motivation post...")
    theme = random.choice(instagram_themes)
    success = await instagram.generate_and_post_motivation(theme)
    if success:
        logger.info("Successfully posted motivation content")
    else:
        logger.error("Failed to post motivation content")

async def main():
    print("Starting main script...")
    # Enable Langfuse + OpenTelemetry tracing before instantiating Anthropic clients
    init_tracing()
    # Initialize services
    market = MarketAnalysis()
    chart_analyzer = ChartAnalyzer()
    macro_analyzer = MacroAnalyzer()
    telegram = TelegramBot()
    # instagram = InstagramService()
    current_time = datetime.now()
    
    # Monthly Macro Analysis (18th of month)
    if current_time.day == Settings.MACRO_ANALYSIS_DAY:
        await run_macro_analysis(macro_analyzer, telegram)
    
    # Weekly Technical Analysis (Sundays)
    if current_time.weekday() == Settings.TECHNICAL_ANALYSIS_DAY:
        await run_technical_analysis(market, chart_analyzer, telegram)
        
    # # Special occasion (manual override)
    # await run_technical_analysis(market, chart_analyzer, telegram)

    # # Daily Motivation Posts
    # current_time_str = current_time.strftime("%H:%M")
    # if current_time_str in Settings.MOTIVATION_POST_TIMES:
    #     await run_motivation_post(instagram)


def parse_args():
    """Parse CLI arguments for the bot entrypoint."""
    parser = argparse.ArgumentParser(description="Dani Cohen Financial Bot")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify imports and required environment variables, then exit.",
    )
    parser.add_argument(
        "--check-imports",
        action="store_true",
        help="Verify imports only (without failing on missing .env), then exit.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.check_imports:
        sys.exit(check_environment(require_env=False))
    if args.check:
        sys.exit(check_environment(require_env=True))

    # Run updates every 1st of month (unless disabled via DISABLE_AUTO_UPDATE)
    update_requirements()
    try:
        asyncio.run(main())
    except Exception as e:
        logger.error(f"Main execution failed: {e}")
        raise
    finally:
        flush_tracing()