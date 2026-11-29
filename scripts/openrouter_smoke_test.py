"""Single-request OpenRouter image-vision connectivity test.

This checks API authentication, image upload, and a basic visual response only.
It does not evaluate or modify the trading strategy.
"""
import math
import os
from datetime import datetime, timedelta, timezone

from services.chart_detector import render_market_chart
from services.vision_provider import generate_json_with_fallback


def sample_bars():
    bars = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    price = 2000.0
    for index in range(24):
        open_price = price
        close_price = open_price + (0.8 if index % 2 == 0 else -0.55)
        high = max(open_price, close_price) + 0.35
        low = min(open_price, close_price) - 0.30
        bars.append({
            "time": (start + timedelta(hours=index)).isoformat(),
            "open": open_price,
            "high": high,
            "low": low,
            "close": close_price,
        })
        price = close_price
    return bars


def main():
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("OPENROUTER_API_KEY secret is missing or empty")

    model = os.environ.get(
        "OPENROUTER_VISION_MODEL",
        "nvidia/nemotron-3.5-super-vl:free",
    )
    image_bytes, _calibration = render_market_chart(sample_bars(), "SMOKE")
    schema = {
        "type": "object",
        "properties": {
            "image_is_candlestick_chart": {"type": "boolean"},
            "visible_candles_estimate": {"type": "integer", "minimum": 1},
        },
        "required": ["image_is_candlestick_chart", "visible_candles_estimate"],
        "additionalProperties": False,
    }
    prompt = (
        "Inspect the attached image. It is a chart image. Determine whether it "
        "visibly contains candlesticks. Return only a JSON object with "
        "image_is_candlestick_chart (boolean) and visible_candles_estimate "
        "(positive integer, approximate count). Do not provide trading analysis."
    )
    result = generate_json_with_fallback(
        prompt,
        image_bytes,
        schema,
        openrouter_api_key=api_key,
        openrouter_model=model,
        timeout=90,
    )
    if result.get("_vision_provider") != "openrouter":
        raise SystemExit("Unexpected provider used; expected OpenRouter")
    if result.get("image_is_candlestick_chart") is not True:
        raise SystemExit("OpenRouter responded, but did not confirm the candlestick image")
    count = result.get("visible_candles_estimate")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise SystemExit("OpenRouter returned an invalid candle-count estimate")

    print("OPENROUTER_SMOKE_TEST=PASS")
    print("provider=openrouter")
    print("model=" + model)
    print("image_input=accepted")
    print("candlestick_chart_detected=true")
    print("visible_candles_estimate=" + str(count))


if __name__ == "__main__":
    main()
