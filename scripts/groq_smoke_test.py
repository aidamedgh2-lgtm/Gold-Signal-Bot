"""Single-request Groq image-vision connectivity test.

Checks Groq authentication, image upload, JSON response, and the configured
input-token guard. It does not evaluate or modify the trading strategy.
"""
import os
from datetime import datetime, timedelta, timezone

from services.chart_detector import render_market_chart
from services.groq_http import DEFAULT_MODEL, generate_json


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
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GROQ_API_KEY secret is missing or empty")

    model = os.environ.get("GROQ_VISION_MODEL", DEFAULT_MODEL).strip()
    image_bytes, _calibration = render_market_chart(sample_bars(), "GROQ SMOKE")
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
        "Inspect the attached image. Determine whether it visibly contains "
        "candlesticks. Return only a JSON object with image_is_candlestick_chart "
        "(boolean) and visible_candles_estimate (positive integer, approximate "
        "count). Do not provide trading analysis."
    )
    result = generate_json(
        prompt,
        image_bytes,
        schema,
        api_key=api_key,
        model=model,
        timeout=90,
    )
    if result.get("_vision_provider") != "groq":
        raise SystemExit("Unexpected provider used; expected Groq")
    if result.get("image_is_candlestick_chart") is not True:
        raise SystemExit("Groq responded, but did not confirm the candlestick image")
    count = result.get("visible_candles_estimate")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise SystemExit("Groq returned an invalid candle-count estimate")

    print("GROQ_SMOKE_TEST=PASS")
    print("provider=groq")
    print("model=" + str(result.get("_vision_model", model)))
    print("image_input=accepted")
    print("candlestick_chart_detected=true")
    print("visible_candles_estimate=" + str(count))
    print("estimated_input_tokens=" + str(result.get("_estimated_input_tokens")))
    actual = result.get("_usage_prompt_tokens")
    print("provider_reported_input_tokens=" + (str(actual) if actual is not None else "not_returned"))


if __name__ == "__main__":
    main()
