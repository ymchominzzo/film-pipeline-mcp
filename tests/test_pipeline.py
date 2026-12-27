#!/usr/bin/env python3
"""Tests for film-pipeline-mcp (pipeline.py, loader.py, skills_index.py).

Run from anywhere:

    python3 tests/test_pipeline.py

needs only the standard library + Pillow (framecheck's dependency).
The MCP server smoke test (TestMcpServer) runs when the ``mcp`` package is
installed and is skipped otherwise — pipeline.py itself never imports mcp.
Prints ``ALL PASS (N tests)`` and exits 0 when everything passes.
"""
from __future__ import annotations

import asyncio
import copy
import functools
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import loader  # noqa: E402
import pipeline as P  # noqa: E402

try:  # optional: only the server smoke test needs it
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

try:
    import server as mcp_server  # noqa: E402
    HAVE_MCP = True
except Exception:  # mcp not installed — pipeline tests still run
    mcp_server = None
    HAVE_MCP = False


# ---------------------------------------------------------------- fixtures

EXAMPLE_DSL = (loader.repo_dir("stillgen") / "examples" / "example.sf").read_text(
    encoding="utf-8")

TRACE_ID = "beat:duel>shot:wide-1>dsl:knight-v1"

METADATA = {
    "model": "example-model", "seed": 42, "sampler": "euler_a",
    "steps": 30, "guidance": 7.5, "condition_conflict": "none",
}

LOCK = {
    "character_id": "knight-1",
    "invariants": ["gold crown", "red glowing sword only"],
    "references": [{"role": "identity", "ref": "sheet-knight.png",
                    "priority": 1}],
    "forbidden_changes": ["extra fingers"],
}

SKELETON = {
    "joints": {"shoulder": [0.3, 0.7], "wrist": [0.5, 0.6]},
    "edges": [["shoulder", "wrist"]],
    "contacts": ["wrist"],
}

TIMELINE = {
    "stage": "execute",
    "segments": [{
        "t_start": 0, "t_end": 4, "subject": "검사", "scene": "골목",
        "motion": "칼을 들어 올림", "spatial": "화면 왼쪽",
        "camera": {"lens_mm": 35, "move": "고정"},
        "transition": "hard_cut", "subtitle": "온다",
    }],
}

DECLARATION = {
    "subject": "the crowned knight on the bridge",
    "character_weights": {"confidence": 0.8, "aggression": 0.6},
    "facs": {"AU4": "C", "AU12": "B"},
    "timing": {"cadence": "3s", "anticipation_ms": 160},
    "timeline": TIMELINE,
    "negative": ["watermark", "text"],
}

DSL_PASS = ("actor A = biped(mass=60)\n"
            "A at(0,0)\n"
            "A | move(dir=+x, speed=1)\n")

DSL_FAIL = """physics preset=realistic
actor A = biped(mass=70, scale=1.0)
actor B = biped(mass=65, scale=1.0)
A at(-1.0, 0)
B at(1.0, 0)
A | move(dir=+x, speed=2)
B | move(dir=-x, speed=1)
on collide(A, B) ->
A | jump_out(vy=0.1, vx_rel=0.0, height=0.5)
"""

STILLGEN_ONLY_TEXT = """\
subject: a single cat
action: sitting and looking at the camera
setting: a quiet studio
style: soft photographic portrait
lighting: warm key light
negative: blurry
model: m
seed: 42
sampler: euler_a
steps: 30
guidance: 7.5
width: 1024
height: 1024
condition_conflict: none
trace_id: dsl:cat-v1
skill_packs: stillgen@{sha}
"""


def prepare_shot_full(*args, **kwargs):
    """Legacy full shot-pack/1 (detail=full) — pre-2026-12-22 default shape."""
    kwargs["full"] = True
    return P.prepare_shot(*args, **kwargs)


@functools.lru_cache(maxsize=1)
def shot_pack() -> dict:
    """Full prepare_shot pack used by several tests (built once)."""
    return prepare_shot_full(
        declaration=DECLARATION, stillframe_dsl=EXAMPLE_DSL,
        beat="duel", shot="wide-1", dsl_slug="knight-v1",
        character_lock=LOCK, skeleton=SKELETON, negative=["blurry"],
        metadata=METADATA,
    )


def make_bands_png(path: str, width: int = 1024, height: int = 576,
                   bands=(("#8A94A6", 0.6), ("#D8DEE6", 0.3),
                          ("#C93A2E", 0.1))) -> str:
    """Write a flat-colour vertical-bands PNG matching the example palette."""
    img = Image.new("RGB", (width, height))
    px = img.load()
    x0 = 0
    for i, (hexcolour, share) in enumerate(bands):
        rgb = tuple(int(hexcolour[j:j + 2], 16) for j in (1, 3, 5))
        x1 = width if i == len(bands) - 1 else x0 + int(round(width * share))
        for x in range(x0, x1):
            for y in range(height):
                px[x, y] = rgb
        x0 = x1
    img.save(path)
    return path


def rules_of(verdict: dict) -> list[str]:
    return [w.get("rule") for w in verdict.get("warnings") or []]


def vector_png_sequence(dir_path: Path, prefix: str = "vl", n: int = 48):
    """Synthetic frames for the vector-layer proxies (lag 4 camera follow).

    Subject (red) moves right 3px/frame on frames 8..19; three background
    depth layers (blue near, green mid, yellow far) move left 3/2/1 px/frame
    on frames 12..23 — a 4-frame lag behind the subject.
    """
    from PIL import ImageDraw
    frames = []
    subj_x, near_x, mid_x, far_x = 20, 90, 90, 90
    for t in range(n):
        if 8 <= t <= 19:
            subj_x += 3
        if 12 <= t <= 23:
            near_x -= 3
            mid_x -= 2
            far_x -= 1
        im = Image.new("RGB", (120, 100), (128, 128, 128))
        d = ImageDraw.Draw(im)
        d.rectangle([near_x, 0, near_x + 7, 24], fill=(0, 0, 255))
        d.rectangle([mid_x, 30, mid_x + 7, 54], fill=(0, 255, 0))
        d.rectangle([far_x, 60, far_x + 7, 84], fill=(255, 255, 0))
        d.rectangle([subj_x, 88, subj_x + 7, 95], fill=(255, 0, 0))
        path = dir_path / f"{prefix}_{t:03d}.png"
        im.save(path)
        frames.append(str(path))
    return frames


VECTOR_BG_LAYERS = [
    {"name": "near", "colour": "#0000FF", "depth": 0.2},
    {"name": "mid", "colour": "#00FF00", "depth": 0.5},
    {"name": "far", "colour": "#FFFF00", "depth": 0.8},
]


# ---------------------------------------------------------------- entity_time

def _et_seg(a, b, **kw):
    seg = {"t_start": a, "t_end": b, "subject": "카페",
           "scene": "아침 카페", "motion": "걸음", "spatial": "화면 중앙",
           "camera": {"lens_mm": 35, "move": "각도 고정"},
           "transition": "hard_cut"}
    seg.update(kw)
    return seg


ET_FREEZE_TIMELINE = {"stage": "execute", "segments": [
    _et_seg(0, 2, motion="컵이 테이블에서 떨어지기 시작"),
    _et_seg(2, 8, motion="protagonist가 걸어 컵을 잡아 올림",
            entity_time=[
                {"entity": "protagonist", "rate": 1.0, "color": "full"},
                {"entity": "others", "rate": 0.0, "color": "desaturated"},
                {"entity": "cup", "rate": 0.0, "color": "desaturated",
                 "release_on_contact": "protagonist"}],
            state_diff={"contacts": [{
                "entity": "cup", "with": "protagonist",
                "contact_start_s": 3.2, "contact_end_s": 6.4}]}),
    _et_seg(8, 10, motion="사람들이 평소처럼 움직임",
            entity_time=[{"entity": "others", "rate": 1.0,
                          "color": "full"}]),
]}


def entity_time_freeze_sequence(dir_path: Path, prefix: str = "etf"):
    """6 freeze frames (static bg/cup, moving protagonist) + release frame."""
    from PIL import ImageDraw
    w, h = 80, 60
    frames = []

    def make(path, prot_x, cup_col=(210, 210, 210), bg=(100, 100, 100)):
        im = Image.new("RGB", (w, h), bg)
        d = ImageDraw.Draw(im)
        d.rectangle([prot_x, 30, prot_x + 7, 50], fill=(255, 0, 0))
        d.rectangle([60, 10, 69, 19], fill=cup_col)
        im.save(path)
        return str(path)

    for t in range(6):
        frames.append(make(dir_path / f"{prefix}_{t:03d}.png", 10 + 2 * t))
    frames.append(make(dir_path / f"{prefix}_006.png", 20,
                       cup_col=(255, 140, 0), bg=(130, 100, 70)))
    return frames


def entity_time_speed_sequence(dir_path: Path, prefix: str = "ets",
                               prot_dx: int = 4, oth_dx: int = 1, n: int = 5):
    """Accelerated segment: protagonist (red) fast, other entity (blue) slow."""
    from PIL import ImageDraw
    w, h = 80, 60
    frames = []
    for t in range(n):
        im = Image.new("RGB", (w, h), (100, 100, 100))
        d = ImageDraw.Draw(im)
        d.rectangle([5 + prot_dx * t, 5, 14 + prot_dx * t, 20],
                    fill=(255, 0, 0))
        d.rectangle([5 + oth_dx * t, 40, 14 + oth_dx * t, 55],
                    fill=(0, 0, 255))
        path = dir_path / f"{prefix}_{t:03d}.png"
        im.save(path)
        frames.append(str(path))
    return frames


# =====================================================================
# loader
# =====================================================================

class TestLoader(unittest.TestCase):
    def test_all_12_repos_found(self):
        paths = loader.repo_paths()
        self.assertEqual(set(paths), set(loader.REPOS))
        self.assertEqual(len(paths), 12)
        for name, path in paths.items():
            self.assertTrue(path.is_dir(), f"{name}: {path}")
        self.assertEqual(len(loader.ENGINE_REPOS), 5)
        self.assertEqual(len(loader.SKILL_PACK_REPOS), 7)
        self.assertEqual(len(loader.skill_pack_dirs()), 7)

    def test_engine_modules_load_without_engine_collision(self):
        choreo = loader.choreo_engine()
        stillframe = loader.stillframe_engine()
        self.assertIsNot(choreo, stillframe)
        self.assertNotEqual(choreo.__name__, stillframe.__name__)
        self.assertEqual(Path(choreo.__file__).parent.name, "choreo")
        self.assertEqual(Path(stillframe.__file__).parent.name, "Stillframe")
        # both files are called engine.py — the loader kept them apart
        self.assertEqual(Path(choreo.__file__).name, "engine.py")
        self.assertEqual(Path(stillframe.__file__).name, "engine.py")
        self.assertTrue(hasattr(choreo, "parse") and hasattr(choreo, "evaluate"))
        self.assertTrue(hasattr(stillframe, "canonical_palette"))
        # the other engines load and expose their entry points
        self.assertTrue(hasattr(loader.canvaslint(), "lint_text"))
        self.assertTrue(hasattr(loader.framecheck(), "palette_check"))
        self.assertTrue(hasattr(loader.framecheck_video(), "video_time_check"))
        self.assertTrue(hasattr(loader.stillgen(), "compile_request"))
        self.assertTrue(hasattr(loader.choreo_prompt_compile(), "compile_prompt"))
        self.assertTrue(hasattr(loader.choreo_video_extract(), "extract_video"))

    def test_repo_pins_are_40hex_commits(self):
        pins = loader.repo_pins()
        self.assertEqual(set(pins), set(loader.REPOS))
        for name, sha in pins.items():
            self.assertRegex(sha, r"^[0-9a-f]{40}$", name)
        head = subprocess.run(
            ["git", "-C", str(loader.repo_dir("canvaslint")), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True).stdout.strip().lower()
        self.assertEqual(pins["canvaslint"], head)
        self.assertEqual(loader.missing_pins(pins), [])

    def test_status_resource_payload(self):
        st = loader.status()
        self.assertEqual(st["schema"], "film-pipeline-repos/1")
        self.assertEqual(len(st["repos"]), 12)
        self.assertTrue(all(info["found"] for info in st["repos"].values()))
        self.assertTrue(all(info["commit"] for info in st["repos"].values()))
        self.assertEqual(st["missing_pins"], [])


# =====================================================================
# skills_index / skill_get
# =====================================================================

def _disk_skill_counts() -> dict[str, int]:
    """Ground-truth SKILL.md count per skill pack, read from the checkouts.

    The index is built from these files, so assertions follow the skill
    packs as they grow (e.g. danceskill 10 -> 16) instead of hard-coding a
    stale total.
    """
    counts: dict[str, int] = {}
    for pack, root in loader.skill_pack_dirs().items():
        counts[pack] = sum(
            1 for md in root.glob("*/SKILL.md")
            if md.is_file() and not md.parent.name.startswith("."))
    return counts


class TestSkillsIndex(unittest.TestCase):
    def test_index_counts_and_entry_shape(self):
        idx = P.skills_index()
        self.assertEqual(idx["schema"], "skills-index/1")
        expected = _disk_skill_counts()
        total = sum(expected.values())
        self.assertGreaterEqual(total, 1)
        self.assertEqual(idx["count"], total)
        self.assertEqual({p: info["skill_count"]
                          for p, info in idx["packs"].items()}, expected)
        self.assertEqual(sum(info["skill_count"]
                             for info in idx["packs"].values()), total)
        ids = set()
        with_headings = 0
        for entry in idx["skills"]:
            self.assertEqual(entry["id"], f"{entry['pack']}/{entry['skill']}")
            self.assertTrue(entry["title"])
            self.assertTrue(entry["summary"])
            self.assertIsInstance(entry["headings"], list)
            if entry["headings"]:
                with_headings += 1
            self.assertRegex(entry["hash"], r"^[0-9a-f]{12}$")
            self.assertTrue(entry["path"].endswith("/SKILL.md"))
            self.assertNotIn("_file", entry)
            ids.add(entry["id"])
        # 3 short directingskill files are bullet lists without ## headings
        self.assertGreaterEqual(with_headings, total - 3)
        self.assertEqual(len(ids), total)
        self.assertIn("affectskill/facial-facs", ids)
        self.assertIn("swordskill/kendo", ids)
        self.assertIn("directingskill/timeline-spec", ids)
        self.assertIn("directingskill/post-edit-beat-trim", ids)
        self.assertIn("directingskill/i2v-anchor", ids)

    def test_pack_filter_and_query(self):
        disk = _disk_skill_counts()
        sword = P.skills_index(pack="swordskill")
        self.assertEqual(sword["count"], disk["swordskill"])
        self.assertEqual(sword["packs"]["swordskill"]["skill_count"],
                         disk["swordskill"])
        self.assertEqual(sword["packs"]["worldskill"]["skill_count"], 0)
        facs = P.skills_index(query="FACS")
        self.assertIn("affectskill/facial-facs",
                      [e["id"] for e in facs["skills"]])
        kendo = P.skills_index(query="검도")
        self.assertIn("swordskill/kendo", [e["id"] for e in kendo["skills"]])
        with self.assertRaises(ValueError):
            P.skills_index(pack="nosuchpack")

    def test_skill_get(self):
        got = P.skill_get("affectskill/facial-facs")
        self.assertEqual(got["schema"], "skill/1")
        self.assertEqual(got["id"], "affectskill/facial-facs")
        self.assertEqual(got["title"], "Facial FACS")
        self.assertTrue(got["content"].startswith("# Facial FACS"))
        self.assertIn("## 감정별 AU 조합 (전형 패턴)", got["headings"])
        # alternative addressing: pack+skill and skill:// URI
        by_pair = P.skill_get(pack="swordskill", skill="kendo")
        by_uri = P.skill_get("skill://swordskill/kendo")
        self.assertEqual(by_pair["id"], by_uri["id"])
        self.assertIn("# kendo", by_uri["content"])
        # metadata only
        meta_only = P.skill_get("swordskill/kendo", include_content=False)
        self.assertIsNone(meta_only["content"])
        self.assertTrue(meta_only["summary"])
        with self.assertRaises(KeyError):
            P.skill_get("swordskill/no-such-skill")
        with self.assertRaises(ValueError):
            P.skill_get("justoneword")


# =====================================================================
# Canvaslint / Stillframe wrappers
# =====================================================================

class TestCanvaslintAndStillframe(unittest.TestCase):
    def test_canvaslint_compare_ab(self):
        base = {"model": "m1", "seed": 42, "steps": 30}
        ok = P.canvaslint_compare_ab(base, {**base, "seed": 43})
        self.assertTrue(ok["passed"])
        self.assertEqual(ok["changed_fields"], ["seed"])
        bad = P.canvaslint_compare_ab(base, {**base, "seed": 43, "steps": 40})
        self.assertFalse(bad["passed"])
        self.assertIn("ab_single_variable",
                      [i["rule"] for i in bad["issues"]])

    def test_stillframe_example(self):
        verdict = P.stillframe_evaluate(EXAMPLE_DSL)
        self.assertEqual(verdict["schema"], "verdict/1")
        self.assertEqual(verdict["tool"], "stillframe")
        self.assertTrue(verdict["passed"])
        self.assertEqual(verdict["errors"], [])
        self.assertTrue(P.stillframe_check(EXAMPLE_DSL)["ok"])
        palette = P.stillframe_palette(EXAMPLE_DSL)
        self.assertEqual([p["name"] for p in palette],
                         ["steel", "mist", "ember"])
        self.assertEqual([p["share"] for p in palette], [0.6, 0.3, 0.1])
        for entry in palette:
            self.assertRegex(entry["hex"], r"^#[0-9A-Fa-f]{6}$")
            self.assertEqual(entry["colorspace"], "srgb")


# =====================================================================
# stillgen -> Canvaslint end-to-end (warning 0)
# =====================================================================

class TestStillgenToCanvaslintE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = P.stillgen_compile(
            EXAMPLE_DSL, negative=["blurry"], trace_id=TRACE_ID,
            metadata=METADATA, full=True)

    def test_e2e_passes_with_zero_warnings(self):
        b = self.bundle
        self.assertTrue(b["passed"])
        lint = b["canvaslint"]
        self.assertEqual(lint["schema"], "verdict/1")
        self.assertTrue(lint["passed"])
        self.assertEqual(lint["errors"], [])
        self.assertEqual(lint["warnings"], [])
        self.assertEqual(lint["issues"], [])
        self.assertEqual(lint["trace_id"], TRACE_ID)
        self.assertNotIn("skill_packs_unknown", rules_of(lint))
        self.assertEqual(lint["content_hash"], b["content_hash"])
        self.assertEqual(b["content_hash"], b["stillgen_content_hash"])
        # the same text re-linted (turned into a file-like string) is clean
        self.assertEqual(P.canvaslint_lint(b["canvaslint_text"], full=True)["issues"], [])
        # stillgen's own declaration judgement agrees
        self.assertTrue(b["validate"]["passed"])
        self.assertEqual(b["validate"]["warnings"], [])

    def test_skill_packs_cover_all_12_repos_including_stillgen(self):
        b = self.bundle
        pins = b["skill_packs"]
        self.assertEqual(set(pins), set(loader.REPOS))
        self.assertIn("stillgen", pins)
        self.assertEqual(len(pins), 12)
        for sha in pins.values():
            self.assertRegex(sha, r"^[0-9a-f]{40}$")
        self.assertEqual(b["canvaslint"]["skill_packs"], pins)
        line = [ln for ln in b["canvaslint_text"].splitlines()
                if ln.startswith("skill_packs:")]
        self.assertEqual(len(line), 1)
        self.assertIn("stillgen@" + pins["stillgen"], line[0])

    def test_stillgen_pack_alone_lints_without_warning(self):
        # Closes the old gap: skill_packs: stillgen@<40hex> used to raise
        # skill_packs_unknown in Canvaslint. Now: zero warnings.
        sha = "a" * 40
        text = STILLGEN_ONLY_TEXT.format(sha=sha)
        result = P.canvaslint_lint(text, full=True)
        self.assertTrue(result["passed"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["skill_packs"], {"stillgen": sha})
        self.assertEqual(result["trace_id"], "dsl:cat-v1")


# =====================================================================
# prepare_shot (Flow front-end) + trace/1
# =====================================================================

class TestPrepareShot(unittest.TestCase):
    def test_pack_shape_passed_and_trace(self):
        pack = shot_pack()
        self.assertEqual(pack["schema"], "shot-pack/1")
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertEqual(pack["stage_passed"], {
            "stillframe": True, "stillgen": True,
            "canvaslint": True, "timeline_compile": True,
            "blocking": True,
        })
        trace = pack["trace"]
        self.assertEqual(trace["trace_schema"], "trace/1")
        self.assertEqual(trace["trace_id"], TRACE_ID)
        self.assertEqual(pack["trace_id"], TRACE_ID)
        self.assertRegex(trace["content_hash"], r"^[0-9a-f]{12}$")
        self.assertEqual(trace["content_hash"], pack["canvaslint"]["content_hash"])
        self.assertEqual(trace["skill_packs"], loader.repo_pins())
        self.assertEqual(trace["skill_packs_missing"], [])

    def test_canvaslint_trace_1_fields(self):
        pack = shot_pack()
        lint = pack["canvaslint"]
        self.assertTrue(lint["passed"])
        self.assertEqual(lint["issues"], [])
        self.assertEqual(lint["errors"], [])
        self.assertEqual(lint["warnings"], [])
        self.assertEqual(lint["trace_id"], TRACE_ID)
        self.assertRegex(lint["content_hash"], r"^[0-9a-f]{12}$")
        self.assertEqual(len(lint["skill_packs"]), 12)
        self.assertIn("@", pack["declarations"]["canvaslint_text"])
        # token present verbatim in the exported declaration
        self.assertIn(f"trace_id: {TRACE_ID}", pack["declarations"]["canvaslint_text"])

    def test_flow_prompt_palette_and_review_spec(self):
        pack = shot_pack()
        flow = pack["flow"]
        prompt = flow["prompt"]
        self.assertTrue(prompt)
        # stillgen (image spec) fragments
        self.assertIn("a crowned knight", prompt)
        self.assertIn("blocking a diagonal cut", prompt)
        # choreo (motion/emotion/timeline) fragments
        self.assertIn("confidence 축:", prompt)  # axis key kept verbatim
        self.assertIn("aggression 축:", prompt)
        self.assertIn("[0–4초] 검사, 골목, 칼을 들어 올림, 화면 왼쪽, 카메라 고정",
                      prompt)
        self.assertIn("캐릭터 고정: gold crown; red glowing sword only", prompt)
        self.assertEqual(flow["negative"], ["blurry", "extra fingers",
                                            "watermark", "text"])
        self.assertEqual([p["hex"] for p in flow["palette"]],
                         ["#8A94A6", "#D8DEE6", "#C93A2E"])
        self.assertEqual(flow["dimensions"], {"width": 1024, "height": 576})
        self.assertEqual([r["role"] for r in flow["references"]], ["identity"])
        self.assertEqual([c["kind"] for c in flow["conditions"]], ["skeleton"])
        spec = pack["review_spec"]
        self.assertEqual(spec["trace_id"], TRACE_ID)
        self.assertEqual(spec["dimensions"], {"width": 1024, "height": 576})
        self.assertEqual(spec["declared_palette"], flow["palette"])
        # timeline compile result is kept in its stage
        timeline = pack["stages"]["timeline"]
        self.assertTrue(timeline["passed"])
        self.assertEqual(timeline["timeline_json"]["events"][0]["subtitle"], "온다")
        self.assertEqual(timeline["critique_pair"]["critique"], None)

    def test_human_review_boundaries_are_reported(self):
        pack = shot_pack()
        hr = pack["human_review"]
        self.assertTrue(hr["always_human"])
        self.assertTrue(any("생성 모델" in s for s in hr["always_human"]))
        # stillframe example.sf has 2 non-blocking warnings -> surfaced as item
        names = [item["check"] for item in hr["items"]]
        self.assertIn("stillframe", names)

    def test_declaration_only_shot(self):
        pack = prepare_shot_full(declaration={"character_weights":
                                           {"confidence": 0.2}},
                              trace_id="beat:b1>shot:s1>dsl:d1")
        self.assertTrue(pack["passed"])
        self.assertIsNone(pack["stages"]["stillframe"])
        self.assertIsNone(pack["review_spec"])
        self.assertTrue(pack["flow"]["prompt"])
        self.assertEqual(pack["trace"]["trace_id"], "beat:b1>shot:s1>dsl:d1")
        self.assertEqual(pack["stages"]["choreo"]["schema"], "prompt-compile/1")

    def test_missing_trace_id_warns_but_passes(self):
        pack = prepare_shot_full(stillframe_dsl=EXAMPLE_DSL, negative=["blurry"],
                              metadata=METADATA)
        self.assertIsNotNone(pack["canvaslint"])
        self.assertTrue(pack["canvaslint"]["passed"])
        self.assertIn("trace_id_missing", rules_of(pack["canvaslint"]))
        self.assertTrue(pack["passed"])  # warning only, legacy compatible
        self.assertIsNone(pack["trace_id"])
        self.assertTrue(pack["human_review"]["required"])

    def test_trace_helpers(self):
        self.assertEqual(P.build_trace_id(trace_id=" beat:a > shot:b "),
                         "beat:a>shot:b")
        self.assertEqual(P.build_trace_id(beat="b", shot="s", dsl="d"),
                         "beat:b>shot:s>dsl:d")
        self.assertIsNone(P.build_trace_id())
        with self.assertRaises(ValueError):
            P.build_trace_id(beat="Bad Slug")
        with self.assertRaises(ValueError):
            P.build_trace_id(trace_id="shot:b>beat:a")  # out of order
        self.assertTrue(P.validate_trace_id("beat:a>shot:b>dsl:c>frame:f>check:k"))

    def test_no_input_raises(self):
        with self.assertRaises(ValueError):
            prepare_shot_full()

    def test_review_checks_are_embedded(self):
        pack = prepare_shot_full(
            stillframe_dsl=EXAMPLE_DSL, beat="b", shot="s", dsl_slug="d",
            negative=["blurry"], metadata=METADATA,
            review_checks={"contact": {"colour_a": "#FF00FF",
                                       "colour_b": "#00FFFF"}},
        )
        self.assertEqual(pack["review_spec"]["checks"]["contact"]["colour_a"],
                         "#FF00FF")
        self.assertEqual(pack["review_spec"]["trace_id"], "beat:b>shot:s>dsl:d")

    def test_vector_layers_embedded_in_pack(self):
        decl = P.motion_vector_presets("sword_clash")
        decl["proxies"] = {"subject_colour": "#FF0000",
                           "background_layers": VECTOR_BG_LAYERS,
                           "camera_direction": 1}
        pack = prepare_shot_full(
            stillframe_dsl=EXAMPLE_DSL, beat="duel", shot="wide-1",
            dsl_slug="knight-v1", negative=["blurry"], metadata=METADATA,
            vector_layers={"declaration": decl,
                           "scene": {"subject_motion": "오른쪽으로 돌진",
                                     "camera_motion": "오른쪽으로 트래킹"}},
        )
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertTrue(pack["stage_passed"]["vector_layers"])
        vc = pack["stages"]["vector_layers"]
        self.assertEqual(vc["schema"], "vector-compile/1")
        self.assertEqual(vc["reference_frame"], "subject")
        self.assertEqual(vc["double_count"], {"subject_absolute": True,
                                              "camera_absolute": False,
                                              "ok": True})
        prompt = pack["flow"]["prompt"]
        self.assertIn("피사체 절대 운동", prompt)
        self.assertNotIn("카메라 절대 운동", prompt)
        self.assertIn("스타일 앵커 반경", prompt)
        # proxies block embedded for the post-generation review
        self.assertEqual(
            pack["review_spec"]["checks"]["vector_layers"]["camera_direction"],
            1)
        self.assertEqual(pack["review_spec"]["trace_id"], TRACE_ID)

    def test_vector_layers_preset_name_and_blocked_declaration(self):
        pack = prepare_shot_full(stillframe_dsl=EXAMPLE_DSL, beat="b", shot="s",
                              dsl_slug="d", negative=["blurry"],
                              metadata=METADATA, vector_layers="chase")
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertEqual(pack["stages"]["vector_layers"]["schema"],
                         "vector-compile/1")
        self.assertIn("카메라 상대 운동", pack["flow"]["prompt"])
        # cycle + sum|gain| > 1: vector stage fails, pack fails
        bad = {"couplings": [
            {"from": "camera.velocity", "to": "style.intensity", "gain": 0.8},
            {"from": "style.intensity", "to": "camera.velocity", "gain": 0.8},
        ]}
        pack2 = prepare_shot_full(stillframe_dsl=EXAMPLE_DSL, beat="b", shot="s",
                               dsl_slug="d", negative=["blurry"],
                               metadata=METADATA, vector_layers=bad)
        self.assertFalse(pack2["passed"])
        self.assertFalse(pack2["stage_passed"]["vector_layers"])
        self.assertIn("coupling_cycle_divergence",
                      [e["rule"] for e in
                       pack2["stages"]["vector_layers"]["errors"]])



# =====================================================================
# entity_time (time-stop freeze + accelerated segment)
# =====================================================================

class TestEntityTime(unittest.TestCase):
    def test_timeline_entity_time_in_prepare_shot(self):
        pack = prepare_shot_full(
            stillframe_dsl=EXAMPLE_DSL, beat="duel", shot="wide-1",
            dsl_slug="knight-v1", negative=["blurry"], metadata=METADATA,
            timeline=copy.deepcopy(ET_FREEZE_TIMELINE),
            entity_time={"proxies": {
                "freeze": {
                    "protagonist_colour": "#FF0000",
                    "frozen_objects": [{"name": "cup",
                                        "colour": "#D2D2D2"}],
                    "freeze_window": [0, 5], "release_index": 6},
                "speed_contrast": {
                    "protagonist_colour": "#FF0000",
                    "other_colours": ["#0000FF"],
                    "min_speed_ratio": 1.5}}},
        )
        self.assertTrue(pack["passed"], pack["stage_passed"])
        tl = pack["stages"]["timeline"]
        self.assertTrue(tl["passed"], tl["errors"])
        text = "\n".join(tl["prompt_fragments"])
        self.assertIn("protagonist만 컬러로 움직이고 나머지는 회색으로 완전히 정지",
                      text)
        self.assertIn("공중에 떠 있던 물방울이 그대로 멈춰 있음", text)
        self.assertIn("머리카락과 옷자락이 흔들리지 않고 멈춰 있음", text)
        self.assertIn("cup은 protagonist가 만지는 동안에만 컬러로 움직이고", text)
        self.assertIn("모든 개체의 색이 원래대로 돌아오고", text)
        self.assertIn("protagonist만 컬러로 움직이고", pack["flow"]["prompt"])
        ev = tl["timeline_json"]["events"][1]
        self.assertEqual(ev["entity_time"][1]["entity"], "others")
        # per-entity rate quantization losses surfaced through choreo
        losses = pack["stages"]["choreo"]["unsupported"]
        self.assertTrue(any(u["loss"] == "quantized"
                            and ".entity_time[" in u["source"]
                            for u in losses), losses)
        # freeze/speed contrast proxy configs embedded for review_output
        et = pack["review_spec"]["checks"]["entity_time"]
        self.assertEqual(et["freeze"]["protagonist_colour"], "#FF0000")
        self.assertEqual(et["speed_contrast"]["min_speed_ratio"], 1.5)
        self.assertEqual(pack["review_spec"]["trace_id"], TRACE_ID)
        self.assertTrue(pack["stage_passed"]["timeline_compile"])

    def test_entity_time_overlay_merges_and_compiles(self):
        timeline = {"stage": "execute", "segments": [
            _et_seg(0, 2, motion="걷기"),
            _et_seg(2, 8, motion="protagonist가 걸어간다"),
            _et_seg(8, 10, motion="다시 움직임")]}
        overlay = {
            "segments": [
                {"t_start": 2, "t_end": 8, "entity_time": [
                    {"entity": "protagonist", "rate": 1.0,
                     "color": "full"},
                    {"entity": "others", "rate": 0.0,
                     "color": "desaturated"}],
                 "evidence": ["공중에 떠 있던 물방울이 그대로 멈춰 있음"]},
                {"t_start": 8, "t_end": 10, "entity_time": [
                    {"entity": "others", "rate": 1.0,
                     "color": "full"}]}],
            "proxies": {"freeze": {"protagonist_colour": "#FF0000"}}}
        pack = prepare_shot_full(declaration={"subject": "카페"},
                              timeline=timeline, entity_time=overlay,
                              trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        text = "\n".join(pack["stages"]["timeline"]["prompt_fragments"])
        self.assertIn("protagonist만 컬러로 움직이고 나머지는 회색으로 완전히 정지",
                      text)
        self.assertIn("물방울이 그대로 멈춰 있음", text)
        self.assertNotIn("입을 벌린 표정", text)
        # review_spec is created even without stillframe_dsl (proxy config)
        self.assertEqual(
            pack["review_spec"]["checks"]["entity_time"]["freeze"]
            ["protagonist_colour"], "#FF0000")
        self.assertEqual(pack["review_spec"]["trace_id"], TRACE_ID)
        with self.assertRaises(ValueError):
            prepare_shot_full(timeline=timeline, trace_id=TRACE_ID, entity_time={
                "segments": [{"t_start": 5, "t_end": 9, "entity_time": [
                    {"entity": "others", "rate": 1.0,
                     "color": "full"}]}]})
        # entity_time-only segments become the timeline (explore default)
        pack2 = prepare_shot_full(entity_time={"segments": [
            _et_seg(0, 4, motion="protagonist 돌진", entity_time=[
                {"entity": "protagonist", "rate": 1.5, "color": "full"},
                {"entity": "others", "rate": 0.8, "color": "full"}])]},
            trace_id=TRACE_ID)
        self.assertTrue(pack2["passed"], pack2["stage_passed"])
        self.assertIn("1.5×", pack2["flow"]["prompt"])
        self.assertIn("0.8×", pack2["flow"]["prompt"])
        self.assertTrue(pack2["stages"]["timeline"]["prompt_fragments"])
        # entity_time lint errors flow into stage_passed
        bad = copy.deepcopy(ET_FREEZE_TIMELINE)
        bad["segments"][1]["entity_time"][0]["rate"] = -1
        pack3 = prepare_shot_full(timeline=bad, trace_id=TRACE_ID)
        self.assertFalse(pack3["passed"])
        self.assertFalse(pack3["stage_passed"]["timeline_compile"])
        self.assertIn("entity_time_rate",
                      [e["rule"] for e in
                       pack3["stages"]["timeline"]["errors"]])
        # state_diff contact window can arrive with the overlay segment
        tl = {"stage": "execute", "segments": [
            _et_seg(2, 8, motion="protagonist가 컵을 잡음"),
            _et_seg(8, 10, motion="사람들이 다시 움직임")]}
        pack4 = prepare_shot_full(timeline=tl, trace_id=TRACE_ID, entity_time={
            "segments": [
                {"t_start": 2, "t_end": 8,
                 "entity_time": [
                     {"entity": "protagonist", "rate": 1.0,
                      "color": "full"},
                     {"entity": "others", "rate": 0.0,
                      "color": "desaturated"},
                     {"entity": "cup", "rate": 0.0,
                      "color": "desaturated",
                      "release_on_contact": "protagonist"}],
                 "state_diff": {"contacts": [{
                     "entity": "cup", "with": "protagonist",
                     "contact_start_s": 3.0, "contact_end_s": 6.0}]}},
                {"t_start": 8, "t_end": 10, "entity_time": [
                    {"entity": "others", "rate": 1.0,
                     "color": "full"}]}]})
        self.assertTrue(pack4["passed"], pack4["stage_passed"])
        self.assertIn("cup은 protagonist가 만지는 동안에만",
                      "\n".join(pack4["stages"]["timeline"]
                                ["prompt_fragments"]))


# =====================================================================
# action blocking (2026-12-19): figure lock · unannounced move · range ·
# causation · off-hand · faction split
# =====================================================================

BLOCKING = {
    "layout": "diagonal_3q",
    "cast": [
        {"id": "minsu", "faction": "ally", "lane": "left",
         "at": [-1.6, 0.2], "facing": "outward", "weapon": "pistol",
         "off_hand": "off-hand tucked at chest",
         "silhouette": "light gray dress shirt, charcoal slacks",
         "colors": ["#C9C9C9"]},
        {"id": "taeho", "faction": "ally", "lane": "center",
         "facing": "outward", "weapon": "greatsword",
         "silhouette": "faded navy work vest, beige pants",
         "colors": ["#3A4A6B"]},
        {"id": "sujin", "faction": "ally", "lane": "right",
         "facing": "outward", "weapon": "twin_swords",
         "silhouette": "charcoal hoodie, white sneakers",
         "colors": ["#5A5A5A"]},
        {"id": "zombie_fl", "faction": "enemy",
         "zone": "foreground_left",
         "silhouette": "dark gray ragged silhouette",
         "colors": ["#1E1E1E"]},
    ],
    "actions": [
        {"actor": "taeho", "verb": "kick", "target": "zombie_fl",
         "range": "melee",
         "contact": {"part": "sole -> chest", "distance_m": 0.8},
         "causation": {"contact_part": "sole -> chest",
                       "force_dir": "backward",
                       "collapse": "flat on back"}},
        {"actor": "minsu", "verb": "shoot", "target": "zombie_fl",
         "range": "ranged", "off_hand": "off-hand tucked at chest",
         "line": "over sujin's shoulder"},
    ],
    "movements": [
        {"actor": "sujin", "kind": "lane_change", "from": "right",
         "to": "center", "t_start": 2.6, "t_end": 4.0,
         "path": "behind taeho"},
    ],
}

BLOCKING_TIMELINE = {
    "stage": "execute",
    "segments": [{
        "t_start": 0, "t_end": 4, "subject": "세 주연",
        "scene": "밤 도심 교차로",
        "motion": "minsu fires a compact 9mm pistol at zombie_fl, "
                  "two-handed pistol grip, brief crisp muzzle pop",
        "spatial": "화면 중앙",
        "camera": {"lens_mm": 35, "move": "고정"},
        "transition": "hard_cut",
    }],
}


class TestActionBlocking(unittest.TestCase):
    def test_blocking_with_timeline_in_prepare_shot(self):
        pack = prepare_shot_full(
            stillframe_dsl=EXAMPLE_DSL, beat="zombie", shot="s01",
            dsl_slug="trio-v1", negative=["blurry"], metadata=METADATA,
            timeline=copy.deepcopy(BLOCKING_TIMELINE),
            blocking=copy.deepcopy(BLOCKING))
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertTrue(pack["stage_passed"]["blocking"])
        stage = pack["stages"]["blocking"]
        self.assertIsNotNone(stage)
        self.assertTrue(stage["validate"]["passed"], stage["validate"]["errors"])
        self.assertTrue(stage["text_lint"]["passed"], stage["text_lint"]["errors"])
        report = "\n".join(stage["compile"]["prompt_fragments"])
        self.assertIn("three-quarter diagonal staging", report)
        self.assertIn("blocking cast (ally, locked): minsu", report)
        self.assertIn("faction contrast (locked)", report)
        self.assertIn("brief crisp muzzle pop", report)
        self.assertIn("black liquid splash", report)
        self.assertIn("three-quarter diagonal staging", pack["flow"]["prompt"])
        self.assertIn("black liquid splash", pack["flow"]["prompt"])
        # the timeline spec itself was not mutated
        self.assertNotIn("blocking", BLOCKING_TIMELINE)

    def test_blocking_alone_compiles_through_compile_prompt(self):
        pack = prepare_shot_full(blocking=copy.deepcopy(BLOCKING),
                              trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertIn("three-quarter diagonal staging", pack["flow"]["prompt"])
        self.assertEqual(pack["stages"]["blocking"]["validate"]["tool"],
                         "action_blocking")

    def test_bad_blocking_fails_stage_and_reports(self):
        bad = copy.deepcopy(BLOCKING)
        bad["actions"][1]["target"] = "taeho"   # ally -> ally
        pack = prepare_shot_full(timeline=copy.deepcopy(BLOCKING_TIMELINE),
                              blocking=bad, trace_id=TRACE_ID)
        self.assertFalse(pack["passed"])
        self.assertFalse(pack["stage_passed"]["blocking"])
        errors = [e["rule"] for e in pack["stages"]["blocking"]["validate"]["errors"]]
        self.assertIn("blocking_friendly_fire", errors)
        self.assertTrue(any(item["check"] == "blocking"
                            for item in pack["human_review"]["items"]))

    def test_faction_contrast_and_offhand_rules_surface(self):
        bad = copy.deepcopy(BLOCKING)
        bad["cast"][3]["silhouette"] = bad["cast"][0]["silhouette"]
        bad["cast"][0].pop("off_hand")
        bad["actions"][1].pop("off_hand")
        pack = prepare_shot_full(blocking=bad, trace_id=TRACE_ID)
        self.assertFalse(pack["passed"])
        errs = {e["rule"] for e in pack["stages"]["blocking"]["validate"]["errors"]}
        self.assertIn("blocking_faction_contrast", errs)
        self.assertIn("blocking_offhand_unpinned", errs)

    def test_timeline_prose_weave_blocked_and_declared_move_allows(self):
        text = "sujin darts behind taeho while the trio weaving past each other"
        tl = {"stage": "execute", "segments": [{
            "t_start": 0, "t_end": 4, "subject": "세 주연",
            "scene": "밤 도심", "motion": text, "spatial": "화면 중앙",
            "camera": {"lens_mm": 35, "move": "고정"},
            "transition": "hard_cut"}]}
        pack = prepare_shot_full(timeline=copy.deepcopy(tl), trace_id=TRACE_ID)
        self.assertFalse(pack["passed"])
        self.assertFalse(pack["stage_passed"]["blocking"])
        rules_seen = {e["rule"] for e in
                      pack["stages"]["timeline"]["errors"]}
        self.assertIn("blocking_prompt_weave", rules_seen)
        # the same text with both movements declared
        decl = copy.deepcopy(BLOCKING)
        decl["movements"].extend([
            {"actor": "sujin", "kind": "dart_behind", "path": "behind taeho",
             "t_start": 0.0, "t_end": 2.0},
            {"actor": "sujin", "kind": "weave", "path": "front arc",
             "t_start": 2.0, "t_end": 4.0}])
        pack2 = prepare_shot_full(timeline=copy.deepcopy(tl), blocking=decl,
                               trace_id=TRACE_ID)
        self.assertTrue(pack2["passed"], pack2["stage_passed"])

    def test_wrappers(self):
        v = P.motion_action_blocking_validate(copy.deepcopy(BLOCKING))
        self.assertTrue(v["passed"], v["errors"])
        c = P.motion_action_blocking_compile(copy.deepcopy(BLOCKING))
        self.assertIn("three-quarter diagonal staging",
                      "\n".join(c["prompt_fragments"]))
        t = P.motion_action_blocking_text_lint(
            "taeho shoves the front rank flat while orange sparks fly")
        self.assertFalse(t["passed"])
        got = {i["rule"] for i in t["errors"]}
        self.assertIn("blocking_prompt_physics_causation", got)
        w = {i["rule"] for i in t["warnings"]}
        self.assertIn("blocking_prompt_exaggeration", w)
        with self.assertRaises(TypeError):
            prepare_shot_full(blocking="not a dict")


# =====================================================================
# review_output (Flow back-end)
# =====================================================================

@unittest.skipIf(Image is None, "Pillow not installed")
class TestReviewOutput(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.spec = shot_pack()["review_spec"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_matching_frame_passes(self):
        good = make_bands_png(str(self.dir / "good.png"))
        out = P.review_output(good, self.spec)
        self.assertEqual(out["schema"], "review-output/1")
        self.assertTrue(out["passed"], out["failed_checks"])
        self.assertEqual(out["verdict"], "pass")
        self.assertEqual(out["trace_id"], TRACE_ID)
        self.assertEqual(out["checks"]["dimensions"]["verdict"], "pass")
        self.assertEqual(out["checks"]["palette"]["verdict"], "pass")
        self.assertLess(out["checks"]["palette"]["total_variation_distance"],
                        out["checks"]["palette"]["tolerance"])
        self.assertFalse(out["human_review"]["required"])
        self.assertEqual(out["human_review"]["items"], [])
        self.assertTrue(out["human_review"]["always_human"])
        self.assertEqual((out["suggestions"] or {}).get("suggestions"), [])

    def test_trace_id_argument_wins(self):
        good = make_bands_png(str(self.dir / "good2.png"))
        out = P.review_output(good, self.spec,
                              trace_id=TRACE_ID + ">frame:f01")
        self.assertEqual(out["trace_id"], TRACE_ID + ">frame:f01")
        self.assertEqual(out["trace_schema"], "trace/1")
        for res in out["checks"].values():
            if "trace_id" in res:
                self.assertEqual(res["trace_id"], TRACE_ID + ">frame:f01")

    def test_palette_mismatch_is_review_failed_with_suggestions(self):
        wrong = make_bands_png(str(self.dir / "white.png"),
                               bands=(("#FFFFFF", 1.0),))
        out = P.review_output(wrong, self.spec)
        self.assertFalse(out["passed"])
        self.assertEqual(out["verdict"], "review_failed")
        self.assertEqual([f["check"] for f in out["failed_checks"]],
                         ["palette"])
        self.assertEqual(out["checks"]["palette"]["verdict"],
                         "regenerate_candidate")
        self.assertFalse(out["human_review"]["required"])
        suggestions = (out["suggestions"] or {}).get("suggestions") or []
        self.assertTrue(any("palette" in s["target"] for s in suggestions))

    def test_missing_mask_returns_human_review(self):
        good = make_bands_png(str(self.dir / "good3.png"))
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"contact": {"colour_a": "#FF00FF",
                                      "colour_b": "#00FFFF"}}
        out = P.review_output(good, spec)
        self.assertFalse(out["passed"])
        self.assertEqual(out["verdict"], "human_review")
        self.assertTrue(out["human_review"]["required"])
        self.assertEqual([i["check"] for i in out["human_review"]["items"]],
                         ["contact"])
        self.assertEqual(out["checks"]["contact"]["verdict"], "human_review")
        # the dimensions/palette parts still measured fine
        self.assertEqual(out["checks"]["palette"]["verdict"], "pass")

    def test_video_time_flicker_over_frame_sequence(self):
        f1 = make_bands_png(str(self.dir / "f1.png"),
                            bands=(("#000000", 1.0),))
        f2 = make_bands_png(str(self.dir / "f2.png"),
                            bands=(("#FFFFFF", 1.0),))
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"video_time": {"fps": 24}}
        out = P.review_output([f1, f2], spec)
        self.assertFalse(out["passed"])
        self.assertEqual(out["frames"], [f1, f2])
        vt = out["checks"]["video_time"]
        self.assertEqual(vt["verdict"], "video_time_mismatch")
        self.assertEqual(vt["flicker_frames"], [1])
        self.assertIn("video_time",
                      [f["check"] for f in out["failed_checks"]])
        self.assertTrue((out["suggestions"] or {}).get("suggestions"))

    def test_single_frame_video_time_is_human_review(self):
        good = make_bands_png(str(self.dir / "single.png"))
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"video_time": {"fps": 24}}
        out = P.review_output(good, spec)
        self.assertEqual(out["verdict"], "human_review")
        self.assertEqual([i["check"] for i in out["human_review"]["items"]],
                         ["video_time"])
        self.assertNotIn("video_time", out["checks"])

    def test_unknown_check_key_is_not_silently_dropped(self):
        good = make_bands_png(str(self.dir / "good4.png"))
        out = P.review_output(good, self.spec, extra_checks={"bogus": {}})
        self.assertIn("bogus", [s["check"] for s in out["skipped"]])
        self.assertEqual(out["verdict"], "human_review")
        self.assertFalse(out["passed"])

    def test_missing_frame_raises(self):
        with self.assertRaises(FileNotFoundError):
            P.review_output(str(self.dir / "nope.png"), self.spec)

    def test_vector_layers_proxy_over_frame_sequence(self):
        frames = vector_png_sequence(self.dir)
        declared = P.framecheck_palette(frames[0], declared=None)["top_colours"]
        declared_palette = [{"hex": c["hex"], "share": c["share"]}
                            for c in declared]
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"vector_layers": {
            "subject_colour": "#FF0000",
            "background_layers": VECTOR_BG_LAYERS,
            "declared_palette": declared_palette,
            "camera_direction": 1,
            "max_lag_frames": 10,
        }}
        out = P.review_output(frames, spec)
        vl_res = out["checks"]["vector_layers"]
        self.assertEqual(vl_res["verdict"], "pass", vl_res.get("errors"))
        self.assertEqual(vl_res["camera_follow"]["best_lag_frames"], 4)
        self.assertGreater(vl_res["camera_follow"]["best_lag_r"], 0.99)
        self.assertTrue(vl_res["parallax"]["sign_ok"])
        self.assertTrue(vl_res["parallax"]["monotone_by_depth"])
        self.assertEqual([l["name"] for l in vl_res["parallax"]["layers"]],
                         ["near", "mid", "far"])
        self.assertIn("camera_follow_lagged_correlation",
                      vl_res["measurable_variables"])
        self.assertIn("style.smear_length",
                      vl_res["declaration_only_variables"])
        self.assertEqual(vl_res["trace_id"], TRACE_ID)
        # same output via the direct wrapper with trace_id
        direct = P.framecheck_vector_layers(
            frames, subject_colour="#FF0000",
            background_layers=VECTOR_BG_LAYERS, camera_direction=1,
            max_lag_frames=10, trace_id=TRACE_ID)
        self.assertTrue(direct["passed"])
        self.assertEqual(direct["camera_follow"]["best_lag_frames"], 4)

    def test_vector_layers_single_frame_is_skipped_to_human_review(self):
        good = make_bands_png(str(self.dir / "single2.png"))
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"vector_layers": {
            "subject_colour": "#FF0000",
            "background_layers": VECTOR_BG_LAYERS}}
        out = P.review_output(good, spec)
        self.assertEqual(out["verdict"], "human_review")
        self.assertEqual([i["check"] for i in out["human_review"]["items"]],
                         ["vector_layers"])
        self.assertNotIn("vector_layers", out["checks"])

    def test_entity_time_freeze_and_speed_proxy_over_frame_sequence(self):
        frames = entity_time_freeze_sequence(self.dir)
        freeze_cfg = {
            "protagonist_colour": "#FF0000",
            "frozen_objects": [{"name": "cup", "colour": "#D2D2D2"}],
            "freeze_window": [0, 5], "release_index": 6}
        spec = {"trace_id": TRACE_ID,
                "checks": {"entity_time": {"freeze": freeze_cfg}}}
        out = P.review_output(frames, spec)
        et = out["checks"]["entity_time"]
        self.assertEqual(et["verdict"], "pass", et.get("errors"))
        fr = et["freeze"]
        self.assertEqual(fr["freeze_diff"]["max_compensated_diff"], 0.0)
        self.assertTrue(fr["color_isolation"]["passed"])
        self.assertTrue(fr["frozen_objects"]["passed"])
        self.assertTrue(fr["release_continuity"]["passed"])
        self.assertEqual(et["trace_id"], TRACE_ID)
        self.assertEqual(out["verdict"], "pass", out["failed_checks"])
        self.assertTrue(out["passed"])

        # accelerated segment (rate > 1.0 vs slower others): speed contrast
        speed = entity_time_speed_sequence(self.dir)
        spec2 = {"trace_id": TRACE_ID, "checks": {"entity_time": {
            "speed_contrast": {
                "protagonist_colour": "#FF0000",
                "other_colours": ["#0000FF"],
                "min_speed_ratio": 1.5}}}}
        out2 = P.review_output(speed, spec2)
        et2 = out2["checks"]["entity_time"]
        self.assertEqual(et2["verdict"], "pass", et2.get("errors"))
        sc = et2["speed_contrast"]["speed_contrast"]
        self.assertEqual(sc["expected_faster"], "protagonist")
        self.assertGreater(sc["aggregate_ratio"], 1.5)
        self.assertEqual(et2["trace_id"], TRACE_ID)
        self.assertTrue(out2["passed"])

        # missing mask -> human_review surfaced in human_review items
        blank = [make_bands_png(str(self.dir / f"blank{i}.png"), 80, 60,
                                (("#8A94A6", 1.0),)) for i in range(3)]
        spec3 = {"checks": {"entity_time": {"freeze": {
            "protagonist_colour": "#FF0000", "freeze_window": [0, 1]}}}}
        out3 = P.review_output(blank, spec3)
        self.assertEqual(out3["verdict"], "human_review")
        self.assertEqual(out3["checks"]["entity_time"]["verdict"],
                         "human_review")
        self.assertIn("entity_time",
                      [i["check"] for i in out3["human_review"]["items"]])

        # single frame: entity_time skipped -> human_review
        single = make_bands_png(str(self.dir / "single_et.png"))
        out4 = P.review_output(single, spec)
        self.assertIn("entity_time", [s["check"] for s in out4["skipped"]])
        self.assertEqual(out4["verdict"], "human_review")

        # direct pipeline wrappers
        direct = P.framecheck_entity_time(frames, freeze=freeze_cfg,
                                          trace_id=TRACE_ID)
        self.assertTrue(direct["passed"])
        fr2 = P.framecheck_freeze_proxy(
            frames, protagonist_colour="#FF0000",
            frozen_objects=[{"name": "cup", "colour": "#D2D2D2"}],
            freeze_window=[0, 5], release_index=6, trace_id=TRACE_ID)
        self.assertEqual(fr2["verdict"], "pass")
        sc2 = P.framecheck_speed_contrast_proxy(
            speed, protagonist_colour="#FF0000",
            other_colours=["#0000FF"], min_speed_ratio=1.5,
            trace_id=TRACE_ID)
        self.assertEqual(sc2["verdict"], "pass")

        # a frozen object that moves between freeze frames fails
        from PIL import ImageDraw as _ID
        moved_dir = self.dir / "moved"
        moved_dir.mkdir()
        moved = []
        for t in range(6):
            im = Image.new("RGB", (80, 60), (100, 100, 100))
            d = _ID.Draw(im)
            d.rectangle([10 + 2 * t, 30, 17 + 2 * t, 50], fill=(255, 0, 0))
            cx = 60 - (4 if t >= 3 else 0)
            d.rectangle([cx, 10, cx + 9, 19], fill=(210, 210, 210))
            p = moved_dir / f"m{t}.png"
            im.save(p)
            moved.append(str(p))
        rel = Image.new("RGB", (80, 60), (130, 100, 70))
        d = _ID.Draw(rel)
        d.rectangle([20, 30, 27, 50], fill=(255, 0, 0))
        d.rectangle([56, 10, 65, 19], fill=(255, 140, 0))
        rel.save(moved_dir / "m6.png")
        moved.append(str(moved_dir / "m6.png"))
        fr_bad = P.framecheck_freeze_proxy(
            moved, protagonist_colour="#FF0000",
            frozen_objects=[{"name": "cup", "colour": "#D2D2D2"}],
            freeze_window=[0, 5], release_index=6)
        self.assertEqual(fr_bad["verdict"], "freeze_proxy_mismatch")
        self.assertTrue(fr_bad["frozen_objects"]["objects"][0]["moved"])


# =====================================================================
# choreo wrappers (session isolation)
# =====================================================================

class TestChoreoWrappers(unittest.TestCase):
    def setUp(self):
        P.reset_sessions()

    def tearDown(self):
        P.reset_sessions()

    def test_session_isolation_and_rollback(self):
        r1 = P.motion_eval(DSL_PASS, session_id="s1", trace_id=TRACE_ID)
        self.assertTrue(r1["passed"])
        self.assertTrue(r1["committed"])
        self.assertFalse(r1["rolled_back"])
        self.assertEqual(r1["session_id"], "s1")
        self.assertEqual(r1["trace_id"], TRACE_ID)
        self.assertEqual(r1["trace_schema"], "trace/1")

        # s1 committed; s2 has seen nothing — no cross-session state
        inspect_s1 = P.motion_inspect("s1")
        self.assertEqual(inspect_s1["entities"], ["A"])
        self.assertEqual(P.motion_inspect("s2"),
                         {"empty": True, "session_id": "s2"})

        # snapshot, then a failing eval rolls back to the committed state
        self.assertEqual(P.motion_tx("snapshot", "base", session_id="s1"),
                         {"snapshot": "base", "session_id": "s1"})
        self.assertEqual(P.motion_tx("list", session_id="s1")["snapshots"],
                         ["base"])
        bad = P.motion_eval(DSL_FAIL, session_id="s1")
        self.assertFalse(bad["passed"])
        self.assertFalse(bad["committed"])
        self.assertTrue(bad["rolled_back"])
        self.assertTrue(bad["errors"])
        after = P.motion_inspect("s1")
        self.assertEqual(after["entities"], ["A"])  # A and B not committed
        self.assertEqual(after["passed"], inspect_s1["passed"])

        # s2 is still empty after s1 activity
        self.assertEqual(P.motion_inspect("s2"),
                         {"empty": True, "session_id": "s2"})
        # and a fresh session can commit its own scene
        r2 = P.motion_eval(DSL_PASS, session_id="s2")
        self.assertTrue(r2["committed"])
        self.assertEqual(P.motion_inspect("s2")["entities"], ["A"])
        self.assertEqual(P.session_ids(), ["s1", "s2"])

        # restore works and tx errors are explicit
        restored = P.motion_tx("restore", "base", session_id="s1")
        self.assertEqual(restored["restored"], "base")
        self.assertIn("error", P.motion_tx("restore", "missing",
                                           session_id="s1"))
        self.assertIn("error", P.motion_tx("snapshot", "x", session_id="empty"))
        self.assertIn("error", P.motion_tx("bogus", session_id="s1"))

    def test_eval_error_does_not_touch_state(self):
        P.motion_eval(DSL_PASS, session_id="s1")
        before = P.motion_inspect("s1")
        # unknown style pack -> evaluate raises -> error verdict, no state change
        out = P.motion_eval("style no-such-pack\nactor B = biped(mass=60)\n",
                            session_id="s1")
        self.assertFalse(out["passed"])
        self.assertFalse(out["committed"])
        self.assertTrue(out.get("error"))
        self.assertEqual(P.motion_inspect("s1"), before)
        # malformed DSL is caught by check() without state change
        self.assertFalse(P.motion_check("actor = = =")["ok"])
        self.assertEqual(P.motion_inspect("s1"), before)

    def test_motion_check_and_export(self):
        self.assertFalse(P.motion_check("actor = = =")["ok"])
        self.assertTrue(P.motion_check(DSL_PASS)["ok"])
        self.assertEqual(P.motion_export(session_id="empty"),
                         {"error": "no committed state", "session_id": "empty"})
        P.motion_eval(DSL_PASS, session_id="s1")
        payload = P.motion_export(session_id="s1",
                                  trace_id=TRACE_ID + ">frame:f01")
        self.assertEqual(payload["session_id"], "s1")
        self.assertEqual(payload["passed"], True)
        self.assertEqual(payload["trace_id"], TRACE_ID + ">frame:f01")
        self.assertEqual(payload["trace_schema"], "trace/1")
        self.assertTrue(payload["frames"])
        self.assertEqual(len(payload["events"]), 1)
        self.assertIn("type", payload["events"][0])

    def test_prompt_compile_and_timeline_compile(self):
        compiled = P.motion_prompt_compile({
            "trace_id": TRACE_ID,
            "character_weights": {"confidence": 0.15},
            "facs": {"AU4": "C"},
        })
        self.assertEqual(compiled["schema"], "prompt-compile/1")
        self.assertEqual(compiled["trace_id"], TRACE_ID)
        self.assertTrue(compiled["prompt_fragments"])
        self.assertTrue(compiled["unsupported"])
        timeline = P.motion_timeline_compile(TIMELINE)
        self.assertEqual(timeline["schema"], "timeline-compile/1")
        self.assertTrue(timeline["passed"])
        self.assertEqual(timeline["timeline_json"]["events"][0]["subtitle"],
                         "온다")

    def test_video_extract_ppm_frames(self):
        with tempfile.TemporaryDirectory() as td:
            frames = []
            for i in range(3):
                path = Path(td) / f"f{i}.ppm"
                path.write_bytes(b"P6\n16 16\n255\n" + bytes([255, 0, 0]) * 256)
                frames.append(str(path))
            out = P.motion_video_extract(
                frames, [{"name": "blade", "color": [255, 0, 0],
                          "tolerance": 10}],
                fps=24.0, trace_id=TRACE_ID)
            self.assertEqual(out["schema"], "video-extract/1")
            self.assertEqual(out["frame_count"], 3)
            self.assertEqual(out["trace_id"], TRACE_ID)
            self.assertTrue(all(f["present"]
                                for f in out["entities"]["blade"]["frames"]))

    def test_vector_layer_wrappers(self):
        presets = P.motion_vector_presets()
        self.assertEqual({p["name"] for p in presets["presets"]},
                         {"sword_clash", "chase", "static_dialogue"})
        decl = P.motion_vector_presets("sword_clash")
        lint = P.motion_vector_lint(decl)
        self.assertTrue(lint["passed"])
        self.assertEqual(lint["edge_count"], 4)
        ev = P.motion_vector_eval(preset="sword_clash", frames=240,
                                  include_series=False)
        self.assertTrue(ev["passed"])
        self.assertEqual(ev["metrics"]["background_parallax_error_mean"], 0.0)
        self.assertTrue(ev["metrics"]["background_parallax_sign_ok"])
        self.assertGreater(
            ev["metrics"]["camera_subject_velocity_lagged"]["best_lag_r"], 0.9)
        # explicit declaration + demo drivers also runs
        demo = loader.choreo_vector_layers().demo_inputs("sword_clash",
                                                         frames=240)
        ev_d = P.motion_vector_eval(decl, inputs=demo, frames=240)
        self.assertTrue(ev_d["passed"])
        self.assertEqual(ev_d["metrics"]["style_anchor_distance_max"],
                         ev["metrics"]["style_anchor_distance_max"])
        ev2 = P.motion_vector_eval(preset="chase", frames=120,
                                   include_series=True)
        self.assertEqual(len(ev2["channel_series"]["camera.velocity"]), 120)
        comp = P.motion_vector_compile(
            decl, scene={"subject_motion": "돌진",
                         "camera_motion": "트래킹"})
        self.assertTrue(comp["double_count"]["ok"])
        self.assertEqual(comp["reference_frame"], "subject")
        # prompt_compile also consumes the vector_layers top-level key
        compiled = P.motion_prompt_compile({
            "vector_layers": {"declaration": decl,
                              "scene": {"subject_motion": "돌진",
                                        "camera_motion": "트래킹"}}})
        self.assertTrue(compiled["vector_layer_compile"]["double_count"]["ok"])
        self.assertFalse([u for u in compiled["unsupported"]
                          if str(u.get("source", "")).startswith("vector_layers")])
        bad = {"couplings": [
            {"from": "camera.velocity", "to": "style.intensity", "gain": 0.7},
            {"from": "style.intensity", "to": "camera.velocity", "gain": 0.7},
        ]}
        self.assertFalse(P.motion_vector_lint(bad)["passed"])
        self.assertFalse(P.motion_vector_eval(bad, frames=24)["passed"])


# =====================================================================
# MCP server smoke (skipped when mcp is not installed)
# =====================================================================

# =====================================================================
# Beat trim & I2V anchor (2026-12-20, harness principles 1 + 3)
# =====================================================================

TIMELINE_8S = {
    "stage": "execute",
    "segments": [{
        "t_start": 0, "t_end": 8, "subject": "검사", "scene": "골목",
        "motion": "칼을 휘둘러 베기", "spatial": "화면 왼쪽",
        "camera": {"lens_mm": 35, "move": "고정"},
        "transition": "hard_cut",
        "speed_ramp": [{"t": 0, "rate": 1}, {"t": 4.5, "rate": 0.5}],
    }],
}


def i2v_rules(result: dict) -> list[str]:
    return [i["rule"] for i in result["issues"]
            if i["rule"].startswith(("beat_window", "i2v_",
                                      "generation_mode"))]


class TestBeatTrimAndI2VAnchor(unittest.TestCase):
    def test_legacy_prepare_shot_out_of_scope(self):
        pack = shot_pack()
        anchor = pack["i2v_anchor"]
        self.assertFalse(anchor["in_scope"])
        self.assertTrue(anchor["passed"])
        self.assertEqual(anchor["warnings"], [])
        self.assertEqual(anchor["errors"], [])
        self.assertIsNone(pack["flow"]["start_frame"])
        self.assertIsNone(pack["flow"]["character_refs"])
        self.assertIsNone(pack["flow"]["beat_window"])
        # legacy stage_passed shape stays unchanged (exact-key test above)
        self.assertNotIn("i2v_anchor", pack["stage_passed"])

    def test_prepare_shot_with_i2v_anchor_and_beat_window(self):
        pack = prepare_shot_full(
            timeline=copy.deepcopy(TIMELINE_8S),
            start_frame="frames/s01_start.png",
            character_refs=["sheet-minsu.png", "sheet-taeho.png"],
            beat_window=[2.0, 4.5],
            trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertTrue(pack["stage_passed"]["i2v_anchor"])
        anchor = pack["i2v_anchor"]
        self.assertTrue(anchor["in_scope"] and anchor["complete"])
        self.assertEqual(anchor["mode"], "i2v")
        self.assertEqual(anchor["start_frame"], "frames/s01_start.png")
        self.assertEqual(anchor["character_refs"],
                         ["sheet-minsu.png", "sheet-taeho.png"])
        self.assertEqual(anchor["warnings"], [])
        self.assertEqual(anchor["errors"], [])
        bw = anchor["beat_window"]
        self.assertEqual(bw["start_s"], 2.0)
        self.assertEqual(bw["end_s"], 4.5)
        self.assertEqual(bw["duration_s"], 2.5)
        self.assertEqual(bw["source"], "declared")
        self.assertTrue(bw["in_recommended_band"])
        self.assertEqual(pack["flow"]["start_frame"], "frames/s01_start.png")
        self.assertEqual(pack["flow"]["character_refs"],
                         ["sheet-minsu.png", "sheet-taeho.png"])
        self.assertEqual(pack["flow"]["beat_window"]["start_s"], 2.0)
        self.assertNotIn("i2v_anchor",
                         [it["check"]
                          for it in pack["human_review"]["items"]])

    def test_beat_window_adopted_from_timeline_recommended(self):
        pack = prepare_shot_full(
            timeline=copy.deepcopy(TIMELINE_8S),
            start_frame="frames/s01_start.png",
            character_refs="sheet-minsu.png",
            trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        rec = pack["stages"]["timeline"]["recommended_beat_windows"][0]
        self.assertEqual(rec["anchor_source"], "speed_ramp[1].t")
        bw = pack["i2v_anchor"]["beat_window"]
        self.assertEqual(bw["source"], "timeline_recommended")
        self.assertEqual(bw["start_s"], rec["clip_start_s"])
        self.assertEqual(bw["end_s"], rec["clip_end_s"])
        self.assertTrue(bw["in_recommended_band"])
        self.assertEqual(pack["flow"]["character_refs"], ["sheet-minsu.png"])

    def test_missing_anchor_warns_by_default_and_human_review(self):
        pack = prepare_shot_full(timeline=copy.deepcopy(TIMELINE_8S),
                              beat_window=[1.0, 3.0], trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        self.assertTrue(pack["stage_passed"]["i2v_anchor"])
        anchor = pack["i2v_anchor"]
        rules = [w["rule"] for w in anchor["warnings"]]
        self.assertIn("i2v_start_frame_missing", rules)
        self.assertIn("i2v_character_refs_missing", rules)
        self.assertEqual(anchor["errors"], [])
        self.assertFalse(anchor["complete"])
        self.assertTrue(all(w["severity"] == "warning"
                            for w in anchor["warnings"]))
        checks = [it["check"] for it in pack["human_review"]["items"]]
        self.assertIn("i2v_anchor", checks)

    def test_require_i2v_errors_on_missing_anchor(self):
        pack = prepare_shot_full(timeline=copy.deepcopy(TIMELINE_8S),
                              require_i2v=True, trace_id=TRACE_ID)
        self.assertFalse(pack["passed"])
        self.assertFalse(pack["stage_passed"]["i2v_anchor"])
        errs = {e["rule"]: e["severity"]
                for e in pack["i2v_anchor"]["errors"]}
        self.assertEqual(errs.get("i2v_start_frame_missing"), "error")
        self.assertEqual(errs.get("i2v_character_refs_missing"), "error")
        warns = [w["rule"] for w in pack["i2v_anchor"]["warnings"]]
        self.assertNotIn("beat_window_missing", warns)  # adopted from timeline
        # without a timeline there is no derived window -> warning
        decl_only = prepare_shot_full(
            declaration={"character_weights": {"confidence": 0.3}},
            start_frame="frames/s01.png", character_refs=["sheet.png"],
            require_i2v=True, trace_id=TRACE_ID)
        self.assertTrue(decl_only["passed"], decl_only["stage_passed"])
        self.assertIn("beat_window_missing",
                      [w["rule"] for w in decl_only["i2v_anchor"]["warnings"]])
        self.assertIsNone(decl_only["i2v_anchor"]["beat_window"])
        # complete anchors pass even when required
        ok = prepare_shot_full(
            timeline=copy.deepcopy(TIMELINE_8S),
            start_frame={"ref": "frames/s01.png", "prompt": "wide"},
            character_refs=[{"ref": "sheet.png", "role": "identity"}],
            beat_window={"start_s": 1.5, "end_s": 3.5},
            require_i2v=True, trace_id=TRACE_ID)
        self.assertTrue(ok["passed"], ok["stage_passed"])
        self.assertTrue(ok["stage_passed"]["i2v_anchor"])
        self.assertEqual(ok["i2v_anchor"]["errors"], [])
        self.assertEqual(ok["i2v_anchor"]["warnings"], [])

    def test_beat_window_length_warning(self):
        # 4.5 s is inside the 0.5-8.0 hard range but outside 1.0-4.0 -> warn
        pack = prepare_shot_full(
            timeline=copy.deepcopy(TIMELINE_8S),
            start_frame="frames/s01.png", character_refs=["sheet.png"],
            beat_window=[1.0, 5.5], trace_id=TRACE_ID)
        self.assertTrue(pack["passed"], pack["stage_passed"])
        warns = [w["rule"] for w in pack["i2v_anchor"]["warnings"]]
        self.assertIn("beat_window_length", warns)
        self.assertFalse(
            pack["i2v_anchor"]["beat_window"]["in_recommended_band"])
        self.assertEqual(pack["i2v_anchor"]["errors"], [])

    def test_invalid_i2v_inputs_raise(self):
        tl = copy.deepcopy(TIMELINE_8S)
        for bad_bw in ([3.0, 2.0], [-1.0, 2.0], [0.0, 0.3], [0.0, 8.5],
                       "1.5-3.5", [1.0], {"start_s": 1.0}):
            with self.assertRaises(ValueError, msg=repr(bad_bw)):
                prepare_shot_full(timeline=copy.deepcopy(tl),
                               beat_window=bad_bw)
        with self.assertRaises(ValueError):
            prepare_shot_full(timeline=copy.deepcopy(tl),
                           start_frame="  ")
        with self.assertRaises(ValueError):
            prepare_shot_full(timeline=copy.deepcopy(tl),
                           start_frame='{"foo": "bar"}')
        with self.assertRaises(TypeError):
            prepare_shot_full(timeline=copy.deepcopy(tl), start_frame=123)
        with self.assertRaises(ValueError):
            prepare_shot_full(timeline=copy.deepcopy(tl), character_refs=[])
        with self.assertRaises(ValueError):
            prepare_shot_full(timeline=copy.deepcopy(tl),
                           character_refs=[" "])
        with self.assertRaises(TypeError):
            prepare_shot_full(timeline=copy.deepcopy(tl),
                           character_refs=42)
        with self.assertRaises(TypeError):
            prepare_shot_full(timeline=copy.deepcopy(tl), require_i2v="yes")

    def test_canvaslint_i2v_rules_through_wrapper(self):
        sha = "a" * 40
        base = STILLGEN_ONLY_TEXT.format(sha=sha)
        clean = P.canvaslint_lint(base, full=True)
        self.assertTrue(clean["passed"])
        self.assertEqual(i2v_rules(clean), [])
        self.assertFalse(clean["i2v_anchor"]["in_scope"])
        decl = ("beat_window: [1.5, 3.5]\n"
                "start_frame: frames/s01.png\n"
                'character_refs: ["sheet.png"]\n'
                "generation_mode: i2v\n")
        ok = P.canvaslint_lint(base + decl, require_i2v=True, full=True)
        self.assertTrue(ok["passed"], ok["issues"])
        self.assertEqual(i2v_rules(ok), [])
        self.assertTrue(ok["i2v_anchor"]["complete"])
        strict = P.canvaslint_lint(base, require_i2v=True, full=True)
        self.assertFalse(strict["passed"])
        self.assertIn("i2v_start_frame_missing", i2v_rules(strict))
        t2v = P.canvaslint_lint(base + decl.replace("i2v", "t2v"), full=True)
        self.assertFalse(t2v["passed"])
        self.assertIn("i2v_t2v_blocked", i2v_rules(t2v))

    def test_new_directingskill_skills_indexed(self):
        idx = P.skills_index(pack="directingskill")
        self.assertIn("post-edit-beat-trim", idx["packs"]["directingskill"]["skills"])
        self.assertIn("i2v-anchor", idx["packs"]["directingskill"]["skills"])
        got = P.skill_get("directingskill/i2v-anchor", include_content=False)
        self.assertTrue(got["title"])
        found = P.skills_index(query="beat_window")
        ids = [e["id"] for e in found["skills"]]
        self.assertIn("directingskill/post-edit-beat-trim", ids)
        self.assertIn("directingskill/timeline-spec", ids)


# =====================================================================
# post-edit trim + concat (harness principle 1 tool)
# =====================================================================

class TestPostEditConcat(unittest.TestCase):
    def test_command_build_without_execute(self):
        res = P.post_edit_concat([
            {"input": "clips/s01.mp4", "start_s": 1.5, "end_s": 3.5,
             "speed": 1.5},
            {"input": "clips/s02.mp4", "beat_window": [2.0, 4.0]},
        ], "out/beat.mp4")
        self.assertEqual(res["schema"], "post-edit/1")
        self.assertTrue(res["passed"])
        self.assertFalse(res["executed"])
        self.assertEqual(res["clip_count"], 2)
        self.assertEqual(res["clips"][0]["trimmed_duration_s"], 1.333)
        self.assertTrue(res["clips"][0]["speed_applied"])
        self.assertFalse(res["clips"][1]["speed_applied"])
        self.assertEqual(res["clips"][1]["start_s"], 2.0)
        self.assertEqual(res["clips"][1]["end_s"], 4.0)
        self.assertAlmostEqual(res["total_duration_s"], 3.333, places=3)
        self.assertEqual(res["warnings"], [])
        cmd = res["ffmpeg_command"]
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-n", cmd)
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("[0:v:0]trim=start=1.5:end=3.5,setpts=(PTS-STARTPTS)/1.5[v0]",
                      graph)
        self.assertIn("[1:v:0]trim=start=2:end=4,setpts=PTS-STARTPTS[v1]",
                      graph)
        self.assertIn("[0:a:0]atrim=start=1.5:end=3.5,asetpts=PTS-STARTPTS,atempo=1.5[a0]",
                      graph)
        self.assertIn("[1:a:0]atrim=start=2:end=4,asetpts=PTS-STARTPTS[a1]",
                      graph)
        self.assertIn("[v0][a0][v1][a1]concat=n=2:v=1:a=1[outv][outa]", graph)
        self.assertEqual(cmd[-1], "out/beat.mp4")
        self.assertIn("ffmpeg", res["ffmpeg_command_str"])
        self.assertIn("out/beat.mp4", res["ffmpeg_command_str"])
        # alias returns the same shape
        alias = P.trim_beat_clips(
            [{"input": "clips/s01.mp4", "start_s": 1.5, "end_s": 3.5}],
            "out/beat.mp4", speed=2.0, overwrite=True)
        self.assertEqual(alias["schema"], "post-edit/1")
        self.assertIn("-y", alias["ffmpeg_command"])
        self.assertIn("setpts=(PTS-STARTPTS)/2[v0]",
                      alias["ffmpeg_command"][
                          alias["ffmpeg_command"].index("-filter_complex") + 1])

    def test_clip_window_from_choreo_recommended(self):
        tl = P.motion_timeline_compile(copy.deepcopy(TIMELINE_8S))
        rec = tl["recommended_beat_windows"][0]
        res = P.post_edit_concat([{
            "input": "clips/s01.mp4",
            "clip_start_s": rec["clip_start_s"],
            "clip_end_s": rec["clip_end_s"],
        }], "out/beat.mp4")
        self.assertTrue(res["passed"])
        self.assertEqual(res["clips"][0]["start_s"], rec["clip_start_s"])
        self.assertEqual(res["clips"][0]["end_s"], rec["clip_end_s"])
        self.assertEqual(res["clips"][0]["duration_s"], rec["duration_s"])
        self.assertTrue(rec["in_recommended_band"])

    def test_warning_outside_recommended_band(self):
        res = P.post_edit_concat(
            [{"input": "a.mp4", "start_s": 0, "end_s": 8}], "out.mp4")
        self.assertTrue(res["passed"])
        self.assertEqual([w["rule"] for w in res["warnings"]],
                         ["beat_window_length"])
        short = P.post_edit_concat(
            [{"input": "a.mp4", "start_s": 0, "end_s": 0.5}], "out.mp4")
        self.assertEqual([w["rule"] for w in short["warnings"]],
                         ["beat_window_length"])
        ideal = P.post_edit_concat(
            [{"input": "a.mp4", "start_s": 0, "end_s": 2.5}], "out.mp4")
        self.assertEqual(ideal["warnings"], [])

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            P.post_edit_concat([], "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": 2,
                                  "end_s": 2}], "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": -1,
                                  "end_s": 2}], "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": 0}],
                               "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"start_s": 0, "end_s": 2}], "out.mp4")
        with self.assertRaises(TypeError):
            P.post_edit_concat(["a.mp4"], "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": 0,
                                  "end_s": 2, "speed": 9}], "out.mp4")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": 0,
                                  "end_s": 2}], "")
        with self.assertRaises(ValueError):
            P.post_edit_concat([{"input": "a.mp4", "start_s": 0,
                                  "end_s": 2}], "out.mp4", speed=0)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "ffmpeg/ffprobe not installed")
    def test_execute_real_ffmpeg_trim_speed_concat(self):
        with tempfile.TemporaryDirectory() as td:
            clip1 = str(Path(td) / "c1.mp4")
            clip2 = str(Path(td) / "c2.mp4")
            silent = str(Path(td) / "silent.mp4")
            for path, audio in ((clip1, True), (clip2, True),
                                (silent, False)):
                cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
                       "-y", "-f", "lavfi", "-i",
                       "testsrc=size=160x90:rate=24:duration=4"]
                if audio:
                    cmd += ["-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=4",
                            "-c:a", "aac", "-shortest"]
                cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-preset", "ultrafast", path]
                proc = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            # trim 1-2s @2x (=0.5s) + trim 0.5-1.5s (=1.0s) -> 1.5s
            out = str(Path(td) / "beat.mp4")
            res = P.post_edit_concat([
                {"input": clip1, "start_s": 1.0, "end_s": 2.0,
                 "speed": 2.0},
                {"input": clip2, "beat_window": [0.5, 1.5]},
            ], out, execute=True, overwrite=True)
            self.assertTrue(res["passed"], res["errors"])
            self.assertTrue(res["executed"])
            self.assertEqual(res["returncode"], 0)
            self.assertTrue(Path(out).is_file())
            self.assertTrue(res["include_audio"])
            self.assertAlmostEqual(res["output_duration_s"], 1.5,
                                   delta=0.25)
            self.assertTrue(res["duration_matches_expected"])
            # mixed audio / silent clip -> anullsrc padding keeps concat aligned
            out2 = str(Path(td) / "mixed.mp4")
            res2 = P.post_edit_concat([
                {"input": silent, "start_s": 0.5, "end_s": 2.0},
                {"input": clip1, "start_s": 1.0, "end_s": 2.0},
            ], out2, execute=True)
            self.assertTrue(res2["passed"], res2["errors"])
            graph = res2["ffmpeg_command"][
                res2["ffmpeg_command"].index("-filter_complex") + 1]
            self.assertIn("anullsrc=r=48000:cl=stereo", graph)
            self.assertAlmostEqual(res2["output_duration_s"], 2.5,
                                   delta=0.25)
            self.assertTrue(res2["duration_matches_expected"])
            # video-only when no clip has audio
            res3 = P.post_edit_concat(
                [{"input": silent, "start_s": 0.5, "end_s": 2.0}],
                str(Path(td) / "vonly.mp4"), execute=True)
            self.assertTrue(res3["passed"], res3["errors"])
            self.assertFalse(res3["include_audio"])
            self.assertEqual([w["rule"] for w in res3["warnings"]],
                             ["post_edit_audio_dropped"])
            self.assertAlmostEqual(res3["output_duration_s"], 1.5,
                                   delta=0.25)

    def test_execute_missing_ffmpeg_fails_cleanly(self):
        res = P.post_edit_concat(
            [{"input": "a.mp4", "start_s": 0, "end_s": 2}], "out.mp4",
            execute=True, ffmpeg="no-such-ffmpeg-binary")
        self.assertFalse(res["passed"])
        self.assertEqual([e["rule"] for e in res["errors"]],
                         ["ffmpeg_missing"])
        self.assertFalse(res["executed"])


# =====================================================================
# Compact output + 2-stage gates + fix / did-you-mean (2026-12-22)
# =====================================================================

def json_size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False))


class TestCompactAndFixHints(unittest.TestCase):
    def test_prepare_shot_compact_default_drops_stages(self):
        full = shot_pack()
        comp = P.prepare_shot(
            declaration=DECLARATION, stillframe_dsl=EXAMPLE_DSL,
            beat="duel", shot="wide-1", dsl_slug="knight-v1",
            character_lock=LOCK, skeleton=SKELETON, negative=["blurry"],
            metadata=METADATA)
        self.assertEqual(comp["schema"], "shot-pack/1")
        self.assertEqual(comp["detail"], "compact")
        self.assertTrue(comp["passed"], comp["stage_passed"])
        # heavy bodies omitted
        self.assertNotIn("stages", comp)
        self.assertNotIn("declarations", comp)
        self.assertNotIn("skill_packs", comp["trace"])
        self.assertEqual(comp["trace"]["skill_packs_count"], 12)
        self.assertEqual(comp["trace"]["packs_hash"],
                         P.packs_hash(loader.repo_pins()))
        # core kept
        self.assertEqual(comp["flow"]["prompt"], full["flow"]["prompt"])
        self.assertEqual(comp["review_spec"], full["review_spec"])
        self.assertEqual(comp["trace"]["content_hash"],
                         full["trace"]["content_hash"])
        self.assertEqual(comp["trace_id"], TRACE_ID)
        self.assertEqual(comp["stage_passed"], full["stage_passed"])
        self.assertEqual(comp["counts"]["errors"], 0)
        self.assertGreaterEqual(comp["counts"]["warnings"], 1)
        # the compact shot-pack is far smaller than the full one
        self.assertLess(json_size(comp), json_size(full) * 0.25,
                        (json_size(comp), json_size(full)))

    def test_prepare_shot_full_opt_in_is_untouched(self):
        full = P.prepare_shot(
            declaration=DECLARATION, stillframe_dsl=EXAMPLE_DSL,
            beat="duel", shot="wide-1", dsl_slug="knight-v1",
            character_lock=LOCK, skeleton=SKELETON, negative=["blurry"],
            metadata=METADATA, full=True)
        self.assertNotIn("detail", full)
        self.assertEqual(set(full), {
            "schema", "tool", "passed", "stage_passed", "trace", "trace_id",
            "flow", "i2v_anchor", "review_spec", "canvaslint",
            "declarations", "stages", "human_review", "limit"})
        self.assertEqual(len(full["trace"]["skill_packs"]), 12)
        for stage in ("stillframe", "stillgen", "choreo", "timeline"):
            self.assertIn(stage, full["stages"])

    def test_compact_warnings_and_errors_carry_fix_and_stage(self):
        comp = P.prepare_shot(
            stillframe_dsl=EXAMPLE_DSL, beat="duel", shot="wide-1",
            dsl_slug="knight-v1", negative=["blurry"], metadata=METADATA)
        self.assertTrue(comp["warnings"])
        for warn in comp["warnings"]:
            self.assertIn("stage", warn)
            self.assertTrue(warn.get("fix"), warn)
        self.assertFalse(comp["passed"] is False and not comp.get("errors"))

    def test_compact_vector_error_has_rule_stage_and_fix(self):
        bad = {"couplings": [
            {"from": "camera.velocity", "to": "style.intensity", "gain": 0.8},
            {"from": "style.intensity", "to": "camera.velocity", "gain": 0.8},
        ]}
        comp = P.prepare_shot(stillframe_dsl=EXAMPLE_DSL, beat="b",
                              shot="s", dsl_slug="d", negative=["blurry"],
                              metadata=METADATA, vector_layers=bad)
        self.assertFalse(comp["passed"])
        self.assertNotIn("stages", comp)
        errs = comp["errors"]
        self.assertTrue(any(e["rule"] == "coupling_cycle_divergence"
                            and e["stage"] == "vector_layers"
                            and e.get("fix") for e in errs), errs)

    def test_canvaslint_lint_compact_and_full(self):
        text = STILLGEN_ONLY_TEXT.format(sha="a" * 40)
        comp = P.canvaslint_lint(text)
        full = P.canvaslint_lint(text, full=True)
        self.assertTrue(comp["passed"])
        self.assertNotIn("issues", comp)
        self.assertNotIn("lint", comp)
        self.assertNotIn("skill_packs", comp)
        self.assertEqual(comp["skill_packs_count"], 1)
        self.assertEqual(comp["packs_hash"], P.packs_hash({"stillgen": "a" * 40}))
        self.assertEqual(comp["content_hash"], full["content_hash"])
        self.assertEqual(comp["counts"], {"errors": 0, "warnings": 0})
        self.assertIn("issues", full)
        self.assertIn("lint", full)
        self.assertLess(json_size(comp), json_size(full))
        # failing lint: only the failures stay, with fix hints
        bad = text.replace("subject: a single cat\n", "")
        fail = P.canvaslint_lint(bad)
        self.assertFalse(fail["passed"])
        self.assertTrue(fail.get("errors"))
        self.assertTrue(all("fix" in e for e in fail["errors"]))
        self.assertIn("five_field_missing",
                      [e["rule"] for e in fail["errors"]])
        warn = P.canvaslint_lint(text.replace("negative: blurry\n", ""))
        self.assertTrue(warn["passed"])
        self.assertEqual([w["rule"] for w in warn["warnings"]],
                         ["negative_missing"])
        self.assertIn("fix", warn["warnings"][0])

    def test_stillgen_compile_compact_and_full(self):
        comp = P.stillgen_compile(EXAMPLE_DSL, negative=["blurry"],
                                  trace_id=TRACE_ID, metadata=METADATA)
        full = P.stillgen_compile(EXAMPLE_DSL, negative=["blurry"],
                                  trace_id=TRACE_ID, metadata=METADATA,
                                  full=True)
        self.assertEqual(comp["detail"], "compact")
        self.assertTrue(comp["passed"])
        self.assertNotIn("canvaslint_text", comp)
        self.assertNotIn("skill_packs", comp)
        self.assertIn("packs_hash", comp)
        self.assertNotIn("issues", comp["canvaslint"])
        self.assertNotIn("lint", comp["validate"])
        self.assertIn("canvaslint_text", full)
        self.assertEqual(len(full["skill_packs"]), 12)
        self.assertLess(json_size(comp), json_size(full) * 0.6)

    def test_packs_hash_is_order_independent(self):
        a = {"choreo": "A" * 40, "stillgen": "b" * 40}
        b = {"stillgen": "B" * 40, "choreo": "a" * 40}
        self.assertEqual(P.packs_hash(a), P.packs_hash(b))
        self.assertRegex(P.packs_hash(a), r"^[0-9a-f]{12}$")
        self.assertIsNone(P.packs_hash({}))

    def test_did_you_mean_vector_preset(self):
        with self.assertRaises(ValueError) as ctx:
            P.motion_vector_presets("swrd_clash")
        self.assertIn("did you mean 'sword_clash'", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            P.prepare_shot(stillframe_dsl=EXAMPLE_DSL, vector_layers="chse")
        self.assertIn("did you mean 'chase'", str(ctx2.exception))

    def test_did_you_mean_on_unknown_dial_violation(self):
        verdict = P.motion_vector_lint({}, dial="realistc")
        comp = P.compact_verdict(verdict)
        err = [e for e in comp["errors"] if e["rule"] == "dial_unknown"][0]
        self.assertEqual(err["did_you_mean"], "realistic")
        self.assertIn("fix", err)

    def test_did_you_mean_motion_tx_action(self):
        out = P.motion_tx("snapshoot")
        self.assertEqual(out["did_you_mean"], "snapshot")

    def test_did_you_mean_review_output_unknown_check(self):
        with tempfile.TemporaryDirectory() as td:
            good = make_bands_png(str(Path(td) / "g.png"))
            out = P.review_output(good, shot_pack()["review_spec"],
                                  extra_checks={"palete": {}})
        skip = [s for s in out["skipped"] if s["check"] == "palete"][0]
        self.assertEqual(skip["did_you_mean"], "palette")

    def test_verify_closest_threshold(self):
        v = P.verify
        self.assertEqual(v.levenshtein("kitten", "sitting"), 3)
        self.assertEqual(v.closest("swrd_clash", ["sword_clash", "chase"]),
                         "sword_clash")
        self.assertIsNone(v.closest("zzzzzzzzzz", ["sword_clash", "chase"]))
        self.assertIsNone(v.closest("chase", ["chase"]))  # exact = no hint


class TestPreGenCheck(unittest.TestCase):
    def test_pass_returns_prompt_and_review_spec(self):
        gate = P.pre_gen_check(
            declaration=DECLARATION, stillframe_dsl=EXAMPLE_DSL,
            beat="duel", shot="wide-1", dsl_slug="knight-v1",
            character_lock=LOCK, skeleton=SKELETON, negative=["blurry"],
            metadata=METADATA)
        self.assertEqual(gate["schema"], "gate/1")
        self.assertEqual(gate["gate"], "pre_gen")
        self.assertTrue(gate["passed"], gate.get("errors"))
        self.assertEqual(gate["paid_calls"], 0)
        self.assertTrue(gate["prompt"])
        self.assertIn("review_spec", gate)
        self.assertEqual(gate["trace_id"], TRACE_ID)
        self.assertIn("packs_hash", gate)
        self.assertEqual(gate["stage_passed"]["canvaslint"], True)
        self.assertTrue(all("fix" in w for w in gate.get("warnings", [])))

    def test_fail_lists_errors_with_fix_and_blocks_generator(self):
        bad = copy.deepcopy(BLOCKING)
        bad["actions"][1]["target"] = "taeho"   # ally -> ally
        gate = P.pre_gen_check(timeline=copy.deepcopy(BLOCKING_TIMELINE),
                               blocking=bad, trace_id=TRACE_ID)
        self.assertFalse(gate["passed"])
        rules = {e["rule"] for e in gate["errors"]}
        self.assertIn("blocking_friendly_fire", rules)
        for err in gate["errors"]:
            self.assertTrue(err.get("fix"), err)
            self.assertIn("stage", err)
        self.assertNotIn("prompt", gate)
        self.assertIn("do not call the generator", gate["next"])

    def test_input_error_is_a_gate_failure_with_did_you_mean(self):
        gate = P.pre_gen_check(stillframe_dsl=EXAMPLE_DSL,
                               vector_layers="swrd_clash")
        self.assertFalse(gate["passed"])
        err = gate["errors"][0]
        self.assertEqual(err["rule"], "input_invalid")
        self.assertEqual(err["did_you_mean"], "sword_clash")
        self.assertIn("fix", err)

    def test_forbidden_word_scan(self):
        gate = P.pre_gen_check(
            declaration=DECLARATION, stillframe_dsl=EXAMPLE_DSL,
            beat="duel", shot="wide-1", dsl_slug="knight-v1",
            negative=["blurry"], metadata=METADATA,
            forbidden=["watermark"])
        self.assertFalse(gate["passed"])
        hits = [e for e in gate["errors"] if e["rule"] == "forbidden_word"]
        self.assertTrue(hits)
        self.assertIn("watermark", hits[0]["detail"])
        self.assertIn("fix", hits[0])

    def test_clean_pack_without_forbidden_passes(self):
        gate = P.pre_gen_check(timeline=copy.deepcopy(BLOCKING_TIMELINE),
                               blocking=copy.deepcopy(BLOCKING),
                               trace_id=TRACE_ID)
        self.assertTrue(gate["passed"], gate.get("errors"))
        self.assertEqual(gate["counts"]["errors"], 0)


class TestPostGenCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.spec = shot_pack()["review_spec"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_frame_passes_with_zero_paid_calls(self):
        good = make_bands_png(str(self.dir / "good.png"))
        gate = P.post_gen_check(good, self.spec)
        self.assertEqual(gate["schema"], "gate/1")
        self.assertEqual(gate["gate"], "post_gen")
        self.assertTrue(gate["passed"], gate.get("errors"))
        self.assertEqual(gate["verdict"], "pass")
        self.assertEqual(gate["paid_calls"], 0)
        fc = gate["file_checks"]["frames"][0]
        self.assertTrue(fc["ok"])
        self.assertEqual((fc["width"], fc["height"]), (1024, 576))
        self.assertLess(fc["black_ratio"], 0.05)
        self.assertTrue(gate["framecheck"]["passed"])
        self.assertEqual(gate["framecheck"]["checks"]["palette"], "pass")
        self.assertFalse(gate["human_review"]["required"])

    def test_black_frame_and_dimension_mismatch_fail(self):
        from PIL import Image as _Image
        black = self.dir / "black.png"
        _Image.new("RGB", (1024, 576), (0, 0, 0)).save(black)
        gate = P.post_gen_check(str(black), self.spec)
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["verdict"], "fail")
        rules = {e["rule"] for e in gate["errors"]}
        self.assertIn("black_frame", rules)
        self.assertTrue(all("fix" in e for e in gate["errors"]))

        small = make_bands_png(str(self.dir / "small.png"), 640, 360)
        gate2 = P.post_gen_check(small, self.spec)
        self.assertFalse(gate2["passed"])
        self.assertIn("dimensions_mismatch",
                      {e["rule"] for e in gate2["errors"]})

    def test_missing_frame_fails_once(self):
        gate = P.post_gen_check(str(self.dir / "nope.png"), self.spec)
        self.assertFalse(gate["passed"])
        rules = [e["rule"] for e in gate["errors"]]
        self.assertEqual(rules, ["file_missing"])
        self.assertNotIn("framecheck", gate)

    def test_human_review_items_remain_for_eyes(self):
        good = make_bands_png(str(self.dir / "good2.png"))
        spec = copy.deepcopy(self.spec)
        spec["checks"] = {"contact": {"colour_a": "#FF00FF",
                                      "colour_b": "#00FFFF"}}
        gate = P.post_gen_check(good, spec)
        self.assertTrue(gate["passed"])        # code gate itself is clean
        self.assertEqual(gate["verdict"], "human_review")
        self.assertTrue(gate["human_review"]["required"])
        self.assertIn("contact",
                      [i["check"] for i in gate["human_review"]["items"]])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "ffmpeg/ffprobe not installed")
    def test_video_duration_audio_and_silence(self):
        good = make_bands_png(str(self.dir / "v.png"))
        mp4 = self.dir / "clip.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", good,
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-t", "2",
             "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
             str(mp4)], check=True)
        gate = P.post_gen_check(video=str(mp4), spec=self.spec,
                                min_duration_s=1.0, max_duration_s=3.0,
                                require_audio=True)
        self.assertTrue(gate["passed"], gate.get("errors"))
        vp = gate["file_checks"]["video"]
        self.assertTrue(vp["has_video"] and vp["has_audio"])
        self.assertAlmostEqual(vp["duration_s"], 2.0, delta=0.2)
        self.assertEqual(gate["file_checks"]["audio"]["measured"], True)
        # duration bound is enforced
        gate_long = P.post_gen_check(video=str(mp4), max_duration_s=1.0)
        self.assertIn("duration_out_of_range",
                      {e["rule"] for e in gate_long["errors"]})
        # silent audio track -> error when audio is required
        silent = self.dir / "silent.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", good,
             "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "2",
             "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
             str(silent)], check=True)
        gate_silent = P.post_gen_check(video=str(silent), require_audio=True)
        self.assertFalse(gate_silent["passed"])
        self.assertIn("audio_silent",
                      {e["rule"] for e in gate_silent["errors"]})


@unittest.skipUnless(HAVE_MCP, "mcp package not installed")
class TestMcpServer(unittest.TestCase):
    def test_server_exposes_structured_tools_and_skill_resources(self):
        mcp = mcp_server.mcp
        skill_total = sum(_disk_skill_counts().values())

        async def run():
            tools = await mcp.list_tools()
            names = {t.name for t in tools}
            required = {
                "prepare_shot", "review_output", "skills_index", "skill_get",
                "canvaslint_lint", "stillframe_evaluate", "stillgen_compile",
                "motion_eval", "motion_check", "motion_inspect", "motion_tx",
                "motion_export", "motion_prompt_compile",
                "motion_timeline_compile", "motion_vector_presets",
                "motion_vector_lint", "motion_vector_eval",
                "motion_vector_compile", "motion_action_blocking_lint",
                "motion_action_blocking_compile", "framecheck_palette",
                "framecheck_dimensions", "framecheck_contact",
                "framecheck_motion", "framecheck_video_time",
                "framecheck_vector_layers", "framecheck_entity_time",
                "post_edit_concat", "trim_beat_clips",
                "pre_gen_check", "post_gen_check",
                "clip_gate_check", "pregen_declaration_check",
                "identity_gate_check",
                "repo_status",
            }
            self.assertTrue(required <= names, required - names)
            self.assertEqual(mcp.name, "film-pipeline")
            # every tool is structured JSON (outputSchema present)
            for tool in tools:
                self.assertIsNotNone(tool.output_schema, tool.name)

            idx = await mcp.call_tool("skills_index", {})
            self.assertIsNotNone(idx.structured_content)
            self.assertEqual(idx.structured_content["count"], skill_total)

            got = await mcp.call_tool("skill_get", {
                "skill_id": "affectskill/facial-facs",
                "include_content": False})
            self.assertEqual(got.structured_content["id"],
                             "affectskill/facial-facs")

            shot = await mcp.call_tool("prepare_shot", {
                "stillframe_dsl": EXAMPLE_DSL,
                "beat": "duel", "shot": "wide-1", "dsl_slug": "knight-v1",
                "negative": ["blurry"], "metadata": METADATA,
            })
            pack = shot.structured_content
            self.assertEqual(pack["schema"], "shot-pack/1")
            self.assertEqual(pack["detail"], "compact")
            self.assertTrue(pack["passed"], pack["stage_passed"])
            self.assertEqual(pack["counts"]["errors"], 0)
            self.assertNotIn("stages", pack)
            self.assertEqual(pack["trace"]["trace_id"], TRACE_ID)

            shot_full = await mcp.call_tool("prepare_shot", {
                "stillframe_dsl": EXAMPLE_DSL,
                "beat": "duel", "shot": "wide-1", "dsl_slug": "knight-v1",
                "negative": ["blurry"], "metadata": METADATA,
                "full": True,
            })
            pack_full = shot_full.structured_content
            self.assertEqual(pack_full["canvaslint"]["issues"], [])
            self.assertIn("stages", pack_full)

            move = await mcp.call_tool("motion_eval", {
                "dsl": DSL_PASS, "session_id": "mcp-test"})
            self.assertTrue(move.structured_content["passed"])
            self.assertTrue(move.structured_content["committed"])

            vl = await mcp.call_tool("motion_vector_eval", {
                "preset": "sword_clash", "frames": 48})
            self.assertTrue(vl.structured_content["passed"],
                            vl.structured_content.get("errors"))
            vlc = await mcp.call_tool("motion_vector_compile", {
                "preset": "sword_clash",
                "scene": {"subject_motion": "돌진",
                          "camera_motion": "트래킹"}})
            self.assertTrue(vlc.structured_content["double_count"]["ok"])

            abl = await mcp.call_tool("motion_action_blocking_lint", {
                "text": "taeho shoves the front rank flat",
                "declaration": copy.deepcopy(BLOCKING)})
            self.assertFalse(abl.structured_content["passed"])
            self.assertTrue(abl.structured_content["declaration"]["passed"])
            self.assertIn("blocking_prompt_physics_causation",
                          [e["rule"] for e in
                           abl.structured_content["text"]["errors"]])
            abc = await mcp.call_tool("motion_action_blocking_compile", {
                "declaration": copy.deepcopy(BLOCKING)})
            self.assertIn("three-quarter diagonal staging",
                          "\n".join(abc.structured_content["prompt_fragments"]))
            shot_bl = await mcp.call_tool("prepare_shot", {
                "blocking": copy.deepcopy(BLOCKING), "trace_id": TRACE_ID})
            self.assertTrue(shot_bl.structured_content["passed"])
            self.assertTrue(shot_bl.structured_content["stage_passed"]["blocking"])

            res = await mcp.read_resource("skill://index")
            self.assertEqual(json.loads(res[0].content)["count"], skill_total)
            doc = await mcp.read_resource("skill://swordskill/kendo")
            self.assertTrue(doc[0].content.startswith("# kendo"))
            self.assertEqual(doc[0].mime_type, "text/markdown")

            templates = await mcp.list_resource_templates()
            self.assertIn("skill://{pack}/{skill}",
                          [t.uri_template for t in templates])

            # entity_time: MCP tool + prepare_shot overlay
            with tempfile.TemporaryDirectory() as td:
                et_frames = entity_time_freeze_sequence(Path(td))
                et_res = await mcp.call_tool("framecheck_entity_time", {
                    "frames": et_frames,
                    "freeze": {
                        "protagonist_colour": "#FF0000",
                        "frozen_objects": [{"name": "cup",
                                            "colour": "#D2D2D2"}],
                        "freeze_window": [0, 5], "release_index": 6}})
                self.assertEqual(et_res.structured_content["verdict"], "pass")
                shot_et = await mcp.call_tool("prepare_shot", {
                    "timeline": copy.deepcopy(ET_FREEZE_TIMELINE),
                    "entity_time": {"proxies": {"freeze": {
                        "protagonist_colour": "#FF0000"}}},
                    "trace_id": TRACE_ID})
                self.assertTrue(shot_et.structured_content["passed"])
                self.assertIn("protagonist만 컬러로 움직이고",
                              shot_et.structured_content["flow"]["prompt"])
                self.assertEqual(
                    shot_et.structured_content["review_spec"]["checks"]
                    ["entity_time"]["freeze"]["protagonist_colour"],
                    "#FF0000")

            # beat trim & I2V anchor: prepare_shot params + post_edit tool
            shot_i2v = await mcp.call_tool("prepare_shot", {
                "timeline": copy.deepcopy(TIMELINE_8S),
                "start_frame": "frames/s01_start.png",
                "character_refs": ["sheet-minsu.png"],
                "beat_window": [1.5, 3.5],
                "require_i2v": True,
                "trace_id": TRACE_ID})
            anchor = shot_i2v.structured_content["i2v_anchor"]
            self.assertTrue(shot_i2v.structured_content["passed"])
            self.assertTrue(anchor["complete"] and anchor["passed"])
            self.assertEqual(
                shot_i2v.structured_content["flow"]["beat_window"]
                ["duration_s"], 2.0)
            edit = await mcp.call_tool("post_edit_concat", {
                "clips": [{"input": "a.mp4", "start_s": 1.5,
                           "end_s": 3.5}],
                "output": "out/beat.mp4"})
            self.assertTrue(edit.structured_content["passed"])
            self.assertEqual(edit.structured_content["schema"],
                             "post-edit/1")
            self.assertIn("trim=start=1.5:end=3.5",
                          edit.structured_content["ffmpeg_command_str"])

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            asyncio.run(run())


    def test_gate_tools_over_mcp_and_compact_defaults(self):
        async def run():
            tools = await mcp_server.mcp.list_tools()
            names = {t.name for t in tools}
            self.assertTrue({"pre_gen_check", "post_gen_check"} <= names)
            gate = await mcp_server.mcp.call_tool("pre_gen_check", {
                "stillframe_dsl": EXAMPLE_DSL, "beat": "duel",
                "shot": "wide-1", "dsl_slug": "knight-v1",
                "negative": ["blurry"], "metadata": METADATA})
            g = gate.structured_content
            self.assertEqual(g["schema"], "gate/1")
            self.assertTrue(g["passed"], g.get("errors"))
            self.assertEqual(g["paid_calls"], 0)
            self.assertTrue(g["prompt"])
            with tempfile.TemporaryDirectory() as td:
                good = make_bands_png(str(Path(td) / "g.png"))
                pg = await mcp_server.mcp.call_tool("post_gen_check", {
                    "frames": good, "spec": g["review_spec"]})
                pgg = pg.structured_content
                self.assertTrue(pgg["passed"], pgg.get("errors"))
                self.assertEqual(pgg["verdict"], "pass")
                self.assertEqual(pgg["paid_calls"], 0)
            lint = await mcp_server.mcp.call_tool("canvaslint_lint", {
                "text": STILLGEN_ONLY_TEXT.format(sha="a" * 40)})
            self.assertEqual(lint.structured_content["counts"],
                             {"errors": 0, "warnings": 0})
            self.assertIn("packs_hash", lint.structured_content)
            self.assertNotIn("issues", lint.structured_content)

        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            asyncio.run(run())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
