"""Visual detection and calibrated extraction of multi-candle supply/demand zones.

Vision identifies the complete base/zone rectangle; software maps its pixel
bounds to OHLC chart coordinates and candle times without inventing prices.
"""
import io
import json
import math
from PIL import Image
from services.vision_provider import generate_json_with_fallback
from services.pdf_visual_reference import compose_pdf_reference
from strategy_fidelity import timeframe_candle_close

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

DIRECTIONS = {"DEMAND", "SUPPLY"}
DEPARTURES = {"sideways", "diagonal", "sharp", "uncertain"}


def render_market_chart(bars, timeframe):
    if len(bars) < 20:
        raise ValueError("At least 20 closed candles are required")
    fig, ax = plt.subplots(figsize=(16, 9), dpi=120)
    width = 0.62
    for i, bar in enumerate(bars):
        up = bar["close"] >= bar["open"]
        bottom = min(bar["open"], bar["close"])
        height = max(abs(bar["close"] - bar["open"]), 1e-8)
        ax.vlines(i, bar["low"], bar["high"], linewidth=0.9)
        ax.add_patch(Rectangle((i-width/2, bottom), width, height,
                               fill=up, alpha=0.75, linewidth=0.65))
    # Show compact candle indices often enough for visual index selection.
    step = max(1, len(bars)//30)
    ticks = list(range(0, len(bars), step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([str(i) for i in ticks],
                       rotation=90, ha="center", fontsize=7)
    ax.set_ylabel("XAU/USD price")
    ax.set_xlabel("Closed candle index")
    ax.set_title(f"XAU/USD {timeframe} — closed candles")
    ax.grid(True, alpha=0.2)
    ax.set_xlim(-1, len(bars))
    fig.tight_layout()
    # Freeze the final layout before recording the exact data<->pixel transform.
    fig.canvas.draw()
    width_px, height_px = fig.canvas.get_width_height()
    axes = ax.get_window_extent()
    calibration = {
        "image_width": width_px, "image_height": height_px,
        "axes_left": float(axes.x0), "axes_right": float(axes.x1),
        "axes_bottom": float(axes.y0), "axes_top": float(axes.y1),
        "xlim": [float(v) for v in ax.get_xlim()],
        "ylim": [float(v) for v in ax.get_ylim()],
    }
    output = io.BytesIO()
    try:
        fig.savefig(output, format="png", dpi=fig.dpi)
    finally:
        plt.close(fig)

    # Give vision only the actual plotting axes, not titles, tick labels or
    # margins. Keep the exact fractional axes transform relative to this crop.
    with Image.open(io.BytesIO(output.getvalue())) as source:
        crop_left = max(0, int(math.floor(axes.x0)))
        crop_right = min(width_px, int(math.ceil(axes.x1)))
        crop_top = max(0, int(math.floor(height_px - axes.y1)))
        crop_bottom = min(height_px, int(math.ceil(height_px - axes.y0)))
        chart = source.crop((crop_left, crop_top, crop_right, crop_bottom))
        cropped = io.BytesIO()
        chart.save(cropped, format="PNG")

    calibration.update({
        "image_width": crop_right - crop_left,
        "image_height": crop_bottom - crop_top,
        # The crop boundaries are rounded outward to whole pixels; treating
        # that sub-pixel fringe as plot area avoids a false out-of-axes rejection.
        "axes_left": 0.0,
        "axes_right": float(crop_right - crop_left),
        "axes_bottom": 0.0,
        "axes_top": float(crop_bottom - crop_top),
    })
    return cropped.getvalue(), calibration


def map_normalized_bbox_to_market(bbox, calibration, bars):
    """Convert normalized top-left-origin image bbox into calibrated prices/times."""
    if (not isinstance(bbox, list) or len(bbox) != 4 or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                not math.isfinite(v) for v in bbox)):
        raise ValueError("bbox must contain four finite normalized coordinates")
    x1, y1, x2, y2 = [float(v) for v in bbox]
    if any(v < 0 or v > 1 for v in (x1, y1, x2, y2)):
        raise ValueError("bbox coordinates must be within [0,1]")
    # Vision providers sometimes return opposite corners in reverse order.
    # Normalize corner ordering without changing the rectangle's geometry.
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    if x1 == x2 or y1 == y2:
        raise ValueError("bbox must have non-zero width and height")
    W, H = calibration["image_width"], calibration["image_height"]
    left, right = calibration["axes_left"], calibration["axes_right"]
    bottom, top = calibration["axes_bottom"], calibration["axes_top"]
    px1, px2 = x1*W, x2*W
    py_top, py_bottom = y1*H, y2*H
    # A zone must lie inside the actual plot area, not labels or margins.
    if px1 < left or px2 > right or py_top < H-top or py_bottom > H-bottom:
        raise ValueError("zone bbox extends outside calibrated plotting axes")
    xmin, xmax = calibration["xlim"]
    ymin, ymax = calibration["ylim"]
    data_x1 = xmin + (px1-left)/(right-left)*(xmax-xmin)
    data_x2 = xmin + (px2-left)/(right-left)*(xmax-xmin)
    # Image y grows downward; market price grows upward.
    data_y_high = ymin + ((H-py_top)-bottom)/(top-bottom)*(ymax-ymin)
    data_y_low = ymin + ((H-py_bottom)-bottom)/(top-bottom)*(ymax-ymin)
    i1 = max(0, min(len(bars)-1, int(round(data_x1))))
    i2 = max(0, min(len(bars)-1, int(round(data_x2))))
    if i1 > i2:
        i1, i2 = i2, i1
    low, high = sorted((data_y_low, data_y_high))
    if not (math.isfinite(low) and math.isfinite(high) and low < high):
        raise ValueError("mapped market zone is invalid")
    return {
        "low": float(low), "high": float(high),
        "origin_start": bars[i1]["time"], "origin_end": bars[i2]["time"],
        "origin_start_index": i1, "origin_end_index": i2,
    }


def validate_zone_result(payload, bars, calibration=None):
    """Validate a visually identified zone rectangle and map it to market data.

    The vision model selects the complete base/zone rectangle using normalized
    image coordinates. Its price and time bounds are mapped mechanically via
    the chart calibration; no single-candle restriction is imposed.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("zones"), list):
        raise ValueError("Vision output must contain a zones array")
    accepted = []
    for item in payload["zones"]:
        if not isinstance(item, dict):
            raise ValueError("Each zone must be an object")
        raw_direction = item.get("direction")
        raw_departure = item.get("departure")
        raw_approach = item.get("approach", "uncertain")
        approach_evidence = item.get("approach_evidence", "")
        provider = payload.get("_vision_provider", "unknown")
        # Normalize case only. Do not trim, alias, translate, or infer labels.
        direction = raw_direction.upper() if isinstance(raw_direction, str) else raw_direction
        departure = raw_departure.lower() if isinstance(raw_departure, str) else raw_departure
        invalid = []
        if not isinstance(direction, str) or direction not in DIRECTIONS:
            invalid.append(("direction", raw_direction))
        if not isinstance(departure, str) or departure not in DEPARTURES:
            invalid.append(("departure", raw_departure))
        if not isinstance(raw_approach, str) or raw_approach not in ("fast", "diagonal", "sideways", "uncertain"):
            invalid.append(("approach", raw_approach))
        if not isinstance(approach_evidence, str):
            invalid.append(("approach_evidence", approach_evidence))
        # A classification without criterion-specific evidence is unknown.
        if raw_approach != "uncertain" and not approach_evidence.strip():
            raw_approach = "uncertain"
        if invalid:
            details = "; ".join(
                f"{name}={value!r} (type={type(value).__name__})"
                for name, value in invalid
            )
            raise ValueError(
                f"Invalid visual label(s) from provider {provider!r}: {details}; "
                f"allowed direction={sorted(DIRECTIONS)}, departure={sorted(DEPARTURES)}"
            )
        if departure in ("sideways", "uncertain"):
            continue
        if calibration is None:
            raise ValueError("Chart calibration is required to map visual zone bounds")
        mapped = map_normalized_bbox_to_market(item.get("bbox"), calibration, bars)
        confidence = item.get("confidence")
        if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            raise ValueError("Invalid model confidence")
        evidence = item.get("evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("Visual evidence is required")
        reference_candle = bars[mapped["origin_end_index"]]
        reference_range = float(reference_candle["high"]) - float(reference_candle["low"])
        if not math.isfinite(reference_range) or reference_range <= 0:
            raise ValueError("last base candle has an invalid High-Low range")
        accepted.append({
            "direction": direction, **mapped,
            "origin_start_index": mapped["origin_start_index"],
            "origin_end_index": mapped["origin_end_index"],
            "reference_candle_time": reference_candle["time"],
            "reference_candle_range": reference_range,
            "departure": departure, "approach": raw_approach,
            "approach_evidence": approach_evidence[:300],
            "confidence": float(confidence),
            "evidence": evidence[:500], "boundary_status": "clear",
            "boundary_method": "calibrated_visual_base_rectangle",
            "vision_provider": provider,
            "fallback_reason": payload.get("_fallback_reason", ""),
        })
    return accepted

def detect_visual_zones(bars, timeframe, api_key=None, model="gemini-3.5-flash-lite",
                        openrouter_api_key=None, openrouter_model=None,
                        include_approach=False):
    png, calibration = render_market_chart(bars, timeframe)
    vision_image = compose_pdf_reference(png)
    prompt = (
        "The attached image has two panels: PDF SOURCE EXAMPLES at the top and "
        "CURRENT CANDIDATE CHART below. Compare the current chart with the original "
        "PDF examples, but do not copy a zone or price from the examples. "
        "Act only as a visual annotator for the user's Supply & Demand strategy. "
        "Identify clearly visible DEMAND or SUPPLY zones as complete rectangular "
        "price areas, which may span MULTIPLE adjacent base candles. Do NOT force "
        "the zone to be one candle. The rectangle must cover the actual base/area "
        "from which the sharp or clearly directional impulse departed, not the "
        "impulse candles themselves and not an arbitrary broad support/resistance "
        "region. Demand is a base at a low followed by upward departure; supply "
        "is a base at a high followed by downward departure. Return bbox as four "
        "normalized decimal coordinates [left, top, right, bottom] enclosing "
        "the visible zone rectangle within the plotting area. IMPORTANT: coordinates "
        "are relative ONLY to the lower CURRENT CANDIDATE CHART panel, whose own "
        "top-left is (0,0) and bottom-right is (1,1); completely ignore the upper "
        "PDF SOURCE EXAMPLES panel and the outer labels/margins when measuring. "
        "Every coordinate MUST be a decimal from 0.0 through 1.0, never pixels, "
        "percentages, or values from 0 to 1000. Software maps this panel-relative "
        "rectangle to candle times and exact price boundaries using chart calibration. "
        "Do not return prices, timestamps, candle indices, or hand-calculated "
        "levels. Keep the rectangle tight to the visible base/zone boundaries; "
        "include the full visible base if it spans several candles. Do not expand "
        "it to nearby candles or to the entire impulse. Classify departure as "
        "sharp, diagonal, sideways, or uncertain based on its visual shape. "
        "Sideways and uncertain zones will be rejected. If zone boundaries, "
        "direction, or origin are unclear, return no zone. No score, entry, stop, "
        "target, forecast, or recommendation. Empty array when no defensible "
        "zone exists.\\n\\n"
        "VISUAL CALIBRATION: use the EURAUD Demand example on pages 81–88 " 
        "as a flexible reference for multi-timeframe recognition. Start from " 
        "the largest useful timeframe and look for the same approximate price " 
        "area with a compatible impulse on smaller timeframes; skip a timeframe " 
        "when no clear zone exists there. Do not require the same shape, candle " 
        "sequence, timeframe stack, 100-point reaction, or 600-point extension. " 
        "Candidates may be imperfect, smaller, or fail. Detect only what is " 
        "visible; the example calibrates recognition but awards no points and " 
        "is not a template to copy.\\n\\n"
        "INDEPENDENT VISUAL ANALYSIS: inspect this timeframe chart directly. "
        "Do not accept a zone merely because an OHLC detector or another model "
        "proposed it. Identify the base, the final base candle immediately before "
        "the directional departure, the departure direction and its visual shape. "
        "Use the PDF's EURAUD multi-timeframe example (pages 81-88) to understand "
        "same-area recognition across timeframes, and the pages 139-141 return-path "
        "illustrations only when judging a completed approach. Explain visible "
        "evidence and return no zone when the example's underlying characteristics "
        "are absent. Do not infer unseen timeframes from this single chart.\\n\\n"
        "LABELLED PDF EXAMPLE METADATA (use as calibration labels, not price data):\\n"
        + _load_visual_examples() + "\\n\\n"
        "GOVERNING PDF STRATEGY REFERENCE:\\n" + _load_reference()
    )
    if include_approach:
        prompt += (
            "\\n\\nSINGLE-MODE HISTORICAL APPROACH CLASSIFICATION: inspect only the "
            "visible completed return path from the post-departure extreme toward the "
            "first source-zone touch on this chart. Classify approach as fast, diagonal, "
            "sideways, or uncertain. Fast means visibly steep and impulsive; diagonal "
            "means sustained but gradual; sideways means choppy or non-directional. "
            "If the first return is not complete, the path is not visible, or evidence "
            "is ambiguous, return uncertain. Do not infer from ATR, candle size, or "
            "unseen price action. This is the existing sixth PDF criterion, not a new "
            "criterion or a numeric score. Include concise approach_evidence only when "
            "the classification is supported; otherwise leave it empty."
        )
    schema = {
        "type": "object", "properties": {"zones": {"type": "array", "items": {
            "type": "object", "properties": {
                "direction": {"type": "string", "enum": ["DEMAND", "SUPPLY"]},
                "bbox": {"type": "array", "items": {
                    "type": "number", "minimum": 0.0, "maximum": 1.0
                }, "minItems": 4, "maxItems": 4},
                "departure": {"type": "string", "enum": ["sharp", "diagonal", "sideways", "uncertain"]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "evidence": {"type": "string"}
            }, "required": ["direction", "bbox", "departure", "confidence", "evidence"],
            "additionalProperties": False
        }}}, "required": ["zones"], "additionalProperties": False
    }
    if include_approach:
        zone_properties = schema["properties"]["zones"]["items"]["properties"]
        zone_properties["approach"] = {
            "type": "string",
            "enum": ["fast", "diagonal", "sideways", "uncertain"],
        }
        zone_properties["approach_evidence"] = {"type": "string"}
        schema["properties"]["zones"]["items"]["required"].extend(
            ["approach", "approach_evidence"]
        )
    payload = generate_json_with_fallback(
        prompt, vision_image, schema,
        gemini_api_key=api_key, gemini_model=model,
        openrouter_api_key=openrouter_api_key, openrouter_model=openrouter_model,
        timeout=60,
    )
    zones = validate_zone_result(payload, bars, calibration)
    detector_provider = payload.get("_vision_provider", "unknown")
    for zone in zones:
        zone["origin_end_close"] = timeframe_candle_close(zone["origin_end"], timeframe)
        zone["detector_provider"] = detector_provider
        zone["detector_model"] = payload.get("_vision_model", model)
    return zones

def _load_visual_examples():
    """Load source-labelled example descriptions without inventing chart prices."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "golden_cases"
    manifest_path = root / "manifest.json"
    annotations_path = root / "visual_annotations.json"
    if not manifest_path.is_file() or not annotations_path.is_file():
        raise RuntimeError("PDF-labelled visual examples are missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    cases = []
    for item in manifest.get("cases", []):
        cases.append({
            key: item[key] for key in (
                "case_id", "criterion", "source_pages", "visual_reference",
                "expected_class", "expected_points", "expected_matching_frame_count",
                "expected_behavior", "label_status", "unresolved",
            ) if key in item
        })
    labels = []
    for item in annotations.get("annotations", []):
        labels.append({
            key: item[key] for key in (
                "case_id", "source_page", "role", "timeframe_label",
                "expected_class", "expected_points", "status", "evidence",
            ) if key in item
        })
    return json.dumps({"source_cases": cases, "visual_labels": labels},
                      ensure_ascii=False, separators=(",", ":"))


def _load_reference():
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "STRATEGY_REFERENCE.md"
    if not path.is_file():
        raise RuntimeError("STRATEGY_REFERENCE.md is missing")
    text = path.read_text(encoding="utf-8")
    if len(text) < 1000:
        raise RuntimeError("Strategy reference is incomplete")
    return text
