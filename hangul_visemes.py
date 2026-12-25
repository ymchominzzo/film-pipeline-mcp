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
  max_beats=8)`` -> concise positive-phrasing English prompt line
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

BILABIAL_JAMO = ("ㅁ", "ㅂ", "ㅃ", "ㅍ")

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
}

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
    rep = CODA_CLUSTER_REPRESENTATIVE.get(jamo, jamo)
    return CONSONANT_VISEME.get(rep)


def visemes_for_vowel(jamo: str) -> tuple[str, str | None] | None:
    """Vowel jamo -> (primary viseme, brief transition viseme or None)."""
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

def _state_phrase(st: dict) -> str:
    base = VISEME_PHRASE.get(st["viseme"], st["viseme"].lower())
    if st["viseme"] == LIPS_CLOSED:
        return f"{base} ({st['jamo']})"
    return base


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


def _plan_prompt_beats(text: str, start_s: float = 0.0,
                       duration_s: float | None = None,
                       max_beats: int = DEFAULT_MAX_BEATS) -> dict:
    text = str(text or "")
    start_s = float(start_s)
    max_beats = max(1, int(max_beats))
    tokens, anchors = _beat_tokens(text)
    total_weight = sum(t["weight"] for t in tokens)
    estimated = duration_s is None
    if duration_s is None:
        duration_s = total_weight * DEFAULT_SYLLABLE_S if total_weight > 0 else 0.0
    duration_s = max(0.0, float(duration_s))
    if total_weight <= 0 or not tokens or not any(t["states"] for t in tokens):
        return {
            "text": text, "start_s": start_s, "duration_s": round(duration_s, 3),
            "duration_estimated": estimated, "max_beats": max_beats,
            "beats": [], "anchors": anchors, "total_weight": total_weight,
        }
    # cumulative timing per token
    t = start_s
    for tok in tokens:
        tok["start_s"] = t
        t += duration_s * (tok["weight"] / total_weight)
        tok["end_s"] = t
    groups = _group_tokens(tokens, max_beats, duration_s)
    beats: list[dict] = []
    for gi, group in enumerate(groups):
        states = [st for tok in group for st in tok["states"]]
        grouped: list[tuple[str, bool, str]] = []  # (phrase, anchor, viseme)
        seen_last = None
        for st in states:
            if st["viseme"] == NEUTRAL_PASS:
                continue
            if st["viseme"] == seen_last:
                continue
            grouped.append((_state_phrase(st),
                            st["viseme"] == LIPS_CLOSED, st["viseme"]))
            seen_last = st["viseme"]
        # keep each beat compact: every bilabial closure first, then the
        # remaining shapes in original order up to MAX_PHRASES_PER_BEAT
        if len(grouped) > MAX_PHRASES_PER_BEAT:
            chosen = [i for i, g in enumerate(grouped) if g[1]]
            for i in range(len(grouped)):
                if len(chosen) >= MAX_PHRASES_PER_BEAT:
                    break
                if i not in chosen:
                    chosen.append(i)
            chosen = sorted(chosen[:MAX_PHRASES_PER_BEAT])
            grouped = [grouped[i] for i in chosen]
        phrases = [g[0] for g in grouped]
        syllables = "".join(tok["char"] for tok in group
                            if tok["kind"] == "syllable")
        beats.append({
            "index": gi,
            "start_s": round(group[0]["start_s"], 3),
            "end_s": round(group[-1]["end_s"], 3),
            "syllables": syllables,
            "visemes": phrases,
            "phrase": " then ".join(phrases) if phrases
            else "lips stay softly parted",
        })
    return {
        "text": text, "start_s": start_s, "duration_s": round(duration_s, 3),
        "duration_estimated": estimated, "max_beats": max_beats,
        "beats": beats, "anchors": anchors, "total_weight": total_weight,
    }


def build_viseme_prompt_hint(text: str, start_s: float = 0.0,
                             duration_s: float | None = None,
                             max_beats: int = DEFAULT_MAX_BEATS) -> str:
    """Concise positive-phrasing English lip-shape line for Veo/Flow/Kling.

    Example: ``Lip-sync mouth shapes — 0.00–0.62s: lips press closed (ㅁ) then
    relaxed mid-open; ... Close the lips fully on every ㅁ/ㅂ/ㅃ/ㅍ and
    release into the vowel.``  Returns ``""`` when no Hangul is present.
    """
    plan = _plan_prompt_beats(text, start_s=start_s, duration_s=duration_s,
                              max_beats=max_beats)
    beats = plan["beats"]
    if not beats:
        return ""
    parts = []
    for b in beats:
        parts.append(f"{b['start_s']:.2f}–{b['end_s']:.2f}s: {b['phrase']}")
    head = "Lip-sync mouth shapes — " + "; ".join(parts) + "."
    anchor_jamo = []
    for st in plan["anchors"]:
        if st["jamo"] not in anchor_jamo:
            anchor_jamo.append(st["jamo"])
    if anchor_jamo:
        head += (" Close the lips fully on every "
                 + "/".join(anchor_jamo)
                 + " and release into the vowel.")
    head += " Keep the lips moving on every syllable from the first frame."
    return head


def viseme_prompt_report(text: str, start_s: float = 0.0,
                         duration_s: float | None = None,
                         max_beats: int = DEFAULT_MAX_BEATS,
                         include_syllables: bool = False) -> dict:
    """Structured ``hangul-viseme-prompt/1`` report (beats + prompt line)."""
    plan = _plan_prompt_beats(text, start_s=start_s, duration_s=duration_s,
                              max_beats=max_beats)
    hint = build_viseme_prompt_hint(text, start_s=start_s,
                                    duration_s=duration_s, max_beats=max_beats)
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
        "limit": _LIMIT,
    }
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
    parser.add_argument("--decompose", action="store_true",
                        help="include the full syllable decomposition")
    parser.add_argument("--prompt-only", action="store_true",
                        help="print only the prompt hint line")
    args = parser.parse_args(argv)
    if args.prompt_only:
        print(build_viseme_prompt_hint(args.text, start_s=args.start,
                                       duration_s=args.duration,
                                       max_beats=args.max_beats))
        return 0
    rep = viseme_prompt_report(args.text, start_s=args.start,
                               duration_s=args.duration,
                               max_beats=args.max_beats,
                               include_syllables=args.decompose)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
