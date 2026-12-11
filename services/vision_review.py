"""Chart rendering and PDF-grounded OpenAI vision review.

The strategy reference is loaded from the repository on every process start and
included in each vision request. The model supplies visual observations only.
"""
import io
import json
import logging
import math
import os
from pathlib import Path
from PIL import Image
from services.vision_provider import generate_json_with_fallback
from services.groq_http import generate_json as generate_groq_json
from services.pdf_visual_reference import compose_pdf_reference

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


logger = logging.getLogger(__name__)

MODEL = os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
REFERENCE_PATH = Path(__file__).resolve().parents[1] / "STRATEGY_REFERENCE.md"

DEPARTURE_LABELS = {"sideways", "diagonal", "sharp", "uncertain"}
APPROACH_LABELS = {"fast", "diagonal", "sideways", "uncertain"}
READABILITY_LABELS = {"clear", "unclear"}
BOUNDARY_AGREEMENT_LABELS = {"agree", "disagree", "uncertain"}


GROQ_SECOND_PASS_PROMPT = """Review this XAU/USD chart independently. Upper panel: complete zone origin/departure. Middle panel: higher-timeframe return context. Third panel, when present: M15 departure-to-first-return chronology; use it to resolve rapid returns hidden inside a higher-timeframe candle. Judge chart evidence, not the detector.

ZONE: Check the full multi-candle base and both price edges. zone_boundary_agreement=agree only if the complete rectangle is supported; disagree if misplaced/truncated; otherwise uncertain. zone_readability=clear only if edges and price axis are legible.

DEPARTURE (criterion 1): sideways/choppy=0; gradual diagonal=1; steep/near-vertical sharp=2. Labels: sideways, diagonal, sharp, uncertain. Judge visual shape, not ATR or candle size.

RISK/REWARD (criterion 2): reward from entry to previously reached opposing zone vs risk to stop beyond origin. >=3:1=2; 2:1=1; 1:1=0; below 1:2 disqualifies. If entry/stop/actual target is not visible, null.

MULTI-TIMEFRAME (criterion 3): aligned same-area/same-direction zones on 3+ ordered timeframes=2; 2=1; 1=0. If charts are absent, null.

VISITS (criterion 4): first visit=2; second=1; third+=0. Count returns, not formation candles. If history is insufficient, null.

DURATION: Always null in AI output. Only code may score from actual closed D1+H4 OHLC together; never infer from W1/MN1/H1/M15 or a single timeframe.

APPROACH (criterion 6): completed return only. Fast/direct/impulsive=1; diagonal or sideways/choppy=0. If no completed touch or path unclear, null. Labels: fast, diagonal, sideways, uncertain.

UNKNOWN: null when required evidence is absent, cropped, ambiguous, conflicting, or unreadable. Never infer unseen timeframes, targets, visits, or duration. Never replace unknown with zero. Explain unknowns briefly.

OUTPUT: Return only JSON with departure, approach, zone_readability, zone_boundary_agreement, criteria, criterion_evidence, criterion_unknown_reason, confidence, evidence, unknown_reason. The four classification fields MUST be plain strings. Never wrap a classification in an object: departure in ["sideways", "diagonal", "sharp", "uncertain"]; approach in ["fast", "diagonal", "sideways", "uncertain"]; zone_readability in ["clear", "unclear"]; zone_boundary_agreement in ["agree", "disagree", "uncertain"]. criteria MUST contain exactly departure,risk_reward,multi_timeframe,visits,duration,approach; values are integers within the ranges above or null, never numeric strings. criterion_evidence and criterion_unknown_reason MUST each be objects; values may be string/null when unavailable. Duration is always null here; replay code calculates it from D1+H4 OHLC. Other points need criterion-specific evidence. confidence is optional descriptive metadata; if supplied, it MUST be a JSON number from 0 to 1 (not a percentage string). Never invent it. evidence and unknown_reason MUST be strings. No prices, invented levels, score, or trade advice. Detector departure: {detector_departure}."""


def build_groq_second_pass_prompt(zone):
    """Compact six-criterion-only prompt for Groq's independent review."""
    return GROQ_SECOND_PASS_PROMPT.format(
        detector_departure=str(zone.get("departure", "unknown"))
    )


def prepare_groq_review_image(image_bytes, max_width=1088, max_height=816):
    """Downscale the candidate chart only; omit the extra PDF example collage."""
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise ValueError("candidate chart image bytes are required")
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGB")
    scale = min(max_width / image.width, max_height / image.height, 1.0)
    if scale < 1.0:
        image = image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
        )
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True, compress_level=9)
    return output.getvalue()



def load_strategy_reference():
    """Load the committed, PDF-derived reference; fail closed if it is absent."""
    if not REFERENCE_PATH.is_file():
        raise RuntimeError(f"PDF strategy reference is missing: {REFERENCE_PATH}")
    reference = REFERENCE_PATH.read_text(encoding="utf-8").strip()
    if len(reference) < 1000:
        raise RuntimeError("PDF strategy reference is unexpectedly short")
    return reference


def load_visual_example_reference():
    """Return source-labelled PDF example descriptions for visual calibration."""
    root = Path(__file__).resolve().parents[1] / "golden_cases"
    manifest_path = root / "manifest.json"
    annotations_path = root / "visual_annotations.json"
    if not manifest_path.is_file() or not annotations_path.is_file():
        raise RuntimeError("PDF-labelled visual examples are missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    cases = [{
        key: item[key] for key in (
            "case_id", "criterion", "source_pages", "visual_reference",
            "expected_class", "expected_points", "expected_matching_frame_count",
            "expected_behavior", "label_status", "unresolved",
        ) if key in item
    } for item in manifest.get("cases", [])]
    labels = [{
        key: item[key] for key in (
            "case_id", "source_page", "role", "timeframe_label",
            "expected_class", "expected_points", "status", "evidence",
        ) if key in item
    } for item in annotations.get("annotations", [])]
    return json.dumps({"source_cases": cases, "visual_labels": labels},
                      ensure_ascii=False, separators=(",", ":"))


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


def m15_approach_path_window(m15_bars, zone):
    """Resolve departure and first return on closed M15 candles after base close."""
    from strategy_fidelity import timeframe_candle_close
    origin_end = zone.get("origin_end") or zone.get("origin_start")
    origin_close = zone.get("origin_end_close") or timeframe_candle_close(
        origin_end, str(zone.get("tf", "M15"))
    )
    eligible = [bar for bar in m15_bars if str(bar.get("time", "")) >= str(origin_close)]
    if not eligible:
        return [], None, None, "m15_history_unavailable"
    departure = next((i for i, bar in enumerate(eligible) if not _zone_touch(bar, zone)), None)
    if departure is None:
        return eligible, None, None, "departure_not_complete"
    first_return = next((i for i in range(departure + 1, len(eligible))
                         if _zone_touch(eligible[i], zone)), None)
    return eligible, departure, first_return, (
        "first_return" if first_return is not None else "return_not_yet_reached"
    )


def render_candidate_chart(bars, zone, groq_optimized=False, m15_bars=None):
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
    # Keep nearby context while marking the exact extreme-to-first-touch segment.
    panel_start = max(origin_end, approach_start - 3)
    panel_end = min(len(bars) - 1, approach_end + 3)
    approach_count = panel_end - panel_start + 1
    # Give long return legs more horizontal pixels instead of compressing
    # corrective candles into an unreadable strip.
    figure_width = (
        min(18, max(12, 0.14 * approach_count)) if groq_optimized
        else min(28, max(14, 0.22 * approach_count))
    )
    has_m15 = bool(m15_bars)
    fig, axes = plt.subplots(
        3 if has_m15 else 2, 1,
        figsize=(figure_width, 14 if groq_optimized else 12),
        dpi=140 if groq_optimized else 130,
        gridspec_kw={"height_ratios": [1, 2, 1.5] if has_m15 else [1, 2]},
    )
    origin_window_start = max(0, origin_start - 5)
    origin_window_end = min(len(bars), origin_end + 13)
    panels = [
        (axes[0], bars[origin_window_start:origin_window_end],
         "Origin and departure (complete multi-candle zone shaded)",
         origin_window_start, True),
        (axes[1], bars[panel_start:panel_end + 1],
         "Return path: dashed = pre-touch extreme; dotted = first zone touch"
         if approach_state == "first_return"
         else "Return not completed: approach criterion cannot yet be scored",
         panel_start, False),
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
            # Mark the exact judged segment and retain nearby candles as context.
            extreme_x = approach_start - global_start
            ax.axvline(extreme_x, linestyle="--", linewidth=1.0, alpha=0.9)
            ax.annotate(
                "pre-touch extreme",
                xy=(extreme_x, closes[extreme_x]), xytext=(8, 12),
                textcoords="offset points", fontsize=8,
            )
            if approach_state == "first_return":
                touch_x = approach_end - global_start
                ax.axvline(touch_x, linestyle=":", linewidth=1.1, alpha=0.9)
                ax.annotate(
                    "first source-zone touch",
                    xy=(touch_x, closes[touch_x]),
                    xytext=(-8, 12), textcoords="offset points",
                    ha="right", fontsize=8,
                )
            else:
                ax.text(
                    0.02, 0.96, "NO COMPLETED RETURN — DO NOT SCORE",
                    transform=ax.transAxes, va="top", fontsize=9,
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
        ax.set_xticklabels([str(global_start + i) for i in ticks], fontsize=9 if groq_optimized else 7)
        ax.grid(True, alpha=0.2)
        ax.set_xlim(-1, max(2, len(subset)))
    if has_m15:
        m15_path, m15_departure, m15_return, m15_state = m15_approach_path_window(
            m15_bars, zone
        )
        ax = axes[2]
        if m15_path:
            start = max(0, (m15_departure or 0) - 4)
            subset = m15_path[start:]
            for i, candle in enumerate(subset):
                up = candle["close"] >= candle["open"]
                body_low = min(candle["open"], candle["close"])
                body_height = max(abs(candle["close"] - candle["open"]), 1e-8)
                ax.vlines(i, candle["low"], candle["high"], linewidth=0.8)
                ax.add_patch(Rectangle(
                    (i - 0.28, body_low), 0.56, body_height,
                    fill=up, alpha=0.65, linewidth=0.7,
                ))
            ax.axhspan(zone["low"], zone["high"], alpha=0.18)
            if m15_departure is not None:
                ax.axvline(m15_departure - start, linestyle="--", linewidth=1.0)
            if m15_return is not None:
                ax.axvline(m15_return - start, linestyle=":", linewidth=1.1)
            ax.set_title(
                "M15 path: dashed = first exit; dotted = first return"
                if m15_state == "first_return"
                else f"M15 path: {m15_state}; no completed return yet"
            )
            tick_positions = list(range(0, len(subset), max(1, len(subset)//12)))
            ax.set_xticks(tick_positions)
            ax.set_xticklabels(
                [str(subset[i]["time"]) for i in tick_positions], fontsize=6
            )
        else:
            ax.text(0.02, 0.8, "M15 path unavailable", transform=ax.transAxes)
            ax.set_title("M15 return path unavailable")
        ax.set_ylabel("XAU/USD")
        ax.grid(True, alpha=0.2)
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



def _extract_classification(value, allowed, field):
    """Unwrap one explicit label field, then enforce the literal enum."""
    wrapper_keys = ("label", "classification", "value", field)
    display_field = field.replace("_", " ")
    depth = 0
    while isinstance(value, dict) and depth < 2:
        present = [key for key in wrapper_keys if key in value]
        if len(present) != 1:
            raise ValueError(f"invalid {display_field} classification: expected one explicit label field")
        value = value[present[0]]
        depth += 1
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"invalid {display_field} classification")
    return value


def _json_shape(value, depth=0):
    """Describe JSON keys and value types only; never log raw values or secrets."""
    if isinstance(value, dict):
        if depth >= 3:
            return {"type": "object", "keys": sorted(str(k)[:80] for k in value)[:80]}
        return {
            "type": "object",
            "keys": {
                str(key)[:80]: _json_shape(item, depth + 1)
                for key, item in list(value.items())[:80]
            },
        }
    if isinstance(value, list):
        return {
            "type": "array", "length": len(value),
            "item_types": sorted({type(item).__name__ for item in value})[:12],
        }
    return {"type": type(value).__name__}


def _normalize_confidence(value):
    """Accept a 0..1 number, numeric string, or explicit percentage; never guess."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("confidence must be numeric")
    if isinstance(value, str):
        text = value.strip()
        percent = text.endswith("%")
        numeric = text[:-1].strip() if percent else text
        try:
            value = float(numeric)
        except (TypeError, ValueError):
            raise ValueError("confidence must be numeric or an explicit percentage")
        if percent:
            value /= 100.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("confidence must be numeric")
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("confidence must be between 0 and 1 (or 0% and 100%)")
    return value


def validate_visual_result(result):
    if not isinstance(result, dict):
        raise ValueError("vision result must be a JSON object")
    departure = _extract_classification(result.get("departure"), DEPARTURE_LABELS, "departure")
    approach = _extract_classification(result.get("approach"), APPROACH_LABELS, "approach")
    zone_readability = _extract_classification(result.get("zone_readability"), READABILITY_LABELS, "zone_readability")
    zone_boundary_agreement = _extract_classification(
        result.get("zone_boundary_agreement"), BOUNDARY_AGREEMENT_LABELS,
        "zone_boundary_agreement",
    )
    confidence = _normalize_confidence(result.get("confidence"))
    if not isinstance(result.get("evidence"), str):
        raise ValueError("evidence must be text")
    if not isinstance(result.get("unknown_reason"), str):
        raise ValueError("unknown_reason must be text")

    names = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
    limits = {"departure": (0, 2), "risk_reward": (0, 2),
              "multi_timeframe": (0, 2), "visits": (0, 2),
              "duration": (0, 1), "approach": (0, 1)}
    map_fields = ("criteria", "criterion_evidence", "criterion_unknown_reason")
    supplied_maps = [field in result for field in map_fields]
    if any(supplied_maps) and not all(supplied_maps):
        raise ValueError("criteria, criterion_evidence, and criterion_unknown_reason must be supplied together")
    if all(supplied_maps):
        raw_criteria, raw_evidence, raw_unknown = (result[field] for field in map_fields)
        if not isinstance(raw_criteria, dict):
            raise ValueError("criteria must be a JSON object")
        if set(raw_criteria) != set(names):
            raise ValueError("criteria must contain exactly the six PDF criterion keys")
        if not isinstance(raw_evidence, dict):
            raise ValueError("criterion_evidence must be a JSON object")
        if not isinstance(raw_unknown, dict):
            raise ValueError("criterion_unknown_reason must be a JSON object")
        # Evidence maps are treated as untrusted model metadata: ignore
        # unrecognized keys and retain only the six canonical PDF criteria.
        # Missing canonical keys are completed below with empty evidence.
        raw_evidence = {key: value for key, value in raw_evidence.items() if key in names}
        unexpected_unknown = set(raw_unknown) - set(names)
        if unexpected_unknown:
            raise ValueError(
                f"criterion_unknown_reason contains unexpected criterion keys: {sorted(unexpected_unknown)}"
            )
        for name in names:
            # Missing evidence is deliberately empty: a numeric score without
            # criterion-specific evidence is downgraded to unknown below.
            if name not in raw_evidence:
                raw_evidence[name] = ""
            if raw_evidence[name] is None:
                raw_evidence[name] = ""
            elif not isinstance(raw_evidence[name], str):
                raise ValueError(f"criterion_evidence.{name} must be text or null")

            # Missing/empty rationale is safe only for an unknown criterion;
            # scored criteria must not acquire an invented explanation.
            if name not in raw_unknown:
                raw_unknown[name] = (
                    "Required visual evidence is absent or insufficient; criterion left unknown."
                    if raw_criteria[name] is None else ""
                )
            if raw_unknown[name] is None:
                raw_unknown[name] = ""
            elif not isinstance(raw_unknown[name], str):
                raise ValueError(f"criterion_unknown_reason.{name} must be text or null")
    else:
        # Backward-compatible callers without criterion maps remain fully unknown.
        raw_criteria, raw_evidence, raw_unknown = {}, {}, {}

    criteria, criterion_evidence, criterion_unknown = {}, {}, {}
    derived = {
        "departure": {"sideways": 0, "diagonal": 1, "sharp": 2}.get(departure),
        "approach": {"fast": 1, "diagonal": 0, "sideways": 0}.get(approach),
    }
    for name in names:
        value = raw_criteria.get(name)
        evidence_text = raw_evidence.get(name, "")
        unknown_text = raw_unknown.get(name, "")
        minimum, maximum = limits[name]
        valid = (value is None or (
            isinstance(value, int) and not isinstance(value, bool)
            and minimum <= value <= maximum
        ))
        if not valid:
            raise ValueError(f"criteria.{name} must be an integer in [{minimum}, {maximum}] or null")
        if name in derived and value is not None and value != derived[name]:
            raise ValueError(f"criteria.{name} conflicts with its visual classification")
        # Duration is never accepted from a single chart/model response.
        # The replay engine alone scores it from actual closed D1 and H4 OHLC bars.
        if name == "duration":
            value = None
            evidence_text = ""
            unknown_text = (
                "AI duration is disabled; official duration requires actual closed D1 and H4 OHLC data."
            )
        # A point without specific evidence is downgraded to unknown, never inferred.
        if value is not None and not evidence_text.strip():
            value = None
        if value is None and not unknown_text.strip():
            unknown_text = "Required visual evidence is absent or insufficient; criterion left unknown."
        criteria[name] = value
        criterion_evidence[name] = evidence_text[:300]
        criterion_unknown[name] = "" if value is not None else unknown_text.strip()[:240]

    return {
        "departure": departure,
        "approach": approach,
        "zone_readability": zone_readability,
        "zone_boundary_agreement": zone_boundary_agreement,
        "criteria": criteria,
        "criterion_evidence": criterion_evidence,
        "criterion_unknown_reason": criterion_unknown,
        "confidence": confidence,
        "evidence": result["evidence"][:500],
        "unknown_reason": result["unknown_reason"][:300],
    }


def review_chart_with_vision(image_bytes, api_key=None, model=MODEL, zone=None,
                             openrouter_api_key=None, openrouter_model=None,
                             groq_api_key=None):
    if (not isinstance(zone, dict) or not isinstance(zone.get("departure"), str)
            or zone.get("departure") not in DEPARTURE_LABELS):
        raise ValueError("A validated candidate zone is required for visual review")
    reference = "" if groq_api_key else load_strategy_reference()
    vision_image = (
        prepare_groq_review_image(image_bytes) if groq_api_key
        else compose_pdf_reference(image_bytes)
    )
    instructions = (
        "The attached image has two panels: PDF SOURCE EXAMPLES at the top and "
        "CURRENT CANDIDATE CHART below. Compare the candidate against the source "
        "examples while independently judging its own base and return. Never copy "
        "example prices or zones. "
        "You are a visual auditor for the user's original Supply & Demand method. "
        "The following PDF-derived reference is the governing rulebook. Follow it "
        "literally; do not import other trading methods.\\n\\n"
        + reference
        + "\\n\\nLABELLED PDF VISUAL EXAMPLES (descriptions and labels; not price data):\\n"
        + ("" if groq_api_key else load_visual_example_reference())
        + "\\n\\nTASK: inspect the attached XAU/USD chart. The upper panel shows "
        "the complete candidate zone origin and departure. The middle panel shows "
        "higher-timeframe return context. The third panel, when present, shows "
        "the closed-M15 departure-to-first-return sequence and must be used to "
        "resolve rapid returns hidden inside a higher-timeframe candle. Dashed "
        "marks the first exit; dotted marks the first source-zone touch. Judge "
        "only the segment between those markers. If no first-touch "
        "marker exists, the return is incomplete and approach MUST be uncertain. "
        "Do not score an unfinished move toward the zone. Classify only what is visible. "
        "departure: sideways, diagonal, "
        "sharp, uncertain. approach: fast, diagonal, sideways, uncertain. "
        "zone_readability: clear only if the candidate zone boundaries are visually "
        "supported by the chart; otherwise unclear. zone_boundary_agreement: "
        "independently inspect the visible base and compare your own visual boundary "
        "judgement with the shaded candidate rectangle; return agree only when the "
        "complete base span and upper/lower edges are supported, disagree when the "
        "rectangle is visibly misplaced or truncated, and uncertain when the chart "
        "does not permit a reliable judgement. Do not merely trust the detector. "
        "Do not invent numeric prices or coordinates. The shaded rectangle is the "
        "detector's proposed COMPLETE origin/base zone, defined by origin_start "
        "through origin_end and its low/high price boundaries. It may span multiple "
        "adjacent base candles. Review the entire rectangle as one zone; do not "
        "reduce it to the final pre-impulse candle, a single candle wick range, or "
        "a candle body. Do not expand or redraw its boundaries. Assess whether the "
        "complete shaded multi-candle base is visually supported and whether the "
        "departure begins from that base. Reject it as unclear if ambiguous. "
        "Sharp means steep/near-vertical visual shape, "
        "not merely high ATR or a large candle. For criterion 6, fast means a "
        "visibly steep, direct, impulsive return toward the zone; diagonal means "
        "a sustained but gradual sloping return; sideways means choppy, oscillating "
        "or non-directional travel. The 7-or-8 drawing on pages 139-141 is a visual "
        "illustration of a fast return, not a strict geometric template: do not "
        "require an exact digit outline, and do not ignore a clearly impulsive return "
        "solely because its outline differs. Conversely, do not call a gradual or "
        "choppy return fast. Do not award the point merely for one large candle or "
        "ATR. The big-picture section describes a 100 "
        "instrument-point one-candle reaction on touch as supporting context; "
        "mention it in evidence only if visible, never turn it into a seventh "
        "score or assume its price conversion. If the chart does not show enough "
        "context, use uncertain/unclear and explain why. "
        "Also return all six original PDF criteria as point values in criteria: "
        "departure (0-2), risk_reward (0-2), multi_timeframe (0-2), visits (0-2), "
        "duration (0-1), approach (0-1). Return null for ANY criterion whose required "
        "evidence is not clearly visible in the supplied chart. Do not infer R:R "
        "without visible entry, stop and opposing target; do not infer MTF alignment "
        "without visible aligned timeframes; do not infer visits/duration beyond the "
        "visible history. Provide criterion_evidence and criterion_unknown_reason "
        "objects with exactly those six keys. A non-null point requires specific "
        "visible evidence for that criterion. The six criteria and their weights "
        "must remain exactly as stated in the PDF. Confidence is optional descriptive model metadata only, "
        "not strategy points; omit it rather than inventing a value. Do not output score, direction, entry, stop, target, "
        "pending order, or trading advice. "
        "VISUAL EXAMPLE CALIBRATION: use the EURAUD Demand multi-timeframe "
        "example on PDF pages 81-88 to understand same-area recognition from "
        "larger to smaller timeframes. Treat it as flexible guidance, not a rigid "
        "shape or guaranteed outcome; zones may be smaller, imperfect, or fail. "
        "For a fast return, consult the visual 7/8 path illustrations on pages "
        "139-141 without requiring an exact digit-shaped path. Explain which "
        "visible characteristics match or differ from those examples. "
        "A strong but slanted directional move is diagonal, not sideways. "
        "Choppy/oscillating/non-directional movement is sideways and must be rejected. "
        "A diagonal parent-timeframe candidate is provisional and can be confirmed "
        "only by a sharp same-direction impulse in the same price area on a lower "
        "timeframe. Independently verify the detector's departure classification: "
        + str(zone.get("departure", "unknown")) + "."
    )
    if groq_api_key:
        instructions = build_groq_second_pass_prompt(zone)
    schema = {
        "type": "object",
        "properties": {
            "departure": {"type": "string", "enum": sorted(DEPARTURE_LABELS)},
            "approach": {"type": "string", "enum": sorted(APPROACH_LABELS)},
            "zone_readability": {"type": "string", "enum": sorted(READABILITY_LABELS)},
            "zone_boundary_agreement": {"type": "string", "enum": sorted(BOUNDARY_AGREEMENT_LABELS)},
            "criteria": {"type": "object", "properties": {
                "departure": {"type": ["integer", "null"], "minimum": 0, "maximum": 2},
                "risk_reward": {"type": ["integer", "null"], "minimum": 0, "maximum": 2},
                "multi_timeframe": {"type": ["integer", "null"], "minimum": 0, "maximum": 2},
                "visits": {"type": ["integer", "null"], "minimum": 0, "maximum": 2},
                "duration": {"type": ["integer", "null"], "minimum": 0, "maximum": 1},
                "approach": {"type": ["integer", "null"], "minimum": 0, "maximum": 1},
            }, "required": ["departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"], "additionalProperties": False},
            "criterion_evidence": {"type": "object", "properties": {
                "departure": {"type": ["string", "null"]}, "risk_reward": {"type": ["string", "null"]},
                "multi_timeframe": {"type": ["string", "null"]}, "visits": {"type": ["string", "null"]},
                "duration": {"type": ["string", "null"]}, "approach": {"type": ["string", "null"]},
            }, "required": ["departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"], "additionalProperties": False},
            "criterion_unknown_reason": {"type": "object", "properties": {
                "departure": {"type": ["string", "null"]}, "risk_reward": {"type": ["string", "null"]},
                "multi_timeframe": {"type": ["string", "null"]}, "visits": {"type": ["string", "null"]},
                "duration": {"type": ["string", "null"]}, "approach": {"type": ["string", "null"]},
            }, "required": ["departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"], "additionalProperties": False},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "evidence": {"type": "string"},
            "unknown_reason": {"type": "string"},
        },
        "required": [
            "departure", "approach", "zone_readability", "zone_boundary_agreement",
            "criteria", "criterion_evidence", "criterion_unknown_reason",
            "evidence", "unknown_reason",
        ],
        "additionalProperties": False,
    }
    if groq_api_key:
        payload = generate_groq_json(instructions, vision_image, schema, groq_api_key, timeout=45)
    else:
        payload = generate_json_with_fallback(
            instructions, vision_image, schema,
            gemini_api_key=api_key, gemini_model=model,
            openrouter_api_key=openrouter_api_key, openrouter_model=openrouter_model,
            timeout=45,
        )
    try:
        result = validate_visual_result(payload)
    except (TypeError, ValueError, KeyError, OverflowError) as exc:
        if groq_api_key:
            logger.error(
                "Groq visual result rejected: error=%s json_shape=%s",
                str(exc)[:240], json.dumps(_json_shape(payload), ensure_ascii=True, sort_keys=True),
            )
        raise
    result["vision_provider"] = payload.get("_vision_provider", "unknown")
    result["vision_model"] = payload.get("_vision_model", model)
    if payload.get("_usage_prompt_tokens") is not None:
        result["vision_input_tokens"] = payload["_usage_prompt_tokens"]
    if payload.get("_estimated_input_tokens") is not None:
        result["vision_input_tokens_estimate"] = payload["_estimated_input_tokens"]
    if payload.get("_fallback_reason"):
        result["fallback_reason"] = payload["_fallback_reason"]
    return result


def assess_candidate(bars, zone, api_key=None, model=MODEL,
                     openrouter_api_key=None, openrouter_model=None,
                     groq_api_key=None, m15_bars=None):
    origin_time = zone.get("origin_end", zone.get("created"))
    times = [bar["time"] for bar in bars]
    try:
        origin_end_index = times.index(origin_time)
    except ValueError as exc:
        raise ValueError("complete zone origin end is not present in chart data") from exc
    _anchor, _end, approach_state = approach_path_window(
        bars, zone, origin_end_index
    )
    if m15_bars:
        _path, _departure, _return, m15_state = m15_approach_path_window(
            m15_bars, zone
        )
        if m15_state != "m15_history_unavailable":
            approach_state = m15_state
    review = review_chart_with_vision(
        render_candidate_chart(
            bars, zone, groq_optimized=bool(groq_api_key), m15_bars=m15_bars
        ), api_key, model, zone=zone,
        openrouter_api_key=openrouter_api_key, openrouter_model=openrouter_model,
        groq_api_key=groq_api_key,
    )
    # Criterion 6 concerns the completed return into the source zone.
    # A move that has not touched the zone cannot yet be classified.
    if approach_state != "first_return":
        review["approach"] = "uncertain"
        reason = "The price has not yet completed a return to the source zone."
        review["unknown_reason"] = (
            (review.get("unknown_reason", "").strip() + " " + reason).strip()
        )[:300]
        review.setdefault("criteria", {})["approach"] = None
        review.setdefault("criterion_unknown_reason", {})["approach"] = reason
    return review
