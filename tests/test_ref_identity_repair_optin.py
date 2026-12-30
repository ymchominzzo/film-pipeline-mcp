#!/usr/bin/env python3
"""Unit tests for the 2026-12-31 opt-in reference leak / identity / repair rules.

[원문] 2026-12-31 영상 레퍼런스 요약(guides/video-ref-digest-2026-12-31.md)
기반 참고 규칙 — 생성기 강제 아님.  clip_gate.py additions (all opt-in,
warning only, 0 new MCP tools -> 55 stay):

  * reference_sheet_leak_guard — #39 うきよ 설정화 본편 누출 방지:
      first_frame_is_reference_sheet: true ->
        (a) declaration (first frame is a reference sheet & not part of
            the film / hard cut to shot 1 / never shown again) ->
            clip_reference_sheet_declaration_missing
        (b) white-background / divider-line / panel-grid exclusion clause
            -> clip_reference_sheet_panel_exclusion_missing
      Pure helper compile_reference_sheet_header(panels, mob_desaturation)
      returns the canonical 3-sentence English REFERENCE SHEET. header +
      optional panel-role lines + mob desaturation note + exclusion clause.
  * identity_marker_floor — #39 うきよ ③ 식별점 4개 + 강성/연성 분리:
      identity_markers (and/or rigid_parts / soft_parts) declared ->
        fewer than min_visible_markers (default 2) in the shot prompt ->
            clip_identity_marker_floor_unmet
        a rigid part paired with a bend/stretch/deform verb in the same
        clause -> clip_rigid_part_deform (negated verbs ignored).
  * repair_3line_contract — #28 PENGUINJA ③ 수정 요청 3줄 포맷:
      repair_mode: true or repair_contract {keep, fix, pass_criterion} ->
        empty line -> clip_repair_contract_incomplete
        pass_criterion without a visible outcome ->
            clip_repair_pass_criterion_not_visible
  * diagnose_frame_drift(shape_mismatch, position_mismatch, repeated_action)
      — pure helper routing a bad frame: reference_sheet /
      previous_cut_last_frame / trim_edit_point (combined flags keep every
      needed step in priority order).

Run:  python3 tests/test_ref_identity_repair_optin.py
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

NEW_CHECKS = ("reference_sheet_leak_guard", "identity_marker_floor",
              "repair_3line_contract")
REF_RULES = ("clip_reference_sheet_declaration_missing",
             "clip_reference_sheet_panel_exclusion_missing")
IDENTITY_RULES = ("clip_identity_marker_floor_unmet", "clip_rigid_part_deform")
REPAIR_RULES = ("clip_repair_contract_incomplete",
                "clip_repair_pass_criterion_not_visible")

# 한국어 설정화 선언 예 (원문 요약의 3요소 + 배제 조항).
REF_KO = (
    "첫 프레임은 설정화이며 본편이 아니다. 다음 프레임에서 1번 컷으로 "
    "하드 컷, 설정화는 다시 나오지 않는다. 흰 배경과 패널 구분선은 "
    "노출하지 않는다."
)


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


# ---------------------------------------------------------------------
# 1. reference_sheet_leak_guard — 설정화 본편 누출 방지 (opt-in)
# ---------------------------------------------------------------------

class TestReferenceSheetLeakGuard(unittest.TestCase):
    def test_legacy_card_without_declaration_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_opt_in_bool_without_header_warns_both_rules(self):
        res = G.check_clip_card(_clean_card(first_frame_is_reference_sheet=True))
        self.assertTrue(res["passed"])  # warning, not an error
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "warning")
        w = _warns(res, "clip_reference_sheet_declaration_missing")[0]
        self.assertEqual(w["missing_parts"], [
            "first_frame_is_reference_sheet_not_part_of_film",
            "hard_cut_to_shot_1", "never_shown_again"])
        self.assertEqual(w["rewrite_hint"],
                         G.compile_reference_sheet_header(_clean_card(
                             first_frame_is_reference_sheet=True)))
        self.assertIn("REFERENCE SHEET.", w["rewrite_hint"])
        self.assertIn("[원문]", w["fix"])
        e = _warns(res, "clip_reference_sheet_panel_exclusion_missing")[0]
        self.assertEqual(e["rewrite_hint"],
                         G.REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE)

    def test_compiled_header_passes_both_rules(self):
        header = G.compile_reference_sheet_header()
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            prompt=_clean_card()["prompt"] + "\n" + header))
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_header_is_canonical_three_sentences_verbatim(self):
        header = G.REFERENCE_SHEET_HEADER
        self.assertTrue(header.startswith("REFERENCE SHEET. "))
        for sentence in (
            "The first frame is not part of the film: it is a reference "
            "sheet.",
            "The sheet is silent and is not shown: the film begins on the "
            "very next frame with a hard cut to shot 1, full frame, and "
            "never shows the sheet or its panels again.",
            "The panels are design reference only. People and places look "
            "exactly like their panels. Poses, framing and action come only "
            "from the text. All timings count from the cut.",
        ):
            self.assertIn(sentence, header)

    def test_header_panel_roles_and_mob_note_variants(self):
        fn = G.compile_reference_sheet_header
        roles = {"left": "full-body three-view",
                 "top right": "face close-up",
                 "bottom right": "background"}
        header = fn(roles)
        self.assertIn("Panel roles: left: full-body three-view; "
                      "top right: face close-up; bottom right: background.",
                      header)
        self.assertIn(G.MOB_DESATURATION_NOTE, header)
        self.assertIn(G.REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE, header)
        # list of strings / dict items / one string
        self.assertIn("Panel roles: left: full body; right: face.",
                      fn(["left: full body", "right: face."]))
        self.assertIn("Panel roles: left: full body; right: face.",
                      fn([{"panel": "left", "role": "full body"},
                          {"panel": "right", "role": "face"}]))
        self.assertIn("Panel roles: left: full body.",
                      fn("left: full body."))
        # mob desaturation off / custom note; exclusion off
        self.assertNotIn(G.MOB_DESATURATION_NOTE,
                         fn(mob_desaturation=False))
        self.assertIn("Mobs muted.", fn(mob_desaturation="Mobs muted."))
        self.assertNotIn(G.REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE,
                         fn(include_exclusion=False))
        # card dict accepted (reads reference_sheet_panels + mob_desaturation)
        card = _clean_card(first_frame_is_reference_sheet=True,
                           reference_sheet_panels=roles,
                           mob_desaturation=False)
        header = fn(card)
        self.assertIn("Panel roles: left: full-body three-view", header)
        self.assertNotIn(G.MOB_DESATURATION_NOTE, header)

    def test_card_header_field_passes_and_include_exclusion_false_warns(self):
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            reference_sheet_header=G.compile_reference_sheet_header()))
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "pass")
        res2 = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            reference_sheet_header=G.compile_reference_sheet_header(
                include_exclusion=False)))
        self.assertEqual(res2["checks"]["reference_sheet_leak_guard"],
                         "warning")
        self.assertEqual(_warns(res2, "clip_reference_sheet_declaration_missing"),
                         [])
        self.assertEqual(
            len(_warns(res2, "clip_reference_sheet_panel_exclusion_missing")), 1)

    def test_partial_declaration_reports_only_missing_parts(self):
        header = G.REFERENCE_SHEET_HEADER
        # drop only the "never shown again" phrase (keep hard cut to shot 1)
        no_never = header.replace(
            "never shows the sheet or its panels again", "ends there")
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            prompt=no_never + " " + G.REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE))
        w = _warns(res, "clip_reference_sheet_declaration_missing")[0]
        self.assertEqual(w["missing_parts"], ["never_shown_again"])
        self.assertEqual(
            _warns(res, "clip_reference_sheet_panel_exclusion_missing"), [])

    def test_korean_declaration_passes(self):
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True, prompt=REF_KO))
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_white_background_without_exclusion_is_not_enough(self):
        prompt = (G.REFERENCE_SHEET_HEADER + " The white background is "
                  "shown behind her.")
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True, prompt=prompt))
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "warning")
        self.assertEqual(
            len(_warns(res, "clip_reference_sheet_panel_exclusion_missing")), 1)

    def test_opt_in_aliases_options_and_opt_out(self):
        header = G.compile_reference_sheet_header()
        for key in ("first_frame_is_reference_sheet",
                    "first_frame_reference_sheet",
                    "reference_sheet_first_frame"):
            res = G.check_clip_card(_clean_card(**{key: True, "prompt": header}))
            self.assertEqual(res["checks"]["reference_sheet_leak_guard"],
                             "pass", key)
        res = G.check_clip_card(_clean_card(prompt=header),
                                options={"reference_sheet_leak_guard": True})
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"], "pass")
        for value in (False, "off", "none", "", {"enabled": False}):
            res = G.check_clip_card(
                _clean_card(first_frame_is_reference_sheet=value))
            self.assertEqual(res["checks"]["reference_sheet_leak_guard"],
                             "skipped", f"value={value!r}")

    def test_override_off_and_strict(self):
        res = G.check_clip_card(_clean_card(
            first_frame_is_reference_sheet=True,
            overrides={"reference_sheet_leak_guard": "작업용 테스트"}))
        self.assertEqual(res["checks"]["reference_sheet_leak_guard"],
                         "override")
        self.assertEqual(res["counts"]["overrides"], 2)  # both rules
        self.assertEqual(res["counts"]["warnings"], 0)
        res2 = G.check_clip_card(
            _clean_card(first_frame_is_reference_sheet=True),
            options={"checks": {"reference_sheet_leak_guard": "off"}})
        self.assertEqual(res2["checks"]["reference_sheet_leak_guard"], "off")
        res3 = G.check_clip_card(_clean_card(first_frame_is_reference_sheet=True),
                                 options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertEqual(
            len(_errs(res3, "clip_reference_sheet_declaration_missing")), 1)
        self.assertEqual(
            len(_errs(res3, "clip_reference_sheet_panel_exclusion_missing")), 1)


# ---------------------------------------------------------------------
# 2. identity_marker_floor — 식별점 하한 + 강성 부위 변형 금지 (opt-in)
# ---------------------------------------------------------------------

class TestIdentityMarkerFloor(unittest.TestCase):
    def test_opt_in_requires_markers_or_parts(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["identity_marker_floor"], "skipped")

    def test_two_of_four_markers_in_prompt_passes(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear",
                              "red sash"],
            prompt="she turns, her silver hairpin glints and the gold ring "
                   "catches the light"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_one_of_four_markers_warns_with_missing_list(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear",
                              "red sash"],
            prompt="she turns, her silver hairpin glints in the moonlight"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        w = _warns(res, "clip_identity_marker_floor_unmet")[0]
        self.assertEqual(w["min_visible_markers"], 2)
        self.assertEqual(w["matched_markers"], ["silver hairpin"])
        self.assertEqual(w["missing_markers"],
                         ["gold ring", "torn ear", "red sash"])
        self.assertEqual(w["identity_source"], "card")
        self.assertIn("silver hairpin", w["rewrite_hint"])
        self.assertIn("at least 2", w["rewrite_hint"])
        self.assertIn("[원문]", w["fix"])

    def test_min_visible_markers_override(self):
        card = _clean_card(
            identity_markers=["silver hairpin", "gold ring", "torn ear"],
            prompt="her silver hairpin and gold ring catch the light")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")
        res2 = G.check_clip_card({**card, "min_visible_markers": 3})
        self.assertEqual(res2["checks"]["identity_marker_floor"], "warning")
        self.assertEqual(
            _warns(res2, "clip_identity_marker_floor_unmet")[0]
            ["min_visible_markers"], 3)
        res3 = G.check_clip_card({**card, "min_visible_markers": 0})
        self.assertEqual(res3["checks"]["identity_marker_floor"], "pass")

    def test_english_token_boundary_and_plural(self):
        card = _clean_card(identity_markers=["ring", "horn"],
                           prompt="she brings the sword down, one horn "
                                  "glints")
        res = G.check_clip_card(card)
        # 'brings' must NOT match 'ring'; 'horn' matches; only 1 -> warn
        w = _warns(res, "clip_identity_marker_floor_unmet")[0]
        self.assertEqual(w["matched_markers"], ["horn"])
        self.assertEqual(w["missing_markers"], ["ring"])
        res2 = G.check_clip_card({**card,
                                  "prompt": "rings on both hands, horn "
                                            "glinting"})
        self.assertEqual(res2["checks"]["identity_marker_floor"], "pass")

    def test_korean_markers_substring_match(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["은빛 비녀", "금반지", "찢긴 귀"],
            prompt="그녀가 돌아서며 은빛 비녀가 번득이고 금반지가 빛난다"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")
        res2 = G.check_clip_card(_clean_card(
            identity_markers="은빛 비녀, 금반지, 찢긴 귀",
            prompt="그녀가 돌아서며 은빛 비녀만 번득인다"))
        self.assertEqual(res2["checks"]["identity_marker_floor"], "warning")
        self.assertEqual(
            _warns(res2, "clip_identity_marker_floor_unmet")[0]
            ["matched_markers"], ["은빛 비녀"])

    def test_rigid_part_deform_in_same_clause_warns(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring"],
            rigid_parts=["gold ring", "metal glasses"],
            soft_parts=["hair", "ribbon"],
            prompt="silver hairpin and gold ring glint; the metal glasses "
                   "bend in the wind"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        w = _warns(res, "clip_rigid_part_deform")[0]
        self.assertEqual(w["rigid_part"], "metal glasses")
        self.assertEqual(w["deform_verb"], "bend")
        self.assertIn("metal glasses bend", w["clause"])
        self.assertEqual(w["soft_parts"], ["hair", "ribbon"])
        self.assertIn("[원문]", w["fix"])

    def test_negated_deform_verbs_are_ignored(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring"],
            rigid_parts=["gold ring", "metal glasses"],
            prompt="her gold ring never bends and the metal glasses do not "
                   "deform, silver hairpin glinting"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")

    def test_separate_clause_is_not_paired(self):
        res = G.check_clip_card(_clean_card(
            identity_markers=["silver hairpin", "gold ring"],
            rigid_parts=["gold ring"],
            soft_parts=["ribbon"],
            prompt="her gold ring stays fixed, the ribbon bends in the wind, "
                   "silver hairpin glinting"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")

    def test_korean_rigid_deform_and_negation(self):
        base = dict(identity_markers=["은빛 비녀", "금반지"],
                    rigid_parts=["금속 장식"])
        res = G.check_clip_card(_clean_card(
            **base,
            prompt="은빛 비녀와 금반지가 번득이며 금속 장식이 휘어져 "
                   "늘어난다"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        w = _warns(res, "clip_rigid_part_deform")[0]
        self.assertEqual(w["rigid_part"], "금속 장식")
        self.assertIn(w["deform_verb"], ("휘어", "늘어나"))
        res2 = G.check_clip_card(_clean_card(
            **base,
            prompt="은빛 비녀와 금반지가 번득이며 금속 장식은 휘어지지 않는다"))
        self.assertEqual(res2["checks"]["identity_marker_floor"], "pass")

    def test_nested_character_spec_and_rigid_only(self):
        res = G.check_clip_card(_clean_card(
            character={"identity_markers": ["silver hairpin", "gold ring",
                                            "torn ear"],
                       "rigid_parts": ["horn"], "soft_parts": ["mane"]},
            prompt="the horn stretches long, silver hairpin visible"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "warning")
        self.assertEqual(
            _warns(res, "clip_rigid_part_deform")[0]["rigid_part"], "horn")
        self.assertEqual(
            _warns(res, "clip_identity_marker_floor_unmet")[0]
            ["identity_source"], "card.character")
        # rigid/soft only (no marker floor) -> check runs without floor warn
        res2 = G.check_clip_card(_clean_card(
            rigid_parts=["horn"], soft_parts=["mane"],
            prompt="she lowers her head, mane flowing"))
        self.assertEqual(res2["checks"]["identity_marker_floor"], "pass")

    def test_character_specs_list(self):
        res = G.check_clip_card(_clean_card(
            character_specs=[
                {"name": "lead",
                 "identity_markers": ["silver hairpin", "gold ring"]}],
            prompt="silver hairpin glinting, gold ring catching the light"))
        self.assertEqual(res["checks"]["identity_marker_floor"], "pass")

    def test_override_off_and_strict(self):
        card = _clean_card(identity_markers=["silver hairpin", "gold ring"],
                           prompt="no markers here")
        res = G.check_clip_card({**card,
                                 "overrides": {"identity_marker_floor": "실험"}})
        self.assertEqual(res["checks"]["identity_marker_floor"], "override")
        self.assertEqual(res["counts"]["overrides"], 1)
        res2 = G.check_clip_card(
            card, options={"checks": {"identity_marker_floor": "off"}})
        self.assertEqual(res2["checks"]["identity_marker_floor"], "off")
        res3 = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertEqual(
            len(_errs(res3, "clip_identity_marker_floor_unmet")), 1)


# ---------------------------------------------------------------------
# 3. repair_3line_contract — 수정 요청 3줄 포맷 (opt-in)
# ---------------------------------------------------------------------

class TestRepair3LineContract(unittest.TestCase):
    def test_legacy_card_without_repair_fields_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["repair_3line_contract"], "skipped")

    def test_full_contract_passes(self):
        res = G.check_clip_card(_clean_card(
            repair_mode=True,
            repair_contract={
                "keep": "background, blocking, locked pose",
                "fix": "the two outlines merged into one mass",
                "pass_criterion": "a visible gap of background between the "
                                  "two outlines",
            }))
        self.assertEqual(res["checks"]["repair_3line_contract"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_repair_mode_without_contract_warns_all_three(self):
        res = G.check_clip_card(_clean_card(repair_mode=True))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["repair_3line_contract"], "warning")
        w = _warns(res, "clip_repair_contract_incomplete")[0]
        self.assertEqual(w["missing_lines"], ["keep", "fix", "pass_criterion"])
        self.assertEqual(w["rewrite_hint"], G.REPAIR_3LINE_HINT)
        self.assertEqual(w["repair_source"], "card.repair_mode")
        self.assertIn("[원문]", w["fix"])
        # pass_criterion is empty -> no visibility warning
        self.assertEqual(
            _warns(res, "clip_repair_pass_criterion_not_visible"), [])

    def test_partial_contract_reports_missing_fix_and_invisible_pass(self):
        res = G.check_clip_card(_clean_card(
            repair_mode=True,
            repair_contract={"keep": "background, blocking", "fix": "   ",
                             "pass_criterion": "looks good"}))
        w = _warns(res, "clip_repair_contract_incomplete")[0]
        self.assertEqual(w["missing_lines"], ["fix"])
        p = _warns(res, "clip_repair_pass_criterion_not_visible")[0]
        self.assertEqual(p["pass_criterion"], "looks good")

    def test_korean_contract_keys_and_visible_criterion_pass(self):
        res = G.check_clip_card(_clean_card(
            repair_contract={"남길것": "배경·인물 배치",
                             "고칠것": "밧줄이 코에 붙어 보이는 한 덩어리 윤곽",
                             "합격눈표": "두 윤곽 사이에 흰 눈 틈이 보일 것"}))
        self.assertEqual(res["checks"]["repair_3line_contract"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_list_contract_positional(self):
        res = G.check_clip_card(_clean_card(
            repair_contract=["background, blocking", "the merged outlines",
                             "background visible between the two outlines"]))
        self.assertEqual(res["checks"]["repair_3line_contract"], "pass")
        res2 = G.check_clip_card(_clean_card(
            repair_contract=["background", "the merged outlines"]))
        self.assertEqual(
            _warns(res2, "clip_repair_contract_incomplete")[0]
            ["missing_lines"], ["pass_criterion"])

    def test_card_level_repair_fields(self):
        res = G.check_clip_card(_clean_card(
            repair_mode=True,
            repair_keep="background, blocking",
            repair_fix="merged outlines",
            repair_pass_criterion="gap of background visible between them"))
        self.assertEqual(res["checks"]["repair_3line_contract"], "pass")
        res2 = G.check_clip_card(_clean_card(
            repair_mode=True, repair_keep="background"))
        self.assertEqual(
            _warns(res2, "clip_repair_contract_incomplete")[0]
            ["missing_lines"], ["fix", "pass_criterion"])

    def test_options_opt_in(self):
        res = G.check_clip_card(
            _clean_card(), options={"repair_mode": True})
        self.assertEqual(res["checks"]["repair_3line_contract"], "warning")
        res2 = G.check_clip_card(
            _clean_card(repair_contract={
                "keep": "background", "fix": "outlines",
                "pass_criterion": "the gap shows the snow behind"}))
        self.assertEqual(res2["checks"]["repair_3line_contract"], "pass")

    def test_override_off_and_strict(self):
        card = _clean_card(repair_mode=True)
        res = G.check_clip_card({**card,
                                 "overrides": {"repair_3line_contract": "실험"}})
        self.assertEqual(res["checks"]["repair_3line_contract"], "override")
        self.assertEqual(res["counts"]["overrides"], 1)
        res2 = G.check_clip_card(
            card, options={"checks": {"repair_3line_contract": "off"}})
        self.assertEqual(res2["checks"]["repair_3line_contract"], "off")
        res3 = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertEqual(
            len(_errs(res3, "clip_repair_contract_incomplete")), 1)


# ---------------------------------------------------------------------
# 4. diagnose_frame_drift — 3장 나란히 비교 라우팅 헬퍼
# ---------------------------------------------------------------------

class TestDiagnoseFrameDrift(unittest.TestCase):
    def test_shape_mismatch_routes_to_reference_sheet(self):
        d = G.diagnose_frame_drift(True, False, False)
        self.assertEqual(d["diagnosis"], "shape_mismatch")
        self.assertEqual(d["primary"], "reference_sheet")
        self.assertEqual(d["action_names"], ["reference_sheet"])
        self.assertTrue(d["regenerate"])
        self.assertFalse(d["trim_only"])
        self.assertEqual(d["actions"][0]["order"], 1)
        self.assertFalse(d["actions"][0]["conditional"])
        self.assertIn("reference sheet", d["actions"][0]["return_to"])

    def test_position_mismatch_routes_to_previous_cut_last_frame(self):
        d = G.diagnose_frame_drift(False, True, False)
        self.assertEqual(d["diagnosis"], "position_mismatch")
        self.assertEqual(d["primary"], "previous_cut_last_frame")
        self.assertEqual(d["action_names"], ["previous_cut_last_frame"])
        self.assertTrue(d["regenerate"])
        self.assertFalse(d["trim_only"])

    def test_repeated_action_alone_routes_to_trim_edit_point(self):
        d = G.diagnose_frame_drift(False, False, True)
        self.assertEqual(d["diagnosis"], "repeated_action")
        self.assertEqual(d["primary"], "trim_edit_point")
        self.assertEqual(d["action_names"], ["trim_edit_point"])
        self.assertFalse(d["regenerate"])
        self.assertTrue(d["trim_only"])

    def test_combined_shape_and_position_keeps_both_steps_in_order(self):
        d = G.diagnose_frame_drift(True, True, False)
        self.assertEqual(d["diagnosis"], "shape_and_position_mismatch")
        self.assertEqual(d["action_names"],
                         ["reference_sheet", "previous_cut_last_frame"])
        self.assertEqual([a["order"] for a in d["actions"]], [1, 2])
        self.assertFalse(any(a["conditional"] for a in d["actions"]))

    def test_all_flags_keep_trim_as_conditional_follow_up(self):
        d = G.diagnose_frame_drift(True, True, True)
        self.assertEqual(d["action_names"], [
            "reference_sheet", "previous_cut_last_frame", "trim_edit_point"])
        self.assertEqual([a["order"] for a in d["actions"]], [1, 2, 3])
        self.assertTrue(d["actions"][2]["conditional"])
        self.assertFalse(d["actions"][0]["conditional"])
        self.assertTrue(d["regenerate"])
        self.assertFalse(d["trim_only"])

    def test_shape_plus_repeated_keeps_trim(self):
        d = G.diagnose_frame_drift(True, False, True)
        self.assertEqual(d["action_names"], ["reference_sheet",
                                             "trim_edit_point"])
        self.assertTrue(d["actions"][1]["conditional"])

    def test_no_flags_returns_empty_routing(self):
        d = G.diagnose_frame_drift(False, False, False)
        self.assertEqual(d["diagnosis"], "no_drift_detected")
        self.assertIsNone(d["primary"])
        self.assertEqual(d["actions"], [])
        self.assertEqual(d["action_names"], [])
        self.assertFalse(d["regenerate"])
        self.assertFalse(d["trim_only"])

    def test_dict_input_and_compare_frames(self):
        d = G.diagnose_frame_drift({"shape_mismatch": True,
                                    "repeated_action": True})
        self.assertEqual(d["action_names"], ["reference_sheet",
                                             "trim_edit_point"])
        self.assertEqual(d["compare"], [
            "reference_sheet_first_appearance", "previous_cut_last_frame",
            "current_bad_frame"])
        self.assertEqual(d["flags"], {"shape_mismatch": True,
                                      "position_mismatch": False,
                                      "repeated_action": True})
        d2 = G.diagnose_frame_drift({"position_drift": True})
        self.assertEqual(d2["primary"], "previous_cut_last_frame")


# ---------------------------------------------------------------------
# wiring: lists, constants, CLI, MCP, opt-in non-regression
# ---------------------------------------------------------------------

class TestWiringCompatibility(unittest.TestCase):
    def test_checks_keys_match_names_constant_and_rules(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in REF_RULES + IDENTITY_RULES + REPAIR_RULES:
            self.assertIn(rule, G.RULES)
            self.assertIn(G.RULES[rule][0], NEW_CHECKS)
            self.assertEqual(G.RULES[rule][1], "warning")
            self.assertIn("[원문]", G.RULES[rule][2])

    def test_exports(self):
        for name in ("compile_reference_sheet_header",
                     "diagnose_frame_drift",
                     "REFERENCE_SHEET_HEADER",
                     "REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE",
                     "MOB_DESATURATION_NOTE",
                     "REFERENCE_SHEET_RULE_KEYS",
                     "IDENTITY_MARKER_FLOOR_DEFAULT",
                     "REPAIR_CONTRACT_FIELDS", "REPAIR_3LINE_HINT",
                     "FRAME_DRIFT_ACTIONS"):
            self.assertIn(name, G.__all__)
        self.assertEqual(G.IDENTITY_MARKER_FLOOR_DEFAULT, 2)
        self.assertEqual(G.REPAIR_CONTRACT_FIELDS,
                         ("keep", "fix", "pass_criterion"))
        self.assertEqual(G.FRAME_DRIFT_ACTIONS,
                         ("reference_sheet", "previous_cut_last_frame",
                          "trim_edit_point"))
        self.assertEqual(G.REFERENCE_SHEET_RULE_KEYS[0],
                         "first_frame_is_reference_sheet")

    def test_source_annotation_present_in_docstring(self):
        self.assertIn("reference_sheet_leak_guard", G.__doc__)
        self.assertIn("identity_marker_floor", G.__doc__)
        self.assertIn("repair_3line_contract", G.__doc__)
        self.assertIn("diagnose_frame_drift", G.__doc__)
        self.assertIn("2026-12-31", G.__doc__)
        self.assertIn("[원문]", G.__doc__)

    def test_other_option_scopes_do_not_enable_new_checks(self):
        card = _clean_card(
            prompt="she speaks the line, coat trailing mid-turn",
            shot_purpose="she says the line as the camera pushes in",
            camera_intent="slow push-in on her face",
            angle="three_quarter_left", framing="medium", no_vfx=True)
        res = G.check_clip_card(
            card, options={"directing_gates": True,
                           "pregen_declaration": True,
                           "mid_transition_split": True,
                           "turnaround_separation": True,
                           "sky_cloud_sea_gradient": True,
                           "mucha_closed_loop_gaze": True})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_legacy_result_unchanged_when_new_fields_absent(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["passed"], True)
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "pass")
        self.assertEqual(res["checks"]["seam_continuity"], "skipped")
        for name in ("sky_cloud_sea_gradient", "mucha_closed_loop_gaze"):
            self.assertEqual(res["checks"][name], "skipped")
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_check_clip_cards_scopes_new_rules_per_card(self):
        header = G.compile_reference_sheet_header()
        cards = [
            _clean_card(clip_id="c1", first_frame_is_reference_sheet=True,
                        prompt=header + " she walks along the shore"),
            _clean_card(clip_id="c2",
                        identity_markers=["silver hairpin", "gold ring"],
                        prompt="silver hairpin and gold ring glint"),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(
            res["cards"][0]["checks"]["reference_sheet_leak_guard"], "pass")
        self.assertEqual(
            res["cards"][0]["checks"]["identity_marker_floor"], "skipped")
        self.assertEqual(
            res["cards"][0]["checks"]["repair_3line_contract"], "skipped")
        self.assertEqual(
            res["cards"][1]["checks"]["identity_marker_floor"], "pass")
        self.assertEqual(
            res["cards"][1]["checks"]["reference_sheet_leak_guard"], "skipped")

    def test_cli_card_flags_opt_in(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "card.json"
            path.write_text(json.dumps(_clean_card(), ensure_ascii=False),
                            encoding="utf-8")
            base = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(base.returncode, 0, base.stderr[-300:])
            body = json.loads(base.stdout)
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "skipped")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path), "--reference-sheet", "--repair-contract"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            body = json.loads(proc.stdout)
            self.assertTrue(body["passed"])
            self.assertEqual(
                body["checks"]["reference_sheet_leak_guard"], "warning")
            self.assertEqual(
                body["checks"]["repair_3line_contract"], "warning")
            self.assertEqual(
                body["checks"]["identity_marker_floor"], "skipped")
            rules = {w["rule"] for w in body.get("warnings", [])}
            self.assertIn("clip_reference_sheet_declaration_missing", rules)
            self.assertIn("clip_reference_sheet_panel_exclusion_missing", rules)
            self.assertIn("clip_repair_contract_incomplete", rules)
            hints = [w.get("rewrite_hint") for w in body["warnings"]]
            self.assertIn(G.REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE, hints)
            self.assertIn(G.REPAIR_3LINE_HINT, hints)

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
            for word in NEW_CHECKS + REF_RULES + IDENTITY_RULES + REPAIR_RULES + (
                    "compile_reference_sheet_header",
                    "diagnose_frame_drift"):
                self.assertIn(word, desc)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": _clean_card(
                    first_frame_is_reference_sheet=True,
                    identity_markers=["silver hairpin", "gold ring"],
                    repair_mode=True)})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "warning")
            legacy = await mcp_server.mcp.call_tool(
                "clip_gate_check", {"card": _clean_card()})
            lbody = legacy.structured_content
            self.assertEqual(lbody["counts"]["warnings"], 0)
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
