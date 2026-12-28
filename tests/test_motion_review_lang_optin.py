#!/usr/bin/env python3
"""Unit tests for the 2026-12-29 opt-in clip-card blocks (3 additions).

clip_gate.py additions (all opt-in, 0 new MCP tools, 55 tools stay):
  * motion_breakdown — cut card ``motion: {start, action, end}`` (only when
    motion is a dict; a string motion stays the legacy prompt alias).
    Shape errors, camera-vs-action mixing warning inside motion.action
    (existing CAMERA_MOVE_PATTERNS vocabulary) and freeze-end error on
    motion.end (existing _check_freeze_end_phrasing patterns).  Pure helper
    compile_motion_text(motion).
  * take_review — per-shot take ledger ``review: {verdict, note}``:
    enum KEEP | CHECK | revise, CHECK/revise need a note, KEEP vs a failing
    review_output.verdict / post_gen_check.verdict for the same trace_id is
    a contradiction warning.  templates/take_ledger.json shows the row shape.
  * language_declaration — ``voice_lang`` / ``sub_lang`` per cut:
    non-empty strings when present ('none' allowed for sub_lang / silent
    cuts), and sub_lang != 'none' without allow_text_in_frame: true raises
    the on-screen subtitle text risk error.  Pure helper
    compile_language_clause(voice_lang, sub_lang).

Run:  python3 tests/test_motion_review_lang_optin.py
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

NEW_CHECKS = ("motion_breakdown", "take_review", "language_declaration")

VALID_MOTION = {
    "start": "frame 0 holds the anchor still: hand on the door edge, shoulders squared",
    "action": "she pulls the door open and steps through in one stride",
    "end": "still turning inside the doorway, coat hem swinging behind her",
}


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


def _rules(res, bucket):
    return [item["rule"] for item in res.get(bucket, [])]


def _errs(res, rule):
    return [e for e in res.get("errors", []) if e["rule"] == rule]


def _warns(res, rule):
    return [w for w in res.get("warnings", []) if w["rule"] == rule]


# ---------------------------------------------------------------------
# 1. motion: {start, action, end}
# ---------------------------------------------------------------------

class TestMotionBreakdown(unittest.TestCase):
    def test_legacy_card_without_motion_block_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        for name in NEW_CHECKS:
            self.assertIn(name, res["checks"])
            self.assertEqual(res["checks"][name], "skipped")

    def test_valid_motion_block_passes(self):
        res = G.check_clip_card(_clean_card(motion=dict(VALID_MOTION)))
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["motion_breakdown"], "pass")

    def test_string_motion_keeps_legacy_prompt_alias(self):
        # legacy: motion is a prompt-text alias -> freeze phrasing still warns
        # under the old rule, and the structured motion check stays skipped
        res = G.check_clip_card(_clean_card(motion="he stands holding the pose"))
        self.assertEqual(res["checks"]["motion_breakdown"], "skipped")
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "warning")
        self.assertEqual(len(_warns(res, "clip_freeze_end_phrasing")), 1)
        self.assertEqual(_warns(res, "clip_motion_freeze_end"), [])

    def test_missing_slot_is_shape_error(self):
        for slot in G.MOTION_SLOT_FIELDS:
            motion = dict(VALID_MOTION)
            del motion[slot]
            res = G.check_clip_card(_clean_card(motion=motion))
            self.assertFalse(res["passed"])
            errs = _errs(res, "clip_motion_shape_invalid")
            self.assertEqual(len(errs), 1, slot)
            self.assertEqual(errs[0]["missing_slots"], [slot])
            self.assertEqual(res["checks"]["motion_breakdown"], "error")
            self.assertEqual(errs[0]["severity"], "error")

    def test_blank_and_non_string_slots_are_shape_errors(self):
        res = G.check_clip_card(_clean_card(
            motion={"start": "   ", "action": 42, "end": ""}))
        errs = _errs(res, "clip_motion_shape_invalid")
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["missing_slots"], ["start", "action", "end"])

    def test_empty_motion_dict_lists_all_three_slots(self):
        res = G.check_clip_card(_clean_card(motion={}))
        errs = _errs(res, "clip_motion_shape_invalid")
        self.assertEqual(errs[0]["missing_slots"], ["start", "action", "end"])

    def test_shape_error_keeps_checking_valid_slots(self):
        res = G.check_clip_card(_clean_card(motion={
            "start": VALID_MOTION["start"],
            "action": VALID_MOTION["action"],
            "end": "holding the pose",
        }))
        self.assertEqual(len(_errs(res, "clip_motion_shape_invalid")), 0)
        end_errs = _errs(res, "clip_motion_freeze_end")
        self.assertEqual(len(end_errs), 1)

    def test_camera_wording_in_action_is_warning(self):
        motion = dict(VALID_MOTION,
                      action="she walks toward the door while the camera "
                             "pushes in slowly")
        res = G.check_clip_card(_clean_card(motion=motion))
        self.assertTrue(res["passed"])  # warning, not a blocker
        warns = _warns(res, "clip_motion_camera_action_mixed")
        self.assertEqual(len(warns), 1)
        self.assertEqual(res["checks"]["motion_breakdown"], "warning")
        self.assertIn("push_in", warns[0]["families"])
        self.assertIn("push-in", warns[0]["terms"])
        self.assertEqual(warns[0]["slot"], "action")
        self.assertIn("camera_intent", warns[0]["detail"])

    def test_camera_wording_korean_and_generic(self):
        ko = G.check_clip_card(_clean_card(motion=dict(
            VALID_MOTION, action="문을 열며 카메라가 천천히 다가온다")))
        self.assertIn("push_in", _warns(ko, "clip_motion_camera_action_mixed")
                      [0]["families"])
        en = G.check_clip_card(_clean_card(motion=dict(
            VALID_MOTION, action="she turns toward the camera and steps back")))
        w = _warns(en, "clip_motion_camera_action_mixed")
        self.assertEqual(len(w), 1)
        self.assertIn("camera_reference", w[0]["families"])

    def test_clean_action_has_no_mixing_warning(self):
        res = G.check_clip_card(_clean_card(motion=dict(VALID_MOTION)))
        self.assertEqual(_warns(res, "clip_motion_camera_action_mixed"), [])

    def test_camera_wording_outside_action_is_not_flagged(self):
        motion = dict(VALID_MOTION,
                      start="frame 0: slow dolly-in already moving on the door",
                      end="still pulling back, coat trailing")
        res = G.check_clip_card(_clean_card(motion=motion, camera="push-in"))
        self.assertEqual(_warns(res, "clip_motion_camera_action_mixed"), [])
        self.assertEqual(res["checks"]["motion_breakdown"], "pass")

    def test_freeze_end_phrasing_is_error(self):
        for phrase in ("holding the pose", "frozen at the door", "뻗은 채",
                       "멈춘 채"):
            res = G.check_clip_card(_clean_card(motion=dict(
                VALID_MOTION, end=phrase)))
            self.assertFalse(res["passed"], phrase)
            errs = _errs(res, "clip_motion_freeze_end")
            self.assertEqual(len(errs), 1, phrase)
            self.assertEqual(errs[0]["severity"], "error")
            self.assertEqual(errs[0]["slot"], "end")
            self.assertEqual(res["checks"]["motion_breakdown"], "error")

    def test_motion_end_is_not_scanned_as_prompt_text(self):
        # the structured block never leaks into the legacy prompt-text rule
        res = G.check_clip_card(_clean_card(motion=dict(
            VALID_MOTION, end="holding the pose")))
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "pass")
        self.assertEqual(_warns(res, "clip_freeze_end_phrasing"), [])

    def test_custom_freeze_phrases_and_ignore_apply_to_motion_end(self):
        card = _clean_card(motion=dict(VALID_MOTION, end="stands like a statue"))
        plain = G.check_clip_card(card)
        self.assertTrue(plain["passed"])
        custom = G.check_clip_card(card, options={
            "freeze_phrases": ["like a statue"]})
        self.assertFalse(custom["passed"])
        self.assertIn("like a statue",
                      _errs(custom, "clip_motion_freeze_end")[0]["phrase"])
        ignored = G.check_clip_card(
            _clean_card(motion=dict(VALID_MOTION, end="holding the pose")),
            options={"ignore_freeze_phrases": ["holding the pose"]})
        self.assertTrue(ignored["passed"])
        self.assertEqual(_errs(ignored, "clip_motion_freeze_end"), [])

    def test_motion_severity_override_and_waiver(self):
        card = _clean_card(motion=dict(VALID_MOTION, end="holding the pose"))
        soft = G.check_clip_card(card, options={
            "checks": {"clip_motion_freeze_end": "warning"}})
        self.assertTrue(soft["passed"])
        self.assertEqual(soft["checks"]["motion_breakdown"], "warning")
        waived = G.check_clip_card(card, options={
            "overrides": {"motion_breakdown": "hold is the point of the shot"}})
        self.assertTrue(waived["passed"])
        self.assertEqual(waived["checks"]["motion_breakdown"], "override")
        self.assertEqual(waived["overrides"][0]["rule"],
                         "clip_motion_freeze_end")

    def test_compile_motion_text_joins_sequential_prompt(self):
        text = G.compile_motion_text(VALID_MOTION)
        self.assertTrue(text.startswith("frame 0 holds the anchor still"))
        self.assertIn(". she pulls the door open and steps through", text)
        self.assertTrue(text.endswith("coat hem swinging behind her."))
        self.assertEqual(text.count(". "), 2)

    def test_compile_motion_text_normalises_whitespace_and_periods(self):
        text = G.compile_motion_text({
            "start": "  frame 0   holds\n the pose. ",
            "action": "she  turns.",
            "end": "still turning, coat trailing...",
        })
        self.assertEqual(
            text,
            "frame 0 holds the pose. she turns. still turning, coat trailing.")

    def test_compile_motion_text_accepts_card_and_rejects_bad_shape(self):
        card = _clean_card(motion=dict(VALID_MOTION))
        self.assertEqual(G.compile_motion_text(card),
                         G.compile_motion_text(VALID_MOTION))
        with self.assertRaises(ValueError):
            G.compile_motion_text({"start": "a", "action": "b"})
        with self.assertRaises(ValueError):
            G.compile_motion_text({"start": "a", "action": " ", "end": "c"})
        with self.assertRaises(ValueError):
            G.compile_motion_text("not a motion block")
        with self.assertRaises(ValueError):
            G.compile_motion_text({"start": "a", "action": "b", "end": "..."})


# ---------------------------------------------------------------------
# 2. take review ledger: review: {verdict, note}
# ---------------------------------------------------------------------

class TestTakeReview(unittest.TestCase):
    def test_valid_verdicts_pass(self):
        for verdict, note in (("KEEP", ""), ("KEEP", None),
                              ("CHECK", "watch the hinge at 0.8 s"),
                              ("revise", "hand leaves the handle too early")):
            review = {"verdict": verdict}
            if note is not None:
                review["note"] = note
            res = G.check_clip_card(_clean_card(review=review))
            self.assertTrue(res["passed"], verdict)
            self.assertEqual(res["checks"]["take_review"], "pass")
            self.assertEqual(res["counts"]["warnings"], 0)

    def test_unknown_verdict_is_error(self):
        for verdict in ("keep", "Keep", "APPROVE", "", "OK"):
            res = G.check_clip_card(_clean_card(
                review={"verdict": verdict, "note": "n"}))
            self.assertFalse(res["passed"], verdict)
            errs = _errs(res, "clip_take_review_invalid_verdict")
            self.assertEqual(len(errs), 1, verdict)
            self.assertEqual(res["checks"]["take_review"], "error")
            self.assertEqual(errs[0]["accepted_verdicts"],
                             ["KEEP", "CHECK", "revise"])

    def test_case_only_mismatch_suggests_did_you_mean(self):
        res = G.check_clip_card(_clean_card(
            review={"verdict": "keep", "note": "ok"}))
        err = _errs(res, "clip_take_review_invalid_verdict")[0]
        self.assertEqual(err["did_you_mean"], "KEEP")
        self.assertIn("did you mean 'KEEP'", err["detail"])
        wrong = G.check_clip_card(_clean_card(
            review={"verdict": "SHIP", "note": "ok"}))
        self.assertNotIn("did_you_mean",
                         _errs(wrong, "clip_take_review_invalid_verdict")[0])

    def test_missing_verdict_and_non_dict_review(self):
        res = G.check_clip_card(_clean_card(review={"note": "looks fine"}))
        self.assertFalse(res["passed"])
        self.assertIn("missing",
                      _errs(res, "clip_take_review_invalid_verdict")[0]
                      ["detail"])
        not_dict = G.check_clip_card(_clean_card(review="KEEP"))
        self.assertFalse(not_dict["passed"])
        self.assertEqual(
            not_dict["checks"]["take_review"], "error")

    def test_check_and_revise_need_a_note(self):
        for verdict in ("CHECK", "revise"):
            for note in (None, "", "   ", "\n\t"):
                review = {"verdict": verdict}
                if note is not None:
                    review["note"] = note
                res = G.check_clip_card(_clean_card(review=review))
                self.assertFalse(res["passed"], (verdict, note))
                errs = _errs(res, "clip_take_review_note_missing")
                self.assertEqual(len(errs), 1, (verdict, note))
                self.assertEqual(errs[0]["verdict"], verdict)
                self.assertEqual(res["checks"]["take_review"], "error")

    def test_keep_does_not_need_a_note(self):
        res = G.check_clip_card(_clean_card(review={"verdict": "KEEP"}))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["take_review"], "pass")

    def test_keep_contradicts_failing_review_output(self):
        res = G.check_clip_card(_clean_card(
            review={"verdict": "KEEP"},
            review_output={"verdict": "review_failed",
                           "trace_id": "beat:a>shot:b>dsl:c>frame:f>check:k"}))
        self.assertTrue(res["passed"])  # warning, not a blocker
        warns = _warns(res, "clip_take_review_contradiction")
        self.assertEqual(len(warns), 1)
        self.assertEqual(res["checks"]["take_review"], "warning")
        self.assertEqual(warns[0]["contradictions"][0]["source"],
                         "review_output")
        self.assertEqual(warns[0]["contradictions"][0]["verdict"],
                         "review_failed")

    def test_keep_contradicts_failing_post_gen_check(self):
        res = G.check_clip_card(_clean_card(
            review={"verdict": "KEEP", "note": "kept"},
            post_gen_check={"verdict": "fail"}))
        warns = _warns(res, "clip_take_review_contradiction")
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["contradictions"][0]["source"],
                         "post_gen_check")
        self.assertEqual(warns[0]["contradictions"][0]["verdict"], "fail")

    def test_same_trace_only(self):
        same = {"trace_id": "beat:a>shot:b>dsl:c"}
        card = _clean_card(
            review={"verdict": "KEEP", **same},
            review_output={"verdict": "review_failed", **same})
        self.assertEqual(
            len(_warns(G.check_clip_card(card), "clip_take_review_contradiction")),
            1)
        other = _clean_card(
            review={"verdict": "KEEP", "trace_id": "beat:a>shot:b>dsl:c"},
            review_output={"verdict": "review_failed",
                           "trace_id": "beat:x>shot:y>dsl:z"})
        res = G.check_clip_card(other)
        self.assertEqual(_warns(res, "clip_take_review_contradiction"), [])
        self.assertEqual(res["checks"]["take_review"], "pass")
        # card-level trace_id counts as the take's trace when review has none
        card_level = _clean_card(
            trace_id="beat:a>shot:b>dsl:c",
            review={"verdict": "KEEP"},
            post_gen_check={"verdict": "fail",
                            "trace_id": "beat:a>shot:b>dsl:c"})
        self.assertEqual(len(_warns(G.check_clip_card(card_level),
                                    "clip_take_review_contradiction")), 1)
        card_level_other = _clean_card(
            trace_id="beat:a>shot:b>dsl:c",
            review={"verdict": "KEEP"},
            post_gen_check={"verdict": "fail",
                            "trace_id": "beat:x>shot:y>dsl:z"})
        self.assertEqual(_warns(G.check_clip_card(card_level_other),
                                "clip_take_review_contradiction"), [])

    def test_passing_or_human_review_verdicts_do_not_contradict_keep(self):
        for gate_verdict in ("pass", "human_review", "PASS"):
            res = G.check_clip_card(_clean_card(
                review={"verdict": "KEEP"},
                review_output={"verdict": gate_verdict},
                post_gen_check={"verdict": gate_verdict}))
            self.assertEqual(_warns(res, "clip_take_review_contradiction"),
                             [], gate_verdict)

    def test_case_insensitive_failing_gate_verdict(self):
        res = G.check_clip_card(_clean_card(
            review={"verdict": "KEEP"},
            post_gen_check={"verdict": "FAIL"}))
        self.assertEqual(len(_warns(res, "clip_take_review_contradiction")), 1)

    def test_failing_gate_does_not_contradict_check_or_revise(self):
        for verdict in ("CHECK", "revise"):
            res = G.check_clip_card(_clean_card(
                review={"verdict": verdict, "note": "fix it"},
                review_output={"verdict": "review_failed"}))
            self.assertEqual(_warns(res, "clip_take_review_contradiction"),
                             [], verdict)
            self.assertTrue(res["passed"])

    def test_contradiction_can_be_overridden(self):
        card = _clean_card(review={"verdict": "KEEP"},
                           review_output={"verdict": "review_failed"})
        res = G.check_clip_card(card, options={
            "overrides": {"clip_take_review_contradiction":
                          "motion check flagged only background rain"}})
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["take_review"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_take_ledger_template_entries_pass_the_review_rules(self):
        data = json.loads((ROOT / "templates" / "take_ledger.json")
                          .read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "take-ledger/1")
        self.assertEqual(data["verdict_enum"], ["KEEP", "CHECK", "revise"])
        self.assertGreaterEqual(len(data["entries"]), 3)
        for entry in data["entries"]:
            card = _clean_card(
                clip_id=entry["cut_id"],
                review={"verdict": entry["verdict"],
                        "note": entry.get("note"),
                        "trace_id": entry.get("trace_id")})
            for source in ("review_output", "post_gen_check"):
                if isinstance(entry.get(source), dict):
                    card[source] = entry[source]
            res = G.check_clip_card(card)
            self.assertTrue(res["passed"], entry)
            self.assertEqual(res["checks"]["take_review"], "pass", entry)
            self.assertEqual(res["counts"]["warnings"], 0, entry)


# ---------------------------------------------------------------------
# 3. voice_lang / sub_lang
# ---------------------------------------------------------------------

class TestLanguageDeclaration(unittest.TestCase):
    def test_absent_fields_are_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["language_declaration"], "skipped")

    def test_valid_declarations_pass(self):
        for extra in ({"voice_lang": "ko", "sub_lang": "none"},
                      {"voice_lang": "ko"},
                      {"sub_lang": "none"},
                      {"voice_lang": "none", "sub_lang": "none"},
                      {"voice_lang": "Korean", "sub_lang": "NONE"},
                      {"voice_lang": "ja", "sub_lang": "None"}):
            res = G.check_clip_card(_clean_card(**extra))
            self.assertTrue(res["passed"], extra)
            self.assertEqual(res["counts"]["errors"], 0, extra)
            self.assertEqual(res["counts"]["warnings"], 0, extra)
            self.assertEqual(res["checks"]["language_declaration"], "pass",
                             extra)

    def test_sub_lang_without_allow_text_in_frame_is_error(self):
        res = G.check_clip_card(_clean_card(voice_lang="ko", sub_lang="ko"))
        self.assertFalse(res["passed"])
        errs = _errs(res, "clip_subtitle_text_risk")
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["severity"], "error")
        self.assertEqual(errs[0]["sub_lang"], "ko")
        self.assertIn("allow_text_in_frame", errs[0]["detail"])
        self.assertEqual(res["checks"]["language_declaration"], "error")

    def test_sub_lang_with_allow_text_in_frame_passes(self):
        res = G.check_clip_card(_clean_card(
            sub_lang="en", allow_text_in_frame=True))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["language_declaration"], "pass")

    def test_invalid_language_values_are_errors(self):
        for extra in ({"voice_lang": ""}, {"voice_lang": "   "},
                      {"voice_lang": 12}, {"sub_lang": ""},
                      {"sub_lang": 5}, {"voice_lang": ["ko"]}):
            res = G.check_clip_card(_clean_card(**extra))
            self.assertFalse(res["passed"], extra)
            errs = _errs(res, "clip_language_field_invalid")
            self.assertEqual(len(errs), 1, extra)
            self.assertEqual(res["checks"]["language_declaration"], "error")

    def test_null_fields_are_treated_as_not_declared(self):
        res = G.check_clip_card(_clean_card(voice_lang=None, sub_lang=None))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["language_declaration"], "skipped")

    def test_invalid_sub_lang_is_not_also_a_text_risk(self):
        res = G.check_clip_card(_clean_card(sub_lang=5))
        self.assertEqual(_errs(res, "clip_language_field_invalid")[0]
                         ["invalid_fields"][0]["field"], "sub_lang")
        self.assertEqual(_errs(res, "clip_subtitle_text_risk"), [])

    def test_text_risk_can_be_downgraded_or_overridden(self):
        card = _clean_card(sub_lang="ko")
        soft = G.check_clip_card(card, options={
            "checks": {"clip_subtitle_text_risk": "warning"}})
        self.assertTrue(soft["passed"])
        self.assertEqual(soft["checks"]["language_declaration"], "warning")
        waived = G.check_clip_card(card, options={
            "overrides": {"language_declaration": "subtitles on purpose"}})
        self.assertTrue(waived["passed"])
        self.assertEqual(waived["counts"]["errors"], 0)

    def test_compile_language_clause(self):
        fn = G.compile_language_clause
        self.assertEqual(fn("ko", "none"),
                         "Spoken language: Korean; no on-screen subtitles.")
        self.assertEqual(fn("ko", "en"),
                         "Spoken language: Korean; on-screen subtitles in English.")
        self.assertEqual(fn("ja", "none"),
                         "Spoken language: Japanese; no on-screen subtitles.")
        self.assertEqual(fn("none", "none"), "Silent; no on-screen subtitles.")
        self.assertEqual(fn("ko", None), "Spoken language: Korean.")
        self.assertEqual(fn(None, "none"), "No on-screen subtitles.")
        self.assertEqual(fn(None, "ko"),
                         "On-screen subtitles in Korean.")
        self.assertEqual(fn(), "")
        self.assertEqual(fn("ko-KR", "NONE"),
                         "Spoken language: Korean; no on-screen subtitles.")
        self.assertEqual(fn("Korean", "none"),
                         "Spoken language: Korean; no on-screen subtitles.")
        self.assertEqual(fn("xx", "none"),
                         "Spoken language: xx; no on-screen subtitles.")

    def test_compile_language_clause_accepts_card(self):
        card = _clean_card(voice_lang="ko", sub_lang="none")
        self.assertEqual(G.compile_language_clause(card),
                         "Spoken language: Korean; no on-screen subtitles.")
        self.assertEqual(G.compile_language_clause(_clean_card()), "")


# ---------------------------------------------------------------------
# wiring: lists, constants, CLI, MCP, opt-in non-regression
# ---------------------------------------------------------------------

class TestWiringCompatibility(unittest.TestCase):
    def test_checks_keys_match_names_constant_and_rules(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in ("clip_motion_shape_invalid",
                     "clip_motion_camera_action_mixed",
                     "clip_motion_freeze_end",
                     "clip_take_review_invalid_verdict",
                     "clip_take_review_note_missing",
                     "clip_take_review_contradiction",
                     "clip_language_field_invalid",
                     "clip_subtitle_text_risk"):
            self.assertIn(rule, G.RULES)
            self.assertIn(G.RULES[rule][0], NEW_CHECKS)

    def test_exports(self):
        for name in ("compile_motion_text", "compile_language_clause",
                     "MOTION_SLOT_FIELDS", "TAKE_REVIEW_VERDICTS"):
            self.assertIn(name, G.__all__)
        self.assertEqual(G.MOTION_SLOT_FIELDS, ("start", "action", "end"))
        self.assertEqual(G.TAKE_REVIEW_VERDICTS, ("KEEP", "CHECK", "revise"))

    def test_check_clip_cards_scopes_new_blocks_per_card(self):
        cards = [
            _clean_card(clip_id="c1", motion=dict(VALID_MOTION),
                        voice_lang="ko", sub_lang="none",
                        review={"verdict": "KEEP"}),
            _clean_card(clip_id="c2", review={"verdict": "CHECK"}),
        ]
        res = G.check_clip_cards(cards)
        self.assertFalse(res["passed"])
        errs = [e for e in res.get("errors", [])
                if e["rule"] == "clip_take_review_note_missing"]
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["clip_id"], "c2")
        self.assertEqual(res["cards"][0]["checks"]["take_review"], "pass")
        self.assertEqual(res["cards"][0]["checks"]["motion_breakdown"],
                         "pass")
        self.assertEqual(res["cards"][0]["checks"]["language_declaration"],
                         "pass")
        self.assertEqual(res["cards"][1]["checks"]["motion_breakdown"],
                         "skipped")
        self.assertEqual(res["cards"][1]["checks"]["language_declaration"],
                         "skipped")

    def test_option_scopes_do_not_enable_new_checks(self):
        card = _clean_card(
            prompt="she speaks the line, coat trailing mid-turn",
            shot_purpose="she says the line as the camera pushes in",
            camera_intent="slow push-in on her face",
            angle="three_quarter_left", framing="medium", no_vfx=True)
        res = G.check_clip_card(
            card, options={"directing_gates": True,
                           "pregen_declaration": True})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_legacy_result_unchanged_when_new_fields_absent(self):
        # the three new check states are the only addition to a legacy card
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["passed"], True)
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "pass")
        self.assertEqual(res["checks"]["seam_continuity"], "skipped")
        self.assertEqual(res["checks"]["pregen_declaration"], "skipped")

    def test_cli_card_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            ok = Path(td) / "ok.json"
            ok.write_text(json.dumps(_clean_card(
                motion=dict(VALID_MOTION), voice_lang="ko",
                sub_lang="none", review={"verdict": "KEEP"})),
                encoding="utf-8")
            good = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(ok)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(good.returncode, 0, good.stderr[-300:])
            body = json.loads(good.stdout)
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "pass")

            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps(_clean_card(
                motion=dict(VALID_MOTION, end="뻗은 채"),
                review={"verdict": "revise"})), encoding="utf-8")
            fail = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(bad)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(fail.returncode, 1)
            fbody = json.loads(fail.stdout)
            rules = {e["rule"] for e in fbody.get("errors", [])}
            self.assertIn("clip_motion_freeze_end", rules)
            self.assertIn("clip_take_review_note_missing", rules)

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
            for word in NEW_CHECKS + ("compile_motion_text",
                                      "compile_language_clause",
                                      "take_ledger.json"):
                self.assertIn(word, desc)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": _clean_card(
                    motion=dict(VALID_MOTION), voice_lang="ko",
                    sub_lang="none", review={"verdict": "CHECK",
                                             "note": "watch the door hinge"})})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "pass")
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
