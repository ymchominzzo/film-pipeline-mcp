#!/usr/bin/env python3
"""Tests for the model capability profile layer — model_profiles.json +
model_fit_check (0 paid calls).

Covers all five profiles (veo-3.1-lite / veo-3.1-fast / veo-3.1-full /
muse-video / generic), every violation trigger, unknown-model fail-closed
behaviour with supported_models, the evidence-status honesty (muse-video is a
conservative baseline — never a fabricated verified pass), policy knobs, the
CLI, the MCP tool (inputSchema enum + description) and the
templates/reset_5shot_sequence.json PASS on veo-3.1-lite.

Pure stdlib, 0 paid calls::

    python3 tests/test_model_profiles.py
    python3 -S tests/test_model_profiles.py

Prints ``ALL PASS (N tests)`` and exits 0 when everything passes.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import model_profiles as MP  # noqa: E402
import pipeline as P  # noqa: E402

PROFILES_PATH = ROOT / "model_profiles.json"
SEQ_PATH = ROOT / "templates" / "reset_5shot_sequence.json"
ALL_MODELS = ["veo-3.1-lite", "veo-3.1-fast", "veo-3.1-full", "muse-video",
              "generic"]


def _safe_cut(cid: str = "c01", **extra) -> dict:
    cut = {
        "clip_id": cid,
        "prompt": ("she turns toward the rain-streaked window mid-motion "
                   "while the camera pushes in slowly"),
        "duration_s": 3.0,
        "flow_clip_s": 8,
        "cast_id": "cast_1",
        "mode": "i2v",
        "seed_source": "anchor:anchors/lead_v5.png",
        "resolution": "720p",
    }
    cut.update(extra)
    return cut


def _rules(bucket) -> list[str]:
    return [e.get("rule") for e in (bucket or [])]


def _warn_rules(res: dict) -> set[str]:
    return set(_rules(res.get("warnings")))


def _err_rules(res: dict) -> set[str]:
    return set(_rules(res.get("errors")))


class TestModelProfilesFile(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
        self.profiles = self.data["profiles"]

    def test_profiles_json_is_single_source_of_truth(self):
        self.assertEqual(self.data["schema"], "model-profiles/1")
        self.assertEqual(self.data["default_model"], "generic")
        self.assertEqual(list(self.profiles), ALL_MODELS)
        required = (
            "label", "max_resolution", "max_resolution_rank",
            "max_duration_s", "max_independent_subjects", "fast_action_risk",
            "prop_count_conservation", "cross_clip_identity",
            "prompt_density_limit", "prompt_word_cap", "upgrade_path",
            "evidence_status", "provenance", "evidence_note", "notes",
        )
        for name, prof in self.profiles.items():
            for key in required:
                self.assertIn(key, prof, (name, key))
            self.assertIn(prof["evidence_status"],
                          ("measured_reviewed", "reviewed_unmeasured",
                           "conservative_baseline"), name)
            self.assertTrue(prof["evidence_note"], name)
            self.assertTrue(prof["notes"], name)

    def test_evidence_status_per_model(self):
        self.assertEqual(self.profiles["veo-3.1-lite"]["evidence_status"],
                         "measured_reviewed")
        self.assertEqual(self.profiles["veo-3.1-fast"]["evidence_status"],
                         "reviewed_unmeasured")
        self.assertEqual(self.profiles["veo-3.1-full"]["evidence_status"],
                         "reviewed_unmeasured")
        self.assertEqual(self.profiles["muse-video"]["evidence_status"],
                         "conservative_baseline")
        self.assertEqual(self.profiles["muse-video"]["provenance"],
                         "unverified_vendor_cap")
        self.assertEqual(self.profiles["generic"]["evidence_status"],
                         "conservative_baseline")

    def test_veo_lite_verified_limits(self):
        lite = self.profiles["veo-3.1-lite"]
        self.assertEqual(lite["max_resolution"], "720p")
        self.assertEqual(lite["max_duration_s"], 8)
        self.assertEqual(lite["max_independent_subjects"], 2)
        self.assertEqual(lite["fast_action_risk"], "high")
        self.assertEqual(lite["prop_count_conservation"], "weak")
        self.assertEqual(lite["cross_clip_identity"], "none")
        self.assertEqual(lite["prompt_density_limit"], "focused")
        self.assertEqual(lite["severity"]["model_subject_count_exceeded"],
                         "error")
        self.assertEqual(lite["severity"]["model_fast_action_risk"], "error")

    def test_veo_fast_and_full_profiles(self):
        fast = self.profiles["veo-3.1-fast"]
        full = self.profiles["veo-3.1-full"]
        self.assertEqual(fast["max_resolution"], "4k")
        self.assertEqual(fast["max_duration_s"], 8)
        self.assertEqual(full["max_resolution"], "4k")
        self.assertEqual(full["max_duration_s"], 8)
        self.assertGreater(full["max_independent_subjects"],
                           fast["max_independent_subjects"])
        for prof in (fast, full):
            self.assertEqual(prof["severity"]["model_subject_count_exceeded"],
                             "warning")
        self.assertIn("prop", fast["evidence_note"].lower())
        self.assertEqual(full["severity"]["model_fast_action_risk"], "off")
        self.assertIn("8s", full["evidence_note"])
        self.assertIn("anchor", full["evidence_note"].lower())

    def test_muse_video_label_and_unverified_provenance(self):
        muse = self.profiles["muse-video"]
        self.assertEqual(
            muse["label"],
            "Muse 영상 생성 도구 (underlying model undisclosed; "
            "conservative baseline / unverified)")
        self.assertEqual(muse["provenance"], "unverified_vendor_cap")
        self.assertEqual(muse["evidence_status"], "conservative_baseline")
        self.assertEqual(muse["max_resolution"], "720p")
        self.assertEqual(muse["max_independent_subjects"], 2)
        self.assertEqual(muse["fast_action_risk"], "moderate_to_high")
        self.assertEqual(muse["prop_count_conservation"], "unknown")
        self.assertEqual(muse["cross_clip_identity"], "unknown")
        self.assertEqual(muse["prompt_density_limit"], "focused")
        self.assertIn("Conservative baseline — Muse Video specs unverified",
                      muse["notes"])

    def test_muse_video_observed_10s_clip_is_honest(self):
        muse = self.profiles["muse-video"]
        self.assertEqual(muse["max_duration_s"], 10)
        self.assertIn("observed 10s clip on pre-update Muse Video 1.0 share "
                      "slK3QsqbZG6q", muse["max_duration_note"])
        self.assertIn("other specs unverified", muse["max_duration_note"])
        obs = muse["observed"]
        self.assertEqual(obs["clip_duration_s"], 10)
        self.assertIn("slK3QsqbZG6q", obs["share"])
        self.assertEqual(obs["measured_directly"], ["max_duration_s"])
        # only duration was measured — the rest stays marked unverified
        self.assertNotIn("max_duration_s", muse["unverified_fields"])
        for field in ("fast_action_risk", "prop_count_conservation",
                      "cross_clip_identity"):
            self.assertIn(field, muse["unverified_fields"])
            self.assertIn(field, obs["still_unverified"])

    def test_muse_video_known_failure_modes(self):
        muse = self.profiles["muse-video"]
        modes = {m["id"]: m for m in muse["known_failure_modes"]}
        old_ids = ["subject_disappearance", "friendly_fire_target_confusion",
                   "static_root_weightless_strike"]
        new_ids = ["handedness_flip_within_shot",
                   "hand_interlock_chirality_swap", "eye_color_drift",
                   "lip_sync_prompt_only_miss",
                   "prop_state_reversal_within_shot"]
        self.assertEqual(list(modes), old_ids + new_ids)
        for mode_id in old_ids:
            self.assertEqual(
                modes[mode_id]["observed_on"],
                "Muse Video 1.0 pre-update (slK3QsqbZG6q)")
        for mode_id in new_ids:
            # the generator of the 60s MV cut is unconfirmed — tagged honestly
            self.assertEqual(
                modes[mode_id]["observed_on"],
                "경계 60s MV cut (2026-12-27; generator unverified)")
        for mode in modes.values():
            self.assertTrue(mode["evidence"])
            self.assertTrue(mode["mitigation"])
            self.assertTrue(mode["related_rules"])
        self.assertIn("사라졌어", modes["subject_disappearance"]["evidence"])
        self.assertIn("아군사격함",
                      modes["friendly_fire_target_confusion"]["evidence"])
        self.assertIn("마네킹같음",
                      modes["static_root_weightless_strike"]["evidence"])
        self.assertIn("문손접이", modes["handedness_flip_within_shot"]["evidence"])
        self.assertIn("46s", modes["hand_interlock_chirality_swap"]["evidence"])
        self.assertIn("green -> brown", modes["eye_color_drift"]["evidence"])
        self.assertIn("입모양", modes["lip_sync_prompt_only_miss"]["evidence"])
        self.assertIn("다시닫힘",
                      modes["prop_state_reversal_within_shot"]["evidence"])
        self.assertIn("subject_disappearance", muse["notes"])
        self.assertIn("static_root_weightless_strike", muse["evidence_note"])
        self.assertIn("prop_state_reversal_within_shot", muse["notes"])
        self.assertIn("generator unverified", muse["evidence_note"])


class TestListingAndUnknownModel(unittest.TestCase):
    def test_list_mode_returns_supported_models_with_evidence_status(self):
        res = MP.check_model_fit(None)
        self.assertEqual(res["schema"], "model-fit/1")
        self.assertEqual(res["mode"], "profiles")
        self.assertTrue(res["passed"])
        self.assertEqual(res["default_model"], "generic")
        names = [s["model"] for s in res["supported_models"]]
        self.assertEqual(names, ALL_MODELS)
        status = {s["model"]: s["evidence_status"]
                  for s in res["supported_models"]}
        self.assertEqual(status["veo-3.1-lite"], "measured_reviewed")
        self.assertEqual(status["muse-video"], "conservative_baseline")
        self.assertEqual(status["generic"], "conservative_baseline")
        self.assertEqual(set(res["profiles"]), set(ALL_MODELS))
        self.assertEqual(
            res["profiles"]["muse-video"]["label"],
            "Muse 영상 생성 도구 (underlying model undisclosed; "
            "conservative baseline / unverified)")
        # every listed profile carries its evidence status
        for name, prof in res["profiles"].items():
            self.assertTrue(prof["evidence_status"], name)
            self.assertIn("verified", prof, name)

    def test_model_list_keyword_also_lists(self):
        res = MP.check_model_fit([_safe_cut()], model="list")
        self.assertEqual(res["mode"], "profiles")
        self.assertEqual(len(res["supported_models"]), 5)

    def test_unknown_model_is_fail_closed_with_supported_models(self):
        res = P.model_fit_check([_safe_cut()], model="sora-2")
        self.assertFalse(res["passed"])
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(_err_rules(res), {"model_profile_unknown"})
        err = res["errors"][0]
        self.assertEqual(err["severity"], "error")
        self.assertTrue(err["fix"])
        self.assertEqual(err["supported_models"], ALL_MODELS)
        self.assertEqual([s["model"] for s in res["supported_models"]],
                         ALL_MODELS)
        self.assertTrue(all(s["evidence_status"]
                            for s in res["supported_models"]))
        self.assertEqual(res["recommended_model"], "generic")
        self.assertIn("veo-3.1-lite", res["fix"])
        self.assertIn("model_profiles.json", res["fix"])


class TestAllProfilesFitSafeCut(unittest.TestCase):
    def test_safe_cut_passes_every_profile(self):
        for model in ALL_MODELS:
            res = MP.check_model_fit([_safe_cut()], model=model)
            self.assertTrue(res["passed"], (model, res.get("errors")))
            self.assertEqual(res["counts"]["errors"], 0, model)
            self.assertEqual(res["model"], model)
            self.assertEqual(res["recommended_model"], model)
            self.assertTrue(res["fix"], model)
            self.assertEqual(res["profile"]["model"], model)
            self.assertEqual(res["metrics"]["limits"]["max_duration_s"],
                             res["profile"]["max_duration_s"])

    def test_default_model_is_generic_conservative_baseline(self):
        res = MP.check_model_fit([_safe_cut()])
        self.assertEqual(res["model"], "generic")
        self.assertEqual(res["profile"]["evidence_status"],
                         "conservative_baseline")
        self.assertFalse(res["metrics"]["profile_verified"])
        self.assertNotIn("model_profile_unverified", _warn_rules(res))

    def test_muse_video_never_gives_a_fabricated_verified_pass(self):
        res = MP.check_model_fit([_safe_cut()], model="muse-video")
        self.assertTrue(res["passed"])
        self.assertFalse(res["metrics"]["profile_verified"])
        self.assertEqual(res["metrics"]["evidence_status"],
                         "conservative_baseline")
        self.assertEqual(res["metrics"]["provenance"], "unverified_vendor_cap")
        self.assertEqual(res["profile"]["provenance"], "unverified_vendor_cap")
        # standing conservative warning instead of a clean verified pass
        self.assertIn("model_profile_unverified", _warn_rules(res))
        warn = next(w for w in res["warnings"]
                    if w["rule"] == "model_profile_unverified")
        self.assertIn("conservative baseline", warn["detail"])
        self.assertIn("unverified_vendor_cap", warn["detail"])
        self.assertIn("not that the model was measured", warn["detail"])
        self.assertTrue(warn["fix"])
        self.assertEqual(res["checks"]["model_fit"], "warning")


class TestViolations(unittest.TestCase):
    def test_duration_exceeded_is_error(self):
        cut = _safe_cut(duration_s=8.5, flow_clip_s=None)
        cut.pop("flow_clip_s")
        res = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertFalse(res["passed"])
        self.assertIn("model_duration_exceeded", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "model_duration_exceeded")
        self.assertIn("8.5s", issue["detail"])
        self.assertIn("8s", issue["fix"])
        self.assertEqual(issue["recommended_model"], "veo-3.1-lite")

    def test_flow_clip_s_over_cap_also_triggers(self):
        cut = _safe_cut(duration_s=3.0, flow_clip_s=12)
        res = MP.check_model_fit([cut], model="veo-3.1-fast")
        self.assertIn("model_duration_exceeded", _err_rules(res))

    def test_muse_video_accepts_10s_but_not_more(self):
        ok = MP.check_model_fit([_safe_cut(duration_s=10.0, flow_clip_s=10)],
                                model="muse-video")
        self.assertNotIn("model_duration_exceeded", _err_rules(ok))
        self.assertTrue(ok["passed"], ok.get("errors"))
        bad = MP.check_model_fit([_safe_cut(duration_s=10.5, flow_clip_s=10)],
                                 model="muse-video")
        self.assertIn("model_duration_exceeded", _err_rules(bad))
        self.assertFalse(bad["passed"])

    def test_subject_count_error_on_lite_warning_on_fast(self):
        three = _safe_cut(cast_id=["cast_1", "cast_4", "cast_2"])
        lite = MP.check_model_fit([three], model="veo-3.1-lite")
        self.assertFalse(lite["passed"])
        self.assertIn("model_subject_count_exceeded", _err_rules(lite))
        err = next(e for e in lite["errors"]
                   if e["rule"] == "model_subject_count_exceeded")
        self.assertIn("3 independent subjects", err["detail"])
        self.assertIn("max_independent_subjects=2", err["detail"])
        self.assertEqual(err["recommended_model"], "veo-3.1-fast")
        self.assertIn("veo-3.1-fast", err["fix"])
        self.assertEqual(lite["recommended_model"], "veo-3.1-fast")

        fast = MP.check_model_fit([three], model="veo-3.1-fast")
        self.assertTrue(fast["passed"], fast.get("errors"))
        self.assertNotIn("model_subject_count_exceeded", _err_rules(fast))
        self.assertNotIn("model_subject_count_exceeded", _warn_rules(fast))

        four = _safe_cut(cast_id=["cast_1", "cast_4", "cast_2", "cast_3"])
        fast4 = MP.check_model_fit([four], model="veo-3.1-fast")
        self.assertTrue(fast4["passed"], fast4.get("errors"))
        self.assertNotIn("model_subject_count_exceeded", _err_rules(fast4))
        self.assertIn("model_subject_count_exceeded", _warn_rules(fast4))
        full4 = MP.check_model_fit([four], model="veo-3.1-full")
        self.assertNotIn("model_subject_count_exceeded",
                         _warn_rules(full4))

    def test_subject_count_from_entity_lock_entities(self):
        cut = _safe_cut()
        cut.pop("cast_id")
        cut["entity_lock"] = {"anchor": "anchor:x.png",
                              "entities": ["cast_1", "cast_4", "cast_2"]}
        res = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertIn("model_subject_count_exceeded", _err_rules(res))

    def test_fast_action_error_on_lite_warning_on_fast_and_muse(self):
        cut = _safe_cut(prompt="He throws a rapid punch and a quick kick, "
                               "then a flurry at the door.")
        lite = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertFalse(lite["passed"])
        self.assertIn("model_fast_action_risk", _err_rules(lite))
        err = next(e for e in lite["errors"]
                   if e["rule"] == "model_fast_action_risk")
        self.assertIn("veo-3.1-fast", err["fix"])
        self.assertIn("veo-3.1-full", err["fix"])
        self.assertEqual(err["recommended_model"], "veo-3.1-fast")
        self.assertEqual(lite["recommended_model"], "veo-3.1-fast")

        fast = MP.check_model_fit([cut], model="veo-3.1-fast")
        self.assertTrue(fast["passed"], fast.get("errors"))
        self.assertIn("model_fast_action_risk", _warn_rules(fast))

        muse = MP.check_model_fit([cut], model="muse-video")
        self.assertIn("model_fast_action_risk", _warn_rules(muse))
        warn = next(w for w in muse["warnings"]
                    if w["rule"] == "model_fast_action_risk")
        # observed Muse failure modes are surfaced in the warning detail
        self.assertIn("friendly_fire_target_confusion", warn["detail"])
        self.assertIn("static_root_weightless_strike", warn["detail"])
        self.assertIn("Muse Video 1.0 pre-update (slK3QsqbZG6q)",
                      warn["detail"])

        full = MP.check_model_fit([cut], model="veo-3.1-full")
        self.assertNotIn("model_fast_action_risk", _warn_rules(full))
        self.assertNotIn("model_fast_action_risk", _err_rules(full))

    def test_fast_action_from_tags_and_bool_cues(self):
        tagged = _safe_cut(tags=["combat", "rapid_hands"])
        res = MP.check_model_fit([tagged], model="veo-3.1-lite")
        self.assertIn("model_fast_action_risk", _err_rules(res))
        flagged = _safe_cut(fast_action=True)
        res2 = MP.check_model_fit([flagged], model="veo-3.1-lite")
        self.assertIn("model_fast_action_risk", _err_rules(res2))
        # safe cut has no fast-action cue
        clean = MP.check_model_fit([_safe_cut()], model="veo-3.1-lite")
        self.assertNotIn("model_fast_action_risk", _err_rules(clean))
        self.assertNotIn("model_fast_action_risk", _warn_rules(clean))

    def test_strict_prop_count_without_anchor_warns(self):
        cut = _safe_cut(strict_prop_count=True, mode="t2v")
        cut.pop("seed_source")
        res = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertIn("model_prop_conservation_risk", _warn_rules(res))
        self.assertTrue(res["passed"])  # warning, not error
        warn = next(w for w in res["warnings"]
                    if w["rule"] == "model_prop_conservation_risk")
        self.assertIn("I2V anchor", warn["fix"])
        self.assertIn("weak", warn["detail"])
        # with an I2V anchor the warning disappears
        anchored = _safe_cut(strict_prop_count=True)
        res2 = MP.check_model_fit([anchored], model="veo-3.1-lite")
        self.assertNotIn("model_prop_conservation_risk",
                         _warn_rules(res2))

    def test_prompt_overloaded_warning_respects_profile_cap(self):
        words70 = " ".join(["motion"] * 70)
        cut = _safe_cut(prompt=words70)
        lite = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertTrue(lite["passed"])
        self.assertIn("model_prompt_overloaded", _warn_rules(lite))
        warn = next(w for w in lite["warnings"]
                    if w["rule"] == "model_prompt_overloaded")
        self.assertIn("70 words", warn["detail"])
        self.assertIn("60", warn["detail"])
        self.assertTrue(warn["fix"])
        # fast cap is 100 -> 70 words fits, 130 words warns
        self.assertNotIn("model_prompt_overloaded",
                         _warn_rules(MP.check_model_fit([cut],
                                                        model="veo-3.1-fast")))
        words130 = _safe_cut(prompt=" ".join(["motion"] * 130))
        self.assertIn("model_prompt_overloaded",
                      _warn_rules(MP.check_model_fit([words130],
                                                     model="veo-3.1-full")))

    def test_resolution_ceiling_warning(self):
        cut = _safe_cut(resolution="1080p")
        lite = MP.check_model_fit([cut], model="veo-3.1-lite")
        self.assertIn("model_resolution_exceeded", _warn_rules(lite))
        self.assertEqual(lite["recommended_model"], "veo-3.1-fast")
        warn = next(w for w in lite["warnings"]
                    if w["rule"] == "model_resolution_exceeded")
        self.assertIn("720p", warn["detail"])
        self.assertEqual(warn["recommended_model"], "veo-3.1-fast")
        # fast/full list a 4K ceiling -> 1080p is fine
        self.assertNotIn("model_resolution_exceeded",
                         _warn_rules(MP.check_model_fit([cut],
                                                        model="veo-3.1-fast")))
        bad = MP.check_model_fit([_safe_cut(resolution="8k")],
                                 model="veo-3.1-full")
        self.assertIn("model_resolution_exceeded", _warn_rules(bad))

    def test_cross_clip_identity_warning_on_multi_cut_without_anchor(self):
        a = {"clip_id": "c1", "prompt": "slow walk", "duration_s": 3.0,
             "cast_id": "cast_1"}
        b = {"clip_id": "c2", "prompt": "slow turn", "duration_s": 3.0,
             "cast_id": "cast_1"}
        lite = MP.check_model_fit([a, b], model="veo-3.1-lite")
        self.assertIn("model_cross_clip_identity_risk", _warn_rules(lite))
        # fast is anchor_only -> no cross-clip identity warning
        fast = MP.check_model_fit([a, b], model="veo-3.1-fast")
        self.assertNotIn("model_cross_clip_identity_risk",
                         _warn_rules(fast))
        # anchored multi-cut plan is clean
        ok = MP.check_model_fit([_safe_cut("c1"), _safe_cut("c2")],
                                model="veo-3.1-lite")
        self.assertNotIn("model_cross_clip_identity_risk",
                         _warn_rules(ok))
        # single cut never triggers it
        one = MP.check_model_fit([a], model="veo-3.1-lite")
        self.assertNotIn("model_cross_clip_identity_risk",
                         _warn_rules(one))

    def test_missing_optional_fields_do_not_crash(self):
        res = MP.check_model_fit([{"clip_id": "x"}], model="veo-3.1-lite")
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"]["cuts"], 1)
        self.assertIsNone(res["metrics"]["per_cut"][0]["duration_s"])
        self.assertFalse(res["metrics"]["per_cut"][0]["has_anchor"])
        with self.assertRaises(TypeError):
            MP.check_model_fit(["not-a-dict"])  # type: ignore[list-item]


class TestPolicyKnobs(unittest.TestCase):
    def test_override_suppresses_issue(self):
        cut = _safe_cut(duration_s=9.0)
        cut.pop("flow_clip_s")
        res = MP.check_model_fit(
            [cut], model="veo-3.1-lite",
            options={"overrides": {
                "model_duration_exceeded": "two beats trimmed in post"}})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["overrides"], 1)
        self.assertEqual(res["overrides"][0]["rule"],
                         "model_duration_exceeded")

    def test_check_can_be_turned_off(self):
        cut = _safe_cut(duration_s=20.0, flow_clip_s=20)
        res = MP.check_model_fit(
            [cut], model="veo-3.1-lite",
            options={"checks": {"model_fit": "off"}})
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["model_fit"], "pass")
        res2 = MP.check_model_fit(
            [cut], model="veo-3.1-lite",
            options={"checks": {"model_duration_exceeded": "off"}})
        self.assertNotIn("model_duration_exceeded", _err_rules(res2))

    def test_strict_promotes_warnings_to_errors(self):
        cut = _safe_cut(resolution="1080p")
        res = MP.check_model_fit([cut], model="veo-3.1-lite",
                                 options={"strict": True})
        self.assertFalse(res["passed"])
        self.assertIn("model_resolution_exceeded", _err_rules(res))


class TestReset5ShotTemplate(unittest.TestCase):
    def setUp(self):
        self.cuts = json.loads(SEQ_PATH.read_text(encoding="utf-8"))["cuts"]

    def test_reset_5shot_sequence_passes_veo_3_1_lite_with_zero_errors(self):
        res = P.model_fit_check(str(SEQ_PATH), model="veo-3.1-lite")
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["cuts"], 5)
        self.assertEqual(res["metrics"]["cuts"],
                         ["r01", "r02", "r03", "r04", "r05"])
        self.assertTrue(res["metrics"]["profile_verified"])
        self.assertEqual(res["recommended_model"], "veo-3.1-lite")
        # only non-blocking warning: r03's 162-word prompt (viseme hint)
        self.assertEqual(_warn_rules(res), {"model_prompt_overloaded"})
        warn = res["warnings"][0]
        self.assertEqual(warn["clip_id"], "r03")
        self.assertIn("162 words", warn["detail"])

    def test_reset_5shot_sequence_has_zero_errors_on_all_models(self):
        for model in ALL_MODELS:
            res = MP.check_model_fit(self.cuts, model=model)
            self.assertTrue(res["passed"], (model, res.get("errors")))
            self.assertEqual(res["counts"]["errors"], 0, model)
        muse = MP.check_model_fit(self.cuts, model="muse-video")
        self.assertIn("model_profile_unverified", _warn_rules(muse))
        self.assertFalse(muse["metrics"]["profile_verified"])

    def test_per_cut_metrics_for_template(self):
        res = MP.check_model_fit(self.cuts, model="veo-3.1-lite")
        per = {c["clip_id"]: c for c in res["metrics"]["per_cut"]}
        self.assertEqual(per["r05"]["independent_subjects"], 2)
        self.assertEqual(per["r01"]["independent_subjects"], 1)
        self.assertTrue(all(c["has_anchor"] for c in per.values()))
        self.assertEqual(per["r03"]["prompt_words"], 162)

    def test_plan_dict_and_cli_inputs(self):
        plan = {"cuts": self.cuts}
        self.assertTrue(MP.check_model_fit(plan, model="veo-3.1-lite")["passed"])
        self.assertTrue(P.model_fit_check(plan, model="veo-3.1-lite")["passed"])


class TestCliAndMcp(unittest.TestCase):
    def test_cli_model_profiles_and_clip_gate_subcommand(self):
        good = subprocess.run(
            [sys.executable, str(ROOT / "model_profiles.py"), str(SEQ_PATH),
             "--model", "veo-3.1-lite"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(good.returncode, 0, good.stderr[-300:])
        self.assertIn("\"passed\": true", good.stdout)
        self.assertIn("veo-3.1-lite", good.stdout)

        listed = subprocess.run(
            [sys.executable, str(ROOT / "model_profiles.py"), "--list"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(listed.returncode, 0, listed.stderr[-300:])
        self.assertIn("supported_models", listed.stdout)
        for name in ALL_MODELS:
            self.assertIn(name, listed.stdout)

        sub_good = subprocess.run(
            [sys.executable, str(ROOT / "clip_gate.py"), "model-fit",
             str(SEQ_PATH), "--model", "veo-3.1-lite"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(sub_good.returncode, 0, sub_good.stderr[-300:])
        self.assertIn("\"passed\": true", sub_good.stdout)

        sub_list = subprocess.run(
            [sys.executable, str(ROOT / "clip_gate.py"), "model-fit", "--list"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(sub_list.returncode, 0, sub_list.stderr[-300:])
        self.assertIn("supported_models", sub_list.stdout)

    def test_cli_unknown_model_exits_1(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "model_profiles.py"), str(SEQ_PATH),
             "--model", "sora-2"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr[-300:])
        self.assertIn("model_profile_unknown", proc.stdout)
        self.assertIn("supported_models", proc.stdout)
        sub = subprocess.run(
            [sys.executable, str(ROOT / "clip_gate.py"), "model-fit",
             str(SEQ_PATH), "--model", "sora-2"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(sub.returncode, 1, sub.stderr[-300:])
        self.assertIn("model_profile_unknown", sub.stdout)

    def test_cli_duration_violation_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps({"cuts": [_safe_cut(
                duration_s=12.0, flow_clip_s=12)]}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "model_profiles.py"), str(p),
                 "--model", "veo-3.1-lite"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 1, proc.stderr[-300:])
            self.assertIn("model_duration_exceeded", proc.stdout)

    def test_mcp_tool_enum_description_and_call(self):
        try:
            import asyncio
            import server as mcp_server
        except Exception as exc:
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertIn("model_fit_check", names)
            self.assertEqual(len(tools), 55)
            tool = next(t for t in tools if t.name == "model_fit_check")
            self.assertIsNotNone(tool.output_schema)
            model_schema = tool.input_schema["properties"]["model"]
            self.assertEqual(model_schema["enum"], ALL_MODELS)
            self.assertEqual(model_schema["default"], "generic")
            # the MCP description lists all five models + evidence status
            for name in ALL_MODELS:
                self.assertIn(name, tool.description)
            for word in ("measured/reviewed", "reviewed, not lab-measured",
                         "conservative baseline", "unverified",
                         "underlying model"):
                self.assertIn(word, tool.description)

            call = await mcp_server.mcp.call_tool(
                "model_fit_check",
                {"cuts": str(SEQ_PATH), "model": "veo-3.1-lite"})
            body = call.structured_content
            self.assertEqual(body["schema"], "model-fit/1")
            self.assertTrue(body["passed"], body.get("errors"))
            self.assertEqual(body["counts"]["errors"], 0)

            listed = await mcp_server.mcp.call_tool("model_fit_check", {})
            lst = listed.structured_content
            self.assertEqual(lst["mode"], "profiles")
            self.assertEqual([s["model"] for s in lst["supported_models"]],
                             ALL_MODELS)

        asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
