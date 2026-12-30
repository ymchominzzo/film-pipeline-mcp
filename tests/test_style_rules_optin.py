#!/usr/bin/env python3
"""Unit tests for the 2026-12-31 opt-in visual style / composition rules.

[원문] 영민 님 제공 레퍼런스 2건(2026-12-31) 기반 참고 규칙 — 생성기 강제
아님.  clip_gate.py additions (both opt-in, warning only, 0 new MCP tools
-> 55 stay):

  * sky_cloud_sea_gradient — 하늘·구름·바다 3원칙:
      1. 하늘은 세로 방향으로 뚜렷한 변화 — 채도 높음→낮음, 명도 낮음→높음
      2. 구름은 외곽선이 선명하고, 내부는 부드러우며, 배경은 매끄러움
      3. 청록색 그라데이션의 바다 표면에는 가느다란 은빛 반짝임이 일렁임
    Opt-in card/options -> prompt text proxy: missing principle ->
    clip_sky_cloud_sea_gradient_missing (rewrite_hint = clause); flat /
    uniform / cloudless wording -> clip_sky_cloud_sea_gradient_conflict.
  * mucha_closed_loop_gaze — 무하 순환 시선 구도:
      꽃·줄기·곡선으로 얼굴을 한 바퀴 감싸 시선이 ①→②→③→④(얼굴)→⑤→①
      폐루프를 돌아 프레임 밖으로 새지 않음.
    Opt-in card/options -> prompt/loop_steps text proxy: missing enclosing
    flowers/curves or loop path -> clip_mucha_closed_loop_missing
    (rewrite_hint = clause); gaze-out-of-frame wording ->
    clip_mucha_gaze_leak (negated wording ignored).

Run:  python3 tests/test_style_rules_optin.py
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

NEW_CHECKS = ("sky_cloud_sea_gradient", "mucha_closed_loop_gaze")
SKY_RULES = ("clip_sky_cloud_sea_gradient_missing",
             "clip_sky_cloud_sea_gradient_conflict")
MUCHA_RULES = ("clip_mucha_closed_loop_missing", "clip_mucha_gaze_leak")

# 사용자 원문(2026-12-31) 그대로 — 이 문장이 각 규칙을 통과해야 한다.
SKY_USER_KO = (
    "하늘은 세로 방향으로 뚜렷한 변화가 있고, 채도는 높음에서 낮음으로, "
    "명도는 낮음에서 높음으로 변한다. 구름의 외곽선은 선명하고, 내부는 "
    "부드러우며, 배경은 매끄럽다. 청록색 그라데이션의 바다 표면에는 "
    "가느다란 은빛 반짝임이 일렁인다."
)
MUCHA_USER_KO = (
    "무하의 구도를 정리했어요. 무하는 꽃과 줄기로 얼굴을 한 바퀴 감싸, "
    "시선이 번호 순서대로 돌게 했어요."
)
ENCLOSING = ("flowers, stems and curved elements wrap around her face "
             "like a wreath")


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
# 1. sky_cloud_sea_gradient — 하늘·구름·바다 3원칙 (opt-in)
# ---------------------------------------------------------------------

class TestSkyCloudSeaGradient(unittest.TestCase):
    def test_legacy_card_without_declaration_is_skipped(self):
        res = G.check_clip_card(_clean_card())
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"], {"errors": 0, "warnings": 0,
                                         "overrides": 0})
        for name in NEW_CHECKS:
            self.assertEqual(res["checks"][name], "skipped")

    def test_opt_in_bool_missing_principles_warns_with_clause(self):
        res = G.check_clip_card(_clean_card(sky_cloud_sea_gradient=True))
        self.assertTrue(res["passed"])  # warning, not an error
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["warnings"], 1)
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "warning")
        w = _warns(res, "clip_sky_cloud_sea_gradient_missing")[0]
        self.assertEqual(w["severity"], "warning")
        self.assertEqual(w["missing_elements"],
                         ["sky_vertical_gradient",
                          "cloud_outline_soft_interior",
                          "sea_teal_silver_sparkle"])
        self.assertEqual(w["rewrite_hint"], G.SKY_CLOUD_SEA_CLAUSE)
        self.assertEqual(w["style_rule_source"], "card.sky_cloud_sea_gradient")
        self.assertIn("하늘·구름·바다", w["fix"])
        self.assertIn("[원문]", w["fix"])

    def test_compiled_clause_passes(self):
        clause = G.compile_sky_cloud_sea_clause()
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True,
            prompt=_clean_card()["prompt"] + " " + clause))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_user_korean_source_lines_pass(self):
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True, prompt=SKY_USER_KO))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_clause_states_all_three_principles(self):
        clause = G.SKY_CLOUD_SEA_CLAUSE
        low = clause.lower()
        for word in ("sky", "vertical gradient", "saturation", "horizon",
                     "brightness", "clouds", "outlines", "interiors",
                     "smooth", "sea", "teal", "silver", "sparkles"):
            self.assertIn(word, low)

    def test_partial_prompt_reports_only_missing_element(self):
        prompt = ("a coastal road, the sky shows a vertical gradient fading "
                  "to the horizon, clouds with crisp outlines and soft "
                  "interiors against a smooth sky")
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True, prompt=prompt))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "warning")
        w = _warns(res, "clip_sky_cloud_sea_gradient_missing")[0]
        self.assertEqual(w["missing_elements"], ["sea_teal_silver_sparkle"])

    def test_flat_uniform_sky_conflict_warns(self):
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True,
            prompt=SKY_USER_KO + " a flat blue sky above the teal sea"))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "warning")
        w = _warns(res, "clip_sky_cloud_sea_gradient_conflict")[0]
        self.assertEqual(w["conflict_phrase"], "flat blue sky")
        self.assertEqual(w["rewrite_hint"], G.SKY_CLOUD_SEA_CLAUSE)
        # both principles present -> no missing warning alongside
        self.assertEqual(_warns(res, "clip_sky_cloud_sea_gradient_missing"), [])

    def test_korean_conflict_and_cloudless(self):
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True,
            prompt=SKY_USER_KO + " 구름 없는 하늘, 단색 하늘"))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "warning")
        self.assertEqual(len(_warns(res, "clip_sky_cloud_sea_gradient_conflict")), 1)
        res2 = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True,
            prompt=SKY_USER_KO + " a cloudless sky, no clouds"))
        self.assertEqual(res2["checks"]["sky_cloud_sea_gradient"], "warning")
        self.assertEqual(len(_warns(res2, "clip_sky_cloud_sea_gradient_conflict")), 1)

    def test_opt_in_via_style_rules_name_and_options(self):
        res = G.check_clip_card(_clean_card(
            style_rules=["sky_cloud_sea_gradient"],
            prompt=SKY_USER_KO))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "pass")
        res2 = G.check_clip_card(
            _clean_card(), options={"sky_cloud_sea_gradient": True})
        self.assertEqual(res2["checks"]["sky_cloud_sea_gradient"], "warning")
        res3 = G.check_clip_card(
            _clean_card(prompt=SKY_USER_KO),
            options={"style_rules": ["sky_cloud_sea"]})
        self.assertEqual(res3["checks"]["sky_cloud_sea_gradient"], "pass")

    def test_opt_out_values_keep_check_skipped(self):
        for value in (False, "off", "none", "", {"enabled": False}):
            res = G.check_clip_card(_clean_card(sky_cloud_sea_gradient=value))
            self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "skipped",
                             f"value={value!r}")

    def test_dict_with_enabled_true_and_note_is_opt_in(self):
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient={"enabled": True, "note": SKY_USER_KO}))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "pass")

    def test_override_and_off_and_strict(self):
        res = G.check_clip_card(_clean_card(
            sky_cloud_sea_gradient=True,
            overrides={"clip_sky_cloud_sea_gradient_missing": "작업용 테스트"}))
        self.assertEqual(res["checks"]["sky_cloud_sea_gradient"], "override")
        self.assertEqual(res["counts"]["overrides"], 1)
        self.assertEqual(res["counts"]["warnings"], 0)
        res2 = G.check_clip_card(_clean_card(sky_cloud_sea_gradient=True),
                                 options={"checks": {"sky_cloud_sea_gradient": "off"}})
        self.assertEqual(res2["checks"]["sky_cloud_sea_gradient"], "off")
        res3 = G.check_clip_card(_clean_card(sky_cloud_sea_gradient=True),
                                 options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertEqual(len(_errs(res3, "clip_sky_cloud_sea_gradient_missing")), 1)


# ---------------------------------------------------------------------
# 2. mucha_closed_loop_gaze — 무하 순환 시선 구도 (opt-in)
# ---------------------------------------------------------------------

class TestMuchaClosedLoopGaze(unittest.TestCase):
    def test_compiled_clause_passes_its_own_check(self):
        clause = G.compile_mucha_closed_loop_clause()
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=_clean_card()["prompt"] + " " + clause))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "pass")
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(clause, G.MUCHA_CLOSED_LOOP_CLAUSE)
        self.assertIn("① → ② → ③ → ④ (face) → ⑤ → ①", clause)

    def test_opt_in_without_prompt_elements_warns_missing(self):
        res = G.check_clip_card(_clean_card(mucha_closed_loop_gaze=True))
        self.assertTrue(res["passed"])
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "warning")
        w = _warns(res, "clip_mucha_closed_loop_missing")[0]
        self.assertEqual(w["missing_elements"],
                         ["enclosing_flowers_curves",
                          "closed_loop_gaze_path"])
        self.assertEqual(w["rewrite_hint"], G.MUCHA_CLOSED_LOOP_CLAUSE)
        self.assertEqual(w["style_rule_source"], "card.mucha_closed_loop_gaze")

    def test_user_korean_source_lines_pass(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True, prompt=MUCHA_USER_KO))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "pass")

    def test_loop_steps_list_on_card_passes_with_enclosing_prompt(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=ENCLOSING,
            loop_steps=["1", "2", "3", "4 (face)", "5"]))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "pass")

    def test_missing_loop_path_only(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=ENCLOSING + ", she holds a quiet pose"))
        w = _warns(res, "clip_mucha_closed_loop_missing")[0]
        self.assertEqual(w["missing_elements"], ["closed_loop_gaze_path"])

    def test_missing_enclosing_only(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt="the gaze travels in a closed loop ① → ② → ③ → ④ → ⑤ → ①"))
        w = _warns(res, "clip_mucha_closed_loop_missing")[0]
        self.assertEqual(w["missing_elements"], ["enclosing_flowers_curves"])

    def test_gaze_out_of_frame_wording_warns_leak(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=G.MUCHA_CLOSED_LOOP_CLAUSE + " she looks off-frame"))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "warning")
        w = _warns(res, "clip_mucha_gaze_leak")[0]
        self.assertIn("off-frame", w["conflict_phrase"])
        self.assertEqual(_warns(res, "clip_mucha_closed_loop_missing"), [])

    def test_korean_gaze_leak_detected(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=MUCHA_USER_KO + " 시선이 화면 밖으로 간다"))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "warning")
        self.assertEqual(len(_warns(res, "clip_mucha_gaze_leak")), 1)

    def test_negated_out_of_frame_is_not_a_leak(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            prompt=G.MUCHA_CLOSED_LOOP_CLAUSE + " the gaze never drifts "
                   "out of the frame"))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "pass")

    def test_opt_in_via_composition_rules_and_options(self):
        res = G.check_clip_card(_clean_card(
            composition_rules=["mucha_closed_loop_gaze"],
            prompt=MUCHA_USER_KO))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "pass")
        res2 = G.check_clip_card(
            _clean_card(), options={"mucha_closed_loop_gaze": True})
        self.assertEqual(res2["checks"]["mucha_closed_loop_gaze"], "warning")

    def test_override_off_strict(self):
        res = G.check_clip_card(_clean_card(
            mucha_closed_loop_gaze=True,
            overrides={"mucha_closed_loop_gaze": "구도 실험 컷"}))
        self.assertEqual(res["checks"]["mucha_closed_loop_gaze"], "override")
        self.assertEqual(res["counts"]["overrides"], 1)
        res2 = G.check_clip_card(_clean_card(mucha_closed_loop_gaze=True),
                                 options={"checks": {"mucha_closed_loop_gaze": "off"}})
        self.assertEqual(res2["checks"]["mucha_closed_loop_gaze"], "off")
        res3 = G.check_clip_card(_clean_card(mucha_closed_loop_gaze=True),
                                 options={"strict": True})
        self.assertFalse(res3["passed"])
        self.assertEqual(len(_errs(res3, "clip_mucha_closed_loop_missing")), 1)

    def test_compile_mucha_closed_loop_clause_variants(self):
        fn = G.compile_mucha_closed_loop_clause
        self.assertEqual(fn(), G.MUCHA_CLOSED_LOOP_CLAUSE)
        self.assertEqual(fn(["①", "②", "③", "④ (face)", "⑤"]),
                         G.MUCHA_CLOSED_LOOP_CLAUSE)
        self.assertIn("1 → 2 → 3 → 4 → 5 → 1", fn(["1", "2", "3", "4", "5"]))
        self.assertIn("A → B → C → A", fn("A → B → C"))
        self.assertIn("X → Y → Z → X",
                      fn({"loop_steps": ["X", "Y", "Z"]}))
        self.assertEqual(fn({"note": "no steps"}), G.MUCHA_CLOSED_LOOP_CLAUSE)
        with self.assertRaises(ValueError):
            fn(["①", "②"])
        with self.assertRaises(ValueError):
            fn(123)


# ---------------------------------------------------------------------
# wiring: lists, constants, CLI, MCP, opt-in non-regression
# ---------------------------------------------------------------------

class TestWiringCompatibility(unittest.TestCase):
    def test_checks_keys_match_names_constant_and_rules(self):
        res = G.check_clip_card(_clean_card())
        self.assertEqual(set(res["checks"]), set(G.CHECK_NAMES))
        for name in NEW_CHECKS:
            self.assertIn(name, G.CHECK_NAMES)
        for rule in SKY_RULES + MUCHA_RULES:
            self.assertIn(rule, G.RULES)
            self.assertIn(G.RULES[rule][0], NEW_CHECKS)
            self.assertEqual(G.RULES[rule][1], "warning")
            self.assertIn("[원문]", G.RULES[rule][2])

    def test_exports(self):
        for name in ("compile_sky_cloud_sea_clause",
                     "compile_mucha_closed_loop_clause",
                     "SKY_CLOUD_SEA_CLAUSE", "MUCHA_CLOSED_LOOP_CLAUSE",
                     "SKY_CLOUD_SEA_ELEMENTS", "MUCHA_LOOP_ELEMENTS",
                     "SKY_CLOUD_SEA_RULE_KEYS", "MUCHA_LOOP_RULE_KEYS"):
            self.assertIn(name, G.__all__)
        self.assertEqual(len(G.SKY_CLOUD_SEA_ELEMENTS), 3)
        self.assertEqual(G.SKY_CLOUD_SEA_RULE_KEYS[0], "sky_cloud_sea_gradient")
        self.assertEqual(G.MUCHA_LOOP_RULE_KEYS[0], "mucha_closed_loop_gaze")

    def test_source_annotation_present_in_docstring(self):
        self.assertIn("sky_cloud_sea_gradient", G.__doc__)
        self.assertIn("mucha_closed_loop_gaze", G.__doc__)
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

    def test_check_clip_cards_scopes_new_rules_per_card(self):
        cards = [
            _clean_card(clip_id="c1", sky_cloud_sea_gradient=True,
                        prompt=SKY_USER_KO + " she walks along the shore"),
            _clean_card(clip_id="c2", mucha_closed_loop_gaze=True,
                        prompt=MUCHA_USER_KO),
        ]
        res = G.check_clip_cards(cards)
        self.assertTrue(res["passed"])
        self.assertEqual(res["cards"][0]["checks"]["sky_cloud_sea_gradient"],
                         "pass")
        self.assertEqual(res["cards"][0]["checks"]["mucha_closed_loop_gaze"],
                         "skipped")
        self.assertEqual(res["cards"][1]["checks"]["mucha_closed_loop_gaze"],
                         "pass")
        self.assertEqual(res["cards"][1]["checks"]["sky_cloud_sea_gradient"],
                         "skipped")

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
                 str(path), "--sky-cloud-sea", "--mucha-gaze"],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            body = json.loads(proc.stdout)
            self.assertTrue(body["passed"])
            for name in NEW_CHECKS:
                self.assertEqual(body["checks"][name], "warning")
            rules = {w["rule"] for w in body.get("warnings", [])}
            self.assertIn("clip_sky_cloud_sea_gradient_missing", rules)
            self.assertIn("clip_mucha_closed_loop_missing", rules)
            hints = [w.get("rewrite_hint") for w in body["warnings"]]
            self.assertIn(G.SKY_CLOUD_SEA_CLAUSE, hints)
            self.assertIn(G.MUCHA_CLOSED_LOOP_CLAUSE, hints)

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
            for word in NEW_CHECKS + SKY_RULES + MUCHA_RULES + (
                    "compile_sky_cloud_sea_clause",
                    "compile_mucha_closed_loop_clause"):
                self.assertIn(word, desc)
            call = await mcp_server.mcp.call_tool(
                "clip_gate_check",
                {"card": _clean_card(
                    sky_cloud_sea_gradient=True,
                    mucha_closed_loop_gaze=True)})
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
