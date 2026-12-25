"""Hangul → physical lip/jaw viseme tags for lip-sync prompts (pure stdlib).

Decomposes Korean Hangul syllables (U+AC00..U+D7A3) deterministically into
``(choseong, jungseong, jongseong)`` and maps the Hunminjeongeum articulatory
categories (오음 + 원순/평순/개구도) to concrete physical mouth-state visemes
that an I2V video model can follow:

* **순음** ㅁ ㅂ ㅃ ㅍ -> ``LIPS_CLOSED`` (bilabial press / release — the
  strongest visible anchor, highlighted on every occurrence)
* **치음** ㅅ ㅆ ㅈ ㅉ ㅊ -> ``NARROW_SLIT`` (teeth close, narrow slit)
* **설음** ㄴ ㄷ ㄸ ㅌ ㄹ -> ``SLIGHT_OPEN_TONGUE``
* **아음** ㄱ ㄲ ㅋ -> ``OPEN_BACK`` (jaw slightly lowered, open mouth)
* **후음** ㅇ ㅎ -> ``NEUTRAL_PASS`` (follows the vowel shape)
* vowels: ㅏ ㅑ ㅘ -> ``WIDE_OPEN``; ㅓ ㅕ ㅝ -> ``MID_OPEN``;
  ㅗ ㅛ -> ``ROUND_SMALL``; ㅜ ㅠ -> ``ROUND_PUCKER``; ㅡ -> ``FLAT_WIDE``;
  ㅣ -> ``SMILE_SLIT``; diphthongs ㅐ ㅒ ㅔ ㅖ ㅚ ㅟ ㅙ ㅞ ㅢ carry a primary
  shape plus a brief transition shape.
* coda clusters (ㄳ ㄵ ㄶ ㄺ ㄻ ㄼ ㄽ ㄾ ㄿ ㅀ ㅄ) simplify to the standard
  representative coda sound (e.g. ㄻ -> ㅁ ``LIPS_CLOSED``).

Public API (0 paid calls, pure standard library):

* ``decompose_hangul(text)`` -> list of syllable records
* ``syllables_to_visemes(text)`` -> deduplicated/simplified mouth-state
  sequence + every bilabial lip-closure anchor
* ``build_viseme_prompt_hint(text, start_s=0.0, duration_s=None,
  max_beats=8, syllable_timings=None)`` -> concise positive-phrasing English
  prompt line.  **The hint is 100% English mouth-shape descriptions** (ASCII
  only: ``lips press closed (m)`` — no Hangul / archaic glyphs ever reach the
  visual prompt; raw Hangul in a video prompt makes Veo render floating
  gibberish text, caught by ``clip_gate``'s ``raw_hangul_in_visual_prompt``).
*
  **Non-even syllable timing (강박 · 정박 금지)** — pass ``syllable_timings``
  (a list of ``(syllable, start_s, end_s)`` tuples or dicts with
  ``start_s``/``end_s`` in post-cut coordinates) so a held vowel gets its
  real long span, a fast pickup syllable gets its real short span and a rest
  gap explicitly says ``lips softly closed/resting`` instead of dividing the
  duration evenly.  Every window carries an explicit pace + duration tag
  (``rapid (130ms)`` / ``steady (320ms)`` / ``long (640ms)`` / ``held
  (950ms)`` / ``brief rest (200ms, lips softly closed)``).  Without timings
  on a multi-syllable (>= 4 syllables) singing line, ``timing_mode`` is
  flagged ``uniform_estimate`` (clip_gate ``uniform_viseme_timing``).
*
  **Archaic Hunminjeongeum (옛한글) phoneme visemes** for multilingual /
  foreign-language lyrics — 순경음 비읍 ``ㅸ [v/β/f]`` -> ``LOWER_LIP_TEETH``,
  순경음 피읖 ``ㆄ [f/pʰ]`` -> ``LOWER_LIP_TEETH_PUFF``, 순경음 미음 ``ㅱ
  [w̃/m]`` -> ``ROUNDED_BILABIAL_GLIDE``, 반치음 ``ㅿ [z/ʐ]`` ->
  ``VOICED_TEETH_SLIT``, 여린히읗 ``ㆆ [ʔ]`` -> ``GLOTTAL_HOLD``, 아래아
  ``ㆍ [ɒ/ʌ]`` -> ``ROUND_LOW_OPEN``, 아래애 ``ㆎ`` -> ``ROUND_LOW_OPEN`` +
  brief ``SMILE_SLIT`` glide.  ``phoneme_tokens(text)`` maps foreign phoneme
  symbols (``v f z ʔ ɒ ʌ β ʐ pʰ``) to those archaic Hunminjeongeum codes so a
  non-Korean lyric can feed the same viseme pipeline.
* ``viseme_prompt_report(text, ...)`` -> structured ``hangul-viseme-prompt/1``

CLI::

    python3 hangul_visemes.py "멍든 모서리로 웃어 보네" --duration 3.81
"""
from __future__ import annotations

import argparse
import json
import math

__all__ = [
    "decompose_hangul", "syllables_to_visemes", "build_viseme_prompt_hint",
    "viseme_prompt_report", "split_syllable", "viseme_for_consonant",
    "visemes_for_vowel", "SCHEMA", "PROMPT_SCHEMA", "TOOL",
    "CHOSEONG", "JUNGSEONG", "JONGSEONG",
    "LIPS_CLOSED", "NARROW_SLIT", "SLIGHT_OPEN_TONGUE", "OPEN_BACK",
    "NEUTRAL_PASS", "WIDE_OPEN", "MID_OPEN", "ROUND_SMALL", "ROUND_PUCKER",
    "FLAT_WIDE", "SMILE_SLIT", "CONSONANT_VISEME", "VOWEL_VISEME",
    "VISEME_PHRASE", "BILABIAL_JAMO",
    "LOWER_LIP_TEETH", "LOWER_LIP_TEETH_PUFF", "ROUNDED_BILABIAL_GLIDE",
    "VOICED_TEETH_SLIT", "GLOTTAL_HOLD", "ROUND_LOW_OPEN",
    "ARCHAIC_VISEME", "PHONEME_TO_ARCHAIC", "BILABIAL_LABEL", "JAMO_LABEL",
    "phoneme_tokens", "normalize_syllable_timings", "classify_pace",
    "TIMING_SYLLABLE_TIMINGS", "TIMING_UNIFORM_ESTIMATE", "TIMING_UNIFORM_SHORT",
]

SCHEMA = "hangul-visemes/1"
PROMPT_SCHEMA = "hangul-viseme-prompt/1"
TOOL = "film-pipeline"

HANGUL_BASE = 0xAC00
HANGUL_LAST = 0xD7A3

CHOSEONG = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
JUNGSEONG = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")
JONGSEONG = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ",
             "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ",
             "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"]

# --- physical mouth-state viseme tags ------------------------------------
LIPS_CLOSED = "LIPS_CLOSED"
NARROW_SLIT = "NARROW_SLIT"
SLIGHT_OPEN_TONGUE = "SLIGHT_OPEN_TONGUE"
OPEN_BACK = "OPEN_BACK"
NEUTRAL_PASS = "NEUTRAL_PASS"
WIDE_OPEN = "WIDE_OPEN"
MID_OPEN = "MID_OPEN"
ROUND_SMALL = "ROUND_SMALL"
ROUND_PUCKER = "ROUND_PUCKER"
FLAT_WIDE = "FLAT_WIDE"
SMILE_SLIT = "SMILE_SLIT"
# archaic Hunminjeongeum (옛한글) phoneme visemes — multilingual lyrics
LOWER_LIP_TEETH = "LOWER_LIP_TEETH"
LOWER_LIP_TEETH_PUFF = "LOWER_LIP_TEETH_PUFF"
ROUNDED_BILABIAL_GLIDE = "ROUNDED_BILABIAL_GLIDE"
VOICED_TEETH_SLIT = "VOICED_TEETH_SLIT"
GLOTTAL_HOLD = "GLOTTAL_HOLD"
ROUND_LOW_OPEN = "ROUND_LOW_OPEN"

# timing modes reported on hangul-viseme-prompt/1
TIMING_SYLLABLE_TIMINGS = "syllable_timings"
TIMING_UNIFORM_ESTIMATE = "uniform_estimate"
TIMING_UNIFORM_SHORT = "uniform_short"
UNIFORM_FLAG_MIN_SYLLABLES = 4
MIN_REST_GAP_S = 0.05

BILABIAL_JAMO = ("ㅁ", "ㅂ", "ㅃ", "ㅍ")

# ASCII labels — the emitted prompt hint never contains Hangul glyphs.
# (raw Hangul / jamo in a visual prompt -> Veo renders floating gibberish)
BILABIAL_LABEL = {"ㅁ": "m", "ㅂ": "b", "ㅃ": "pp", "ㅍ": "p"}
JAMO_LABEL = {
    "ㅁ": "m", "ㅂ": "b", "ㅃ": "pp", "ㅍ": "p",
    "ㅸ": "v", "ᄫ": "v", "ㆄ": "f", "ᅗ": "f",
    "ㅱ": "w", "ᄝ": "w", "ㅿ": "z", "ᅀ": "z",
    "ㆆ": "glottal stop", "ᅙ": "glottal stop",
    "ㆍ": "aw", "ᆞ": "aw", "ㆎ": "ay", "ᆡ": "ay",
}

# archaic Hunminjeongeum letters: glyph -> (jamo_type, primary, secondary)
# compat jamo (U+31xx) and choseong/jungseong forms (U+11xx) both accepted.
ARCHAIC_VISEME: dict[str, tuple[str, str, str | None]] = {
    "ㅸ": ("consonant", LOWER_LIP_TEETH, None),              # U+3178
    "ᄫ": ("consonant", LOWER_LIP_TEETH, None),              # U+112B
    "ㆄ": ("consonant", LOWER_LIP_TEETH_PUFF, None),         # U+3184
    "ᅗ": ("consonant", LOWER_LIP_TEETH_PUFF, None),         # U+1157
    "ㅱ": ("consonant", ROUNDED_BILABIAL_GLIDE, None),       # U+3171
    "ᄝ": ("consonant", ROUNDED_BILABIAL_GLIDE, None),       # U+111D
    "ㅿ": ("consonant", VOICED_TEETH_SLIT, None),           # U+317F
    "ᅀ": ("consonant", VOICED_TEETH_SLIT, None),            # U+1140
    "ㆆ": ("consonant", GLOTTAL_HOLD, None),                # U+3186
    "ᅙ": ("consonant", GLOTTAL_HOLD, None),                # U+1159
    "ㆍ": ("vowel", ROUND_LOW_OPEN, None),                  # U+318D
    "ᆞ": ("vowel", ROUND_LOW_OPEN, None),                  # U+119E
    "ㆎ": ("vowel", ROUND_LOW_OPEN, SMILE_SLIT),            # U+318E
    "ᆡ": ("vowel", ROUND_LOW_OPEN, SMILE_SLIT),            # U+11A1
}

# foreign-language phoneme symbol -> archaic Hunminjeongeum jamo
PHONEME_TO_ARCHAIC: dict[str, str] = {
    "v": "ㅸ", "β": "ㅸ", "f": "ㆄ", "pʰ": "ㆄ",
    "z": "ㅿ", "ʐ": "ㅿ", "ʔ": "ㆆ",
    "ɒ": "ㆍ", "ʌ": "ㆍ",
}

# pace tags (explicit tempo + duration in the prompt hint)
PACE_RAPID_MAX_MS = 180
PACE_STEADY_MAX_MS = 420
PACE_LONG_MAX_MS = 750
PACE_BRIEF_REST_MAX_MS = 500

# Hunminjeongeum 오음 -> physical viseme
CONSONANT_VISEME: dict[str, str] = {
    # 순음 (bilabial) — press fully closed, release into the vowel
    "ㅁ": LIPS_CLOSED, "ㅂ": LIPS_CLOSED, "ㅃ": LIPS_CLOSED, "ㅍ": LIPS_CLOSED,
    # 치음 (dental / sibilant) — teeth close, narrow horizontal slit
    "ㅅ": NARROW_SLIT, "ㅆ": NARROW_SLIT, "ㅈ": NARROW_SLIT,
    "ㅉ": NARROW_SLIT, "ㅊ": NARROW_SLIT,
    # 설음 (alveolar) — lips slightly open, tongue behind upper teeth
    "ㄴ": SLIGHT_OPEN_TONGUE, "ㄷ": SLIGHT_OPEN_TONGUE,
    "ㄸ": SLIGHT_OPEN_TONGUE, "ㅌ": SLIGHT_OPEN_TONGUE,
    "ㄹ": SLIGHT_OPEN_TONGUE,
    # 아음 (velar) — jaw slightly lowered, open mouth
    "ㄱ": OPEN_BACK, "ㄲ": OPEN_BACK, "ㅋ": OPEN_BACK,
    # 후음 (glottal) — follows the vowel shape
    "ㅇ": NEUTRAL_PASS, "ㅎ": NEUTRAL_PASS,
}

# coda clusters -> standard representative coda sound
CODA_CLUSTER_REPRESENTATIVE: dict[str, str] = {
    "ㄳ": "ㄱ", "ㄵ": "ㄴ", "ㄶ": "ㄴ", "ㄺ": "ㄱ", "ㄻ": "ㅁ",
    "ㄼ": "ㄹ", "ㄽ": "ㄹ", "ㄾ": "ㄹ", "ㄿ": "ㅂ", "ㅀ": "ㄹ", "ㅄ": "ㅂ",
}

# vowel -> (primary viseme, brief diphthong transition viseme or None)
VOWEL_VISEME: dict[str, tuple[str, str | None]] = {
    "ㅏ": (WIDE_OPEN, None), "ㅑ": (WIDE_OPEN, None),
    "ㅘ": (WIDE_OPEN, None),
    "ㅓ": (MID_OPEN, None), "ㅕ": (MID_OPEN, None), "ㅝ": (MID_OPEN, None),
    "ㅗ": (ROUND_SMALL, None), "ㅛ": (ROUND_SMALL, None),
    "ㅜ": (ROUND_PUCKER, None), "ㅠ": (ROUND_PUCKER, None),
    "ㅡ": (FLAT_WIDE, None),
    "ㅣ": (SMILE_SLIT, None),
    # diphthongs: primary shape + brief transition
    "ㅐ": (WIDE_OPEN, SMILE_SLIT), "ㅒ": (WIDE_OPEN, SMILE_SLIT),
    "ㅔ": (MID_OPEN, SMILE_SLIT), "ㅖ": (MID_OPEN, SMILE_SLIT),
    "ㅚ": (ROUND_SMALL, SMILE_SLIT), "ㅟ": (ROUND_PUCKER, SMILE_SLIT),
    "ㅙ": (ROUND_SMALL, WIDE_OPEN), "ㅞ": (ROUND_PUCKER, MID_OPEN),
    "ㅢ": (FLAT_WIDE, SMILE_SLIT),
}

# compact English phrasing for prompt hints (short → low token weight)
VISEME_PHRASE: dict[str, str] = {
    LIPS_CLOSED: "lips press closed",
    NARROW_SLIT: "teeth slit",
    SLIGHT_OPEN_TONGUE: "lips ajar",
    OPEN_BACK: "jaw opens",
    NEUTRAL_PASS: "neutral",
    WIDE_OPEN: "wide open",
    MID_OPEN: "mid-open",
    ROUND_SMALL: "small O",
    ROUND_PUCKER: "puckered O",
    FLAT_WIDE: "flat lips",
    SMILE_SLIT: "narrow smile",
    # archaic Hunminjeongeum phoneme visemes
    LOWER_LIP_TEETH: "lower lip brushes upper teeth",
    LOWER_LIP_TEETH_PUFF: "lower lip on upper teeth with a soft breath puff",
    ROUNDED_BILABIAL_GLIDE: "lips softly close then round outward",
    VOICED_TEETH_SLIT: "teeth narrow in a voiced slit",
    GLOTTAL_HOLD: "brief crisp breath-hold, lips still",
    ROUND_LOW_OPEN: "rounded low open jaw between ah and oh",
}

# visemes whose phrase gets an ASCII phoneme label suffix: "lips press closed (m)"
_LABELLED_VISEMES = frozenset((
    LIPS_CLOSED, LOWER_LIP_TEETH, LOWER_LIP_TEETH_PUFF,
    ROUNDED_BILABIAL_GLIDE, VOICED_TEETH_SLIT, GLOTTAL_HOLD, ROUND_LOW_OPEN,
))

# punctuation / whitespace pause weights (in syllable units)
PUNCT_PAUSE_WEIGHT = {
    ",": 0.6, "，": 0.6, "、": 0.6, ";": 0.6, ":": 0.5,
    ".": 1.0, "!": 1.0, "?": 1.0, "…": 1.0, "~": 0.5, "-": 0.3,
}
DEFAULT_SYLLABLE_S = 0.28
DEFAULT_MAX_BEATS = 8
TARGET_BEAT_S = 1.0
MAX_PHRASES_PER_BEAT = 4
_LIMIT = ("rule-based Hangul articulation proxy (0 paid calls) — a human still "
          "checks the lip-sync timing against the vocal track")


# ---------------------------------------------------------------------
# decomposition
# ---------------------------------------------------------------------

def split_syllable(ch: str) -> dict | None:
    """Decompose one precomposed Hangul syllable -> jamo triple, else None."""
    if not ch:
        return None
    code = ord(ch)
    if code < HANGUL_BASE or code > HANGUL_LAST:
        return None
    offset = code - HANGUL_BASE
    cho = offset // (21 * 28)
    jung = (offset % (21 * 28)) // 28
    jong = offset % 28
    return {
        "choseong": CHOSEONG[cho],
        "jungseong": JUNGSEONG[jung],
        "jongseong": JONGSEONG[jong],
        "choseong_index": cho,
        "jungseong_index": jung,
        "jongseong_index": jong,
    }


def viseme_for_consonant(jamo: str) -> str | None:
    """Consonant jamo (onset or coda) -> physical viseme, cluster-aware."""
    if not jamo:
        return None
    if jamo in ARCHAIC_VISEME:
        return ARCHAIC_VISEME[jamo][1]
    rep = CODA_CLUSTER_REPRESENTATIVE.get(jamo, jamo)
    return CONSONANT_VISEME.get(rep)


def visemes_for_vowel(jamo: str) -> tuple[str, str | None] | None:
    """Vowel jamo -> (primary viseme, brief transition viseme or None)."""
    if jamo in ARCHAIC_VISEME:
        _kind, primary, secondary = ARCHAIC_VISEME[jamo]
        return primary, secondary
    return VOWEL_VISEME.get(jamo)


def _pause_kind(ch: str) -> tuple[str, float]:
    if ch == " ":
        return "space", 0.25
    if ch in PUNCT_PAUSE_WEIGHT:
        return "punctuation", PUNCT_PAUSE_WEIGHT[ch]
    if ch.isdigit() or ch.isalpha():
        return "other", 0.5
    return "other", 0.0


def decompose_hangul(text: str) -> list[dict]:
    """Decompose ``text`` into ordered syllable/jamo/pause records.

    Each precomposed Hangul syllable record carries ``choseong``,
    ``jungseong``, ``jongseong`` plus the mapped ``onset_viseme`` /
    ``vowel_viseme`` / ``vowel_secondary_viseme`` / ``coda_viseme`` and
    ``bilabial_closure`` (True when any ㅁ/ㅂ/ㅃ/ㅍ occurs as onset or coda).
    Non-Hangul characters become ``kind`` ``space`` / ``punctuation`` /
    ``other`` records with a ``pause_weight`` so timing can be distributed.
    """
    out: list[dict] = []
    for i, ch in enumerate(str(text or "")):
        sp = split_syllable(ch)
        if sp is not None:
            cho, jung, jong = sp["choseong"], sp["jungseong"], sp["jongseong"]
            onset_vis = CONSONANT_VISEME.get(cho, NEUTRAL_PASS)
            v_primary, v_secondary = VOWEL_VISEME[jung]
            if jong:
                coda_rep = CODA_CLUSTER_REPRESENTATIVE.get(jong, jong)
                coda_vis = CONSONANT_VISEME.get(coda_rep, NEUTRAL_PASS)
                coda_jamo = jong
            else:
                coda_rep = None
                coda_vis = None
                coda_jamo = None
            bilabial = bool(cho in BILABIAL_JAMO
                            or (coda_rep in BILABIAL_JAMO))
            out.append({
                "index": i,
                "char": ch,
                "kind": "syllable",
                "choseong": cho,
                "jungseong": jung,
                "jongseong": jong,
                "has_coda": bool(jong),
                "onset_jamo": cho,
                "onset_viseme": onset_vis,
                "vowel_jamo": jung,
                "vowel_viseme": v_primary,
                "vowel_secondary_viseme": v_secondary,
                "coda_jamo": coda_jamo,
                "coda_role_jamo": coda_rep,
                "coda_viseme": coda_vis,
                "coda_cluster": (jong if jong in CODA_CLUSTER_REPRESENTATIVE
                                 else None),
                "bilabial_closure": bilabial,
                "pause_weight": 0.0,
            })
            continue
        if ch in ARCHAIC_VISEME:
            jamo_type, primary, secondary = ARCHAIC_VISEME[ch]
            rec = {"index": i, "char": ch, "kind": "jamo",
                   "jamo_type": jamo_type, "jamo": ch,
                   "viseme": primary, "bilabial_closure": False,
                   "archaic": True, "pause_weight": 0.0}
            if secondary is not None:
                rec["secondary_viseme"] = secondary
            out.append(rec)
            continue
        if ch in CONSONANT_VISEME:
            out.append({"index": i, "char": ch, "kind": "jamo",
                        "jamo_type": "consonant", "jamo": ch,
                        "viseme": CONSONANT_VISEME[ch],
                        "bilabial_closure": ch in BILABIAL_JAMO,
                        "pause_weight": 0.0})
            continue
        if ch in VOWEL_VISEME:
            primary, secondary = VOWEL_VISEME[ch]
            out.append({"index": i, "char": ch, "kind": "jamo",
                        "jamo_type": "vowel", "jamo": ch,
                        "viseme": primary, "secondary_viseme": secondary,
                        "bilabial_closure": False, "pause_weight": 0.0})
            continue
        kind, weight = _pause_kind(ch)
        out.append({"index": i, "char": ch, "kind": kind,
                    "pause_weight": weight, "bilabial_closure": False})
    return out


# ---------------------------------------------------------------------
# viseme sequence
# ---------------------------------------------------------------------

def _syllable_states(rec: dict) -> list[dict]:
    """Raw ordered lip states of one syllable record (neutral onsets/codas
    are omitted because they follow the vowel shape)."""
    states: list[dict] = []
    base = {"syllable": rec["char"], "syllable_index": rec["index"]}
    # onset
    if rec["onset_viseme"] != NEUTRAL_PASS:
        states.append({**base, "role": "onset", "jamo": rec["onset_jamo"],
                       "source_jamo": rec["onset_jamo"],
                       "viseme": rec["onset_viseme"], "brief": False,
                       "bilabial_anchor":
                           rec["onset_viseme"] == LIPS_CLOSED})
    # vowel primary + brief diphthong transition
    states.append({**base, "role": "vowel", "jamo": rec["vowel_jamo"],
                   "source_jamo": rec["vowel_jamo"],
                   "viseme": rec["vowel_viseme"], "brief": False,
                   "bilabial_anchor": False})
    if rec.get("vowel_secondary_viseme"):
        states.append({**base, "role": "transition",
                       "jamo": rec["vowel_jamo"],
                       "source_jamo": rec["vowel_jamo"],
                       "viseme": rec["vowel_secondary_viseme"],
                       "brief": True, "bilabial_anchor": False})
    # coda
    if rec.get("coda_viseme") and rec["coda_viseme"] != NEUTRAL_PASS:
        states.append({**base, "role": "coda",
                       "jamo": rec["coda_role_jamo"],
                       "source_jamo": rec.get("coda_jamo"),
                       "viseme": rec["coda_viseme"],
                       "coda_cluster": rec.get("coda_cluster"),
                       "brief": False,
                       "bilabial_anchor":
                           rec["coda_viseme"] == LIPS_CLOSED})
    return states


def _raw_states(text: str) -> tuple[list[dict], list[dict]]:
    """(all raw states in order, source records)."""
    records = decompose_hangul(text)
    raw: list[dict] = []
    for rec in records:
        if rec["kind"] == "syllable":
            raw.extend(_syllable_states(rec))
        elif rec["kind"] == "jamo":
            if rec.get("jamo_type") == "vowel":
                raw.append({"role": "vowel", "jamo": rec["jamo"],
                            "source_jamo": rec["jamo"],
                            "viseme": rec["viseme"], "brief": False,
                            "bilabial_anchor": False, "syllable": rec["char"],
                            "syllable_index": rec["index"]})
                if rec.get("secondary_viseme"):
                    raw.append({"role": "transition", "jamo": rec["jamo"],
                                "source_jamo": rec["jamo"],
                                "viseme": rec["secondary_viseme"],
                                "brief": True, "bilabial_anchor": False,
                                "syllable": rec["char"],
                                "syllable_index": rec["index"]})
            elif rec["viseme"] != NEUTRAL_PASS:
                raw.append({"role": "onset", "jamo": rec["jamo"],
                            "source_jamo": rec["jamo"],
                            "viseme": rec["viseme"], "brief": False,
                            "bilabial_anchor":
                                rec["viseme"] == LIPS_CLOSED,
                            "syllable": rec["char"],
                            "syllable_index": rec["index"]})
    return raw, records


def _simplify_states(raw: list[dict]) -> list[dict]:
    """Merge consecutive identical visemes into simplified mouth states."""
    seq: list[dict] = []
    for st in raw:
        if seq and seq[-1]["viseme"] == st["viseme"]:
            cur = seq[-1]
            cur["count"] += 1
            cur["syllables"].append(st["syllable"])
            if st["jamo"] not in cur["jamo_sources"]:
                cur["jamo_sources"].append(st["jamo"])
            cur["bilabial_anchor"] = (cur["bilabial_anchor"]
                                      or st["bilabial_anchor"])
            cur["brief"] = cur["brief"] and st["brief"]
            continue
        seq.append({
            "viseme": st["viseme"],
            "jamo": st["jamo"],
            "role": st["role"],
            "syllables": [st["syllable"]],
            "jamo_sources": [st["jamo"]],
            "brief": bool(st["brief"]),
            "bilabial_anchor": bool(st["bilabial_anchor"]),
            "count": 1,
        })
    for i, st in enumerate(seq):
        st["order"] = i
    return seq


def syllables_to_visemes(text: str) -> dict:
    """Deduplicated/simplified mouth-state sequence for ``text``.

    Returns ``hangul-visemes/1``: ``syllables`` (full decomposition),
    ``visemes`` (consecutive identical visemes merged, every bilabial
    closure flagged with ``bilabial_anchor: true``) and
    ``bilabial_anchors`` (every ㅁ/ㅂ/ㅃ/ㅍ press, onset or coda, with its
    syllable and role).
    """
    raw, records = _raw_states(text)
    seq = _simplify_states(raw)
    anchors = []
    for st in raw:
        if st["bilabial_anchor"]:
            anchors.append({
                "viseme": st["viseme"], "jamo": st["jamo"],
                "role": st["role"], "syllable": st["syllable"],
                "syllable_index": st["syllable_index"],
                "coda_cluster": st.get("coda_cluster"),
            })
    n_syllables = sum(1 for r in records if r["kind"] == "syllable")
    return {
        "schema": SCHEMA,
        "tool": TOOL,
        "text": str(text or ""),
        "syllable_count": n_syllables,
        "syllables": records,
        "raw_state_count": len(raw),
        "visemes": seq,
        "bilabial_anchors": anchors,
        "bilabial_anchor_count": len(anchors),
        "bilabial_jamo": list(BILABIAL_JAMO),
        "limit": _LIMIT,
    }


# ---------------------------------------------------------------------
# prompt hint
# ---------------------------------------------------------------------

def _jamo_ascii_label(jamo) -> str:
    """ASCII phoneme label for a jamo (the prompt hint never carries Hangul)."""
    if not jamo:
        return ""
    if jamo in JAMO_LABEL:
        return JAMO_LABEL[jamo]
    s = str(jamo)
    return s if all(ord(c) < 128 for c in s) else ""


def _state_phrase(st: dict) -> str:
    base = VISEME_PHRASE.get(st["viseme"], st["viseme"].lower())
    if st["viseme"] in _LABELLED_VISEMES:
        label = _jamo_ascii_label(st.get("jamo"))
        if label:
            return f"{base} ({label})"
    return base


# ---------------------------------------------------------------------
# non-even syllable timing (강박·정박 금지) + pace tags + archaic phonemes
# ---------------------------------------------------------------------

def classify_pace(duration_ms, kind: str = "syllable") -> str:
    """Explicit tempo tag from a real window duration.

    Syllable: ``rapid`` (<180ms) / ``steady`` (<420ms) / ``long`` (<750ms) /
    ``held`` (>=750ms).  Rest: ``brief rest`` (<=500ms) / ``rest``.
    """
    ms = max(0.0, float(duration_ms or 0.0))
    if kind == "rest":
        return "brief rest" if ms <= PACE_BRIEF_REST_MAX_MS else "rest"
    if ms < PACE_RAPID_MAX_MS:
        return "rapid"
    if ms < PACE_STEADY_MAX_MS:
        return "steady"
    if ms < PACE_LONG_MAX_MS:
        return "long"
    return "held"


def normalize_syllable_timings(syllable_timings) -> list[dict]:
    """Normalize ``syllable_timings`` -> ``[{'text','start_s','end_s'}, ...]``.

    Accepts ``(syllable, start_s, end_s)`` tuples/lists or dicts with
    ``start_s``/``end_s`` (``text``/``syllable``/``char`` optional).  Times
    are **post-cut coordinates**.  Raises ValueError on a malformed entry.
    """
    out: list[dict] = []
    for i, item in enumerate(list(syllable_timings or [])):
        if isinstance(item, dict):
            s = item.get("start_s", item.get("start"))
            e = item.get("end_s", item.get("end"))
            txt = item.get("syllable", item.get("text", item.get("char")))
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            txt, s, e = item[0], item[1], item[2]
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            txt, s, e = None, item[0], item[1]
        else:
            raise ValueError(
                f"syllable_timings[{i}] must be (syllable, start_s, end_s) or a dict")
        try:
            s_f, e_f = float(s), float(e)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"syllable_timings[{i}] needs numeric start_s/end_s") from exc
        if not (math.isfinite(s_f) and math.isfinite(e_f)) or e_f <= s_f:
            raise ValueError(
                f"syllable_timings[{i}] must satisfy start_s < end_s "
                f"(got {s_f} -> {e_f})")
        out.append({"text": None if txt is None else str(txt),
                    "start_s": s_f, "end_s": e_f})
    return out


def phoneme_tokens(text: str) -> list[dict]:
    """Foreign-language phoneme symbols -> archaic Hunminjeongeum visemes.

    Maps ``v/β`` -> ㅸ (순경음 비읍, ``LOWER_LIP_TEETH``), ``f/pʰ`` -> ㆄ
    (순경음 피읖, ``LOWER_LIP_TEETH_PUFF``), ``w`` -> ㅱ (순경음 미음,
    ``ROUNDED_BILABIAL_GLIDE``), ``z/ʐ`` -> ㅿ (반치음,
    ``VOICED_TEETH_SLIT``), ``ʔ`` -> ㆆ (여린히읗, ``GLOTTAL_HOLD``),
    ``ɒ/ʌ`` -> ㆍ (아래아, ``ROUND_LOW_OPEN``).  Literal archaic glyphs in the
    input are also recognised.  Returns a list of token dicts
    ``{'symbol','jamo','jamo_type','viseme','secondary_viseme'}``.
    """
    out: list[dict] = []
    s = str(text or "")
    i = 0
    while i < len(s):
        ch = s[i]
        two = s[i:i + 2]
        jamo = None
        if two == "pʰ":
            jamo = PHONEME_TO_ARCHAIC["pʰ"]
            i += 2
        elif ch in PHONEME_TO_ARCHAIC:
            jamo = PHONEME_TO_ARCHAIC[ch]
            i += 1
        elif ch == "w":
            jamo = "ㅱ"
            i += 1
        elif ch in ARCHAIC_VISEME:
            jamo = ch
            i += 1
        else:
            i += 1
            continue
        jamo_type, primary, secondary = ARCHAIC_VISEME[jamo]
        out.append({"symbol": s[i - 1] if i >= 1 else ch, "jamo": jamo,
                    "jamo_type": jamo_type, "viseme": primary,
                    "secondary_viseme": secondary,
                    "phrase": VISEME_PHRASE.get(primary, primary.lower())})
    return out


def _dedup_phrase_states(states: list[dict]) -> list[dict]:
    out: list[dict] = []
    for st in states:
        if st["viseme"] == NEUTRAL_PASS:
            continue
        if out and out[-1]["viseme"] == st["viseme"]:
            # keep the bilabial jamo list for the closure phrase
            continue
        out.append(st)
    return out


def _beat_tokens(text: str) -> tuple[list[dict], list[dict]]:
    """Token list (syllables + pauses) with raw states and weights."""
    records = decompose_hangul(text)
    tokens: list[dict] = []
    all_anchors: list[dict] = []
    for rec in records:
        if rec["kind"] == "syllable":
            states = _syllable_states(rec)
            for st in states:
                if st["bilabial_anchor"]:
                    all_anchors.append(st)
            tokens.append({"kind": "syllable", "char": rec["char"],
                           "weight": 1.0, "states": states})
        elif rec["kind"] == "jamo":
            if rec.get("jamo_type") == "vowel":
                states = [{"viseme": rec["viseme"], "jamo": rec["jamo"],
                           "role": "vowel", "brief": False,
                           "bilabial_anchor": False, "syllable": rec["char"],
                           "syllable_index": rec["index"]}]
                if rec.get("secondary_viseme"):
                    states.append({"viseme": rec["secondary_viseme"],
                                   "jamo": rec["jamo"],
                                   "role": "transition", "brief": True,
                                   "bilabial_anchor": False,
                                   "syllable": rec["char"],
                                   "syllable_index": rec["index"]})
            else:
                states = [] if rec["viseme"] == NEUTRAL_PASS else [
                    {"viseme": rec["viseme"], "jamo": rec["jamo"],
                     "role": "onset", "brief": False,
                     "bilabial_anchor": rec["viseme"] == LIPS_CLOSED,
                     "syllable": rec["char"],
                     "syllable_index": rec["index"]}]
                for st in states:
                    if st["bilabial_anchor"]:
                        all_anchors.append(st)
            tokens.append({"kind": "syllable", "char": rec["char"],
                           "weight": 1.0, "states": states})
        else:
            w = float(rec.get("pause_weight") or 0.0)
            if w > 0:
                tokens.append({"kind": rec["kind"], "char": rec["char"],
                               "weight": w, "states": []})
    return tokens, all_anchors


def _group_tokens(tokens: list[dict], max_beats: int,
                  duration_s: float) -> list[list[dict]]:
    """Split tokens into at most ``max_beats`` weight-balanced beats.

    The number of beats aims for roughly ``TARGET_BEAT_S`` seconds each and
    never splits so a beat starts with a pause token.
    """
    if not tokens:
        return []
    total_w = sum(t["weight"] for t in tokens)
    n_content = sum(1 for t in tokens if t["states"])
    by_time = max(1, int(math.ceil(duration_s / TARGET_BEAT_S)))
    target = min(max_beats, max(1, by_time), max(1, n_content), len(tokens))
    groups: list[list[dict]] = []
    cur: list[dict] = []
    cur_w = 0.0
    rem_w = total_w
    for i, tok in enumerate(tokens):
        cur.append(tok)
        cur_w += tok["weight"]
        rem_w -= tok["weight"]
        groups_left = target - len(groups)
        tokens_left = len(tokens) - (i + 1)
        if groups_left <= 1 or tokens_left < groups_left or cur_w <= 0:
            continue
        fair_remaining = rem_w / float(groups_left - 1) if rem_w > 0 else 0.0
        next_is_pause = (not tokens[i + 1]["states"]) if i + 1 < len(tokens) else False
        if cur_w >= fair_remaining * 0.9 and not next_is_pause:
            groups.append(cur)
            cur = []
            cur_w = 0.0
    if cur:
        groups.append(cur)
    if len(groups) > max_beats:
        head = groups[: max_beats - 1]
        tail = [t for g in groups[max_beats - 1:] for t in g]
        head.append(tail)
        groups = head
    return groups


def _group_phrases(states: list[dict]) -> list[str]:
    """Ordered deduplicated English viseme phrases for one syllable's states."""
    grouped: list[str] = []
    seen_last = None
    for st in states:
        if st["viseme"] == NEUTRAL_PASS:
            continue
        if st["viseme"] == seen_last:
            continue
        grouped.append(_state_phrase(st))
        seen_last = st["viseme"]
    return grouped


def _plan_prompt_beats(text: str, start_s: float = 0.0,
                       duration_s: float | None = None,
                       max_beats: int = DEFAULT_MAX_BEATS,
                       syllable_timings=None) -> dict:
    text = str(text or "")
    start_s = float(start_s)
    max_beats = max(1, int(max_beats))
    tokens, anchors = _beat_tokens(text)
    total_weight = sum(t["weight"] for t in tokens)
    estimated = duration_s is None
    syllable_tokens = [t for t in tokens if t["kind"] == "syllable"]

    # ------------------------------------------------------------------
    # non-even syllable timing path (real post-cut windows + rest gaps)
    # ------------------------------------------------------------------
    if syllable_timings is not None:
        timings = normalize_syllable_timings(syllable_timings)
        if not syllable_tokens:
            raise ValueError(
                "syllable_timings were given but the text has no Hangul syllables")
        if len(timings) != len(syllable_tokens):
            raise ValueError(
                f"syllable_timings has {len(timings)} entries but the text has "
                f"{len(syllable_tokens)} syllables")
        for tok, tm in zip(syllable_tokens, timings):
            tok["start_s"] = tm["start_s"]
            tok["end_s"] = tm["end_s"]
        first_start = timings[0]["start_s"]
        last_end = timings[-1]["end_s"]
        timeline_start = start_s
        if duration_s is None:
            timeline_end = last_end
        else:
            duration_s = max(0.0, float(duration_s))
            timeline_end = max(duration_s, last_end)
        beats: list[dict] = []

        def add_rest(rs: float, re: float, prev_end: float | None = None) -> None:
            ms_i = int(round(max(0.0, (re - rs) * 1000.0)))
            pace = classify_pace(ms_i, kind="rest")
            beats.append({
                "index": len(beats), "kind": "rest",
                "start_s": round(rs, 3), "end_s": round(re, 3),
                "duration_ms": ms_i, "pace": pace,
                "syllables": "", "visemes": ["lips softly closed/resting"],
                "phrase": "lips softly closed/resting",
                "prompt": f"{pace} ({ms_i}ms, lips softly closed)",
            })

        if first_start - timeline_start > MIN_REST_GAP_S:
            add_rest(timeline_start, first_start)
        for si, tok in enumerate(syllable_tokens):
            s = timings[si]["start_s"]
            e = timings[si]["end_s"]
            if si > 0:
                prev_end = timings[si - 1]["end_s"]
                if s - prev_end > MIN_REST_GAP_S:
                    add_rest(prev_end, s)
            ms = max(0.0, (e - s) * 1000.0)
            ms_i = int(round(ms))
            pace = classify_pace(ms_i, kind="syllable")
            grouped = _group_phrases(tok.get("states") or [])
            if len(grouped) > MAX_PHRASES_PER_BEAT:
                chosen = [i for i, ph in enumerate(grouped)
                          if ph.startswith("lips press closed")]
                for i in range(len(grouped)):
                    if len(chosen) >= MAX_PHRASES_PER_BEAT:
                        break
                    if i not in chosen:
                        chosen.append(i)
                chosen = sorted(chosen[:MAX_PHRASES_PER_BEAT])
                grouped = [grouped[i] for i in chosen]
            phrase = " then ".join(grouped) if grouped else "lips stay softly parted"
            beats.append({
                "index": len(beats), "kind": "syllable",
                "start_s": round(s, 3), "end_s": round(e, 3),
                "duration_ms": ms_i, "pace": pace,
                "syllables": tok["char"], "syllable": tok["char"],
                "visemes": grouped, "phrase": phrase,
                "prompt": f"{phrase} — {pace} ({ms_i}ms)",
            })
        if timeline_end - last_end > MIN_REST_GAP_S:
            add_rest(last_end, timeline_end)
        return {
            "text": text, "start_s": start_s,
            "duration_s": round(timeline_end, 3),
            "duration_estimated": False, "max_beats": max_beats,
            "beats": beats, "anchors": anchors, "total_weight": total_weight,
            "timing_mode": TIMING_SYLLABLE_TIMINGS,
            "timing_mode_uniform": False,
        }

    # ------------------------------------------------------------------
    # uniform (legacy) path — divides the duration evenly by weight
    # ------------------------------------------------------------------
    if duration_s is None:
        duration_s = total_weight * DEFAULT_SYLLABLE_S if total_weight > 0 else 0.0
    duration_s = max(0.0, float(duration_s))
    n_syllables = len(syllable_tokens)
    if n_syllables >= UNIFORM_FLAG_MIN_SYLLABLES:
        timing_mode = TIMING_UNIFORM_ESTIMATE
    else:
        timing_mode = TIMING_UNIFORM_SHORT
    if total_weight <= 0 or not tokens or not any(t["states"] for t in tokens):
        return {
            "text": text, "start_s": start_s, "duration_s": round(duration_s, 3),
            "duration_estimated": estimated, "max_beats": max_beats,
            "beats": [], "anchors": anchors, "total_weight": total_weight,
            "timing_mode": timing_mode,
            "timing_mode_uniform": timing_mode == TIMING_UNIFORM_ESTIMATE,
        }
    # cumulative timing per token
    t = start_s
    for tok in tokens:
        tok["start_s"] = t
        t += duration_s * (tok["weight"] / total_weight)
        tok["end_s"] = t
    groups = _group_tokens(tokens, max_beats, duration_s)
    beats = []
    for gi, group in enumerate(groups):
        states = [st for tok in group for st in tok["states"]]
        grouped = _group_phrases(states)
        # keep each beat compact: every bilabial closure first, then the
        # remaining shapes in original order up to MAX_PHRASES_PER_BEAT
        if len(grouped) > MAX_PHRASES_PER_BEAT:
            chosen = [i for i, ph in enumerate(grouped)
                      if ph.startswith("lips press closed")]
            for i in range(len(grouped)):
                if len(chosen) >= MAX_PHRASES_PER_BEAT:
                    break
                if i not in chosen:
                    chosen.append(i)
            chosen = sorted(chosen[:MAX_PHRASES_PER_BEAT])
            grouped = [grouped[i] for i in chosen]
        phrases = [g for g in grouped]
        syllables = "".join(tok["char"] for tok in group
                            if tok["kind"] == "syllable")
        gs = round(group[0]["start_s"], 3)
        ge = round(group[-1]["end_s"], 3)
        ms_i = int(round(max(0.0, (ge - gs) * 1000.0)))
        beats.append({
            "index": gi,
            "kind": "syllable",
            "start_s": gs,
            "end_s": ge,
            "duration_ms": ms_i,
            "pace": classify_pace(ms_i, kind="syllable"),
            "syllables": syllables,
            "visemes": phrases,
            "phrase": " then ".join(phrases) if phrases
            else "lips stay softly parted",
        })
    return {
        "text": text, "start_s": start_s, "duration_s": round(duration_s, 3),
        "duration_estimated": estimated, "max_beats": max_beats,
        "beats": beats, "anchors": anchors, "total_weight": total_weight,
        "timing_mode": timing_mode,
        "timing_mode_uniform": timing_mode == TIMING_UNIFORM_ESTIMATE,
    }


def _anchor_rule(plan: dict) -> str:
    anchor_jamo = []
    for st in plan.get("anchors") or []:
        if st["jamo"] not in anchor_jamo:
            anchor_jamo.append(st["jamo"])
    if not anchor_jamo:
        return ""
    labels = []
    for j in anchor_jamo:
        lab = BILABIAL_LABEL.get(j, "m")
        if lab not in labels:
            labels.append(lab)
    return (" Close the lips fully on every bilabial " + "/".join(labels)
            + " and release into the vowel.")


def _hint_from_plan(plan: dict) -> str:
    beats = plan["beats"]
    if not beats:
        return ""
    parts = []
    timing = plan.get("timing_mode") == TIMING_SYLLABLE_TIMINGS
    for b in beats:
        if timing:
            parts.append(f"{b['start_s']:.2f}–{b['end_s']:.2f}s: {b['prompt']}")
        else:
            parts.append(f"{b['start_s']:.2f}–{b['end_s']:.2f}s: {b['phrase']}")
    head = "Lip-sync mouth shapes — " + "; ".join(parts) + "."
    head += _anchor_rule(plan)
    if timing:
        head += (" Follow these exact syllable windows; rest gaps stay softly "
                 "closed.")
    else:
        head += " Keep the lips moving on every syllable from the first frame."
    return head


def build_viseme_prompt_hint(text: str, start_s: float = 0.0,
                             duration_s: float | None = None,
                             max_beats: int = DEFAULT_MAX_BEATS,
                             syllable_timings=None) -> str:
    """Concise positive-phrasing English lip-shape line for Veo/Flow/Kling.

    Example: ``Lip-sync mouth shapes — 0.00–0.62s: lips press closed (m)
    then mid-open; ... Close the lips fully on every bilabial m/b and
    release into the vowel.``  The hint is 100% ASCII English mouth-shape
    descriptions (no Hangul/jamo glyphs ever reach the visual prompt).

    With ``syllable_timings`` (post-cut ``(syllable, start_s, end_s)`` per
    syllable) each window keeps its real span and every window carries a
    pace + duration tag (``rapid (130ms)`` / ``steady (320ms)`` / ``long
    (640ms)`` / ``held (950ms)`` / ``brief rest (200ms, lips softly
    closed)``).  Returns ``""`` when no Hangul is present.
    """
    plan = _plan_prompt_beats(text, start_s=start_s, duration_s=duration_s,
                              max_beats=max_beats,
                              syllable_timings=syllable_timings)
    return _hint_from_plan(plan)


def viseme_prompt_report(text: str, start_s: float = 0.0,
                         duration_s: float | None = None,
                         max_beats: int = DEFAULT_MAX_BEATS,
                         include_syllables: bool = False,
                         syllable_timings=None) -> dict:
    """Structured ``hangul-viseme-prompt/1`` report (beats + prompt line)."""
    plan = _plan_prompt_beats(text, start_s=start_s, duration_s=duration_s,
                              max_beats=max_beats,
                              syllable_timings=syllable_timings)
    hint = _hint_from_plan(plan)
    vis = syllables_to_visemes(text)
    out = {
        "schema": PROMPT_SCHEMA,
        "tool": TOOL,
        "paid_calls": 0,
        "text": plan["text"],
        "start_s": plan["start_s"],
        "duration_s": plan["duration_s"],
        "duration_estimated": plan["duration_estimated"],
        "max_beats": plan["max_beats"],
        "beats": plan["beats"],
        "bilabial_anchors": vis["bilabial_anchors"],
        "bilabial_anchor_count": vis["bilabial_anchor_count"],
        "visemes": vis["visemes"],
        "syllable_count": vis["syllable_count"],
        "prompt_hint": hint,
        "prompt_words": len(hint.split()) if hint else 0,
        "timing_mode": plan.get("timing_mode"),
        "timing_mode_uniform": bool(plan.get("timing_mode_uniform")),
        "limit": _LIMIT,
    }
    if plan.get("timing_mode_uniform"):
        out["timing_note"] = (
            "uniform_estimate — the duration was divided evenly by syllable "
            "weight; pass syllable_timings (post-cut start_s/end_s per "
            "syllable) so held vowels and fast pickups keep their real spans "
            "and rest gaps stay closed")
    if include_syllables:
        out["syllables"] = vis["syllables"]
    return out


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hangul syllable -> physical lip/jaw viseme prompt hint")
    parser.add_argument("text", help="Korean lyric / line")
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--duration", type=float, default=None)
    parser.add_argument("--max-beats", type=int, default=DEFAULT_MAX_BEATS)
    parser.add_argument("--timings", default=None,
                        help="JSON list of (syllable, start_s, end_s) post-cut timings")
    parser.add_argument("--decompose", action="store_true",
                        help="include the full syllable decomposition")
    parser.add_argument("--prompt-only", action="store_true",
                        help="print only the prompt hint line")
    args = parser.parse_args(argv)
    timings = None
    if args.timings:
        try:
            timings = json.loads(args.timings)
        except ValueError as exc:
            parser.error(f"--timings must be JSON: {exc}")
    if args.prompt_only:
        print(build_viseme_prompt_hint(args.text, start_s=args.start,
                                       duration_s=args.duration,
                                       max_beats=args.max_beats,
                                       syllable_timings=timings))
        return 0
    rep = viseme_prompt_report(args.text, start_s=args.start,
                               duration_s=args.duration,
                               max_beats=args.max_beats,
                               include_syllables=args.decompose,
                               syllable_timings=timings)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
