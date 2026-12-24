#!/usr/bin/env python3
"""Unit + fixture tests for video_audit.py (stdlib + ffmpeg/ffprobe CLI).

Run from anywhere:

    python3 tests/test_video_audit.py
    python3 -S tests/test_video_audit.py

Pure-function tests run without ffmpeg; the synthetic-clip tests build tiny
lavfi clips with ffmpeg and are skipped when ffmpeg/ffprobe is missing.  The
last group audits our real ``downloads/worldkong-platform-map-15s.mp4``
read-only (skipped when that file is not next to the workspace).
"""
from __future__ import annotations

import array
import asyncio
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import video_audit as V  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)

REAL_VIDEO = (Path(__file__).resolve().parents[3] / "downloads"
              / "worldkong-platform-map-15s.mp4")


def _rules(result, bucket):
    return [item["rule"] for item in result.get(bucket, [])]


def _ff(*args, timeout=120):
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True,
                   timeout=timeout, capture_output=True)


# =====================================================================
# pure functions (no ffmpeg)
# =====================================================================

class TestPlatformTables(unittest.TestCase):
    def test_ad_safe_zone_px_tables_1080x1920(self):
        self.assertEqual(V.PLATFORM_AD_SAFE_PX["tiktok"],
                         {"top": 240, "bottom": 660, "left": 120, "right": 120,
                          "rail": (900, 840)})
        self.assertEqual(V.PLATFORM_AD_SAFE_PX["reels"],
                         {"top": 269, "bottom": 672, "left": 65, "right": 65,
                          "rail": None})
        self.assertEqual(V.PLATFORM_AD_SAFE_PX["shorts"],
                         {"top": 288, "bottom": 672, "left": 48, "right": 192,
                          "rail": None})
        self.assertEqual(V.ORGANIC_SAFE, (0.08, 0.12, 0.82, 0.78))

    def test_shortform_bounds(self):
        self.assertEqual(V.CUT_RATE_BAND, (0.19, 0.52))
        self.assertEqual(V.FLASH_CUT_FRAMES, 9)
        self.assertEqual(V.LONGEST_STILL_S, 5.3)
        self.assertEqual(V.LOUDNESS_TARGET_LUFS, -14.0)
        self.assertEqual(V.LOUDNESS_TOLERANCE_LU, 1.5)
        self.assertEqual(V.TRUE_PEAK_MAX_DBTP, -1.0)

    def test_safe_area_px_all_and_single(self):
        all_ = V.safe_area_px("all")
        self.assertEqual(all_["panel"], "1080x1920")
        self.assertEqual((all_["left_px"], all_["top_px"], all_["right_px"],
                          all_["bottom_px"]), (120, 288, 888, 1248))
        tk = V.safe_area_px("tiktok")
        self.assertEqual((tk["left_px"], tk["top_px"], tk["right_px"],
                          tk["bottom_px"]), (120, 240, 900, 1260))
        with self.assertRaises(ValueError):
            V.safe_area_px("youtube")

    def test_platform_zones_px(self):
        z = V.platform_zones_px("tiktok")
        self.assertEqual(z["top"]["y1"], 240)
        self.assertEqual(z["bottom"]["y0"], 1920 - 660)
        self.assertEqual(z["right_rail"]["x0"], 900)
        self.assertEqual(z["right_rail"]["y1"], 1920 - 660)
        self.assertNotIn("right_rail", V.platform_zones_px("reels"))
        with self.assertRaises(ValueError):
            V.platform_zones_px("nope")


GRAY160 = bytes([100]) * (160 * 90)
DARK160 = bytes([130]) * (160 * 90)
BLACK160 = bytes([0]) * (160 * 90)


class TestFrozenShareFrames(unittest.TestCase):
    def test_constant_frames_are_frozen(self):
        res = V.frozen_share_from_frames([GRAY160] * 60, fps=30)
        self.assertEqual(res["share"], 1.0)
        self.assertEqual(res["seconds"], 2.0)
        self.assertEqual(res["runs"], 1)
        self.assertEqual(res["frames"], 60)

    def test_changing_frames_are_not_frozen(self):
        frames = [GRAY160 if i % 2 == 0 else DARK160 for i in range(60)]
        res = V.frozen_share_from_frames(frames, fps=30)
        self.assertEqual(res["share"], 0.0)
        self.assertEqual(res["runs"], 0)

    def test_black_frames_are_not_frozen(self):
        res = V.frozen_share_from_frames([BLACK160] * 60, fps=30)
        self.assertEqual(res["share"], 0.0)

    def test_runs_shorter_than_min_s_are_ignored(self):
        frames = [GRAY160] * 10 + [GRAY160 if i % 2 == 0 else DARK160
                                   for i in range(40)]
        res = V.frozen_share_from_frames(frames, fps=30)
        self.assertEqual(res["runs"], 0)
        self.assertEqual(res["seconds"], 0.0)


STILL320 = bytes([128]) * (320 * 180)
MOVING320 = bytes([0, 255]) * (320 * 180 // 2)
BLACK320 = bytes([0]) * (320 * 180)


class TestStillRunsFrames(unittest.TestCase):
    def test_constant_frames_form_a_static_run(self):
        res = V.still_runs_from_frames([STILL320] * 16, step=0.5, window=3.0)
        self.assertEqual(len(res["runs"]), 1)
        self.assertAlmostEqual(res["runs"][0]["static_share"], 1.0)
        self.assertEqual(res["runs"][0]["start_s"], 0.0)
        self.assertEqual(res["runs"][0]["seconds"], 7.5)

    def test_moving_frames_no_run(self):
        frames = [STILL320 if i % 2 else MOVING320 for i in range(16)]
        res = V.still_runs_from_frames(frames, step=0.5, window=3.0)
        self.assertEqual(res["runs"], [])
        self.assertEqual(res["share"], 0.0)

    def test_black_window_is_not_static(self):
        res = V.still_runs_from_frames([BLACK320] * 16, step=0.5, window=3.0)
        self.assertEqual(res["runs"], [])

    def test_picture_shorter_than_window_has_no_run(self):
        res = V.still_runs_from_frames([STILL320] * 4, step=0.5, window=3.0)
        self.assertEqual(res["runs"], [])


CW, CH = V.CUT_WIDTH, 114
RED = bytes([250, 20, 20]) * (CW * CH)
BLUE = bytes([20, 20, 250]) * (CW * CH)
GREEN = bytes([20, 250, 20]) * (CW * CH)


class TestCutDetection(unittest.TestCase):
    def test_scene_change_is_a_cut(self):
        frames = [RED] * 90 + [BLUE] * 30
        res = V.analyze_cuts(frames, fps=30)
        self.assertIn(90, res["cuts"])
        self.assertEqual(res["visual_cuts"], [90])
        body = [c for c in res["visual_cuts"] if c >= 90]
        body_s = len(frames) / 30 - 3.0
        self.assertAlmostEqual(len(body) / body_s, 1.0, places=2)

    def test_flash_span_two_frames_apart(self):
        frames = [RED] * 90 + [GREEN] * 2 + [BLUE] * 30
        res = V.analyze_cuts(frames, fps=30)
        vis = res["visual_cuts"]
        self.assertIn(90, vis)
        self.assertIn(92, vis)
        spans = [(a, b) for a, b in zip(vis, vis[1:]) if b - a < 9]
        self.assertEqual(spans, [(90, 92)])

    def test_static_frames_have_no_cuts(self):
        res = V.analyze_cuts([RED] * 60, fps=30)
        self.assertEqual(res["cuts"], [])
        self.assertEqual(res["visual_cuts"], [])
        ls = V.longest_still_from_diffs(res["diffs"], fps=30)
        self.assertAlmostEqual(ls["longest_still_s"], 59 / 30, places=2)

    def test_longest_still_from_diffs(self):
        diffs = [0.0] + [0.1] * 30 + [10.0] + [0.1] * 100 + [10.0] + [0.1] * 5
        res = V.longest_still_from_diffs(diffs, fps=30)
        self.assertAlmostEqual(res["longest_still_s"], round(100 / 30, 2),
                               places=2)
        self.assertIsNotNone(res["start_s"])

    def test_bhattacharyya_bounds(self):
        h = V._coarse_hist(RED)
        self.assertAlmostEqual(sum(h), 1.0, places=6)
        self.assertAlmostEqual(V._bhattacharyya(h, h), 0.0, places=6)
        self.assertAlmostEqual(V._bhattacharyya(h, V._coarse_hist(BLUE)), 1.0,
                               places=6)


class TestRefAlignmentDiagnostics(unittest.TestCase):
    def test_rhythm_grid_snap_ratio_on_half_second_grid(self):
        # 30 fps, cuts at 15/30/45 -> 0.5, 0.5, 0.5, 1.5 s
        res = V.rhythm_grid_snap([15, 30, 45], fps=30, total_frames=90)
        self.assertEqual(res["shots"], 4)
        self.assertEqual(res["snapped"], 4)
        self.assertEqual(res["ratio"], 1.0)
        self.assertEqual(res["off_grid_s"], [])

    def test_rhythm_grid_counts_off_grid_shots(self):
        # boundaries: 0-15 (0.5), 15-45 (1.0), 45-72 (0.9), 72-90 (0.6)
        res = V.rhythm_grid_snap([15, 45, 72], fps=30, total_frames=90)
        self.assertEqual(res["shots"], 4)
        self.assertEqual(res["snapped"], 2)  # 0.5 and 1.0 only (+-0.08)
        self.assertAlmostEqual(res["ratio"], 0.5)
        self.assertEqual(res["off_grid_s"], [0.9, 0.6])

    def test_audio_vacuum_pairs_finds_pre_and_post_dips(self):
        rate = 16000
        samples = array.array("h", [0] * (rate * 4))
        burst = int(rate * 0.4)
        for k in range(burst):
            amp = 12000 * math.sin(math.pi * k / burst)  # peak at 1.2 s
            samples[int(rate * 1.0) + k] = int(
                amp * math.sin(2 * math.pi * 200 * k / rate))
        res = V.audio_vacuum_pairs(samples, rate=rate)
        self.assertGreaterEqual(res["count"], 1)
        top = res["pairs"][0]
        self.assertAlmostEqual(top["time_s"], 1.2, delta=0.1)
        self.assertGreater(top["pre_dip_db"], 30)
        self.assertGreater(top["post_dip_db"], 30)
        self.assertTrue(top["vacuum_pair"])
        self.assertEqual(res["vacuum_pairs"], res["count"])

    def test_palette_flip_events_blue_crossing_and_monochrome_flash(self):
        warm = bytes([200, 120, 60]) * (CW * CH)
        blue = bytes([60, 120, 220]) * (CW * CH)
        mono = bytes([200, 200, 200]) * (CW * CH)
        frames = ([warm] * 10 + [mono] * 3 + [warm] * 10 + [blue] * 4
                  + [warm] * 10)
        res = V.palette_flip_events(frames, fps=30)
        self.assertEqual(res["b_over_r_count"], 1)
        self.assertEqual(res["b_over_r_events"][0]["start_s"],
                         round(23 / 30, 2))
        self.assertEqual(res["b_over_r_events"][0]["frames"], 4)
        self.assertEqual(res["monochrome_flash_count"], 1)
        self.assertEqual(res["monochrome_flashes"][0]["frames"], 3)
        self.assertTrue(res["monochrome_flashes"][0]["bright_flash"])

    def test_palette_blue_from_start_is_not_a_flip(self):
        blue = bytes([60, 120, 220]) * (CW * CH)
        res = V.palette_flip_events([blue] * 12, fps=30)
        self.assertEqual(res["b_over_r_count"], 0)
        self.assertTrue(res["blue_from_start"])
        self.assertEqual(res["blue_frame_share"], 1.0)

    def test_peak_highfreq_note_distinguishes_slash_vs_rumble(self):
        rate = 16000
        bright = array.array("h", [
            int(12000 * math.sin(2 * math.pi * 4700 * i / rate))
            for i in range(int(rate * 0.6))])
        low = array.array("h", [
            int(12000 * math.sin(2 * math.pi * 80 * i / rate))
            for i in range(int(rate * 0.6))])
        rb = V.peak_highfreq_note(bright, rate=rate)
        rl = V.peak_highfreq_note(low, rate=rate)
        self.assertEqual(rb["band_hint"], "high_freq_proximity")
        self.assertGreater(rb["zcr_hz"], 3000)
        self.assertEqual(rl["band_hint"], "broad_low_rumble")
        self.assertLess(rl["zcr_hz"], 300)


class TestOptionsPolicy(unittest.TestCase):
    def test_strict_override_and_checks_off(self):
        pol = V._policy({"overrides": {"video_frozen_share": "hold frame"},
                         "checks": {"loudness": "off",
                                    "black_cuts": False},
                         "strict": True})
        self.assertEqual(V._rule_severity("video_frozen_share", pol), "error")
        self.assertEqual(V._rule_severity("video_loudness", pol), "off")
        self.assertEqual(V._rule_severity("video_hard_black_cut", pol), "off")
        self.assertEqual(V._override_reason("video_frozen_share", pol),
                         "hold frame")

    def test_blank_override_not_honoured(self):
        pol = V._policy({"overrides": {"video_frozen_share": "  "}})
        self.assertIsNone(V._override_reason("video_frozen_share", pol))

    def test_options_must_be_dict(self):
        with self.assertRaises(TypeError):
            V._policy("strict")


# =====================================================================
# synthetic clips built with ffmpeg (skipped without ffmpeg)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestSyntheticRenderAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.clips: dict[str, Path] = {}
        specs = {
            "frozen": ["-f", "lavfi", "-i",
                       "color=c=gray:s=160x90:d=2:r=30"],
            "frozen5": ["-f", "lavfi", "-i",
                        "color=c=gray:s=160x90:d=5:r=30"],
            "moving": ["-f", "lavfi", "-i",
                       "testsrc2=s=160x90:d=3:r=30"],
            "hardblack": ["-f", "lavfi", "-i",
                          "color=c=red:s=320x180:d=1:r=30",
                          "-f", "lavfi", "-i",
                          "color=c=black:s=320x180:d=0.5:r=30",
                          "-f", "lavfi", "-i",
                          "color=c=blue:s=320x180:d=1:r=30",
                          "-filter_complex",
                          "[0][1][2]concat=n=3:v=1:a=0"],
            "letterbox": ["-f", "lavfi", "-i",
                          "testsrc2=s=320x320:d=2:r=30", "-vf",
                          "pad=320:360:0:20:black"],
            "tone": ["-f", "lavfi", "-i", "testsrc2=s=320x568:d=2:r=30",
                     "-f", "lavfi", "-i", "sine=frequency=440:duration=2"],
            "tone14": ["-f", "lavfi", "-i", "testsrc2=s=320x568:d=2:r=30",
                       "-f", "lavfi", "-i",
                       "sine=frequency=440:duration=2,volume=7.8dB"],
            "tiny": ["-f", "lavfi", "-i",
                     "color=c=gray:s=160x90:d=0.6:r=30"],
        }
        for name, args in specs.items():
            out = d / f"{name}.mp4"
            _ff(*args, "-pix_fmt", "yuv420p", "-c:v", "libx264",
                *(["-c:a", "aac"] if name.startswith("tone") else []),
                str(out))
            cls.clips[name] = out
        # loudness without audio -> not a warning but a skipped check
        cls.quiet = cls.clips["tiny"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _audit(self, name, **kw):
        return V.audit_video(self.clips[name], **kw)

    def test_frozen_clip_warns_and_no_audio_skips_loudness(self):
        res = self._audit("frozen", options={
            "checks": {"delivery": "off"}})
        self.assertEqual(res["schema"], "video-audit/1")
        self.assertTrue(res["passed"])
        self.assertEqual(res["verdict"], "warn")
        self.assertIn("video_frozen_share", _rules(res, "warnings"))
        self.assertEqual(res["checks"]["frozen_share"], "warning")
        fs = res["measurements"]["frozen_share"]
        self.assertEqual(fs["share"], 1.0)
        self.assertEqual(fs["runs"], 1)
        self.assertEqual(res["checks"]["loudness"], "skipped")
        self.assertEqual(res["skipped"][0]["reason"], "no audio stream")

    def test_moving_clip_has_no_motion_findings(self):
        res = self._audit("moving", options={"checks": {"delivery": "off"}})
        for check in ("frozen_share", "still_runs", "black_cuts",
                      "letterbox", "cut_rate", "long_still"):
            self.assertEqual(res["checks"][check], "pass", check)
        self.assertEqual(res["measurements"]["frozen_share"]["share"], 0.0)
        self.assertEqual(res["measurements"]["still_runs"]["runs"], [])
        self.assertEqual(res["counts"]["warnings"], 0)

    def test_still_runs_catches_rolling_static_window(self):
        res = self._audit("frozen5", options={"checks": {"delivery": "off"}})
        self.assertEqual(res["checks"]["still_runs"], "warning")
        self.assertIn("video_still_runs", _rules(res, "warnings"))
        sr = res["measurements"]["still_runs"]
        self.assertEqual(len(sr["runs"]), 1)
        self.assertGreaterEqual(sr["runs"][0]["static_share"], 0.92)

    def test_hard_cut_to_black(self):
        res = self._audit("hardblack", options={"checks": {"delivery": "off"}})
        self.assertEqual(res["checks"]["black_cuts"], "warning")
        self.assertIn("video_hard_black_cut", _rules(res, "warnings"))
        blacks = res["measurements"]["black_cuts"]
        self.assertEqual(len(blacks), 1)
        self.assertTrue(blacks[0]["hard"])
        self.assertAlmostEqual(blacks[0]["start_s"], 1.0, delta=0.1)
        self.assertAlmostEqual(blacks[0]["seconds"], 0.5, delta=0.1)

    def test_letterbox_detected(self):
        res = self._audit("letterbox", options={"checks": {"delivery": "off"}})
        self.assertEqual(res["checks"]["letterbox"], "warning")
        self.assertIn("video_letterbox", _rules(res, "warnings"))
        bars = res["measurements"]["letterbox"][0]
        self.assertEqual(bars["top_px"], 20)
        self.assertEqual(bars["bottom_px"], 20)

    def test_loudness_out_of_band_and_in_band(self):
        bad = self._audit("tone", options={"checks": {"delivery": "off"}})
        self.assertEqual(bad["checks"]["loudness"], "warning")
        self.assertIn("video_loudness", _rules(bad, "warnings"))
        il = bad["measurements"]["loudness"]["integrated_lufs"]
        self.assertIsNotNone(il)
        self.assertLess(il, -16.0)
        good = self._audit("tone14", options={"checks": {"delivery": "off"}})
        self.assertEqual(good["checks"]["loudness"], "pass")
        il2 = good["measurements"]["loudness"]["integrated_lufs"]
        self.assertLessEqual(abs(il2 - V.LOUDNESS_TARGET_LUFS), 1.5)

    def test_delivery_warns_non_vertical_and_can_be_off(self):
        res = self._audit("moving")
        self.assertEqual(res["checks"]["delivery"], "warning")
        self.assertIn("video_not_vertical", _rules(res, "warnings"))
        off = self._audit("moving", options={"checks": {"delivery": "off"}})
        self.assertEqual(off["checks"]["delivery"], "off")
        self.assertNotIn("video_not_vertical", _rules(off, "warnings"))

    def test_override_strict_and_severity(self):
        card_opts = {"checks": {"delivery": "off"}}
        waived = self._audit("frozen", options={
            **card_opts,
            "overrides": {"video_frozen_share": "stylised freeze frame"}})
        self.assertEqual(waived["checks"]["frozen_share"], "override")
        self.assertNotIn("video_frozen_share", _rules(waived, "warnings"))
        self.assertEqual(waived["counts"]["overrides"], 1)
        strict = self._audit("frozen", options={**card_opts, "strict": True})
        self.assertFalse(strict["passed"])
        self.assertEqual(strict["verdict"], "fail")
        self.assertIn("video_frozen_share", _rules(strict, "errors"))
        sev = self._audit("frozen", options={
            **card_opts, "severity": {"frozen_share": "error"}})
        self.assertIn("video_frozen_share", _rules(sev, "errors"))
        off = self._audit("frozen", options={
            **card_opts, "checks": {"delivery": "off", "frozen_share": "off"}})
        self.assertEqual(off["checks"]["frozen_share"], "off")
        self.assertEqual(off["counts"]["warnings"], 0)

    def test_missing_file_is_an_error(self):
        res = V.audit_video("/nonexistent/nope.mp4")
        self.assertFalse(res["passed"])
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(res["errors"][0]["rule"], "video_file_missing")
        self.assertTrue(all(s == "skipped" for s in res["checks"].values()))

    def test_missing_ffmpeg_binary_skips_pixel_checks(self):
        res = self._audit("tiny", ffmpeg="/nonexistent/ffmpeg-xyz",
                          options={"checks": {"delivery": "off"}})
        for name in ("frozen_share", "still_runs", "black_cuts", "letterbox",
                     "cut_rate", "long_still", "loudness"):
            self.assertEqual(res["checks"][name], "skipped", name)
        reasons = {s["check"]: s["reason"] for s in res["skipped"]}
        self.assertEqual(reasons["frozen_share"], "ffmpeg_unavailable")
        self.assertEqual(reasons["loudness"], "no audio stream")

    def test_ffmpeg_missing_filter_is_skipped_not_fatal(self):
        wrapper = self.clips["tiny"].parent / "ffmpeg_no_filter.sh"
        wrapper.write_text(
            "#!/bin/sh\n"
            "for a in \"$@\"; do\n"
            "  case \"$a\" in\n"
            "    *ebur128*|*blackdetect*) echo \"No such filter\" >&2; exit 1 ;;\n"
            "  esac\n"
            "done\n"
            f"exec {FFMPEG} \"$@\"\n")
        os.chmod(wrapper, os.stat(wrapper).st_mode | stat.S_IXUSR)
        res = V.audit_video(self.clips["tone14"], ffmpeg=str(wrapper),
                            options={"checks": {"delivery": "off"}})
        self.assertEqual(res["checks"]["loudness"], "skipped")
        self.assertEqual(res["checks"]["black_cuts"], "skipped")
        reasons = {s["check"]: s["reason"] for s in res["skipped"]}
        self.assertEqual(reasons["loudness"], "ebur128_unavailable")
        self.assertEqual(reasons["black_cuts"], "blackdetect_unavailable")
        self.assertEqual(res["checks"]["frozen_share"], "pass")

    def test_platform_validation(self):
        with self.assertRaises(ValueError):
            V.audit_video(self.clips["tiny"], platform="youtube")


# =====================================================================
# real 15 s render (read-only)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestRealWorldkongRender(unittest.TestCase):
    def test_real_15s_render_baseline(self):
        if not REAL_VIDEO.is_file():
            self.skipTest(f"real video not found: {REAL_VIDEO}")
        st_before = REAL_VIDEO.stat()
        res = V.audit_video(REAL_VIDEO)
        st_after = REAL_VIDEO.stat()
        self.assertEqual(st_before.st_size, st_after.st_size)
        self.assertEqual(st_before.st_mtime_ns, st_after.st_mtime_ns)

        self.assertEqual(res["schema"], "video-audit/1")
        self.assertTrue(res["passed"])
        self.assertEqual(res["counts"]["errors"], 0)
        self.assertEqual(res["counts"]["warnings"], 0)
        self.assertEqual(res["measurements"]["size"], [1080, 1920])
        self.assertAlmostEqual(res["measurements"]["duration_s"], 15.0,
                               delta=0.1)
        self.assertEqual(res["checks"]["delivery"], "pass")
        self.assertEqual(res["checks"]["letterbox"], "pass")
        self.assertEqual(res["checks"]["long_still"], "pass")
        fs = res["measurements"]["frozen_share"]
        self.assertEqual(fs["frames"], 450)
        self.assertLess(fs["share"], 0.05)
        self.assertEqual(res["measurements"]["still_runs"]["runs"], [])
        self.assertEqual(res["measurements"]["black_cuts"], [])
        self.assertLessEqual(res["measurements"]["cuts"]["cuts_per_s_after_3s"],
                             V.CUT_RATE_FAST_MAX)
        ld = res["measurements"]["loudness"]
        self.assertLessEqual(abs(ld["integrated_lufs"] - (-14.0)), 1.5)
        self.assertLessEqual(ld["true_peak_dbtp"], -1.0)
        json.dumps(res)  # JSON-serialisable

    def test_real_15s_render_diagnostics(self):
        if not REAL_VIDEO.is_file():
            self.skipTest(f"real video not found: {REAL_VIDEO}")
        res = V.audit_video(REAL_VIDEO)
        self.assertEqual(res["verdict"], "pass")
        diag = res["diagnostics"]
        self.assertIn("rhythm_grid_snap_ratio", diag)
        self.assertGreaterEqual(diag["rhythm_grid_snap_ratio"], 0.0)
        self.assertLessEqual(diag["rhythm_grid_snap_ratio"], 1.0)
        sv = diag["silence_vacuum_pairs"]
        self.assertGreaterEqual(sv["count"], 1)
        self.assertIsNotNone(sv["max_time_s"])
        pf = diag["palette_flip_events"]
        self.assertEqual(pf["frame_count"], 450)
        self.assertGreaterEqual(pf["count"], 0)
        pk = diag["peak_highfreq_note"]
        self.assertIsNotNone(pk["peak_time_s"])
        self.assertIn(pk["band_hint"],
                      ("high_freq_proximity", "broad_low_rumble"))
        json.dumps(res)  # JSON-serialisable


# =====================================================================
# pipeline / server wiring
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestPipelineAndServerWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tiny = Path(cls.tmp.name) / "tiny.mp4"
        _ff("-f", "lavfi", "-i", "color=c=gray:s=160x90:d=0.6:r=30",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", str(cls.tiny))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_pipeline_wrapper(self):
        import pipeline as P
        res = P.video_audit_check(str(self.tiny),
                                  options={"checks": {"delivery": "off"}})
        self.assertEqual(res["schema"], "video-audit/1")
        self.assertIn("video_frozen_share", _rules(res, "warnings"))
        with self.assertRaises(ValueError):
            P.video_audit_check(None)
        with self.assertRaises(ValueError):
            P.video_audit_check(str(self.tiny), platform="youtube")

    def test_server_tool_when_mcp_available(self):
        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertIn("video_audit_check", names)
            tool = next(t for t in tools if t.name == "video_audit_check")
            self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool(
                "video_audit_check",
                {"video": str(self.tiny), "platform": "tiktok",
                 "options": {"checks": {"delivery": "off"}}})
            body = call.structured_content
            self.assertEqual(body["schema"], "video-audit/1")
            self.assertTrue(body["passed"])
            self.assertEqual(body["checks"]["delivery"], "off")
            self.assertEqual(body["checks"]["frozen_share"], "warning")
            self.assertEqual(body["checks"]["loudness"], "skipped")

        asyncio.run(run())


class _CountingSubprocess:
    """Proxy that records every ffmpeg/ffprobe invocation (H-3 pass checks)."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def _record(self, args, kwargs):
        cmd = args[0] if args else kwargs.get("args")
        if isinstance(cmd, (list, tuple)):
            self.calls.append([str(c) for c in cmd])
        else:
            self.calls.append([str(cmd)])

    def run(self, *args, **kwargs):
        self._record(args, kwargs)
        return subprocess.run(*args, **kwargs)

    def Popen(self, *args, **kwargs):
        self._record(args, kwargs)
        return subprocess.Popen(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(subprocess, name)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestSinglePassAndSkipOff(unittest.TestCase):
    """H-3: one decode shared by all checks; disabled checks really skip."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.clip = Path(cls.tmp.name) / "one_pass.mp4"
        _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:d=1.5:r=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "20",
            "-c:a", "aac", str(cls.clip))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _count(self, fn):
        import ffmpeg_shared
        import motion_qa
        w = _CountingSubprocess()
        mods = [V, motion_qa, ffmpeg_shared]
        saved = [(m, m.subprocess) for m in mods]
        for m in mods:
            m.subprocess = w
        try:
            res = fn()
        finally:
            for m, sp in saved:
                m.subprocess = sp
        return res, w.calls

    @staticmethod
    def _ffmpeg_calls(calls):
        return [c for c in calls if Path(c[0]).name.startswith("ffmpeg")]

    @staticmethod
    def _graph(cmd):
        if "-filter_complex" in cmd:
            return cmd[cmd.index("-filter_complex") + 1]
        if "-vf" in cmd:
            return cmd[cmd.index("-vf") + 1]
        return ""

    def test_all_checks_off_runs_no_ffmpeg(self):
        all_off = {name: "off" for name in V.CHECK_NAMES}
        res, calls = self._count(lambda: V.audit_video(
            self.clip, options={"checks": all_off}))
        self.assertEqual(self._ffmpeg_calls(calls), [])
        for name in V.CHECK_NAMES:
            self.assertEqual(res["checks"][name], "off", name)
        self.assertNotIn("frozen_share", res["measurements"])
        self.assertNotIn("loudness", res["measurements"])

    def test_one_video_decode_and_one_audio_decode(self):
        res, calls = self._count(lambda: V.audit_video(self.clip))
        ffm = self._ffmpeg_calls(calls)
        self.assertEqual(len(ffm), 2)
        vpass = [c for c in ffm if self._graph(c).startswith("[0:v]")]
        apass = [c for c in ffm if "ebur128" in self._graph(c)]
        self.assertEqual(len(vpass), 1)
        self.assertEqual(len(apass), 1)
        graph = self._graph(vpass[0])
        for needle in ("scale=160:90", "blackdetect", "scale=64:",
                       "flags=area"):
            self.assertIn(needle, graph)
        self.assertIn("frozen_share", res["measurements"])
        self.assertIn("loudness", res["measurements"])
        self.assertIn("cuts", res["measurements"])

    def test_loudness_off_skips_audio_decode(self):
        res, calls = self._count(lambda: V.audit_video(
            self.clip, options={"checks": {"loudness": "off"}}))
        ffm = self._ffmpeg_calls(calls)
        self.assertEqual(len(ffm), 1)
        self.assertNotIn("ebur128", " ".join(ffm[0]))
        self.assertEqual(res["checks"]["loudness"], "off")
        self.assertNotIn("loudness", res["measurements"])

    def test_motion_qa_branches_share_the_same_decode(self):
        res, calls = self._count(lambda: V.audit_video(
            self.clip, options={"motion_qa": True}))
        ffm = self._ffmpeg_calls(calls)
        self.assertEqual(len(ffm), 2)  # one video pass + one audio pass
        vpass = [c for c in ffm if self._graph(c).startswith("[0:v]")]
        self.assertEqual(len(vpass), 1)
        graph = self._graph(vpass[0])
        self.assertIn("split=", graph)
        self.assertIn("tblend=all_mode=difference", graph)
        self.assertIn("crop=iw*0.18", graph)
        self.assertIn("fps=2,format=gray", graph)
        self.assertEqual(res["diagnostics"]["motion_qa"]["schema"],
                         "motion-qa/1")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
