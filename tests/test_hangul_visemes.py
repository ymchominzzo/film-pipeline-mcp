#!/usr/bin/env python3
"""Unit tests for hangul_visemes.py (pure stdlib, no ffmpeg needed).

Run from anywhere::

    python3 tests/test_hangul_visemes.py
    python3 -S tests/test_hangul_visemes.py
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import hangul_visemes as H  # noqa: E402

CONSONANTS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
CLUSTERS = ["ㄳ", "ㄵ", "ㄶ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅄ"]
CODA_ALL = [j for j in H.JONGSEONG if j]
ALL_VOWELS = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"

# Chorus 1 lyrics of 《경계》 × 〈그래도 안녕〉 (pilot v5)
C01 = "그래도 안녕, 그래도 안녕"
C02 = "멍든 모서리로 웃어 보네"
C03 = "서툴러도, 치여도, 다시"

ALL_VISEMES = {
    H.LIPS_CLOSED, H.NARROW_SLIT, H.SLIGHT_OPEN_TONGUE, H.OPEN_BACK,
    H.NEUTRAL_PASS, H.WIDE_OPEN, H.MID_OPEN, H.ROUND_SMALL,
    H.ROUND_PUCKER, H.FLAT_WIDE, H.SMILE_SLIT,
}


class TestConstants(unittest.TestCase):
    def test_jamo_tables(self):
        self.assertEqual(len(H.CHOSEONG), 19)
        self.assertEqual(len(H.JUNGSEONG), 21)
        self.assertEqual(len(H.JONGSEONG), 28)
        self.assertEqual(H.JONGSEONG[0], "")
        self.assertEqual(H.SCHEMA, "hangul-visemes/1")
        self.assertEqual(H.PROMPT_SCHEMA, "hangul-viseme-prompt/1")
        self.assertEqual(set(H.BILABIAL_JAMO), {"ㅁ", "ㅂ", "ㅃ", "ㅍ"})


class TestDecompose(unittest.TestCase):
    def test_split_syllable_examples(self):
        self.assertEqual(
            H.split_syllable("멍"),
            {"choseong": "ㅁ", "jungseong": "ㅓ", "jongseong": "ㅇ",
             "choseong_index": 6, "jungseong_index": 4,
             "jongseong_index": 21})
        ga = H.split_syllable("가")
        self.assertEqual((ga["choseong"], ga["jungseong"], ga["jongseong"]),
                         ("ㄱ", "ㅏ", ""))
        han = H.split_syllable("한")
        self.assertEqual((han["choseong"], han["jungseong"], han["jongseong"]),
                         ("ㅎ", "ㅏ", "ㄴ"))
        dak = H.split_syllable("닭")
        self.assertEqual((dak["choseong"], dak["jungseong"], dak["jongseong"]),
                         ("ㄷ", "ㅏ", "ㄺ"))
        self.assertIsNone(H.split_syllable("A"))
        self.assertIsNone(H.split_syllable(""))
        self.assertIsNone(H.split_syllable(" "))

    def test_every_syllable_round_trip(self):
        # deterministic decomposition for a sample across the whole range
        for code in range(0xAC00, 0xD7A4, 37):
            ch = chr(code)
            sp = H.split_syllable(ch)
            self.assertIsNotNone(sp)
            rebuilt = (0xAC00 + sp["choseong_index"] * 588
                       + sp["jungseong_index"] * 28 + sp["jongseong_index"])
            self.assertEqual(rebuilt, code)
        self.assertIsNotNone(H.split_syllable("힣"))

    def test_decompose_hangul_mixed_text(self):
        recs = H.decompose_hangul("멍든, 웃어 A")
        kinds = [r["kind"] for r in recs]
        self.assertEqual(kinds, ["syllable", "syllable", "punctuation",
                                 "space", "syllable", "syllable", "space",
                                 "other"])
        self.assertEqual(recs[0]["char"], "멍")
        self.assertEqual(recs[0]["choseong"], "ㅁ")
        self.assertTrue(recs[0]["bilabial_closure"])
        self.assertEqual(recs[0]["onset_viseme"], H.LIPS_CLOSED)
        self.assertEqual(recs[0]["vowel_viseme"], H.MID_OPEN)
        self.assertEqual(recs[0]["coda_viseme"], H.NEUTRAL_PASS)
        # 든: coda ㄴ -> SLIGHT_OPEN_TONGUE
        self.assertEqual(recs[1]["coda_viseme"], H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(recs[2]["pause_weight"], 0.6)

    def test_standalone_jamo(self):
        recs = H.decompose_hangul("ㅁㅏ")
        self.assertEqual(recs[0]["kind"], "jamo")
        self.assertEqual(recs[0]["viseme"], H.LIPS_CLOSED)
        self.assertTrue(recs[0]["bilabial_closure"])
        self.assertEqual(recs[1]["viseme"], H.WIDE_OPEN)
        self.assertEqual(recs[1]["jamo_type"], "vowel")


class TestVisemeMaps(unittest.TestCase):
    def test_consonant_categories(self):
        for jamo in CONSONANTS:
            vis = H.viseme_for_consonant(jamo)
            self.assertIn(vis, ALL_VISEMES, jamo)
        for jamo in "ㅁㅂㅃㅍ":
            self.assertEqual(H.viseme_for_consonant(jamo), H.LIPS_CLOSED)
        for jamo in "ㅅㅆㅈㅉㅊ":
            self.assertEqual(H.viseme_for_consonant(jamo), H.NARROW_SLIT)
        for jamo in "ㄴㄷㄸㅌㄹ":
            self.assertEqual(H.viseme_for_consonant(jamo),
                             H.SLIGHT_OPEN_TONGUE)
        for jamo in "ㄱㄲㅋ":
            self.assertEqual(H.viseme_for_consonant(jamo), H.OPEN_BACK)
        for jamo in "ㅇㅎ":
            self.assertEqual(H.viseme_for_consonant(jamo), H.NEUTRAL_PASS)

    def test_coda_clusters_simplified(self):
        self.assertEqual(H.CODA_CLUSTER_REPRESENTATIVE["ㄻ"], "ㅁ")
        self.assertEqual(H.viseme_for_consonant("ㄻ"), H.LIPS_CLOSED)
        self.assertEqual(H.viseme_for_consonant("ㄿ"), H.LIPS_CLOSED)
        self.assertEqual(H.viseme_for_consonant("ㅄ"), H.LIPS_CLOSED)
        self.assertEqual(H.viseme_for_consonant("ㄺ"), H.OPEN_BACK)
        self.assertEqual(H.viseme_for_consonant("ㄵ"), H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(H.viseme_for_consonant("ㄶ"), H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(H.viseme_for_consonant("ㄼ"), H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(H.viseme_for_consonant("ㄾ"), H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(H.viseme_for_consonant("ㅀ"), H.SLIGHT_OPEN_TONGUE)
        self.assertEqual(H.viseme_for_consonant("ㄳ"), H.OPEN_BACK)
        self.assertEqual(H.viseme_for_consonant("ㄽ"), H.SLIGHT_OPEN_TONGUE)
        for cluster in CLUSTERS:
            self.assertIn(cluster, H.CODA_CLUSTER_REPRESENTATIVE)
            self.assertIsNotNone(H.viseme_for_consonant(cluster))
        for coda in CODA_ALL:
            self.assertIn(H.viseme_for_consonant(coda), ALL_VISEMES, coda)
        self.assertIsNone(H.viseme_for_consonant(""))

    def test_vowel_map(self):
        expected = {
            "ㅏ": H.WIDE_OPEN, "ㅑ": H.WIDE_OPEN, "ㅘ": H.WIDE_OPEN,
            "ㅓ": H.MID_OPEN, "ㅕ": H.MID_OPEN, "ㅝ": H.MID_OPEN,
            "ㅗ": H.ROUND_SMALL, "ㅛ": H.ROUND_SMALL,
            "ㅜ": H.ROUND_PUCKER, "ㅠ": H.ROUND_PUCKER,
            "ㅡ": H.FLAT_WIDE, "ㅣ": H.SMILE_SLIT,
            "ㅐ": H.WIDE_OPEN, "ㅒ": H.WIDE_OPEN,
            "ㅔ": H.MID_OPEN, "ㅖ": H.MID_OPEN,
            "ㅚ": H.ROUND_SMALL, "ㅟ": H.ROUND_PUCKER,
            "ㅙ": H.ROUND_SMALL, "ㅞ": H.ROUND_PUCKER,
            "ㅢ": H.FLAT_WIDE,
        }
        for v in ALL_VOWELS:
            primary, secondary = H.visemes_for_vowel(v)
            self.assertEqual(primary, expected[v], v)
            self.assertIn(primary, ALL_VISEMES)
            if secondary is not None:
                self.assertIn(secondary, ALL_VISEMES)
        # diphthong transitions
        self.assertEqual(H.visemes_for_vowel("ㅐ"), (H.WIDE_OPEN, H.SMILE_SLIT))
        self.assertEqual(H.visemes_for_vowel("ㅔ"), (H.MID_OPEN, H.SMILE_SLIT))
        self.assertEqual(H.visemes_for_vowel("ㅚ"),
                         (H.ROUND_SMALL, H.SMILE_SLIT))
        self.assertEqual(H.visemes_for_vowel("ㅟ"),
                         (H.ROUND_PUCKER, H.SMILE_SLIT))
        self.assertEqual(H.visemes_for_vowel("ㅙ"),
                         (H.ROUND_SMALL, H.WIDE_OPEN))
        self.assertEqual(H.visemes_for_vowel("ㅞ"),
                         (H.ROUND_PUCKER, H.MID_OPEN))
        self.assertEqual(H.visemes_for_vowel("ㅢ"),
                         (H.FLAT_WIDE, H.SMILE_SLIT))
        # plain vowels have no transition
        for v in "ㅏㅑㅘㅓㅕㅝㅗㅛㅜㅠㅡㅣ":
            self.assertIsNone(H.visemes_for_vowel(v)[1], v)


class TestSyllablesToVisemes(unittest.TestCase):
    def test_bilabial_onset_and_coda_anchors(self):
        res = H.syllables_to_visemes("밥")
        self.assertEqual(res["schema"], "hangul-visemes/1")
        self.assertEqual(res["syllable_count"], 1)
        self.assertEqual(res["bilabial_anchor_count"], 2)
        anchors = res["bilabial_anchors"]
        self.assertEqual([a["role"] for a in anchors], ["onset", "coda"])
        self.assertTrue(all(a["jamo"] == "ㅂ" for a in anchors))
        self.assertEqual([v["viseme"] for v in res["visemes"]],
                         [H.LIPS_CLOSED, H.WIDE_OPEN, H.LIPS_CLOSED])
        self.assertTrue(res["visemes"][0]["bilabial_anchor"])
        self.assertTrue(res["visemes"][2]["bilabial_anchor"])

    def test_neutral_onset_coda_follow_vowel(self):
        # 앙: ㅇ onset & coda are neutral -> only the vowel shape remains
        res = H.syllables_to_visemes("앙")
        self.assertEqual([v["viseme"] for v in res["visemes"]],
                         [H.WIDE_OPEN])
        self.assertEqual(res["bilabial_anchor_count"], 0)
        # 멍: ㅁ onset closes, ㅓ mid-open, ㅇ coda neutral
        meng = H.syllables_to_visemes("멍")
        self.assertEqual([v["viseme"] for v in meng["visemes"]],
                         [H.LIPS_CLOSED, H.MID_OPEN])
        self.assertEqual(meng["bilabial_anchors"][0]["jamo"], "ㅁ")
        self.assertEqual(meng["bilabial_anchors"][0]["role"], "onset")

    def test_coda_cluster_anchor(self):
        for char, anchor_jamo, cluster in (("삶", "ㅁ", "ㄻ"),
                                           ("값", "ㅂ", "ㅄ"),
                                           ("읊", "ㅂ", "ㄿ"),
                                           ("앞", "ㅍ", None)):
            res = H.syllables_to_visemes(char)
            self.assertGreaterEqual(res["bilabial_anchor_count"], 1, char)
            coda_anchors = [a for a in res["bilabial_anchors"]
                            if a["role"] == "coda"]
            self.assertEqual(len(coda_anchors), 1, char)
            self.assertEqual(coda_anchors[0]["jamo"], anchor_jamo, char)
            self.assertEqual(coda_anchors[0]["coda_cluster"], cluster, char)
        dak = H.syllables_to_visemes("닭")
        coda = [v for v in dak["visemes"] if v["role"] == "coda"][0]
        self.assertEqual(coda["viseme"], H.OPEN_BACK)
        self.assertEqual(coda["jamo"], "ㄱ")

    def test_dedupe_consecutive_same_viseme(self):
        res = H.syllables_to_visemes("아아")
        self.assertEqual(res["raw_state_count"], 2)
        self.assertEqual(len(res["visemes"]), 1)
        self.assertEqual(res["visemes"][0]["viseme"], H.WIDE_OPEN)
        self.assertEqual(res["visemes"][0]["count"], 2)
        self.assertEqual(res["visemes"][0]["syllables"], ["아", "아"])

    def test_diphthong_brief_transition(self):
        res = H.syllables_to_visemes("개")
        seq = res["visemes"]
        self.assertEqual([v["viseme"] for v in seq],
                         [H.OPEN_BACK, H.WIDE_OPEN, H.SMILE_SLIT])
        self.assertTrue(seq[2]["brief"])
        self.assertEqual(seq[2]["role"], "transition")

    def test_chorus1_anchor_counts(self):
        self.assertEqual(H.syllables_to_visemes(C01)["bilabial_anchor_count"], 0)
        c02 = H.syllables_to_visemes(C02)
        self.assertEqual(c02["syllable_count"], 10)
        self.assertEqual(c02["bilabial_anchor_count"], 3)
        self.assertEqual([a["syllable"] for a in c02["bilabial_anchors"]],
                         ["멍", "모", "보"])
        self.assertEqual([a["jamo"] for a in c02["bilabial_anchors"]],
                         ["ㅁ", "ㅁ", "ㅂ"])
        self.assertEqual(H.syllables_to_visemes(C03)["bilabial_anchor_count"], 0)

    def test_empty_and_non_hangul(self):
        empty = H.syllables_to_visemes("")
        self.assertEqual(empty["syllable_count"], 0)
        self.assertEqual(empty["visemes"], [])
        self.assertEqual(empty["bilabial_anchors"], [])
        latin = H.syllables_to_visemes("hello")
        self.assertEqual(latin["syllable_count"], 0)
        self.assertEqual(latin["visemes"], [])


class TestPromptHint(unittest.TestCase):
    def test_prompt_hint_shape_and_positive_phrasing(self):
        hint = H.build_viseme_prompt_hint(C02, start_s=0.0, duration_s=3.81)
        self.assertIsInstance(hint, str)
        self.assertTrue(hint.startswith("Lip-sync mouth shapes — "))
        self.assertIn("0.00–", hint)
        self.assertIn("lips press closed (m)", hint)
        self.assertIn("lips press closed (b)", hint)
        self.assertIn("Close the lips fully on every bilabial m/b", hint)
        self.assertIn("Keep the lips moving on every syllable", hint)
        lowered = hint.lower()
        for banned in (" don't", " do not", " no ", "not ", "never "):
            self.assertNotIn(banned, lowered)
        self.assertLessEqual(len(hint.split()), 120)
        # ends at the supplied duration
        self.assertIn("3.81s:", hint)

    def test_start_offset_and_max_beats(self):
        hint = H.build_viseme_prompt_hint("서툴러도, 치여도, 다시",
                                          start_s=8.0, duration_s=4.292,
                                          max_beats=2)
        self.assertIn("8.00–", hint)
        self.assertIn("12.29s:", hint)
        rep = H.viseme_prompt_report("서툴러도, 치여도, 다시", start_s=8.0,
                                     duration_s=4.292, max_beats=2)
        self.assertLessEqual(len(rep["beats"]), 2)
        self.assertEqual(rep["schema"], "hangul-viseme-prompt/1")

    def test_no_bilabial_no_closure_rule(self):
        hint = H.build_viseme_prompt_hint(C01, duration_s=4.208)
        self.assertNotIn("lips press closed", hint)
        self.assertNotIn("Close the lips fully", hint)
        self.assertIn("Keep the lips moving", hint)

    def test_duration_estimate_and_empty(self):
        rep = H.viseme_prompt_report(C01)
        self.assertTrue(rep["duration_estimated"])
        self.assertGreater(rep["duration_s"], 0)
        self.assertTrue(rep["prompt_hint"])
        self.assertEqual(H.build_viseme_prompt_hint(""), "")
        self.assertEqual(H.build_viseme_prompt_hint("hello world"), "")
        rep_empty = H.viseme_prompt_report("")
        self.assertEqual(rep_empty["beats"], [])
        self.assertEqual(rep_empty["prompt_hint"], "")
        self.assertEqual(rep_empty["prompt_words"], 0)

    def test_beats_cover_syllables_in_order(self):
        rep = H.viseme_prompt_report(C01, duration_s=4.208, max_beats=8)
        self.assertTrue(rep["beats"])
        self.assertLessEqual(len(rep["beats"]), 8)
        joined = "".join(b["syllables"] for b in rep["beats"])
        self.assertEqual(joined, "그래도안녕그래도안녕")
        prev_end = 0.0
        for b in rep["beats"]:
            self.assertGreaterEqual(b["start_s"], prev_end - 1e-6)
            self.assertGreater(b["end_s"], b["start_s"])
            prev_end = b["end_s"]
        self.assertAlmostEqual(prev_end, 4.208, delta=0.02)
        self.assertEqual(sorted(rep["beats"], key=lambda b: b["start_s"]),
                         rep["beats"])

    def test_beats_include_bilabial_closure_first(self):
        rep = H.viseme_prompt_report(C02, duration_s=3.81)
        anchor_beats = [b for b in rep["beats"]
                        if any("press closed" in v for v in b["visemes"])]
        self.assertTrue(anchor_beats)
        for b in anchor_beats:
            self.assertIn("press closed", b["visemes"][0])
        self.assertEqual(len(rep["bilabial_anchors"]), 3)

    def test_chorus1_smoke_all_three_lines(self):
        hints = {}
        for label, text, dur in (("C01", C01, 4.208), ("C02", C02, 3.81),
                                 ("C03", C03, 4.292)):
            rep = H.viseme_prompt_report(text, start_s=0.0,
                                         duration_s=dur, max_beats=8)
            self.assertTrue(rep["prompt_hint"], label)
            self.assertLessEqual(rep["prompt_words"], 120, label)
            self.assertLessEqual(len(rep["beats"]), 8, label)
            self.assertGreaterEqual(len(rep["beats"]), 1, label)
            self.assertIn(f"{dur:.2f}s:", rep["prompt_hint"], label)
            json.dumps(rep)
            hints[label] = rep["prompt_hint"]
        self.assertEqual(H.syllables_to_visemes(C02)["bilabial_anchor_count"], 3)

    def test_cli_smoke(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "hangul_visemes.py"),
             C02, "--duration", "3.81", "--prompt-only"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertIn("Lip-sync mouth shapes", proc.stdout)
        self.assertIn("lips press closed (m)", proc.stdout)
        proc2 = subprocess.run(
            [sys.executable, str(ROOT / "hangul_visemes.py"),
             C02, "--duration", "3.81", "--decompose"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc2.returncode, 0, proc2.stderr[-300:])
        data = json.loads(proc2.stdout)
        self.assertEqual(data["schema"], "hangul-viseme-prompt/1")
        self.assertIn("syllables", data)
        self.assertEqual(data["syllable_count"], 10)

    def test_pipeline_and_server_wiring(self):
        import pipeline as P
        res = P.hangul_viseme_prompt_check(C02, duration_s=3.81)
        self.assertEqual(res["schema"], "hangul-viseme-prompt/1")
        self.assertEqual(res["bilabial_anchor_count"], 3)
        with self.assertRaises(ValueError):
            P.hangul_viseme_prompt_check(None)

        try:
            import server as mcp_server
        except Exception as exc:  # mcp not installed (e.g. python3 -S)
            self.skipTest(f"mcp server unavailable: {exc}")

        async def run():
            tools = await mcp_server.mcp.list_tools()
            tool = next(t for t in tools
                        if t.name == "hangul_viseme_prompt_check")
            self.assertIsNotNone(tool.output_schema)
            call = await mcp_server.mcp.call_tool(
                "hangul_viseme_prompt_check",
                {"text": C02, "duration_s": 3.81})
            body = call.structured_content
            self.assertEqual(body["schema"], "hangul-viseme-prompt/1")
            self.assertIn("lips press closed (m)", body["prompt_hint"])

        asyncio.run(run())



def _no_hangul(text: str) -> bool:
    """True when text carries no Hangul / archaic-jamo glyphs."""
    for ch in text:
        code = ord(ch)
        if (0xAC00 <= code <= 0xD7A3 or 0x1100 <= code <= 0x11FF
                or 0x3130 <= code <= 0x318F):
            return False
    return True

class TestArchaicHunminjeongeum(unittest.TestCase):
    """옛한글 phoneme visemes (multilingual lyrics) — 100% English hint output."""

    def test_every_archaic_glyph_maps_to_its_viseme(self):
        expected = {
            "ㅸ": (H.LOWER_LIP_TEETH, None),
            "ᄫ": (H.LOWER_LIP_TEETH, None),
            "ㆄ": (H.LOWER_LIP_TEETH_PUFF, None),
            "ᅗ": (H.LOWER_LIP_TEETH_PUFF, None),
            "ㅱ": (H.ROUNDED_BILABIAL_GLIDE, None),
            "ᄝ": (H.ROUNDED_BILABIAL_GLIDE, None),
            "ㅿ": (H.VOICED_TEETH_SLIT, None),
            "ᅀ": (H.VOICED_TEETH_SLIT, None),
            "ㆆ": (H.GLOTTAL_HOLD, None),
            "ᅙ": (H.GLOTTAL_HOLD, None),
            "ㆍ": (H.ROUND_LOW_OPEN, None),
            "ᆞ": (H.ROUND_LOW_OPEN, None),
            "ㆎ": (H.ROUND_LOW_OPEN, H.SMILE_SLIT),
            "ᆡ": (H.ROUND_LOW_OPEN, H.SMILE_SLIT),
        }
        for glyph, (primary, secondary) in expected.items():
            jtype, vis, sec = H.ARCHAIC_VISEME[glyph]
            self.assertEqual(vis, primary, glyph)
            self.assertEqual(sec, secondary, glyph)
            recs = H.decompose_hangul(glyph)
            self.assertEqual(len(recs), 1, glyph)
            self.assertEqual(recs[0]["kind"], "jamo", glyph)
            self.assertEqual(recs[0]["viseme"], primary, glyph)
            self.assertTrue(recs[0].get("archaic"), glyph)
            if jtype == "vowel":
                self.assertEqual(H.visemes_for_vowel(glyph),
                                 (primary, secondary), glyph)
            else:
                self.assertEqual(H.viseme_for_consonant(glyph), primary, glyph)

    def test_archaic_glyph_codepoints(self):
        # compat jamo block (U+3178, U+3184, U+3171, U+317F, U+3186,
        # U+318D, U+318E) and the choseong/jungseong forms
        for cp, glyph in ((0x3178, "ㅸ"), (0x3184, "ㆄ"), (0x3171, "ㅱ"),
                          (0x317F, "ㅿ"), (0x3186, "ㆆ"), (0x318D, "ㆍ"),
                          (0x318E, "ㆎ"), (0x112B, "ᄫ"), (0x1157, "ᅗ"),
                          (0x111D, "ᄝ"), (0x1140, "ᅀ"), (0x1159, "ᅙ"),
                          (0x119E, "ᆞ"), (0x11A1, "ᆡ")):
            self.assertEqual(chr(cp), glyph)
            self.assertIn(glyph, H.ARCHAIC_VISEME)

    def test_archaic_phrases_in_hint_are_ascii_english(self):
        hint = H.build_viseme_prompt_hint(
            "ㅸㆍㅿㆆㆎ", start_s=0.0, duration_s=2.0)
        self.assertTrue(hint)
        self.assertIn("lower lip brushes upper teeth (v)", hint)
        self.assertIn("rounded low open jaw between ah and oh (aw)", hint)
        self.assertIn("teeth narrow in a voiced slit (z)", hint)
        self.assertIn("brief crisp breath-hold, lips still", hint)
        self.assertIn("narrow smile", hint)  # ㆎ glide
        self.assertTrue(_no_hangul(hint), hint)

    def test_phoneme_tokens_foreign_symbols(self):
        toks = H.phoneme_tokens("v f z ʔ ɒ")
        self.assertEqual([t["viseme"] for t in toks], [
            H.LOWER_LIP_TEETH, H.LOWER_LIP_TEETH_PUFF, H.VOICED_TEETH_SLIT,
            H.GLOTTAL_HOLD, H.ROUND_LOW_OPEN])
        self.assertEqual([t["jamo"] for t in toks],
                         ["ㅸ", "ㆄ", "ㅿ", "ㆆ", "ㆍ"])
        # multi-char symbol pʰ -> ㆄ, w -> ㅱ, literal archaic glyph
        toks2 = H.phoneme_tokens("pʰ w β ㅿ")
        self.assertEqual([t["viseme"] for t in toks2], [
            H.LOWER_LIP_TEETH_PUFF, H.ROUNDED_BILABIAL_GLIDE,
            H.LOWER_LIP_TEETH, H.VOICED_TEETH_SLIT])
        self.assertEqual(H.phoneme_tokens("hello"), [])
        self.assertEqual(H.phoneme_tokens(None), [])

    def test_all_prompt_hints_are_ascii_only(self):
        for text, dur in ((C01, 4.208), (C02, 3.81), (C03, 4.292),
                          ("ㅸㆍㅿ", 1.5), ("ㆄㆆㅱ", 1.2)):
            hint = H.build_viseme_prompt_hint(text, duration_s=dur)
            self.assertTrue(_no_hangul(hint), (text, hint))


class TestNonEvenSyllableTiming(unittest.TestCase):
    """강박·정박 금지 — real syllable_timings + pace/duration tags."""

    def test_fast_pickup_rest_and_held_vowel_windows(self):
        # "그래도" — two rapid pickup syllables, brief rest, 1.0 s held vowel
        timings = [("그", 0.00, 0.09), ("래", 0.09, 0.17), ("도", 0.25, 1.25)]
        rep = H.viseme_prompt_report("그래도", syllable_timings=timings)
        self.assertEqual(rep["timing_mode"], "syllable_timings")
        self.assertFalse(rep["timing_mode_uniform"])
        self.assertEqual(rep["duration_s"], 1.25)
        beats = rep["beats"]
        self.assertEqual([b["kind"] for b in beats],
                         ["syllable", "syllable", "rest", "syllable"])
        self.assertEqual((beats[0]["start_s"], beats[0]["end_s"]), (0.0, 0.09))
        self.assertEqual(beats[0]["pace"], "rapid")
        self.assertEqual(beats[0]["duration_ms"], 90)
        self.assertEqual((beats[1]["start_s"], beats[1]["end_s"]), (0.09, 0.17))
        self.assertEqual(beats[1]["pace"], "rapid")
        self.assertEqual((beats[2]["start_s"], beats[2]["end_s"]), (0.17, 0.25))
        self.assertEqual(beats[2]["pace"], "brief rest")
        self.assertEqual(beats[2]["duration_ms"], 80)
        self.assertIn("lips softly closed/resting", beats[2]["phrase"])
        self.assertEqual((beats[3]["start_s"], beats[3]["end_s"]), (0.25, 1.25))
        self.assertEqual(beats[3]["pace"], "held")
        self.assertEqual(beats[3]["duration_ms"], 1000)
        hint = rep["prompt_hint"]
        # exact non-even timestamp windows in the English prompt hint
        self.assertIn("0.00–0.09s:", hint)
        self.assertIn("0.09–0.17s:", hint)
        self.assertIn("0.17–0.25s: brief rest (80ms, lips softly closed)", hint)
        self.assertIn("0.25–1.25s:", hint)
        self.assertIn("rapid (90ms)", hint)
        self.assertIn("rapid (80ms)", hint)
        self.assertIn("held (1000ms)", hint)
        self.assertIn("Follow these exact syllable windows", hint)
        self.assertTrue(_no_hangul(hint), hint)

    def test_pace_classification_boundaries(self):
        self.assertEqual(H.classify_pace(120), "rapid")
        self.assertEqual(H.classify_pace(179), "rapid")
        self.assertEqual(H.classify_pace(180), "steady")
        self.assertEqual(H.classify_pace(320), "steady")
        self.assertEqual(H.classify_pace(419), "steady")
        self.assertEqual(H.classify_pace(420), "long")
        self.assertEqual(H.classify_pace(749), "long")
        self.assertEqual(H.classify_pace(750), "held")
        self.assertEqual(H.classify_pace(950), "held")
        self.assertEqual(H.classify_pace(200, kind="rest"), "brief rest")
        self.assertEqual(H.classify_pace(500, kind="rest"), "brief rest")
        self.assertEqual(H.classify_pace(650, kind="rest"), "rest")

    def test_leading_trailing_rest_and_duration(self):
        timings = [{"syllable": "내", "start_s": 0.10, "end_s": 0.40},
                   {"syllable": "일", "start_s": 0.40, "end_s": 0.90}]
        rep = H.viseme_prompt_report("내일", syllable_timings=timings,
                                     duration_s=1.40)
        kinds = [b["kind"] for b in rep["beats"]]
        self.assertEqual(kinds, ["rest", "syllable", "syllable", "rest"])
        self.assertEqual((rep["beats"][0]["start_s"], rep["beats"][0]["end_s"]),
                         (0.0, 0.10))
        self.assertEqual(rep["beats"][0]["pace"], "brief rest")
        self.assertEqual((rep["beats"][-1]["start_s"], rep["beats"][-1]["end_s"]),
                         (0.9, 1.4))
        self.assertEqual(rep["beats"][-1]["pace"], "brief rest")  # 500ms boundary
        self.assertEqual(rep["duration_s"], 1.4)
        self.assertIn("0.90–1.40s: brief rest (500ms, lips softly closed)",
                      rep["prompt_hint"])
        # a longer gap (650ms) is a full "rest", not a brief one
        rep2 = H.viseme_prompt_report(
            "내일", syllable_timings=timings, duration_s=1.55)
        self.assertEqual(rep2["beats"][-1]["pace"], "rest")
        self.assertIn("0.90–1.55s: rest (650ms, lips softly closed)",
                      rep2["prompt_hint"])

    def test_no_rest_when_windows_are_contiguous(self):
        timings = [("가", 0.0, 0.3), ("나", 0.3, 0.6), ("다", 0.6, 0.9)]
        rep = H.viseme_prompt_report("가나다", syllable_timings=timings)
        self.assertEqual([b["kind"] for b in rep["beats"]],
                         ["syllable", "syllable", "syllable"])
        self.assertNotIn("lips softly closed", rep["prompt_hint"])

    def test_timings_validation_errors(self):
        with self.assertRaises(ValueError):
            H.build_viseme_prompt_hint("그래도",
                                       syllable_timings=[("그", 0.0, 0.1)])
        with self.assertRaises(ValueError):
            H.build_viseme_prompt_hint(
                "가나", syllable_timings=[("가", 0.5, 0.5), ("나", 0.5, 1.0)])
        with self.assertRaises(ValueError):
            H.build_viseme_prompt_hint(
                "가나", syllable_timings=[("가", 0.0, 0.5)])
        with self.assertRaises(ValueError):
            H.build_viseme_prompt_hint("hello",
                                       syllable_timings=[("a", 0.0, 0.5)])

    def test_uniform_estimate_flag_for_multisyllable_singing(self):
        rep = H.viseme_prompt_report(C02, duration_s=3.81)
        self.assertEqual(rep["timing_mode"], "uniform_estimate")
        self.assertTrue(rep["timing_mode_uniform"])
        self.assertIn("syllable_timings", rep["timing_note"])
        # < 4 syllables: not flagged
        short = H.viseme_prompt_report("안녕", duration_s=1.0)
        self.assertEqual(short["timing_mode"], "uniform_short")
        self.assertFalse(short["timing_mode_uniform"])
        self.assertNotIn("timing_note", short)

    def test_timing_mode_does_not_force_uniform_windows(self):
        timings = [("그", 0.00, 0.09), ("래", 0.09, 0.17), ("도", 0.25, 1.25)]
        hint = H.build_viseme_prompt_hint("그래도", syllable_timings=timings)
        # windows differ — not evenly divided
        self.assertIn("0.00–0.09s", hint)
        self.assertIn("0.25–1.25s", hint)
        self.assertNotIn("0.00–0.42s", hint)

    def test_cli_timings_smoke(self):
        timings = json.dumps([["그", 0.0, 0.09], ["래", 0.09, 0.17],
                              ["도", 0.25, 1.25]])
        proc = subprocess.run(
            [sys.executable, str(ROOT / "hangul_visemes.py"), "그래도",
             "--timings", timings, "--prompt-only"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
        self.assertIn("held (1000ms)", proc.stdout)
        self.assertIn("brief rest (80ms, lips softly closed)", proc.stdout)
        proc2 = subprocess.run(
            [sys.executable, str(ROOT / "hangul_visemes.py"), "그래도",
             "--timings", timings],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc2.returncode, 0, proc2.stderr[-300:])
        data = json.loads(proc2.stdout)
        self.assertEqual(data["timing_mode"], "syllable_timings")
        self.assertEqual(len(data["beats"]), 4)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"ALL PASS ({result.testsRun} tests)")
        sys.exit(0)
    sys.exit(1)
