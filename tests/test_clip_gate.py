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


class TestStackedCameraMoves(unittest.TestCase):
    def test_static_plus_move_warns(self):
        for prompt in ("static wide shot, slow push-in toward the sword",
                       "static shot, the camera pans right across the field",
                       "camera stays static while zooming in on the blade",
                       "locked-off camera that orbits the duel pair",
                       "고정 카메라, 카메라가 천천히 다가간다"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertTrue(res["passed"], prompt)  # non-blocking
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_stacked_camera_moves"]
            self.assertEqual(len(warns), 1, prompt)
            self.assertIn("static", warns[0]["detail"])
            self.assertEqual(res["checks"]["stacked_camera_moves"], "warning")

    def test_stacked_family_moves_warn(self):
        res = G.check_clip_card(
            _clean_card(prompt="the camera pans right as it orbits him"))
        warn = [w for w in res["warnings"]
                if w["rule"] == "clip_stacked_camera_moves"][0]
        self.assertIn("stacked camera moves", warn["detail"])
        self.assertEqual(warn["families"], ["orbit", "pan"])

    def test_opposite_moves_warn(self):
        for prompt in ("camera pans left then pans right",
                       "zoom in, then zoom out on the face",
                       "tilt up the tower, tilt down to the feet"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_stacked_camera_moves"]
            self.assertEqual(len(warns), 1, prompt)
            self.assertIn("opposite moves", warns[0]["detail"])

    def test_single_move_and_allowed_compounds_pass(self):
        for prompt in ("static tripod shot, he stands in the rain",
                       "slow push-in toward the sword",
                       "the camera orbits the pair",
                       "slow push-in while zooming out (dolly zoom)",
                       "a tracking shot panning with the runner"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["stacked_camera_moves"], "pass",
                             (prompt, res.get("warnings")))
            self.assertEqual(res["counts"]["warnings"], 0, prompt)

    def test_camera_field_and_missing_text(self):
        res = G.check_clip_card(_clean_card(prompt="slow push-in",
                                            camera="static"))
        self.assertIn("clip_stacked_camera_moves", _rules(res, "warnings"))
        card = _clean_card()
        card.pop("prompt")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["stacked_camera_moves"], "skipped")

    def test_camera_move_override_and_severity(self):
        card = _clean_card(prompt="static shot, slow push-in",
                           overrides={"stacked_camera_moves":
                                      "deliberate snap-zoom gag"})
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["stacked_camera_moves"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        err = G.check_clip_card(_clean_card(prompt="static shot, slow push-in"),
                                options={"severity":
                                         {"clip_stacked_camera_moves": "error"}})
        self.assertFalse(err["passed"])


class TestUnattributedQuoteDialogue(unittest.TestCase):
    def test_unattributed_quotes_warn(self):
        for prompt in ('He shouts "Run!" and leaps',
                       '“Don\'t move,” she whispers',
                       '「가지 마」 하는 그녀',
                       '"Run!" the girl says'):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertTrue(res["passed"], prompt)
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_unattributed_quote_dialogue"]
            self.assertEqual(len(warns), 1, prompt)
            self.assertEqual(res["checks"]["unattributed_quote_dialogue"],
                             "warning")
            self.assertIn("quote", warns[0]["detail"])

    def test_attributed_quotes_pass(self):
        for prompt in ('Kai shouts "Run!"',
                       '@한치: "여기서 물러서라"',
                       '한치가 "가지 마"라고 속삭인다',
                       'Kai: "Wait."',
                       '한 치가 "영준" 하고 외쳤다'):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["unattributed_quote_dialogue"],
                             "pass", (prompt, res.get("warnings")))
            self.assertEqual(res["counts"]["warnings"], 0, prompt)

    def test_card_speaker_attributes_quotes(self):
        res = G.check_clip_card(_clean_card(prompt='He shouts "Run!"',
                                           speaker="@kai"))
        self.assertEqual(res["checks"]["unattributed_quote_dialogue"], "pass")
        res2 = G.check_clip_card(_clean_card(prompt='"Run!"',
                                            cast=["Kai", "Mira"]))
        self.assertEqual(res2["counts"]["warnings"], 0)

    def test_no_quotes_or_non_dialogue_quotes_pass(self):
        for prompt in ("he lunges forward silently",
                       'the sign says "EXIT"',
                       "a shirt reads 'NO ENTRY'"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["unattributed_quote_dialogue"],
                             "pass", prompt)
        card = _clean_card()
        card.pop("prompt")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["unattributed_quote_dialogue"],
                         "skipped")

    def test_quote_override(self):
        card = _clean_card(prompt='He shouts "Run!"',
                           overrides={"clip_unattributed_quote_dialogue":
                                      "silent film title card"})
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["counts"]["overrides"], 1)


class TestI2vStillRedescription(unittest.TestCase):
    STILL = ("A woman with long black hair, brown eyes, wearing a red coat "
             "and blue scarf, standing in a snowy alley at night with brick "
             "buildings")
    MOTION = ("She turns toward the camera, coat tails swinging as she steps "
              "forward; the camera pushes in")

    def test_i2v_still_description_warns(self):
        for card in (_clean_card(prompt=self.STILL, mode="i2v"),
                     _clean_card(prompt=self.STILL, i2v=True)):
            res = G.check_clip_card(card)
            self.assertTrue(res["passed"])
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_i2v_still_redescription"]
            self.assertEqual(len(warns), 1)
            self.assertGreaterEqual(warns[0]["static_terms"], 3)
            self.assertEqual(warns[0]["motion_terms"], 0)
            self.assertEqual(res["checks"]["i2v_still_redescription"],
                             "warning")

    def test_i2v_motion_focused_prompt_passes(self):
        res = G.check_clip_card(_clean_card(prompt=self.MOTION, mode="i2v"))
        self.assertEqual(res["checks"]["i2v_still_redescription"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_not_i2v_is_skipped(self):
        res = G.check_clip_card(_clean_card(prompt=self.STILL))
        self.assertEqual(res["checks"]["i2v_still_redescription"],
                         "skipped")
        res2 = G.check_clip_card(_clean_card(prompt=self.STILL, mode="t2v"))
        self.assertEqual(res2["checks"]["i2v_still_redescription"],
                         "skipped")
        res3 = G.check_clip_card(_clean_card(prompt=self.STILL, mode="t2v"),
                                 options={"mode": "i2v"})
        self.assertEqual(res3["checks"]["i2v_still_redescription"],
                         "warning")

    def test_thresholds_configurable_and_override(self):
        res = G.check_clip_card(
            _clean_card(prompt=self.STILL, mode="i2v"),
            options={"i2v_min_static_terms": 20})
        self.assertEqual(res["checks"]["i2v_still_redescription"], "pass")
        res2 = G.check_clip_card(
            _clean_card(prompt=self.STILL, mode="i2v",
                        overrides={"clip_i2v_still_redescription":
                                   "start frame is a rough blockout"}))
        self.assertEqual(res2["counts"]["warnings"], 0)
        self.assertEqual(res2["checks"]["i2v_still_redescription"],
                         "override")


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


class TestRefAlignmentVfxAftermathAnchor(unittest.TestCase):
    def test_midfight_vfx_pile_warns_non_blocking(self):
        card = _clean_card(
            beat="midfight",
            prompt=("he slashes twice while lightning and a glowing aura flare "
                    "around the blade, dust kicking up"))
        res = G.check_clip_card(card)
        self.assertTrue(res["passed"])  # non-blocking
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_excessive_vfx_in_midfight"]
        self.assertEqual(len(warns), 1)
        self.assertEqual(res["checks"]["excessive_vfx_in_midfight"],
                         "warning")
        self.assertIn("lightning", warns[0]["vfx_terms"])
        self.assertIn("dust", warns[0]["grounded_terms"])
        self.assertIn("mid-fight", warns[0]["detail"])

    def test_vfx_at_transition_beat_is_exempt(self):
        card = _clean_card(
            beat="power_up transition",
            prompt="lightning aura flares at the power-up beat; cut to his face")
        res = G.check_clip_card(card)
        self.assertFalse([w for w in res.get("warnings", [])
                          if w["rule"] == "clip_excessive_vfx_in_midfight"])
        self.assertEqual(res["checks"]["excessive_vfx_in_midfight"], "pass")

    def test_grounded_midfight_physics_passes(self):
        card = _clean_card(
            beat="midfight",
            prompt="he slashes twice, dust and leaves kicking up, sleeves trailing")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["excessive_vfx_in_midfight"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_midfight_vfx_can_be_disabled(self):
        card = _clean_card(beat="midfight",
                           prompt="a lightning beam hits the blade")
        res = G.check_clip_card(
            card, options={"checks": {"excessive_vfx_in_midfight": "off"}})
        self.assertEqual(res["checks"]["excessive_vfx_in_midfight"], "off")

    def test_high_impact_without_aftermath_warns(self):
        card = _clean_card(
            prompt="he slashes through the enemy, the blade sweeps across the frame",
            has_contact=True)
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_missing_aftermath_or_payoff"]
        self.assertEqual(len(warns), 1)
        self.assertEqual(res["checks"]["missing_aftermath_or_payoff"],
                         "warning")
        self.assertIn("aftermath", warns[0]["detail"])

    def test_aftermath_terms_satisfy_payoff(self):
        card = _clean_card(
            prompt=("he slashes through the enemy, debris and dust settle, "
                    "the enemy staggers back and rises"),
            has_contact=True)
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["missing_aftermath_or_payoff"], "pass")
        self.assertNotIn("clip_missing_aftermath_or_payoff",
                         _rules(res, "warnings"))

    def test_ending_hook_exempts_aftermath(self):
        card = _clean_card(
            prompt="the final flash swallows the frame as the shot cuts",
            has_contact=True, ending_hook=True)
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["missing_aftermath_or_payoff"], "pass")
        self.assertNotIn("clip_missing_aftermath_or_payoff",
                         _rules(res, "warnings"))

    def test_non_impact_beat_needs_no_aftermath(self):
        card = _clean_card(prompt="he walks down the corridor as the frame cuts",
                           has_contact=False)
        card.pop("victim_reaction")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["missing_aftermath_or_payoff"], "pass")

    def test_phase_transition_without_reaction_anchor_warns(self):
        card = _clean_card(beat="phase transition",
                           prompt="the camera pushes in as he raises the sword")
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_missing_reaction_anchor"]
        self.assertEqual(len(warns), 1)
        self.assertEqual(res["checks"]["missing_reaction_anchor"], "warning")
        self.assertIn("reaction", warns[0]["detail"])

    def test_reaction_anchor_face_or_field_passes(self):
        res = G.check_clip_card(_clean_card(
            beat="phase transition",
            prompt="the camera pushes in, then cut to his face, eyes narrow"))
        self.assertEqual(res["checks"]["missing_reaction_anchor"], "pass")
        res2 = G.check_clip_card(_clean_card(
            beat="escalation", prompt="the camera pushes in as he raises the sword",
            reaction_anchor="eye close-up on the ignition"))
        self.assertEqual(res2["checks"]["missing_reaction_anchor"], "pass")
        self.assertEqual(res2["counts"]["warnings"], 0)

    def test_no_transition_no_anchor_warning(self):
        res = G.check_clip_card(_clean_card(
            prompt="he slashes twice, dust kicking up"))
        self.assertEqual(res["checks"]["missing_reaction_anchor"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)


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
