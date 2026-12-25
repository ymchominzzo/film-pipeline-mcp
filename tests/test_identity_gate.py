#!/usr/bin/env python3
"""Unit + synthetic + real-baseline tests for identity_gate.py (0 paid calls).

Run from anywhere::

    python3 tests/test_identity_gate.py
    python3 -S tests/test_identity_gate.py

Pure tests (overlap chain, cast registration, signature maths) need no
ffmpeg.  Synthetic image/clip tests build tiny PNG/MP4 files with ffmpeg and
are skipped when ffmpeg/ffprobe are missing.  The real baseline runs on
today's ``work/gyeonggye_mv/full_v5`` when present next to the workspace
(skipped in CI).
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

import identity_gate as IG  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)

try:
    import numpy as _np  # type: ignore
except Exception:  # noqa: BLE001 - optional
    _np = None

WORKSPACE = Path(__file__).resolve().parents[3]
V5 = WORKSPACE / "work" / "gyeonggye_mv" / "full_v5"
V5_CUT_PLAN = V5 / "cut_plan.json"
V5_CLIPS = V5 / "clips"
ANCHORS = WORKSPACE / "work" / "gyeonggye_mv" / "anchors_v5"


# =====================================================================
# pure helpers / synthetic frames (no ffmpeg)
# =====================================================================

def _rules(result, bucket="errors"):
    return [item["rule"] for item in result.get(bucket, [])]


def _frame(w=64, h=36, *, hair=(110, 70, 40), skin=(222, 180, 150),
           outfit=(30, 30, 36), bg=(70, 90, 110), lines=True,
           brightness=0, smooth=False):
    """Build one synthetic RGB24 'portrait' frame (pure Python).

    Cool background + chestnut hair block + skin face + dark outfit;
    ``lines=True`` adds fine dark stripes (reads like the illustrated line
    style), ``smooth=True`` is a flat smooth-gradient look (style drift).
    """
    buf = bytearray(w * h * 3)
    if smooth:
        for y in range(h):
            for x in range(w):
                rx, ry = x / w, y / h
                o = (y * w + x) * 3
                buf[o] = max(0, min(255, int(60 + 80 * rx) + brightness))
                buf[o + 1] = max(0, min(255, int(100 - 20 * rx) + brightness))
                buf[o + 2] = max(0, min(255, int(120 + 30 * ry) + brightness))
        return bytes(buf)

    def put(x, y, rgb):
        if 0 <= x < w and 0 <= y < h:
            o = (y * w + x) * 3
            buf[o] = max(0, min(255, rgb[0] + brightness))
            buf[o + 1] = max(0, min(255, rgb[1] + brightness))
            buf[o + 2] = max(0, min(255, rgb[2] + brightness))

    for y in range(h):
        for x in range(w):
            rx, ry = x / w, y / h
            col = bg
            # subtle background texture (sky gradient + rain streaks)
            col = (bg[0] + int(20 * (0.5 - ry)), bg[1] + int(14 * (0.5 - ry)),
                   bg[2] + int(18 * (0.5 - ry)))
            if 0.40 <= rx <= 0.60 and 0.04 <= ry <= 0.30:
                col = hair
                if lines and (x % 3 == 0):
                    col = (max(0, hair[0] - 45), max(0, hair[1] - 40),
                           max(0, hair[2] - 30))
            elif 0.43 <= rx <= 0.57 and 0.24 <= ry <= 0.50:
                col = skin
                if lines and (y % 4 == 0):
                    col = (max(0, skin[0] - 40), max(0, skin[1] - 50),
                           max(0, skin[2] - 40))
                # eyes / mouth marks (line details)
                if lines and ((0.30 <= ry <= 0.34 and 0.455 <= rx <= 0.485) or
                              (0.30 <= ry <= 0.34 and 0.515 <= rx <= 0.545)):
                    col = (40, 120, 70)          # emerald eyes
                if lines and 0.42 <= ry <= 0.44 and 0.47 <= rx <= 0.53:
                    col = (150, 90, 90)
            elif 0.34 <= rx <= 0.66 and 0.52 <= ry <= 0.97:
                col = outfit
                if 0.47 <= rx <= 0.53 and 0.52 <= ry <= 0.78:
                    col = (235, 235, 230)        # white shirt
                if 0.49 <= rx <= 0.51 and 0.70 <= ry <= 0.95:
                    col = (190, 30, 40)          # crimson necktie
            put(x, y, col)
    return bytes(buf)


def _write_png(path, rgb, w, h):
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-i", "-", "-frames:v", "1", str(path)],
        input=rgb, check=True, capture_output=True)


def _write_clip(path, frames, w, h, fps=24, sec_per_frame=1.5):
    n = int(round(fps * sec_per_frame))
    raw = b"".join(f * n for f in frames)
    subprocess.run(
        [FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-g", "1", str(path)],
        input=raw, check=True, capture_output=True)


# =====================================================================
# pure tests (no ffmpeg)
# =====================================================================

class TestConstantsAndSchema(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(IG.SCHEMA, "identity-gate/1")
        self.assertEqual(IG.MANIFEST_SCHEMA, "cast-manifest/1")
        self.assertEqual(IG.SIGNATURE_SCHEMA, "identity-signature/1")
        self.assertEqual(IG.DEFAULT_MAX_CHAIN, 2)
        self.assertEqual(IG.DEFAULT_MIN_PALETTE_SIMILARITY, 0.75)
        self.assertEqual(IG.DEFAULT_MIN_STYLE_SIMILARITY, 0.65)
        self.assertEqual(IG.DEFAULT_MAX_SKIN_TONE_SHIFT_DEG, 30.0)
        self.assertEqual(IG.DEFAULT_MIN_INTERNAL_PALETTE_SIMILARITY, 0.78)
        self.assertEqual(IG.DEFAULT_MIN_INTERNAL_STYLE_SIMILARITY, 0.60)
        self.assertTrue(issubclass(IG.IdentityGateSkip, Exception))


class TestOverlapChainDepthPure(unittest.TestCase):
    def _cut(self, cid, source=None, **extra):
        c = {"id": cid, "char": "hero"}
        if source is not None:
            c["seed_source"] = source
        c.update(extra)
        return c

    def test_two_consecutive_overlap_passes(self):
        cuts = [self._cut("c01", "still:c01"),
                self._cut("c02", "overlap:c01@f106"),
                self._cut("c03", "overlap:c02@f106")]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertTrue(res["passed"])
        self.assertEqual(res["verdict"], "pass")
        self.assertEqual(res["schema"], "identity-gate/1")
        self.assertEqual(res["mode"], "overlap_chain")
        self.assertEqual(res["metrics"]["max_chain_depth_seen"], 2)
        self.assertEqual(res["metrics"]["cuts_checked"], 3)

    def test_third_consecutive_overlap_is_hard_error(self):
        cuts = [self._cut("c04", "still:c04"),
                self._cut("c05", "overlap:c04@f120"),
                self._cut("c06", "overlap:c05@f120"),
                self._cut("c07", "overlap:c06@f120")]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertFalse(res["passed"])
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(_rules(res), ["overlap_chain_too_deep"])
        err = res["errors"][0]
        self.assertEqual(err["cut_id"], "c07")
        self.assertEqual(err["chain_depth"], 3)
        self.assertEqual(err["severity"], "error")
        self.assertEqual(err["chain"], ["c05", "c06", "c07"])
        self.assertEqual(res["fix"], IG._FIX_OVERLAP)
        # only the cut beyond the limit is flagged
        self.assertEqual(res["metrics"]["cut_depths"],
                         {"c05": 1, "c06": 2, "c07": 3})

    def test_anchor_resets_chain(self):
        cuts = [self._cut("a", "still:a"), self._cut("b", "overlap:a"),
                self._cut("c", "overlap:b"), self._cut("d", "anchor:lead.png"),
                self._cut("e", "overlap:d"), self._cut("f", "overlap:e")]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertTrue(res["passed"])
        self.assertEqual(res["metrics"]["max_chain_depth_seen"], 2)
        chains = res["metrics"]["chains"]
        self.assertEqual(chains[0]["anchor_cut"], "a")
        self.assertEqual(chains[0]["overlap_cuts"], ["b", "c"])
        self.assertEqual(chains[1]["anchor_cut"], "d")
        self.assertEqual(chains[1]["overlap_cuts"], ["e", "f"])

    def test_seed_list_form_and_options(self):
        cuts = [{"id": "c1", "seed": ["still", "c1"]},
                {"id": "c2", "seed": ["overlap", "c1"]},
                {"id": "c3", "seed": ["overlap", "c2"]},
                {"id": "c4", "seed": ["overlap", "c3"]}]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertFalse(res["passed"])
        self.assertEqual(res["errors"][0]["cut_id"], "c4")
        res5 = IG.check_overlap_chain_depth(cuts, max_chain=5)
        self.assertTrue(res5["passed"])
        res1 = IG.check_overlap_chain_depth(cuts, max_chain=1)
        self.assertEqual([e["cut_id"] for e in res1["errors"]], ["c3", "c4"])

    def test_seed_overlap_flag_and_kind_fields(self):
        cuts = [{"id": "c1", "seed_source": "still:c1"},
                {"id": "c2", "seed_overlap": True},
                {"id": "c3", "overlap_from": "c2"},
                {"id": "c4", "seed_kind": "overlap"}]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertFalse(res["passed"])
        self.assertEqual([e["cut_id"] for e in res["errors"]], ["c4"])

    def test_reused_or_unseeded_breaks_chain(self):
        cuts = [self._cut("c1", "still:c1"), self._cut("c2", "overlap:c1"),
                self._cut("c3", "overlap:c2"), self._cut("c4", "reused:pilot.mp4"),
                self._cut("c5", "overlap:c4"), self._cut("c6", "overlap:c5")]
        res = IG.check_overlap_chain_depth(cuts)
        self.assertTrue(res["passed"])
        self.assertEqual(res["metrics"]["unknown_or_reused_seed_cuts"], ["c4"])

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            IG.check_overlap_chain_depth([{"id": "c1"}], max_chain=0)
        with self.assertRaises(ValueError):
            IG.check_overlap_chain_depth({"nothing": 1})
        with self.assertRaises(ValueError):
            IG.check_overlap_chain_depth("nope")
        with self.assertRaises(TypeError):
            IG.check_overlap_chain_depth(123)


class TestCastRegistrationPure(unittest.TestCase):
    def _manifest(self):
        return {
            "schema": "cast-manifest/1",
            "cast": [
                {"cast_id": "cast_1", "name": "서준",
                 "anchor_path": "lead.png",
                 "hair_color_hint": "chestnut-brown short hair",
                 "eye_color_hint": "emerald green",
                 "outfit_lock": "white shirt, crimson tie, black blazer",
                 "style_ref": "sculpted 3d depth lines"},
                {"cast_id": "cast_2", "name": "도윤",
                 "anchor_path": "doyun.png",
                 "hair_color_hint": "black hair",
                 "eye_color_hint": "dark eyes",
                 "outfit_lock": "black top, apron",
                 "style_ref": "sculpted 3d depth lines"},
            ],
        }

    def test_registered_cast_ids_pass(self):
        cuts = [{"id": "c01", "cast_id": "cast_1", "char": "hero"},
                {"id": "c02", "cast_ids": ["cast_1", "cast_2"],
                 "char": "hero and friend"},
                {"id": "c03", "no_character": True}]
        res = IG.check_cast_id_registration(cuts, self._manifest())
        self.assertTrue(res["passed"])
        self.assertEqual(res["metrics"]["cuts_with_cast_id"], 2)
        self.assertEqual(res["metrics"]["cuts_without_character"], 1)
        self.assertEqual(res["metrics"]["registered_cast_ids"],
                         ["cast_1", "cast_2"])

    def test_missing_cast_id_is_hard_error(self):
        cuts = [{"id": "c01", "char": "The same young man: short brown hair"},
                {"id": "c02", "cast_id": "cast_1", "char": "hero"}]
        res = IG.check_cast_id_registration(cuts, self._manifest())
        self.assertFalse(res["passed"])
        self.assertEqual(_rules(res), ["missing_cast_id"])
        self.assertEqual(res["errors"][0]["cut_id"], "c01")
        self.assertEqual(res["errors"][0]["severity"], "error")
        self.assertEqual(res["fix"], IG._FIX_MISSING_CAST)

    def test_unregistered_cast_id_is_hard_error(self):
        cuts = [{"id": "c01", "cast_id": "cast_9", "char": "hero"},
                {"id": "c02", "characters": [{"cast_id": "cast_1"}]}]
        res = IG.check_cast_id_registration(cuts, self._manifest())
        self.assertFalse(res["passed"])
        self.assertEqual(_rules(res), ["unregistered_cast_id"])
        self.assertEqual(res["errors"][0]["cast_ids"], ["cast_9"])
        self.assertEqual(res["errors"][0]["cut_id"], "c01")
        self.assertEqual(res["fix"], IG._FIX_UNREGISTERED_CAST)

    def test_manifest_path_resolves_relative_anchor(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            man = self._manifest()
            (td / "cast.json").write_text(json.dumps(man), encoding="utf-8")
            norm = IG.normalize_manifest(str(td / "cast.json"))
            self.assertEqual(Path(norm["cast"][0]["anchor_path"]),
                             (td / "lead.png").resolve())

    def test_invalid_manifest(self):
        with self.assertRaises(ValueError):
            IG.normalize_manifest({"cast": []})
        with self.assertRaises(ValueError):
            IG.normalize_manifest({"cast": [{"name": "no id"}]})
        with self.assertRaises(ValueError):
            IG.normalize_manifest({"cast": [{"cast_id": "a"}, {"cast_id": "a"}]})

    def test_manifest_only_report(self):
        res = IG.check_identity_gate(manifest=self._manifest())
        self.assertTrue(res["passed"])
        self.assertEqual(res["mode"], "manifest")
        self.assertEqual(res["metrics"]["cast_count"], 2)


class TestSignaturesPure(unittest.TestCase):
    def test_signature_from_rgb_and_compare(self):
        a = IG.signature_from_rgb(_frame(), 64, 36, use_numpy=False)
        b = IG.signature_from_rgb(_frame(brightness=5), 64, 36,
                                  use_numpy=False)
        self.assertEqual(a["schema"], "identity-signature/1")
        self.assertEqual(len(a["palette_hist"]), 64)
        self.assertEqual(len(a["hue_hist"]), 12)
        self.assertAlmostEqual(sum(a["palette_hist"]), 1.0, places=4)
        m = IG.compare_signatures(a, b)
        self.assertGreater(m["palette_similarity"], 0.97)
        self.assertGreater(m["style_similarity"], 0.9)
        self.assertLess(m["skin_tone_shift_deg"], 3.0)
        self.assertGreater(m["skin_coverage_ratio"], 0.9)

    def test_flat_style_changes_style_similarity(self):
        lined = IG.signature_from_rgb(_frame(lines=True), 64, 36,
                                      use_numpy=False)
        flat = IG.signature_from_rgb(_frame(smooth=True), 64, 36,
                                     use_numpy=False)
        self.assertGreater(lined["edge_density"], flat["edge_density"])
        m = IG.compare_signatures(lined, flat)
        self.assertLess(m["style_similarity"], 0.65)

    def test_wrong_palette_drops_palette_similarity(self):
        a = IG.signature_from_rgb(_frame(), 64, 36, use_numpy=False)
        warm = IG.signature_from_rgb(
            _frame(bg=(190, 120, 40), hair=(20, 15, 10),
                   outfit=(90, 60, 20)), 64, 36, use_numpy=False)
        m = IG.compare_signatures(a, warm)
        self.assertLess(m["palette_similarity"], 0.75)

    @unittest.skipUnless(_np is not None, "numpy not installed")
    def test_numpy_and_pure_paths_agree(self):
        raw = _frame()
        a = IG.signature_from_rgb(raw, 64, 36, use_numpy=False)
        b = IG.signature_from_rgb(raw, 64, 36, use_numpy=True)
        for key in ("edge_density", "line_density", "hue_sat_frac"):
            self.assertAlmostEqual(a[key], b[key], places=3, msg=key)
        for x, y in zip(a["palette_hist"], b["palette_hist"]):
            self.assertAlmostEqual(x, y, places=4)
        for x, y in zip(a["hue_hist"], b["hue_hist"]):
            self.assertAlmostEqual(x, y, places=4)
        for key in ("skin_frac", "dark_frac", "skin_hue", "skin_luma"):
            self.assertAlmostEqual(a["subject"][key], b["subject"][key],
                                   delta=1.0, msg=key)


# =====================================================================
# synthetic image / clip tests (need ffmpeg)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestSyntheticIdentityGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory(prefix="idgate_")
        cls.dir = Path(cls.td.name)
        cls.w, cls.h = 64, 36
        cls.anchor = cls.dir / "cast_anchor.png"
        _write_png(cls.anchor, _frame(), cls.w, cls.h)
        cls.manifest = {
            "schema": "cast-manifest/1",
            "cast": [{
                "cast_id": "cast_1", "name": "hero",
                "anchor_path": str(cls.anchor),
                "hair_color_hint": "chestnut-brown",
                "eye_color_hint": "emerald green",
                "outfit_lock": "white shirt, crimson tie, black blazer",
                "style_ref": "sculpted 3d depth lines",
            }],
        }

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def _img(self, name, rgb):
        p = self.dir / name
        _write_png(p, rgb, self.w, self.h)
        return p

    def test_pass_small_brightness_shift(self):
        p = self._img("pass.png", _frame(brightness=4))
        res = IG.compare_cut_identity(str(p), "cast_1", self.manifest)
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(res["verdict"], "pass")
        self.assertEqual(res["schema"], "identity-gate/1")
        self.assertEqual(res["mode"], "compare_identity")
        self.assertEqual(res["checks"]["identity_drift"], "pass")
        self.assertEqual(res["checks"]["style_drift"], "pass")
        self.assertGreater(res["metrics"]["worst"]["palette_similarity"], 0.95)

    def test_palette_drift_is_blocked(self):
        p = self._img("hue.png", _frame(bg=(190, 120, 40),
                                        hair=(20, 15, 10),
                                        outfit=(90, 60, 20)))
        res = IG.compare_cut_identity(str(p), "cast_1", self.manifest)
        self.assertFalse(res["passed"])
        self.assertIn("identity_drift_blocked", _rules(res))
        bases = [e.get("basis") for e in res["errors"]]
        self.assertIn("anchor_palette", bases)
        self.assertEqual(res["fix"], IG._FIX_IDENTITY)

    def test_style_drift_is_blocked(self):
        p = self._img("flat.png", _frame(smooth=True))
        res = IG.compare_cut_identity(str(p), "cast_1", self.manifest)
        self.assertFalse(res["passed"])
        self.assertIn("style_drift_blocked", _rules(res))
        self.assertEqual(res["fix"], IG._FIX_STYLE)

    def test_thresholds_are_tunable(self):
        p = self._img("hue_tunable.png", _frame(bg=(120, 100, 95),
                                                hair=(70, 55, 45)))
        strict = IG.compare_cut_identity(
            str(p), "cast_1", self.manifest,
            options={"min_palette_similarity": 0.999})
        self.assertFalse(strict["passed"])
        loose = IG.compare_cut_identity(
            str(p), "cast_1", self.manifest,
            options={"min_palette_similarity": 0.10,
                     "min_skin_coverage_ratio": 0.0,
                     "max_skin_tone_shift_deg": 360.0})
        self.assertTrue(loose["passed"], loose.get("errors"))

    def test_clip_morph_inside_one_clip_is_blocked(self):
        clip = self.dir / "morph.mp4"
        _write_clip(clip, [_frame(),
                           _frame(bg=(190, 120, 40), hair=(20, 15, 10),
                                  outfit=(90, 60, 20))], self.w, self.h)
        res = IG.compare_cut_identity(str(clip), "cast_1", self.manifest,
                                      options={"in_s": 0.0, "out_s": 3.0})
        self.assertFalse(res["passed"])
        bases = [e.get("basis") for e in res["errors"]]
        self.assertIn("internal_palette", bases)
        self.assertEqual(res["metrics"]["internal_drift"]["pairs"], 3)

    def test_clip_stable_passes_and_samples_in_s_mid_tail(self):
        clip = self.dir / "stable.mp4"
        _write_clip(clip, [_frame(), _frame(brightness=3)], self.w, self.h)
        res = IG.compare_cut_identity(str(clip), "cast_1", self.manifest,
                                      options={"in_s": 0.0, "out_s": 3.0})
        self.assertTrue(res["passed"], res.get("errors"))
        self.assertEqual(len(res["metrics"]["sample_times_s"]), 3)
        self.assertTrue(res["metrics"]["is_clip"])

    def test_precomputed_anchor_signature_and_turnaround_skip(self):
        sig = IG.build_anchor_signature(str(self.anchor))
        man = {"schema": "cast-manifest/1", "cast": [{
            "cast_id": "cast_1", "name": "hero",
            "anchor_path": str(self.dir / "missing.png"),
            "anchor_signature": sig,
            "anchor_kind": "turnaround_sheet",
        }]}
        p = self._img("anything.png", _frame(bg=(190, 120, 40)))
        res = IG.compare_cut_identity(str(p), "cast_1", man)
        self.assertTrue(res["metrics"]["anchor"]["signature_from_precomputed"])
        self.assertTrue(res["passed"], res.get("errors"))  # anchor metrics skipped
        self.assertEqual(res["checks"]["anchor_comparison"], "skipped")
        # internal drift still runs, but an image has no pairs
        self.assertIsNone(res["metrics"]["internal_drift"])

    def test_errors_for_bad_inputs(self):
        p = self._img("bad_inputs.png", _frame())
        res = IG.compare_cut_identity(str(p), "cast_404", self.manifest)
        self.assertFalse(res["passed"])
        self.assertEqual(_rules(res), ["unregistered_cast_id"])
        man = {"schema": "cast-manifest/1", "cast": [{
            "cast_id": "cast_1", "name": "hero",
            "anchor_path": str(self.dir / "does_not_exist.png")}]}
        res2 = IG.compare_cut_identity(str(p), "cast_1", man)
        self.assertFalse(res2["passed"])
        self.assertEqual(_rules(res2), ["anchor_unavailable"])
        res3 = IG.compare_cut_identity(str(self.dir / "missing.mp4"),
                                       "cast_1", self.manifest)
        self.assertFalse(res3["passed"])
        self.assertEqual(_rules(res3), ["cut_unreadable"])
        with self.assertRaises(ValueError):
            IG.compare_cut_identity("", "cast_1", self.manifest)
        with self.assertRaises(ValueError):
            IG.compare_cut_identity(str(p), "", self.manifest)

    def test_combined_gate_clip_and_cuts(self):
        p = self._img("combined.png", _frame(brightness=2))
        res = IG.check_identity_gate(clip=str(p), cast_id="cast_1",
                                     manifest=self.manifest)
        self.assertTrue(res["passed"])
        cuts = [{"id": "c1", "seed_source": "still:c1", "cast_id": "cast_1"},
                {"id": "c2", "seed_source": "overlap:c1", "cast_id": "cast_1"},
                {"id": "c3", "seed_source": "overlap:c2", "cast_id": "cast_1"},
                {"id": "c4", "seed_source": "overlap:c3", "cast_id": "cast_1"}]
        res2 = IG.check_identity_gate(cuts=cuts, manifest=self.manifest)
        self.assertFalse(res2["passed"])
        self.assertEqual(res2["mode"], "plan")
        self.assertEqual(_rules(res2), ["overlap_chain_too_deep"])
        with self.assertRaises(ValueError):
            IG.check_identity_gate()
        with self.assertRaises(ValueError):
            IG.check_identity_gate(clip=str(p), manifest=self.manifest)

    def test_cli_sign_chain_compare(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "identity_gate.py"), "sign",
             "--image", str(self.anchor)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        sig = json.loads(proc.stdout)
        self.assertEqual(sig["schema"], "identity-signature/1")

        plan = self.dir / "plan.json"
        plan.write_text(json.dumps([
            {"id": "c1", "seed_source": "still:c1"},
            {"id": "c2", "seed_source": "overlap:c1"},
            {"id": "c3", "seed_source": "overlap:c2"},
            {"id": "c4", "seed_source": "overlap:c3"}]), encoding="utf-8")
        proc2 = subprocess.run(
            [sys.executable, str(ROOT / "identity_gate.py"), "chain",
             "--cuts", str(plan)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc2.returncode, 1)
        self.assertIn("overlap_chain_too_deep", proc2.stdout)

        man_path = self.dir / "manifest.json"
        man_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        p = self._img("cli.png", _frame(brightness=3))
        proc3 = subprocess.run(
            [sys.executable, str(ROOT / "identity_gate.py"), "compare",
             "--clip", str(p), "--cast-id", "cast_1",
             "--manifest", str(man_path)],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc3.returncode, 0, proc3.stderr[-300:])
        self.assertTrue(json.loads(proc3.stdout)["passed"])

    def test_pipeline_and_server_wiring(self):
        import pipeline as P
        res = P.identity_gate_check(
            cuts=[{"id": "c1", "seed_source": "still:c1", "cast_id": "cast_1"}],
            manifest=self.manifest)
        self.assertEqual(res["schema"], "identity-gate/1")
        self.assertTrue(res["passed"])
        with self.assertRaises(ValueError):
            P.identity_gate_check()

        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            tool = next(t for t in tools
                        if t.name == "identity_gate_check")
            self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool(
                "identity_gate_check",
                {"cuts": [{"id": "c1", "seed_source": "overlap:x"},
                          {"id": "c2", "seed_source": "overlap:c1"},
                          {"id": "c3", "seed_source": "overlap:c2"}]})
            body = call.structured_content
            self.assertEqual(body["schema"], "identity-gate/1")
            self.assertFalse(body["passed"])
            self.assertEqual(body["errors"][0]["rule"],
                             "overlap_chain_too_deep")

        asyncio.run(run())


# =====================================================================
# real baseline — today's full_v5 (skipped when absent / CI)
# =====================================================================

@unittest.skipUnless(HAVE_FFMPEG and V5_CUT_PLAN.is_file(),
                     "full_v5 cut_plan not present in this workspace")
class TestRealFullV5Baseline(unittest.TestCase):
    def test_chain_depth_catches_full_v5(self):
        res = IG.check_overlap_chain_depth(str(V5_CUT_PLAN))
        self.assertFalse(res["passed"])
        cut_ids = [e["cut_id"] for e in res["errors"]]
        for cid in ("c09", "c17", "c31", "c36", "c37", "c38", "c41", "c42"):
            self.assertIn(cid, cut_ids)
        self.assertEqual(res["metrics"]["max_chain_depth_seen"], 9)
        deepest = [e for e in res["errors"] if e["cut_id"] == "c42"][0]
        self.assertEqual(deepest["chain_depth"], 9)
        self.assertEqual(deepest["chain"][0], "c34")
        self.assertEqual(deepest["chain"][-1], "c42")

    def test_cast_registration_catches_full_v5_no_cast_ids(self):
        man = {"schema": "cast-manifest/1", "cast": [
            {"cast_id": "cast_1", "name": "hero",
             "anchor_path": str(ANCHORS / "lead_v5.png"),
             "hair_color_hint": "chestnut-brown", "eye_color_hint": "emerald",
             "outfit_lock": "blazer", "style_ref": "sculpted 3d"}]}
        res = IG.check_cast_id_registration(str(V5_CUT_PLAN), man)
        self.assertFalse(res["passed"])
        self.assertEqual(len(res["errors"]), 42)
        self.assertTrue(all(e["rule"] == "missing_cast_id"
                            for e in res["errors"]))

    def test_compare_cast_1_real_cuts(self):
        man = {"schema": "cast-manifest/1", "cast": [{
            "cast_id": "cast_1", "name": "서준",
            "anchor_path": str(ANCHORS / "lead_v5.png"),
            "hair_color_hint": "chestnut-brown", "eye_color_hint": "emerald",
            "outfit_lock": "blazer", "style_ref": "sculpted 3d"}]}
        cuts = {c["id"]: c for c in json.loads(
            V5_CUT_PLAN.read_text(encoding="utf-8"))}
        out = {}
        for cid in ("c01", "c04", "c17", "c34", "c35"):
            clip = V5_CLIPS / f"{cid}_raw.mp4"
            if not clip.is_file():
                self.skipTest(f"{clip} missing")
            res = IG.compare_cut_identity(
                str(clip), "cast_1", man,
                options={"in_s": 2.5, "out_s": cuts[cid]["dur_s"]})
            out[cid] = res
            self.assertEqual(res["schema"], "identity-gate/1")
            self.assertIn("worst", res["metrics"])
        # on-model cuts pass the pixel proxies
        self.assertTrue(out["c01"]["passed"], out["c01"].get("errors"))
        self.assertTrue(out["c04"]["passed"], out["c04"].get("errors"))
        self.assertTrue(out["c17"]["passed"], out["c17"].get("errors"))
        # measured palette similarity is reported for every cut
        for cid, res in out.items():
            w = res["metrics"]["worst"]
            self.assertIsNotNone(w["palette_similarity"], cid)
            self.assertIsNotNone(w["style_similarity"], cid)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
