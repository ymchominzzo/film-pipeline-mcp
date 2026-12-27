#!/usr/bin/env python3
"""Unit + integration tests for Gate 5 — strict pre-generation declaration.

Covers clip_gate.check_pregen_declaration / _check_pregen_declaration, the
``options={'pregen_declaration': True}`` wiring of check_clip_card /
check_sequence_directing_gates / check_clip_cards, the pipeline wrappers
(clip_gate_check with a plan dict/path, pregen_declaration_check) and the
CLI.  Pure stdlib, 0 paid calls.

Run from anywhere::

    python3 tests/test_pregen_declaration.py
    python3 -S tests/test_pregen_declaration.py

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

import clip_gate as G  # noqa: E402
import pipeline as P  # noqa: E402


def _good_cut(cid: str = "c01", **extra) -> dict:
    """A cut that satisfies every Gate 5 field (anchor seed, no handle)."""
    cut = {
        "clip_id": cid,
        "prompt": "she turns toward the rain-streaked window mid-motion",
        "angle": "three_quarter_left",
        "framing": "medium",
        "motion_intent": "slow push-in + head turn",
        "camera_intent": "slow push-in that ends on the rain-streaked window",
        "shot_purpose": "establish the hero's hesitation before the chorus",
        "entity_lock": "anchor:anchors/lead_v5.png",
        "appearance_prop_flow": {
            "mode": "cumulative_damage",
            "changes": ["rain sheen on hair strands and blazer shoulders"],
        },
        "playback_speed_x": 1.25,
        "handle_overlap": False,
        "seed_source": "anchor:anchors/lead_v5.png",
    }
    cut.update(extra)
    return cut


def _overlap_cut(cid: str = "c02", prev: str = "c01", **extra) -> dict:
    cut = _good_cut(
        cid,
        prev_clip_id=prev,
        seed_source="overlap:%s@f75" % prev,
        entity_lock="prev_end_frame:%s" % prev,
        handle_overlap={
            "enabled": True, "overlap_s": 2.5, "in_s": 2.5, "k": 1.0,
            "match_mode": "hard_cut_at_match", "seed_from": prev,
        },
    )
    cut.update(extra)
    return cut


def _errors(res: dict) -> list[dict]:
    return res.get("errors") or []


def _fields(res: dict) -> list[str]:
    return [e.get("field") for e in _errors(res)]


def _rules(res: dict) -> list[str]:
    return [e.get("rule") for e in _errors(res)]


class TestPregenDeclarationMissing(unittest.TestCase):
    def test_empty_card_reports_all_five_fields_with_fix(self):
        res = G.check_pregen_declaration([{"clip_id": "c01", "prompt": "x"}])
        self.assertEqual(res["schema"], "clip-gate/1")
        self.assertEqual(res["mode"], "pregen_declaration")
        self.assertFalse(res["passed"])
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(res["counts"]["errors"], 5)
        self.assertEqual(set(_fields(res)), set(G.PREGEN_DECLARATION_FIELDS))
        self.assertTrue(all(e["rule"] == "clip_pregen_declaration_missing"
                            for e in _errors(res)))
        for e in _errors(res):
            self.assertTrue(e.get("fix"), e)
            self.assertIn(e["field"], e["detail"])
            json.dumps(e)
        self.assertEqual(res["checks"], {"pregen_declaration": "error"})

    def test_blank_values_are_missing(self):
        cut = {
            "clip_id": "c01",
            "shot_purpose": "   ",
            "entity_lock": "",
            "appearance_prop_flow": {},
            "playback_speed_x": None,
            "handle_overlap": None,
        }
        res = G.check_pregen_declaration([cut])
        self.assertEqual(res["counts"]["errors"], 5)
        self.assertTrue(all(e["rule"] == "clip_pregen_declaration_missing"
                            for e in _errors(res)))

    def test_good_cut_passes(self):
        res = G.check_pregen_declaration([_good_cut()])
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"], {"cuts": 1, "errors": 0,
                                         "warnings": 0, "overrides": 0})
        self.assertEqual(res["field_checks"],
                         {f: "pass" for f in G.PREGEN_DECLARATION_FIELDS})


class TestPregenDeclarationVague(unittest.TestCase):
    def test_placeholder_values_are_rejected_per_field(self):
        for field, vague in (
            ("shot_purpose", "tbd"),
            ("shot_purpose", "n/a"),
            ("shot_purpose", "미정"),
            ("shot_purpose", "x"),
            ("entity_lock", "none"),
            ("entity_lock", "없음"),
            ("entity_lock", "any"),
            ("entity_lock", "??"),
            ("appearance_prop_flow", "tbd"),
            ("appearance_prop_flow", "아무거나"),
            ("playback_speed_x", "tbd"),
            ("playback_speed_x", "미정"),
            ("handle_overlap", "auto"),
            ("handle_overlap", "n/a"),
        ):
            cut = _good_cut(**{field: vague})
            res = G.check_pregen_declaration([cut])
            self.assertFalse(res["passed"], (field, vague))
            errs = [e for e in _errors(res) if e["field"] == field]
            self.assertTrue(errs, (field, vague, _errors(res)))
            self.assertEqual(errs[0]["rule"],
                             "clip_pregen_declaration_vague", (field, vague))
            self.assertTrue(errs[0].get("fix"))
            self.assertEqual(res["field_checks"][field], "error")

    def test_shot_purpose_must_be_a_two_word_sentence(self):
        for bad in ("도입", "rainy street", "ok", "none"):
            res = G.check_pregen_declaration([_good_cut(shot_purpose=bad)])
            self.assertFalse(res["passed"], bad)
            self.assertEqual(_fields(res), ["shot_purpose"], bad)
        for good in ("establish the rainy street before the confrontation",
                     "비 오는 모퉁이를 넓게 잡아 주인공의 망설임을 세운다"):
            res = G.check_pregen_declaration([_good_cut(shot_purpose=good)])
            self.assertTrue(res["passed"], (good, res.get("errors")))

    def test_entity_lock_bare_boolean_and_placeholder_object_are_vague(self):
        res = G.check_pregen_declaration([_good_cut(
            entity_lock=True)])
        self.assertIn("clip_pregen_declaration_vague", _rules(res))
        res2 = G.check_pregen_declaration([_good_cut(
            entity_lock={"anchor": "tbd", "entities": []})])
        self.assertIn("clip_pregen_declaration_vague", _rules(res2))
        res3 = G.check_pregen_declaration([_good_cut(entity_lock="??")])
        self.assertIn("clip_pregen_declaration_vague", _rules(res3))

    def test_entity_lock_accepts_string_list_and_object(self):
        for ok in ("prev_end_frame:c01",
                   "anchor:anchors/lead_v5.png",
                   ["anchor:lead_v5.png", "prev_end_frame:c01"],
                   {"anchor": "prev_end_frame:c01", "entities": ["cast_1"],
                    "world_anchor": "rainy_street_corner_v5"},
                   {"anchor": "anchor:lead_v5.png", "x": 1.2, "y": 0.0}):
            res = G.check_pregen_declaration([_good_cut(entity_lock=ok)])
            self.assertTrue(res["passed"], (ok, res.get("errors")))

    def test_entity_lock_object_without_anchor_is_vague(self):
        res = G.check_pregen_declaration([_good_cut(entity_lock={"foo": "tbd"})])
        self.assertIn("clip_pregen_declaration_vague", _rules(res))

    def test_handle_overlap_unknown_word_is_vague_or_invalid(self):
        vague = G.check_pregen_declaration([_good_cut(handle_overlap="whatever")])
        self.assertIn("clip_pregen_declaration_vague", _rules(vague))
        invalid = G.check_pregen_declaration([_good_cut(
            handle_overlap="maybe-later?")])
        self.assertIn("clip_pregen_declaration_invalid", _rules(invalid))


class TestPregenDeclarationInvalid(unittest.TestCase):
    def _one(self, **kw) -> dict:
        return G.check_pregen_declaration([_good_cut(**kw)])

    # ---- appearance_prop_flow ----------------------------------------
    def test_appearance_modes(self):
        ok = {"mode": "intentional_transform",
              "changes": ["cast_1 awakens: eyes shift to amber"]}
        self.assertTrue(self._one(appearance_prop_flow=ok)["passed"])
        unchanged = self._one(appearance_prop_flow={"mode": "unchanged"})
        self.assertTrue(unchanged["passed"], unchanged.get("errors"))
        self.assertTrue(self._one(appearance_prop_flow="unchanged")["passed"])
        no_changes = self._one(appearance_prop_flow={"mode": "cumulative_damage"})
        self.assertIn("clip_pregen_declaration_invalid", _rules(no_changes))
        self.assertIn("changes", _errors(no_changes)[0]["detail"])
        string_mode = self._one(appearance_prop_flow="cumulative_damage")
        self.assertIn("clip_pregen_declaration_invalid", _rules(string_mode))
        unknown = self._one(appearance_prop_flow={"mode": "morph"})
        self.assertIn("clip_pregen_declaration_invalid", _rules(unknown))
        wrong_type = self._one(appearance_prop_flow=123)
        self.assertIn("clip_pregen_declaration_invalid", _rules(wrong_type))

    def test_appearance_detail_list_must_be_meaningful(self):
        res = self._one(appearance_prop_flow={
            "mode": "cumulative_damage", "changes": ["tbd"]})
        self.assertIn("clip_pregen_declaration_invalid", _rules(res))
        ok = self._one(appearance_prop_flow={
            "mode": "cumulative_damage", "changes": ["wet blazer shoulders"]})
        self.assertTrue(ok["passed"], ok.get("errors"))

    # ---- playback_speed_x --------------------------------------------
    def test_playback_speed_range(self):
        for ok in (1.0, 1.25, 1.3, 1.35, "1.25", "1.25x", "1.30×"):
            res = self._one(playback_speed_x=ok)
            self.assertTrue(res["passed"], (ok, res.get("errors")))
        slow = self._one(playback_speed_x=0.8)
        self.assertIn("clip_pregen_declaration_invalid", _rules(slow))
        self.assertTrue(self._one(
            playback_speed_x=0.5, intentional_slowmo=True)["passed"])
        fast = self._one(playback_speed_x=1.6)
        self.assertIn("clip_pregen_declaration_invalid", _rules(fast))
        self.assertTrue(self._one(
            playback_speed_x=1.6, intentional_fast_forward=True)["passed"])
        self.assertTrue(self._one(
            playback_speed_x=1.6, speed_ramp_effect=True)["passed"])
        nonnum = self._one(playback_speed_x="fast")
        self.assertIn("clip_pregen_declaration_invalid", _rules(nonnum))
        boolean = self._one(playback_speed_x=True)
        self.assertIn("clip_pregen_declaration_invalid", _rules(boolean))
        negative = self._one(playback_speed_x=-1.0)
        self.assertIn("clip_pregen_declaration_invalid", _rules(negative))

    # ---- handle_overlap ----------------------------------------------
    def test_handle_overlap_false_with_anchor_seed_passes(self):
        res = self._one(handle_overlap=False)
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertTrue(self._one(handle_overlap="anchor")["passed"])

    def test_handle_overlap_true_with_overlap_seed_passes(self):
        res = G.check_pregen_declaration([_overlap_cut()])
        self.assertTrue(res["passed"], res.get("errors"))
        # short string form and bare boolean share the default 2.5s / k=1.0
        res2 = G.check_pregen_declaration([_overlap_cut(handle_overlap=True)])
        self.assertTrue(res2["passed"], res2.get("errors"))
        res3 = G.check_pregen_declaration([_overlap_cut(handle_overlap="overlap")])
        self.assertTrue(res3["passed"], res3.get("errors"))

    def test_handle_overlap_must_agree_with_seed(self):
        enabled_anchor = self._one(handle_overlap={
            "enabled": True, "overlap_s": 2.5, "k": 1.0})
        self.assertIn("clip_pregen_declaration_invalid", _rules(enabled_anchor))
        self.assertEqual(_errors(enabled_anchor)[0]["seed_kind"], "anchor")
        disabled_overlap = G.check_pregen_declaration([_overlap_cut(
            handle_overlap=False)])
        self.assertIn("clip_pregen_declaration_invalid",
                      _rules(disabled_overlap))
        self.assertEqual(_errors(disabled_overlap)[0]["seed_kind"], "overlap")

    def test_handle_overlap_parameter_contract(self):
        bad_small = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "overlap_s": 1.2, "k": 1.0})])
        self.assertIn("2.0–3.0s", _errors(bad_small)[0]["detail"])
        bad_big = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "overlap_s": 3.5, "k": 1.0})])
        self.assertIn("2.0–3.0s", _errors(bad_big)[0]["detail"])
        bad_in_s = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "in_s": 0.5, "k": 1.0})])
        self.assertIn("clip_pregen_declaration_invalid", _rules(bad_in_s))
        bad_k = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "overlap_s": 2.5, "k": 1.02})])
        self.assertIn("1.000", _errors(bad_k)[0]["detail"])
        bad_mode = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "match_mode": "magic"})])
        self.assertIn("hard_cut_at_match", _errors(bad_mode)[0]["detail"])
        ok_fallback = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "overlap_s": 2.0, "in_s": 2.0,
                            "k": 1.0,
                            "match_mode": "angle_cut_or_whip_fallback",
                            "seed_from": "c01"})])
        self.assertTrue(ok_fallback["passed"], ok_fallback.get("errors"))

    def test_handle_overlap_object_without_flag_is_vague(self):
        res = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"overlap_s": 2.5})])
        # overlap_s alone implies enabled -> passes
        self.assertTrue(res["passed"], res.get("errors"))
        res2 = self._one(handle_overlap={"seed_from": "c00"})
        self.assertIn("clip_pregen_declaration_vague", _rules(res2))

    def test_handle_overlap_seed_from_placeholder_is_vague(self):
        res = G.check_pregen_declaration([_overlap_cut(
            handle_overlap={"enabled": True, "seed_from": "tbd"})])
        self.assertIn("clip_pregen_declaration_vague", _rules(res))


class TestPregenDeclarationWiring(unittest.TestCase):
    def test_clip_card_option_skipped_by_default_and_enforced_when_on(self):
        cut = _good_cut()
        cut.pop("shot_purpose")
        legacy = G.check_clip_card(cut, options={"directing_gates": True})
        self.assertEqual(legacy["checks"]["pregen_declaration"], "skipped")
        res = G.check_clip_card(cut, options={
            "directing_gates": True, "pregen_declaration": True})
        self.assertFalse(res["passed"])
        self.assertEqual(res["checks"]["pregen_declaration"], "error")
        self.assertIn("clip_pregen_declaration_missing", _rules(res))

    def test_sequence_directing_gate_merges_gate5_only_with_option(self):
        cuts = [_good_cut("c01"), _good_cut("c02", shot_purpose="tbd")]
        plain = G.check_sequence_directing_gates(cuts)
        self.assertNotIn("pregen_declaration", plain["checks"])
        res = G.check_sequence_directing_gates(
            cuts, options={"pregen_declaration": True})
        self.assertFalse(res["passed"])
        self.assertIn("pregen_declaration", res["checks"])
        self.assertEqual(res["checks"]["pregen_declaration"], "error")
        self.assertEqual(set(res["checks"]),
                         set(G.DIRECTING_GATE_CHECKS) | {"pregen_declaration"})
        self.assertEqual([e["clip_id"] for e in _errors(res)
                          if e["field"] == "shot_purpose"], ["c02"])

    def test_check_clip_cards_no_duplicate_when_both_options_on(self):
        cuts = [_good_cut("c01"), _good_cut("c02")]
        cuts[1].pop("playback_speed_x")
        res = G.check_clip_cards(
            cuts, options={"directing_gates": True,
                           "pregen_declaration": True})
        self.assertFalse(res["passed"])
        miss = [e for e in res.get("errors", [])
                if e["rule"] == "clip_pregen_declaration_missing"]
        self.assertEqual(len(miss), 1, miss)
        self.assertEqual(miss[0]["clip_id"], "c02")
        # per-card results skip gate 5 when the sequence gate owns it
        self.assertEqual(res["cards"][0]["checks"]["pregen_declaration"],
                         "skipped")

    def test_check_clip_cards_pregen_only_without_directing_gates(self):
        cuts = [_good_cut("c01"), _good_cut("c02")]
        cuts[0].pop("shot_purpose")
        res = G.check_clip_cards(cuts, options={"pregen_declaration": True})
        self.assertFalse(res["passed"])
        self.assertEqual(res["cards"][0]["checks"]["pregen_declaration"],
                         "error")

    def test_override_respected(self):
        cut = _good_cut()
        cut.pop("shot_purpose")
        res = G.check_pregen_declaration(
            [cut], options={"overrides": {
                "clip_pregen_declaration_missing": "instrument-only cut"}})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["overrides"], 1)

    def test_check_can_be_turned_off(self):
        res = G.check_pregen_declaration(
            [{"clip_id": "c01"}], options={"checks": {"pregen_declaration": "off"}})
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["pregen_declaration"], "off")

    def test_plan_dict_and_path_inputs(self):
        plan = {"cuts": [_good_cut("c01"), _overlap_cut("c02")]}
        self.assertTrue(G.check_pregen_declaration(plan)["passed"])
        self.assertTrue(P.pregen_declaration_check(plan)["passed"])
        res = P.clip_gate_check(plan, options={"pregen_declaration": True})
        self.assertTrue(res["passed"], res.get("errors"))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.json"
            p.write_text(json.dumps(plan), encoding="utf-8")
            self.assertTrue(P.pregen_declaration_check(str(p))["passed"])
            self.assertTrue(P.clip_gate_check(
                str(p), options={"pregen_declaration": True})["passed"])

    def test_pipeline_pregen_requires_input(self):
        with self.assertRaises(ValueError):
            P.pregen_declaration_check(None)

    def test_cli_pregen_and_sequence_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps([{"clip_id": "c01", "prompt": "x"}]),
                           encoding="utf-8")
            good = Path(td) / "good.json"
            good.write_text(json.dumps({"cuts": [_good_cut("c01")]}),
                            encoding="utf-8")
            proc_bad = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "pregen",
                 str(bad)], capture_output=True, text=True, timeout=60)
            self.assertEqual(proc_bad.returncode, 1, proc_bad.stderr[-300:])
            self.assertIn("clip_pregen_declaration_missing", proc_bad.stdout)
            proc_good = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "pregen",
                 str(good)], capture_output=True, text=True, timeout=60)
            self.assertEqual(proc_good.returncode, 0, proc_good.stderr[-300:])
            self.assertIn("pregen_declaration", proc_good.stdout)
            proc_seq = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "sequence",
                 str(good), "--pregen"], capture_output=True, text=True,
                timeout=60)
            self.assertEqual(proc_seq.returncode, 0, proc_seq.stderr[-300:])
            self.assertIn("pregen_declaration", proc_seq.stdout)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
