#!/usr/bin/env python3
"""Tests for #0.4 ACTION_PHYSICS — action_physics_check (0 paid calls).

Covers the five physical choreography dimensions (weight_transfer,
recoil_reaction, transition_gap, weapon_space_fit, footwork_pivot), the
hand-contact handedness guard (action_hand_contact_needs_end_frame), the
mechanical-state lock (action_mechanism_state_unlocked), opt-in / strict
compatibility for existing cuts, policy knobs, the CLI exit codes, the
clip_gate subcommand, the pipeline wrapper and the MCP tool registration.

Pure stdlib, 0 paid calls::

    python3 tests/test_action_physics.py
    python3 -S tests/test_action_physics.py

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

import action_physics as AP  # noqa: E402
import pipeline as P  # noqa: E402

HAND_FIX = (
    "Text-only handedness lock fails when the wrist rotates. Either supply "
    "both start_frame + end_frame stills, or split into two cuts skipping "
    "the wrist-rotation frame."
)
MECH_FIX = (
    "Declare mechanism_type + single-direction state transition (e.g. "
    "closed->open; no reverse without opposing force) and consider "
    "start_frame+end_frame stills."
)


def _rules(bucket) -> list[str]:
    return [e.get("rule") for e in (bucket or [])]


def _err_rules(res: dict) -> set[str]:
    return set(_rules(res.get("errors")))


def _warn_rules(res: dict) -> set[str]:
    return set(_rules(res.get("warnings")))


def _all_rules(res: dict) -> set[str]:
    return set(_rules(res.get("issues")))


def _full_ap(**overrides) -> dict:
    """A complete, physically valid action_physics declaration (unarmed/open)."""
    ap = {
        "weapon_reach": "unarmed",
        "available_space": "open",
        "weight_transfer": "hips drive forward, weight onto the front foot",
        "recoil_reaction": "shoulders snap back on impact, follow-through settles",
        "transition_gap": {"anticipation_s": 0.3, "recovery_s": 0.4},
        "weapon_space_fit": {"retreat": "backstep out of range"},
        "footwork_pivot": "short shuffle step, rear-foot pivot",
    }
    ap.update(overrides)
    return ap


def _cut(cid: str = "c01", ap: dict | None = None, prompt: str | None = None,
         **extra) -> dict:
    cut = {"clip_id": cid, "prompt": prompt if prompt is not None else
           "the fighter moves through the frame"}
    if ap is not None:
        cut["action_physics"] = ap
    cut.update(extra)
    return cut


def _strip(ap: dict, *keys) -> dict:
    out = copy.deepcopy(ap)
    for k in keys:
        out.pop(k, None)
    return out


# ---------------------------------------------------------------------
# 1) weight_transfer
# ---------------------------------------------------------------------

class TestWeightTransfer(unittest.TestCase):
    def test_mannequin_strike_fails_weight_transfer(self):
        # "위치전환없이 체중싣기없이 바로 제자리에서 딱 때림 완전 마네킹같음"
        cut = _cut(ap=_strip(_full_ap(), "weight_transfer"),
                   prompt="he punches from a standing position")
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_missing_weight_transfer", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_weight_transfer")
        self.assertIn("마네킹", issue["detail"])
        self.assertTrue(issue["fix"])
        self.assertEqual(issue["cut_id"], "c01")
        # the declaration opted in, so only the missing dimension reports
        self.assertEqual(_err_rules(res), {"action_missing_weight_transfer"})

    def test_explicit_false_weight_transfer_fails(self):
        cut = _cut(ap=_full_ap(weight_transfer=False))
        res = AP.action_physics_check([cut])
        self.assertIn("action_missing_weight_transfer", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_weight_transfer")
        self.assertIn("weight_transfer declared false", issue["detail"])

    def test_negated_weight_cue_is_not_a_positive_cue(self):
        cut = _cut(ap=_strip(_full_ap(), "weight_transfer"),
                   prompt="he stands rooted in place without shifting weight")
        res = AP.action_physics_check([cut])
        self.assertIn("action_missing_weight_transfer", _err_rules(res))
        cut_ko = _cut(ap=_strip(_full_ap(), "weight_transfer"),
                      prompt="그는 제자리에서 체중 이동 없이 주먹을 뻗는다")
        res_ko = AP.action_physics_check([cut_ko])
        self.assertIn("action_missing_weight_transfer", _err_rules(res_ko))

    def test_declared_weight_transfer_passes(self):
        cut = _cut(ap=_full_ap(
            weight_transfer="steps in, hips rotate, weight onto the front foot"))
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertNotIn("action_missing_weight_transfer", _all_rules(res))
        pc = res["metrics"]["per_cut"][0]
        self.assertTrue(pc["dimensions"]["weight_transfer"])

    def test_positive_prompt_cue_satisfies_weight_transfer(self):
        cut = _cut(ap=_strip(_full_ap(), "weight_transfer"),
                   prompt="she shifts her weight onto the front foot and lunges in")
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertNotIn("action_missing_weight_transfer", _all_rules(res))

    def test_korean_weight_cue_satisfies_weight_transfer(self):
        cut = _cut(ap=_strip(_full_ap(), "weight_transfer"),
                   prompt="그는 앞발로 체중을 실어 주먹을 뻗는다")
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_missing_weight_transfer", _all_rules(res))


# ---------------------------------------------------------------------
# 2) recoil_reaction
# ---------------------------------------------------------------------

class TestRecoilReaction(unittest.TestCase):
    def test_missing_recoil_fails(self):
        cut = _cut(ap=_strip(_full_ap(), "recoil_reaction"),
                   prompt="he throws a punch")
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_missing_recoil_reaction", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_recoil_reaction")
        self.assertIn("반작용", issue["detail"])
        self.assertIn("recoil_reaction", issue["fix"])

    def test_declared_recoil_passes(self):
        cut = _cut(ap=_full_ap(
            recoil_reaction="the blade rebounds on impact; shoulders recoil"))
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertNotIn("action_missing_recoil_reaction", _all_rules(res))

    def test_recoil_prompt_cue_passes(self):
        cut = _cut(ap=_strip(_full_ap(), "recoil_reaction"),
                   prompt="the blade hits and recoils, his shoulders snap back")
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_missing_recoil_reaction", _all_rules(res))

    def test_negated_recoil_cue_fails(self):
        cut = _cut(ap=_strip(_full_ap(), "recoil_reaction"),
                   prompt="he punches with no recoil at all")
        res = AP.action_physics_check([cut])
        self.assertIn("action_missing_recoil_reaction", _err_rules(res))


# ---------------------------------------------------------------------
# 3) transition_gap
# ---------------------------------------------------------------------

class TestTransitionGap(unittest.TestCase):
    def test_close_then_immediate_strike_without_gap_fails(self):
        # "가까우면 무조건 꿀밤만 때림" — no blank between consecutive actions
        cut = _cut(ap=_strip(_full_ap(), "transition_gap"),
                   prompt="when the enemy is close he immediately swings")
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_missing_transition_gap", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_transition_gap")
        self.assertIn("빈칸", issue["detail"])
        self.assertIn("transition_gap", issue["fix"])

    def test_zero_gap_fails(self):
        for value in (0, 0.0, "0", "0s", {"gap_s": 0.0},
                      {"anticipation_s": 0.0, "recovery_s": 0.0}, False):
            cut = _cut(ap=_full_ap(transition_gap=value))
            res = AP.action_physics_check([cut])
            self.assertIn("action_missing_transition_gap", _err_rules(res),
                          value)

    def test_numeric_gap_passes(self):
        for value in (0.2, 0.4, "0.3s", "300ms", {"gap_s": 0.25}):
            cut = _cut(ap=_full_ap(transition_gap=value))
            res = AP.action_physics_check([cut])
            self.assertTrue(res["passed"], (value, res.get("errors")))

    def test_dict_gap_sum_threshold(self):
        ok = _cut(ap=_full_ap(
            transition_gap={"anticipation_s": 0.1, "recovery_s": 0.15}))
        self.assertTrue(AP.action_physics_check([ok])["passed"])
        short = _cut(ap=_full_ap(
            transition_gap={"anticipation_s": 0.1, "recovery_s": 0.05}))
        res = AP.action_physics_check([short])
        self.assertIn("action_missing_transition_gap", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_transition_gap")
        self.assertIn("0.2s minimum", issue["detail"])

    def test_text_gap_passes(self):
        cut = _cut(ap=_full_ap(
            transition_gap="winds up, then resets to guard before the next swing"))
        self.assertTrue(AP.action_physics_check([cut])["passed"])

    def test_separate_anticipation_key_passes(self):
        ap = _strip(_full_ap(), "transition_gap")
        ap["anticipation_s"] = 0.3
        cut = _cut(ap=ap)
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_transition_prompt_cue_passes(self):
        cut = _cut(ap=_strip(_full_ap(), "transition_gap"),
                   prompt="he winds up, strikes, then recovers her balance")
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_missing_transition_gap", _all_rules(res))

    def test_min_gap_s_option(self):
        cut = _cut(ap=_full_ap(transition_gap=0.3))
        self.assertTrue(AP.action_physics_check([cut])["passed"])
        res = AP.action_physics_check([cut], options={"min_gap_s": 0.5})
        self.assertIn("action_missing_transition_gap", _err_rules(res))


# ---------------------------------------------------------------------
# 4) weapon_space_fit
# ---------------------------------------------------------------------

class TestWeaponSpaceFit(unittest.TestCase):
    def _long(self, **overrides) -> dict:
        ap = _full_ap(weapon_reach="long")
        ap.pop("weapon_space_fit", None)
        ap.update(overrides)
        return _cut(ap=ap)

    def test_long_in_confined_without_adaptation_fails(self):
        cut = self._long(available_space="confined")
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_weapon_space_mismatch", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_weapon_space_mismatch")
        self.assertIn("available_space=confined", issue["detail"])
        self.assertIn("pivot", issue["fix"])
        self.assertIn("상체", issue["fix"])
        pc = res["metrics"]["per_cut"][0]
        self.assertEqual(pc["weapon_reach"], "long")
        self.assertEqual(pc["available_space"], "confined")
        self.assertFalse(pc["dimensions"]["weapon_space_fit"])

    def test_long_in_confined_with_twist_lean_pivot_passes(self):
        cut = self._long(available_space="confined",
                         weapon_space_fit={"pivot": True, "twist": True,
                                           "lean": True})
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertFalse(res["errors"])
        self.assertTrue(
            res["metrics"]["per_cut"][0]["dimensions"]["weapon_space_fit"])

    def test_long_in_confined_with_short_grip_butt_strike_passes(self):
        cut = self._long(available_space="confined",
                         weapon_space_fit={"short_grip": True,
                                           "butt_strike": True})
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_long_in_tight_with_text_adaptation_cue_passes(self):
        cut = self._long(available_space="tight",
                         prompt="in the narrow corridor he twists his torso and "
                                "leans back to swing")
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_long_in_tight_without_adaptation_fails(self):
        cut = self._long(available_space="tight",
                         prompt="a longsword duel in a narrow hallway")
        res = AP.action_physics_check([cut])
        self.assertIn("action_weapon_space_mismatch", _err_rules(res))

    def test_long_in_open_with_retreat_spacing_passes(self):
        cut = self._long(available_space="open",
                         weapon_space_fit={"retreat":
                                           "backstep out of range"})
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertFalse(res["errors"])

    def test_long_in_open_with_lateral_spacing_passes(self):
        cut = self._long(available_space="open",
                         weapon_space_fit={"lateral": True,
                                           "keep_distance": True})
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_long_in_open_without_spacing_fails(self):
        cut = self._long(available_space="open",
                         weapon_space_fit={"pivot": True, "twist": True})
        res = AP.action_physics_check([cut])
        self.assertIn("action_weapon_space_mismatch", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_weapon_space_mismatch")
        self.assertIn("spacing recovery", issue["detail"])
        self.assertIn("거리를 벌리려", issue["fix"])

    def test_long_in_open_with_spacing_text_cue_passes(self):
        cut = self._long(available_space="open",
                         prompt="he steps back to keep distance with his spear")
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_short_and_unarmed_fit_any_space(self):
        for reach in ("short", "unarmed"):
            for space in ("open", "tight", "confined"):
                cut = self._long(weapon_reach=reach, available_space=space)
                res = AP.action_physics_check([cut])
                self.assertTrue(res["passed"], (reach, space, res.get("errors")))

    def test_invalid_enum_is_action_physics_invalid(self):
        cut = self._long(weapon_reach="laser", available_space="open")
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_physics_invalid", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_physics_invalid")
        self.assertIn("weapon_reach", issue["detail"])
        self.assertIn("unarmed", issue["fix"])
        # the fit dimension is not judged on a guessed value
        self.assertIsNone(
            res["metrics"]["per_cut"][0]["dimensions"]["weapon_space_fit"])

        bad_space = self._long(available_space="outer_space")
        res2 = AP.action_physics_check([bad_space])
        self.assertIn("action_physics_invalid", _err_rules(res2))

    def test_reach_and_space_are_inferred_from_prompt(self):
        cut = _cut(ap=_strip(_full_ap(), "weapon_reach", "available_space",
                             "weapon_space_fit"),
                   prompt="a longsword duel inside a narrow corridor")
        res = AP.action_physics_check([cut])
        self.assertIn("action_weapon_space_mismatch", _err_rules(res))
        pc = res["metrics"]["per_cut"][0]
        self.assertEqual(pc["weapon_reach"], "long")
        self.assertEqual(pc["reach_source"], "inferred")
        self.assertEqual(pc["available_space"], "tight")
        self.assertEqual(pc["space_source"], "inferred")


# ---------------------------------------------------------------------
# 5) footwork_pivot
# ---------------------------------------------------------------------

class TestFootworkPivot(unittest.TestCase):
    def test_missing_footwork_fails(self):
        cut = _cut(ap=_strip(_full_ap(), "footwork_pivot"),
                   prompt="he punches from a standing position")
        res = AP.action_physics_check([cut])
        self.assertIn("action_missing_footwork_pivot", _err_rules(res))
        issue = next(e for e in res["errors"]
                     if e["rule"] == "action_missing_footwork_pivot")
        self.assertIn("스텝", issue["detail"])
        self.assertIn("footwork_pivot", issue["fix"])

    def test_declared_footwork_passes(self):
        cut = _cut(ap=_full_ap(
            footwork_pivot="step change: short shuffle step and rear-foot pivot"))
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))

    def test_footwork_prompt_cue_passes(self):
        cut = _cut(ap=_strip(_full_ap(), "footwork_pivot"),
                   prompt="he pivots on the rear foot and steps through")
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_missing_footwork_pivot", _all_rules(res))

    def test_korean_step_change_cue_passes(self):
        cut = _cut(ap=_strip(_full_ap(), "footwork_pivot"),
                   prompt="그는 스텝을 바꾸며 옆으로 선다")
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_missing_footwork_pivot", _all_rules(res))


# ---------------------------------------------------------------------
# full valid beat / result schema
# ---------------------------------------------------------------------

class TestValidBeatAndSchema(unittest.TestCase):
    def test_full_physics_combat_beat_passes_with_zero_errors(self):
        cut = _cut(ap=_full_ap(), prompt="he lunges at the zombie")
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"])
        self.assertEqual(res["verdict"], "pass")
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])
        self.assertEqual(res["issues"], [])
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["action_cuts"], 1)
        self.assertEqual(res["counts"]["evaluated"], 1)
        self.assertEqual(res["checks"], {"action_physics": "pass"})
        pc = res["metrics"]["per_cut"][0]
        self.assertTrue(all(pc["dimensions"].values()), pc["dimensions"])
        self.assertEqual(pc["missing_dimensions"], [])
        self.assertTrue(pc["opted_in"])

    def test_full_physics_from_prompt_cues_only_passes(self):
        cut = _cut(ap={"weapon_reach": "unarmed", "available_space": "open"},
                   prompt="She shifts her weight onto the front foot and steps "
                          "in. The blade recoils on impact and her shoulders "
                          "snap back. She winds up, then resets to guard, and "
                          "pivots on the rear foot.")
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["errors"], [])

    def test_result_schema_keys_and_issue_shape(self):
        cut = _cut(ap={})  # declared opt-in, nothing filled in
        res = AP.action_physics_check([cut])
        self.assertEqual(res["schema"], "action-physics/1")
        self.assertEqual(res["tool"], "film-pipeline")
        self.assertEqual(res["mode"], "action_physics")
        self.assertIs(res["strict"], False)
        for key in ("passed", "verdict", "errors", "warnings", "issues",
                    "counts", "checks", "metrics", "fix", "limit"):
            self.assertIn(key, res, key)
        self.assertTrue(res["issues"])
        for issue in res["issues"]:
            for field in ("cut_id", "rule", "severity", "detail", "fix"):
                self.assertIn(field, issue)
                self.assertTrue(str(issue[field]).strip(), (field, issue))
            self.assertIn(issue["severity"], ("error", "warning"))
        self.assertEqual(res["counts"]["errors"], len(res["errors"]))
        self.assertEqual(res["counts"]["warnings"], len(res["warnings"]))
        self.assertEqual(len(res["issues"]),
                         len(res["errors"]) + len(res["warnings"]))
        self.assertIn("default_severity", res["metrics"]["rules"]
                      ["action_missing_weight_transfer"])
        self.assertIn("summary", res["metrics"]["rules"]
                      ["action_missing_weight_transfer"])

    def test_invalid_block_type_is_an_error(self):
        cut = {"clip_id": "x1", "prompt": "he punches",
               "action_physics": "all good"}
        res = AP.action_physics_check([cut])
        self.assertFalse(res["passed"])
        self.assertIn("action_physics_invalid", _err_rules(res))

    def test_bad_input_raises(self):
        with self.assertRaises(ValueError):
            AP.action_physics_check(None)
        with self.assertRaises(TypeError):
            AP.action_physics_check(["not a dict"])

    def test_pipeline_wrapper_matches_module(self):
        cut = _cut(ap=_full_ap())
        a = AP.action_physics_check([cut])
        b = P.action_physics_check([cut])
        self.assertEqual(a, b)
        self.assertEqual(AP.check_action_physics([cut]), a)
        self.assertIn("action_physics_check", P.__all__)


# ---------------------------------------------------------------------
# opt-in / compatibility / policy knobs
# ---------------------------------------------------------------------

class TestOptInCompatibility(unittest.TestCase):
    def test_non_combat_cut_without_declaration_is_skipped(self):
        cut = {"clip_id": "n01",
               "prompt": "she turns toward the rain-streaked window mid-motion"}
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"])
        self.assertEqual(res["issues"], [])
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])
        self.assertEqual(res["checks"], {"action_physics": "skipped"})
        self.assertEqual(res["counts"]["skipped"], 1)
        self.assertEqual(res["counts"]["evaluated"], 0)
        self.assertEqual(res["counts"]["action_cuts"], 0)

    def test_combat_cue_without_block_warns_only_by_default(self):
        cut = {"clip_id": "f01", "prompt": "he punches at the enemy"}
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"])
        self.assertEqual(_warn_rules(res), {"action_physics_undeclared"})
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["checks"], {"action_physics": "warning"})
        issue = res["warnings"][0]
        self.assertEqual(issue["severity"], "warning")
        self.assertIn("text:punch", issue["detail"])

    def test_strict_evaluates_undeclared_combat_cut_as_error(self):
        cut = {"clip_id": "f02", "prompt": "he punches at the enemy"}
        res = AP.action_physics_check([cut], strict=True)
        self.assertFalse(res["passed"])
        self.assertTrue(res["strict"])
        self.assertIn("action_physics_undeclared", _err_rules(res))
        self.assertIn("action_missing_weight_transfer", _err_rules(res))
        self.assertIn("action_missing_recoil_reaction", _err_rules(res))
        self.assertIn("action_missing_transition_gap", _err_rules(res))
        self.assertIn("action_missing_footwork_pivot", _err_rules(res))
        self.assertTrue(all(e["severity"] == "error" for e in res["issues"]))

    def test_strict_with_full_prompt_cues_only_reports_undeclared(self):
        cut = {"clip_id": "f03",
               "prompt": "She shifts her weight onto the front foot and steps "
                         "into the strike; the blade recoils on impact; she "
                         "winds up then resets to guard; she pivots on the "
                         "rear foot."}
        res = AP.action_physics_check([cut], strict=True)
        self.assertFalse(res["passed"])
        self.assertEqual(_err_rules(res), {"action_physics_undeclared"})

    def test_strict_option_in_options_dict(self):
        cut = {"clip_id": "f04", "prompt": "he kicks the door"}
        res = AP.action_physics_check([cut], options={"strict": True})
        self.assertTrue(res["strict"])
        self.assertFalse(res["passed"])

    def test_disabled_action_physics_is_skipped_even_in_strict(self):
        for ap_raw in (False, {"enabled": False}, "false",
                       {"enabled": "no"}):
            cut = {"clip_id": "d01", "prompt": "he punches at the enemy",
                   "action_physics": ap_raw}
            res = AP.action_physics_check([cut], strict=True)
            self.assertTrue(res["passed"], ap_raw)
            self.assertEqual(res["issues"], [], ap_raw)
            self.assertEqual(res["counts"]["skipped"], 1)

    def test_override_records_and_clears_error(self):
        cut = _cut(ap={})
        res = AP.action_physics_check(
            [cut], options={"overrides": {
                "action_missing_weight_transfer": "intentional test",
                "action_missing_recoil_reaction": "intentional test",
                "action_missing_transition_gap": "intentional test",
                "action_missing_footwork_pivot": "intentional test"}})
        self.assertTrue(res["passed"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["counts"]["overrides"], 4)
        self.assertEqual(res["checks"], {"action_physics": "override"})
        self.assertTrue(all(o["cut_id"] == "c01" for o in res["overrides"]))

    def test_severity_downgrade_makes_it_passed_with_warning(self):
        cut = _cut(ap=_strip(_full_ap(), "weight_transfer"))
        res = AP.action_physics_check(
            [cut], options={"severity": {
                "action_missing_weight_transfer": "warning"}})
        self.assertTrue(res["passed"])
        self.assertEqual(_warn_rules(res), {"action_missing_weight_transfer"})
        self.assertEqual(res["checks"], {"action_physics": "warning"})

    def test_mixed_multi_cut_plan_counts(self):
        cuts = [
            {"clip_id": "m1", "prompt": "she turns toward the window"},
            _cut("m2", ap=_full_ap()),
            _cut("m3", ap=_strip(_full_ap(), "footwork_pivot")),
        ]
        res = AP.action_physics_check(cuts)
        self.assertFalse(res["passed"])
        self.assertEqual(res["counts"]["cuts"], 3)
        self.assertEqual(res["counts"]["action_cuts"], 2)
        self.assertEqual(res["counts"]["evaluated"], 2)
        self.assertEqual(res["counts"]["skipped"], 1)
        self.assertEqual([e["cut_id"] for e in res["errors"]], ["m3"])
        ids = [c["clip_id"] for c in res["metrics"]["per_cut"]]
        self.assertEqual(ids, ["m1", "m2", "m3"])


# ---------------------------------------------------------------------
# hand-contact handedness guard
# ---------------------------------------------------------------------

class TestHandContactGuard(unittest.TestCase):
    def test_hand_contact_without_frames_warns(self):
        cut = {"clip_id": "h01", "hand_contact": True,
               "prompt": "her hand grabs the door handle and pulls"}
        res = AP.action_physics_check([cut])
        self.assertTrue(res["passed"])
        self.assertEqual(_warn_rules(res),
                         {"action_hand_contact_needs_end_frame"})
        issue = res["warnings"][0]
        self.assertIn("start_frame", issue["detail"])
        self.assertIn("end_frame", issue["detail"])
        self.assertEqual(issue["fix"], HAND_FIX)

    def test_hand_contact_prompt_cue_triggers_without_flag(self):
        cut = {"clip_id": "h02",
               "prompt": "his hand reaches for the door handle and turns it"}
        res = AP.action_physics_check([cut])
        self.assertIn("action_hand_contact_needs_end_frame", _warn_rules(res))
        self.assertTrue(res["passed"])  # warning, not error

    def test_interlocked_hands_cue_triggers(self):
        cut = {"clip_id": "h03",
               "prompt": "close-up of interlocked hands at 46s"}
        res = AP.action_physics_check([cut])
        self.assertIn("action_hand_contact_needs_end_frame", _warn_rules(res))

    def test_hand_contact_with_start_and_end_frames_is_clean(self):
        cut = {"clip_id": "h04", "hand_contact": True,
               "prompt": "her hand grabs the door handle",
               "start_frame": "stills/h04_start.png",
               "end_frame": "stills/h04_end.png"}
        res = AP.action_physics_check([cut])
        self.assertEqual(_all_rules(res), set())
        self.assertEqual(res["issues"], [])

    def test_hand_contact_with_only_start_frame_still_warns(self):
        cut = {"clip_id": "h05", "hand_contact": True,
               "prompt": "her hand grabs the door handle",
               "start_frame": "stills/h05_start.png"}
        res = AP.action_physics_check([cut])
        self.assertIn("action_hand_contact_needs_end_frame", _warn_rules(res))
        issue = next(w for w in res["warnings"]
                     if w["rule"] == "action_hand_contact_needs_end_frame")
        self.assertIn("end_frame", issue["detail"])

    def test_split_cut_satisfies_the_guard(self):
        cut = {"clip_id": "h06", "hand_contact": True, "split_cut": True,
               "prompt": "her hand grabs the door handle"}
        res = AP.action_physics_check([cut])
        self.assertEqual(_all_rules(res), set())

    def test_explicit_false_hand_contact_opts_out(self):
        cut = {"clip_id": "h07", "hand_contact": False,
               "prompt": "his hand reaches for the door handle"}
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_hand_contact_needs_end_frame",
                         _all_rules(res))

    def test_hand_contact_in_action_physics_block(self):
        ap = _strip(_full_ap(), "weapon_space_fit")
        ap["hand_contact"] = True
        cut = _cut(ap=ap)
        res = AP.action_physics_check([cut])
        self.assertIn("action_hand_contact_needs_end_frame", _warn_rules(res))
        self.assertTrue(res["passed"], res.get("errors"))


# ---------------------------------------------------------------------
# mechanical state lock
# ---------------------------------------------------------------------

class TestMechanismStateGuard(unittest.TestCase):
    def test_unlocked_mechanism_state_warns(self):
        # "문도 열림이 다시 닫힘으로 바뀐다" — hinge with no direction lock
        cut = {"clip_id": "m01",
               "action_physics": {"mechanism_state": {
                   "mechanism_type": "hinge", "state_from": "open",
                   "state_to": "closed"}}}
        res = AP.action_physics_check([cut])
        self.assertIn("action_mechanism_state_unlocked", _warn_rules(res))
        issue = next(w for w in res["warnings"]
                     if w["rule"] == "action_mechanism_state_unlocked")
        self.assertEqual(issue["fix"], MECH_FIX)
        self.assertIn("direction", issue["detail"])
        self.assertIn("hinge", issue["detail"])

    def test_mechanism_with_type_and_monotone_passes(self):
        cut = {"clip_id": "m02",
               "action_physics": {"mechanism_state": {
                   "mechanism_type": "hinge", "state_from": "closed",
                   "state_to": "open", "direction": "opening",
                   "monotone": True}}}
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_mechanism_state_unlocked", _all_rules(res))

    def test_single_direction_flag_also_locks(self):
        cut = {"clip_id": "m03",
               "action_physics": {"mechanism_state": {
                   "mechanism_type": "latch", "state_from": "closed",
                   "state_to": "open", "single_direction": True}}}
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_mechanism_state_unlocked", _all_rules(res))

    def test_missing_mechanism_type_warns(self):
        cut = {"clip_id": "m04",
               "action_physics": {"mechanism_state": {
                   "state_from": "closed", "state_to": "open",
                   "direction": "opening"}}}
        res = AP.action_physics_check([cut])
        issue = next(w for w in res["warnings"]
                     if w["rule"] == "action_mechanism_state_unlocked")
        self.assertIn("mechanism_type", issue["detail"])
        self.assertIn("missing: mechanism_type", issue["detail"])

    def test_reverse_state_sequence_without_opposing_force_warns(self):
        cut = {"clip_id": "m05",
               "action_physics": {"mechanism_state": {
                   "mechanism_type": "latch",
                   "state_sequence": ["closed", "open", "closed"],
                   "direction": "opening"}}}
        res = AP.action_physics_check([cut])
        issue = next(w for w in res["warnings"]
                     if w["rule"] == "action_mechanism_state_unlocked")
        self.assertIn("reverse_transition", issue["detail"])
        self.assertIn("closed -> open -> closed", issue["detail"])

    def test_reverse_sequence_with_opposing_force_passes(self):
        cut = {"clip_id": "m06",
               "action_physics": {"mechanism_state": {
                   "mechanism_type": "latch",
                   "state_sequence": ["closed", "open", "closed"],
                   "direction": "opening",
                   "opposing_force": "the wind slams it shut"}}}
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_mechanism_state_unlocked", _all_rules(res))

    def test_mechanism_false_opts_out(self):
        cut = {"clip_id": "m07", "mechanism_state": False,
               "action_physics": {"mechanism_state": False}}
        res = AP.action_physics_check([cut])
        self.assertNotIn("action_mechanism_state_unlocked", _all_rules(res))


# ---------------------------------------------------------------------
# CLI / clip_gate subcommand / MCP
# ---------------------------------------------------------------------

class TestCliAndMcp(unittest.TestCase):
    def _write(self, td: str, name: str, payload) -> str:
        p = Path(td) / name
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            good = self._write(td, "good.json", {"cuts": [_cut(ap=_full_ap())]})
            bad = self._write(td, "bad.json", {"cuts": [_cut(ap={})]})
            g = subprocess.run(
                [sys.executable, str(ROOT / "action_physics.py"), good],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(g.returncode, 0, g.stderr[-300:])
            self.assertIn("action-physics/1", g.stdout)
            b = subprocess.run(
                [sys.executable, str(ROOT / "action_physics.py"), bad],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(b.returncode, 1, b.stderr[-300:])
            self.assertIn("action_missing_weight_transfer", b.stdout)

    def test_cli_strict_and_override(self):
        with tempfile.TemporaryDirectory() as td:
            combat = self._write(td, "combat.json", {"cuts": [
                {"clip_id": "f1", "prompt": "he punches at the enemy"}]})
            plain = subprocess.run(
                [sys.executable, str(ROOT / "action_physics.py"), combat],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(plain.returncode, 0, plain.stderr[-300:])
            self.assertIn("action_physics_undeclared", plain.stdout)
            strict = subprocess.run(
                [sys.executable, str(ROOT / "action_physics.py"), combat,
                 "--strict"], capture_output=True, text=True, timeout=60)
            self.assertEqual(strict.returncode, 1, strict.stderr[-300:])
            self.assertIn('"strict": true', strict.stdout)
            over = subprocess.run(
                [sys.executable, str(ROOT / "action_physics.py"), combat,
                 "--strict", "--override",
                 "action_physics_undeclared=intentional test cut",
                 "--override", "action_missing_weight_transfer=intentional",
                 "--override", "action_missing_recoil_reaction=intentional",
                 "--override", "action_missing_transition_gap=intentional",
                 "--override", "action_missing_footwork_pivot=intentional"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(over.returncode, 0, over.stderr[-300:])

    def test_clip_gate_subcommand_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            good = self._write(td, "good.json", {"cuts": [_cut(ap=_full_ap())]})
            bad = self._write(td, "bad.json", {"cuts": [_cut(ap={})]})
            g = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "action-physics",
                 good], capture_output=True, text=True, timeout=60)
            self.assertEqual(g.returncode, 0, g.stderr[-300:])
            self.assertIn("action-physics/1", g.stdout)
            b = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "action-physics",
                 bad], capture_output=True, text=True, timeout=60)
            self.assertEqual(b.returncode, 1, b.stderr[-300:])
            self.assertIn("action_missing_footwork_pivot", b.stdout)

    def test_mcp_tool_registered_and_callable(self):
        try:
            import asyncio
            import server as mcp_server
        except Exception as exc:
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertIn("action_physics_check", names)
            self.assertEqual(len(tools), 55)
            tool = next(t for t in tools if t.name == "action_physics_check")
            self.assertIsNotNone(tool.output_schema)
            self.assertIn("strict", tool.input_schema["properties"])
            desc = tool.description
            for word in ("action_missing_weight_transfer",
                         "action_missing_recoil_reaction",
                         "action_missing_transition_gap",
                         "action_weapon_space_mismatch",
                         "action_missing_footwork_pivot",
                         "action_hand_contact_needs_end_frame",
                         "action_mechanism_state_unlocked",
                         "action-physics/1"):
                self.assertIn(word, desc)

            call = await mcp_server.mcp.call_tool(
                "action_physics_check", {"cuts": [_cut(ap=_full_ap())]})
            body = call.structured_content
            self.assertEqual(body["schema"], "action-physics/1")
            self.assertTrue(body["passed"], body.get("errors"))

            bad = await mcp_server.mcp.call_tool(
                "action_physics_check", {"cuts": [_cut(ap={})]})
            self.assertFalse(bad.structured_content["passed"])
            self.assertTrue(bad.structured_content["errors"])

            hand = await mcp_server.mcp.call_tool(
                "action_physics_check", {"cuts": [
                    {"clip_id": "h", "hand_contact": True,
                     "prompt": "grabs the door handle"}]})
            self.assertIn("action_hand_contact_needs_end_frame",
                          {w["rule"] for w in hand.structured_content["warnings"]})

        asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
