#!/usr/bin/env python3
"""Unit + fixture tests for motion_qa.py (ported MIT metrics, stdlib + ffmpeg).

Run from anywhere:

    python3 tests/test_motion_qa.py
    python3 -S tests/test_motion_qa.py

Pure-function tests run without ffmpeg; synthetic-clip tests build tiny lavfi
clips with ffmpeg and are skipped when ffmpeg/ffprobe is missing.  The last
groups audit our real 1.0x / 2.0x zombie clips in ``downloads/`` read-only
(skipped when those files are not next to the workspace) and check the
pipeline / MCP server wiring.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import motion_qa as M  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)

DOWNLOADS = Path(__file__).resolve().parents[3] / "downloads"
REAL_1X = DOWNLOADS / "alley-zombie-8arts-blade-v2-15s.mp4"
REAL_2X = DOWNLOADS / "alley-zombie-v2-2x-speed-test.mp4"


def _ff(*args, timeout=120):
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True,
                   timeout=timeout, capture_output=True)


def _curve(duration_s, fps, fn):
    """Synthetic tblend-style curve: ts = i / fps for i in 0..n-1, dur == n/fps."""
    n = int(round(duration_s * fps))
    ts = [i / fps for i in range(n)]
    return ts, [float(fn(t)) for t in ts]


# =====================================================================
# pure functions (no ffmpeg)
# =====================================================================

class TestAttributionAndConstants(unittest.TestCase):
    def test_mit_attribution_header(self):
        doc = M.__doc__ or ""
        for needle in ("h3-combat-impact", "MIT License",
                       "Copyright (c) 2026 ayase0307",
                       "https://github.com/ayase0307/h3-combat-impact",
                       "scripts/measure_motion.py", "scripts/seam_check.py",
                       "scripts/measure_sharpness.py"):
            self.assertIn(needle, doc)
        a = M.ATTRIBUTION
        self.assertEqual(a["source"], "ayase0307/h3-combat-impact")
        self.assertEqual(a["license"], "MIT")
        self.assertEqual(a["copyright"], "Copyright (c) 2026 ayase0307")
        self.assertEqual(len(a["scripts"]), 3)
        self.assertIn("MIT", a["license"])

    def test_thresholds_match_brief_and_upstream(self):
        self.assertEqual(M.END_STALL_RATIO, 0.60)
        self.assertEqual(M.OPENING_WEAK_RATIO, 0.50)
        self.assertEqual(M.LOW_MOTION_MAX_S, 0.80)
        self.assertEqual(M.LOW_MOTION_FRACTION, 0.35)
        self.assertEqual(M.PEAK_FACTOR, 1.80)
        self.assertEqual(M.PEAK_COUNT_MIN, 4)
        self.assertEqual(M.OVERALL_STATIC_MIN, 14.0)
        self.assertEqual(M.OPENING_WINDOW_S, 0.8)
        self.assertEqual(M.ENDING_WINDOW_S, 2.0)
        self.assertEqual(M.FOOTPLANT_BORDER_MIN, 18.5)
        self.assertEqual(M.FOOTPLANT_RATIO_MIN, 1.35)
        self.assertEqual(M.FOOTPLANT_MIN_S, 1.0)
        self.assertEqual(M.SEAM_DEAD_RATIO, 0.50)
        self.assertEqual(M.SEAM_WEAK_RATIO, 0.70)
        self.assertEqual(M.SEAM_WINDOW_FRAMES, 8)
        self.assertEqual(M.SHARPNESS_FPS, 2.0)

    def test_schema_and_skip_class(self):
        self.assertEqual(M.SCHEMA, "motion-qa/1")
        self.assertEqual(M.SEAM_SCHEMA, "motion-qa-seam/1")
        self.assertTrue(issubclass(M.MotionQASkip, Exception))


class TestNormaliseTo24(unittest.TestCase):
    def test_24fps_unchanged(self):
        self.assertEqual(M.normalise_to_24(20.0, 24.0), 20.0)
        self.assertEqual(M.normalise_to_24(20.0, 24.4), 20.0)  # abs < 0.5

    def test_higher_fps_scaled_up(self):
        self.assertAlmostEqual(M.normalise_to_24(24.52, 30.0), 30.65, places=2)
        self.assertAlmostEqual(M.normalise_to_24(14.06, 30.0), 17.575, places=2)
        self.assertAlmostEqual(M.normalise_to_24(10.0, 60.0), 25.0, places=6)

    def test_invalid_fps_unchanged(self):
        self.assertEqual(M.normalise_to_24(5.0, 0.0), 5.0)
        self.assertEqual(M.normalise_to_24(5.0, -1.0), 5.0)


class TestLongestLow(unittest.TestCase):
    def test_longest_run_and_start(self):
        ts = [float(i) for i in range(8)]
        ys = [10, 10, 2, 2, 2, 10, 2, 2]
        res = M.longest_low(ts, ys, 5.0)
        self.assertEqual(res["span_s"], 2.0)   # last_t - first_t = 4 - 2
        self.assertEqual(res["start_s"], 2.0)

    def test_no_low_samples(self):
        res = M.longest_low([0.0, 1.0, 2.0], [9.0, 9.0, 9.0], 5.0)
        self.assertEqual(res["span_s"], 0.0)


class TestAnalyseCurve(unittest.TestCase):
    def test_end_stall_and_dead_zone(self):
        spikes = {1.0, 2.5, 4.0, 5.5}

        def fn(t):
            if t >= 8.0:
                return 5.0
            return 45.0 if round(t, 3) in spikes else 20.0

        ts, ys = _curve(10.0, 24.0, fn)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(r["ok"])
        self.assertTrue(r["end_stall"])
        self.assertFalse(r["opening_weak"])
        # mid = [0.8, 8.0): 172 samples, 4 spikes at 45 -> mean 20.5814
        mid = (172 * 20.0 + 4 * 25.0) / 172.0
        self.assertAlmostEqual(r["end_ratio"], 5.0 / mid, places=3)
        self.assertAlmostEqual(r["opening_ratio"], 20.0 / mid, places=3)
        self.assertAlmostEqual(r["opening_ratio"], 0.972, delta=0.002)
        self.assertGreater(r["low_motion_span_s"], 0.8)
        self.assertTrue(r["low_motion_dead_zone"])
        self.assertAlmostEqual(r["low_motion_at_s"], 8.0, places=2)
        self.assertEqual(r["peaks_raw"], 4)
        self.assertEqual(r["peak_count"], 4)  # 24 fps -> unchanged
        self.assertFalse(r["few_motion_peaks"])
        self.assertFalse(r["overall_too_static"])
        self.assertFalse(r["short_clip"])
        self.assertEqual(sorted(r["flags"]),
                         ["end_stall", "low_motion_dead_zone"])

    def test_opening_weak_and_borderline_low_span(self):
        ts, ys = _curve(8.0, 24.0, lambda t: 5.0 if t < 0.8 else 20.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(r["opening_weak"])
        self.assertFalse(r["end_stall"])
        self.assertAlmostEqual(r["opening_ratio"], 0.25, places=3)
        self.assertAlmostEqual(r["end_ratio"], 1.0, places=3)
        # opening run spans 0.0 .. 0.7917 s -> 0.7917 s, just under 0.8 s
        self.assertLessEqual(r["low_motion_span_s"], 0.8)
        self.assertFalse(r["low_motion_dead_zone"])
        self.assertTrue(r["few_motion_peaks"])
        self.assertEqual(r["peak_count"], 0)
        self.assertEqual(sorted(r["flags"]),
                         ["few_motion_peaks", "opening_stall", "opening_weak"])
        # the 0.8 s low-motion warmup is flagged for a hard-cut head trim
        self.assertTrue(r["opening_stall"])
        self.assertEqual(r["opening_stall_frames"], 20)
        self.assertAlmostEqual(r["recommended_head_trim_s"], 0.833, places=3)

    def test_constant_motion_only_few_peaks(self):
        ts, ys = _curve(6.0, 24.0, lambda t: 20.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertEqual(r["flags"], ["few_motion_peaks"])
        self.assertAlmostEqual(r["end_ratio"], 1.0, places=3)
        self.assertAlmostEqual(r["opening_ratio"], 1.0, places=3)
        self.assertEqual(r["low_motion_span_s"], 0.0)
        self.assertFalse(r["overall_too_static"])

    def test_overall_too_static(self):
        ts, ys = _curve(6.0, 24.0, lambda t: 10.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(r["overall_too_static"])
        self.assertAlmostEqual(r["overall_24fps"], 10.0, places=3)
        self.assertEqual(sorted(r["flags"]),
                         ["few_motion_peaks", "overall_too_static"])
        self.assertFalse(r["end_stall"])
        self.assertFalse(r["opening_weak"])

    def test_30fps_normalisation_and_peak_scaling(self):
        spikes = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0}

        def fn(t):
            return 40.0 if round(t, 3) in spikes else 16.0

        ts, ys = _curve(8.0, 30.0, fn)
        r = M.analyse_curve(ts, ys, fps=30.0, include_curve=False)
        self.assertEqual(r["fps"], 30.0)
        self.assertEqual(r["peaks_raw"], 7)
        self.assertEqual(r["peak_count"], 6)  # round(7 * 24 / 30)
        overall = (240 * 16.0 + 7 * 24.0) / 240
        self.assertAlmostEqual(r["overall"], overall, places=2)
        self.assertAlmostEqual(r["overall_24fps"], overall * 30.0 / 24.0,
                               places=2)
        self.assertAlmostEqual(r["opening_24fps"], 16.0 * 30.0 / 24.0,
                               places=2)
        self.assertFalse(r["end_stall"])

    def test_motion_curve_24fps_payload(self):
        ts, ys = _curve(4.0, 30.0, lambda t: 20.0)
        r = M.analyse_curve(ts, ys, fps=30.0, include_curve=True)
        curve = r["motion_curve_24fps"]
        self.assertEqual(len(curve["t_s"]), len(ys))
        self.assertEqual(len(curve["motion"]), len(ys))
        self.assertAlmostEqual(curve["motion"][0], 25.0, places=2)  # 20*30/24
        self.assertEqual(curve["t_s"], sorted(curve["t_s"]))
        r2 = M.analyse_curve(ts, ys, fps=30.0, include_curve=False)
        self.assertNotIn("motion_curve_24fps", r2)

    def test_short_clip_ratios_undefined(self):
        ts, ys = _curve(1.0, 24.0, lambda t: 20.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(r["short_clip"])
        self.assertIsNone(r["opening_ratio"])
        self.assertIsNone(r["end_ratio"])
        self.assertFalse(r["opening_weak"])
        self.assertFalse(r["end_stall"])

    def test_pulldown_flag(self):
        ts, ys = _curve(4.0, 24.0, lambda t: 20.0)
        r = M.analyse_curve(ts, ys, fps=24.0, pulldown=True,
                            include_curve=False)
        self.assertTrue(r["pulldown"])
        self.assertIn("pulldown", r["flags"])

    def test_threshold_overrides(self):
        ts, ys = _curve(10.0, 24.0, lambda t: 5.0 if t >= 8.0 else 20.0)
        strict = M.analyse_curve(ts, ys, fps=24.0, end_stall_ratio=0.30,
                                 include_curve=False)
        loose = M.analyse_curve(ts, ys, fps=24.0, end_stall_ratio=0.20,
                                include_curve=False)
        self.assertTrue(strict["end_stall"])
        self.assertFalse(loose["end_stall"])
        self.assertEqual(strict["thresholds"]["end_stall_ratio"], 0.30)

    def test_too_few_samples(self):
        r = M.analyse_curve([0.1, 0.2, 0.3], [1.0, 2.0, 3.0], fps=24.0)
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "too_few_samples")


class TestOverallStaticSuppression(unittest.TestCase):
    """overall_too_static false-positive guard for continuous / low-cut I2V chains."""

    def _continuous(self):
        # 5 s @24fps: low overall (~8.3 < 14) with 4 smooth non-cut peaks (16)
        def fn(t):
            return 16.0 if (0.95 <= t <= 1.05 or 2.9 <= t <= 3.05) else 8.0
        return _curve(5.0, 24.0, fn)

    def test_continuous_shot_no_cut_jumps_suppressed(self):
        ts, ys = self._continuous()
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(r["overall_too_static_raw"])
        self.assertTrue(r["overall_too_static_suppressed"])
        self.assertFalse(r["overall_too_static"])
        self.assertEqual(r["overall_static_note"], "continuous_shot_no_cut_jumps")
        self.assertEqual(r["cut_spike_count"], 0)
        self.assertIsNone(r["scene_cut_count"])
        self.assertGreaterEqual(r["peak_count"], 2)
        self.assertFalse(r["end_stall"])
        self.assertEqual(r["low_motion_span_s"], 0.0)
        self.assertNotIn("overall_too_static", r["flags"])

    def test_cut_spike_clip_stays_flagged(self):
        # 4 discrete hard-cut spikes (like the v2 T2V 15 s baseline) -> stays flagged
        spikes = {1.0, 2.0, 3.0, 4.0}
        ts, ys = _curve(5.0, 24.0,
                        lambda t: 45.0 if round(t, 3) in spikes else 10.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertGreaterEqual(r["cut_spike_count"], 4)
        self.assertTrue(r["overall_too_static_raw"])
        self.assertFalse(r["overall_too_static_suppressed"])
        self.assertTrue(r["overall_too_static"])
        self.assertIsNone(r["overall_static_note"])
        self.assertIn("overall_too_static", r["flags"])

    def test_end_stall_or_low_span_blocks_suppression(self):
        # no cut spikes, low overall, but ending stalls -> still flagged
        def fn(t):
            if 0.95 <= t <= 1.05 or 1.9 <= t <= 2.05:
                return 16.0
            return 1.0 if t >= 3.0 else 8.0
        ts, ys = _curve(5.0, 24.0, fn)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertEqual(r["cut_spike_count"], 0)
        self.assertTrue(r["end_stall"])
        self.assertGreater(r["low_motion_span_s"], 0.0)
        self.assertFalse(r["overall_too_static_suppressed"])
        self.assertTrue(r["overall_too_static"])

    def test_scene_cut_count_option_overrides_curve_estimate(self):
        ts, ys = self._continuous()
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False,
                            scene_cut_count=3)
        self.assertEqual(r["scene_cut_count"], 3)
        self.assertTrue(r["overall_too_static"])
        self.assertFalse(r["overall_too_static_suppressed"])
        spikes = {1.0, 2.0, 3.0, 4.0}
        ts2, ys2 = _curve(5.0, 24.0,
                          lambda t: 45.0 if round(t, 3) in spikes else 10.0)
        r2 = M.analyse_curve(ts2, ys2, fps=24.0, include_curve=False,
                             scene_cut_count=0)
        self.assertEqual(r2["scene_cut_count"], 0)
        self.assertTrue(r2["overall_too_static_suppressed"])
        self.assertEqual(r2["overall_static_note"],
                         "continuous_shot_no_cut_jumps")

    def test_few_peaks_still_flagged(self):
        # constant low motion (<2 peaks) is still genuinely static
        ts, ys = _curve(6.0, 24.0, lambda t: 10.0)
        r = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertLess(r["peak_count"], 2)
        self.assertFalse(r["overall_too_static_suppressed"])
        self.assertTrue(r["overall_too_static"])


class TestOpeningStall(unittest.TestCase):
    """opening_stall_frames / recommended_head_trim_s — hard-cut the I2V warmup lead."""

    def test_low_motion_warmup_frames_and_trim_seconds(self):
        ts, ys = _curve(4.0, 24.0, lambda t: 2.0 if t < 0.5 else 20.0)
        r = M.detect_opening_stall(ts, ys, fps=24.0)
        self.assertEqual(r["opening_stall_frames"], 12)
        self.assertAlmostEqual(r["recommended_head_trim_s"], 0.5, places=3)
        self.assertFalse(r["opening_stall_capped"])
        self.assertAlmostEqual(r["opening_stall_threshold"],
                               M.OPENING_STALL_FRACTION * 20.0, places=3)
        out = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertTrue(out["opening_stall"])
        self.assertIn("opening_stall", out["flags"])
        self.assertEqual(out["opening_stall_frames"], 12)
        self.assertAlmostEqual(out["recommended_head_trim_s"], 0.5, places=3)

    def test_already_active_clip_needs_no_trim(self):
        ts, ys = _curve(4.0, 24.0, lambda t: 20.0)
        r = M.detect_opening_stall(ts, ys, fps=24.0)
        self.assertEqual(r["opening_stall_frames"], 0)
        self.assertEqual(r["recommended_head_trim_s"], 0.0)
        out = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertFalse(out["opening_stall"])
        self.assertEqual(out["recommended_head_trim_s"], 0.0)
        self.assertNotIn("opening_stall", out["flags"])
        # already moving at frame 1 (above threshold) -> 0 even with later calm
        ts2, ys2 = _curve(4.0, 24.0, lambda t: 20.0 if t < 0.1 else 8.0)
        r2 = M.detect_opening_stall(ts2, ys2, fps=24.0)
        self.assertEqual(r2["opening_stall_frames"], 0)
        self.assertEqual(r2["recommended_head_trim_s"], 0.0)

    def test_warmup_trim_is_capped_at_1_5_s(self):
        # 2 s low warmup then 3 s active (median = active motion 20)
        ts, ys = _curve(5.0, 24.0, lambda t: 1.0 if t < 2.0 else 20.0)
        r = M.detect_opening_stall(ts, ys, fps=24.0)
        self.assertEqual(r["opening_stall_frames"], 36)  # cap 1.5 s * 24 fps
        self.assertEqual(r["recommended_head_trim_s"], 1.5)
        self.assertTrue(r["opening_stall_capped"])
        # uniform all-still clip: no relative warmup (median == stall value)
        # -> no head trim hint (overall_too_static / few_motion_peaks cover it)
        ts3, ys3 = _curve(4.0, 24.0, lambda t: 1.0)
        r3 = M.detect_opening_stall(ts3, ys3, fps=24.0)
        self.assertEqual(r3["opening_stall_frames"], 0)
        self.assertEqual(r3["recommended_head_trim_s"], 0.0)
        self.assertFalse(r3["opening_stall_capped"])

    def test_single_stray_low_frame_is_not_flagged(self):
        ts, ys = _curve(4.0, 24.0, lambda t: 2.0 if t == 0.0 else 20.0)
        out = M.analyse_curve(ts, ys, fps=24.0, include_curve=False)
        self.assertEqual(out["opening_stall_frames"], 1)
        self.assertFalse(out["opening_stall"])
        self.assertNotIn("opening_stall", out["flags"])

    def test_degenerate_inputs(self):
        r = M.detect_opening_stall([], [])
        self.assertEqual(r["opening_stall_frames"], 0)
        self.assertEqual(r["recommended_head_trim_s"], 0.0)


class TestParseCurveOutput(unittest.TestCase):
    def test_parses_frame_and_yavg_pairs(self):
        text = (
            "frame:0    pts:512     pts_time:0.0416667\n"
            "lavfi.signalstats.YAVG=3.11833\n"
            "frame:1    pts:1024    pts_time:0.0833333\n"
            "lavfi.signalstats.YAVG=2.41111\n"
            "frame:2    pts:1536    pts_time:0.125\n"
            "lavfi.signalstats.YAVG=2.95771\n"
        )
        ts, ys = M.parse_curve_output(text)
        self.assertEqual(len(ts), 3)
        self.assertEqual(len(ys), 3)
        self.assertAlmostEqual(ts[0], 0.0416667, places=5)
        self.assertAlmostEqual(ys[1], 2.41111, places=4)

    def test_skips_malformed_and_orphan_lines(self):
        text = ("lavfi.signalstats.YAVG=9.0\n"
                "frame:0 pts_time:abc\nlavfi.signalstats.YAVG=5.0\n"
                "frame:1 pts_time:0.5\nlavfi.signalstats.YAVG=nan\n"
                "frame:2 pts_time:1.0\nlavfi.signalstats.YAVG=4.0\n")
        ts, ys = M.parse_curve_output(text)
        self.assertEqual(ts, [1.0])
        self.assertEqual(ys, [4.0])
        self.assertEqual(M.parse_curve_output(""), ([], []))


class TestSeamPure(unittest.TestCase):
    def test_dead_weak_pass_ratios(self):
        base = [4.0] * 20
        tail = [4.0] * 20
        dead = M.analyse_seam_window(base + [1.0] + tail, 20)
        self.assertEqual(dead["verdict"], "dead")
        self.assertTrue(dead["dead_seam"])
        # boundary diff < 0.85 x B's own first transitions -> duplicated head frame
        self.assertTrue(dead["duplicate_head_frame"])
        self.assertEqual(dead["recommended_drop_frames"], 1)
        self.assertEqual(dead["flags"], ["dead_seam", "duplicate_head_frame"])
        self.assertAlmostEqual(dead["ratio"], 0.25, places=3)
        weak = M.analyse_seam_window(base + [2.4] + tail, 20)
        self.assertEqual(weak["verdict"], "weak")
        self.assertTrue(weak["weak_seam"])
        self.assertFalse(weak["dead_seam"])
        self.assertTrue(weak["duplicate_head_frame"])
        self.assertEqual(weak["flags"], ["weak_seam", "duplicate_head_frame"])
        ok = M.analyse_seam_window(base + [4.0] + tail, 20)
        self.assertEqual(ok["verdict"], "pass")
        self.assertFalse(ok["dead_seam"])
        self.assertFalse(ok["weak_seam"])
        self.assertFalse(ok["duplicate_head_frame"])
        self.assertEqual(ok["recommended_drop_frames"], 0)
        self.assertEqual(ok["flags"], [])

    def test_window_excludes_seam_and_clamps_edges(self):
        res = M.analyse_seam_window([1.0] + [4.0] * 20, 0, window=8)
        self.assertEqual(res["window"], [0, 9])
        self.assertEqual(res["n_neighbours"], 8)
        self.assertEqual(res["verdict"], "dead")
        out = M.analyse_seam_window([4.0] * 5, 99)
        self.assertFalse(out["ok"])
        self.assertEqual(out["verdict"], "undefined")
        self.assertEqual(M.seam_verdict(None), "undefined")
        self.assertEqual(M.seam_verdict(0.49), "dead")
        self.assertEqual(M.seam_verdict(0.5), "weak")
        self.assertEqual(M.seam_verdict(0.69), "weak")
        self.assertEqual(M.seam_verdict(0.7), "pass")

    def test_custom_thresholds(self):
        ys = [4.0] * 20 + [1.6] + [4.0] * 20  # ratio 0.4
        r = M.analyse_seam_window(ys, 20, dead_below=0.30, weak_below=0.50)
        self.assertEqual(r["verdict"], "weak")

    def test_no_surrounding_motion_is_undefined(self):
        r = M.analyse_seam_window([0.0] * 30, 15)
        self.assertIsNone(r["ratio"])
        self.assertEqual(r["verdict"], "undefined")
        self.assertFalse(r["dead_seam"])
        self.assertEqual(r["reason"], "no_surrounding_motion")

    def test_detect_duplicate_head_false_when_b_head_matches_seam(self):
        # seam sits at/above B's own first transitions -> continuous motion, no dup
        ys = [5.0] * 10 + [8.0] + [8.5, 9.0, 8.0, 8.2, 8.4, 7.9, 8.1, 8.3] + [8.0] * 10
        r = M.detect_duplicate_head(ys, 10)
        self.assertFalse(r["duplicate_head_frame"])
        self.assertEqual(r["recommended_drop_frames"], 0)
        # a real dip below B's head motion -> duplicate head frame, drop 1
        ys2 = [5.0] * 10 + [2.0] + [8.5, 9.0, 8.0, 8.2, 8.4, 7.9, 8.1, 8.3] + [8.0] * 10
        r2 = M.detect_duplicate_head(ys2, 10)
        self.assertTrue(r2["duplicate_head_frame"])
        self.assertEqual(r2["recommended_drop_frames"], 1)
        self.assertLess(r2["evidence"]["seam_to_b_head_ratio"],
                        M.DUPLICATE_HEAD_VS_B_FACTOR)
        # degenerate inputs never crash / never recommend dropping
        self.assertFalse(M.detect_duplicate_head([], 0)["duplicate_head_frame"])
        self.assertEqual(M.detect_duplicate_head([1.0] * 5, 99)
                         ["recommended_drop_frames"], 0)


class TestLaplacianVariancesPure(unittest.TestCase):
    def test_impulse_known_variance(self):
        # 5x6 frame, all 0 except (row 2, col 2) = 255.
        w, h = 6, 5
        frame = bytearray(w * h)
        frame[2 * w + 2] = 255
        raw = bytes(frame)
        expected = (1020.0 ** 2 + 4 * 255.0 ** 2) / 12.0  # 108375.0
        np_vals = M.laplacian_variances(raw, w, h)  # auto (numpy or stdlib)
        std_vals = M.laplacian_variances(raw, w, h, use_numpy=False)
        self.assertEqual(len(np_vals), 1)
        self.assertAlmostEqual(np_vals[0], expected, places=4)
        self.assertAlmostEqual(std_vals[0], expected, places=4)

    def test_blank_frame_is_zero_and_two_frames(self):
        w, h = 8, 6
        blank = bytes(w * h * 2)
        vals = M.laplacian_variances(blank, w, h, use_numpy=False)
        self.assertEqual(vals, [0.0, 0.0])
        self.assertEqual(M.laplacian_variances(b"", w, h), [])
        self.assertEqual(M.laplacian_variances(bytes(16), 2, 2), [])

    def test_stdlib_matches_numpy_on_texture(self):
        w, h, n = 12, 9, 2
        raw = bytearray()
        for k in range(n):
            for y in range(h):
                for x in range(w):
                    raw.append(((x * 37 + y * 91 + k * 53) % 256) & 0xFF)
        a = M.laplacian_variances(bytes(raw), w, h, use_numpy=False)
        b = M.laplacian_variances(bytes(raw), w, h, use_numpy=True)
        self.assertEqual(len(a), n)
        for va, vb in zip(a, b):
            self.assertAlmostEqual(va, vb, places=6)


class TestOptionsValidation(unittest.TestCase):
    def test_options_must_be_dict(self):
        with self.assertRaises(TypeError):
            M.motion_qa("/nonexistent/x.mp4", options=["bad"])
        with self.assertRaises(TypeError):
            M.check_seam("/nonexistent/a.mp4", "/nonexistent/b.mp4",
                         options="bad")


# =====================================================================
# synthetic clips built with ffmpeg (skipped without ffmpeg)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestSyntheticMotionQA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.clips: dict[str, Path] = {}

        def make(name, *args):
            out = d / f"{name}.mp4"
            _ff(*args, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "16",
                str(out))
            cls.clips[name] = out

        # 6 s steady testsrc2 (moving)
        make("steady", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=6:r=24")
        # 4 s moving + 2 s cloned last frame -> end stall
        make("stall", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=4:r=24",
             "-vf", "tpad=stop_mode=clone:stop_duration=2")
        # sharp vs blurred (2 s, 320x180)
        make("sharp", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=2:r=24")
        make("blur", "-i", str(cls.clips["sharp"]), "-vf", "boxblur=10:1")
        # border-only flicker (moving outer 18% bands, static centre) -> slide
        make("slide", "-f", "lavfi",
             "-i", "color=c=black:s=320x180:d=3:r=24",
             "-vf", "geq=lum='if(lt(X,W*0.18)+gt(X,W*0.82), "
                    "if(eq(mod(N,2),0),235,16), 40)':cb=128:cr=128")
        # whole-frame flicker -> border and centre move equally (no slide)
        make("fullflick", "-f", "lavfi",
             "-i", "color=c=black:s=320x180:d=3:r=24",
             "-vf", "geq=lum='if(eq(mod(N,2),0),235,16)':cb=128:cr=128")
        # seam fixtures: 2 s testsrc2 source split into 24-frame pieces
        src = d / "src.mp4"
        _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=2",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "14", str(src))
        for name, sel in (("A", "trim=end_frame=24"),
                          ("B_pass", "trim=start_frame=24"),
                          ("B_dead", "trim=start_frame=23")):
            out = d / f"{name}.mp4"
            _ff("-i", str(src), "-vf", f"{sel},setpts=PTS-STARTPTS",
                "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "14",
                str(out))
            cls.clips[name] = out

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # --- report ---------------------------------------------------------

    def test_steady_clip_report_schema(self):
        res = M.motion_qa(self.clips["steady"], {"include_curve": False})
        self.assertEqual(res["schema"], "motion-qa/1")
        self.assertEqual(res["tool"], "film-pipeline")
        self.assertEqual(res["paid_calls"], 0)
        self.assertTrue(res["ok"])
        self.assertTrue(res["exists"])
        self.assertEqual(res["attribution"]["license"], "MIT")
        self.assertEqual(res["attribution"]["copyright"],
                         "Copyright (c) 2026 ayase0307")
        self.assertFalse(res["end_stall"])
        self.assertFalse(res["opening_weak"])
        self.assertAlmostEqual(res["duration_s"], 6.0, delta=0.15)
        self.assertAlmostEqual(res["fps"], 24.0, delta=0.5)
        self.assertFalse(res["pulldown"])
        self.assertIsInstance(res["peak_count"], int)
        self.assertEqual(res["flags"], [a["code"] for a in res["advisories"]])
        self.assertTrue(res["footplant_slide"]["heuristic"])
        self.assertFalse(res["footplant_slide"]["detected"])
        self.assertTrue(res["sharpness"]["available"])
        self.assertGreater(res["sharpness"]["median"], 0)
        self.assertNotIn("motion_curve_24fps", res)
        json.dumps(res)  # JSON-serialisable

    def test_stall_clip_end_stall_and_dead_zone(self):
        res = M.motion_qa(self.clips["stall"],
                          {"include_curve": False, "sharpness": False})
        self.assertTrue(res["ok"])
        self.assertTrue(res["end_stall"])
        self.assertLess(res["end_ratio"], 0.6)
        self.assertGreater(res["low_motion_span_s"], 0.8)
        self.assertTrue(res["low_motion_dead_zone"])
        codes = {a["code"] for a in res["advisories"]}
        self.assertIn("end_stall", codes)
        self.assertIn("low_motion_dead_zone", codes)
        self.assertIn("end_stall", res["flags"])
        # the steady clip must not stall
        steady = M.motion_qa(self.clips["steady"],
                             {"include_curve": False, "sharpness": False,
                              "footplant": False})
        self.assertFalse(steady["end_stall"])
        self.assertGreater(steady["end_ratio"], 0.6)

    def test_include_curve_and_subpass_toggles(self):
        res = M.motion_qa(self.clips["steady"], {
            "include_curve": True, "footplant": False, "sharpness": False})
        curve = res["motion_curve_24fps"]
        self.assertEqual(len(curve["t_s"]), len(curve["motion"]))
        self.assertGreater(len(curve["t_s"]), 100)
        self.assertFalse(res["footplant_slide"]["available"])
        self.assertEqual(res["footplant_slide"]["reason"], "disabled")
        self.assertFalse(res["footplant_slide"]["detected"])
        self.assertFalse(res["sharpness"]["available"])
        self.assertEqual(res["sharpness"]["reason"], "disabled")

    def test_one_decode_and_subpass_branches(self):
        import ffmpeg_shared

        class Counting:
            def __init__(self):
                self.calls = []

            def _rec(self, args, kwargs):
                cmd = args[0] if args else kwargs.get("args")
                self.calls.append([str(c) for c in cmd])

            def run(self, *args, **kwargs):
                self._rec(args, kwargs)
                return subprocess.run(*args, **kwargs)

            def Popen(self, *args, **kwargs):
                self._rec(args, kwargs)
                return subprocess.Popen(*args, **kwargs)

            def __getattr__(self, name):
                return getattr(subprocess, name)

        def count(fn):
            w = Counting()
            saved = [(m, m.subprocess) for m in (M, ffmpeg_shared)]
            M.subprocess = ffmpeg_shared.subprocess = w
            try:
                res = fn()
            finally:
                for m, sp in saved:
                    m.subprocess = sp
            ffm = [c for c in w.calls
                   if Path(c[0]).name.startswith("ffmpeg")]
            return res, ffm

        def graph(cmd):
            key = "-filter_complex" if "-filter_complex" in cmd else "-vf"
            return cmd[cmd.index(key) + 1] if key in cmd else ""

        # default: curve + 3 footplant crops + sharpness in ONE ffmpeg run
        res, ffm = count(lambda: M.motion_qa(
            self.clips["steady"], {"include_curve": False}))
        self.assertEqual(len(ffm), 1)
        g = graph(ffm[0])
        self.assertIn("split=5", g)
        self.assertIn("crop=iw*0.18", g)
        self.assertIn("fps=2,format=gray", g)
        self.assertTrue(res["footplant_slide"]["available"])
        self.assertTrue(res["sharpness"]["available"])

        # disabled sub-passes add NO branch: one curve branch only
        res2, ffm2 = count(lambda: M.motion_qa(
            self.clips["steady"],
            {"include_curve": False, "footplant": False,
             "sharpness": False}))
        self.assertEqual(len(ffm2), 1)
        g2 = graph(ffm2[0])
        self.assertNotIn("crop=", g2)
        self.assertNotIn("fps=2", g2)
        self.assertNotIn("split=", g2)
        self.assertFalse(res2["footplant_slide"]["available"])
        self.assertFalse(res2["sharpness"]["available"])
        self.assertEqual(res2["footplant_slide"]["reason"], "disabled")
        self.assertEqual(res2["sharpness"]["reason"], "disabled")
        self.assertTrue(res2["ok"])

    def test_report_error_paths(self):
        missing = M.motion_qa("/nonexistent/nope.mp4")
        self.assertFalse(missing["exists"])
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"], "video_file_missing")
        self.assertEqual(missing["flags"], [])
        self.assertEqual(missing["advisories"], [])

    # --- sharpness ------------------------------------------------------

    def test_sharpness_sharp_vs_blur_and_stdlib_parity(self):
        sharp = M.measure_sharpness(self.clips["sharp"])
        blur = M.measure_sharpness(self.clips["blur"])
        sharp_std = M.measure_sharpness(self.clips["sharp"], use_numpy=False)
        blur_std = M.measure_sharpness(self.clips["blur"], use_numpy=False)
        self.assertTrue(sharp["available"])
        self.assertGreater(sharp["median"], 100)
        self.assertLess(blur["median"], 30)
        self.assertGreater(sharp["median"], blur["median"] * 5)
        self.assertEqual(sharp["frames"], 4)
        self.assertEqual(sharp["n"], 4)
        has_numpy = M._load_numpy() is not None
        self.assertEqual(sharp["implementation"],
                         "numpy" if has_numpy else "stdlib")
        self.assertEqual(sharp_std["implementation"], "stdlib")
        # 320 px source equals the stdlib cap -> same native values
        self.assertFalse(sharp_std["downscaled"])
        self.assertAlmostEqual(sharp_std["median"], sharp["median"], places=1)
        self.assertAlmostEqual(blur_std["median"], blur["median"], places=1)

    def test_sharpness_forced_downscale_and_missing(self):
        res = M.measure_sharpness(self.clips["sharp"], use_numpy=False,
                                  scale_width=160)
        self.assertTrue(res["downscaled"])
        self.assertEqual(res["width"], 160)
        self.assertEqual(res["source_width"], 320)
        self.assertEqual(res["implementation"], "stdlib")
        with self.assertRaises(M.MotionQASkip):
            M.measure_sharpness(self.clips["sharp"],
                                ffmpeg="/nonexistent/ffmpeg-xyz")

    # --- footplant heuristic ---------------------------------------------

    def test_footplant_slide_heuristic(self):
        slide = M.detect_ground_slide(self.clips["slide"])
        self.assertTrue(slide["detected"])
        self.assertTrue(slide["heuristic"])
        self.assertTrue(slide["spans"])
        self.assertTrue(slide["slide_seconds"])
        self.assertGreaterEqual(slide["max_border"], M.FOOTPLANT_BORDER_MIN)
        self.assertGreaterEqual(slide["max_ratio"], M.FOOTPLANT_RATIO_MIN)
        span = slide["spans"][0]
        self.assertEqual(span["start_s"], 0)
        self.assertGreaterEqual(span["seconds"], 1.0)
        self.assertEqual(len(slide["per_second"]), 3)
        control = M.detect_ground_slide(self.clips["fullflick"])
        self.assertTrue(control["available"])
        self.assertFalse(control["detected"])
        self.assertLess(control["max_ratio"], M.FOOTPLANT_RATIO_MIN)

    def test_footplant_disabled_in_report(self):
        res = M.motion_qa(self.clips["slide"], {
            "include_curve": False, "footplant": False, "sharpness": False})
        self.assertFalse(res["footplant_slide"]["detected"])
        self.assertNotIn("footplant_slide",
                         [a["code"] for a in res["advisories"]])

    # --- seam check -------------------------------------------------------

    def test_seam_dead_vs_pass(self):
        dead = M.check_seam(self.clips["A"], self.clips["B_dead"])
        self.assertEqual(dead["schema"], "motion-qa-seam/1")
        self.assertEqual(dead["paid_calls"], 0)
        self.assertEqual(dead["attribution"]["license"], "MIT")
        self.assertEqual(dead["frames_a"], 24)
        self.assertTrue(dead["ok"])
        self.assertEqual(dead["verdict"], "dead")
        self.assertTrue(dead["dead_seam"])
        self.assertFalse(dead["passed"])
        # B_dead starts on A's last frame -> duplicated head frame detected
        self.assertTrue(dead["duplicate_head_frame"])
        self.assertEqual(dead["recommended_drop_frames"], 1)
        self.assertEqual(dead["flags"], ["dead_seam", "duplicate_head_frame"])
        self.assertLess(dead["ratio"], M.SEAM_DEAD_RATIO)
        self.assertAlmostEqual(dead["seam_time_s"], 1.0, delta=0.05)
        self.assertIn("fix", dead)
        self.assertIn("recommended_drop_frames=1", dead["fix"])

        ok = M.check_seam(self.clips["A"], self.clips["B_pass"])
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["verdict"], "pass")
        self.assertFalse(ok["dead_seam"])
        self.assertTrue(ok["passed"])
        self.assertGreaterEqual(ok["ratio"], M.SEAM_WEAK_RATIO)
        self.assertFalse(ok["duplicate_head_frame"])
        self.assertEqual(ok["recommended_drop_frames"], 0)
        self.assertEqual(ok["flags"], [])

        weak = M.check_seam(self.clips["A"], self.clips["B_pass"],
                            {"seam_dead_ratio": 0.10, "seam_weak_ratio": 2.0})
        self.assertEqual(weak["verdict"], "weak")
        self.assertTrue(weak["weak_seam"])
        self.assertTrue(weak["passed"])
        # continuous motion (seam ~ B head motion) -> not a duplicated head
        self.assertFalse(weak["duplicate_head_frame"])
        self.assertEqual(weak["recommended_drop_frames"], 0)
        self.assertEqual(weak["flags"], ["weak_seam"])
        json.dumps(ok)

    def test_seam_duplicate_head_drop_one_frame_fixes_weak_seam(self):
        # weak-but-not-dead duplicate: A's last frame repeats as B's first
        # frame, so B_dead (dup kept) is dead/dup while B_pass (dup dropped)
        # passes with recommended_drop_frames == 0
        dup = M.check_seam(self.clips["A"], self.clips["B_dead"])
        clean = M.check_seam(self.clips["A"], self.clips["B_pass"])
        self.assertTrue(dup["duplicate_head_frame"])
        self.assertEqual(dup["recommended_drop_frames"], 1)
        self.assertFalse(clean["duplicate_head_frame"])
        self.assertEqual(clean["recommended_drop_frames"], 0)
        self.assertGreater(clean["ratio"], dup["ratio"])
        self.assertIsInstance(dup["duplicate_head_evidence"], dict)

    def test_seam_error_paths(self):
        missing = M.check_seam("/nonexistent/a.mp4", self.clips["B_pass"])
        self.assertFalse(missing["exists"])
        self.assertEqual(missing["error"], "clip_missing")
        self.assertFalse(missing["passed"])
        no_ffmpeg = M.check_seam(self.clips["A"], self.clips["B_pass"],
                                 ffmpeg="/nonexistent/ffmpeg-xyz")
        self.assertFalse(no_ffmpeg["ok"])
        self.assertEqual(no_ffmpeg["error"], "ffmpeg_unavailable")
        self.assertFalse(no_ffmpeg["passed"])

    # --- video_audit opt-in diagnostics ----------------------------------

    def test_video_audit_opt_in_diagnostics_non_breaking(self):
        import video_audit as V
        base_opts = {"checks": {"delivery": "off"}}
        plain = V.audit_video(self.clips["steady"], options=base_opts)
        self.assertNotIn("motion_qa", plain["diagnostics"])
        on = V.audit_video(self.clips["steady"], options={
            **base_opts, "motion_qa": True, "motion_qa_footplant": False,
            "motion_qa_sharpness": False})
        mqa = on["diagnostics"]["motion_qa"]
        self.assertEqual(mqa["schema"], "motion-qa/1")
        self.assertTrue(mqa["ok"])
        self.assertFalse(mqa["end_stall"])
        self.assertFalse(mqa["footplant_slide"]["available"])
        self.assertFalse(mqa["sharpness"]["available"])
        # diagnostics never change passed/verdict/counts
        self.assertEqual(on["passed"], plain["passed"])
        self.assertEqual(on["verdict"], plain["verdict"])
        self.assertEqual(on["counts"], plain["counts"])
        json.dumps(on)

    def test_video_audit_diagnostics_survive_motion_qa_failure(self):
        import video_audit as V
        res = V.audit_video(self.clips["steady"], options={
            "checks": {"delivery": "off"}, "motion_qa": True,
            "motion_qa_use_numpy": False})
        self.assertEqual(res["diagnostics"]["motion_qa"]["schema"],
                         "motion-qa/1")

    # --- pipeline / server wiring ----------------------------------------

    def test_pipeline_wrapper(self):
        import pipeline as P
        res = P.motion_qa_check(
            video=str(self.clips["steady"]),
            options={"include_curve": False, "footplant": False,
                     "sharpness": False})
        self.assertEqual(res["schema"], "motion-qa/1")
        seam = P.motion_qa_check(video=str(self.clips["A"]),
                                 clip_b=str(self.clips["B_dead"]))
        self.assertEqual(seam["schema"], "motion-qa-seam/1")
        self.assertEqual(seam["verdict"], "dead")
        with self.assertRaises(ValueError):
            P.motion_qa_check(None)

    def test_server_tool_when_mcp_available(self):
        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertIn("motion_qa_check", names)
            tool = next(t for t in tools if t.name == "motion_qa_check")
            self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool("motion_qa_check", {
                "video": str(self.clips["steady"]),
                "options": {"include_curve": False, "footplant": False,
                            "sharpness": False}})
            body = call.structured_content
            self.assertEqual(body["schema"], "motion-qa/1")
            self.assertTrue(body["ok"])
            seam_call = await mcp_server.mcp.call_tool("motion_qa_check", {
                "video": str(self.clips["A"]),
                "clip_b": str(self.clips["B_dead"])})
            seam_body = seam_call.structured_content
            self.assertEqual(seam_body["schema"], "motion-qa-seam/1")
            self.assertEqual(seam_body["verdict"], "dead")

        asyncio.run(run())


# =====================================================================
# real-video benchmark (read-only)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestRealZombieBenchmark(unittest.TestCase):
    def test_real_1x_vs_2x_speed_test(self):
        if not (REAL_1X.is_file() and REAL_2X.is_file()):
            self.skipTest("real alley-zombie benchmark videos not found")
        for p in (REAL_1X, REAL_2X):
            before = p.stat()
            r = M.motion_qa(p, {"include_curve": False})
            after = p.stat()
            self.assertEqual(before.st_size, after.st_size)
            self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
            self.assertTrue(r["ok"], r.get("error"))
            json.dumps(r)

        one = M.motion_qa(REAL_1X, {"include_curve": False})
        two = M.motion_qa(REAL_2X, {"include_curve": False})

        # 1.0x: 15 s / 24 fps — end stall + dead zone + overall too static
        self.assertAlmostEqual(one["duration_s"], 15.0, delta=0.1)
        self.assertAlmostEqual(one["fps"], 24.07, delta=0.5)
        self.assertTrue(one["end_stall"])
        self.assertLess(one["end_ratio"], 0.6)
        self.assertGreater(one["low_motion_span_s"], 0.8)
        self.assertTrue(one["low_motion_dead_zone"])
        self.assertFalse(one["opening_weak"])
        self.assertGreaterEqual(one["peak_count"], 4)
        self.assertEqual(one["flags"],
                         ["end_stall", "low_motion_dead_zone",
                          "overall_too_static"])

        # 2.0x: 7.5 s / 30 fps — no stall, no dead zone, no flags
        self.assertAlmostEqual(two["duration_s"], 7.5, delta=0.1)
        self.assertAlmostEqual(two["fps"], 30.1, delta=0.5)
        self.assertFalse(two["end_stall"])
        self.assertGreater(two["end_ratio"], 0.6)
        self.assertLess(two["low_motion_span_s"], 0.8)
        self.assertFalse(two["opening_weak"])
        self.assertGreaterEqual(two["peak_count"], 4)
        self.assertEqual(two["flags"], [])
        self.assertFalse(one["pulldown"])
        self.assertFalse(two["pulldown"])
        self.assertGreaterEqual(one["peak_count"], two["peak_count"])

        # footplant heuristic fires on neither clip; sharpness both high
        self.assertFalse(one["footplant_slide"]["detected"])
        self.assertFalse(two["footplant_slide"]["detected"])
        self.assertTrue(one["sharpness"]["available"])
        self.assertTrue(two["sharpness"]["available"])
        self.assertGreater(one["sharpness"]["median"], 100)
        self.assertGreater(two["sharpness"]["median"], 100)
        self.assertEqual(one["sharpness"]["implementation"],
                         two["sharpness"]["implementation"])
        for r in (one, two):
            self.assertEqual(r["attribution"]["license"], "MIT")
            self.assertEqual(r["paid_calls"], 0)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
