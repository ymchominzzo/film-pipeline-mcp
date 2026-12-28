#!/usr/bin/env python3
"""Unit tests for #0.7 TRANSITION_KEYFRAME_SPLIT / turnaround separation.

clip_gate.py additions (opt-in, 2026-12-28):
  * mid_transition_keyframe_split — 2+ state transitions inside one clip
    (or 1 transition on a >= 5 s take) -> split into IMAGE keyframes
    A (start) -> B (mid) -> C (end), each 1.5-2.5 s, generated in parallel
    from the clean original master anchor.
  * frame_chaining_drift_risk — never re-extract a previous video's last
    frame as the next transition keyframe (drift); use clean master-anchor
    stills.
  * turnaround_in_video_prompt — the six-face turnaround (top/bottom/left/
    right/front/back) is an IMAGE anchor generation rule only, not video
    prompt text.

Run:  python3 tests/test_transition_keyframe_split.py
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

NEW_CHECKS = ("mid_transition_keyframe_split", "frame_chaining_drift_risk",
              "turnaround_in_video_prompt")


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


def _warns(res, rule):
    return [w for w in res.get("warnings", []) if w["rule"] == rule]


class TestMidTransitionSplit(unittest.TestCase):
    def test_legacy_card_without_declaration_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"]["warnings"], 0)
        for name in NEW_CHECKS:
            self.assertIn(name, res["checks"])
            self.assertEqual(res["checks"][name], "skipped")

    def test_two_state_transitions_warn_abc_split(self):
        card = _clean_card(state_transitions=["closed -> open -> closed"])
        res = G.check_clip_card(card)
        self.assertTrue(res["passed"])  # warning, not a blocker
        warns = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(warns), 1)
        w = warns[0]
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"],
                         "warning")
        self.assertEqual(w["transitions"], 2)
        self.assertEqual(w["recommended_clip_s"], [1.5, 2.5])
        self.assertEqual(w["keyframes"],
                         ["A (start)", "B (mid)", "C (end)"])
        for token in ("A (start)", "B (mid)", "C (end)", "1.5-2.5",
                      "PARALLEL", "master anchor", "re-extracting"):
            self.assertIn(token, w["detail"])
        self.assertIn("slow-motion", w["practical_note"])
        self.assertIn("1.5-2.5 s", w["fix"])

    def test_single_transition_short_clip_passes(self):
        res = G.check_clip_card(_clean_card(state_transitions=["closed->open"]))
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"], "pass")

    def test_single_transition_long_take_warns_with_tempo_note(self):
        card = _clean_card(state_transitions=["closed->open"], duration_s=6.0)
        res = G.check_clip_card(card)
        warns = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(warns), 1)
        self.assertIn("long take", warns[0]["detail"])
        self.assertIn("5-10 s", warns[0]["detail"])
        self.assertEqual(warns[0]["long_take_s"], 6.0)

    def test_arrow_chain_string_and_list_of_events(self):
        arrow = G.check_clip_card(
            _clean_card(state_transitions="closed -> open -> closed"))
        self.assertEqual(_warns(arrow, "mid_transition_keyframe_split")[0]
                         ["transitions"], 2)
        events = G.check_clip_card(_clean_card(state_transitions=[
            "closed -> open", "open -> closed"]))
        self.assertEqual(_warns(events, "mid_transition_keyframe_split")[0]
                         ["transitions"], 2)

    def test_action_physics_mechanism_state_sequence(self):
        card = _clean_card(action_physics={
            "mechanism_state": {"state_sequence": ["open", "closed", "open"]}})
        res = G.check_clip_card(card)
        warns = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["transitions"], 2)

    def test_hand_sequence_and_switch_flag_count(self):
        seq = G.check_clip_card(
            _clean_card(hand_sequence=["right", "left", "right"]))
        self.assertIn("mid_transition_keyframe_split",
                      _rules(seq, "warnings"))
        flag = G.check_clip_card(_clean_card(handedness_switch=True))
        w = _warns(flag, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["transitions"], 2)

    def test_rotation_events_return_counts_two_plain_counts_one(self):
        back = G.check_clip_card(_clean_card(rotation_events=[
            {"angle_deg": 90, "returns": True}]))
        w = _warns(back, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["transitions"], 2)
        plain = G.check_clip_card(_clean_card(rotation_events=[
            {"angle_deg": 90, "returns": False}]))
        self.assertEqual(_warns(plain, "mid_transition_keyframe_split"), [])

    def test_proper_abc_split_passes(self):
        card = _clean_card(
            state_transitions=["closed -> open -> closed"],
            keyframe_split=["A", "B", "C"],
            keyframe_source="master_anchor:anchors/lead_v5.png",
            keyframe_durations_s=[1.5, 2.0, 2.5])
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"], "pass")
        self.assertEqual(res["checks"]["frame_chaining_drift_risk"], "pass")

    def test_split_with_per_keyframe_dicts_passes(self):
        card = _clean_card(
            state_transitions=["closed->open->closed"],
            transition_keyframes=[
                {"id": "A", "duration_s": 1.5,
                 "source": "master_anchor:anchors/lead_v5.png"},
                {"id": "B", "duration_s": 2.0,
                 "source": "master_anchor:anchors/lead_v5.png"},
                {"id": "C", "duration_s": 2.0,
                 "source": "master_anchor:anchors/lead_v5.png"},
            ])
        res = G.check_clip_card(card)
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_split_two_keyframes_warns(self):
        card = _clean_card(
            state_transitions=["closed -> open -> closed"],
            keyframe_split=["A", "B"],
            keyframe_source="master_anchor:anchors/lead_v5.png")
        res = G.check_clip_card(card)
        w = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertIn("only 2 keyframe", w[0]["detail"])
        self.assertIn("needs 3", w[0]["detail"])

    def test_split_durations_outside_range_warn(self):
        card = _clean_card(
            state_transitions=["closed -> open -> closed"],
            keyframe_split=["A", "B", "C"],
            keyframe_source="master_anchor:anchors/lead_v5.png",
            keyframe_durations_s=[3.0, 1.0, 2.0])
        res = G.check_clip_card(card)
        w = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertIn("outside 1.5-2.5 s", w[0]["detail"])
        self.assertIn("3s", w[0]["detail"])

    def test_option_text_detection_multi_transitions(self):
        card = _clean_card(
            prompt="the door opens, then closes, then opens again as he "
                   "steps out")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        w = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertGreaterEqual(w[0]["transitions"], 2)
        self.assertTrue(w[0]["transition_evidence"])

    def test_option_alias_works(self):
        card = _clean_card(prompt="door closed -> open -> closed, she shuts it")
        for key in ("mid_transition_split", "keyframe_split_gate",
                    "transition_keyframe_split"):
            res = G.check_clip_card(card, options={key: True})
            self.assertIn("mid_transition_keyframe_split",
                          _rules(res, "warnings"), key)

    def test_option_text_single_event_passes(self):
        card = _clean_card(prompt="the door opens slowly, her hand on the frame")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"], "pass")

    def test_option_text_hand_swap_warns(self):
        card = _clean_card(
            prompt="she switches the blade to her left hand mid-step")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        w = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["transitions"], 2)

    def test_option_text_korean_hand_alt_warns(self):
        card = _clean_card(prompt="문을 열고 오른손에서 왼손으로 손을 바꿔 잡는다")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        self.assertIn("mid_transition_keyframe_split", _rules(res, "warnings"))

    def test_option_text_rotation_return_warns(self):
        card = _clean_card(
            prompt="she rotates 90 degrees, then returns to her start")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        w = _warns(res, "mid_transition_keyframe_split")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["transitions"], 2)

    def test_option_text_clean_prompt_passes(self):
        card = _clean_card(prompt="the camera slowly pushes in")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"], "pass")

    def test_override_and_severity(self):
        card = _clean_card(state_transitions=["closed->open->closed"],
                           overrides={"mid_transition_keyframe_split":
                                      "deliberate one-cut turn"})
        res = G.check_clip_card(card)
        self.assertIn("mid_transition_keyframe_split",
                      [o["rule"] for o in res["overrides"]])
        self.assertNotIn("mid_transition_keyframe_split",
                         _rules(res, "warnings"))
        err = G.check_clip_card(
            _clean_card(state_transitions=["closed->open->closed"]),
            options={"severity": {"mid_transition_keyframe_split": "error"}})
        self.assertFalse(err["passed"])
        self.assertIn("mid_transition_keyframe_split", _rules(err, "errors"))
        strict = G.check_clip_card(
            _clean_card(state_transitions=["closed->open->closed"]),
            options={"strict": True})
        self.assertFalse(strict["passed"])


class TestFrameChainingDriftRisk(unittest.TestCase):
    def _card(self, **kw):
        base = {"state_transitions": ["closed -> open -> closed"]}
        base.update(kw)
        return _clean_card(**base)

    def test_keyframe_source_prev_end_frame_warns(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          keyframe_source="prev_end_frame:c06")
        res = G.check_clip_card(card)
        w = _warns(res, "frame_chaining_drift_risk")
        self.assertEqual(len(w), 1)
        self.assertEqual(res["checks"]["frame_chaining_drift_risk"], "warning")
        self.assertIn("prev_end_frame", w[0]["detail"])
        self.assertIn("forbidden", w[0]["detail"])
        self.assertIn("drift", w[0]["detail"])
        self.assertIn("PARALLEL", w[0]["fix"])
        self.assertIn("master anchor", w[0]["fix"])

    def test_frame_chaining_flag_warns(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          keyframe_source="master_anchor:anchors/lead_v5.png",
                          frame_chaining=True)
        res = G.check_clip_card(card)
        w = _warns(res, "frame_chaining_drift_risk")
        self.assertEqual(len(w), 1)
        self.assertIn("frame_chaining", w[0]["detail"])

    def test_start_ref_prev_end_for_transition_warns(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          keyframe_source="master_anchor:anchors/lead_v5.png",
                          start_frame_ref={"clip_id": "c06", "frame": "end"})
        res = G.check_clip_card(card)
        w = _warns(res, "frame_chaining_drift_risk")
        self.assertEqual(len(w), 1)
        self.assertIn("start/seed reference", w[0]["detail"])

    def test_clean_master_anchor_source_passes(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          keyframe_source="master_anchor:anchors/lead_v5.png")
        res = G.check_clip_card(card)
        self.assertEqual(_warns(res, "frame_chaining_drift_risk"), [])
        self.assertEqual(res["checks"]["frame_chaining_drift_risk"], "pass")

    def test_per_keyframe_anchor_source_passes(self):
        card = self._card(transition_keyframes=[
            {"id": "A", "duration_s": 1.5, "source": "anchor:lead_v5.png"},
            {"id": "B", "duration_s": 2.0, "source": "anchor:lead_v5.png"},
            {"id": "C", "duration_s": 2.0, "source": "anchor:lead_v5.png"},
        ])
        res = G.check_clip_card(card)
        self.assertEqual(_warns(res, "frame_chaining_drift_risk"), [])

    def test_seed_source_anchor_counts_as_clean(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          seed_source="anchor:anchors/lead_v5.png")
        res = G.check_clip_card(card)
        self.assertEqual(_warns(res, "frame_chaining_drift_risk"), [])

    def test_missing_anchor_source_reminder_warns(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0])
        res = G.check_clip_card(card)
        w = _warns(res, "frame_chaining_drift_risk")
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].get("missing_master_anchor"))
        self.assertIn("master-anchor", w[0]["detail"])
        self.assertIn("keyframe_source", w[0]["detail"])

    def test_option_text_frame_chaining_warns(self):
        card = _clean_card(
            prompt="the door opens then closes; use the last frame of the "
                   "previous clip as the start image")
        res = G.check_clip_card(card, options={"mid_transition_split": True})
        self.assertIn("frame_chaining_drift_risk", _rules(res, "warnings"))

    def test_single_transition_short_clip_no_drift_warning(self):
        res = G.check_clip_card(_clean_card(state_transitions=["closed->open"]))
        self.assertEqual(res["checks"]["frame_chaining_drift_risk"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_no_transition_context_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["frame_chaining_drift_risk"], "skipped")

    def test_override_records_override(self):
        card = self._card(keyframe_split=["A", "B", "C"],
                          keyframe_durations_s=[1.5, 2.0, 2.0],
                          keyframe_source="prev_end_frame:c06",
                          overrides={"frame_chaining_drift_risk":
                                     "reference test only"})
        res = G.check_clip_card(card)
        self.assertIn("frame_chaining_drift_risk",
                      [o["rule"] for o in res["overrides"]])
        self.assertNotIn("frame_chaining_drift_risk", _rules(res, "warnings"))


class TestTurnaroundSeparation(unittest.TestCase):
    def test_not_opted_in_is_skipped_legacy_unchanged(self):
        card = _clean_card(
            prompt="turnaround sheet: front, back, left, right, top and "
                   "bottom views")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["turnaround_in_video_prompt"],
                         "skipped")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_declared_turnaround_clean_video_prompt_passes(self):
        card = _clean_card(
            turnaround_sheet="anchors/lead_six_view.png",
            prompt="she turns toward the camera, coat trailing; slow push-in")
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["turnaround_in_video_prompt"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_turnaround_listed_in_video_prompt_warns(self):
        card = _clean_card(
            turnaround_sheet="anchors/lead_six_view.png",
            prompt="six-face turnaround: front, back, left, right, top and "
                   "bottom views; she turns to camera")
        res = G.check_clip_card(card)
        w = _warns(res, "turnaround_in_video_prompt")
        self.assertEqual(len(w), 1)
        self.assertEqual(res["checks"]["turnaround_in_video_prompt"],
                         "warning")
        self.assertIn("IMAGE anchor", w[0]["detail"])
        self.assertIn("2D pixel-probability", w[0]["detail"])
        self.assertIn("front", w[0]["views_found"])
        self.assertTrue(w[0]["turnaround_declared"])
        self.assertIn("image model", w[0]["fix"])

    def test_option_scans_korean_text(self):
        card = _clean_card(prompt="6면 턴어라운드: 정면·후면·좌·우·위·아래 순서로 보여준다")
        res = G.check_clip_card(card, options={"turnaround_separation": True})
        w = _warns(res, "turnaround_in_video_prompt")
        self.assertEqual(len(w), 1)
        self.assertFalse(w[0]["turnaround_declared"])
        self.assertIn("6면", w[0]["matched"])

    def test_four_of_six_view_groups_threshold(self):
        three = G.check_clip_card(
            _clean_card(prompt="front and back views with left side visible"),
            options={"turnaround_anchor_only": True})
        self.assertNotIn("turnaround_in_video_prompt",
                         _rules(three, "warnings"))
        four = G.check_clip_card(
            _clean_card(prompt="front, back, left and right views of the coat"),
            options={"turnaround_anchor_only": True})
        self.assertIn("turnaround_in_video_prompt", _rules(four, "warnings"))

    def test_anchor_prompt_turnaround_is_allowed(self):
        card = _clean_card(
            prompt="she turns toward the camera, coat trailing",
            anchor_prompt="6-face turnaround sheet: front, back, left, right, "
                          "top, bottom",
            turnaround_separation=True)
        res = G.check_clip_card(card, options={"turnaround_separation": True})
        self.assertEqual(res["checks"]["turnaround_in_video_prompt"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_card_level_option_flag_and_alias(self):
        card = _clean_card(prompt="turnaround; front back left right",
                           turnaround_separation=True)
        res = G.check_clip_card(card)
        self.assertIn("turnaround_in_video_prompt", _rules(res, "warnings"))
        alias = G.check_clip_card(
            _clean_card(prompt="turnaround; front back left right"),
            options={"six_face_separation": True})
        self.assertIn("turnaround_in_video_prompt", _rules(alias, "warnings"))

    def test_override(self):
        card = _clean_card(
            prompt="turnaround; front back left right", turnaround=True,
            overrides={"turnaround_in_video_prompt": "reference sheet cut"})
        res = G.check_clip_card(card)
        self.assertIn("turnaround_in_video_prompt",
                      [o["rule"] for o in res["overrides"]])
        self.assertEqual(res["counts"]["warnings"], 0)


class TestWiringCompatibility(unittest.TestCase):
    def test_check_clip_cards_option_scopes_per_card(self):
        cards = [
            _clean_card(clip_id="c1",
                        prompt="the door closes, then opens, then closes"),
            _clean_card(clip_id="c2"),
        ]
        legacy = G.check_clip_cards(cards)
        self.assertTrue(legacy["passed"])
        self.assertEqual(legacy["counts"]["warnings"], 0)
        res = G.check_clip_cards(cards,
                                 options={"mid_transition_split": True})
        hits = [w for w in res["warnings"]
                if w["rule"] == "mid_transition_keyframe_split"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].get("clip_id"), "c1")

    def test_directing_gates_do_not_enable_new_checks(self):
        card = _clean_card(
            prompt="turnaround sheet: front, back, left, right, top, bottom; "
                   "she speaks the line",
            shot_purpose="she says the line as the camera pushes in",
            camera_intent="slow push-in on her face",
            angle="three_quarter_left", framing="medium",
            no_vfx=True)
        res = G.check_clip_card(card, options={"directing_gates": True})
        self.assertEqual(res["checks"]["turnaround_in_video_prompt"],
                         "skipped")
        self.assertEqual(res["checks"]["mid_transition_keyframe_split"],
                         "skipped")

    def test_checks_keys_match_names_constant(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
            self.assertIn(name, G.RULES)

    def test_cli_card_flags(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "card.json"
            p.write_text(json.dumps(
                _clean_card(prompt="the door closes, then opens, then closes")),
                encoding="utf-8")
            plain = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(p)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(plain.returncode, 0, plain.stderr[-300:])
            body = json.loads(plain.stdout)
            self.assertEqual(body["checks"]["mid_transition_keyframe_split"],
                             "skipped")
            mt = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(p),
                 "--mid-transition"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(mt.returncode, 0, mt.stderr[-300:])
            body2 = json.loads(mt.stdout)
            self.assertEqual(body2["checks"]["mid_transition_keyframe_split"],
                             "warning")

            p2 = Path(td) / "card2.json"
            p2.write_text(json.dumps(
                _clean_card(prompt="6면 턴어라운드: 정면 후면 좌 우 위 아래")),
                encoding="utf-8")
            tr = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card", str(p2),
                 "--turnaround"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(tr.returncode, 0, tr.stderr[-300:])
            self.assertEqual(
                json.loads(tr.stdout)["checks"]["turnaround_in_video_prompt"],
                "warning")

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
            for word in NEW_CHECKS + ("A (start) -> B (mid) -> C (end)",
                                      "mid_transition_split",
                                      "turnaround_separation"):
                self.assertIn(word, desc)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": _clean_card(
                    state_transitions=["closed->open->closed"]),
                 "options": {"mid_transition_split": True}})
            body = call.structured_content
            self.assertEqual(body["schema"], "clip-gate/1")
            self.assertIn("mid_transition_keyframe_split",
                          {w["rule"] for w in body.get("warnings", [])})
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
