#!/usr/bin/env python3
"""Unit tests for the 2026-12-31 opt-in @DeepDive_KR 9원칙 5 rules and the
cross-rule conflict resolution layer.

[원문] @DeepDive_KR 「AI 영상 크레딧 절약 9원칙」 (2026-12-31) 기반 참고 규칙 —
생성기 강제 아님.  clip_gate.py additions (all opt-in, warning only, 0 new
MCP tools -> 55 stay):

  * end_frame_guard — has_end_frame / end_frame / end_frame_spec ->
      bare end frame -> clip_end_frame_checklist_missing
      end_frame_spec missing any of is_exact_end_moment ·
      reachable_in_duration · result_state_not_pose ·
      same_headcount_and_positions -> clip_end_frame_spec_incomplete
      (previous-last-frame -> next START frame chaining does NOT trigger)
  * camera_facing_gaze_guard — enforce_non_camera_gaze: true ->
      KO/EN lens-facing wording -> clip_camera_facing_gaze
      (allow_fourth_wall / is_symbolic_loop / mucha auto-allow)
  * single_color_light_bleed_guard — enforce_light_falloff: true ->
      bare colored artificial/local light missing falloff or base colors ->
      clip_single_color_light_bleed (natural sky/sea gradients exempt)
  * handoff_and_obstacle_side_guard — handoff_action /
      obstacle_side_required / two_hand_action ->
      clip_handoff_recipient_hand_missing / clip_obstacle_side_missing /
      clip_two_hand_roles_missing
  * multishot_min_duration_and_carryover — multishot_cuts /
      carryover_states -> clip_multishot_cut_too_short /
      clip_carryover_state_missing (gen_duration_s enforced >= 1.0 s,
      short edit_duration_s allowed -> "trim in post" note)
  * rule_conflict_resolution — 5 exact conflicts:
      clip_conflict_first_frame_mode (reference sheet first frame + frame
      chain), natural gradient exemption, symbolic loop fourth-wall allow,
      gen/edit duration split, shot-scale identity marker relaxation.

Run:  python3 tests/test_deepdive_9tips_optin.py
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
    "end_frame_guard",
    "camera_facing_gaze_guard",
    "single_color_light_bleed_guard",
    "handoff_and_obstacle_side_guard",
    "multishot_min_duration_and_carryover",
    "rule_conflict_resolution",
)
END_FRAME_RULES = ("clip_end_frame_checklist_missing",
                   "clip_end_frame_spec_incomplete")
GAZE_RULES = ("clip_camera_facing_gaze",)
LIGHT_RULES = ("clip_single_color_light_bleed",)
HANDOFF_RULES = ("clip_handoff_recipient_hand_missing",
                 "clip_obstacle_side_missing",
                 "clip_two_hand_roles_missing")
MULTISHOT_RULES = ("clip_multishot_cut_too_short",
                   "clip_carryover_state_missing")
CONFLICT_RULES = ("clip_conflict_first_frame_mode",)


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


def _errs(res, rule):
    return [e for e in res.get("errors", []) if e["rule"] == rule]


def _warns(res, rule):
    return [w for w in res.get("warnings", []) if w["rule"] == rule]


def _notes(res, conflict=None):
    notes = res.get("notes", [])
    if conflict is None:
        return notes
    return [n for n in notes if n.get("conflict") == conflict]


# ---------------------------------------------------------------------
# 1. end_frame_guard (9원칙 ①)
# ---------------------------------------------------------------------

class TestEndFrameGuard(unittest.TestCase):
    def test_legacy_card_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"],
                         {"errors": 0, "warnings": 0, "overrides": 0})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_bare_has_end_frame_warns_checklist_missing(self):
        res = G.check_clip_card(_clean_card(has_end_frame=True))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["end_frame_guard"], "warning")
        w = _warns(res, "clip_end_frame_checklist_missing")[0]
        self.assertEqual(w["missing_conditions"],
                         list(G.END_FRAME_CONDITIONS))
        self.assertEqual(w["rewrite_hint"], G.END_FRAME_CHECKLIST_HINT)
        self.assertIn("is_exact_end_moment", w["rewrite_hint"])

    def test_bare_end_frame_path_warns_checklist_missing(self):
        res = G.check_clip_card(
            _clean_card(end_frame="stills/c01_end.png"))
        self.assertEqual(res["checks"]["end_frame_guard"], "warning")
        self.assertEqual(len(_warns(res, "clip_end_frame_checklist_missing")), 1)

    def test_has_end_frame_false_stays_skipped(self):
        res = G.check_clip_card(_clean_card(has_end_frame=False))
        self.assertEqual(res["checks"]["end_frame_guard"], "skipped")

    def test_partial_spec_warns_incomplete(self):
        res = G.check_clip_card(_clean_card(end_frame_spec={
            "is_exact_end_moment": True,
            "reachable_in_duration": True,
        }))
        self.assertEqual(res["checks"]["end_frame_guard"], "warning")
        w = _warns(res, "clip_end_frame_spec_incomplete")[0]
        self.assertEqual(w["missing_conditions"],
                         ["result_state_not_pose",
                          "same_headcount_and_positions"])
        self.assertEqual(w["declared_conditions"],
                         list(G.END_FRAME_CONDITIONS))

    def test_false_condition_warns_incomplete(self):
        spec = {k: True for k in G.END_FRAME_CONDITIONS}
        spec["reachable_in_duration"] = False
        res = G.check_clip_card(_clean_card(end_frame_spec=spec))
        w = _warns(res, "clip_end_frame_spec_incomplete")[0]
        self.assertEqual(w["missing_conditions"], ["reachable_in_duration"])

    def test_complete_spec_passes(self):
        spec = {k: True for k in G.END_FRAME_CONDITIONS}
        res = G.check_clip_card(_clean_card(end_frame_spec=spec))
        self.assertEqual(res["checks"]["end_frame_guard"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_complete_spec_as_has_end_frame_dict_passes(self):
        spec = {k: "yes" for k in G.END_FRAME_CONDITIONS}
        res = G.check_clip_card(_clean_card(has_end_frame=spec))
        self.assertEqual(res["checks"]["end_frame_guard"], "pass")

    def test_start_frame_chaining_does_not_trigger(self):
        """Previous clip's last frame -> next clip's START frame is OK."""
        res = G.check_clip_card(_clean_card(
            start_frame_ref="prev_end_frame:c01",
            prev_end_frame_ref="frames/c01_end.png",
            start_frame_is_previous_last=True,
            frame_chain=True,
        ))
        self.assertEqual(res["checks"]["end_frame_guard"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_option_flag_only_without_end_frame_passes(self):
        res = G.check_clip_card(_clean_card(),
                                options={"end_frame_guard": True})
        self.assertEqual(res["checks"]["end_frame_guard"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_option_spec_is_read(self):
        res = G.check_clip_card(_clean_card(), options={
            "end_frame_spec": {k: True for k in G.END_FRAME_CONDITIONS}})
        self.assertEqual(res["checks"]["end_frame_guard"], "pass")


# ---------------------------------------------------------------------
# 2. camera_facing_gaze_guard (9원칙 ④)
# ---------------------------------------------------------------------

class TestCameraFacingGazeGuard(unittest.TestCase):
    def test_undeclared_prompt_with_lens_facing_is_skipped(self):
        res = G.check_clip_card(
            _clean_card(prompt="그녀는 카메라를 향해 걸어온다"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_korean_lens_facing_warns(self):
        for prompt in ("그녀는 가슴을 렌즈로 향해 웃는다",
                       "그는 카메라를 향해 고개를 돌린다",
                       "그녀의 눈이 카메라를 응시한다"):
            res = G.check_clip_card(_clean_card(
                enforce_non_camera_gaze=True, prompt=prompt))
            self.assertEqual(res["checks"]["camera_facing_gaze_guard"],
                             "warning", prompt)
            w = _warns(res, "clip_camera_facing_gaze")[0]
            self.assertTrue(w["matches"])
            self.assertEqual(w["allow_flag"], "allow_fourth_wall")

    def test_english_lens_facing_warns(self):
        for prompt in ("chest toward the camera as he steps in",
                       "she is facing the camera in the doorway",
                       "looking directly at camera, she smiles",
                       "the camera-facing pose holds for a beat"):
            res = G.check_clip_card(_clean_card(
                enforce_non_camera_gaze=True, prompt=prompt))
            self.assertEqual(res["checks"]["camera_facing_gaze_guard"],
                             "warning", prompt)
            self.assertTrue(res["warnings"])

    def test_negated_lens_facing_is_ignored(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True,
            prompt="she never looks at the camera; eyes on her sister"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")
        res2 = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True,
            prompt="그녀는 카메라를 향하지 않고 상대를 본다"))
        self.assertEqual(res2["checks"]["camera_facing_gaze_guard"], "pass")

    def test_non_lens_prompt_passes(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True,
            prompt="she faces her sister across the table and speaks"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")

    def test_allow_fourth_wall_passes(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True, allow_fourth_wall=True,
            prompt="she turns to face the camera and smiles"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_symbolic_loop_passes(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True, is_symbolic_loop=True,
            prompt="she looks directly at the camera inside the flower ring"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")

    def test_mucha_closed_loop_auto_allows_and_notes_conflict(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True, mucha_closed_loop_gaze=True,
            prompt="she looks directly at the camera inside the flower ring"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "pass")
        notes = _notes(res, "camera_facing_gaze_vs_symbolic_loop")
        self.assertEqual(len(notes), 1)
        self.assertIn("mucha_closed_loop_gaze", notes[0]["sources"]["symbolic_loop"])

    def test_option_flag_opt_in(self):
        res = G.check_clip_card(
            _clean_card(prompt="she looks at the camera lens"),
            options={"enforce_non_camera_gaze": True})
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "warning")


# ---------------------------------------------------------------------
# 3. single_color_light_bleed_guard (9원칙 ⑤)
# ---------------------------------------------------------------------

class TestSingleColorLightBleedGuard(unittest.TestCase):
    def test_undeclared_colored_light_is_skipped(self):
        res = G.check_clip_card(_clean_card(prompt="red lighting floods the room"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_korean_bare_colored_light_warns(self):
        for prompt in ("붉은 조명이 방을 채운다", "파란 빛이 복도를 덮는다"):
            res = G.check_clip_card(_clean_card(
                enforce_light_falloff=True, prompt=prompt))
            self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                             "warning", prompt)
            w = _warns(res, "clip_single_color_light_bleed")[0]
            self.assertEqual(w["missing"],
                             ["local_falloff_constraint",
                              "surface_base_colors"])

    def test_english_bare_colored_light_warns(self):
        for prompt in ("red lighting floods the room",
                       "neon blue light washes over everything"):
            res = G.check_clip_card(_clean_card(
                enforce_light_falloff=True, prompt=prompt))
            self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                             "warning", prompt)

    def test_falloff_and_base_colors_pass(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="red lighting falls within 1m of the lamp on gray concrete "
                   "walls and a stained white ceiling"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "pass")
        res_ko = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="회색 콘크리트 벽에 붉은 조명이 전등 1m 이내로 든다"))
        self.assertEqual(res_ko["checks"]["single_color_light_bleed_guard"],
                         "pass")

    def test_missing_each_part_is_reported(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="red lighting is localized within 1m of the lamp"))
        w = _warns(res, "clip_single_color_light_bleed")[0]
        self.assertEqual(w["missing"], ["surface_base_colors"])
        res2 = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="red lighting over gray concrete walls"))
        w2 = _warns(res2, "clip_single_color_light_bleed")[0]
        self.assertEqual(w2["missing"], ["local_falloff_constraint"])

    def test_natural_atmosphere_is_exempt(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="a teal gradient sea under a blue sky with blue light "
                   "shimmering on the waves"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "pass")
        res_ko = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="푸른 빛 바다 위로 하늘 그라데이션이 번진다"))
        self.assertEqual(res_ko["checks"]["single_color_light_bleed_guard"],
                         "pass")

    def test_sky_cloud_sea_gradient_conflict_exempts_natural_phrases(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True, sky_cloud_sea_gradient=True,
            prompt="a blue light glows over the teal sea gradient"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "pass")
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "pass")
        notes = _notes(res, "light_bleed_vs_natural_gradient")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["check"], "rule_conflict_resolution")

    def test_artificial_light_still_warns_when_sky_declared(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True, sky_cloud_sea_gradient=True,
            prompt="red lighting floods the alley"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "warning")

    def test_unrelated_color_surface_is_not_light(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True,
            prompt="she wears a red coat and ordered tea"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "pass")


# ---------------------------------------------------------------------
# 4. handoff_and_obstacle_side_guard (9원칙 ⑧·⑨)
# ---------------------------------------------------------------------

class TestHandoffAndObstacleSideGuard(unittest.TestCase):
    def test_undeclared_card_is_skipped(self):
        res = G.check_clip_card(_clean_card(
            prompt="she hands the envelope to him near the railing"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "skipped")

    def test_handoff_without_recipient_hand_warns(self):
        res = G.check_clip_card(_clean_card(
            handoff_action=True,
            prompt="she hands the envelope to him"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "warning")
        w = _warns(res, "clip_handoff_recipient_hand_missing")[0]
        self.assertIn("rewrite_hint", w)

    def test_handoff_with_wing_text_passes(self):
        res = G.check_clip_card(_clean_card(
            handoff_action=True,
            prompt="she hands the envelope to him; he takes it with his "
                   "left hand"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")
        res_ko = G.check_clip_card(_clean_card(
            handoff_action=True,
            prompt="그는 오른손으로 봉투를 받는다"))
        self.assertEqual(res_ko["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")

    def test_handoff_structured_field_satisfies(self):
        res = G.check_clip_card(_clean_card(
            handoff_recipient_hand="right hand",
            prompt="she hands the envelope to him"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")

    def test_obstacle_without_side_warns_ko_and_en(self):
        for prompt in ("he vaults over the railing and lands",
                       "그는 난간을 넘어 착지한다",
                       "she steps around the pillar"):
            res = G.check_clip_card(_clean_card(
                obstacle_side_required=True, prompt=prompt))
            self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                             "warning", prompt)
            self.assertTrue(_warns(res, "clip_obstacle_side_missing"))

    def test_obstacle_with_side_passes(self):
        res = G.check_clip_card(_clean_card(
            obstacle_side_required=True,
            prompt="he stands in front of the railing and vaults over it"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")
        res_ko = G.check_clip_card(_clean_card(
            obstacle_side_required=True,
            prompt="그는 난간 앞쪽에 서서 뛰어넘는다"))
        self.assertEqual(res_ko["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")

    def test_obstacle_structured_field_satisfies(self):
        res = G.check_clip_card(_clean_card(
            obstacle_side="in front of the railing",
            prompt="he vaults over the railing and lands"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")

    def test_two_hand_without_roles_warns(self):
        res = G.check_clip_card(_clean_card(
            two_hand_action=True,
            prompt="he pulls the heavy latch with both hands"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "warning")
        self.assertTrue(_warns(res, "clip_two_hand_roles_missing"))

    def test_two_hand_with_both_roles_passes(self):
        res = G.check_clip_card(_clean_card(
            two_hand_action=True,
            prompt="the left hand holds the frame steady while the right "
                   "hand pulls the latch"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")
        res_ko = G.check_clip_card(_clean_card(
            two_hand_action=True,
            prompt="한 손은 고정하고 다른 손은 걸쇠를 당긴다"))
        self.assertEqual(res_ko["checks"]["handoff_and_obstacle_side_guard"],
                         "pass")

    def test_master_flag_applies_only_to_cues_present(self):
        res = G.check_clip_card(_clean_card(
            handoff_and_obstacle_side_guard=True,
            prompt="he pulls the heavy latch with both hands"))
        self.assertEqual(res["checks"]["handoff_and_obstacle_side_guard"],
                         "warning")
        rules = {w["rule"] for w in res["warnings"]}
        self.assertIn("clip_two_hand_roles_missing", rules)
        self.assertNotIn("clip_handoff_recipient_hand_missing", rules)
        self.assertNotIn("clip_obstacle_side_missing", rules)


# ---------------------------------------------------------------------
# 5. multishot_min_duration_and_carryover (9원칙 ②·⑦)
# ---------------------------------------------------------------------

class TestMultishotMinDurationAndCarryover(unittest.TestCase):
    def test_undeclared_card_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "skipped")

    def test_short_duration_warns(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "a", "duration_s": 1.2},
            {"cut_id": "b", "duration": "0.35s"},
        ]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "warning")
        w = _warns(res, "clip_multishot_cut_too_short")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["cut_id"], "b")
        self.assertEqual(w[0]["min_duration_s"], 1.0)
        self.assertAlmostEqual(w[0]["duration_s"], 0.35)

    def test_gen_duration_short_is_flagged_even_with_long_edit(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "a", "gen_duration_s": 0.5, "edit_duration_s": 0.5}]))
        self.assertEqual(
            len(_warns(res, "clip_multishot_cut_too_short")), 1)

    def test_short_edit_duration_is_allowed_with_trim_note(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "impact", "gen_duration_s": 1.2,
             "edit_duration_s": 0.35},
            {"cut_id": "wide", "gen_duration_s": 1.5,
             "edit_duration_s": 0.8},
        ]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)
        notes = _notes(res, "multishot_min_duration_vs_fast_cut")
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["note"], "trim in post")
        self.assertEqual(notes[0]["cut_id"], "impact")
        self.assertAlmostEqual(notes[0]["edit_duration_s"], 0.35)
        self.assertEqual(notes[0]["gen_duration_s"], 1.2)

    def test_edit_duration_only_short_is_allowed_with_note(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "flash", "edit_duration_s": "0.4s"}]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")
        notes = _notes(res, "multishot_min_duration_vs_fast_cut")
        self.assertEqual(notes[0]["note"], "trim in post")
        self.assertIsNone(notes[0]["gen_duration_s"])

    def test_carryover_missing_warns_ko_and_en(self):
        res = G.check_clip_card(_clean_card(
            prompt="she walks into the room",
            carryover_states=["broken window", "wet clothes"]))
        w = _warns(res, "clip_carryover_state_missing")
        self.assertEqual({x["state"] for x in w},
                         {"broken window", "wet clothes"})
        res_ko = G.check_clip_card(_clean_card(
            prompt="그녀가 방으로 들어온다",
            carryover_states=["깨진 창", "젖은 옷"]))
        self.assertEqual(
            {x["state"] for x in _warns(res_ko,
                                        "clip_carryover_state_missing")},
            {"깨진 창", "젖은 옷"})

    def test_carryover_present_passes(self):
        res = G.check_clip_card(_clean_card(
            prompt="the wet clothes cling to her as the broken window "
                   "frame is still shaking",
            carryover_states=["broken window", "wet clothes"]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")
        res_ko = G.check_clip_card(_clean_card(
            prompt="깨진 창 사이로 바람이 들어오고 그녀의 옷은 젖은 채다",
            carryover_states=["깨진 창", "젖은 옷"]))
        self.assertEqual(
            res_ko["checks"]["multishot_min_duration_and_carryover"], "pass")

    def test_carryover_dict_entries_and_cut_prompts(self):
        res = G.check_clip_card(_clean_card(
            multishot_cuts=[
                {"cut_id": "a", "duration_s": 1.2,
                 "prompt": "broken glass shatters across the floor"}],
            carryover_states=[{"state": "broken glass"}]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")

    def test_empty_multishot_list_declared_passes(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")


# ---------------------------------------------------------------------
# 6. Cross-rule conflict resolution layer (5 exact conflicts)
# ---------------------------------------------------------------------

class TestConflictResolution(unittest.TestCase):
    # --- #1 reference sheet first frame vs frame chain / end_frame_guard ---
    def test_conflict1_reference_sheet_plus_frame_chain_warns(self):
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True, frame_chain=True))
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "warning")
        w = _warns(res, "clip_conflict_first_frame_mode")[0]
        self.assertEqual(w["conflict"], "reference_sheet_vs_frame_chain")
        resd = w["resolution"]
        self.assertEqual(
            resd["keep_as_frame1"], "previous_last_frame")
        self.assertEqual(
            resd["move_reference_sheet_to"], "@ImageN design-reference slot")
        self.assertIn("disable_frame_chaining", resd["alternative"])
        self.assertEqual(w["conflict_sources"]["reference_sheet"],
                         "card.first_frame_is_reference_sheet")
        self.assertEqual(w["conflict_sources"]["frame_chain"],
                         "card.frame_chain")

    def test_conflict1_start_frame_is_previous_last_and_start_ref(self):
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            start_frame_is_previous_last=True))
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "warning")
        res2 = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            start_frame_ref="prev_end_frame:c01"))
        self.assertTrue(_warns(res2, "clip_conflict_first_frame_mode"))

    def test_conflict1_needs_both_sides(self):
        res = G.check_clip_card(
            _clean_card(first_frame_is_reference_sheet=True))
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "skipped")
        res2 = G.check_clip_card(_clean_card(frame_chain=True))
        self.assertEqual(res2["checks"]["rule_conflict_resolution"], "skipped")

    # --- #2 light bleed guard vs natural sky/sea gradient ---
    def test_conflict2_note_and_natural_exemption(self):
        res = G.check_clip_card(_clean_card(
            enforce_light_falloff=True, sky_cloud_sea_gradient=True,
            prompt="teal gradient sea and a saturated blue sky"))
        self.assertEqual(res["checks"]["single_color_light_bleed_guard"],
                         "pass")
        notes = _notes(res, "light_bleed_vs_natural_gradient")
        self.assertEqual(len(notes), 1)
        self.assertIn("scene_gradient", notes[0]["note"].replace(
            "atmospheric ", "scene_"))

    # --- #3 camera_facing_gaze_guard vs Mucha closed-loop ---
    def test_conflict3_symbolic_loop_auto_allow(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True, is_symbolic_loop=True,
            prompt="가슴을 렌즈로 향한 채 꽃 고리 안에 선다"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "pass")
        notes = _notes(res, "camera_facing_gaze_vs_symbolic_loop")
        self.assertEqual(len(notes), 1)
        self.assertIn("card.is_symbolic_loop",
                      notes[0]["sources"]["symbolic_loop"])

    def test_conflict3_narrative_shot_still_flagged(self):
        res = G.check_clip_card(_clean_card(
            enforce_non_camera_gaze=True,
            prompt="he turns his chest toward the camera during the argument"))
        self.assertEqual(res["checks"]["camera_facing_gaze_guard"], "warning")

    # --- #4 multishot min duration vs fast-cut rhythm edits ---
    def test_conflict4_gen_vs_edit_duration_split(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "fast", "gen_duration_s": 1.0,
             "edit_duration_s": 0.35},
            {"cut_id": "slow", "gen_duration_s": 2.0,
             "edit_duration_s": 1.4},
        ]))
        self.assertEqual(
            res["checks"]["multishot_min_duration_and_carryover"], "pass")
        notes = _notes(res, "multishot_min_duration_vs_fast_cut")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["note"], "trim in post")
        self.assertEqual(notes[0]["cut_id"], "fast")

    def test_conflict4_generation_duration_still_enforced(self):
        res = G.check_clip_card(_clean_card(multishot_cuts=[
            {"cut_id": "too-short-gen", "gen_duration_s": 0.35,
             "edit_duration_s": 0.35}]))
        self.assertEqual(
            len(_warns(res, "clip_multishot_cut_too_short")), 1)
        self.assertEqual(
            len(_notes(res, "multishot_min_duration_vs_fast_cut")), 1)

    # --- #5 identity_marker_floor vs shot scale ---
    def test_conflict5_ecu_relaxes_to_one(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear"],
            shot_size="ECU", prompt="the silver hairpin glints"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")
        self.assertEqual(res["checks"]["rule_conflict_resolution"], "pass")
        notes = _notes(res, "identity_marker_floor_vs_shot_scale")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["min_visible_markers"], 1)
        self.assertEqual(notes[0]["shot_scale"], "ECU")

    def test_conflict5_ecu_zero_markers_still_warns(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring"],
            shot_size="ECU", prompt="her eyes widen in the doorway"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        self.assertEqual(
            _warns(res, "clip_identity_marker_floor_unmet")[0]
            ["min_visible_markers"], 1)

    def test_conflict5_insert_and_detail_relax_to_zero(self):
        for scale in ("INSERT", "DETAIL", "insert shot"):
            res = G.check_clip_card(_clean_card(
                identity_markers=["silver hairpin", "gold ring"],
                shot_scale=scale, prompt="a hand gripping the cold latch"))
            self.assertEqual(res["checks"]["identity_marker_floor"], "pass",
                             scale)
            notes = _notes(res, "identity_marker_floor_vs_shot_scale")
            self.assertEqual(notes[0]["min_visible_markers"], 0)

    def test_conflict5_silhouette_relaxes_to_one(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear"],
            shot_size="SILHOUETTE",
            prompt="a lone silhouette with a silver hairpin against the mist"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")
        notes = _notes(res, "identity_marker_floor_vs_shot_scale")
        self.assertEqual(notes[0]["min_visible_markers"], 1)

    def test_conflict5_cu_mcu_ms_ws_keep_two(self):
        for scale in ("CU", "MCU", "MS", "WS"):
            res = G.check_clip_card(_clean_card(
                identity_markers=["silver hairpin", "gold ring", "torn ear"],
                shot_size=scale, prompt="the silver hairpin glints"))
            self.assertEqual(res["checks"]["identity_marker_floor"],
                             "warning", scale)
            self.assertEqual(
                _warns(res, "clip_identity_marker_floor_unmet")[0]
                ["min_visible_markers"], 2)
            self.assertEqual(
                _notes(res, "identity_marker_floor_vs_shot_scale"), [])

    def test_conflict5_explicit_min_visible_wins(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear"],
            min_visible_markers=2, shot_size="ECU",
            prompt="the silver hairpin glints"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        self.assertEqual(
            _warns(res, "clip_identity_marker_floor_unmet")[0]
            ["min_visible_markers"], 2)
        self.assertEqual(
            _notes(res, "identity_marker_floor_vs_shot_scale"), [])


# ---------------------------------------------------------------------
# 7. Opt-in contract, exports, override/off/strict, cards scope, CLI, MCP
# ---------------------------------------------------------------------

class TestOptInContractAndTooling(unittest.TestCase):
    def test_check_names_and_rules_registered(self):
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in (END_FRAME_RULES + GAZE_RULES + LIGHT_RULES
                     + HANDOFF_RULES + MULTISHOT_RULES + CONFLICT_RULES):
            self.assertIn(rule, G.RULES)
            self.assertEqual(G.RULES[rule][1], "warning")

    def test_exports_and_constants(self):
        for name in ("END_FRAME_CONDITIONS", "END_FRAME_CHECKLIST_HINT",
                     "CAMERA_FACING_GAZE_RULE_KEYS", "LIGHT_BLEED_RULE_KEYS",
                     "HANDOFF_OBSTACLE_RULE_KEYS",
                     "MULTISHOT_MIN_DURATION_S", "MULTISHOT_RULE_KEYS",
                     "FIRST_FRAME_MODE_CONFLICT_RULE",
                     "SHOT_SCALE_MARKER_CAPS"):
            self.assertIn(name, G.__all__)
        self.assertEqual(G.END_FRAME_CONDITIONS,
                         ("is_exact_end_moment", "reachable_in_duration",
                          "result_state_not_pose",
                          "same_headcount_and_positions"))
        self.assertEqual(G.MULTISHOT_MIN_DURATION_S, 1.0)
        self.assertEqual(G.SHOT_SCALE_MARKER_CAPS["insert"], 0)
        self.assertEqual(G.SHOT_SCALE_MARKER_CAPS["ecu"], 1)

    def test_docstring_annotations(self):
        for word in NEW_CHECKS + ("@DeepDive_KR", "2026-12-31", "[원문]"):
            self.assertIn(word, G.__doc__)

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
            "reference_sheet_leak_guard": True, "repair_3line_contract": True})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_override_off_and_strict(self):
        card = _clean_card(has_end_frame=True)
        res = G.check_clip_card(card, options={
            "overrides": {"clip_end_frame_checklist_missing": "intentional"}})
        self.assertEqual(res["checks"]["end_frame_guard"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        res_off = G.check_clip_card(card, options={
            "checks": {"end_frame_guard": "off"}})
        self.assertEqual(res_off["checks"]["end_frame_guard"], "off")
        res_strict = G.check_clip_card(card, options={"strict": True})
        self.assertEqual(res_strict["checks"]["end_frame_guard"], "error")
        self.assertFalse(res_strict["passed"])

    def test_check_clip_cards_scopes_new_rules_per_card(self):
        cards = [
            _clean_card(clip_id="c1", has_end_frame=True),
            _clean_card(clip_id="c2", enforce_non_camera_gaze=True,
                        prompt="she faces the camera as she speaks"),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(res["cards"][0]["checks"]["end_frame_guard"],
                         "warning")
        self.assertEqual(
            res["cards"][0]["checks"]["camera_facing_gaze_guard"], "skipped")
        self.assertEqual(
            res["cards"][1]["checks"]["camera_facing_gaze_guard"], "warning")
        self.assertEqual(res["cards"][1]["checks"]["end_frame_guard"],
                         "skipped")

    def test_cli_card_flags_opt_in(self):
        card = _clean_card(
            has_end_frame=True, prompt="she faces the camera under the arch")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(card, ensure_ascii=False),
                            encoding="utf-8")
            base = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(base.returncode, 0, base.stderr[-300:])
            body = json.loads(base.stdout)
            self.assertEqual(body["checks"]["end_frame_guard"], "warning")
            self.assertEqual(
                body["checks"]["camera_facing_gaze_guard"], "skipped")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path), "--end-frame-guard", "--gaze-guard",
                 "--light-falloff", "--handoff-guard", "--multishot-guard"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            body = json.loads(proc.stdout)
            self.assertTrue(body["passed"])
            self.assertEqual(body["checks"]["end_frame_guard"], "warning")
            self.assertEqual(
                body["checks"]["camera_facing_gaze_guard"], "warning")
            self.assertEqual(
                body["checks"]["single_color_light_bleed_guard"], "pass")
            self.assertEqual(
                body["checks"]["handoff_and_obstacle_side_guard"], "pass")
            self.assertEqual(
                body["checks"]["multishot_min_duration_and_carryover"],
                "skipped")
            self.assertEqual(body["checks"]["rule_conflict_resolution"],
                             "skipped")
            rules = {w["rule"] for w in body.get("warnings", [])}
            self.assertIn("clip_end_frame_checklist_missing", rules)
            self.assertIn("clip_camera_facing_gaze", rules)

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
            for word in NEW_CHECKS + (END_FRAME_RULES + GAZE_RULES
                                      + LIGHT_RULES + HANDOFF_RULES
                                      + MULTISHOT_RULES + CONFLICT_RULES
                                      + ("trim in post",)):
                self.assertIn(word, desc)
            card = _clean_card(
                has_end_frame=True,
                enforce_non_camera_gaze=True,
                enforce_light_falloff=True,
                handoff_action=True,
                prompt="she faces the camera under red lighting",
                multishot_cuts=[{"cut_id": "a", "duration_s": 0.35}],
                carryover_states=["broken window"],
                first_frame_is_reference_sheet=True, frame_chain=True)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check", {"card": card})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "warning")
            rules = {w["rule"] for w in body.get("warnings", [])}
            for rule in (("clip_end_frame_checklist_missing",) + GAZE_RULES
                         + LIGHT_RULES + ("clip_handoff_recipient_hand_missing",)
                         + MULTISHOT_RULES + CONFLICT_RULES):
                self.assertIn(rule, rules)
            legacy = await mcp_server.mcp.call_tool(
                "clip_gate_check", {"card": _clean_card()})
            lbody = legacy.structured_content
            self.assertEqual(lbody["counts"]["warnings"], 0)
            self.assertNotIn("notes", lbody)
            for name in NEW_CHECKS:
                self.assertEqual(lbody["checks"][name], "skipped")

        asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
