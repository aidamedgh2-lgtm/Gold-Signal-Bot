"""End-to-end one-chart Groq second-pass smoke test.

Exercises assess_candidate_second_pass -> assess_candidate -> Groq vision request
-> validate_visual_result. It does not execute or score a trade.
"""
import os
from datetime import datetime, timedelta, timezone

from services.second_pass_review import assess_candidate_second_pass


def sample_candidate():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    prices = [
        (2000.0, 2002.0, 1998.0, 2000.5),
        (2000.5, 2003.0, 1999.5, 2002.0),
        (2002.0, 2004.0, 2000.0, 2001.0),
        (2001.0, 2003.0, 1999.0, 2000.0),
        (2000.0, 2002.0, 1998.5, 2001.0),
        (2001.0, 2003.0, 1999.0, 2002.0),
        (2002.0, 2010.0, 2001.5, 2009.0),
        (2009.0, 2020.0, 2008.0, 2018.0),
        (2018.0, 2024.0, 2016.0, 2022.0),
        (2022.0, 2023.0, 2012.0, 2014.0),
        (2014.0, 2016.0, 2005.0, 2007.0),
        (2007.0, 2009.0, 2000.0, 2002.0),
        (2002.0, 2004.0, 1999.0, 2000.5),
    ]
    bars = []
    for index, (open_price, high, low, close) in enumerate(prices):
        bars.append({
            "time": (start + timedelta(hours=index)).isoformat(),
            "open": open_price, "high": high, "low": low, "close": close,
        })
    zone = {
        "created": bars[5]["time"],
        "origin_start": bars[3]["time"],
        "origin_end": bars[5]["time"],
        "low": 1998.0, "high": 2004.0,
        "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        "detector_provider": "gemini",
        "detector_model": "gemini-3.5-flash-lite",
    }
    return bars, zone


def main():
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("GROQ_API_KEY secret is missing or empty")
    model = os.environ.get("GROQ_VISION_MODEL", "qwen/qwen3.8-27b").strip()
    bars, zone = sample_candidate()
    # Closed M15 bars exercise the added lower-timeframe approach panel.
    m15_bars = [
        {"time": "2026-01-01 06:00:00", "open": 2009.0, "high": 2012.0, "low": 2008.0, "close": 2011.0},
        {"time": "2026-01-01 06:15:00", "open": 2011.0, "high": 2014.0, "low": 2009.0, "close": 2012.0},
        {"time": "2026-01-01 06:30:00", "open": 2008.0, "high": 2005.0, "low": 2001.0, "close": 2003.0},
    ]
    result = assess_candidate_second_pass(
        bars, zone, groq_api_key=api_key, m15_bars=m15_bars,
    )
    if not result.get("review_independent") or result.get("vision_provider") != "groq":
        raise SystemExit("Groq second-pass review unavailable: " + str(result.get("error", "unknown")))
    required = {
        "departure", "approach", "zone_readability", "zone_boundary_agreement",
        "criteria", "criterion_evidence", "criterion_unknown_reason",
        "confidence", "evidence", "unknown_reason",
    }
    if not required.issubset(result):
        raise SystemExit("Validated Groq result is missing required fields")
    if result.get("vision_model") != model:
        raise SystemExit("Unexpected Groq model returned: " + str(result.get("vision_model")))
    print("GROQ_FULL_REVIEW_SMOKE=PASS")
    print("path=assess_candidate_second_pass->validate_visual_result")
    print("provider=groq")
    print("model=" + str(result.get("vision_model")))
    print("confidence=" + str(result.get("confidence")))
    print("criteria_known=" + str(sum(value is not None for value in result["criteria"].values())) + "/6")
    estimated_tokens = result.get("vision_input_tokens_estimate")
    if estimated_tokens is None or int(estimated_tokens) >= 4000:
        raise SystemExit("Groq text+image estimate must be available and strictly below 4000 tokens")
    print("m15_approach_panel=PASS")
    print("estimated_input_tokens=" + str(estimated_tokens))
    print("provider_reported_input_tokens=" + str(result.get("vision_input_tokens", "not_returned")))


if __name__ == "__main__":
    main()
