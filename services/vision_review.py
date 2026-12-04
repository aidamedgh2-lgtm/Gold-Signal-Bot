"""Chart rendering and PDF-grounded OpenAI vision review.

The strategy reference is loaded from the repository on every process start and
included in each vision request. The model supplies visual observations only.
"""
import io
import os
from pathlib import Path
from services.vision_provider import generate_json_with_fallback

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


MODEL = os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
REFERENCE_PATH = Path(__file__).resolve().parents[1] / "STRATEGY_REFERENCE.md"

DEPARTURE_LABELS = {"sideways", "diagonal", "sharp", "uncertain"}
APPROACH_LABELS = {"fast", "diagonal", "sideways", "uncertain"}
READABILITY_LABELS = {"clear", "unclear"}


def load_strategy_reference():
    """Load the committed, PDF-derived reference; fail closed if it is absent."""
    if not REFERENCE_PATH.is_file():
        raise RuntimeError(f"PDF strategy reference is missing: {REFERENCE_PATH}")
    reference = REFERENCE_PATH.read_text(encoding="utf-8").strip()
    if len(reference) < 1000:
        raise RuntimeError("PDF strategy reference is unexpectedly short")
    return reference


def approach_window_start(origin_end_index, candle_count):
    """Start after the completed base; retained for callers/tests."""
    if candle_count <= 0:
        raise ValueError("chart requires at least one candle")
    return min(max(0, int(origin_end_index)), candle_count - 1)


def _zone_touch(bar, zone):
    return float(bar["low"]) <= float(zone["high"]) and float(bar["high"]) >= float(zone["low"])


def approach_path_window(bars, zone, origin_end_index):
    """Isolate the pre-touch return leg using OHLC; do not classify its shape."""
    if not bars or not 0 <= int(origin_end_index) < len(bars):
        raise ValueError("valid origin end index is required")
    departure_end = next(
        (i for i in range(int(origin_end_index) + 1, len(bars))
         if not _zone_touch(bars[i], zone)),
        None,
    )
    if departure_end is None:
        return int(origin_end_index), len(bars) - 1, "departure_not_complete"
    first_return = next(
        (i for i in range(departure_end + 1, len(bars))
         if _zone_touch(bars[i], zone)),
        None,
    )
    end = first_return if first_return is not None else len(bars) - 1
    before_touch_end = first_return if first_return is not None else len(bars)
    candidates = range(departure_end, max(departure_end + 1, before_touch_end))
    if zone.get("direction") == "DEMAND":
        anchor = max(candidates, key=lambda i: (float(bars[i]["high"]), i))
    elif zone.get("direction") == "SUPPLY":
        anchor = min(candidates, key=lambda i: (float(bars[i]["low"]), -i))
    else:
        raise ValueError("zone direction must be DEMAND or SUPPLY")
    return anchor, end, "first_return" if first_return is not None else "return_not_yet_reached"


def render_candidate_chart(bars, zone):
    """Render the complete origin plus a focused pre-touch return leg."""
    times = [bar["time"] for bar in bars]
    try:
        origin_start = times.index(zone.get("origin_start", zone["created"]))
        origin_end = times.index(zone.get("origin_end", zone.get("created")))
    except ValueError as exc:
        raise ValueError("complete zone origin range is not present in chart data") from exc
    if origin_start > origin_end:
        raise ValueError("zone origin range is reversed")

    approach_start, approach_end, approach_state = approach_path_window(bars, zone, origin_end)
    approach_count = approach_end - approach_start + 1
    # Give long return legs more horizontal pixels instead of compressing
    # corrective candles into an unreadable strip.
    figure_width = min(28, max(14, 0.22 * approach_count))
    fig, axes = plt.subplots(
        2, 1, figsize=(figure_width, 10), dpi=130,
        gridspec_kw={"height_ratios": [1, 2]},
    )
    origin_window_start = max(0, origin_start - 5)
    origin_window_end = min(len(bars), origin_end + 13)
    panels = [
        (axes[0], bars[origin_window_start:origin_window_end],
         "Origin and departure (complete multi-candle zone shaded)",
         origin_window_start, True),
        (axes[1], bars[approach_start:approach_end + 1],
         "Focused return leg: pre-touch extreme to first zone touch"
         if approach_state == "first_return"
         else "Focused return path from pre-touch extreme to latest closed candle",
         approach_start, False),
    ]
    for ax, subset, title, global_start, show_origin_rectangle in panels:
        if not subset:
            raise ValueError("insufficient candles for chart panel")
        for i, candle in enumerate(subset):
            up = candle["close"] >= candle["open"]
            body_low = min(candle["open"], candle["close"])
            body_height = max(abs(candle["close"] - candle["open"]), 1e-8)
            ax.vlines(i, candle["low"], candle["high"], linewidth=1)
            ax.add_patch(Rectangle(
                (i - 0.28, body_low), 0.56, body_height,
                fill=up, alpha=0.65, linewidth=0.8,
            ))
        if not show_origin_rectangle:
            closes = [float(candle["close"]) for candle in subset]
            ax.plot(
                range(len(subset)), closes, linewidth=1.15,
                marker=".", markersize=3, alpha=0.9,
            )
            # Explicitly mark the pre-touch extreme and first source-zone touch.
            ax.axvline(0, linestyle="--", linewidth=0.9, alpha=0.8)
            if approach_state == "first_return":
                ax.axvline(len(subset) - 1, linestyle=":", linewidth=1.1, alpha=0.9)
                ax.annotate(
                    "first source-zone touch",
                    xy=(len(subset) - 1, closes[-1]),
                    xytext=(-8, 12), textcoords="offset points",
                    ha="right", fontsize=8,
                )
            ax.annotate(
                "pre-touch extreme",
                xy=(0, closes[0]), xytext=(8, 12),
                textcoords="offset points", fontsize=8,
            )
        if show_origin_rectangle:
            local_start = origin_start - global_start
            local_end = origin_end - global_start
            ax.add_patch(Rectangle(
                (local_start - 0.5, zone["low"]),
                local_end - local_start + 1,
                zone["high"] - zone["low"],
                fill=True, alpha=0.18, linewidth=1.2,
            ))
        else:
            ax.axhspan(zone["low"], zone["high"], alpha=0.18)
        ax.set_title(title)
        ax.set_ylabel("XAU/USD")
        ax.set_xlabel("Candle index in source history")
        tick_step = max(1, len(subset) // 12)
        ticks = list(range(0, len(subset), tick_step))
        ax.set_xticks(ticks)
        ax.set_xticklabels([str(global_start + i) for i in ticks], fontsize=7)
        ax.grid(True, alpha=0.2)
        ax.set_xlim(-1, max(2, len(subset)))
    fig.suptitle(
        f'{zone["tf"]} {zone["direction"]} | candidate zone '
        f'{zone["low"]:.2f}-{zone["high"]:.2f}',
        fontsize=13,
    )
    fig.tight_layout()
    output = io.BytesIO()
    try:
        fig.savefig(output, format="png", bbox_inches="tight")
    finally:
        plt.close(fig)
    return output.getvalue()



def validate_visual_result(result):
    if not isinstance(result, dict):
        raise ValueError("vision result must be a JSON object")
    if result.get("departure") not in DEPARTURE_LABELS:
        raise ValueError("invalid departure classification")
    if result.get("approach") not in APPROACH_LABELS:
        raise ValueError("invalid approach classification")
    if result.get("zone_readability") not in READABILITY_LABELS:
        raise ValueError("invalid zone readability classification")
    confidence = result.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ValueError("confidence must be numeric")
    if not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")
    if not isinstance(result.get("evidence"), str):
        raise ValueError("evidence must be text")
    if not isinstance(result.get("unknown_reason"), str):
        raise ValueError("unknown_reason must be text")
    return {
        "departure": result["departure"],
        "approach": result["approach"],
        "zone_readability": result["zone_readability"],
        "confidence": float(confidence),
        "evidence": result["evidence"][:500],
        "unknown_reason": result["unknown_reason"][:300],
    }


def review_chart_with_vision(image_bytes, api_key=None, model=MODEL, zone=None,
                             openrouter_api_key=None, openrouter_model=None):
    if not isinstance(zone, dict) or zone.get("departure") not in DEPARTURE_LABELS:
        raise ValueError("A validated candidate zone is required for visual review")
    reference = load_strategy_reference()
    instructions = (
        "You are a visual auditor for the user's original Supply & Demand method. "
        "The following PDF-derived reference is the governing rulebook. Follow it "
        "literally; do not import other trading methods.\\n\\n"
        + reference
        + "\\n\\nTASK: inspect the attached XAU/USD chart. The upper panel shows "
        "the complete candidate zone origin and departure. The lower panel is a "
        "focused return-leg view: when price has returned, it starts at the last "
        "pre-touch extreme and ends at the first touch of the source zone; when no "
        "return has occurred, it shows the path from the pre-touch extreme to the "
        "latest closed candle. It is intentionally magnified so the return shape "
        "is not compressed by unrelated candles. Classify only what is visible. "
        "departure: sideways, diagonal, "
        "sharp, uncertain. approach: fast, diagonal, sideways, uncertain. "
        "zone_readability: clear only if the candidate zone boundaries are visually "
        "supported by the chart; otherwise unclear. The shaded rectangle is the "
        "detector's proposed COMPLETE origin/base zone, defined by origin_start "
        "through origin_end and its low/high price boundaries. It may span multiple "
        "adjacent base candles. Review the entire rectangle as one zone; do not "
        "reduce it to the final pre-impulse candle, a single candle wick range, or "
        "a candle body. Do not expand or redraw its boundaries. Assess whether the "
        "complete shaded multi-candle base is visually supported and whether the "
        "departure begins from that base. Reject it as unclear if ambiguous. "
        "Sharp means steep/near-vertical visual shape, "
        "not merely high ATR or a large candle. Fast approach earns the PDF's "
        "one point only when the return path visibly resembles the 7-or-8 shape "
        "shown on pages 139-141 and is rocket-like/impulsive into the zone; do not "
        "award it merely for one large candle or ATR. If the full return path is "
        "not visible, use uncertain. The big-picture section describes a 100 "
        "instrument-point one-candle reaction on touch as supporting context; "
        "mention it in evidence only if visible, never turn it into a seventh "
        "score or assume its price conversion. If the chart does not show enough "
        "context, use uncertain/unclear and explain why. Confidence is model confidence only, "
        "not strategy points. Do not output score, direction, entry, stop, target, "
        "pending order, or trading advice. "
        "A strong but slanted directional move is diagonal, not sideways. "
        "Choppy/oscillating/non-directional movement is sideways and must be rejected. "
        "A diagonal parent-timeframe candidate is provisional and can be confirmed "
        "only by a sharp same-direction impulse in the same price area on a lower "
        "timeframe. Independently verify the detector's departure classification: "
        + str(zone.get("departure", "unknown")) + "."
    )
    schema = {
        "type": "object",
        "properties": {
            "departure": {"type": "string", "enum": sorted(DEPARTURE_LABELS)},
            "approach": {"type": "string", "enum": sorted(APPROACH_LABELS)},
            "zone_readability": {"type": "string", "enum": sorted(READABILITY_LABELS)},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "evidence": {"type": "string"},
            "unknown_reason": {"type": "string"},
        },
        "required": [
            "departure", "approach", "zone_readability",
            "confidence", "evidence", "unknown_reason",
        ],
        "additionalProperties": False,
    }
    payload = generate_json_with_fallback(
        instructions, image_bytes, schema,
        gemini_api_key=api_key, gemini_model=model,
        openrouter_api_key=openrouter_api_key, openrouter_model=openrouter_model,
        timeout=45,
    )
    result = validate_visual_result(payload)
    result["vision_provider"] = payload.get("_vision_provider", "unknown")
    result["vision_model"] = payload.get("_vision_model", model)
    if payload.get("_fallback_reason"):
        result["fallback_reason"] = payload["_fallback_reason"]
    return result


def assess_candidate(bars, zone, api_key=None, model=MODEL,
                     openrouter_api_key=None, openrouter_model=None):
    return review_chart_with_vision(
        render_candidate_chart(bars, zone), api_key, model, zone=zone,
        openrouter_api_key=openrouter_api_key, openrouter_model=openrouter_model,
    )
