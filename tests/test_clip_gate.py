#!/usr/bin/env python3
"""Focused unit tests for clip_gate.py (pure stdlib, no third-party deps).

Run from anywhere, with or without site-packages:

    python3 tests/test_clip_gate.py
    python3 -S tests/test_clip_gate.py

Prints ``ALL PASS (N tests)`` and exits 0 when everything passes.
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import clip_gate as G  # noqa: E402


def _clean_card(**extra):
    """A card with every check satisfied."""
    card = {
        "clip_id": "c01",
        "prompt": "he lunges forward, blade still sweeping down as the frame cuts",
        "rule_lines": ["one line only"],
        "has_contact": True,
        "victim_reaction": "head snaps back, torso folds, staggers two steps",
        "start_frame_anchors_checked": True,
    }
    card.update(extra)
    return card


def _rules(result, bucket):
    return [item["rule"] for item in result.get(bucket, [])]


class TestFreezeEndPhrasing(unittest.TestCase):
    def test_korean_end_freeze_phrases_warn_with_rewrite_hint(self):
        for phrase in ("뻗은 채", "멈춘 채", "유지한 채", "버틴다"):
            card = _clean_card(prompt=f"그는 검을 {phrase} 서 있다")
            res = G.check_clip_card(card)
            self.assertTrue(res["passed"])
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_freeze_end_phrasing"]
            self.assertEqual(len(warns), 1, phrase)
            self.assertIn(phrase, warns[0]["detail"])
            self.assertIn("동작 도중", warns[0]["fix"])
            self.assertEqual(res["checks"]["freeze_end_phrasing"], "warning")

    def test_english_end_freeze_phrases_case_insensitive(self):
        for phrase in ("holding the pose", "Holds the pose", "frozen at",
                       "Stay still"):
            card = _clean_card(prompt=f"the sword arm is {phrase} as the shot ends")
            res = G.check_clip_card(card)
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_freeze_end_phrasing"]
            self.assertEqual(len(warns), 1, phrase)
            self.assertEqual(warns[0]["lang"], "en")
            self.assertIn("mid-motion", warns[0]["fix"])

    def test_mid_motion_prompt_clean(self):
        res = G.check_clip_card(_clean_card())
        self.assertFalse([w for w in res.get("warnings", [])
                          if w["rule"] == "clip_freeze_end_phrasing"])
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "pass")

    def test_no_prompt_text_is_skipped_not_warned(self):
        card = _clean_card()
        card.pop("prompt")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_custom_and_ignored_phrases(self):
        card = _clean_card(prompt="he freezes in place at the end")
        opts = {"ignore_freeze_phrases": ["frozen in place"]}
        res = G.check_clip_card(card, options=opts)
        self.assertEqual(res["counts"]["warnings"], 0)
        opts2 = {"freeze_phrases": ["stands tall"]}
        res2 = G.check_clip_card(_clean_card(prompt="he stands tall"),
                                 options=opts2)
        self.assertIn("clip_freeze_end_phrasing", _rules(res2, "warnings"))


class TestSingleRuleAndVictimReaction(unittest.TestCase):
    def test_three_rule_lines_on_one_clip_warns(self):
        card = _clean_card(rule_lines=["grip low", "step in", "follow through"])
        res = G.check_clip_card(card)
        self.assertTrue(res["passed"])
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_single_rule_overflow"]
        self.assertEqual(len(warns), 1)
        self.assertIn("3 skill rule lines", warns[0]["detail"])
        self.assertEqual(res["checks"]["single_rule"], "warning")

    def test_two_rule_lines_and_configurable_max(self):
        card = _clean_card(rule_lines=["a", "b"])
        self.assertEqual(G.check_clip_card(card)["counts"]["warnings"], 0)
        three = _clean_card(rule_lines="a\nb\nc\n")
        res = G.check_clip_card(three, options={"max_rules_per_clip": 3})
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_contact_without_victim_reaction_warns(self):
        card = _clean_card()
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_victim_reaction_missing"]
        self.assertEqual(len(warns), 1)
        self.assertIn("victim_reaction", warns[0]["detail"])
        self.assertEqual(res["checks"]["victim_reaction"], "warning")

    def test_per_event_reaction_satisfies(self):
        card = _clean_card()
        card.pop("victim_reaction")
        card.pop("has_contact")
        card["events"] = [
            {"type": "hit", "target": "zombie",
             "victim_reaction": "head snaps back"},
            {"type": "step", "actor": "hero"},
        ]
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["victim_reaction"], "pass")

    def test_contact_event_missing_reaction_warns(self):
        card = _clean_card()
        card.pop("victim_reaction")
        card.pop("has_contact")
        card["events"] = [{"type": "kick", "target": "zombie"}]
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_victim_reaction_missing"]
        self.assertEqual(len(warns), 1)
        self.assertIn("kick", warns[0]["detail"])

    def test_has_contact_true_without_events_warns(self):
        card = _clean_card(has_contact=True)
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        self.assertIn("clip_victim_reaction_missing", _rules(res, "warnings"))

    def test_non_contact_events_need_no_reaction(self):
        card = _clean_card()
        card.pop("victim_reaction")
        card.pop("has_contact")
        card["events"] = [{"type": "walk"}, "jump"]
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)


class TestStartFrameAnchors(unittest.TestCase):
    def test_missing_anchor_flag_warns(self):
        card = _clean_card()
        card.pop("start_frame_anchors_checked")
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_start_frame_anchors_unchecked"]
        self.assertEqual(len(warns), 1)
        for word in ("sash", "belt", "garment", "weapon"):
            self.assertIn(word, warns[0]["detail"])
        self.assertEqual(res["checks"]["start_frame_anchors"], "warning")

    def test_true_and_full_dict_and_list_pass(self):
        for value in (True,
                      {"sash": True, "belt": True, "garment_ends": True,
                       "weapon_grip": True},
                      ["sash", "belt", "garment_ends", "weapon_grip"],
                      ["띠", "벨트", "옷자락", "무기그립"]):
            res = G.check_clip_card(
                _clean_card(start_frame_anchors_checked=value))
            self.assertEqual(res["counts"]["warnings"], 0, value)
            self.assertEqual(res["checks"]["start_frame_anchors"], "pass")

    def test_partial_dict_reports_missing_anchors(self):
        res = G.check_clip_card(_clean_card(
            start_frame_anchors_checked={"sash": True, "belt": True}))
        warn = [w for w in res["warnings"]
                if w["rule"] == "clip_start_frame_anchors_unchecked"][0]
        self.assertEqual(warn["missing_anchors"], ["garment_ends",
                                                   "weapon_grip"])

    def test_require_option_promotes_to_error(self):
        card = _clean_card()
        card.pop("start_frame_anchors_checked")
        res = G.check_clip_card(card,
                                options={"require_start_frame_anchors": True})
        self.assertFalse(res["passed"])
        errs = [e for e in res["errors"]
                if e["rule"] == "clip_start_frame_anchors_unchecked"]
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["severity"], "error")


class TestSeamContinuity(unittest.TestCase):
    def test_missing_start_frame_ref_warns_when_prev_clip_id(self):
        res = G.check_clip_card(_clean_card(prev_clip_id="c01"))
        self.assertIn("clip_seam_start_frame_missing", _rules(res, "warnings"))
        self.assertEqual(res["checks"]["seam_continuity"], "warning")

    def test_override_reason_records_override_instead_of_warning(self):
        res = G.check_clip_card(_clean_card(
            prev_clip_id="c01", override_reason="intentional time jump"))
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["counts"]["overrides"], 1)
        self.assertEqual(res["overrides"][0]["reason"],
                         "intentional time jump")
        self.assertEqual(res["overrides"][0]["clip_id"], "c01")
        self.assertEqual(res["checks"]["seam_continuity"], "override")
        self.assertTrue(res["passed"])

    def test_matching_prev_end_frame_ref_passes(self):
        for ref in ("frames/c01_end.png",
                    {"clip_id": "c01", "frame": "end"},
                    {"ref": "c01_end.png", "from_clip": "c01"},
                    "c01_end.png"):
            res = G.check_clip_card(
                _clean_card(prev_clip_id="c01", start_frame_ref=ref),
                prev_end_frame_ref="frames/c01_end.png")
            self.assertEqual(res["counts"]["warnings"], 0, ref)
            self.assertEqual(res["checks"]["seam_continuity"], "pass")

    def test_mismatched_start_frame_ref_warns(self):
        res = G.check_clip_card(
            _clean_card(prev_clip_id="c01",
                        start_frame_ref="frames/c02_start.png"),
            prev_end_frame_ref="frames/c01_end.png")
        warn = [w for w in res["warnings"]
                if w["rule"] == "clip_seam_start_frame_mismatch"]
        self.assertEqual(len(warn), 1)
        self.assertIn("c02_start.png", warn[0]["detail"])

    def test_mismatch_with_override_reason_is_recorded(self):
        res = G.check_clip_card(_clean_card(
            prev_clip_id="c01", start_frame_ref="frames/c02_start.png",
            override_reason="hard cut to new location"))
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["overrides"][0]["rule"],
                         "clip_seam_start_frame_mismatch")

    def test_cards_chain_uses_previous_end_frame_ref(self):
        c1 = _clean_card(clip_id="c01", end_frame_ref="frames/c01_end.png")
        c2 = _clean_card(clip_id="c02", prev_clip_id="c01",
                         start_frame_ref="frames/c01_end.png",
                         end_frame_ref="frames/c02_end.png")
        c3 = _clean_card(clip_id="c03", prev_clip_id="c02",
                         start_frame_ref="frames/c02_end.png")
        res = G.check_clip_cards([c1, c2, c3])
        self.assertEqual(res["schema"], "clip-gate/1")
        self.assertEqual(res["mode"], "cards")
        self.assertTrue(res["passed"], res.get("warnings"))
        self.assertEqual(res["counts"]["cards"], 3)
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_cards_chain_flags_broken_seam(self):
        c1 = _clean_card(clip_id="c01", end_frame_ref="frames/c01_end.png")
        c2 = _clean_card(clip_id="c02", prev_clip_id="c01",
                         start_frame_ref="frames/c01_start.png")
        res = G.check_clip_cards([c1, c2])
        self.assertIn("clip_seam_start_frame_mismatch",
                      _rules(res, "warnings"))
        self.assertFalse(res["cards"][0]["passed"] is False)  # c1 clean
        self.assertEqual(res["warnings"][0]["clip_id"], "c02")


class TestLipSyncReview(unittest.TestCase):
    def test_no_dialogue_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["lip_sync_review"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_has_dialogue_emits_non_blocking_checklist_warning(self):
        res = G.check_clip_card(_clean_card(has_dialogue=True))
        self.assertTrue(res["passed"])  # non-blocking
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_lip_sync_review"]
        self.assertEqual(len(warns), 1)
        for name in ("post_dialogue_mouth_closed", "eyeline_matched",
                     "full_speed_cut_review"):
            self.assertIn(name, warns[0]["detail"])
        self.assertEqual(warns[0]["missing_review"],
                         ["post_dialogue_mouth_closed", "eyeline_matched",
                          "full_speed_cut_review"])
        self.assertIn("full speed", warns[0]["detail"])

    def test_checked_flags_pass(self):
        res = G.check_clip_card(_clean_card(
            has_dialogue=True, post_dialogue_mouth_closed=True,
            eyeline_matched=True, full_speed_cut_review=True))
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["lip_sync_review"], "pass")

    def test_nested_review_dict_and_partial_flags(self):
        res = G.check_clip_card(_clean_card(
            dialogue="한 치가 짧게 말한다",
            lip_sync_review={"post_dialogue_mouth_closed": True,
                             "eyeline_matched": False}))
        warn = [w for w in res["warnings"]
                if w["rule"] == "clip_lip_sync_review"][0]
        self.assertEqual(warn["missing_review"],
                         ["eyeline_matched", "full_speed_cut_review"])


class TestConfigurableOverrides(unittest.TestCase):
    def test_override_by_rule_and_check_name_waives_warning(self):
        card = _clean_card(prompt="그는 검을 뻗은 채 서 있다",
                           overrides={"clip_freeze_end_phrasing":
                                      "stylized title-card freeze hold"})
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["counts"]["overrides"], 1)
        self.assertEqual(res["overrides"][0]["rule"],
                         "clip_freeze_end_phrasing")
        self.assertTrue(res["passed"])
        # by check name + waiver list + options
        card2 = _clean_card(prompt="holding the pose")
        res2 = G.check_clip_card(
            card2,
            options={"waivers": [{"check": "freeze_end_phrasing",
                                  "reason": "intentional poster frame"}]})
        self.assertEqual(res2["checks"]["freeze_end_phrasing"], "override")
        self.assertEqual(res2["counts"]["warnings"], 0)

    def test_blank_override_reason_is_not_honored(self):
        card = _clean_card(prompt="그는 검을 뻗은 채 서 있다",
                           overrides={"clip_freeze_end_phrasing": "  "})
        res = G.check_clip_card(card)
        self.assertIn("clip_freeze_end_phrasing", _rules(res, "warnings"))

    def test_checks_off_and_severity_and_strict(self):
        bad = _clean_card(prompt="뻗은 채", rule_lines=["a", "b", "c"])
        off = G.check_clip_card(
            bad, options={"checks": {"freeze_end_phrasing": False,
                                     "single_rule": "off"}})
        self.assertEqual(off["checks"]["freeze_end_phrasing"], "off")
        self.assertEqual(off["checks"]["single_rule"], "off")
        self.assertEqual(off["counts"]["warnings"], 0)

        err = G.check_clip_card(
            bad, options={"severity": {"clip_freeze_end_phrasing": "error"}})
        self.assertFalse(err["passed"])
        self.assertIn("clip_freeze_end_phrasing", _rules(err, "errors"))

        strict = G.check_clip_card(bad, options={"strict": True})
        self.assertFalse(strict["passed"])
        self.assertEqual(strict["counts"]["warnings"], 0)
        self.assertEqual(strict["counts"]["errors"], 2)

    def test_result_shape_and_checks_keys(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["schema"], "clip-gate/1")
        self.assertEqual(res["tool"], "film-pipeline")
        self.assertTrue(res["passed"])
        self.assertEqual(res["clip_id"], "c01")
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        self.assertIn("limit", res)
        json.dumps(res)  # JSON-serialisable

    def test_invalid_inputs_raise(self):
        with self.assertRaises(TypeError):
            G.check_clip_card("not a card")
        with self.assertRaises(TypeError):
            G.check_clip_card(_clean_card(), options="strict")
        with self.assertRaises(TypeError):
            G.check_clip_cards({"clip_id": "c01"})


class TestPipelineAndServerWiring(unittest.TestCase):
    def test_pipeline_wrapper_single_and_cards(self):
        import pipeline as P
        res = P.clip_gate_check(_clean_card(prompt="뻗은 채"))
        self.assertEqual(res["schema"], "clip-gate/1")
        self.assertIn("clip_freeze_end_phrasing", _rules(res, "warnings"))
        cards = P.clip_gate_check([
            _clean_card(clip_id="c01", end_frame_ref="c01_end.png"),
            _clean_card(clip_id="c02", prev_clip_id="c01",
                        start_frame_ref="c01_end.png"),
        ])
        self.assertEqual(cards["mode"], "cards")
        self.assertTrue(cards["passed"])
        with self.assertRaises(ValueError):
            P.clip_gate_check(None)

    def test_server_tool_when_mcp_available(self):
        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertIn("clip_gate_check", names)
            tool = next(t for t in tools if t.name == "clip_gate_check")
            self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": {"clip_id": "c01", "has_dialogue": True,
                          "start_frame_anchors_checked": True},
                 "options": {"disabled": ["freeze_end_phrasing"]}})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertTrue(body["passed"])
            self.assertEqual(body["checks"]["lip_sync_review"], "warning")

        asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
