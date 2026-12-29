#!/usr/bin/env python3
"""Unit tests for the 2026-12-29 opt-in warnings from the 3rd film postmortem.

[가설/힌트] 2026-12-29 3편(손오공 vs 메두사, 시댄스 실사풍 74초) 실전 메모
기반 힌트; A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님.

clip_gate.py additions (both opt-in, warning only, 0 new MCP tools -> 55 stay):
  * stitch_frame_stability / clip_stitch_frame_airborne — a mid-action seam
    (motion_cut / match_on_motion / mid_action_cut declared on the card) whose
    stitch frame is marked airborne / takeoff / jump_start / feet_off_ground
    (or Korean 공중/도약/점프) warns: "발이 땅에 붙은 0.25초 앞 칸 등 안정된
    진행 프레임으로 이동 권장".  Grounded/planted frames, hard cuts and
    undeclared cards stay pass/skipped.
  * previz_proxies / clip_previz_fluid_shape_proxy — a previz / doll blocking
    proxy entry declaring a fluid or particle (water droplets, fire, smoke,
    fog, dust, sparks ...) as a simple-shape proxy (white ball, sphere ...)
    warns: "단순 도형 프록시를 참조 영상에 넣으면 '실제 물보라'를 글로 써도
    구슬/도형으로 렌더될 수 있음 — 유체·입자는 프리비즈에서 제거 권장".
    Entries marked removed / disabled / proxy none are ignored.

Run:  python3 tests/test_stitch_previz_optin.py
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

NEW_CHECKS = ("stitch_frame_stability", "previz_proxies")
STITCH_RULE = "clip_stitch_frame_airborne"
PREVIZ_RULE = "clip_previz_fluid_shape_proxy"
STITCH_PHRASE = "발이 땅에 붙은 0.25초 앞 칸 등 안정된 진행 프레임으로 이동 권장"
PREVIZ_PHRASE = ("단순 도형 프록시를 참조 영상에 넣으면 '실제 물보라'를 글로 "
                 "써도 구슬/도형으로 렌더될 수 있음 — 유체·입자는 프리비즈에서 "
                 "제거 권장")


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
# 1. stitch_frame_stability — mid-action seam on an airborne frame
# ---------------------------------------------------------------------

class TestStitchFrameStability(unittest.TestCase):
    def test_legacy_card_without_declaration_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_motion_cut_dict_match_on_motion_airborne_warns(self):
        res = G.check_clip_card(_clean_card(
            motion_cut={"mode": "match_on_motion", "state": "airborne"}))
        self.assertTrue(res["passed"])  # warning, not an error
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["warnings"], 1)
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        warns = _warns(res, STITCH_RULE)
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["severity"], "warning")
        self.assertIn(STITCH_PHRASE, warns[0]["detail"])
        self.assertIn(STITCH_PHRASE, warns[0]["fix"])
        self.assertEqual(warns[0]["recommended_shift_s"], 0.25)
        self.assertEqual(warns[0]["seam_mode"], "match_on_motion")
        self.assertEqual(warns[0]["frame_state"], "airborne")
        self.assertEqual(warns[0]["matched_state"], "airborne")

    def test_stitch_frame_dict_takeoff_warns(self):
        res = G.check_clip_card(_clean_card(
            stitch_frame={"mode": "match-on-motion", "state": "takeoff"}))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        self.assertIn(STITCH_PHRASE, _warns(res, STITCH_RULE)[0]["detail"])

    def test_seam_dict_mid_action_cut_feet_off_ground_warns(self):
        res = G.check_clip_card(_clean_card(
            seam={"mode": "mid_action_cut", "frame_state": "feet_off_ground"}))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        w = _warns(res, STITCH_RULE)[0]
        self.assertEqual(w["frame_state"], "feet_off_ground")
        self.assertEqual(w["frame_state_field"], "seam.frame_state")

    def test_match_on_motion_bool_with_stitch_frame_string_warns(self):
        res = G.check_clip_card(_clean_card(
            match_on_motion=True, stitch_frame="jump_start"))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        self.assertEqual(_warns(res, STITCH_RULE)[0]["matched_state"],
                         "jump_start")

    def test_motion_cut_true_and_airborne_flag_warns(self):
        res = G.check_clip_card(_clean_card(motion_cut=True, airborne=True))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        self.assertEqual(_warns(res, STITCH_RULE)[0]["frame_state"], "airborne")

    def test_mid_action_cut_flag_and_flat_state_warns(self):
        res = G.check_clip_card(_clean_card(
            mid_action_cut=True, stitch_frame_state="공중"))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")
        self.assertEqual(_warns(res, STITCH_RULE)[0]["matched_state"], "공중")

    def test_flat_mode_and_state_fields_warn(self):
        res = G.check_clip_card(_clean_card(
            motion_cut_mode="match on motion", stitch_frame_state="도약"))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")

    def test_boolean_flag_inside_stitch_dict_warns(self):
        res = G.check_clip_card(_clean_card(
            stitch_frame={"match_on_motion": True, "feet_off_ground": True}))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "warning")

    def test_unstable_state_vocabulary_warns(self):
        for state in ("airborne", "takeoff", "take_off", "jump_start",
                      "feet_off_ground", "mid_air", "midair", "jump",
                      "apex", "leaving_ground", "공중", "도약", "점프",
                      "뛰어오름", "이륙"):
            res = G.check_clip_card(_clean_card(
                motion_cut={"mode": "match_on_motion", "state": state}))
            self.assertEqual(res["checks"]["stitch_frame_stability"],
                             "warning", state)
            self.assertEqual(len(_warns(res, STITCH_RULE)), 1, state)

    def test_stable_grounded_states_pass(self):
        for state in ("grounded", "planted", "feet_on_ground",
                      "feet_planted", "on_ground", "stable", "땅에 붙음"):
            res = G.check_clip_card(_clean_card(
                motion_cut={"mode": "match_on_motion", "state": state}))
            self.assertEqual(res["checks"]["stitch_frame_stability"], "pass",
                             state)
            self.assertEqual(res["counts"]["warnings"], 0, state)

    def test_negated_state_is_stable(self):
        for state in ("not_airborne", "no_jump", "feet_not_off_ground"):
            res = G.check_clip_card(_clean_card(
                motion_cut={"mode": "match_on_motion", "state": state}))
            self.assertEqual(res["checks"]["stitch_frame_stability"], "pass",
                             state)

    def test_hard_cut_mode_passes_even_with_airborne_frame(self):
        res = G.check_clip_card(_clean_card(
            motion_cut={"mode": "hard_cut", "state": "airborne"}))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_mid_action_without_state_marker_passes(self):
        res = G.check_clip_card(_clean_card(motion_cut="match_on_motion"))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "pass")

    def test_state_only_without_mid_action_mode_passes(self):
        res = G.check_clip_card(_clean_card(stitch_frame_state="airborne"))
        self.assertEqual(res["checks"]["stitch_frame_stability"], "pass")
        self.assertNotEqual(res["checks"]["stitch_frame_stability"], "skipped")

    def test_override_waives_warning(self):
        card = _clean_card(
            motion_cut={"mode": "match_on_motion", "state": "takeoff"},
            overrides={STITCH_RULE: "deliberate whip on the jump apex"})
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["stitch_frame_stability"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["overrides"][0]["rule"], STITCH_RULE)

    def test_check_off_and_severity_overrides(self):
        card = _clean_card(
            motion_cut={"mode": "match_on_motion", "state": "airborne"})
        off = G.check_clip_card(
            card, options={"checks": {"stitch_frame_stability": "off"}})
        self.assertEqual(off["checks"]["stitch_frame_stability"], "off")
        self.assertEqual(off["counts"]["warnings"], 0)
        err = G.check_clip_card(
            card, options={"severity": {STITCH_RULE: "error"}})
        self.assertFalse(err["passed"])
        self.assertEqual(err["checks"]["stitch_frame_stability"], "error")
        strict = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(strict["passed"])
        self.assertEqual(len(_errs(strict, STITCH_RULE)), 1)

    def test_check_clip_cards_scopes_per_card(self):
        cards = [
            _clean_card(clip_id="c1"),
            _clean_card(clip_id="c2",
                        motion_cut={"mode": "match_on_motion",
                                    "state": "airborne"}),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(res["cards"][0]["checks"]["stitch_frame_stability"],
                         "skipped")
        self.assertEqual(res["cards"][1]["checks"]["stitch_frame_stability"],
                         "warning")
        self.assertEqual(len(_warns(res, STITCH_RULE)), 1)
        self.assertEqual(_warns(res, STITCH_RULE)[0]["clip_id"], "c2")


# ---------------------------------------------------------------------
# 2. previz_proxies — fluid / particle declared as a simple-shape proxy
# ---------------------------------------------------------------------

class TestPrevizProxies(unittest.TestCase):
    def test_legacy_card_without_declaration_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["checks"]["previz_proxies"], "skipped")

    def test_water_splash_white_ball_warns(self):
        res = G.check_clip_card(_clean_card(previz_proxies=[
            {"name": "water splash", "proxy": "white ball"}]))
        self.assertTrue(res["passed"])  # warning only
        self.assertEqual(res["counts"]["warnings"], 1)
        self.assertEqual(res["checks"]["previz_proxies"], "warning")
        warns = _warns(res, PREVIZ_RULE)
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["severity"], "warning")
        self.assertIn(PREVIZ_PHRASE, warns[0]["detail"])
        self.assertIn(PREVIZ_PHRASE, warns[0]["fix"])
        self.assertEqual(warns[0]["proxy_label"], "water splash")
        self.assertEqual(warns[0]["proxy_shape"], "white ball")
        self.assertTrue(warns[0]["simple_shape_proxy"])

    def test_mapping_form_name_to_shape_warns(self):
        res = G.check_clip_card(_clean_card(
            previz_proxies={"water droplets": "white ball"}))
        self.assertEqual(res["checks"]["previz_proxies"], "warning")
        self.assertEqual(_warns(res, PREVIZ_RULE)[0]["declared_fluid"],
                         "water")

    def test_string_list_fire_and_smoke_warns_each(self):
        res = G.check_clip_card(_clean_card(
            previz_proxies=["fire", "smoke"]))
        self.assertEqual(len(_warns(res, PREVIZ_RULE)), 2)
        self.assertEqual(res["checks"]["previz_proxies"], "warning")

    def test_single_dict_entry_form_warns(self):
        res = G.check_clip_card(_clean_card(
            previz_proxy={"name": "fire flame", "shape": "cone"}))
        self.assertEqual(res["checks"]["previz_proxies"], "warning")
        self.assertEqual(_warns(res, PREVIZ_RULE)[0]["proxy_shape"], "cone")

    def test_nested_previz_proxies_and_blocking_warns(self):
        card1 = _clean_card(previz={"proxies": [
            {"name": "dust cloud", "proxy": "sphere"}]})
        res1 = G.check_clip_card(card1)
        self.assertEqual(res1["checks"]["previz_proxies"], "warning")
        self.assertEqual(_warns(res1, PREVIZ_RULE)[0]["source_field"],
                         "previz.proxies")
        card2 = _clean_card(blocking={"previz_proxies": [
            {"name": "blood spray", "proxy": "red ball"}]})
        res2 = G.check_clip_card(card2)
        self.assertEqual(res2["checks"]["previz_proxies"], "warning")
        self.assertEqual(_warns(res2, PREVIZ_RULE)[0]["source_field"],
                         "blocking.previz_proxies")

    def test_previs_and_proxy_objects_aliases_warn(self):
        res = G.check_clip_card(_clean_card(
            previs_proxies=[{"name": "rain", "proxy": "dots"}]))
        self.assertEqual(res["checks"]["previz_proxies"], "warning")
        res2 = G.check_clip_card(_clean_card(
            proxy_objects={"mist": "white orb"}))
        self.assertEqual(res2["checks"]["previz_proxies"], "warning")

    def test_korean_fluid_terms_warn(self):
        for entry in ({"name": "물방울", "proxy": "흰 공"},
                      {"name": "불꽃", "proxy": "원뿔"},
                      {"name": "연기", "proxy": "구"}):
            res = G.check_clip_card(_clean_card(previz_proxies=[entry]))
            self.assertEqual(res["checks"]["previz_proxies"], "warning",
                             entry)

    def test_fluid_vocabulary_covers_particles(self):
        for name in ("water", "droplets", "splash", "spray", "mist",
                     "fire", "flame", "smoke", "fog", "dust", "sparks",
                     "rain", "snow", "blood", "liquid", "particles",
                     "bubbles", "물보라", "화염", "안개", "먼지", "스파크"):
            res = G.check_clip_card(_clean_card(
                previz_proxies=[{"name": name, "proxy": "white ball"}]))
            self.assertEqual(res["checks"]["previz_proxies"], "warning", name)

    def test_non_fluid_proxy_passes(self):
        res = G.check_clip_card(_clean_card(previz_proxies=[
            {"name": "stunt double", "proxy": "capsule"},
            {"name": "sword", "proxy": "box"}]))
        self.assertEqual(res["checks"]["previz_proxies"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_removed_or_disabled_entries_ignored(self):
        entries = [
            {"name": "water splash", "proxy": "none"},
            {"name": "fire", "proxy": "white ball", "removed": True},
            {"name": "smoke", "proxy": "sphere", "enabled": False},
            {"name": "dust", "proxy": "ball", "include": False},
            "blood droplets: removed",
        ]
        res = G.check_clip_card(_clean_card(previz_proxies=entries))
        self.assertEqual(res["checks"]["previz_proxies"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_empty_declaration_is_pass_not_skipped(self):
        res = G.check_clip_card(_clean_card(previz_proxies=[]))
        self.assertEqual(res["checks"]["previz_proxies"], "pass")

    def test_override_waives_warning(self):
        card = _clean_card(
            previz_proxies=[{"name": "water splash", "proxy": "white ball"}],
            overrides={PREVIZ_RULE: "reference only, not sent to generator"})
        res = G.check_clip_card(card)
        self.assertEqual(res["checks"]["previz_proxies"], "override")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_check_off_and_severity_overrides(self):
        card = _clean_card(
            previz_proxies=[{"name": "fire", "proxy": "cone"}])
        off = G.check_clip_card(
            card, options={"checks": {"previz_proxies": "off"}})
        self.assertEqual(off["checks"]["previz_proxies"], "off")
        err = G.check_clip_card(
            card, options={"checks": {PREVIZ_RULE: "error"}})
        self.assertFalse(err["passed"])
        self.assertEqual(len(_errs(err, PREVIZ_RULE)), 1)
        strict = G.check_clip_card(card, options={"strict": True})
        self.assertFalse(strict["passed"])

    def test_check_clip_cards_scopes_per_card(self):
        cards = [
            _clean_card(clip_id="c1",
                        previz_proxies=[{"name": "smoke", "proxy": "ball"}]),
            _clean_card(clip_id="c2"),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(res["cards"][0]["checks"]["previz_proxies"],
                         "warning")
        self.assertEqual(res["cards"][1]["checks"]["previz_proxies"],
                         "skipped")


# ---------------------------------------------------------------------
# wiring: lists, constants, sources, CLI, MCP, opt-in non-regression
# ---------------------------------------------------------------------

class TestWiringCompatibility(unittest.TestCase):
    def test_checks_keys_match_names_constant_and_rules(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in (STITCH_RULE, PREVIZ_RULE):
            self.assertIn(rule, G.RULES)
            self.assertIn(G.RULES[rule][0], NEW_CHECKS)
            self.assertEqual(G.RULES[rule][1], "warning")

    def test_exports(self):
        for name in ("STITCH_FRAME_SUGGESTED_OFFSET_S",
                     "STITCH_MID_ACTION_MODES", "STITCH_UNSTABLE_STATES",
                     "PREVIZ_PROXY_KEYS"):
            self.assertIn(name, G.__all__)
        self.assertEqual(G.STITCH_FRAME_SUGGESTED_OFFSET_S, 0.25)
        self.assertIn("airborne", G.STITCH_UNSTABLE_STATES)
        self.assertIn("takeoff", G.STITCH_UNSTABLE_STATES)
        self.assertIn("jump_start", G.STITCH_UNSTABLE_STATES)
        self.assertIn("feet_off_ground", G.STITCH_UNSTABLE_STATES)
        self.assertIn("match_on_motion", G.STITCH_MID_ACTION_MODES)
        self.assertIn("mid_action_cut", G.STITCH_MID_ACTION_MODES)
        self.assertIn("previz_proxies", G.PREVIZ_PROXY_KEYS)

    def test_honest_source_annotation_present(self):
        # [가설/힌트] 출처 표기가 코드·규칙 문구에 남아 있어야 한다
        self.assertIn("[가설/힌트]", G.__doc__)
        self.assertIn("A/B 대조군 없음", G.__doc__)
        self.assertIn("3편(손오공 vs 메두사, 시댄스 실사풍 74초)", G.__doc__)
        for rule in (STITCH_RULE, PREVIZ_RULE):
            fix = G.RULES[rule][2]
            self.assertIn("[가설/힌트]", fix)
            self.assertIn("A/B 대조군", fix)
            self.assertIn("인과 확정 아님", fix)

    def test_option_scopes_do_not_enable_new_checks(self):
        card = _clean_card(
            prompt="she speaks the line, coat trailing mid-turn",
            shot_purpose="she says the line as the camera pushes in",
            camera_intent="slow push-in on her face",
            angle="three_quarter_left", framing="medium", no_vfx=True)
        res = G.check_clip_card(
            card, options={"directing_gates": True,
                           "pregen_declaration": True,
                           "mid_transition_split": True,
                           "turnaround_separation": True})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_legacy_result_unchanged_when_new_fields_absent(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(res["passed"], True)
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        self.assertEqual(res["checks"]["freeze_end_phrasing"], "pass")
        self.assertEqual(res["checks"]["seam_continuity"], "skipped")
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_cli_card_reports_warnings_with_exit_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "warn.json"
            path.write_text(json.dumps(_clean_card(
                motion_cut={"mode": "match_on_motion", "state": "takeoff"},
                previz_proxies=[{"name": "water splash",
                                 "proxy": "white ball"}]), ensure_ascii=False),
                encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "clip_gate.py"), "card",
                 str(path)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            body = json.loads(proc.stdout)
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "warning")
            rules = {w["rule"] for w in body.get("warnings", [])}
            self.assertIn(STITCH_RULE, rules)
            self.assertIn(PREVIZ_RULE, rules)
            details = " ".join(w["detail"] for w in body["warnings"])
            self.assertIn(STITCH_PHRASE, details)
            self.assertIn(PREVIZ_PHRASE, details)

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
            for word in NEW_CHECKS + (STITCH_RULE, PREVIZ_RULE):
                self.assertIn(word, desc)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": _clean_card(
                    motion_cut={"mode": "match_on_motion",
                                "state": "airborne"},
                    previz_proxies=[{"name": "smoke",
                                     "proxy": "white ball"}])})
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
