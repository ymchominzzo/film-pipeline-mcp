#!/usr/bin/env python3
"""PASS-verification of templates/reset_5shot_sequence.json (0 paid calls).

The template is the 5-shot starter plan for the Flow credit reset
(2027-01-21 23:22 KST).  This suite runs the real pre-generation gates on it
and checks the negative mutations the gates exist for, so the fixture stays
a verified starter instead of drifting into a broken example.

Run from anywhere::

    python3 tests/test_reset_5shot_template.py
    python3 -S tests/test_reset_5shot_template.py

Pure stdlib (no ffmpeg / no paid calls).  Prints ``ALL PASS (N tests)``.
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import clip_gate as G  # noqa: E402
import hangul_visemes as HV  # noqa: E402
import identity_gate as IG  # noqa: E402
import pipeline as P  # noqa: E402

SEQ_PATH = ROOT / "templates" / "reset_5shot_sequence.json"
MANIFEST_PATH = ROOT / "templates" / "reset_5shot_cast_manifest.json"
GATE_OPTIONS = {"directing_gates": True, "pregen_declaration": True}


def _load_seq() -> dict:
    return json.loads(SEQ_PATH.read_text(encoding="utf-8"))


def _rules(res: dict) -> set[str]:
    return {e.get("rule") for e in (res.get("errors") or [])}


class TestReset5ShotTemplate(unittest.TestCase):
    def setUp(self):
        self.seq = _load_seq()
        self.cuts = copy.deepcopy(self.seq["cuts"])

    # ---- fixture shape ------------------------------------------------
    def test_template_files_and_metadata(self):
        self.assertTrue(SEQ_PATH.is_file())
        self.assertTrue(MANIFEST_PATH.is_file())
        self.assertEqual(self.seq["schema"], "reset-5shot-sequence/1")
        self.assertEqual(self.seq["flow_reset_local"],
                         "2027-01-21T23:22:00+09:00")
        self.assertEqual(len(self.cuts), 5)
        self.assertEqual(self.seq["budget"]["clips"], 5)
        self.assertEqual(self.seq["budget"]["credits_total"], 50)
        self.assertEqual([c["clip_id"] for c in self.cuts],
                         ["r01", "r02", "r03", "r04", "r05"])
        man = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(man["schema"], "cast-manifest/1")
        self.assertEqual({c["cast_id"] for c in man["cast"]},
                         {"cast_1", "cast_4"})

    def test_every_cut_declares_the_five_gate5_fields(self):
        for cut in self.cuts:
            for field in G.PREGEN_DECLARATION_FIELDS:
                self.assertIn(field, cut, (cut["clip_id"], field))
        # no vague placeholders anywhere in the five declarations
        for cut in self.cuts:
            res = G.check_pregen_declaration([cut])
            self.assertTrue(res["passed"], (cut["clip_id"], res.get("errors")))

    def test_handle_overlap_chain_resets_every_two_overlaps(self):
        kinds = []
        for cut in self.cuts:
            overlap = cut.get("handle_overlap")
            enabled = overlap if isinstance(overlap, bool) else (
                overlap.get("enabled") if isinstance(overlap, dict) else None)
            kinds.append(bool(enabled))
            self.assertEqual(
                (cut["seed_source"].startswith("overlap:")), bool(enabled),
                cut["clip_id"])
        self.assertEqual(kinds, [False, True, True, False, True])
        chain = IG.check_overlap_chain_depth(self.cuts)
        self.assertTrue(chain["passed"], chain.get("errors"))
        self.assertEqual(chain["metrics"]["max_chain_depth_seen"], 2)
        self.assertEqual(chain["metrics"]["cut_depths"],
                         {"r02": 1, "r03": 2, "r05": 1})

    def test_cast_ids_are_registered(self):
        reg = IG.check_cast_id_registration(self.cuts, str(MANIFEST_PATH))
        self.assertTrue(reg["passed"], reg.get("errors"))
        self.assertEqual(reg["metrics"]["cuts_with_cast_id"], 5)
        man_only = IG.check_identity_gate(manifest=str(MANIFEST_PATH))
        self.assertTrue(man_only["passed"], man_only.get("errors"))

    def test_verify_commands_point_at_real_files(self):
        cmds = self.seq["verify_commands"]
        self.assertTrue(any("--pregen" in c for c in cmds))
        self.assertTrue(any("identity_gate.py" in c for c in cmds))
        self.assertTrue(any("test_reset_5shot_template.py" in c for c in cmds))
        self.assertTrue((ROOT / "tests" / "test_reset_5shot_template.py").is_file())
        self.assertTrue((ROOT / "clip_gate.py").is_file())
        self.assertTrue((ROOT / "identity_gate.py").is_file())

    # ---- the real gates: PASS verified --------------------------------
    def test_clip_gate_check_passes_directing_and_pregen(self):
        res = P.clip_gate_check(self.cuts, options=GATE_OPTIONS)
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["cards"], 5)
        self.assertTrue(res["sequence_directing_gates"]["passed"])
        self.assertEqual(
            res["sequence_directing_gates"]["checks"]["pregen_declaration"],
            "pass")
        for name in G.DIRECTING_GATE_CHECKS:
            self.assertEqual(
                res["sequence_directing_gates"]["checks"][name], "pass", name)
        for card in res["cards"]:
            self.assertEqual(card["checks"]["pregen_declaration"], "skipped")
            self.assertTrue(card["passed"], (card.get("clip_id"),
                                             card.get("errors")))

    def test_sequence_gate_by_path_with_pregen_option_passes(self):
        res = G.check_sequence_directing_gates(
            str(SEQ_PATH), options={"pregen_declaration": True})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertIn("pregen_declaration", res["checks"])

    def test_pregen_declaration_check_passes(self):
        res = P.pregen_declaration_check(str(SEQ_PATH))
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["field_checks"],
                         {f: "pass" for f in G.PREGEN_DECLARATION_FIELDS})

    def test_identity_gate_passes(self):
        res = IG.check_identity_gate(
            cuts=str(SEQ_PATH), manifest=str(MANIFEST_PATH))
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(
            res["metrics"]["overlap_chain"]["max_chain_depth_seen"], 2)
        self.assertEqual(
            res["metrics"]["cast_registration"]["missing_cast_id_cuts"], [])

    def test_only_non_blocking_start_frame_anchor_reminders_remain(self):
        res = P.clip_gate_check(self.cuts, options=GATE_OPTIONS)
        warn_rules = {w["rule"] for w in res.get("warnings", [])}
        self.assertEqual(warn_rules, {"clip_start_frame_anchors_unchecked"})
        self.assertTrue(res["passed"])

    # ---- singing cut r03: Hangul stays out of the visual prompt -------
    def test_singing_cut_uses_viseme_hint_and_syllable_timings(self):
        r03 = next(c for c in self.cuts if c["clip_id"] == "r03")
        self.assertEqual(r03["lip"], "ON")
        self.assertEqual(r03["lyric"], "유리 너머가 궁금해서")
        self.assertTrue(r03["syllable_timings"])
        self.assertFalse(G.HANGUL_PROMPT_RE.search(r03["prompt"]))
        hint = HV.build_viseme_prompt_hint(
            r03["lyric"], syllable_timings=r03["syllable_timings"])
        self.assertTrue(hint)
        self.assertIn(hint, r03["prompt"])
        self.assertFalse(G.HANGUL_PROMPT_RE.search(hint))
        report = HV.viseme_prompt_report(
            r03["lyric"], syllable_timings=r03["syllable_timings"])
        self.assertFalse(report["timing_mode_uniform"])

    # ---- negative mutations: the gates really block bad shots ---------
    def test_mutation_missing_or_vague_declaration_blocks(self):
        cuts = copy.deepcopy(self.cuts)
        cuts[0].pop("shot_purpose")
        cuts[1]["playback_speed_x"] = "tbd"
        cuts[2]["appearance_prop_flow"] = {"mode": "cumulative_damage"}
        cuts[3]["entity_lock"] = "none"
        cuts[4]["handle_overlap"] = False
        res = P.clip_gate_check(cuts, options=GATE_OPTIONS)
        self.assertFalse(res["passed"])
        rules = _rules(res)
        self.assertIn("clip_pregen_declaration_missing", rules)
        self.assertIn("clip_pregen_declaration_vague", rules)
        self.assertIn("clip_pregen_declaration_invalid", rules)

    def test_mutation_third_overlap_link_blocks_identity_gate(self):
        cuts = copy.deepcopy(self.cuts)
        cuts[3]["seed_source"] = "overlap:r03@f75"
        cuts[3]["handle_overlap"] = {"enabled": True, "overlap_s": 2.5,
                                     "k": 1.0}
        res = IG.check_identity_gate(cuts=cuts,
                                     manifest=str(MANIFEST_PATH))
        self.assertFalse(res["passed"])
        self.assertIn("overlap_chain_too_deep", _rules(res))

    def test_mutation_directing_gates_still_block(self):
        cuts = copy.deepcopy(self.cuts)
        cuts[0]["prompt"] += " The glow spills over the wet street."
        cuts[1]["prompt"] += " Oh Miso: she waits inside."
        cuts[2]["prompt"] += " 여전히 궁금한 너의 오늘"
        res = P.clip_gate_check(cuts, options=GATE_OPTIONS)
        self.assertFalse(res["passed"])
        rules = _rules(res)
        self.assertIn("clip_unmotivated_vfx_blocked", rules)
        self.assertIn("clip_character_name_label_risk", rules)
        self.assertIn("clip_raw_hangul_in_visual_prompt", rules)

    def test_mutation_repeated_front_bust_blocks(self):
        cuts = copy.deepcopy(self.cuts)
        cuts[0]["angle"], cuts[0]["framing"] = "front", "closeup"
        cuts[1]["angle"], cuts[1]["framing"] = "front", "closeup"
        res = P.clip_gate_check(cuts, options=GATE_OPTIONS)
        self.assertFalse(res["passed"])
        self.assertIn("clip_repeated_front_bust_angle", _rules(res))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
