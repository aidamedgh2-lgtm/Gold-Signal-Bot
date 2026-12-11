import unittest
from PIL import Image
from unittest.mock import patch

from services.pdf_visual_reference import REFERENCE_IMAGE, compose_pdf_reference
from services.vision_review import (
    validate_visual_result, load_strategy_reference, review_chart_with_vision,
    render_candidate_chart, approach_window_start, approach_path_window,
    build_groq_second_pass_prompt, prepare_groq_review_image,
    assess_candidate,
)


class VisionReviewTests(unittest.TestCase):
    def test_valid_result(self):
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 0.91,
            "evidence": "Steep departure and impulsive return.",
            "unknown_reason": "",
        })
        self.assertEqual(result["departure"], "sharp")
        self.assertEqual(result["zone_readability"], "clear")
        self.assertEqual(result["zone_boundary_agreement"], "agree")

    def test_missing_confidence_is_accepted_as_unavailable_descriptive_metadata(self):
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": None, "multi_timeframe": None,
                "visits": None, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Steep departure.", "risk_reward": "", "multi_timeframe": "",
                "visits": "", "duration": "", "approach": "Impulsive return.",
            },
            "criterion_unknown_reason": {
                "departure": "", "risk_reward": "Target and stop are not visible.",
                "multi_timeframe": "No aligned frames.", "visits": "History unavailable.",
                "duration": "Duration unavailable.", "approach": "",
            },
            "evidence": "Strategy-relevant fields are present.", "unknown_reason": "",
        })
        self.assertIsNone(result["confidence"])
        self.assertEqual(result["criteria"]["departure"], 2)
        self.assertEqual(result["criteria"]["approach"], 1)

    def test_null_risk_reward_evidence_is_normalized_without_inventing_a_score(self):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        candidate = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": None, "multi_timeframe": None,
                "visits": None, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Steep departure is visible.", "risk_reward": None,
                "multi_timeframe": None, "visits": "", "duration": None,
                "approach": "Impulsive return is visible.",
            },
            "criterion_unknown_reason": {
                "departure": "", "risk_reward": None,
                "multi_timeframe": None, "visits": "History unavailable.",
                "duration": "Duration unavailable.", "approach": "",
            },
            "evidence": "Chart evidence.", "unknown_reason": "",
        }
        result = validate_visual_result(candidate)
        self.assertIsNone(result["criteria"]["risk_reward"])
        self.assertEqual(result["criterion_evidence"]["risk_reward"], "")
        self.assertEqual(
            result["criterion_unknown_reason"]["risk_reward"],
            "Required visual evidence is absent or insufficient; criterion left unknown.",
        )
        self.assertIsNone(result["criteria"]["multi_timeframe"])
        self.assertEqual(result["criterion_evidence"]["multi_timeframe"], "")
        self.assertEqual(result["criteria"]["departure"], 2)
        self.assertEqual(result["criteria"]["approach"], 1)
        self.assertIn("Required visual evidence", result["criterion_unknown_reason"]["risk_reward"])

    def test_non_null_criterion_score_with_null_evidence_is_downgraded_to_unknown(self):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": 2, "multi_timeframe": None,
                "visits": None, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Steep departure is visible.", "risk_reward": None,
                "multi_timeframe": None, "visits": None, "duration": None,
                "approach": "Impulsive return is visible.",
            },
            "criterion_unknown_reason": {
                "departure": "", "risk_reward": "Required R:R evidence is unavailable.",
                "multi_timeframe": "No aligned frames are visible.", "visits": "History unavailable.",
                "duration": "Duration unavailable.", "approach": "",
            },
            "evidence": "Chart evidence.", "unknown_reason": "",
        })
        self.assertIsNone(result["criteria"]["risk_reward"])
        self.assertEqual(result["criterion_evidence"]["risk_reward"], "")
        self.assertEqual(
            result["criterion_unknown_reason"]["risk_reward"],
            "Required R:R evidence is unavailable.",
        )

    def test_uncertain_visuals_are_preserved(self):
        result = validate_visual_result({
            "departure": "uncertain", "approach": "uncertain",
            "zone_readability": "unclear", "zone_boundary_agreement": "uncertain", "confidence": 0.2,
            "evidence": "Not enough context.",
            "unknown_reason": "The chart crop omits the full return.",
        })
        self.assertEqual(result["departure"], "uncertain")
        self.assertEqual(result["zone_readability"], "unclear")
        self.assertEqual(result["zone_boundary_agreement"], "uncertain")

    def test_six_criteria_keep_unseen_values_unknown(self):
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": 2, "multi_timeframe": None,
                "visits": 1, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Steep departure is visible.", "risk_reward": "Visible entry, stop and target.",
                "multi_timeframe": "", "visits": "One visible return.", "duration": "",
                "approach": "Direct impulsive return is visible.",
            },
            "criterion_unknown_reason": {
                "departure": "", "risk_reward": "", "multi_timeframe": "No aligned timeframe panel.",
                "visits": "", "duration": "Base duration cannot be verified from this crop.", "approach": "",
            },
            "confidence": 0.9, "evidence": "Chart evidence.", "unknown_reason": "",
        })
        self.assertEqual(result["criteria"]["departure"], 2)
        self.assertEqual(result["criteria"]["risk_reward"], 2)
        self.assertIsNone(result["criteria"]["multi_timeframe"])
        self.assertIsNone(result["criteria"]["duration"])
        self.assertTrue(result["criterion_unknown_reason"]["duration"])

    def test_duration_is_always_unknown_in_ai_review_even_with_claimed_w1_evidence(self):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": None, "multi_timeframe": None,
                "visits": None, "duration": 1, "approach": 1,
            },
            "criterion_evidence": {
                **{key: "" for key in keys},
                "duration": "Five weekly candles touch the zone on W1.",
            },
            "criterion_unknown_reason": {key: "" for key in keys},
            "confidence": 0.9, "evidence": "Chart evidence.", "unknown_reason": "",
        })
        self.assertIsNone(result["criteria"]["duration"])
        self.assertEqual(result["criterion_evidence"]["duration"], "")
        self.assertIn("actual closed D1 and H4 OHLC", result["criterion_unknown_reason"]["duration"])

    def test_points_without_criterion_specific_evidence_become_unknown(self):
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": 2, "multi_timeframe": 2,
                "visits": 2, "duration": 1, "approach": 1,
            },
            "criterion_evidence": {key: "" for key in (
                "departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"
            )},
            "criterion_unknown_reason": {key: "Insufficient visible evidence." for key in (
                "departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"
            )},
            "confidence": 0.9, "evidence": "No criterion-specific evidence.", "unknown_reason": "",
        })
        self.assertTrue(all(value is None for value in result["criteria"].values()))

    def test_invalid_labels_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_visual_result({
                "departure": "buy", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 0.9,
                "evidence": "x", "unknown_reason": "",
            })

    def test_missing_zone_boundary_agreement_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "zone boundary agreement"):
            validate_visual_result({
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "confidence": 0.9,
                "evidence": "x", "unknown_reason": "",
            })

    def test_numeric_string_confidence_is_normalized(self):
        result = validate_visual_result({
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "confidence": "0.91", "evidence": "x", "unknown_reason": "",
        })
        self.assertEqual(result["confidence"], 0.91)

    def test_confidence_accepts_explicit_percentage_without_guessing(self):
        base = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "evidence": "Visible chart evidence.", "unknown_reason": "",
        }
        for raw, expected in (("0.8", 0.8), ("80%", 0.8), (80, None), ("80", None), ("101%", None), ("NaN", None)):
            candidate = dict(base, confidence=raw)
            if expected is None:
                with self.assertRaises(ValueError):
                    validate_visual_result(candidate)
            else:
                self.assertAlmostEqual(validate_visual_result(candidate)["confidence"], expected)

    def test_malformed_criterion_maps_are_rejected_instead_of_silently_ignored(self):
        base = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "confidence": 0.8, "evidence": "Chart evidence.", "unknown_reason": "",
            "criteria": {},
        }
        with self.assertRaisesRegex(ValueError, "supplied together"):
            validate_visual_result(base)
        full = dict(base)
        full.update({
            "criterion_evidence": {},
            "criterion_unknown_reason": {},
        })
        with self.assertRaisesRegex(ValueError, "exactly the six"):
            validate_visual_result(full)

    def test_partial_criterion_evidence_and_unknown_maps_are_completed_safely(self):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        candidate = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": None, "multi_timeframe": 1,
                "visits": None, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Steep departure is visible.",
                "multi_timeframe": "Two aligned frames are visible.",
                "approach": "Impulsive return is visible.",
            },
            "criterion_unknown_reason": {
                "departure": "", "multi_timeframe": "", "approach": "",
            },
            "evidence": "Chart evidence.", "unknown_reason": "",
        }
        result = validate_visual_result(candidate)
        self.assertEqual(set(result["criterion_evidence"]), set(keys))
        self.assertEqual(set(result["criterion_unknown_reason"]), set(keys))
        self.assertEqual(result["criterion_evidence"]["risk_reward"], "")
        self.assertEqual(result["criterion_unknown_reason"]["risk_reward"],
                         "Required visual evidence is absent or insufficient; criterion left unknown.")
        self.assertEqual(result["criterion_unknown_reason"]["visits"],
                         "Required visual evidence is absent or insufficient; criterion left unknown.")
        self.assertEqual(result["criterion_unknown_reason"]["departure"], "")
        self.assertEqual(result["criteria"]["departure"], 2)
        self.assertEqual(result["criteria"]["multi_timeframe"], 1)
        self.assertIsNone(result["criteria"]["risk_reward"])
        self.assertIsNone(result["criteria"]["visits"])

    def test_partial_criterion_evidence_ignores_unexpected_keys_but_validates_values(self):
        base = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {
                "departure": 2, "risk_reward": None, "multi_timeframe": None,
                "visits": None, "duration": None, "approach": 1,
            },
            "criterion_evidence": {
                "departure": "Visible.", "approach": "Visible.",
                "zone_boundary_agreement": "unexpected model metadata",
            },
            "criterion_unknown_reason": {"risk_reward": "Target unavailable."},
            "evidence": "Chart evidence.", "unknown_reason": "",
        }
        normalized = validate_visual_result(base)
        self.assertNotIn("zone_boundary_agreement", normalized["criterion_evidence"])
        self.assertEqual(normalized["criterion_evidence"]["departure"], "Visible.")
        self.assertEqual(normalized["criterion_evidence"]["risk_reward"], "")
        invalid_type = dict(base)
        invalid_type["criterion_evidence"] = {"departure": ["not text"]}
        with self.assertRaisesRegex(ValueError, "criterion_evidence.departure must be text"):
            validate_visual_result(invalid_type)
        invalid_unknown = dict(base)
        invalid_unknown["criterion_unknown_reason"] = {
            "risk_reward": "Target unavailable.", "unexpected": "not accepted"
        }
        with self.assertRaisesRegex(ValueError, "criterion_unknown_reason contains unexpected"):
            validate_visual_result(invalid_unknown)

    def test_criterion_value_must_be_integer_or_null_and_never_coerced(self):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        result = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "criteria": {key: None for key in keys},
            "criterion_evidence": {key: "" for key in keys},
            "criterion_unknown_reason": {key: "Not visible" for key in keys},
            "confidence": 0.8, "evidence": "Chart", "unknown_reason": "",
        }
        result["criteria"]["risk_reward"] = "2"
        with self.assertRaisesRegex(ValueError, "criteria.risk_reward"):
            validate_visual_result(result)

    def test_evidence_and_unknown_reason_fields_reject_non_text(self):
        base = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "confidence": 0.8, "evidence": "Chart", "unknown_reason": "",
        }
        for field in ("evidence", "unknown_reason"):
            candidate = dict(base)
            candidate[field] = {"text": "not accepted"}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field + " must be text"):
                validate_visual_result(candidate)

    @patch("services.vision_review.prepare_groq_review_image", return_value=b"chart")
    @patch("services.vision_review.generate_groq_json")
    def test_groq_validation_rejection_logs_only_json_keys_and_types(self, generate, prepare):
        generate.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree",
            "confidence": "not-a-number", "evidence": "PRIVATE_EVIDENCE_VALUE",
            "unknown_reason": "", "api_key": "DO_NOT_LOG_THIS_SECRET",
        }
        zone = {
            "created": "2026-01-09 00:00:00", "origin_start": "2026-01-07 00:00:00",
            "origin_end": "2026-01-09 00:00:00", "low": 104.0, "high": 111.0,
            "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        }
        with self.assertLogs("services.vision_review", level="ERROR") as captured:
            with self.assertRaisesRegex(ValueError, "confidence"):
                review_chart_with_vision(
                    b"chart", zone=zone, groq_api_key="GROQ_API_KEY_SECRET",
                )
        logged = "\\n".join(captured.output)
        self.assertIn('"confidence"', logged)
        self.assertIn('"type": "str"', logged)
        self.assertNotIn("PRIVATE_EVIDENCE_VALUE", logged)
        self.assertNotIn("DO_NOT_LOG_THIS_SECRET", logged)
        self.assertNotIn("GROQ_API_KEY_SECRET", logged)

    def test_invalid_confidence_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_visual_result({
                "departure": "sharp", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 1.5,
                "evidence": "x", "unknown_reason": "",
            })

    def test_review_requires_an_explicit_candidate_zone(self):
        with self.assertRaisesRegex(ValueError, "candidate zone"):
            review_chart_with_vision(b"image", "test-key")

    def test_candidate_chart_renders_the_complete_multi_candle_origin(self):
        bars = [
            {"time": f"2026-01-{i:02d} 00:00:00", "open": 100+i,
             "high": 104+i, "low": 98+i, "close": 102+i}
            for i in range(1, 25)
        ]
        zone = {
            "created": bars[8]["time"],
            "origin_start": bars[6]["time"],
            "origin_end": bars[8]["time"],
            "low": 104.0, "high": 111.0,
            "tf": "H1", "direction": "DEMAND",
        }
        image = render_candidate_chart(bars, zone)
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))


    def test_approach_window_isolates_last_pre_touch_extreme_to_first_return(self):
        bars = [
            {"time": f"2026-01-01 0{i}:00:00", "open": o, "high": h, "low": l, "close": c}
            for i, (o, h, l, c) in enumerate([
                (100, 101, 99, 100), (100, 103, 101.2, 102),
                (102, 106, 104, 105), (105, 105.5, 103, 104),
                (104, 104.5, 100.2, 100.8), (101, 102, 100, 101),
            ])
        ]
        zone = {"low": 100.0, "high": 101.0, "direction": "DEMAND"}
        self.assertEqual(approach_path_window(bars, zone, 0), (2, 4, "first_return"))

    def test_approach_window_uses_low_extreme_for_supply(self):
        bars = [
            {"time": f"2026-01-01 0{i}:00:00", "open": o, "high": h, "low": l, "close": c}
            for i, (o, h, l, c) in enumerate([
                (110, 111, 109, 110), (110, 109, 107, 108),
                (108, 108.5, 104, 105), (105, 107, 104.5, 106),
                (106, 110.5, 109.5, 110),
            ])
        ]
        zone = {"low": 110.0, "high": 111.0, "direction": "SUPPLY"}
        self.assertEqual(approach_path_window(bars, zone, 0), (2, 4, "first_return"))

    def test_approach_panel_starts_at_base_completion_not_fixed_tail(self):
        self.assertEqual(approach_window_start(8, 180), 8)
        self.assertEqual(approach_window_start(0, 180), 0)
        self.assertEqual(approach_window_start(200, 180), 179)

    @patch("services.vision_review.compose_pdf_reference", return_value=b"combined-reference")
    @patch("services.vision_review.generate_json_with_fallback")
    def test_review_prompt_does_not_collapse_zone_to_one_candle(self, generate, compose):
        generate.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 0.9,
            "evidence": "Complete base is visible.",
            "unknown_reason": "",
        }
        zone = {
            "created": "2026-01-09 00:00:00",
            "origin_start": "2026-01-07 00:00:00",
            "origin_end": "2026-01-09 00:00:00",
            "low": 104.0, "high": 111.0,
            "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        }
        review_chart_with_vision(b"chart", "test-key", zone=zone)
        prompt = generate.call_args.args[0]
        self.assertEqual(generate.call_args.args[1], b"combined-reference")
        self.assertIn("PDF SOURCE EXAMPLES", prompt)
        self.assertIn("CURRENT CANDIDATE CHART", prompt)
        self.assertIn("multiple adjacent base candles", prompt)
        self.assertIn("COMPLETE origin/base zone", prompt)
        self.assertIn("independently inspect the visible base", prompt)
        self.assertNotIn("single final candle immediately before", prompt)

    @patch("services.vision_review.review_chart_with_vision")
    def test_approach_cannot_be_scored_before_price_returns_to_zone(self, review):
        review.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 0.9,
            "evidence": "The move toward the zone looks impulsive.",
            "unknown_reason": "",
        }
        bars = [
            {"time": f"2026-01-01 0{i}:00:00", "open": o,
             "high": h, "low": l, "close": c}
            for i, (o, h, l, c) in enumerate([
                (100, 101, 99, 100), (101, 104, 101, 103),
                (103, 108, 102, 107), (107, 107.5, 104, 105),
                (105, 106, 103, 104),
            ])
        ]
        zone = {
            "created": bars[0]["time"], "origin_start": bars[0]["time"],
            "origin_end": bars[0]["time"], "low": 99.0, "high": 100.0,
            "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        }
        result = assess_candidate(bars, zone)
        self.assertEqual(result["approach"], "uncertain")
        self.assertIn("not yet completed a return", result["unknown_reason"])

    @patch("services.vision_review.compose_pdf_reference", return_value=b"combined-reference")
    @patch("services.vision_review.generate_json_with_fallback")
    def test_approach_prompt_uses_7_or_8_as_visual_reference_not_exact_gate(self, generate, compose):
        generate.return_value = {
            "departure": "sharp", "approach": "fast",
            "zone_readability": "clear", "zone_boundary_agreement": "agree", "confidence": 0.9,
            "evidence": "Steep impulsive return.",
            "unknown_reason": "",
        }
        zone = {
            "created": "2026-01-09 00:00:00",
            "origin_start": "2026-01-07 00:00:00",
            "origin_end": "2026-01-09 00:00:00",
            "low": 104.0, "high": 111.0,
            "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        }
        review_chart_with_vision(b"chart", "test-key", zone=zone)
        prompt = generate.call_args.args[0]
        self.assertIn("not a strict geometric template", prompt)
        self.assertIn("approach MUST be uncertain", prompt)

    def test_original_pdf_visual_examples_are_composed_with_candidate(self):
        self.assertTrue(REFERENCE_IMAGE.is_file())
        chart = render_candidate_chart(
            [{"time": f"2026-01-{i:02d} 00:00:00", "open": 100+i,
              "high": 104+i, "low": 98+i, "close": 102+i}
             for i in range(1, 25)],
            {"created": "2026-01-09 00:00:00", "origin_start": "2026-01-07 00:00:00",
             "origin_end": "2026-01-09 00:00:00", "low": 104, "high": 111,
             "tf": "H1", "direction": "DEMAND"},
        )
        combined = compose_pdf_reference(chart)
        self.assertEqual(combined[:8], bytes((137, 80, 78, 71, 13, 10, 26, 10)))
        with __import__("PIL.Image", fromlist=["Image"]).open(__import__("io").BytesIO(combined)) as image:
            self.assertGreater(image.height, 700)
            self.assertGreaterEqual(image.width, 800)

    def test_reference_is_loaded_from_repository(self):
        reference = load_strategy_reference()
        self.assertIn("9–10", reference)
        self.assertIn("زيارة", reference)


    def test_groq_second_pass_prompt_contains_only_compact_six_criterion_rules(self):
        prompt = build_groq_second_pass_prompt({"departure": "sharp"})
        self.assertLess(len(prompt), 3000)
        for key in ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach"):
            self.assertIn(key, prompt)
        self.assertIn("UNKNOWN:", prompt)
        self.assertNotIn("STRATEGY_REFERENCE.md", prompt)
        self.assertNotIn("LABELLED PDF VISUAL EXAMPLES", prompt)

    def test_groq_image_is_candidate_only_and_bounded_without_upscaling(self):
        source = render_candidate_chart(
            [{"time": f"2026-01-{i:02d} 00:00:00", "open": 100+i,
              "high": 104+i, "low": 98+i, "close": 102+i}
             for i in range(1, 25)],
            {"created": "2026-01-09 00:00:00", "origin_start": "2026-01-07 00:00:00",
             "origin_end": "2026-01-09 00:00:00", "low": 104, "high": 111,
             "tf": "H1", "direction": "DEMAND"},
            groq_optimized=True,
        )
        prepared = prepare_groq_review_image(source)
        with Image.open(__import__("io").BytesIO(prepared)) as image:
            self.assertLessEqual(image.width, 1088)
            self.assertLessEqual(image.height, 816)
            self.assertGreater(image.width, 700)
            self.assertGreater(image.height, 500)
            from services.groq_http import estimate_groq_input_tokens, MAX_GROQ_INPUT_TOKENS
            prompt = build_groq_second_pass_prompt({"departure": "sharp"})
            self.assertLessEqual(
                estimate_groq_input_tokens(prompt, prepared), MAX_GROQ_INPUT_TOKENS
            )

    def test_classification_wrappers_are_safely_unwrapped_before_strict_enum_validation(self):
        result = validate_visual_result({
            "departure": {"label": "sharp"}, "approach": {"classification": "fast"},
            "zone_readability": {"value": "clear"},
            "zone_boundary_agreement": {"zone_boundary_agreement": "agree"},
            "confidence": 0.9, "evidence": "Visible chart evidence.", "unknown_reason": "",
        })
        self.assertEqual(result["departure"], "sharp")
        self.assertEqual(result["approach"], "fast")
        self.assertEqual(result["zone_readability"], "clear")
        self.assertEqual(result["zone_boundary_agreement"], "agree")

    def test_malformed_departure_object_fails_with_value_error_not_unhashable_type(self):
        with self.assertRaisesRegex(ValueError, "invalid departure classification"):
            validate_visual_result({
                "departure": {"unexpected": "sharp"}, "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree",
                "confidence": 0.9, "evidence": "x", "unknown_reason": "",
            })

    def test_non_literal_departure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid departure classification"):
            validate_visual_result({
                "departure": "impulsive", "approach": "fast",
                "zone_readability": "clear", "zone_boundary_agreement": "agree",
                "confidence": 0.9, "evidence": "x", "unknown_reason": "",
            })

    @patch("services.vision_review.prepare_groq_review_image", return_value=b"chart")
    @patch("services.vision_review.generate_groq_json")
    def test_groq_prompt_requires_exact_literal_classification_strings(self, generate, prepare):
        keys = ("departure", "risk_reward", "multi_timeframe", "visits", "duration", "approach")
        generate.return_value = {
            "departure": "sharp", "approach": "fast", "zone_readability": "clear",
            "zone_boundary_agreement": "agree", "criteria": {key: None for key in keys},
            "criterion_evidence": {key: "" for key in keys},
            "criterion_unknown_reason": {key: "Not visible" for key in keys},
            "confidence": 0.8, "evidence": "Chart", "unknown_reason": "",
        }
        zone = {
            "created": "2026-01-09 00:00:00", "origin_start": "2026-01-07 00:00:00",
            "origin_end": "2026-01-09 00:00:00", "low": 104.0, "high": 111.0,
            "tf": "H1", "direction": "DEMAND", "departure": "sharp",
        }
        review_chart_with_vision(b"chart", "test-key", zone=zone, groq_api_key="groq-key")
        prompt = generate.call_args.args[0]
        self.assertIn('departure in ["sideways", "diagonal", "sharp", "uncertain"]', prompt)
        self.assertIn('approach in ["fast", "diagonal", "sideways", "uncertain"]', prompt)
        self.assertIn("MUST be plain strings", prompt)
        self.assertIn("Never wrap a classification in an object", prompt)
        self.assertIn("confidence is optional descriptive metadata", prompt)
        self.assertIn("criterion_evidence and criterion_unknown_reason MUST each be objects", prompt)
        self.assertIn("DURATION: Always null in AI output", prompt)
        self.assertIn("Only code may score from actual closed D1+H4 OHLC together", prompt)


if __name__ == "__main__":
    unittest.main()


class M15ApproachPathTests(unittest.TestCase):
    def test_m15_path_detects_fast_return_hidden_inside_h1_candle(self):
        from services.vision_review import m15_approach_path_window
        zone = {
            "direction": "DEMAND", "low": 100.0, "high": 101.0,
            "tf": "H1", "origin_end": "2026-10-27 02:00:00",
            "origin_end_close": "2026-10-27 03:00:00",
        }
        bars = [
            {"time": "2026-10-27 03:00:00", "low": 102.0, "high": 103.0},
            {"time": "2026-10-27 03:15:00", "low": 103.0, "high": 104.0},
            {"time": "2026-10-27 03:30:00", "low": 100.5, "high": 102.0},
        ]
        path, departure, returned, state = m15_approach_path_window(bars, zone)
        self.assertEqual(state, "first_return")
        self.assertEqual(departure, 0)
        self.assertEqual(returned, 2)
