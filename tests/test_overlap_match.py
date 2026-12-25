#!/usr/bin/env python3
"""Unit + synthetic + real-baseline tests for overlap_match.py (0 paid calls).

Run from anywhere::

    python3 tests/test_overlap_match.py
    python3 -S tests/test_overlap_match.py

Pure scoring tests need no ffmpeg.  Synthetic-clip tests build tiny T2V-like
clips with ffmpeg (prev clip + exact -2.5 s handle-overlap next clip + a
time-reversed clip + a different-scene clip) and are skipped when
ffmpeg/ffprobe are missing.  The real baseline smoke check runs on the pilot
v5 raw clips when they are present next to the workspace (skipped in CI).
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import overlap_match as O  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)

try:
    import numpy as _np  # type: ignore
except Exception:  # noqa: BLE001 - optional
    _np = None

WORKSPACE = Path(__file__).resolve().parents[3]
PILOT = WORKSPACE / "work" / "gyeonggye_mv" / "pilot_v5"
C01_RAW = PILOT / "c01_raw.mp4"
C02_RAW = PILOT / "c02_raw.mp4"


# =====================================================================
# pure functions (no ffmpeg)
# =====================================================================

class TestConstantsAndSchema(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(O.SCHEMA, "overlap-match/1")
        self.assertEqual(O.SEED_SCHEMA, "overlap-seed/1")
        self.assertEqual(O.DEFAULT_OVERLAP_S, 2.5)
        self.assertEqual((O.OVERLAP_MIN_S, O.OVERLAP_MAX_S), (2.0, 3.0))
        self.assertEqual(O.DEFAULT_SEARCH_START_S, 1.8)
        self.assertEqual(O.DEFAULT_SEARCH_END_S, 3.5)
        self.assertEqual(O.ACTION_HARD_CUT, "hard_cut_at_match")
        self.assertEqual(O.ACTION_FALLBACK, "angle_cut_or_whip_fallback")
        self.assertAlmostEqual(
            O.WEIGHT_VISUAL + O.WEIGHT_EDGE + O.WEIGHT_BG + O.WEIGHT_MOTION,
            1.0, places=9)
        self.assertGreater(O.DEFAULT_TOLERANCE_EPSILON, 0)
        self.assertTrue(issubclass(O.OverlapMatchSkip, Exception))


class TestMotionPenaltyPure(unittest.TestCase):
    def test_same_direction_zero_penalty(self):
        r = O.motion_penalty_from_vectors((1.0, 0.0), (2.0, 0.0))
        self.assertAlmostEqual(r["motion_cosine"], 1.0, places=4)
        self.assertAlmostEqual(r["motion_dir_delta_deg"], 0.0, places=2)
        self.assertAlmostEqual(r["motion_penalty"], 0.0, places=6)
        self.assertEqual(r["note"], "ok")

    def test_opposite_direction_max_penalty(self):
        r = O.motion_penalty_from_vectors((1.0, 0.0), (-1.0, 0.0))
        self.assertAlmostEqual(r["motion_cosine"], -1.0, places=4)
        self.assertAlmostEqual(r["motion_dir_delta_deg"], 180.0, places=2)
        self.assertAlmostEqual(r["motion_penalty"], 1.0, places=6)

    def test_orthogonal_half_penalty(self):
        r = O.motion_penalty_from_vectors((1.0, 0.0), (0.0, 1.0))
        self.assertAlmostEqual(r["motion_cosine"], 0.0, places=4)
        self.assertAlmostEqual(r["motion_dir_delta_deg"], 90.0, places=2)
        self.assertAlmostEqual(r["motion_penalty"], 0.5, places=6)

    def test_missing_or_static_motion(self):
        none_prev = O.motion_penalty_from_vectors(None, (1.0, 0.0))
        self.assertIsNone(none_prev["motion_penalty"])
        self.assertEqual(none_prev["note"], "no_prev_motion")
        both_static = O.motion_penalty_from_vectors((0.0, 0.0), (0.0, 0.0))
        self.assertIsNone(both_static["motion_penalty"])
        self.assertEqual(both_static["note"], "both_static")
        mismatch = O.motion_penalty_from_vectors((1.0, 0.0), (0.0, 0.0))
        self.assertAlmostEqual(mismatch["motion_penalty"], 0.5)
        self.assertEqual(mismatch["note"], "magnitude_mismatch")


class TestCompositeScorePure(unittest.TestCase):
    def test_perfect_match_scores_zero(self):
        r = O.composite_error_score(0.0, 0.0, 0.0, 30.0, 0.0)
        self.assertAlmostEqual(r["composite_error"], 0.0)
        self.assertTrue(r["motion_included"])

    def test_motion_penalty_raises_score(self):
        good = O.composite_error_score(0.02, 0.02, 2.0, 30.0, 0.0)
        bad = O.composite_error_score(0.02, 0.02, 2.0, 30.0, 1.0)
        self.assertGreater(bad["composite_error"], good["composite_error"])
        self.assertAlmostEqual(
            bad["composite_error"] - good["composite_error"],
            O.WEIGHT_MOTION, places=6)

    def test_missing_motion_renormalises_weights(self):
        r = O.composite_error_score(0.1, 0.2, 0.0, 30.0, None)
        self.assertFalse(r["motion_included"])
        self.assertAlmostEqual(sum(r["weights_used"].values()), 1.0, places=3)
        # (0.40*0.1 + 0.25*0.2) / 0.80
        self.assertAlmostEqual(r["composite_error"], (0.04 + 0.05) / 0.8,
                               places=6)

    def test_bg_shift_clips_at_scale(self):
        at_scale = O.composite_error_score(0.0, 0.0, 30.0, 30.0, 0.0)
        huge = O.composite_error_score(0.0, 0.0, 300.0, 30.0, 0.0)
        self.assertAlmostEqual(at_scale["bg_penalty"], 1.0)
        self.assertAlmostEqual(huge["bg_penalty"], 1.0)
        self.assertAlmostEqual(at_scale["composite_error"],
                               huge["composite_error"])

    def test_custom_weights(self):
        r = O.composite_error_score(1.0, 0.0, 0.0, 30.0, None,
                                    weights={"visual": 1.0, "edge": 0.0,
                                             "bg": 0.0})
        self.assertAlmostEqual(r["composite_error"], 1.0)


class TestSeedPlanPure(unittest.TestCase):
    def test_default_seed_inside_rule(self):
        p = O.extract_overlap_seed_plan(6.6667, 2.5, fps=24.0,
                                        frame_count=192, clip_stem="c01_raw")
        self.assertTrue(p["ok"])
        self.assertTrue(p["overlap_within_rule"])
        self.assertEqual(p["seed_frame_index"], 100)
        self.assertAlmostEqual(p["seed_time_s"], 4.1667, places=3)
        self.assertIn("c01_raw_overlap_seed_", p["out_path"])

    def test_seed_before_clip_start_is_error(self):
        p = O.extract_overlap_seed_plan(1.0, 2.5, fps=24.0)
        self.assertFalse(p["ok"])
        self.assertEqual(p["error"], "seed_before_clip_start")

    def test_overlap_outside_rule_flagged_not_fatal(self):
        p = O.extract_overlap_seed_plan(6.0, 3.5, fps=24.0, frame_count=192,
                                        out_path="/tmp/x.png")
        self.assertTrue(p["ok"])
        self.assertFalse(p["overlap_within_rule"])
        self.assertEqual(p["out_path"], "/tmp/x.png")

    def test_bad_overlap(self):
        p = O.extract_overlap_seed_plan(6.0, 0.0, fps=24.0)
        self.assertFalse(p["ok"])
        self.assertEqual(p["error"], "overlap_s_must_be_positive")


# =====================================================================
# synthetic clips
# =====================================================================

W, H, FPS = 160, 90, 24
# world: scrolling striped background + moving bright disc (all moving right)
# prev clip = world[0:168] (7.0 s), cut_out = 6.0 s (frame 144);
# seed = cut_out - 2.5 s = 3.5 s (frame 84).
# next_exact[j] = world[84 + j]  -> lands exactly at j = 60 (2.5 s).
CUT_OUT_S = 6.0
CUT_IDX = 144
SEED_IDX = 84
OFFSET = CUT_IDX - SEED_IDX  # 60 frames = 2.5 s


def _world_np(t):
    yy, xx = _np.mgrid[0:H, 0:W].astype("float32")
    bg = (60.0 + 35.0 * _np.sin((xx - 10.0 * t) * (2 * math.pi / 40.0))
          + 10.0 * _np.sin(yy * 0.08))
    cx = 40.0 + 18.0 * t
    cy = 45.0 + 8.0 * math.sin(t * 1.3)
    disc = 130.0 * _np.exp(-(((xx - cx) / 22.0) ** 2
                             + ((yy - cy) / 22.0) ** 2))
    return _np.clip(bg + disc, 0, 255).astype("uint8").tobytes()


def _world_b_np(t):
    yy, xx = _np.mgrid[0:H, 0:W].astype("float32")
    bars = 50.0 + 80.0 * (_np.sin((yy + 30.0 * t) * (2 * math.pi / 18.0)) > 0.3)
    frame = _np.where(xx < W * 0.5, bars * 0.4, 220.0 - bars)
    return _np.clip(frame, 0, 255).astype("uint8").tobytes()


def _world_py(t):
    buf = bytearray(W * H)
    for y in range(H):
        base = y * W
        yterm = 10.0 * math.sin(y * 0.08)
        dy = (y - (45.0 + 8.0 * math.sin(t * 1.3))) / 22.0
        for x in range(W):
            bg = (60.0 + 35.0 * math.sin((x - 10.0 * t)
                                         * (2 * math.pi / 40.0)) + yterm)
            dx = (x - (40.0 + 18.0 * t)) / 22.0
            v = bg + 130.0 * math.exp(-(dx * dx + dy * dy))
            buf[base + x] = 0 if v < 0 else 255 if v > 255 else int(v)
    return bytes(buf)


def _world_b_py(t):
    buf = bytearray(W * H)
    for y in range(H):
        base = y * W
        for x in range(W):
            bar = 50.0 + (80.0 if math.sin((y + 30.0 * t)
                                           * (2 * math.pi / 18.0)) > 0.3 else 0.0)
            v = bar * 0.4 if x < W * 0.5 else 220.0 - bar
            buf[base + x] = 0 if v < 0 else 255 if v > 255 else int(v)
    return bytes(buf)


def _world(t):
    return _world_np(t) if _np is not None else _world_py(t)


def _world_b(t):
    return _world_b_np(t) if _np is not None else _world_b_py(t)


def _write_clip(path: Path, frames: list[bytes], timeout: int = 120) -> None:
    raw = b"".join(frames)
    proc = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray",
         "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-crf", "12", "-g", "12", str(path)],
        input=raw, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "ignore")[:400])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestSyntheticOverlapMatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory(prefix="overlap_synth_")
        td = Path(cls._td.name)
        world = [_world(i / FPS) for i in range(388)]  # 16.17 s
        cls.prev = td / "prev.mp4"
        _write_clip(cls.prev, world[:168])
        cls.exact = td / "exact.mp4"
        _write_clip(cls.exact, world[SEED_IDX:SEED_IDX + 192])
        # reverse: next[j] = world[CUT_IDX + OFFSET - j]; j=60 is the exact
        # cut_out frame, j=61 is the frame BEFORE it -> opposite velocity.
        cls.reverse = td / "reverse.mp4"
        _write_clip(cls.reverse,
                    [world[CUT_IDX + OFFSET - j] for j in range(192)])
        cls.mismatch = td / "mismatch.mp4"
        _write_clip(cls.mismatch, [_world_b(i / FPS) for i in range(192)])

        cls.res_exact = O.match_overlap_frame(
            prev_clip=str(cls.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(cls.exact))
        cls.res_reverse = O.match_overlap_frame(
            prev_clip=str(cls.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(cls.reverse))
        cls.res_mismatch = O.match_overlap_frame(
            prev_clip=str(cls.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(cls.mismatch))
        # force the pure-Python fallback
        cls.res_stdlib = O.match_overlap_frame(
            prev_clip=str(cls.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(cls.exact), options={"use_numpy": False})

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_exact_overlap_recovers_landing_frame(self):
        r = self.res_exact
        self.assertTrue(r["ok"], r.get("error"))
        json.dumps(r)
        self.assertEqual(r["schema"], "overlap-match/1")
        self.assertEqual(r["paid_calls"], 0)
        # exact landing k* = 60 (2.5 s), within +-1 frame
        self.assertLessEqual(abs(r["best_frame_idx"] - OFFSET), 1)
        self.assertAlmostEqual(r["best_time_s"], 2.5, delta=1.0 / FPS + 1e-6)
        self.assertLessEqual(r["composite_error"],
                             O.DEFAULT_TOLERANCE_EPSILON)
        self.assertTrue(r["within_tolerance"])
        self.assertEqual(r["recommended_action"], O.ACTION_HARD_CUT)
        self.assertEqual(r["tolerance_epsilon"],
                         O.DEFAULT_TOLERANCE_EPSILON)
        self.assertLess(r["visual_diff"], 0.01)
        self.assertLess(r["edge_diff"], 0.05)
        self.assertLess(r["bg_shift_px"], 2.0)
        self.assertGreater(r["motion_cosine"], 0.8)
        self.assertLess(r["motion_dir_delta_deg"], 45.0)
        self.assertEqual(r["search_window_s"], [1.8, 3.5])
        self.assertEqual(r["frames_scanned"], 41)
        self.assertEqual(len(r["top_candidates"]), 5)
        scores = [c["composite_error"] for c in r["top_candidates"]]
        self.assertEqual(scores, sorted(scores))
        for c in r["top_candidates"]:
            for key in ("frame_idx", "time_s", "composite_error",
                        "visual_diff", "edge_diff", "motion_dir_delta_deg",
                        "bg_shift_px"):
                self.assertIn(key, c)
        self.assertIn("hard-cut", r["fix"])

    def test_mismatched_scene_falls_back(self):
        r = self.res_mismatch
        self.assertTrue(r["ok"], r.get("error"))
        self.assertFalse(r["within_tolerance"])
        self.assertEqual(r["recommended_action"], O.ACTION_FALLBACK)
        self.assertGreater(r["composite_error"],
                           O.DEFAULT_TOLERANCE_EPSILON)
        self.assertEqual(len(r["top_candidates"]), 5)
        self.assertIn("30-degree", r["fix"])
        self.assertGreater(r["visual_diff"], 0.1)

    def test_motion_direction_reversal_penalty(self):
        fwd = self.res_exact
        rev = self.res_reverse
        self.assertTrue(rev["ok"], rev.get("error"))
        self.assertLessEqual(abs(rev["best_frame_idx"] - OFFSET), 1)
        # same frame visually, but the outgoing motion is reversed
        self.assertLess(rev["visual_diff"], 0.02)
        self.assertLess(rev["motion_cosine"], -0.5)
        self.assertGreater(rev["motion_dir_delta_deg"], 120.0)
        self.assertGreater(rev["motion_penalty"], 0.9)
        self.assertGreater(rev["composite_error"], fwd["composite_error"])
        self.assertFalse(rev["within_tolerance"])
        self.assertEqual(rev["recommended_action"], O.ACTION_FALLBACK)

    def test_stdlib_fallback_matches_numpy(self):
        np_res, py_res = self.res_exact, self.res_stdlib
        self.assertEqual(py_res["implementation"], "stdlib")
        self.assertTrue(py_res["ok"], py_res.get("error"))
        self.assertEqual(py_res["best_frame_idx"], np_res["best_frame_idx"])
        self.assertAlmostEqual(py_res["composite_error"],
                               np_res["composite_error"], places=3)
        self.assertTrue(py_res["within_tolerance"])
        self.assertEqual(py_res["recommended_action"], O.ACTION_HARD_CUT)

    def test_top_n_and_step_options(self):
        r = O.match_overlap_frame(
            prev_clip=str(self.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(self.exact),
            options={"top_n": 3, "step_frames": 2, "search_start_s": 2.0,
                     "search_end_s": 3.0, "include_all_scores": True})
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(len(r["top_candidates"]), 3)
        self.assertLess(r["best_frame_idx"] % 2, 2)
        self.assertGreater(r["frames_scanned"], 0)
        self.assertEqual(len(r["all_candidates"]), r["frames_scanned"])
        self.assertTrue(2.0 <= r["best_time_s"] <= 3.0)

    def test_invalid_inputs_return_errors(self):
        missing = O.match_overlap_frame(
            prev_clip=str(self.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip="/nonexistent/next.mp4")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"], "next_clip_missing")
        no_prev = O.match_overlap_frame(next_clip=str(self.exact))
        self.assertFalse(no_prev["ok"])
        self.assertEqual(no_prev["error"], "prev_reference_required")
        no_cut = O.match_overlap_frame(
            prev_clip=str(self.prev), next_clip=str(self.exact))
        self.assertFalse(no_cut["ok"])
        self.assertEqual(no_cut["error"], "prev_cut_out_s_required")
        with self.assertRaises(ValueError):
            O.match_overlap_frame(
                prev_clip=str(self.prev), prev_cut_out_s=CUT_OUT_S,
                next_clip=str(self.exact),
                options={"search_start_s": 3.0, "search_end_s": 2.0})

    def test_extract_overlap_seed_writes_png_and_prev_frame_mode(self):
        out = Path(self._td.name) / "seed.png"
        res = O.extract_overlap_seed(str(self.prev), CUT_OUT_S,
                                     overlap_s=2.5, out_path=str(out))
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["schema"], "overlap-seed/1")
        self.assertEqual(res["seed_frame_index"], SEED_IDX)
        self.assertAlmostEqual(res["seed_time_s"], 3.5, delta=1e-3)
        self.assertTrue(res["overlap_within_rule"])
        self.assertTrue(res["written"])
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

        # extract the actual cut_out frame (cut 8.5 - 2.5 = 6.0 s) for the
        # prev_frame + prev_motion_vec reference mode
        cut_png = Path(self._td.name) / "cutout.png"
        cut = O.extract_overlap_seed(str(self.prev), CUT_OUT_S + 2.5,
                                     overlap_s=2.5, out_path=str(cut_png))
        self.assertTrue(cut["ok"], cut.get("error"))
        self.assertEqual(cut["seed_frame_index"], CUT_IDX)
        # world moves right ~0.43 px/frame at 160 px width (source px)
        r = O.match_overlap_frame(
            prev_frame=str(cut_png), prev_motion_vec=[0.43, 0.04],
            next_clip=str(self.exact))
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["prev_motion_vector"]["source"],
                         "provided_source_px")
        self.assertLessEqual(abs(r["best_frame_idx"] - OFFSET), 1)
        self.assertTrue(r["within_tolerance"])
        # without prev_motion_vec the motion term is skipped, still matches
        r2 = O.match_overlap_frame(prev_frame=str(cut_png),
                                   next_clip=str(self.exact))
        self.assertTrue(r2["ok"], r2.get("error"))
        self.assertEqual(r2["motion_note"], "no_prev_motion")
        self.assertFalse(r2["motion_included"])
        self.assertLessEqual(abs(r2["best_frame_idx"] - OFFSET), 1)
        self.assertTrue(r2["within_tolerance"])

    def test_extract_seed_errors_and_rule_flag(self):
        before = O.extract_overlap_seed(str(self.prev), 1.0, overlap_s=2.5)
        self.assertFalse(before["ok"])
        self.assertEqual(before["error"], "seed_before_clip_start")
        missing = O.extract_overlap_seed("/nonexistent/clip.mp4", 6.0)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"], "clip_missing")
        wide = Path(self._td.name) / "wide.png"
        long_overlap = O.extract_overlap_seed(str(self.prev), 6.0,
                                              overlap_s=3.5,
                                              out_path=str(wide))
        self.assertTrue(long_overlap["ok"], long_overlap.get("error"))
        self.assertFalse(long_overlap["overlap_within_rule"])

    def test_cli_smoke(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "overlap_match.py"), "match",
             "--prev-clip", str(self.prev), "--prev-cut-out-s", str(CUT_OUT_S),
             "--next-clip", str(self.exact), "--top-n", "3"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["recommended_action"], O.ACTION_HARD_CUT)
        self.assertEqual(len(data["top_candidates"]), 3)

    def test_pipeline_and_server_wiring(self):
        import pipeline as P
        res = P.match_overlap_frame_check(
            prev_clip=str(self.prev), prev_cut_out_s=CUT_OUT_S,
            next_clip=str(self.exact))
        self.assertEqual(res["schema"], "overlap-match/1")
        self.assertTrue(res["ok"])
        seed = P.extract_overlap_seed_check(
            clip=str(self.prev), cut_out_s=CUT_OUT_S,
            out_path=str(Path(self._td.name) / "p_seed.png"))
        self.assertEqual(seed["schema"], "overlap-seed/1")
        self.assertTrue(seed["ok"])
        with self.assertRaises(ValueError):
            P.match_overlap_frame_check(None, str(self.exact), CUT_OUT_S)
        with self.assertRaises(ValueError):
            P.extract_overlap_seed_check(None, 6.0)

        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            for name in ("match_overlap_frame_check",
                         "extract_overlap_seed_check",
                         "hangul_viseme_prompt_check"):
                self.assertIn(name, names)
                tool = next(t for t in tools if t.name == name)
                self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool("match_overlap_frame_check", {
                "prev_clip": str(self.prev),
                "prev_cut_out_s": CUT_OUT_S,
                "next_clip": str(self.exact), "options": {"top_n": 2}})
            body = call.structured_content
            self.assertEqual(body["schema"], "overlap-match/1")
            self.assertTrue(body["ok"])
            seed_call = await mcp_server.mcp.call_tool(
                "extract_overlap_seed_check", {
                    "clip": str(self.prev), "cut_out_s": CUT_OUT_S,
                    "out_path": str(Path(self._td.name) / "mcp_seed.png")})
            self.assertTrue(seed_call.structured_content["ok"])

        asyncio.run(run())


# =====================================================================
# real pilot baseline (read-only, skipped in CI when files are absent)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestRealPilotBaseline(unittest.TestCase):
    def test_c01_raw_c02_raw_baseline(self):
        if not (C01_RAW.is_file() and C02_RAW.is_file()):
            self.skipTest("pilot_v5 c01_raw/c02_raw not found")
        before = (C01_RAW.stat().st_size, C02_RAW.stat().st_size)
        # old pilot: C01 used raw f60-f160 -> cut_out at f160 = 6.6667 s;
        # C02 was seeded from C01 LAST frame (not -2.5 s), so this is the
        # real baseline that SHOULD fail the epsilon tolerance.
        res = O.match_overlap_frame(
            prev_clip=str(C01_RAW), prev_cut_out_s=160.0 / 24.0,
            next_clip=str(C02_RAW))
        after = (C01_RAW.stat().st_size, C02_RAW.stat().st_size)
        self.assertEqual(before, after)
        self.assertTrue(res["ok"], res.get("error"))
        json.dumps(res)
        self.assertEqual(res["fps"], 24.0)
        self.assertEqual(res["frames_scanned"], 41)
        self.assertGreaterEqual(len(res["top_candidates"]), 3)
        self.assertFalse(res["within_tolerance"])
        self.assertEqual(res["recommended_action"], O.ACTION_FALLBACK)
        self.assertGreater(res["composite_error"],
                           O.DEFAULT_TOLERANCE_EPSILON)
        # documented baseline (see README / task report)
        print("\n[real baseline c01_raw f160 -> c02_raw]",
              json.dumps({k: res[k] for k in (
                  "best_frame_idx", "best_time_s", "composite_error",
                  "visual_diff", "edge_diff", "bg_shift_px",
                  "motion_dir_delta_deg", "motion_cosine", "within_tolerance",
                  "recommended_action")}, ensure_ascii=False))

    def test_c01_raw_seed_extraction(self):
        if not C01_RAW.is_file():
            self.skipTest("pilot_v5 c01_raw not found")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c02_seed_2.5s.png"
            res = O.extract_overlap_seed(str(C01_RAW), 160.0 / 24.0,
                                         overlap_s=2.5, out_path=str(out))
            self.assertTrue(res["ok"], res.get("error"))
            self.assertEqual(res["seed_frame_index"], 100)
            self.assertAlmostEqual(res["seed_time_s"], 100.0 / 24.0, delta=1e-3)
            self.assertTrue(res["overlap_within_rule"])
            self.assertTrue(out.is_file())
            self.assertGreater(out.stat().st_size, 1000)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
