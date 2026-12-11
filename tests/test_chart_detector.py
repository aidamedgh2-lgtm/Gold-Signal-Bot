import unittest
from unittest.mock import patch
import io
from PIL import Image

from services.chart_detector import (
    map_normalized_bbox_to_market, validate_zone_result, render_market_chart,
    detect_visual_zones,
)


BARS = [
    {"time": f"2026-01-{i:02d} 00:00:00", "open": 60+i, "high": 65+i,
     "low": 55+i, "close": 62+i}
    for i in range(1, 25)
]
CAL = {
    "image_width": 1000, "image_height": 1000,
    "axes_left": 100, "axes_right": 900,
    "axes_bottom": 100, "axes_top": 900,
    "xlim": [-1, 24], "ylim": [0, 100],
}


class ChartDetectorTests(unittest.TestCase):
    @patch("services.chart_detector.compose_pdf_reference", return_value=b"combined-reference")
    @patch("services.chart_detector.validate_zone_result")
    @patch("services.chart_detector.generate_json_with_fallback")
    @patch("services.chart_detector.render_market_chart")
    def test_detected_zone_retains_actual_provider_metadata(self, render, generate, validate, compose):
        render.return_value = (b"image", CAL)
        generate.return_value = {"zones": [], "_vision_provider": "gemini"}
        validate.return_value = [{"direction": "DEMAND", "departure": "sharp", "origin_end": "2026-01-09 00:00:00"}]
        result = detect_visual_zones(BARS, "H1", api_key="gemini-key")
        self.assertEqual(generate.call_args.args[1], b"combined-reference")
        self.assertEqual(result[0]["detector_provider"], "gemini")
        self.assertEqual(result[0]["origin_end_close"], "2026-01-09 01:00:00")

    @patch("services.chart_detector.compose_pdf_reference", return_value=b"combined-reference")
    @patch("services.chart_detector._load_reference", return_value="PDF strategy reference")
    @patch("services.chart_detector.generate_json_with_fallback")
    @patch("services.chart_detector.render_market_chart")
    def test_detector_prompt_uses_pdf_example_as_flexible_calibration(
            self, render, generate, load_reference, compose):
        render.return_value = (b"image", CAL)
        generate.return_value = {"zones": [], "_vision_provider": "gemini"}
        detect_visual_zones(BARS, "H1", api_key="gemini-key")
        prompt = generate.call_args.args[0]
        self.assertEqual(generate.call_args.args[1], b"combined-reference")
        self.assertIn("PDF SOURCE EXAMPLES", prompt)
        self.assertIn("CURRENT CANDIDATE CHART", prompt)
        self.assertIn("relative ONLY to the lower CURRENT CANDIDATE CHART panel", prompt)
        self.assertIn("never pixels, percentages, or values from 0 to 1000", prompt)
        schema = generate.call_args.args[2]
        bbox_item = schema["properties"]["zones"]["items"]["properties"]["bbox"]["items"]
        self.assertEqual(bbox_item["minimum"], 0.0)
        self.assertEqual(bbox_item["maximum"], 1.0)
        self.assertEqual(schema["properties"]["zones"]["items"]["properties"]["bbox"]["minItems"], 4)
        self.assertEqual(schema["properties"]["zones"]["items"]["properties"]["bbox"]["maxItems"], 4)
        self.assertIn("EURAUD Demand example", prompt)
        self.assertIn("skip a timeframe", prompt)
        self.assertIn("Candidates may be imperfect, smaller, or fail", prompt)
        self.assertIn("awards no points", prompt)
        self.assertIn("INDEPENDENT VISUAL ANALYSIS", prompt)
        self.assertIn("pages 81-88", prompt)
        self.assertIn("PDF-MTF-01A", prompt)
        self.assertIn("PDF-APPROACH-01A", prompt)
        self.assertEqual(generate.call_args.args[1], b"combined-reference")


    @patch("services.chart_detector.compose_pdf_reference", return_value=b"combined-reference")
    @patch("services.chart_detector._load_reference", return_value="PDF strategy reference")
    @patch("services.chart_detector.generate_json_with_fallback")
    @patch("services.chart_detector.render_market_chart")
    def test_single_model_mode_requests_existing_approach_criterion_in_primary_call(
            self, render, generate, load_reference, compose):
        render.return_value = (b"image", CAL)
        generate.return_value = {"zones": [], "_vision_provider": "gemini"}
        detect_visual_zones(BARS, "H1", api_key="gemini-key", include_approach=True)
        prompt = generate.call_args.args[0]
        schema = generate.call_args.args[2]
        props = schema["properties"]["zones"]["items"]["properties"]
        self.assertIn("SINGLE-MODE HISTORICAL APPROACH CLASSIFICATION", prompt)
        self.assertEqual(
            props["approach"]["enum"],
            ["fast", "diagonal", "sideways", "uncertain"],
        )
        self.assertIn("approach_evidence", props)
        self.assertIn("approach", schema["properties"]["zones"]["items"]["required"])

    def test_primary_approach_without_evidence_remains_unknown(self):
        result = validate_zone_result({"zones": [{
            "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
            "departure": "sharp", "approach": "fast",
            "approach_evidence": "", "confidence": 0.88,
            "evidence": "Visible multi-candle demand base before sharp upward departure"
        }]}, BARS, CAL)
        self.assertEqual(result[0]["approach"], "uncertain")
        self.assertEqual(result[0]["approach_evidence"], "")

    def test_primary_approach_with_evidence_is_retained(self):
        result = validate_zone_result({"zones": [{
            "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
            "departure": "sharp", "approach": "fast",
            "approach_evidence": "Completed steep return into the source zone",
            "confidence": 0.88,
            "evidence": "Visible multi-candle demand base before sharp upward departure"
        }]}, BARS, CAL)
        self.assertEqual(result[0]["approach"], "fast")
        self.assertEqual(
            result[0]["approach_evidence"],
            "Completed steep return into the source zone",
        )

    def test_rendered_image_is_cropped_to_plot_and_calibration_matches(self):
        image_bytes, calibration = render_market_chart(BARS, "H1")
        with Image.open(io.BytesIO(image_bytes)) as image:
            self.assertEqual(image.size, (
                calibration["image_width"], calibration["image_height"]
            ))
        self.assertEqual(calibration["axes_left"], 0.0)
        self.assertEqual(calibration["axes_bottom"], 0.0)
        self.assertEqual(calibration["axes_right"], calibration["image_width"])
        self.assertEqual(calibration["axes_top"], calibration["image_height"])
        self.assertGreater(calibration["image_width"], 0)
        self.assertGreater(calibration["image_height"], 0)

    def test_pixel_bbox_maps_to_calibrated_prices_and_times(self):
        mapped = map_normalized_bbox_to_market([0.2, 0.3, 0.4, 0.4], CAL, BARS)
        self.assertAlmostEqual(mapped["high"], 75.0)
        self.assertAlmostEqual(mapped["low"], 62.5)
        self.assertEqual(mapped["origin_start"], BARS[2]["time"])
        self.assertEqual(mapped["origin_end"], BARS[8]["time"])

    def test_zone_uses_calibrated_multi_candle_rectangle(self):
        result = validate_zone_result({"zones": [{
            "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
            "departure": "sharp", "confidence": 0.88,
            "evidence": "Visible multi-candle demand base before sharp upward departure"
        }]}, BARS, CAL)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["direction"], "DEMAND")
        self.assertAlmostEqual(result[0]["low"], 62.5)
        self.assertAlmostEqual(result[0]["high"], 75.0)
        self.assertEqual(result[0]["origin_start"], BARS[2]["time"])
        self.assertEqual(result[0]["origin_end"], BARS[8]["time"])
        self.assertEqual(result[0]["boundary_method"],
                         "calibrated_visual_base_rectangle")
        self.assertEqual(result[0]["reference_candle_time"], BARS[8]["time"])
        self.assertAlmostEqual(result[0]["reference_candle_range"], 10.0)

    def test_diagonal_is_retained_for_lower_timeframe_confirmation(self):
        result = validate_zone_result({"zones": [{
            "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
            "departure": "diagonal", "confidence": 0.99,
            "evidence": "Strong directional but slanted departure"
        }]}, BARS, CAL)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["departure"], "diagonal")

    def test_sideways_and_uncertain_departures_are_rejected_immediately(self):
        for departure in ("sideways", "uncertain"):
            with self.subTest(departure=departure):
                result = validate_zone_result({"zones": [{
                    "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
                    "departure": departure, "confidence": 0.99,
                    "evidence": "Not a directional impulse"
                }]}, BARS, CAL)
                self.assertEqual(result, [])

    def test_invalid_origin_index_is_rejected(self):
        for bbox in ([-0.1, 0.3, 0.4, 0.4],
                     [0.2, 0.3, 1.1, 0.4], [0.2, 0.3, 0.4]):
            with self.subTest(bbox=bbox):
                with self.assertRaises(ValueError):
                    validate_zone_result({"zones": [{
                        "direction": "SUPPLY", "bbox": bbox,
                        "departure": "sharp", "confidence": 0.9,
                        "evidence": "Visible impulse"
                    }]}, BARS, CAL)

    def test_inverted_horizontal_bbox_is_normalized(self):
        result = validate_zone_result({"zones": [{
            "direction": "SUPPLY", "bbox": [0.4, 0.3, 0.2, 0.4],
            "departure": "sharp", "confidence": 0.9,
            "evidence": "Visible impulse"
        }]}, BARS, CAL)
        self.assertEqual(len(result), 1)
        self.assertLess(result[0]["low"], result[0]["high"])

    def test_missing_calibration_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_zone_result({"zones": [{
                "direction": "DEMAND", "bbox": [0.2, 0.3, 0.4, 0.4],
                "departure": "sharp", "confidence": 0.9, "evidence": "zone"
            }]}, BARS)

    def test_zone_outside_plot_axes_is_rejected(self):
        with self.assertRaises(ValueError):
            map_normalized_bbox_to_market([0.01, 0.3, 0.4, 0.4], CAL, BARS)

    def test_reversed_bbox_corners_are_normalized_without_changing_zone(self):
        forward = map_normalized_bbox_to_market([0.2, 0.3, 0.4, 0.4], CAL, BARS)
        reversed_corners = map_normalized_bbox_to_market([0.4, 0.4, 0.2, 0.3], CAL, BARS)
        self.assertEqual(reversed_corners, forward)

    def test_zero_area_bbox_is_rejected(self):
        with self.assertRaises(ValueError):
            map_normalized_bbox_to_market([0.2, 0.3, 0.2, 0.4], CAL, BARS)

    def test_direction_and_departure_normalize_case_only(self):
        result = validate_zone_result({"_vision_provider": "gemini", "zones": [{
            "direction": "demand", "bbox": [0.2, 0.3, 0.4, 0.4],
            "departure": "SHARP", "confidence": 0.9, "evidence": "Visible base"
        }]}, BARS, CAL)
        self.assertEqual(result[0]["direction"], "DEMAND")
        self.assertEqual(result[0]["departure"], "sharp")
        self.assertEqual(result[0]["vision_provider"], "gemini")

    def test_invalid_labels_report_field_raw_value_type_and_provider(self):
        cases = [
            ({"direction": "demand-zone", "departure": "sharp"}, "direction='demand-zone' (type=str)"),
            ({"direction": "DEMAND", "departure": "fast"}, "departure='fast' (type=str)"),
            ({"direction": ["DEMAND"], "departure": "sharp"}, "direction=['DEMAND'] (type=list)"),
        ]
        for labels, expected in cases:
            with self.subTest(labels=labels):
                item = {**labels, "bbox": [0.2, 0.3, 0.4, 0.4],
                        "confidence": 0.9, "evidence": "Visible base"}
                with self.assertRaises(ValueError) as caught:
                    validate_zone_result(
                        {"_vision_provider": "openrouter", "zones": [item]}, BARS, CAL
                    )
                self.assertIn("provider 'openrouter'", str(caught.exception))
                self.assertIn(expected, str(caught.exception))

    def test_unknown_departure_is_not_scored(self):
        result = validate_zone_result({"zones": [{
            "direction": "SUPPLY", "origin_candle_index": 5,
            "departure": "uncertain",
            "confidence": 0.9, "evidence": "Cannot classify"
        }]}, BARS)
        self.assertEqual(result, [])

    def test_invalid_schema_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_zone_result({"unexpected": []}, BARS, CAL)


if __name__ == "__main__":
    unittest.main()
