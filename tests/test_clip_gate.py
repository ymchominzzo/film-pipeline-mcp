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
        # #0.5 ACTION_SPEED_NATURAL: action cards carry a natural 1.0–1.35× speed
        "playback_speed_x": 1.25,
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


class TestWorldLockAndActionSpeedNatural(unittest.TestCase):
    """#0 WORLD_LOCK (entity_lock_missing) + #0.5 ACTION_SPEED_NATURAL."""

    def _no_lock_card(self, **extra):
        # clean base (playback_speed_x=1.25 kept), just no entity lock fields
        return _clean_card(**extra)

    # --- #0 WORLD_LOCK: entity_lock_missing ---------------------------

    def test_multi_shot_seq_index_without_lock_warns(self):
        for field, value in (("seq_index", 2), ("shot_index", 1),
                             ("multi_shot", True)):
            card = self._no_lock_card(**{field: value})
            res = G.check_clip_card(card)
            self.assertTrue(res["passed"])  # non-blocking warning
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_entity_lock_missing"]
            self.assertEqual(len(warns), 1, field)
            self.assertEqual(res["checks"]["entity_lock_missing"],
                             "warning")
            self.assertIn("entity_lock", warns[0]["detail"])
            self.assertIn("prev_end_frame", warns[0]["detail"])

    def test_multi_shot_with_any_lock_field_passes(self):
        for field, value in (("entity_lock", "hero_world_anchor"),
                             ("entity_lock", {"entities": ["hero", "z1"]}),
                             ("anchor_frame", "master_anchor.png"),
                             ("prev_end_frame", "s01_end.png"),
                             ("prev_end_frame_ref", "s01_end.png"),
                             ("start_frame_ref", "s01_end.png")):
            card = self._no_lock_card(seq_index=2, **{field: value})
            res = G.check_clip_card(card)
            self.assertEqual(res["checks"]["entity_lock_missing"], "pass",
                             field)
            self.assertEqual(res["counts"]["warnings"], 0, field)

    def test_single_cut_without_t2v_is_skipped(self):
        res = G.check_clip_card(self._no_lock_card())
        self.assertEqual(res["checks"]["entity_lock_missing"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_standalone_t2v_on_action_cut_warns(self):
        for mode in ("t2v", "text_to_video", "T2V"):
            card = self._no_lock_card(mode=mode)
            res = G.check_clip_card(card)
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_entity_lock_missing"]
            self.assertEqual(len(warns), 1, mode)
            self.assertEqual(res["checks"]["entity_lock_missing"],
                             "warning")
            self.assertIn("t2v", warns[0]["detail"])

    def test_t2v_on_multi_shot_warns_even_with_lock(self):
        card = self._no_lock_card(seq_index=3, entity_lock="hero_anchor",
                                  generation_mode="t2v")
        res = G.check_clip_card(card)
        self.assertIn("clip_entity_lock_missing",
                      _rules(res, "warnings"))

    def test_i2v_chained_generation_mode_is_not_t2v(self):
        card = self._no_lock_card(seq_index=2, entity_lock="hero_anchor",
                                  generation_mode="i2v_chained")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["entity_lock_missing"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_t2v_on_non_action_single_cut_is_skipped(self):
        card = {
            "clip_id": "c09",
            "prompt": "she opens the window and looks at the rain",
            "start_frame_anchors_checked": True,
            "mode": "t2v",
        }
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["entity_lock_missing"], "skipped")

    def test_appearance_prop_flow_is_recorded_not_a_lock(self):
        # declared planned change (cumulative_damage / intentional_transform)
        flow = {"mode": "cumulative_damage",
                "notes": "coat tear grows, blade gathers blood"}
        card = self._no_lock_card(seq_index=2,
                                  appearance_prop_flow=flow)
        res = G.check_clip_card(card)
        warns = [w for w in res.get("warnings", [])
                 if w["rule"] == "clip_entity_lock_missing"]
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["appearance_prop_flow"],
                         "cumulative_damage")
        # with a real anchor it passes and the flow field is harmless
        card["entity_lock"] = "hero_world_anchor"
        res2 = G.check_clip_card(card)
        self.assertEqual(res2["checks"]["entity_lock_missing"], "pass")
        self.assertEqual(res2["counts"]["warnings"], 0)
        transform = self._no_lock_card(
            seq_index=2, entity_lock="hero_world_anchor",
            appearance_prop_flow={"mode": "intentional_transform"})
        self.assertEqual(
            G.check_clip_card(transform)["checks"]["entity_lock_missing"],
            "pass")

    def test_entity_lock_override_and_off(self):
        card = self._no_lock_card(seq_index=2)
        res = G.check_clip_card(
            card, options={"overrides": {
                "clip_entity_lock_missing": "deliberate establishing cut"}})
        self.assertEqual(res["checks"]["entity_lock_missing"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        res2 = G.check_clip_card(
            card, options={"checks": {"entity_lock_missing": "off"}})
        self.assertEqual(res2["checks"]["entity_lock_missing"], "off")

    # --- #0.5 ACTION_SPEED_NATURAL: action_speed_too_slow (<1.0) -------

    def test_action_clip_missing_speed_is_natural_not_flagged(self):
        # #0.5 revision: natural generative playback is 1.0–1.35× — a missing
        # playback_speed_x is the natural 1.0× baseline, no longer a warning
        card = self._no_lock_card()
        card.pop("playback_speed_x")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["action_speed_too_slow"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                         "skipped")

    def test_action_clip_below_floor_warns_and_1_0_to_1_35_passes(self):
        for speed in (0.5, 0.8, 0.99):
            res = G.check_clip_card(
                self._no_lock_card(playback_speed_x=speed))
            self.assertEqual(res["checks"]["action_speed_too_slow"],
                             "warning", speed)
            warn = next(w for w in res["warnings"]
                        if w["rule"] == "clip_action_speed_too_slow")
            self.assertEqual(warn["playback_speed_x"], float(speed))
            self.assertIn("1.0–1.35×", warn["detail"])
        for speed in (1.0, 1.15, 1.25, 1.3, 1.35):
            res = G.check_clip_card(
                self._no_lock_card(playback_speed_x=speed))
            self.assertEqual(res["checks"]["action_speed_too_slow"], "pass",
                             speed)
            self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                             "pass", speed)
            self.assertEqual(res["counts"]["warnings"], 0, speed)

    def test_speed_multiplier_alias_and_string_value(self):
        for val, expected in ((1.25, 1.25), ("1.25x", 1.25), ("1.30×", 1.3)):
            card = self._no_lock_card(speed_multiplier=val)
            card.pop("playback_speed_x")  # exercise the alias itself
            res = G.check_clip_card(card)
            self.assertEqual(res["checks"]["action_speed_too_slow"], "pass",
                             val)
            self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                             "pass", val)
            self.assertEqual(res["counts"]["warnings"], 0, val)

    def test_intentional_slowmo_exempts_slow_or_missing_speed(self):
        for extra in ({"playback_speed_x": 1.0, "intentional_slowmo": True},
                      {"playback_speed_x": 0.5,
                       "intentional_slow_motion": True},
                      {"intentional_slowmo": True}):
            res = G.check_clip_card(self._no_lock_card(**extra))
            self.assertEqual(res["checks"]["action_speed_too_slow"], "pass",
                             extra)
            self.assertEqual(res["counts"]["warnings"], 0, extra)

    def test_non_action_clip_without_speed_is_skipped(self):
        card = {"clip_id": "c10",
                "prompt": "she opens the window and looks at the rain",
                "rule_lines": ["one line only"],
                "start_frame_anchors_checked": True}
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["action_speed_too_slow"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_combat_beat_or_contact_flag_counts_as_action(self):
        beat_card = {"clip_id": "c11", "beat": "midfight",
                     "prompt": "he steps in and swings",
                     "rule_lines": ["one line only"],
                     "start_frame_anchors_checked": True,
                     "playback_speed_x": 0.9}
        res = G.check_clip_card(beat_card)
        self.assertEqual(res["checks"]["action_speed_too_slow"], "warning")
        contact_card = {"clip_id": "c12", "has_contact": True,
                        "prompt": "the sword comes down",
                        "victim_reaction": "head snaps back",
                        "rule_lines": ["one line only"],
                        "start_frame_anchors_checked": True,
                        "playback_speed_x": 0.9}
        self.assertEqual(
            G.check_clip_card(contact_card)["checks"]["action_speed_too_slow"],
            "warning")

    def test_action_speed_override_off_strict_and_min_option(self):
        card = self._no_lock_card(playback_speed_x=0.9)
        res = G.check_clip_card(
            card, options={"overrides": {
                "clip_action_speed_too_slow": "intentional slow-mo beat"}})
        self.assertEqual(res["checks"]["action_speed_too_slow"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        res2 = G.check_clip_card(
            card, options={"checks": {"action_speed_too_slow": "off"}})
        self.assertEqual(res2["checks"]["action_speed_too_slow"], "off")
        res3 = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertIn("clip_action_speed_too_slow", _rules(res3, "errors"))
        res4 = G.check_clip_card(
            card, options={"min_action_speed": 0.8})
        self.assertEqual(res4["checks"]["action_speed_too_slow"], "pass")

    def test_cards_aggregate_reports_new_rules(self):
        cards = [
            _clean_card(clip_id="c01", seq_index=0,
                        end_frame_ref="c01_end.png",
                        playback_speed_x=1.3),
            {"clip_id": "c02", "seq_index": 1, "prev_clip_id": "c01",
             "start_frame_ref": "c01_end.png",
             "prompt": "he slashes again, blade still sweeping",
             "victim_reaction": "staggers back",
             "rule_lines": ["one line only"],
             "start_frame_anchors_checked": True,
             "playback_speed_x": 0.9},
        ]
        res = G.check_clip_cards(cards)
        self.assertEqual(res["cards"][0]["checks"]["entity_lock_missing"],
                         "skipped")
        self.assertEqual(res["cards"][1]["checks"]["entity_lock_missing"],
                         "pass")
        self.assertEqual(res["cards"][1]["checks"][
                         "action_speed_too_slow"], "warning")
        # adjacent-cut delta 1.3 → 0.9 = 0.4× > 0.25× -> speed_jump_cliff
        self.assertEqual(res["cards"][1]["checks"]["speed_jump_cliff"],
                         "warning")
        jump = next(w for w in res["warnings"]
                    if w["rule"] == "clip_speed_jump_cliff")
        self.assertEqual(jump["prev_speed_x"], 1.3)
        self.assertEqual(jump["speed_x"], 0.9)
        self.assertAlmostEqual(jump["delta_x"], 0.4, places=3)
        self.assertTrue(res["passed"])


class TestVfxPhysicalBindingSurface(unittest.TestCase):
    """#0 WORLD_LOCK sub-rule — VFX_PHYSICAL_BINDING (No Wallpaper · No Stamp)."""

    def _warns(self, res):
        return [w for w in res.get("warnings", [])
                if w["rule"] == "clip_vfx_unbound_surface"]

    def test_unbound_mood_only_gore_warns(self):
        for prompt in ("a bloody frame, gore everywhere",
                       "blood splatter fills the frame",
                       "a blood-soaked silhouette, splattered lens",
                       "soot and scorch on everything, a stain in the air"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertTrue(res["passed"])
            warns = self._warns(res)
            self.assertEqual(len(warns), 1, prompt)
            self.assertEqual(res["checks"]["vfx_unbound_surface"],
                             "warning", prompt)
            self.assertIn("No Wallpaper", warns[0]["detail"], prompt)
            self.assertIn("No Stamp", warns[0]["detail"], prompt)
            self.assertIn("vfx_surface_binding", warns[0]["fix"], prompt)
            self.assertIn("surface_anchor", warns[0]["fix"], prompt)

    def test_korean_residual_vfx_terms_warn(self):
        for prompt in ("그가 베었고 피가 허공에 쳐발려 있다",
                       "혈흔이 화면에 붙어 있다",
                       "그을음이 화면을 덮었다",
                       "얼룩이 남아 있다",
                       "피투성이가 된 화면"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["vfx_unbound_surface"],
                             "warning", prompt)
            self.assertEqual(len(self._warns(res)), 1, prompt)

    def test_korean_pi_in_other_words_does_not_trigger(self):
        for prompt in ("피부를 스치고 지나간다",
                       "그는 피격당해 비틀거린다",
                       "피해를 입은 벽이 무너진다"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["vfx_unbound_surface"],
                             "pass", prompt)
            self.assertEqual(self._warns(res), [], prompt)

    def test_host_plus_propagation_passes(self):
        for prompt in (
                "blood drips from the blade down his sleeve",
                "blood spreads across the floor from the impact",
                "blood arcs from impact point onto the shutter",
                "blood seeps into the knee skin, spreading",
                "칼날에 묻은 피가 팔뚝을 따라 번진다",
                "바닥에 피가 흘러 퍼진다",
                "셔터에 튀어 묻은 혈흔이 스며든다"):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(res["checks"]["vfx_unbound_surface"],
                             "pass", prompt)
            self.assertEqual(self._warns(res), [], prompt)

    def test_host_only_or_cue_only_still_warns(self):
        host_only = G.check_clip_card(
            _clean_card(prompt="blood on his sleeve"))
        self.assertEqual(host_only["checks"]["vfx_unbound_surface"],
                         "warning")
        warn = self._warns(host_only)[0]
        self.assertTrue(any("propagation" in m for m in warn["missing"]))
        self.assertFalse(any("host" in m for m in warn["missing"]))

        cue_only = G.check_clip_card(
            _clean_card(prompt="blood spreads across the empty air"))
        self.assertEqual(cue_only["checks"]["vfx_unbound_surface"],
                         "warning")
        warn2 = self._warns(cue_only)[0]
        self.assertTrue(any("host" in m for m in warn2["missing"]))

    def test_declared_surface_binding_passes(self):
        for extra in ({"surface_anchor": "shutter_steel"},
                      {"vfx_surface_binding": {"host": "forearm skin",
                                               "anchor": "left forearm"}},
                      {"surface_binding": "blade edge"}):
            card = _clean_card(prompt="blood splatter across the frame",
                               **extra)
            res = G.check_clip_card(card)
            self.assertEqual(res["checks"]["vfx_unbound_surface"],
                             "pass", extra)
            self.assertEqual(self._warns(res), [], extra)

    def test_empty_binding_field_does_not_count(self):
        card = _clean_card(prompt="blood splatter across the frame",
                           vfx_surface_binding="")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["vfx_unbound_surface"], "warning")

    def test_vfx_field_is_scanned_too(self):
        card = _clean_card(prompt="she turns and the camera pushes in",
                           vfx="blood splatter across the lens")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["vfx_unbound_surface"], "warning")
        self.assertIn("blood", self._warns(res)[0]["vfx_terms"])

    def test_clean_card_and_no_prompt_are_pass_or_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["vfx_unbound_surface"], "pass")
        self.assertEqual(self._warns(res), [])
        card = _clean_card()
        card.pop("prompt")
        res2 = G.check_clip_card(card)
        self.assertEqual(res2["checks"]["vfx_unbound_surface"], "skipped")

    def test_override_off_strict_and_check_name_override(self):
        card = _clean_card(prompt="blood splatter across the frame")
        res = G.check_clip_card(
            card, options={"overrides": {
                "clip_vfx_unbound_surface": "stylized ink blood"}})
        self.assertEqual(res["checks"]["vfx_unbound_surface"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        res2 = G.check_clip_card(
            card, options={"overrides": {
                "vfx_unbound_surface": "deliberate wallpaper gag"}})
        self.assertEqual(res2["checks"]["vfx_unbound_surface"], "override")
        res3 = G.check_clip_card(
            card, options={"checks": {"vfx_unbound_surface": "off"}})
        self.assertEqual(res3["checks"]["vfx_unbound_surface"], "off")
        res4 = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(res4["passed"])
        self.assertIn("clip_vfx_unbound_surface", _rules(res4, "errors"))

    def test_cards_aggregate_reports_vfx_binding(self):
        cards = [
            _clean_card(clip_id="c01",
                        prompt="blood splatter across the frame"),
            _clean_card(clip_id="c02",
                        prompt="blood drips from the blade down his sleeve"),
        ]
        res = G.check_clip_cards(cards)
        self.assertEqual(res["cards"][0]["checks"]["vfx_unbound_surface"],
                         "warning")
        self.assertEqual(res["cards"][1]["checks"]["vfx_unbound_surface"],
                         "pass")
        self.assertTrue(res["passed"])


class TestSpeedRulesNaturalPlayback(unittest.TestCase):
    """#0.5 ACTION_SPEED_NATURAL — global_fast_forward_excessive + speed_jump_cliff."""

    def test_above_1_35_warns_global_fast_forward(self):
        for speed in (1.36, 1.5, 2.0, 2.43, 3.0):
            res = G.check_clip_card(_clean_card(playback_speed_x=speed))
            self.assertTrue(res["passed"])  # non-blocking warning
            warns = [w for w in res.get("warnings", [])
                     if w["rule"] == "clip_global_fast_forward_excessive"]
            self.assertEqual(len(warns), 1, speed)
            self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                             "warning", speed)
            self.assertEqual(warns[0]["playback_speed_x"], float(speed))
            self.assertEqual(warns[0]["recommended_max"], 1.35)
            self.assertIn("global fast-forward", warns[0]["detail"])
            # the old too-slow rule no longer fires above 1.35
            self.assertEqual(res["checks"]["action_speed_too_slow"],
                             "pass", speed)

    def test_1_0_to_1_35_passes_without_warning(self):
        for speed in (1.0, 1.2, 1.25, 1.3, 1.35):
            res = G.check_clip_card(_clean_card(playback_speed_x=speed))
            self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                             "pass", speed)
            self.assertEqual(res["counts"]["warnings"], 0, speed)
        card = _clean_card()
        card.pop("playback_speed_x")
        self.assertEqual(
            G.check_clip_card(card)["checks"]["global_fast_forward_excessive"],
            "skipped")

    def test_fast_forward_exempt_when_marked(self):
        for extra in ({"intentional_fast_forward": True},
                      {"speed_ramp_effect": True},
                      {"speed_ramp": [{"t": 0.0, "rate": 1.0},
                                      {"t": 1.0, "rate": 2.4}]}):
            res = G.check_clip_card(_clean_card(playback_speed_x=2.4, **extra))
            self.assertEqual(res["checks"]["global_fast_forward_excessive"],
                             "pass", extra)
            self.assertEqual(res["counts"]["warnings"], 0, extra)

    def test_speed_jump_cliff_from_prev_field(self):
        card = _clean_card(playback_speed_x=2.43, prev_playback_speed_x=1.5,
                           intentional_fast_forward=True)
        res = G.check_clip_card(card)
        warns = [w for w in res["warnings"]
                 if w["rule"] == "clip_speed_jump_cliff"]
        self.assertEqual(len(warns), 1)
        self.assertAlmostEqual(warns[0]["delta_x"], 0.93, places=2)
        self.assertEqual(warns[0]["prev_speed_x"], 1.5)
        self.assertEqual(warns[0]["speed_x"], 2.43)
        self.assertEqual(res["checks"]["speed_jump_cliff"], "warning")
        self.assertTrue(res["passed"])
        # delta <= 0.25 passes (1.05 -> 1.30)
        ok = _clean_card(playback_speed_x=1.3, prev_playback_speed_x=1.05)
        self.assertEqual(G.check_clip_card(ok)["checks"]["speed_jump_cliff"],
                         "pass")
        self.assertEqual(G.check_clip_card(ok)["counts"]["warnings"], 0)
        # no previous speed -> skipped
        self.assertEqual(G.check_clip_card(_clean_card())["checks"]
                         ["speed_jump_cliff"], "skipped")

    def test_speed_jump_cliff_exempt_ramp_or_contrast(self):
        for extra in ({"speed_ramp_effect": True},
                      {"intentional_speed_contrast": True}):
            res = G.check_clip_card(_clean_card(
                playback_speed_x=1.3, prev_playback_speed_x=1.0, **extra))
            self.assertEqual(res["checks"]["speed_jump_cliff"], "pass", extra)

    def test_speed_jump_cliff_off_and_strict(self):
        card = _clean_card(playback_speed_x=1.3, prev_playback_speed_x=1.0)
        off = G.check_clip_card(
            card, options={"checks": {"speed_jump_cliff": "off"}})
        self.assertEqual(off["checks"]["speed_jump_cliff"], "off")
        strict = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(strict["passed"])
        self.assertIn("clip_speed_jump_cliff", _rules(strict, "errors"))

    def test_clip_cards_chain_prev_speed(self):
        cards = [
            _clean_card(clip_id="c01", playback_speed_x=1.3),
            _clean_card(clip_id="c02", playback_speed_x=1.3),
            _clean_card(clip_id="c03", playback_speed_x=2.4),
        ]
        res = G.check_clip_cards(cards)
        self.assertEqual(res["cards"][1]["checks"]["speed_jump_cliff"],
                         "pass")
        self.assertEqual(res["cards"][2]["checks"]["speed_jump_cliff"],
                         "warning")
        self.assertEqual(res["cards"][2]["checks"]
                         ["global_fast_forward_excessive"], "warning")
        # uniform 1.30× across cuts -> no cliff anywhere
        even = G.check_clip_cards([
            _clean_card(clip_id=f"c{i}", playback_speed_x=1.3)
            for i in range(4)])
        self.assertEqual(even["counts"]["warnings"], 0)
        self.assertTrue(even["passed"])


class TestRigidPropCausality(unittest.TestCase):
    """Rigid-prop causality: prop_deform_without_contact (non-blocking prompt lint)."""

    def _warns(self, res):
        return [w for w in res.get("warnings", [])
                if w["rule"] == "clip_prop_deform_without_contact"]

    def test_untriggered_shutter_ripple_warns(self):
        for prompt in (
            "the rain beats down and the metal shutter ripples like cloth",
            "the steel shutter buckles and bows before anyone reaches it",
            "she runs past; the concrete wall cracks and bends",
            "철문이 접촉 없이 출렁이며 찌그러진다",
        ):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertTrue(res["passed"])  # non-blocking warning
            warns = self._warns(res)
            self.assertEqual(len(warns), 1, prompt)
            self.assertEqual(res["checks"]["prop_deform_without_contact"],
                             "warning", prompt)
            self.assertIn("rigid", warns[0]["detail"])
            self.assertTrue(warns[0]["missing_contact"])
            self.assertTrue(warns[0]["prop_terms"])
            self.assertTrue(warns[0]["deform_terms"])

    def test_contact_specified_is_not_flagged(self):
        for prompt in (
            "he slams the zombie into the metal shutter; a localized dent "
            "buckles at the impact point",
            "the survivor kicks the shutter; the steel panel dents where the "
            "boot hits",
            "좀비를 셔터에 부딪혀 강타하자 충돌 지점이 찌그러든다",
            "the shutter is dented from the earlier hit",
        ):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(self._warns(res), [], prompt)
            self.assertEqual(res["checks"]["prop_deform_without_contact"],
                             "pass", prompt)

    def test_false_positive_safety_soft_body_and_no_text(self):
        # cloth / coat are soft bodies — never flagged even with ripple/bend
        res = G.check_clip_card(_clean_card(
            prompt="his coat ripples in the wind, sleeves bend as he runs"))
        self.assertEqual(res["checks"]["prop_deform_without_contact"],
                         "pass")
        # rigid prop named without deformation is clean
        res2 = G.check_clip_card(_clean_card(
            prompt="rain runs down the steel shutter, camera pushes in"))
        self.assertEqual(res2["checks"]["prop_deform_without_contact"],
                         "pass")
        # no prompt text -> skipped
        card = _clean_card()
        card.pop("prompt")
        self.assertEqual(
            G.check_clip_card(card)["checks"]["prop_deform_without_contact"],
            "skipped")

    def test_prop_deform_override_off_strict(self):
        card = _clean_card(prompt="the metal shutter buckles with no one near it")
        off = G.check_clip_card(
            card, options={"checks": {"prop_deform_without_contact": "off"}})
        self.assertEqual(off["checks"]["prop_deform_without_contact"], "off")
        strict = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(strict["passed"])
        self.assertIn("clip_prop_deform_without_contact",
                      _rules(strict, "errors"))


class TestNegativeVfxTrigger(unittest.TestCase):
    """Positive-only material constraint: negative_vfx_trigger + rewrite_hint."""

    def _warns(self, res):
        return [w for w in res.get("warnings", [])
                if w["rule"] == "clip_negative_vfx_trigger"]

    def test_negative_effect_phrases_warn_with_rewrite_hint(self):
        for prompt in (
            "the zombie hits the shutter, no burst, no shockwave",
            "practical punch impact — no energy splash, no anime flash",
            "bare fight, no VFX, no magic flash",
            "타격 순간 버스트 없, 충격파 없, 이펙트 없",
        ):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertTrue(res["passed"])
            warns = self._warns(res)
            self.assertEqual(len(warns), 1, prompt)
            self.assertEqual(res["checks"]["negative_vfx_trigger"],
                             "warning", prompt)
            hint = warns[0]["rewrite_hint"]
            self.assertEqual(hint["strategy"], "positive_only_second_pass")
            self.assertIn("bare practical camera footage",
                          hint["positive_phrasing"])
            self.assertTrue(hint["drop_phrases"])
            self.assertTrue(warns[0]["matches"])
            json.dumps(warns[0])
        # Korean matches include the Korean phrases
        ko = self._warns(G.check_clip_card(_clean_card(
            prompt="타격 순간 버스트 없, 충격파 없")))[0]
        self.assertIn("버스트 없", ko["matches"])
        self.assertIn("충격파 없", ko["matches"])

    def test_positive_only_clean_prompt_not_flagged(self):
        for prompt in (
            "bare practical camera footage; faint dust, rain spray, and "
            "localized metallic dent only",
            "the survivor slams the zombie into the shutter; dust puffs and "
            "rain spray scatter, the panel dents at the boot",
            "현장 촬영 같은 화면; 옅은 먼지와 빗물만 튄다",
        ):
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(self._warns(res), [], prompt)
            self.assertEqual(res["checks"]["negative_vfx_trigger"], "pass",
                             prompt)

    def test_negative_vfx_override_off_strict(self):
        card = _clean_card(prompt="no burst, practical impact only")
        off = G.check_clip_card(
            card, options={"checks": {"negative_vfx_trigger": "off"}})
        self.assertEqual(off["checks"]["negative_vfx_trigger"], "off")
        strict = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(strict["passed"])
        self.assertIn("clip_negative_vfx_trigger", _rules(strict, "errors"))


# =====================================================================
# DIRECTING HARD GATES (Gates 2/3/4) — fail-closed errors
# =====================================================================

def _gate_card(cid="c01", **extra):
    """A card that satisfies every directing hard gate by default."""
    card = {
        "clip_id": cid,
        "prompt": "he turns slowly toward the rain, coat trailing mid-motion",
        "shot_purpose": "establish the hero's hesitation before the chorus",
        "camera_intent": "slow push-in with a slight parallax to reveal the cafe light",
        "angle": "three_quarter_left",
        "framing": "medium",
        "motion_intent": "camera push-in + head turn",
        "cast_id": "cast_1",
    }
    card.update(extra)
    return card


class TestDirectingHardGates(unittest.TestCase):
    """check_sequence_directing_gates + check_clip_card(directing_gates)."""

    # ---- Gate 2a: missing_shot_purpose ------------------------------
    def test_missing_shot_purpose_and_camera_intent(self):
        c1 = _gate_card("c01")
        c1.pop("shot_purpose")
        c2 = _gate_card("c02")
        c2["camera_intent"] = "   "
        res = G.check_sequence_directing_gates([c1, c2])
        self.assertEqual(res["schema"], "clip-gate/1")
        self.assertEqual(res["mode"], "sequence_directing")
        self.assertFalse(res["passed"])
        self.assertEqual(res["verdict"], "fail")
        errs = [e for e in res["errors"] if e["rule"] == "clip_missing_shot_purpose"]
        self.assertEqual(len(errs), 2)
        self.assertEqual(errs[0]["missing_fields"], ["shot_purpose"])
        self.assertEqual(errs[1]["missing_fields"], ["camera_intent"])
        self.assertEqual(errs[0]["severity"], "error")
        self.assertEqual(res["checks"]["missing_shot_purpose"], "error")
        del_ok = G.check_sequence_directing_gates([_gate_card("c01")])
        self.assertTrue(del_ok["passed"], del_ok.get("errors"))

    def test_missing_shot_purpose_via_clip_gate_card_option(self):
        card = _gate_card("c01")
        card.pop("shot_purpose")
        card.pop("camera_intent")
        # default single-card behaviour is unchanged (checks skipped, no error)
        legacy = G.check_clip_card(card)
        self.assertTrue(legacy["passed"])
        self.assertEqual(legacy["checks"]["missing_shot_purpose"], "skipped")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_missing_shot_purpose", _rules(res, "errors"))
        self.assertEqual(res["checks"]["missing_shot_purpose"], "error")

    # ---- Gate 2b: repeated_front_bust_angle -------------------------
    def test_two_consecutive_front_bust_closeup_blocked(self):
        c1 = _gate_card("c01", angle="front", framing="closeup")
        c2 = _gate_card("c02", angle="front", framing="closeup")
        res = G.check_sequence_directing_gates([c1, c2])
        self.assertFalse(res["passed"])
        errs = [e for e in res["errors"]
                if e["rule"] == "clip_repeated_front_bust_angle"]
        self.assertEqual([e["clip_id"] for e in errs], ["c02"])
        self.assertEqual(errs[0]["angle"], "front")
        self.assertEqual(errs[0]["framing"], "closeup")
        self.assertEqual(res["checks"]["repeated_front_bust_angle"], "error")

    def test_front_bust_medium_closeup_and_bust_family(self):
        for framing in ("bust", "medium-closeup", "MCU", "close-up",
                        "head-and-shoulders"):
            c1 = _gate_card("c01", angle="front-facing", framing=framing)
            c2 = _gate_card("c02", angle="front-facing", framing=framing)
            res = G.check_sequence_directing_gates([c1, c2])
            self.assertFalse(res["passed"], framing)
            self.assertTrue(any(e["rule"] == "clip_repeated_front_bust_angle"
                                for e in res["errors"]), framing)

    def test_two_identical_but_not_bust_is_allowed_until_three(self):
        pair = [_gate_card("c01", angle="front", framing="wide"),
                _gate_card("c02", angle="front", framing="wide")]
        self.assertTrue(G.check_sequence_directing_gates(pair)["passed"])
        triple = [_gate_card("c01", angle="high_angle", framing="medium"),
                  _gate_card("c02", angle="high_angle", framing="medium"),
                  _gate_card("c03", angle="high_angle", framing="medium")]
        res = G.check_sequence_directing_gates(triple)
        self.assertFalse(res["passed"])
        errs = [e for e in res["errors"]
                if e["rule"] == "clip_repeated_front_bust_angle"]
        self.assertEqual([e["clip_id"] for e in errs], ["c03"])
        self.assertEqual(res["metrics"]["repeated_runs"][0]["run_length"], 3)

    def test_angle_change_breaks_the_run(self):
        cuts = [_gate_card("c01", angle="front", framing="closeup"),
                _gate_card("c02", angle="profile", framing="closeup"),
                _gate_card("c03", angle="front", framing="closeup")]
        self.assertTrue(G.check_sequence_directing_gates(cuts)["passed"])

    def test_prompt_text_fallback_detects_front_closeup(self):
        p1 = _gate_card("c01", prompt="she sings directly toward the camera as "
                                       "the camera pushes in to a close-up")
        p2 = _gate_card("c02", prompt="he sings directly toward the camera, "
                                       "medium close-up, facing the camera")
        for c in (p1, p2):
            c.pop("angle")
            c.pop("framing")
            c.pop("motion_intent")
        res = G.check_sequence_directing_gates([p1, p2])
        af = res["metrics"]["angles_framings"]
        self.assertEqual(af[0]["angle"], "front")
        self.assertEqual(af[0]["framing"], "closeup")
        self.assertEqual(af[1]["framing"], "medium_closeup")
        self.assertEqual(af[0]["source"], "text_fallback")

    # ---- Gate 2c: static_talking_head_loop --------------------------
    def test_two_consecutive_static_talking_heads_blocked(self):
        c1 = _gate_card("c01", motion_intent="static", lip="ON", lyric="그래도 안녕")
        c2 = _gate_card("c02", motion_intent="none", has_dialogue=True)
        res = G.check_sequence_directing_gates([c1, c2])
        self.assertFalse(res["passed"])
        errs = [e for e in res["errors"]
                if e["rule"] == "clip_static_talking_head_loop"]
        self.assertEqual(len(errs), 2)
        self.assertEqual(errs[0]["run"], ["c01", "c02"])

    def test_intentional_hold_exempts(self):
        c1 = _gate_card("c01", motion_intent="static", lip="ON",
                        intentional_hold=True, hold_reason="dramatic last-note hold")
        c2 = _gate_card("c02", motion_intent="static", has_dialogue=True,
                        intentional_hold=True, hold_reason="silent stare beat")
        res = G.check_sequence_directing_gates([c1, c2])
        self.assertTrue(res["passed"], res.get("errors"))
        # hold flag without a reason is NOT an exemption
        c3 = _gate_card("c03", motion_intent="static", lip="ON",
                        intentional_hold=True)
        res2 = G.check_clip_card(c3, options={"directing_gates": True})
        self.assertFalse(res2["passed"])
        self.assertIn("clip_static_talking_head_loop", _rules(res2, "errors"))

    def test_single_static_talking_head_card_option_flag(self):
        card = _gate_card("c01", motion_intent="static", lip="ON")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_static_talking_head_loop", _rules(res, "errors"))

    # ---- Gate 3: vfx_purpose_gate -----------------------------------
    def test_unmotivated_vfx_blocked(self):
        for prompt in ("a warm rim glow behind her hair",
                       "golden flare bursts across the street",
                       "spark particles drift in the air",
                       "a magical aura blooms around the blade",
                       "푸른 플레어가 터진다",
                       "충격파가 퍼진다",
                       "노란 빛줄기가 뻗는다",
                       "특수효과가 화면에 떠오른다"):
            card = _gate_card("c01", prompt=prompt)
            res = G.check_clip_card(card, options={"directing_gates": True})
            self.assertFalse(res["passed"], prompt)
            self.assertIn("clip_unmotivated_vfx_blocked", _rules(res, "errors"),
                          prompt)
            err = [e for e in res["errors"]
                   if e["rule"] == "clip_unmotivated_vfx_blocked"][0]
            self.assertEqual(sorted(err["missing_fields"]),
                             ["vfx_purpose", "vfx_source", "vfx_target"])

    def test_vfx_with_three_field_scenario_contract_passes(self):
        card = _gate_card(
            "c01", prompt="a golden flare bursts from the doorway sign",
            vfx_purpose="signal the dawn turn of the story (ending ignition)",
            vfx_source="the cafe doorway sign lamp as the sun clears the roof",
            vfx_target="the wet street and the three silhouettes")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["checks"]["vfx_purpose_gate"], "pass")

    def test_vfx_partial_contract_still_blocked_and_nested_contract(self):
        card = _gate_card("c01", prompt="soft glow on the wet asphalt",
                          vfx_purpose="show she is safe now")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        err = [e for e in res["errors"]
               if e["rule"] == "clip_unmotivated_vfx_blocked"][0]
        self.assertEqual(err["missing_fields"], ["vfx_source", "vfx_target"])
        nested = _gate_card(
            "c02", prompt="soft glow on the wet asphalt",
            vfx_contract={"purpose": "safe", "source": "window lamp",
                          "target": "asphalt"})
        res2 = G.check_clip_card(nested, options={"directing_gates": True})
        self.assertTrue(res2["passed"], res2.get("errors"))

    def test_no_vfx_contradiction(self):
        card = _gate_card("c01", prompt="a soft glow on her cheek", no_vfx=True)
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_vfx_token_contradicts_no_vfx", _rules(res, "errors"))
        clean = _gate_card("c02", prompt="rain slides off the wet awning",
                           no_vfx=True)
        res2 = G.check_clip_card(clean, options={"directing_gates": True})
        self.assertTrue(res2["passed"], res2.get("errors"))

    def test_benign_words_are_not_vfx_tokens(self):
        for prompt in ("a single light bulb over the cafe door",
                       "the wet road sparkling under the streetlights"):
            card = _gate_card("c01", prompt=prompt)
            res = G.check_clip_card(card, options={"directing_gates": True})
            self.assertTrue(res["passed"], (prompt, res.get("errors")))
            self.assertEqual(res["checks"]["vfx_purpose_gate"], "pass", prompt)
        # Korean benign words (피부/피격/피해) — allow_text_in_frame isolates
        # the VFX token scan from the raw-Hangul gate
        for prompt in ("피부가 젖어 있다", "피격당한 자세로 웅크린다",
                       "피해를 입지 않았다"):
            card = _gate_card("c01", prompt=prompt, allow_text_in_frame=True)
            res = G.check_clip_card(card, options={"directing_gates": True})
            self.assertTrue(res["passed"], (prompt, res.get("errors")))
            self.assertEqual(res["checks"]["vfx_purpose_gate"], "pass", prompt)

    # ---- Gate 4a: raw_hangul_in_visual_prompt -----------------------
    def test_raw_hangul_in_prompt_blocked(self):
        card = _gate_card("c01",
                          prompt='he sings the line "유리 너머가 궁금해서" directly')
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_raw_hangul_in_visual_prompt", _rules(res, "errors"))
        err = [e for e in res["errors"]
               if e["rule"] == "clip_raw_hangul_in_visual_prompt"][0]
        self.assertGreaterEqual(err["matches"], 1)
        self.assertIn("prompt", err["fields"])

    def test_hangul_allow_text_in_frame_exempts(self):
        card = _gate_card("c01", prompt="a sign reads 영업중",
                          allow_text_in_frame=True)
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertTrue(res["passed"], res.get("errors"))

    def test_archaic_jamo_in_prompt_blocked(self):
        card = _gate_card("c01", prompt="she mouths ㅸㆍㅿ slowly")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_raw_hangul_in_visual_prompt", _rules(res, "errors"))

    def test_hangul_visemes_english_hint_is_gate_clean(self):
        import hangul_visemes as H
        hint = H.build_viseme_prompt_hint(
            "유리 너머가 궁금해서",
            syllable_timings=[("유", 0.0, 0.12), ("리", 0.12, 0.22),
                              ("너", 0.30, 0.50), ("머", 0.50, 0.68),
                              ("가", 0.68, 0.9), ("궁", 1.0, 1.2),
                              ("금", 1.2, 1.4), ("해", 1.4, 1.7),
                              ("서", 1.7, 2.0)])
        card = _gate_card("c01", prompt=f"she sings, mouth shapes: {hint}")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["checks"]["hangul_in_visual_prompt"], "pass")

    # ---- Gate 4b: character_name_label_risk -------------------------
    def test_character_name_label_risk(self):
        card = _gate_card(
            "c01",
            prompt="Oh Miso: long soft wavy dark-brown hair. Kang Doyun: "
                   "messy layered black hair with long bangs.")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        errs = [e for e in res["errors"]
                if e["rule"] == "clip_character_name_label_risk"]
        self.assertEqual(len(errs), 1)
        self.assertIn("Oh Miso", errs[0]["labels"])
        self.assertIn("Kang Doyun", errs[0]["labels"])
        # declared Korean names via options are caught too
        card2 = _gate_card("c02", prompt="서준이 웃는다")
        res2 = G.check_clip_card(
            card2, options={"directing_gates": True,
                            "character_names": ["서준", "서연"]})
        self.assertFalse(res2["passed"])
        self.assertTrue(any(e["rule"] == "clip_character_name_label_risk"
                            for e in res2["errors"]))
        # normal production labels are not names
        card3 = _gate_card(
            "c03", prompt="Scene: a rainy street. Lighting: cool dusk key. "
                          "Audio: light rain. Lip-sync OFF: mouth closed.")
        res3 = G.check_clip_card(card3, options={"directing_gates": True})
        self.assertTrue(res3["passed"], res3.get("errors"))

    # ---- Gate 4c: uniform_viseme_timing -----------------------------
    def test_uniform_viseme_timing_blocked_without_timings(self):
        card = _gate_card("c01", lip="ON", lyric="여전히 궁금한 너의 오늘",
                          prompt="she sings toward the camera")
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_uniform_viseme_timing", _rules(res, "errors"))
        err = [e for e in res["errors"]
               if e["rule"] == "clip_uniform_viseme_timing"][0]
        self.assertEqual(err["syllable_count"], 10)

    def test_uniform_viseme_timing_exemptions(self):
        timings = [["여", 0.0, 0.1], ["전", 0.1, 0.2], ["히", 0.2, 0.3],
                   ["궁", 0.3, 0.6]]
        with_t = _gate_card("c01", lip="ON", lyric="여전히 궁금",
                            syllable_timings=timings)
        res = G.check_clip_card(with_t, options={"directing_gates": True})
        self.assertTrue(res["passed"], res.get("errors"))
        allow = _gate_card("c02", lip="ON", lyric="여전히 궁금한 너의 오늘",
                           allow_uniform_viseme=True)
        res2 = G.check_clip_card(allow, options={"directing_gates": True})
        self.assertTrue(res2["passed"], res2.get("errors"))
        short = _gate_card("c03", lip="ON", lyric="안녕")
        res3 = G.check_clip_card(short, options={"directing_gates": True})
        self.assertTrue(res3["passed"], res3.get("errors"))
        no_lip = _gate_card("c04", lip="OFF", lyric="여전히 궁금한 너의 오늘")
        res4 = G.check_clip_card(no_lip, options={"directing_gates": True})
        self.assertTrue(res4["passed"], res4.get("errors"))

    # ---- sequence aggregation / overrides / CLI ----------------------
    def test_check_clip_cards_directing_gates_merges_sequence_errors(self):
        c1 = _gate_card("c01", angle="front", framing="closeup")
        c2 = _gate_card("c02", angle="front", framing="closeup")
        legacy = G.check_clip_cards([c1, c2])
        self.assertTrue(legacy["passed"])
        res = G.check_clip_cards([c1, c2], options={"directing_gates": True})
        self.assertFalse(res["passed"])
        self.assertIn("clip_repeated_front_bust_angle", _rules(res, "errors"))
        self.assertIn("sequence_directing_gates", res)
        self.assertFalse(res["sequence_directing_gates"]["passed"])

    def test_overrides_respected_for_directing_gates(self):
        c1 = _gate_card("c01", prompt=None, angle="front", framing="closeup")
        c1.pop("prompt")
        c1["shot_purpose"] = ""
        c2 = _gate_card("c02", angle="front", framing="closeup")
        res = G.check_sequence_directing_gates(
            [c1, c2], options={"overrides": {
                "missing_shot_purpose": "instrument-only ambient cut",
                "repeated_front_bust_angle": "deliberate match cut"}})
        self.assertTrue(res["passed"], res.get("errors"))
        rules = [o["rule"] for o in res["overrides"]]
        self.assertIn("clip_missing_shot_purpose", rules)
        self.assertIn("clip_repeated_front_bust_angle", rules)

    def test_sequence_gate_accepts_plan_dict_and_cli(self):
        import json as _json
        import subprocess as _sp
        import tempfile as _tf
        from pathlib import Path as _P
        plan = {"cuts": [_gate_card("c01", angle="front", framing="closeup"),
                         _gate_card("c02", angle="front", framing="closeup")]}
        res = G.check_sequence_directing_gates(plan)
        self.assertFalse(res["passed"])
        with _tf.TemporaryDirectory() as td:
            p = _P(td) / "plan.json"
            p.write_text(_json.dumps(plan), encoding="utf-8")
            proc = _sp.run([sys.executable, str(ROOT / "clip_gate.py"),
                            "sequence", str(p)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr[-300:])
        self.assertIn("repeated_front_bust_angle", proc.stdout)

    def test_sequence_gate_clean_plan_passes(self):
        cuts = [_gate_card("c01", angle="three_quarter_left", framing="medium"),
                _gate_card("c02", angle="front", framing="closeup"),
                _gate_card("c03", angle="low_angle", framing="wide")]
        res = G.check_sequence_directing_gates(cuts)
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(set(res["checks"]), set(G.DIRECTING_GATE_CHECKS))
        self.assertTrue(all(v == "pass" for v in res["checks"].values()))

    def test_check_clip_cards_legacy_has_new_checks_skipped(self):
        res = G.check_clip_cards([_clean_card(clip_id="c01")])
        self.assertEqual(set(res["cards"][0]["checks"]), set(G.CHECK_NAMES))
        self.assertEqual(res["cards"][0]["checks"]["missing_shot_purpose"],
                         "skipped")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
