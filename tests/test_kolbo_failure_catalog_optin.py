#!/usr/bin/env python3
"""Unit tests for the 2026-12-31 opt-in kolbo failure-catalog rules (7
checks) and the extended cross-rule conflict resolution layer.

[원문] Zoharvan12/kolbo-skills — MIT License, Copyright (c) 2026 Kolbo.AI
       kolbo-creative-director/references/failure-catalog.md
       kolbo-creative-director/references/blocking-continuity.md
       (pushed 2026-12-29; failure-catalog.md commit
        f7990ae4af38d6416f6acd37a8d560d1c6284028)
Deterministic (0 LLM calls), warning only, opt-in, 0 new MCP tools -> 55
stay.  Every skip carries an explicit unexecuted_reason in out["unexecuted"]
(status: "skipped") — never a false warning, never a silent fake pass.

  * no_prior_take_frame_ref — model_mode gate (seedance_multi_dna vs
    flow_i2v_chain) -> clip_prior_take_frame_ref; skips:
    model_mode_undeclared / conflict_resolved_flow_i2v_chain
  * camera_axis_side_and_geography — camera.axis_side / geography_block /
    multi_shot_single_dialogue -> clip_camera_axis_side_flip /
    clip_camera_axis_geography_missing; skip: camera_axis_undeclared
  * realtime_no_slowmo_and_jump_beats — jump beat / realtime_policy /
    slow_motion -> clip_jump_beat_incomplete / clip_realtime_policy_unstated;
    skip: motion_policy_undeclared
  * negative_two_cast_tag_guard — negation + >= 2 @Name cast tags ->
    clip_negative_two_cast_tag; skip: fewer_than_two_cast_tags
  * no_music_extended_guard — audio_policy music/bgm -> skip
    conflict_resolved_music_mode; no_music / "no music" without riser,
    stinger, drone, bass hit -> clip_no_music_underspecified; skip:
    no_music_policy_undeclared
  * unnamed_standin_guard — cast_tags / dna_tags -> clip_unnamed_standin;
    skip: cast_tags_undeclared
  * call_budget_and_start_state_guard — call_shots / call_duration_s ->
    clip_call_budget_exceeded (<= 7 shots / <= 20 s; repair <= 5 / <= 14 s);
    call_index >= 2 without [START STATE] -> clip_start_state_missing;
    skips: call_metadata_undeclared / call_index_undeclared
  * rule_conflict_resolution extended with conflicts #6-#10 (Flow chaining,
    MV/BGM track, fast MV montage, intentional slow motion, explicit axis
    transition).

Run:  python3 tests/test_kolbo_failure_catalog_optin.py
Prints ``ALL PASS (N tests)`` and exits 0 when everything passes.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import clip_gate as G  # noqa: E402

NEW_CHECKS = (
    "no_prior_take_frame_ref",
    "camera_axis_side_and_geography",
    "realtime_no_slowmo_and_jump_beats",
    "negative_two_cast_tag_guard",
    "no_music_extended_guard",
    "unnamed_standin_guard",
    "call_budget_and_start_state_guard",
)
NEW_RULES = (
    "clip_prior_take_frame_ref",
    "clip_camera_axis_side_flip",
    "clip_camera_axis_geography_missing",
    "clip_jump_beat_incomplete",
    "clip_realtime_policy_unstated",
    "clip_negative_two_cast_tag",
    "clip_no_music_underspecified",
    "clip_unnamed_standin",
    "clip_call_budget_exceeded",
    "clip_start_state_missing",
)
UNEXECUTED_REASONS = (
    "model_mode_undeclared",
    "conflict_resolved_flow_i2v_chain",
    "camera_axis_undeclared",
    "motion_policy_undeclared",
    "fewer_than_two_cast_tags",
    "conflict_resolved_music_mode",
    "no_music_policy_undeclared",
    "cast_tags_undeclared",
    "call_metadata_undeclared",
    "call_index_undeclared",
)
KOLBO_ATTR = ("Zoharvan12/kolbo-skills", "MIT License",
              "Copyright (c) 2026 Kolbo.AI", "[원문]")


def _clean_card(**extra):
    """A card with every legacy check satisfied."""
    card = {
        "clip_id": "c01",
        "prompt": "he lunges forward, blade still sweeping down as the frame cuts",
        "rule_lines": ["one line only"],
        "has_contact": True,
        "victim_reaction": "head snaps back, torso folds, staggers two steps",
        "start_frame_anchors_checked": True,
        "playback_speed_x": 1.25,
    }
    card.update(extra)
    return card


def _warns(res, rule):
    return [w for w in res.get("warnings", []) if w["rule"] == rule]


def _errs(res, rule):
    return [e for e in res.get("errors", []) if e["rule"] == rule]


def _notes(res, conflict=None):
    notes = res.get("notes", [])
    if conflict is None:
        return [n for n in notes if n.get("kind") == "conflict_resolution"]
    return [n for n in notes if n.get("conflict") == conflict]


def _unexec(res, check=None):
    recs = res.get("unexecuted", [])
    if check is None:
        return recs
    return [u for u in recs if u["check"] == check]


def _reasons(res, check):
    return [u["unexecuted_reason"] for u in _unexec(res, check)]


# ---------------------------------------------------------------------
# 1. no_prior_take_frame_ref
# ---------------------------------------------------------------------

class TestNoPriorTakeFrameRef(unittest.TestCase):
    def test_legacy_card_is_skipped_with_reason(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"],
                         {"errors": 0, "warnings": 0, "overrides": 0})
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "skipped")
        self.assertEqual(_reasons(res, "no_prior_take_frame_ref"),
                         ["model_mode_undeclared"])
        u = _unexec(res, "no_prior_take_frame_ref")[0]
        self.assertEqual(u["status"], "skipped")

    def test_unrecognized_model_mode_is_skipped(self):
        res = G.check_clip_card(_clean_card(
            model_mode="veo_custom", storyboard_still=True))
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "skipped")
        self.assertEqual(_reasons(res, "no_prior_take_frame_ref"),
                         ["model_mode_undeclared"])
        self.assertEqual(_warns(res, "clip_prior_take_frame_ref"), [])

    def test_flow_i2v_chain_resolves_conflict_by_skipping(self):
        res = G.check_clip_card(_clean_card(
            model_mode="flow_i2v_chain", frame_chain=True,
            prompt="start from the last frame of the previous clip"))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "skipped")
        self.assertEqual(_reasons(res, "no_prior_take_frame_ref"),
                         ["conflict_resolved_flow_i2v_chain"])
        self.assertEqual(_warns(res, "clip_prior_take_frame_ref"), [])
        notes = _notes(res, "no_prior_take_frame_vs_frame_chain")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["guard"], "no_prior_take_frame_ref")
        self.assertEqual(notes[0]["guard_status"], "skipped")
        self.assertEqual(notes[0]["unexecuted_reason"],
                         "conflict_resolved_flow_i2v_chain")
        self.assertEqual(notes[0]["sources"]["model_mode"], "card.model_mode")
        self.assertEqual(notes[0]["sources"]["flow_chain"], "card.frame_chain")
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "pass")

    def test_seedance_clean_passes(self):
        res = G.check_clip_card(_clean_card(
            model_mode="seedance_multi_dna",
            prompt="Mina turns toward the bar as the camera pushes in"))
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "pass")
        self.assertEqual(_unexec(res, "no_prior_take_frame_ref"), [])
        self.assertEqual(_notes(res, "no_prior_take_frame_vs_frame_chain"), [])

    def test_seedance_storyboard_still_warns(self):
        res = G.check_clip_card(_clean_card(
            model_mode="seedance_multi_dna", storyboard_still=True,
            prompt="the first reference is a storyboard still of Mina"))
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "warning")
        w = _warns(res, "clip_prior_take_frame_ref")[0]
        self.assertEqual(w["model_mode"], "seedance_multi_dna")
        self.assertTrue(w["cues"])
        self.assertIn("rewrite_hint", w)

    def test_seedance_reference_kind_and_refs_warn(self):
        for extra in (
            {"reference_kind": "storyboard_still"},
            {"refs": ["@Mina dna", "previous take frame"]},
            {"prompt": "use the last frame of the previous clip as the start"},
            {"prompt": "이전 테이크의 프레임을 시작으로 쓴다"},
            {"start_frame_ref": "prev_end_frame:c00"},
        ):
            res = G.check_clip_card(_clean_card(
                model_mode="seedance_multi_dna", **extra))
            self.assertEqual(
                res["checks"]["no_prior_take_frame_ref"], "warning", extra)
            self.assertTrue(_warns(res, "clip_prior_take_frame_ref"), extra)

    def test_seedance_frame_chain_conflict_note_and_warning(self):
        res = G.check_clip_card(_clean_card(
            model_mode="seedance_multi_dna", frame_chain=True))
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "warning")
        self.assertTrue(_warns(res, "clip_prior_take_frame_ref"))
        notes = _notes(res, "no_prior_take_frame_vs_frame_chain")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["resolution"]["preferred"],
                         "drop_frame_chain_use_character_location_dna")
        self.assertEqual(notes[0]["sources"]["model_mode"], "card.model_mode")
        self.assertEqual(notes[0]["sources"]["flow_chain"], "card.frame_chain")

    def test_seedance_end_frame_counts_as_flow_chain_conflict_note(self):
        res = G.check_clip_card(_clean_card(
            model_mode="seedance_multi_dna", has_end_frame=True))
        notes = _notes(res, "no_prior_take_frame_vs_frame_chain")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["sources"]["flow_chain"],
                         "card.has_end_frame")

    def test_user_requested_reference_passes(self):
        for key in ("allow_prior_take_frame", "user_requested_reference",
                    "user_requested_prior_frame"):
            res = G.check_clip_card(_clean_card(
                model_mode="seedance_multi_dna", storyboard_still=True,
                **{key: True}))
            self.assertEqual(
                res["checks"]["no_prior_take_frame_ref"], "pass", key)
            self.assertEqual(_warns(res, "clip_prior_take_frame_ref"), [])


# ---------------------------------------------------------------------
# 2. camera_axis_side_and_geography
# ---------------------------------------------------------------------

class TestCameraAxisSideAndGeography(unittest.TestCase):
    def test_legacy_card_is_skipped_with_reason(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "skipped")
        self.assertEqual(_reasons(res, "camera_axis_side_and_geography"),
                         ["camera_axis_undeclared"])

    def test_axis_side_only_passes_without_flip(self):
        res = G.check_clip_card(_clean_card(
            camera={"axis_side": "left"},
            prompt="Mina stands by the bar and turns her head"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")
        self.assertEqual(_unexec(res, "camera_axis_side_and_geography"), [])
        self.assertEqual(_warns(res, "clip_camera_axis_side_flip"), [])
        self.assertEqual(_warns(res, "clip_camera_axis_geography_missing"), [])

    def test_axis_flip_without_transition_warns(self):
        res = G.check_clip_card(_clean_card(
            prev_camera_axis_side="left", camera={"axis_side": "right"}))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "warning")
        w = _warns(res, "clip_camera_axis_side_flip")[0]
        self.assertEqual(w["prev_axis_side"], "left")
        self.assertEqual(w["axis_side"], "right")
        self.assertEqual(w["prev_axis_side_source"],
                         "card.prev_camera_axis_side")
        self.assertEqual(w["axis_side_source"], "card.camera.axis_side")
        self.assertEqual(_notes(res, "camera_axis_flip_vs_explicit_transition"),
                         [])

    def test_axis_flip_with_axis_cross_field_passes_with_conflict_note(self):
        res = G.check_clip_card(_clean_card(
            prev_camera_axis_side="left", camera={"axis_side": "right"},
            axis_cross=True))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")
        self.assertEqual(_warns(res, "clip_camera_axis_side_flip"), [])
        notes = _notes(res, "camera_axis_flip_vs_explicit_transition")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["guard"], "camera_axis_side_and_geography")
        self.assertEqual(notes[0]["guard_status"], "pass")
        self.assertEqual(notes[0]["sources"]["transition"], "card.axis_cross")
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "pass")

    def test_axis_flip_with_prompt_transition_wording_passes(self):
        res = G.check_clip_card(_clean_card(
            prev_camera_axis_side="left",
            axis_side="right",
            prompt="the camera crosses the line to his side as he lunges"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")
        notes = _notes(res, "camera_axis_flip_vs_explicit_transition")
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0]["sources"]["transition"].startswith("prompt:"))

    def test_axis_flip_transition_field_dict_passes(self):
        res = G.check_clip_card(_clean_card(
            prev_camera_axis_side="left", axis_side="right",
            transition={"kind": "axis_cross", "note": "revealed side change"}))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")
        self.assertEqual(
            len(_notes(res, "camera_axis_flip_vs_explicit_transition")), 1)

    def test_axis_flip_across_consecutive_cards_in_cards_mode(self):
        cards = [
            _clean_card(clip_id="c1", camera={"axis_side": "left"}),
            _clean_card(clip_id="c2", camera={"axis_side": "right"}),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(
            res["cards"][0]["checks"]["camera_axis_side_and_geography"],
            "pass")
        self.assertEqual(
            res["cards"][1]["checks"]["camera_axis_side_and_geography"],
            "warning")
        w = _warns(res, "clip_camera_axis_side_flip")[0]
        self.assertEqual(w["prev_axis_side_source"], "options.prev_axis_side")
        self.assertEqual(w["card_index"], 1)
        self.assertEqual(w["clip_id"], "c2")

    def test_axis_flip_cards_mode_with_explicit_transition_passes(self):
        cards = [
            _clean_card(clip_id="c1", camera={"axis_side": "left"}),
            _clean_card(clip_id="c2", camera={"axis_side": "right"},
                        prompt="the camera crosses the line as he lunges"),
        ]
        res = G.check_clip_cards(cards)
        self.assertNotIn("warnings", res)
        self.assertEqual(
            res["cards"][1]["checks"]["camera_axis_side_and_geography"],
            "pass")
        notes = _notes(res, "camera_axis_flip_vs_explicit_transition")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["clip_id"], "c2")

    def test_axis_side_undeclared_between_cards_resets_prev(self):
        cards = [
            _clean_card(clip_id="c1", camera={"axis_side": "left"}),
            _clean_card(clip_id="c2", prompt="a wide of the empty room"),
            _clean_card(clip_id="c3", camera={"axis_side": "right"}),
        ]
        res = G.check_clip_cards(cards)
        self.assertNotIn("warnings", res)
        self.assertEqual(
            res["cards"][2]["checks"]["camera_axis_side_and_geography"],
            "pass")

    def test_multishot_singles_missing_all_four_warns(self):
        res = G.check_clip_card(_clean_card(
            multi_shot_single_dialogue=True,
            prompt="Mina speaks to Joon across the table"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "warning")
        w = _warns(res, "clip_camera_axis_geography_missing")[0]
        self.assertEqual(w["missing"],
                         ["screen_left", "screen_right", "camera_side",
                          "main_light"])
        self.assertEqual(w["multi_shot_context"],
                         "card.multi_shot_single_dialogue")

    def test_multishot_singles_complete_passes_english(self):
        res = G.check_clip_card(_clean_card(
            multi_shot_single_dialogue=True,
            prompt="Mina is screen-left and Joon is screen-right; the camera "
                   "stays on the left side; the main light comes from the "
                   "window"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")
        self.assertEqual(_warns(res, "clip_camera_axis_geography_missing"),
                         [])

    def test_multishot_singles_complete_passes_korean(self):
        res = G.check_clip_card(_clean_card(
            multi_shot_single_dialogue=True,
            prompt="화면 왼쪽에 민아, 화면 오른쪽에 준. 카메라는 같은 쪽에서 "
                   "머물고 주광은 창문에서 든다"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")

    def test_geography_block_partial_warns_with_missing(self):
        res = G.check_clip_card(_clean_card(
            geography_block="screen-left: Mina; screen-right: Joon; "
                            "main light from the window"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "warning")
        w = _warns(res, "clip_camera_axis_geography_missing")[0]
        self.assertEqual(w["missing"], ["camera_side"])
        self.assertEqual(w["geography_source"], "card.geography_block")

    def test_geography_block_with_axis_side_complete_passes(self):
        res = G.check_clip_card(_clean_card(
            camera={"axis_side": "left"},
            geography_block="screen-left: Mina; screen-right: Joon; "
                            "key light from the window"))
        self.assertEqual(res["checks"]["camera_axis_side_and_geography"],
                         "pass")


# ---------------------------------------------------------------------
# 3. realtime_no_slowmo_and_jump_beats
# ---------------------------------------------------------------------

class TestRealtimeNoSlowmoAndJumpBeats(unittest.TestCase):
    def test_legacy_card_is_skipped_with_reason(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "skipped")
        self.assertEqual(
            _reasons(res, "realtime_no_slowmo_and_jump_beats"),
            ["motion_policy_undeclared"])

    def test_slow_motion_false_without_phrase_warns(self):
        res = G.check_clip_card(_clean_card(
            slow_motion=False, prompt="she runs to the door and looks back"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "warning")
        w = _warns(res, "clip_realtime_policy_unstated")[0]
        self.assertEqual(w["slow_motion_source"], "card.slow_motion")
        self.assertEqual(w["rewrite_hint"], "Real time, no slow motion.")

    def test_slow_motion_false_with_phrase_passes(self):
        for phrase in ("Real time, no slow motion.",
                       "real-time, no slow-mo",
                       "실시간, 슬로 모션 없이"):
            res = G.check_clip_card(_clean_card(
                slow_motion=False,
                prompt=f"she runs to the door. {phrase}"))
            self.assertEqual(
                res["checks"]["realtime_no_slowmo_and_jump_beats"], "pass",
                phrase)
            self.assertEqual(_warns(res, "clip_realtime_policy_unstated"), [])

    def test_realtime_policy_string_without_phrase_warns(self):
        res = G.check_clip_card(_clean_card(
            realtime_policy="real_time", prompt="she runs to the door"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "warning")
        self.assertEqual(len(_warns(res, "clip_realtime_policy_unstated")), 1)

    def test_slow_motion_true_passes_with_conflict_note(self):
        res = G.check_clip_card(_clean_card(
            slow_motion=True, prompt="the glass shatters in the air"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")
        self.assertEqual(_warns(res, "clip_realtime_policy_unstated"), [])
        notes = _notes(res, "realtime_vs_intentional_slowmo")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["guard_status"], "pass")
        self.assertEqual(notes[0]["sources"]["slow_motion"], "card.slow_motion")

    def test_slowmo_policy_string_passes_with_conflict_note(self):
        res = G.check_clip_card(_clean_card(
            realtime_policy="slow_motion_intended",
            prompt="the bullet drifts through the rain"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")
        self.assertEqual(
            len(_notes(res, "realtime_vs_intentional_slowmo")), 1)

    def test_jump_beat_airborne_incomplete_warns(self):
        res = G.check_clip_card(_clean_card(
            jump_beat=True,
            prompt="he jumps high in the air over the wall"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "warning")
        w = _warns(res, "clip_jump_beat_incomplete")[0]
        self.assertEqual(w["missing"],
                         ["crouch", "push_off", "duration_about_1s",
                          "bent_knee_landing"])
        self.assertEqual(w["jump_source"], "card.jump_beat")

    def test_jump_beat_complete_passes(self):
        res = G.check_clip_card(_clean_card(
            jump_beat=True,
            prompt="he crouches, pushes off, about one second in the air, "
                   "bent-knee landing on the wall"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")
        self.assertEqual(_warns(res, "clip_jump_beat_incomplete"), [])

    def test_jump_beat_partial_missing_reports_only_missing(self):
        res = G.check_clip_card(_clean_card(
            is_jump=True,
            prompt="he crouches then pushes off; airborne at the peak of the "
                   "jump, then lands with his knees bent"))
        w = _warns(res, "clip_jump_beat_incomplete")[0]
        self.assertEqual(w["missing"], ["duration_about_1s"])

    def test_jump_beat_korean_complete_passes(self):
        res = G.check_clip_card(_clean_card(
            beat="도약",
            prompt="웅크린 뒤 발로 박차 약 1초 공중에 뜬 후 무릎 굽힌 착지"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")

    def test_jump_declared_without_airborne_wording_passes(self):
        res = G.check_clip_card(_clean_card(
            jump_beat=True, prompt="he walks to the ledge and stops"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")
        self.assertEqual(_warns(res, "clip_jump_beat_incomplete"), [])

    def test_action_shot_with_airborne_warns_without_jump_decl(self):
        res = G.check_clip_card(_clean_card(
            action_shot=True,
            prompt="she leaps into the air above the cart, blade high"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "warning")
        self.assertEqual(len(_warns(res, "clip_jump_beat_incomplete")), 1)

    def test_jump_beat_with_intentional_slowmo_passes_with_note(self):
        res = G.check_clip_card(_clean_card(
            jump_beat=True, intentional_slowmo=True,
            prompt="he jumps high in the air in slow motion"))
        self.assertEqual(res["checks"]["realtime_no_slowmo_and_jump_beats"],
                         "pass")
        self.assertEqual(_warns(res, "clip_jump_beat_incomplete"), [])
        self.assertEqual(len(_notes(res, "realtime_vs_intentional_slowmo")), 1)

    def test_slow_motion_false_and_jump_warns_both(self):
        res = G.check_clip_card(_clean_card(
            slow_motion=False, jump_beat=True,
            prompt="he jumps high in the air"))
        rules = [w["rule"] for w in res["warnings"]]
        self.assertIn("clip_jump_beat_incomplete", rules)
        self.assertIn("clip_realtime_policy_unstated", rules)


# ---------------------------------------------------------------------
# 4. negative_two_cast_tag_guard
# ---------------------------------------------------------------------

class TestNegativeTwoCastTagGuard(unittest.TestCase):
    def test_legacy_prompt_skipped_fewer_than_two_tags(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])

    def test_no_text_no_watermark_skipped(self):
        res = G.check_clip_card(_clean_card(
            prompt="no text, no watermark, he walks to the door"))
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])
        self.assertEqual(_warns(res, "clip_negative_two_cast_tag"), [])

    def test_negation_with_one_cast_tag_skipped(self):
        res = G.check_clip_card(_clean_card(
            prompt="no @Mina near the door, no text"))
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])

    def test_negation_with_two_cast_tags_warns(self):
        cases = (
            "No @Mina and @Joon touch each other in this shot.",
            "never let @Mina and @Joon leave the frame",
            "without @Mina and @Joon in the room, he waits",
            "don't let @Mina and @Joon stand together",
            "@민아와 @준의 접촉 금지",
            "@Mina and @Joon in the same frame 말고",
        )
        for prompt in cases:
            res = G.check_clip_card(_clean_card(prompt=prompt))
            self.assertEqual(
                res["checks"]["negative_two_cast_tag_guard"], "warning",
                prompt)
            w = _warns(res, "clip_negative_two_cast_tag")[0]
            self.assertGreaterEqual(len(w["cast_tags"]), 2)
            self.assertIn("clause", w)
            self.assertIn("rewrite_hint", w)

    def test_tags_across_different_sentences_do_not_warn(self):
        res = G.check_clip_card(_clean_card(
            prompt="No text in frame. @Mina and @Joon walk to the bar."))
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])

    def test_attachment_tags_do_not_count_as_cast_tags(self):
        res = G.check_clip_card(_clean_card(
            prompt="no @Image1 or @Audio1 bleed into the frame"))
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])

    def test_empty_prompt_skipped_with_reason(self):
        card = _clean_card(prompt="")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["negative_two_cast_tag_guard"],
                         "skipped")
        self.assertEqual(_reasons(res, "negative_two_cast_tag_guard"),
                         ["fewer_than_two_cast_tags"])

    def test_two_offending_clauses_emit_two_warnings(self):
        res = G.check_clip_card(_clean_card(
            prompt="No @Mina and @Joon touch. Never @Ari and @Bea leave."))
        self.assertEqual(len(_warns(res, "clip_negative_two_cast_tag")), 2)


# ---------------------------------------------------------------------
# 5. no_music_extended_guard
# ---------------------------------------------------------------------

class TestNoMusicExtendedGuard(unittest.TestCase):
    def test_legacy_card_skipped_policy_undeclared(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["no_music_extended_guard"], "skipped")
        self.assertEqual(_reasons(res, "no_music_extended_guard"),
                         ["no_music_policy_undeclared"])

    def test_prompt_no_music_only_warns_all_four_missing(self):
        res = G.check_clip_card(_clean_card(
            prompt="he walks down the hall, no music"))
        self.assertEqual(res["checks"]["no_music_extended_guard"], "warning")
        w = _warns(res, "clip_no_music_underspecified")[0]
        self.assertEqual(w["missing"],
                         ["riser", "stinger", "drone", "bass_hit"])
        self.assertEqual(w["rewrite_hint"],
                         "no music, no riser, no stinger, no drone, "
                         "no bass hit")

    def test_prompt_no_music_with_all_exclusions_passes(self):
        res = G.check_clip_card(_clean_card(
            prompt="he walks down the hall, no music, no riser, no stinger, "
                   "no drone, no bass hit"))
        self.assertEqual(res["checks"]["no_music_extended_guard"], "pass")
        self.assertEqual(_warns(res, "clip_no_music_underspecified"), [])

    def test_partial_exclusion_reports_missing(self):
        res = G.check_clip_card(_clean_card(
            prompt="no music, no riser, no stinger, no drone"))
        w = _warns(res, "clip_no_music_underspecified")[0]
        self.assertEqual(w["missing"], ["bass_hit"])

    def test_audio_policy_no_music_runs_even_without_prompt_phrase(self):
        res = G.check_clip_card(_clean_card(
            audio_policy="no_music", prompt="he walks down the hall"))
        self.assertEqual(res["checks"]["no_music_extended_guard"], "warning")
        self.assertEqual(len(_warns(res, "clip_no_music_underspecified")), 1)
        res_ok = G.check_clip_card(_clean_card(
            audio_policy="no_music",
            prompt="he walks down the hall, no music, no riser, no stinger, "
                   "no drone, no bass hit"))
        self.assertEqual(res_ok["checks"]["no_music_extended_guard"], "pass")

    def test_audio_policy_music_and_bgm_skip_with_conflict_note(self):
        for policy in ("music", "bgm", "BGM"):
            res = G.check_clip_card(_clean_card(
                audio_policy=policy, prompt="no music at all"))
            self.assertEqual(res["checks"]["no_music_extended_guard"],
                             "skipped", policy)
            self.assertEqual(_reasons(res, "no_music_extended_guard"),
                             ["conflict_resolved_music_mode"])
            self.assertEqual(_warns(res, "clip_no_music_underspecified"), [])
            notes = _notes(res, "no_music_vs_music_mode")
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0]["guard"], "no_music_extended_guard")
            self.assertEqual(notes[0]["guard_status"], "skipped")
            self.assertEqual(notes[0]["unexecuted_reason"],
                             "conflict_resolved_music_mode")
            self.assertEqual(notes[0]["sources"]["audio_policy"],
                             "card.audio_policy")

    def test_korean_no_music_prompt_runs(self):
        res = G.check_clip_card(_clean_card(
            prompt="복도 끝으로 걸어간다. 음악 없이"))
        self.assertEqual(res["checks"]["no_music_extended_guard"], "warning")


# ---------------------------------------------------------------------
# 6. unnamed_standin_guard
# ---------------------------------------------------------------------

class TestUnnamedStandinGuard(unittest.TestCase):
    def test_legacy_card_skipped_cast_tags_undeclared(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["unnamed_standin_guard"], "skipped")
        self.assertEqual(_reasons(res, "unnamed_standin_guard"),
                         ["cast_tags_undeclared"])

    def test_declared_cast_tags_clean_prompt_passes(self):
        res = G.check_clip_card(_clean_card(
            cast_tags=["@Mina", "@Joon"],
            prompt="@Mina waits at the bar while @Joon wipes a glass"))
        self.assertEqual(res["checks"]["unnamed_standin_guard"], "pass")
        self.assertEqual(_unexec(res, "unnamed_standin_guard"), [])
        self.assertEqual(_warns(res, "clip_unnamed_standin"), [])

    def test_untagged_standin_phrases_warn(self):
        phrases = ("a third man waits by the door",
                   "another woman laughs at the table",
                   "a stranger watches from the corner",
                   "another guy steps into the light",
                   "someone else answers the phone")
        for phrase in phrases:
            res = G.check_clip_card(_clean_card(
                cast_tags=["@Mina", "@Joon"], prompt=phrase))
            self.assertEqual(res["checks"]["unnamed_standin_guard"], "warning",
                             phrase)
            self.assertTrue(_warns(res, "clip_unnamed_standin"), phrase)

    def test_korean_standin_warns(self):
        res = G.check_clip_card(_clean_card(
            dna_tags={"@Mina": "lead"}, prompt="낯선 남자가 문가에 서 있다"))
        self.assertEqual(res["checks"]["unnamed_standin_guard"], "warning")
        self.assertEqual(
            _warns(res, "clip_unnamed_standin")[0]["cast_tags_source"],
            "card.dna_tags")

    def test_negated_standin_phrase_passes(self):
        res = G.check_clip_card(_clean_card(
            cast_tags=["@Mina"], prompt="no stranger appears in the doorway"))
        self.assertEqual(res["checks"]["unnamed_standin_guard"], "pass")

    def test_tagged_standin_in_same_clause_passes(self):
        res = G.check_clip_card(_clean_card(
            cast_tags=["@Mina", "@Guard"],
            prompt="a third man @Guard waits by the door"))
        self.assertEqual(res["checks"]["unnamed_standin_guard"], "pass")


# ---------------------------------------------------------------------
# 7. call_budget_and_start_state_guard
# ---------------------------------------------------------------------

class TestCallBudgetAndStartStateGuard(unittest.TestCase):
    def test_legacy_card_skips_both_sub_parts(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "skipped")
        recs = _unexec(res, "call_budget_and_start_state_guard")
        self.assertEqual([(r["sub_check"], r["unexecuted_reason"])
                          for r in recs],
                         [("call_budget", "call_metadata_undeclared"),
                          ("start_state", "call_index_undeclared")])
        for r in recs:
            self.assertEqual(r["status"], "skipped")

    def test_too_many_marked_shots_warns(self):
        shots = [{"gen_duration_s": 2.0, "dialogue": True}
                 for _ in range(8)]
        res = G.check_clip_card(_clean_card(
            call_shots=shots, call_index=1))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "warning")
        w = _warns(res, "clip_call_budget_exceeded")[0]
        self.assertEqual(w["marked_shot_count"], 8)
        self.assertEqual(w["marked_duration_s"], 16.0)
        self.assertEqual(w["limits"], {"max_shots": 7, "max_seconds": 20.0})
        self.assertEqual(w["counted_duration_field"], "gen_duration_s")
        self.assertEqual(w["counted_markers"], "dialogue|props|contact")

    def test_too_long_marked_duration_warns(self):
        shots = [{"gen_duration_s": 3.0, "props": True} for _ in range(7)]
        res = G.check_clip_card(_clean_card(call_shots=shots, call_index=1))
        w = _warns(res, "clip_call_budget_exceeded")[0]
        self.assertEqual(w["marked_shot_count"], 7)
        self.assertEqual(w["marked_duration_s"], 21.0)

    def test_within_normal_budget_passes(self):
        shots = [{"gen_duration_s": 2.8, "dialogue": True}
                 for _ in range(7)]
        res = G.check_clip_card(_clean_card(call_shots=shots, call_index=1))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")
        self.assertEqual(_unexec(res, "call_budget_and_start_state_guard"),
                         [])
        self.assertEqual(_warns(res, "clip_call_budget_exceeded"), [])

    def test_repair_limits_five_shots_fourteen_seconds(self):
        shots6 = [{"gen_duration_s": 2.0, "contact": True}
                  for _ in range(6)]
        res = G.check_clip_card(_clean_card(
            call_kind="repair", call_shots=shots6, call_index=1))
        w = _warns(res, "clip_call_budget_exceeded")[0]
        self.assertEqual(w["call_kind"], "repair")
        self.assertEqual(w["limits"], {"max_shots": 5, "max_seconds": 14.0})
        self.assertEqual(w["marked_shot_count"], 6)
        shots5 = [{"gen_duration_s": 2.8, "contact": True}
                  for _ in range(5)]
        res_ok = G.check_clip_card(_clean_card(
            call_kind="repair", call_shots=shots5, call_index=1))
        self.assertEqual(
            res_ok["checks"]["call_budget_and_start_state_guard"], "pass")

    def test_repair_time_limit_warns(self):
        shots = [{"gen_duration_s": 3.0, "has_dialogue": True}
                 for _ in range(5)]
        res = G.check_clip_card(_clean_card(
            call_kind="repair", call_shots=shots, call_index=1))
        w = _warns(res, "clip_call_budget_exceeded")[0]
        self.assertEqual(w["marked_duration_s"], 15.0)

    def test_unmarked_montage_shots_do_not_count_and_conflict_note(self):
        shots = [{"gen_duration_s": 1.0, "edit_duration_s": 0.3}
                 for _ in range(12)]
        shots.append({"gen_duration_s": 2.0, "edit_duration_s": 0.4,
                      "dialogue": True})
        res = G.check_clip_card(_clean_card(call_shots=shots, call_index=1))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")
        self.assertEqual(_warns(res, "clip_call_budget_exceeded"), [])
        notes = _notes(res, "call_budget_vs_fast_mv_montage")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["guard"],
                         "call_budget_and_start_state_guard")
        resd = notes[0]["resolution"]
        self.assertEqual(resd["counted_duration_field"], "gen_duration_s")
        self.assertEqual(resd["counted_shots"], "dialogue|props|contact")
        self.assertEqual(resd["edit_duration_policy"], "trim in post")
        self.assertEqual(
            notes[0]["sources"]["edit_duration"],
            "card.call_shots[0].edit_duration_s")

    def test_edit_duration_only_shot_is_not_counted(self):
        shots = [{"edit_duration_s": 0.4, "dialogue": True}
                 for _ in range(7)]
        res = G.check_clip_card(_clean_card(call_shots=shots, call_index=1))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")
        self.assertEqual(
            len(_notes(res, "call_budget_vs_fast_mv_montage")), 1)
        # 9 marked shots still exceed the 7-shot limit even with no
        # gen_duration_s (the count itself is budgeted).
        shots9 = [{"edit_duration_s": 0.4, "dialogue": True}
                  for _ in range(9)]
        res9 = G.check_clip_card(_clean_card(call_shots=shots9,
                                             call_index=1))
        self.assertEqual(len(_warns(res9, "clip_call_budget_exceeded")), 1)
        self.assertEqual(
            _warns(res9, "clip_call_budget_exceeded")[0]["marked_duration_s"],
            0.0)

    def test_call_duration_s_fallback_warns_over_time(self):
        res = G.check_clip_card(_clean_card(
            call_duration_s=25, call_index=1))
        w = _warns(res, "clip_call_budget_exceeded")[0]
        self.assertEqual(w["marked_duration_s"], 25.0)
        self.assertEqual(w["duration_source"], "card.call_duration_s")

    def test_call_index_2_without_start_state_warns(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(
            call_shots=shots, call_index=2,
            prompt="he lunges forward, blade sweeping down"))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "warning")
        w = _warns(res, "clip_start_state_missing")[0]
        self.assertEqual(w["call_index"], 2)
        self.assertEqual(w["call_index_source"], "card.call_index")
        self.assertIn("rewrite_hint", w)

    def test_call_index_2_with_start_state_prompt_passes(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(
            call_shots=shots, call_index=2,
            prompt="[START STATE] Mina at the bar, glass in her right hand; "
                   "he turns to the door and lunges"))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")
        self.assertEqual(_warns(res, "clip_start_state_missing"), [])

    def test_call_index_2_with_start_state_object_passes(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(
            call_shots=shots, call_index=2,
            start_state={"Mina": "at the bar, glass in right hand",
                         "prop": "knife on the floor"}))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")

    def test_call_index_1_does_not_need_start_state(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(call_shots=shots, call_index=1))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "pass")

    def test_call_index_string_digit_is_read(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(
            call_shots=shots, call_index="2"))
        self.assertEqual(len(_warns(res, "clip_start_state_missing")), 1)

    def test_budget_pass_but_call_index_missing_is_skipped(self):
        shots = [{"gen_duration_s": 2.0, "contact": True}]
        res = G.check_clip_card(_clean_card(call_shots=shots))
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "skipped")
        self.assertEqual(
            _reasons(res, "call_budget_and_start_state_guard"),
            ["call_index_undeclared"])

    def test_start_state_warning_with_metadata_skip_records_both(self):
        res = G.check_clip_card(_clean_card(
            call_index=2,
            prompt="[START STATE] Mina waits; he lunges, blade down"))
        # start_state satisfied, budget metadata missing -> skipped
        self.assertEqual(res["checks"]["call_budget_and_start_state_guard"],
                         "skipped")
        self.assertEqual(
            _reasons(res, "call_budget_and_start_state_guard"),
            ["call_metadata_undeclared"])

        res2 = G.check_clip_card(_clean_card(
            call_index=2, prompt="he lunges, blade down"))
        self.assertEqual(res2["checks"]["call_budget_and_start_state_guard"],
                         "warning")
        self.assertEqual(
            _reasons(res2, "call_budget_and_start_state_guard"),
            ["call_metadata_undeclared"])
        self.assertTrue(_warns(res2, "clip_start_state_missing"))


# ---------------------------------------------------------------------
# 8. opt-in contract, exports, overrides, cards mode, CLI, MCP
# ---------------------------------------------------------------------

class TestKolboOptInContractAndTooling(unittest.TestCase):
    def test_check_names_and_rules_registered(self):
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in NEW_RULES:
            self.assertIn(rule, G.RULES)
            self.assertEqual(G.RULES[rule][1], "warning")
            self.assertIn(G.RULES[rule][0], NEW_CHECKS)

    def test_exports_and_constants(self):
        for name in ("UNEXECUTED_REASONS",
                     "MODEL_MODE_SEEDANCE_MULTI_DNA",
                     "MODEL_MODE_FLOW_I2V_CHAIN", "NO_MUSIC_EXCLUSIONS",
                     "CALL_BUDGET_NORMAL", "CALL_BUDGET_REPAIR"):
            self.assertIn(name, G.__all__)
        self.assertEqual(G.MODEL_MODE_SEEDANCE_MULTI_DNA,
                         "seedance_multi_dna")
        self.assertEqual(G.MODEL_MODE_FLOW_I2V_CHAIN, "flow_i2v_chain")
        self.assertEqual(G.CALL_BUDGET_NORMAL,
                         {"max_shots": 7, "max_seconds": 20.0})
        self.assertEqual(G.CALL_BUDGET_REPAIR,
                         {"max_shots": 5, "max_seconds": 14.0})
        self.assertEqual(G.UNEXECUTED_REASONS, UNEXECUTED_REASONS)
        self.assertEqual([n for n, _ in G.NO_MUSIC_EXCLUSIONS],
                         ["riser", "stinger", "drone", "bass_hit"])

    def test_docstring_annotations(self):
        for word in NEW_CHECKS + NEW_RULES + KOLBO_ATTR + ("2026-12-31",):
            self.assertIn(word, G.__doc__, word)
        self.assertIn("unexecuted_reason", G.__doc__)

    def test_legacy_card_has_all_seven_skipped_with_unexecuted_records(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"],
                         {"errors": 0, "warnings": 0, "overrides": 0})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped", name)
            recs = _unexec(res, name)
            self.assertTrue(recs, name)
            for rec in recs:
                self.assertEqual(rec["status"], "skipped")
                self.assertIn(rec["unexecuted_reason"], UNEXECUTED_REASONS)
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "skipped")

    def test_other_option_scopes_do_not_enable_new_checks(self):
        card = _clean_card(
            prompt="she speaks the line, coat trailing mid-turn",
            shot_purpose="she says the line as the camera pushes in",
            camera_intent="slow push-in on her face",
            angle="three_quarter_left", framing="medium", no_vfx=True)
        res = G.check_clip_card(card, options={
            "directing_gates": True, "pregen_declaration": True,
            "mid_transition_split": True, "turnaround_separation": True,
            "sky_cloud_sea_gradient": True, "mucha_closed_loop_gaze": True,
            "reference_sheet_leak_guard": True, "repair_3line_contract": True,
            "end_frame_guard": True, "camera_facing_gaze_guard": True,
            "enforce_light_falloff": True,
            "handoff_and_obstacle_side_guard": True,
            "multishot_min_duration_and_carryover": True})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped", name)
        self.assertFalse(any(w["rule"] in NEW_RULES
                             for w in res.get("warnings", [])))

    def test_override_off_and_strict(self):
        card = _clean_card(model_mode="seedance_multi_dna",
                           storyboard_still=True)
        res = G.check_clip_card(card, options={
            "overrides": {"clip_prior_take_frame_ref": "user asked"}})
        self.assertEqual(res["checks"]["no_prior_take_frame_ref"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        res_off = G.check_clip_card(card, options={
            "checks": {"no_prior_take_frame_ref": "off"}})
        self.assertEqual(res_off["checks"]["no_prior_take_frame_ref"], "off")
        res_strict = G.check_clip_card(card, options={"strict": True})
        self.assertEqual(res_strict["checks"]["no_prior_take_frame_ref"],
                         "error")
        self.assertFalse(res_strict["passed"])
        self.assertEqual(len(_errs(res_strict, "clip_prior_take_frame_ref")),
                         1)

    def test_override_no_music_and_call_budget(self):
        card = _clean_card(prompt="he walks, no music")
        res = G.check_clip_card(card, options={
            "overrides": {"clip_no_music_underspecified": "silent trailer"}})
        self.assertEqual(res["checks"]["no_music_extended_guard"], "override")
        shots = [{"gen_duration_s": 3.0, "dialogue": True}
                 for _ in range(9)]
        card2 = _clean_card(call_shots=shots, call_index=1)
        res2 = G.check_clip_card(card2, options={
            "checks": {"call_budget_and_start_state_guard": "off"}})
        self.assertEqual(
            res2["checks"]["call_budget_and_start_state_guard"], "off")

    def test_check_clip_cards_scopes_and_aggregates_unexecuted(self):
        cards = [
            _clean_card(clip_id="c1", model_mode="flow_i2v_chain"),
            _clean_card(clip_id="c2", model_mode="seedance_multi_dna",
                        storyboard_still=True),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(
            res["cards"][0]["checks"]["no_prior_take_frame_ref"], "skipped")
        self.assertEqual(
            res["cards"][1]["checks"]["no_prior_take_frame_ref"], "warning")
        unex = [u for u in res["unexecuted"]
                if u["check"] == "no_prior_take_frame_ref"]
        self.assertEqual([(u["card_index"], u["clip_id"],
                           u["unexecuted_reason"]) for u in unex],
                         [(0, "c1", "conflict_resolved_flow_i2v_chain")])
        notes = _notes(res, "no_prior_take_frame_vs_frame_chain")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["clip_id"], "c1")

    def test_cli_card_legacy_and_warning(self):
        legacy = _clean_card()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(legacy, ensure_ascii=False),
                            encoding="utf-8")
            base = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(base.returncode, 0, base.stderr[-300:])
            body = json.loads(base.stdout)
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "skipped", name)
            reasons = {}
            for u in body.get("unexecuted", []):
                reasons.setdefault(u["check"], []).append(
                    u["unexecuted_reason"])
            self.assertEqual(reasons["no_prior_take_frame_ref"],
                             ["model_mode_undeclared"])
            self.assertEqual(reasons["camera_axis_side_and_geography"],
                             ["camera_axis_undeclared"])
            self.assertEqual(reasons["realtime_no_slowmo_and_jump_beats"],
                             ["motion_policy_undeclared"])
            self.assertEqual(reasons["negative_two_cast_tag_guard"],
                             ["fewer_than_two_cast_tags"])
            self.assertEqual(reasons["no_music_extended_guard"],
                             ["no_music_policy_undeclared"])
            self.assertEqual(reasons["unnamed_standin_guard"],
                             ["cast_tags_undeclared"])
            self.assertEqual(reasons["call_budget_and_start_state_guard"],
                             ["call_metadata_undeclared",
                              "call_index_undeclared"])
            warn_card = _clean_card(
                model_mode="seedance_multi_dna", storyboard_still=True,
                slow_motion=False,
                prompt="no text, he runs; no music")
            path.write_text(json.dumps(warn_card, ensure_ascii=False),
                            encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            body = json.loads(proc.stdout)
            self.assertTrue(body["passed"])
            self.assertEqual(
                body["checks"]["no_prior_take_frame_ref"], "warning")
            self.assertEqual(
                body["checks"]["realtime_no_slowmo_and_jump_beats"], "warning")
            self.assertEqual(body["checks"]["no_music_extended_guard"],
                             "warning")
            rules = {w["rule"] for w in body.get("warnings", [])}
            self.assertIn("clip_prior_take_frame_ref", rules)
            self.assertIn("clip_realtime_policy_unstated", rules)
            self.assertIn("clip_no_music_underspecified", rules)

    def test_mcp_tool_count_and_new_rules_exposed(self):
        try:
            import server as mcp_server
        except Exception as exc:  # pragma: no cover - optional mcp install
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            self.assertEqual(len(tools), 55)  # no new MCP tool added
            tool = next(t for t in tools if t.name == "clip_gate_check")
            desc = tool.description
            for word in NEW_CHECKS + NEW_RULES + UNEXECUTED_REASONS + (
                    "Zoharvan12/kolbo-skills", "MIT License", "unexecuted"):
                self.assertIn(word, desc, word)
            legacy = await mcp_server.mcp.call_tool(
                "clip_gate_check", {"card": _clean_card()})
            lbody = legacy.structured_content
            self.assertEqual(lbody["counts"]["warnings"], 0)
            self.assertNotIn("notes", lbody)
            for name in NEW_CHECKS:
                self.assertEqual(lbody["checks"][name], "skipped", name)
            self.assertEqual(
                {u["check"]: u["unexecuted_reason"]
                 for u in lbody["unexecuted"]}["no_prior_take_frame_ref"],
                "model_mode_undeclared")
            self.assertEqual(
                lbody["unexecuted"][0]["status"], "skipped")
            card = _clean_card(
                model_mode="seedance_multi_dna", storyboard_still=True,
                prev_camera_axis_side="left", camera={"axis_side": "right"},
                slow_motion=False, jump_beat=True,
                multi_shot_single_dialogue=True,
                prompt="No @Mina and @Joon touch. a third man waits by the "
                       "door. he jumps high in the air; no music")
            card["cast_tags"] = ["@Mina", "@Joon"]
            card["call_shots"] = [{"gen_duration_s": 3.0, "dialogue": True}
                                  for _ in range(8)]
            card["call_index"] = 2
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check", {"card": card})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "warning", name)
            rules = {w["rule"] for w in body.get("warnings", [])}
            for rule in NEW_RULES:
                self.assertIn(rule, rules, rule)

        asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
