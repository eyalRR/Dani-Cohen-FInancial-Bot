# chart_analyzer.py
import base64
import io
import logging
from typing import Literal
from PIL import Image
from pydantic import BaseModel
from llm_client import (
    DEFAULT_STRUCTURED_MAX_TOKENS,
    generate_structured,
    generate_text,
)
from observability import trace_span

logger = logging.getLogger(__name__)


class ChartAnalysis(BaseModel):
    """Structured output model for technical chart analysis."""
    future_name: Literal["S&P 500", "NASDAQ-100"]
    entry_price: str
    target_price: str
    stop_loss: str
    trade_direction: Literal["long", "short"]
    analysis_summary: str


class ChartAnalyzer:
    def __init__(self):
        pass

    def analyze_chart(self, image_path, character_description, prompt):
        """Analyze chart using Claude Vision."""
        try:
            base64_image = self._encode_image(image_path)
            if not base64_image:
                return None

            return generate_text(
                tier="balanced",
                system=character_description,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": base64_image
                                }
                            },
                            {
                                "type": "text",
                                "text": prompt
                            }
                        ]
                    }
                ],
                max_tokens=DEFAULT_STRUCTURED_MAX_TOKENS,
                thinking=None,
                context="analyze_chart",
            )
        except Exception as e:
            logger.error(f"Error in chart analysis: {e}")
            return None

    def analyze_chart_structured(self, image_path, character_description, prompt) -> ChartAnalysis | None:
        """Analyze chart and return a structured ChartAnalysis object using Pydantic output parsing."""
        with trace_span(
            "analyze-chart-structured",
            input={"image_path": image_path},
            metadata={"provider": "anthropic", "tier": "balanced"},
        ) as span:
            try:
                base64_image = self._encode_image(image_path)
                if not base64_image:
                    span.update(output={"error": "encode_image_failed"})
                    return None

                parsed = generate_structured(
                    tier="balanced",
                    system=character_description,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": "image/jpeg",
                                        "data": base64_image
                                    }
                                },
                                {
                                    "type": "text",
                                    "text": prompt
                                }
                            ]
                        }
                    ],
                    output_format=ChartAnalysis,
                    max_tokens=DEFAULT_STRUCTURED_MAX_TOKENS,
                    thinking=None,
                    context="analyze_chart_structured",
                    span=span,
                )
                span.update(output=parsed.model_dump())
                return parsed
            except Exception as e:
                span.update(output={"error": str(e)})
                logger.error(f"Error in structured chart analysis: {e}")
                return None

    def _encode_image(self, image_path):
        """Encode image to base64."""
        try:
            with Image.open(image_path) as img:
                # Convert to JPEG if it's not already
                if img.format != 'JPEG':
                    rgb_im = img.convert('RGB')
                    jpeg_buffer = io.BytesIO()
                    rgb_im.save(jpeg_buffer, format="JPEG")
                    img_str = base64.b64encode(jpeg_buffer.getvalue()).decode('utf-8')
                else:
                    with open(image_path, "rb") as image_file:
                        img_str = base64.b64encode(image_file.read()).decode('utf-8')
            return img_str
        except Exception as e:
            logger.error(f"Error encoding image: {e}")
            return None