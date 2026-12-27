#!/usr/bin/env python3
"""#0.4 ACTION_PHYSICS — combat / melee choreography physics gate (0 paid calls).

Pure stdlib.  Built from the user's observations on the pre-update ``muse-video``
clip ``slK3QsqbZG6q`` (#79117~#79170):

* "위치전환없이 체중싣기없이 바로 제자리에서 딱 때림 완전 마네킹같음"
* "체술 목적에 맞는 체중이동이 없고, 반작용이 약함"
* "간격이가까워졌을때를 구분하긴하는데 연속동작을 고려없이 그대로 입력->출력함"
* "한번변한동작에서 다음동작으로이어지는 빈칸이 없우니 가까우면 무조건 꿀밤만때림"
* "장무기면 거리를 벌리려할테고 공간이없으면 상체만틀던 피하려고 상체를 눕히던 돌리던 해야맞지"
* "스텝을바꾸거나"

``action_physics_check(cuts, strict=False, options=None)`` returns
``action-physics/1``: ``passed``, ``verdict``, ``strict``, ``errors``,
``warnings``, ``issues`` (each ``cut_id`` / ``rule`` / ``severity`` /
``detail`` / ``fix``), ``counts``, ``checks`` and ``metrics`` (per-cut
dimension table).

Five physical choreography dimensions per combat / action cut:

1. ``weight_transfer``   -> ``action_missing_weight_transfer``
   center-of-gravity / stance shift aligned with the strike or movement intent
2. ``recoil_reaction``   -> ``action_missing_recoil_reaction``
   follow-through / impact recoil / counter-force
3. ``transition_gap``    -> ``action_missing_transition_gap``
   anticipation + recovery/reset gap (default >= 0.2 s total) between
   consecutive actions — no abrupt ``if close -> swing`` trigger
4. ``weapon_space_fit``  -> ``action_weapon_space_mismatch``
   ``weapon_reach`` (unarmed | short | long) x ``available_space``
   (open | tight | confined): long + open needs spacing recovery (retreat /
   lateral / keep-distance); long + tight/confined needs upper-body
   evade/twist/lean/pivot or short-grip / butt-strike adaptation
5. ``footwork_pivot``    -> ``action_missing_footwork_pivot``
   step change / footwork / pivot declaration

plus ``action_physics_undeclared`` (combat cues but no ``action_physics``
block — warning; error under ``strict=True``), ``action_physics_invalid``
(unknown ``weapon_reach`` / ``available_space`` value or bad block type) and
``action_hand_contact_needs_end_frame`` (a declared ``hand_contact`` cut or a
hand grab / door handle / interlocked-hands cue without BOTH ``start_frame``
and ``end_frame`` stills, or ``split_cut: true`` — text-only handedness lock
fails when the wrist rotates; warning).

Opt-in (non-breaking): a cut without an ``action_physics`` block is skipped,
except that combat/melee cues emit a warning ``action_physics_undeclared``;
with ``strict=True`` those cuts are fail-closed errors and the five
dimensions are also read from the cut's prompt/text cues.  A cut that
declares an ``action_physics`` block opts in and its five dimensions are
errors (``options`` severity / overrides can soften one rule).

Declaration example::

    "action_physics": {
        "weapon_reach": "long",            # unarmed | short | long
        "available_space": "confined",     # open | tight | confined
        "weight_transfer": "hips drive forward, weight onto the front foot",
        "recoil_reaction": "blade rebounds, shoulders snap back",
        "transition_gap": {"anticipation_s": 0.3, "recovery_s": 0.4},
        "weapon_space_fit": {"pivot": true, "twist": true, "lean": true,
                             "short_grip": true},
        "footwork_pivot": "short shuffle step, pivot on the rear foot"
    }

CLI::

    python3 action_physics.py plan.json [--strict] [--override RULE=REASON]
    python3 clip_gate.py action-physics plan.json [--strict]
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA = "action-physics/1"
TOOL = "film-pipeline"
CHECK_NAME = "action_physics"

DIMENSIONS = ("weight_transfer", "recoil_reaction", "transition_gap",
              "weapon_space_fit", "footwork_pivot")

DIMENSION_RULES = {
    "weight_transfer": "action_missing_weight_transfer",
    "recoil_reaction": "action_missing_recoil_reaction",
    "transition_gap": "action_missing_transition_gap",
    "weapon_space_fit": "action_weapon_space_mismatch",
    "footwork_pivot": "action_missing_footwork_pivot",
}

DEFAULT_MIN_GAP_S = 0.2

RULES: dict[str, dict] = {
    "action_missing_weight_transfer": {
        "dimension": "weight_transfer", "default_severity": "error",
        "summary": "no center-of-gravity / stance shift (체중싣기 없이 제자리 타격 = 마네킹)",
    },
    "action_missing_recoil_reaction": {
        "dimension": "recoil_reaction", "default_severity": "error",
        "summary": "no follow-through / impact recoil / counter-force (반작용이 약함)",
    },
    "action_missing_transition_gap": {
        "dimension": "transition_gap", "default_severity": "error",
        "summary": "no anticipation + recovery/reset gap between consecutive actions (연속 동작 사이 빈칸)",
    },
    "action_weapon_space_mismatch": {
        "dimension": "weapon_space_fit", "default_severity": "error",
        "summary": "weapon_reach x available_space mismatch (long+open spacing / long+tight|confined upper-body adaptation)",
    },
    "action_missing_footwork_pivot": {
        "dimension": "footwork_pivot", "default_severity": "error",
        "summary": "no step change / footwork / pivot (스텝을 바꾸거나)",
    },
    "action_physics_undeclared": {
        "dimension": None, "default_severity": "warning",
        "summary": "combat/action cues on a cut without an action_physics declaration (opt-in reminder)",
    },
    "action_physics_invalid": {
        "dimension": None, "default_severity": "error",
        "summary": "unknown weapon_reach / available_space value or bad action_physics block type",
    },
    "action_hand_contact_needs_end_frame": {
        "dimension": None, "default_severity": "warning",
        "summary": "hand-contact cut (grab / door handle / interlocked hands) needs BOTH start_frame and end_frame stills, or split_cut: true — text-only handedness lock fails when the wrist rotates",
    },
    "action_mechanism_state_unlocked": {
        "dimension": None, "default_severity": "warning",
        "summary": "mechanical interaction (hinge / slide / latch / sheath / pour / zip / button ...) without mechanism_type + single-direction (monotone) state lock, or an unforced reverse transition (open -> closed -> open) without opposing force",
    },
}

_STATE_RANK = {"pass": 0, "skipped": 0, "override": 1, "warning": 2, "error": 3}

_LIMIT = (
    "action physics gate (0 paid calls, pure stdlib) — checks the declared "
    "choreography contract / prompt cues of each combat or action cut "
    "(weight transfer, recoil reaction, transition gap, weapon reach x space "
    "fit, footwork/pivot). Whether the video model actually obeys the "
    "physics is human review; this gate never calls a generator."
)


# ---------------------------------------------------------------------
# text / cue helpers
# ---------------------------------------------------------------------

_CUT_TEXT_KEYS = (
    "prompt", "prompt_text", "text", "motion_intent", "motion", "action",
    "camera", "camera_intent", "description", "action_description",
    "choreography", "beat_summary", "beat", "story", "summary",
)


def _collect_strings(value, out: list[str], depth: int = 0) -> None:
    if depth > 4:
        return
    if isinstance(value, str):
        if value.strip():
            out.append(value.strip())
    elif isinstance(value, dict):
        for vv in value.values():
            _collect_strings(vv, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for vv in value:
            _collect_strings(vv, out, depth + 1)


def _cut_text(cut: dict) -> str:
    parts: list[str] = []
    for key in _CUT_TEXT_KEYS:
        if key in cut:
            _collect_strings(cut.get(key), parts)
    return "\n".join(parts)


def _ap_text(ap: dict | None) -> str:
    if not isinstance(ap, dict) or not ap:
        return ""
    parts: list[str] = []
    for k, v in ap.items():
        if str(k).strip().lower() in ("enabled",):
            continue
        _collect_strings(v, parts)
    return "\n".join(parts)


def _action_text(cut: dict, ap: dict | None) -> str:
    parts = [_cut_text(cut)]
    ap_txt = _ap_text(ap)
    if ap_txt:
        parts.append(ap_txt)
    return "\n".join(p for p in parts if p)


def _compile_terms(terms) -> re.Pattern:
    parts = []
    for t in sorted(set(terms), key=len, reverse=True):
        esc = re.escape(t)
        if re.search(r"[A-Za-z]", t):
            esc = esc.replace(r"\ ", r"\s+")
            esc = r"(?<![A-Za-z])" + esc + r"(?![A-Za-z])"
        parts.append(esc)
    return re.compile("|".join(parts), re.IGNORECASE)


_CLAUSE_BREAK_RE = re.compile(r"[.,;!?\n·—–:()\[\]]")
_NEG_BEFORE_RE = re.compile(
    r"(?:\b(?:no|not|without|never|none|zero|nor|neither)\b|"
    r"\b(?:does\s+not|doesn't|did\s+not|didn't|do\s+not|don't|is\s+not|isn't|aren't|wasn't|weren't)\b|"
    r"없이|없는|없음|않|제자리|마네킹|정지|멈춘|밋밋)",
    re.IGNORECASE,
)
_KO_NEG_AFTER_RE = re.compile(r"없|않")


def _positive_cue_hits(text: str, patterns) -> list[str]:
    """Return cue matches that are not negated in the same clause."""
    if not text:
        return []
    hits: list[str] = []
    seen: set[str] = set()
    for rx in patterns:
        for m in rx.finditer(text):
            start, end = m.start(), m.end()
            before = text[max(0, start - 32):start]
            before = _CLAUSE_BREAK_RE.split(before)[-1]
            after = text[end:min(len(text), end + 12)]
            after = _CLAUSE_BREAK_RE.split(after)[0]
            if _NEG_BEFORE_RE.search(before) or _KO_NEG_AFTER_RE.search(after):
                continue
            hit = re.sub(r"\s+", " ", m.group(0)).strip()
            key = hit.lower()
            if key and key not in seen:
                seen.add(key)
                hits.append(hit)
    return hits


# --- weight transfer cues ------------------------------------------------

_WEIGHT_CUE_RES = (
    _compile_terms((
        "weight shift", "weight shifts", "shifts weight", "shift weight",
        "shifting weight", "shifts her weight", "shifts his weight",
        "shifts their weight", "shifts the weight", "weight transfer",
        "weight transfers", "transfers weight", "transfer weight",
        "transferring weight", "weight moves", "weight drops", "weight drives",
        "weight loads", "loads the weight", "weight onto", "weight into",
        "weight on the front foot", "weight on the back foot",
        "weight on the rear foot", "throws her weight", "throws his weight",
        "throw weight", "lunges", "lunge", "lunging", "steps into",
        "step into", "steps in", "stepping in", "steps forward into",
        "drives from the back foot", "drives from the rear foot",
        "drive from the rear foot", "hips rotate", "hip rotation", "hip drive",
        "hips drive", "rotates the torso", "torso rotates",
        "twists her hips", "twists his hips", "stance widens", "stance shift",
        "shifts stance", "shifts her stance", "shifts his stance",
        "center of gravity", "center of mass", "centre of gravity",
        "leans into", "drops her weight", "drops his weight",
        "ground reaction", "drives forward", "drives her forward",
        "drives him forward", "drives his body weight", "drives her body weight",
    )),
    _compile_terms((
        "체중", "무게중심", "무게 중심", "중심 이동", "중심이동", "몸을 실어",
        "몸으로 실어", "런지", "허리를 틀", "골반을", "상체를 기울여",
    )),
)

_WEIGHT_KEYS = ("weight_transfer", "weight_shift", "weight_loading",
                "body_weight", "stance_shift", "center_of_gravity",
                "centre_of_gravity")

# --- recoil reaction cues -------------------------------------------------

_RECOIL_CUE_RES = (
    _compile_terms((
        "recoil", "recoils", "recoiling", "recoiled", "follow-through",
        "follow through", "follows through", "followthrough", "bounces back",
        "bounce back", "bounced back", "rebounds", "rebound", "rebounding",
        "kicked back", "knocked back", "jolts back", "jolt", "jolts",
        "shock travels", "shock runs", "force travels", "counter-force",
        "counterforce", "counter force", "reels back", "reels backward",
        "stumbles back", "staggers back", "stagger", "staggers",
        "thrown back", "arm rebounds", "hand snaps back", "wrist snaps back",
        "snaps back", "shudders", "shakes from the impact", "momentum carries",
        "overshoots", "overshoot", "vibrates", "impact ripples",
        "impact travels", "bounced off", "deflected back", "springs back",
        "pushes back", "shockwave through her arm", "shockwave through his arm",
    )),
    _compile_terms((
        "반동", "반작용", "후유", "튕겨", "튕긴", "밀려나", "밀려", "젖혀",
        "되돌아", "충격이 전", "여파", "휘청", "흔들리며", "흔들린",
    )),
)

_RECOIL_KEYS = ("recoil_reaction", "recoil", "follow_through", "followthrough",
                "impact_reaction", "counter_force", "reaction_recoil",
                "recoil_follow_through")

# --- transition gap cues --------------------------------------------------

_TRANSITION_CUE_RES = (
    _compile_terms((
        "anticipation", "anticipates", "anticipating", "wind-up", "windup",
        "winds up", "wind up", "winding up", "coils", "coiling", "chambers",
        "chamber", "draws back", "draw back", "drawing back", "cocked",
        "telegraphs", "telegraph", "recovery", "recovers",
        "recovers her balance", "recovers his balance", "resets", "reset",
        "resetting", "returns to guard", "return to guard", "settles back",
        "settles into guard", "rebalances", "rebalance", "regains balance",
        "gathers herself", "gathers himself", "takes a breath", "beat between",
        "resets her stance", "resets his stance", "brief pause", "pauses",
        "holds briefly", "then recovers", "prepares her next", "prepares his next",
        "prepares the next",
    )),
    _compile_terms((
        "준비동작", "예비동작", "되감", "회복", "복귀", "리셋", "호흡을 고르",
        "숨을 고르", "틈을", "가드를 다시", "자세를 다시", "간격을 두",
    )),
)

_GAP_KEYS = ("transition_gap", "anticipation_recovery", "transition", "gap")
_ANTICIPATION_KEYS = ("anticipation", "anticipation_s", "windup", "wind_up",
                      "windup_s")
_RECOVERY_KEYS = ("recovery", "recovery_s", "reset", "reset_s", "settle_s",
                  "rebalance_s")
_GAP_NUM_KEYS = ("gap_s", "seconds", "duration_s", "s", "time_s",
                 "transition_s", "gap")
_GAP_NUM_FIELDS = ("anticipation_s", "anticipation", "recovery_s", "recovery",
                   "reset_s", "settle_s", "rebalance_s", "prep_s")

# --- footwork / pivot cues ------------------------------------------------

_FOOTWORK_CUE_RES = (
    _compile_terms((
        "step", "steps", "stepping", "stepped", "footwork", "pivot", "pivots",
        "pivoting", "pivoted", "shuffle", "shuffles", "shuffling", "sidestep",
        "sidesteps", "side step", "side-step", "backstep", "back step",
        "steps back", "step back", "steps out", "step out", "plant step",
        "planted step", "heel pivot", "toe pivot", "turns her body",
        "turns his body", "turns on the ball of her foot",
        "turns on the ball of his foot", "advances", "advance", "retreats",
        "retreat", "circles", "circling", "drags her foot", "drags his foot",
        "changes stance", "stance change", "switches stance", "stance switches",
        "steps in", "steps forward", "lunges", "lunge", "lunging", "pivots on",
        "long step", "short step", "steps sideways", "step sideways",
    )),
    _compile_terms((
        "스텝", "발을", "디딤", "딛", "내딛", "발끝", "뒤꿈치", "한 발",
        "옆걸음", "옆으로 이동", "몸을 돌", "측면으로",
    )),
)

_FOOTWORK_KEYS = ("footwork_pivot", "footwork", "pivot", "step_change",
                  "steps", "stance_step")

# --- weapon reach x space ------------------------------------------------

_SPACING_CUE_RES = (
    _compile_terms((
        "retreat", "retreats", "retreating", "backstep", "back step",
        "steps back", "step back", "steps backward", "backs off", "backs away",
        "gives ground", "give ground", "yields ground", "disengages",
        "disengage", "creates space", "create space", "creates distance",
        "create distance", "keeps distance", "keep distance",
        "keeps her distance", "keeps his distance", "out of range",
        "range control", "spacing", "repositions", "reposition", "sidestep",
        "side step", "sidesteps", "lateral", "lateral move", "circles",
        "circling", "regains spacing", "restores spacing", "restores distance",
        "opens the distance", "opens distance", "keeps the range",
        "keeps her range", "keeps his range", "long range", "outside range",
        "gives herself room", "gives himself room", "buys space",
        "makes space", "makes room",
    )),
    _compile_terms((
        "물러", "뒤로 빠", "거리를 벌", "거리 벌", "간격을 벌", "간격 벌",
        "원거리", "횡이동", "옆걸음", "측면 이동", "거리를 두", "거리 조절",
        "거리 유지", "공간을 확보", "물러서",
    )),
)

_ADAPT_CUE_RES = (
    _compile_terms((
        "twist", "twists", "twisting", "twists her torso", "twists his torso",
        "twists her body", "twists his body", "torso twist", "torso twists",
        "torso rotates", "rotates her torso", "rotates his torso", "pivot",
        "pivots", "pivoting", "pivots her body", "pivots his body", "lean",
        "leans", "leaning", "leans back", "leans away", "leans sideways",
        "lean back", "lean away", "lean sideways", "ducks", "duck",
        "ducks under", "dodges", "dodge", "evades", "evade", "evasion",
        "upper body", "upper-body", "upper body twist", "upper body lean",
        "shoulder check", "shoulder roll", "chokes up", "choke up",
        "chokes her grip", "chokes his grip", "short grip", "short-grip",
        "shortened grip", "shortens her grip", "shortens his grip",
        "shorter grip", "pulls the blade in", "pulls the weapon in",
        "pulls her weapon in", "pulls his weapon in", "butt strike",
        "butt-strike", "butt of the", "pommel", "pommel strike", "hilt strike",
        "hilt", "elbow strike", "close-quarters", "close quarters", "tucks",
        "tucks her", "tucks his", "shrinks back", "cramped grip", "half grip",
        "half-grip", "reverses grip", "reverse grip", "turns sideways",
        "turns her shoulder", "turns his shoulder",
        "turns her body sideways", "turns his body sideways",
    )),
    _compile_terms((
        "상체", "몸을 틀", "몸을 돌", "몸을 비틀", "몸을 굽", "상체를 눕",
        "상체를 뒤로", "상체를 기울", "상체를 틀", "짧게 잡", "짧게 쥐",
        "자루를 짧게", "자루 끝", "칼자루", "자루로", "회피", "피하며",
        "숙이며", "숙여", "옆으로 틀", "측면으로",
    )),
)

_SPACING_KEYS = frozenset({
    "retreat", "retreating", "backstep", "back_step", "spacing",
    "spacing_recovery", "lateral", "lateral_move", "sidestep", "side_step",
    "disengage", "create_space", "create_distance", "reposition",
    "range_control", "keep_distance", "keeps_distance", "gives_ground",
    "yields_ground", "steps_back", "circles", "open_distance", "backs_off",
    "makes_room",
})
_ADAPT_KEYS = frozenset({
    "pivot", "twist", "torso_twist", "body_twist", "lean", "lean_back",
    "lean_away", "lean_sideways", "duck", "dodge", "evade", "evasion",
    "upper_body", "upper_body_evade", "upper_body_twist", "upper_body_lean",
    "short_grip", "shorten_grip", "choke_up", "choked_grip", "pull_in",
    "butt_strike", "pommel_strike", "hilt_strike", "close_quarters", "cramp",
    "tuck", "shoulder", "elbow", "turn_body", "rotate_body", "half_grip",
    "reverse_grip", "turns_sideways",
})
_FIT_KEYS = ("weapon_space_fit", "space_fit", "evasion", "adaptation",
             "spacing", "range_control")

_REACH_KEYS = ("weapon_reach", "reach", "weapon_range")
_SPACE_KEYS = ("available_space", "space_available", "space",
               "environment_space", "room_space")

# --- hand contact (handedness flip guard) --------------------------------
_HAND_CONTACT_BOOL_KEYS = ("hand_contact", "hand_grab", "hand_grabbing",
                           "interlocked_hands", "hand_grip", "wrist_contact")
_HAND_CONTACT_KEYS = ("hand_contact", "hand_action", "hand_grab",
                      "hand_interaction", "wrist_action")
_HAND_CONTACT_CUE_RES = (
    _compile_terms((
        "hand grab", "grabs her hand", "grabs his hand", "grabs the hand",
        "grabbing her hand", "grabbing his hand", "grabs the door handle",
        "grabs the handle", "door handle", "doorhandle",
        "turns the door handle", "pulls the door handle",
        "hand on the handle", "interlocked hands", "interlocked fingers",
        "fingers interlock", "interlocks fingers", "hand in hand",
        "clasps her hand", "clasps his hand", "clasps hands", "wrist grab",
        "grabs her wrist", "grabs his wrist", "grips the handle",
        "grips her hand", "grips his hand", "hand clasp", "handclasp",
        "handshake", "pulls the handle", "handle turns", "grips the door",
        "turns the handle", "fingers lace", "fingers laced",
    )),
    _compile_terms((
        "손을 잡", "손을 맞잡", "맞잡은 손", "맞잡은손", "손가락을 깍지",
        "깍지", "문손잡이", "손잡이를 잡", "손잡이를 돌", "손잡이",
        "손목을 잡", "손목 잡", "손을 쥐",
    )),
)
_START_FRAME_KEYS = ("start_frame", "start_frame_ref", "start_image",
                     "start_frame_path", "init_image", "init_frame",
                     "first_frame", "anchor_frame", "anchor")
_END_FRAME_KEYS = ("end_frame", "end_frame_ref", "end_image",
                   "end_frame_path", "last_frame", "final_frame",
                   "end_keyframe", "tail_frame")
_SPLIT_KEYS = ("split_cut", "split", "split_into_two", "jump_cut",
               "skip_wrist_rotation")
_HAND_CONTACT_FIX = (
    "Text-only handedness lock fails when the wrist rotates. Either supply "
    "both start_frame + end_frame stills, or split into two cuts skipping "
    "the wrist-rotation frame."
)

# --- mechanical state lock (hinge / slide / latch / sheath / pour ...) ----
_MECH_BLOCK_KEYS = ("mechanism_state", "mechanism", "mechanical_interaction",
                    "mechanism_transition")
_MECH_TYPE_KEYS = ("mechanism_type", "mechanism_kind", "mechanism")
_MECH_STATE_FROM_KEYS = ("state_from", "from_state", "from", "state_start",
                         "state_before")
_MECH_STATE_TO_KEYS = ("state_to", "to_state", "to", "state_end",
                       "state_after")
_MECH_DIRECTION_KEYS = ("direction", "transition_direction",
                        "monotone_direction")
_MECH_MONOTONE_KEYS = ("monotone", "single_direction", "direction_lock",
                       "transition_lock", "one_way")
_MECH_OPPOSING_KEYS = ("opposing_force", "force_event", "counter_force",
                       "reverse_force")
_MECH_SEQUENCE_KEYS = ("state_sequence", "transitions", "state_path")
_MECH_UNAMBIGUOUS_KEYS = ("mechanism_type", "mechanism_kind", "state_from",
                          "state_to", "from_state", "to_state", "from", "to")
_MECHANISM_FIX = (
    "Declare mechanism_type + single-direction state transition (e.g. "
    "closed->open; no reverse without opposing force) and consider "
    "start_frame+end_frame stills."
)

_REACH_ALIASES = {
    "unarmed": "unarmed", "fist": "unarmed", "fists": "unarmed",
    "none": "unarmed", "body": "unarmed", "empty": "unarmed",
    "no_weapon": "unarmed", "hand": "unarmed", "hands": "unarmed",
    "맨몸": "unarmed",
    "short": "short", "short_weapon": "short", "short_reach": "short",
    "dagger": "short", "knife": "short", "shortsword": "short",
    "tanto": "short", "단검": "short", "단도": "short",
    "long": "long", "long_weapon": "long", "long_reach": "long",
    "sword": "long", "longsword": "long", "greatsword": "long",
    "katana": "long", "spear": "long", "polearm": "long", "staff": "long",
    "halberd": "long", "axe": "long", "whip": "long", "chain": "long",
    "장검": "long", "창": "long", "장창": "long", "봉": "long", "도끼": "long",
}
_SPACE_ALIASES = {
    "open": "open", "wide": "open", "field": "open", "outdoor": "open",
    "outdoors": "open", "rooftop": "open", "plaza": "open", "large": "open",
    "spacious": "open", "광장": "open", "들판": "open",
    "tight": "tight", "narrow": "tight", "corridor": "tight",
    "hallway": "tight", "alley": "tight", "stairwell": "tight",
    "doorway": "tight", "복도": "tight", "골목": "tight", "좁은": "tight",
    "confined": "confined", "cramped": "confined", "closet": "confined",
    "elevator": "confined", "enclosed": "confined", "small": "confined",
    "tiny": "confined", "밀폐": "confined", "갇힌": "confined",
}

_LONG_WEAPON_RE = _compile_terms((
    "longsword", "long sword", "greatsword", "great sword",
    "two-handed sword", "broadsword", "katana", "nodachi", "tachi", "spear",
    "polearm", "pole arm", "halberd", "glaive", "staff", "bo staff",
    "quarterstaff", "naginata", "battle axe", "war axe", "warhammer", "whip",
    "chain", "flail", "scythe", "lance", "pike", "trident", "sword",
    "장검", "대검", "장창", "창", "장봉", "봉", "도끼", "채찍", "사슬",
))
_SHORT_WEAPON_RE = _compile_terms((
    "dagger", "knife", "short sword", "shortsword", "tanto", "dirk", "shiv",
    "단검", "단도", "나이프",
))

_CONFINED_SPACE_RE = _compile_terms((
    "confined", "cramped", "closet", "elevator", "enclosed", "tiny room",
    "small room", "booth", "밀폐", "좁은 방", "갇힌",
))
_TIGHT_SPACE_RE = _compile_terms((
    "corridor", "hallway", "narrow", "alley", "alleyway", "doorway",
    "stairwell", "staircase", "passage", "aisle", "tunnel", "복도", "골목",
    "좁은", "계단", "문간",
))
_OPEN_SPACE_RE = _compile_terms((
    "open field", "open space", "open ground", "open plain", "plains",
    "rooftop", "wide open", "plaza", "courtyard", "beach", "desert",
    "meadow", "clearing", "광장", "들판", "평야", "옥상", "개활지",
))

# --- combat / action detection -------------------------------------------

_COMBAT_BOOL_KEYS = ("combat", "is_combat", "action", "is_action",
                     "action_clip", "melee", "is_melee", "fast_action",
                     "has_contact", "fight", "is_fight")
_COMBAT_TAG_KEYS = ("tags", "action_tags", "beat_tags", "beat_type", "beat",
                    "beat_role", "action_type", "clip_type", "motion_type",
                    "shot_type")
_COMBAT_TAG_WORDS = frozenset({
    "combat", "fight", "fighting", "action", "action_beat", "fast_action",
    "fast-action", "melee", "duel", "spar", "sparring", "strike", "punch",
    "kick", "slash", "impact", "hit", "contact", "격투", "전투", "빠른",
    "주먹", "발차기", "베기", "찌르기", "회피", "돌격", "난타",
})
_COMBAT_CUE_RES = (
    _compile_terms((
        "punch", "punches", "punching", "jab", "jabs", "uppercut", "kick",
        "kicks", "kicking", "strike", "strikes", "striking", "slash",
        "slashes", "slashing", "stab", "stabs", "stabbing", "thrust",
        "thrusts", "parry", "parries", "grapple", "grapples", "tackle",
        "tackles", "duel", "duels", "fight", "fights", "fighting", "combat",
        "spar", "sparring", "melee", "headbutt", "sword swing", "blade swing",
        "sword slash", "flurry", "barrage", "swordfight", "sword fight",
        "blade clash", "knee strike", "elbow strike", "hook punch",
    )),
    _compile_terms((
        "격투", "전투", "주먹", "발차기", "베기", "찌르기", "타격", "공격",
        "때리", "때림", "꿀밤", "격검", "검격", "칼질", "주먹질", "난타",
        "돌격", "싸움", "후려", "칼을 휘", "검을 휘",
    )),
)

# --- value helpers --------------------------------------------------------

_PLACEHOLDER_STRINGS = frozenset({
    "", "none", "n/a", "na", "null", "nil", "tbd", "tba", "todo", "-", "--",
    "x", "false", "no", "0", "nope", "nothing", "off", "없음", "미정",
    "해당없음", "없다", "모름",
})
_FALSE_STRINGS = frozenset({
    "false", "no", "0", "off", "none", "n/a", "na", "null", "없음", "미정",
    "해당없음",
})
_TRUE_STRINGS = frozenset({"1", "true", "yes", "y", "on", "combat", "fight",
                           "action", "melee", "전투", "격투"})


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_STRINGS
    return False


def _is_false_value(value) -> bool:
    if value is False:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        return value.strip().lower() in _FALSE_STRINGS
    return False


def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().lower()
        m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|sec|secs|seconds?)?",
                         s)
        if m:
            n = float(m.group(1))
            return n / 1000.0 if m.group(2) == "ms" else n
    return None


def _value_state(value) -> str:
    """'declared' | 'false' | 'missing'."""
    if value is None:
        return "missing"
    if isinstance(value, bool):
        return "declared" if value else "false"
    if isinstance(value, (int, float)):
        return "declared" if value > 0 else "false"
    if isinstance(value, str):
        s = value.strip().lower()
        if not s or s in _PLACEHOLDER_STRINGS:
            return "false"
        return "declared"
    if isinstance(value, dict):
        return "declared" if any(_value_state(v) == "declared"
                                 for v in value.values()) else "false"
    if isinstance(value, (list, tuple)):
        return "declared" if any(_value_state(v) == "declared"
                                 for v in value) else "false"
    return "declared"


def _first_present(mapping: dict, keys):
    for k in keys:
        if k in mapping and mapping[k] is not None:
            return mapping[k], k
    return None, None


def _norm_enum(value, aliases: dict) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip().lower()
    if not raw:
        return None
    compact = raw.replace("-", "_").replace(" ", "_")
    if compact in aliases:
        return aliases[compact]
    if raw in aliases:
        return aliases[raw]
    for tok in re.split(r"[^a-z0-9가-힣]+", raw):
        if tok and tok in aliases:
            return aliases[tok]
    return None


# ---------------------------------------------------------------------
# plan / policy helpers (same shape as model_profiles / clip_gate)
# ---------------------------------------------------------------------

def _load_cut_plan(path: str):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(data.get(key), list):
                return list(data[key])
        return [data] if ("clip_id" in data or "prompt" in data
                          or "action_physics" in data) else data
    return data


def _as_cut_list(cuts, cuts_path: str | None = None):
    if cuts is None:
        if cuts_path:
            return _load_cut_plan(cuts_path)
        return None
    if isinstance(cuts, str):
        return _load_cut_plan(cuts)
    if isinstance(cuts, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(cuts.get(key), list):
                return list(cuts[key])
        return [cuts]
    if isinstance(cuts, (list, tuple)):
        return list(cuts)
    raise TypeError("cuts must be a cut list, plan dict, JSON path or None")


def _cut_label(card: dict, idx: int) -> str:
    for key in ("clip_id", "id", "cut_id", "shot_id"):
        v = card.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return f"index_{idx}"


def _policy(cut, options: dict | None) -> dict:
    opts = {} if options is None else options
    if not isinstance(opts, dict):
        raise TypeError("options must be a dict or None")
    disabled: set[str] = set()
    severity: dict[str, str] = {}
    overrides: dict[str, str] = {}

    def add_overrides(spec) -> None:
        if spec is None or isinstance(spec, str):
            return
        if isinstance(spec, dict):
            if any(k in spec for k in ("rule", "check", "rule_or_check")) \
                    and ("reason" in spec or "override_reason" in spec):
                key = spec.get("rule") or spec.get("check") \
                    or spec.get("rule_or_check")
                reason = spec.get("reason", spec.get("override_reason"))
                if key is not None and isinstance(reason, str) and reason.strip():
                    overrides[str(key)] = reason.strip()
                return
            for key, reason in spec.items():
                if isinstance(reason, str) and reason.strip():
                    overrides[str(key)] = reason.strip()
            return
        if isinstance(spec, (list, tuple)):
            for item in spec:
                add_overrides(item)

    add_overrides(opts.get("overrides"))
    add_overrides(opts.get("waivers"))
    if isinstance(cut, dict):
        add_overrides(cut.get("overrides"))
        add_overrides(cut.get("waivers"))

    def add_disabled(names) -> None:
        if isinstance(names, str):
            names = [names]
        for name in names or []:
            disabled.add(str(name))

    for key in ("disabled", "disable", "skip", "skip_checks"):
        add_disabled(opts.get(key))

    def apply_severity_map(mapping) -> None:
        if not isinstance(mapping, dict):
            return
        for name, sv in mapping.items():
            name = str(name)
            if sv is False or (isinstance(sv, str) and sv.strip().lower() in
                               ("off", "disabled", "skip", "false", "none")):
                disabled.add(name)
            elif sv is True or sv is None:
                continue
            elif isinstance(sv, str) and sv.strip().lower() in ("error", "warning"):
                severity[name] = sv.strip().lower()

    apply_severity_map(opts.get("severity"))
    apply_severity_map(opts.get("checks"))
    if isinstance(cut, dict):
        apply_severity_map(cut.get("severity"))
        apply_severity_map(cut.get("checks"))

    return {"disabled": disabled, "severity": severity,
            "overrides": overrides}


def _rule_severity(rule: str, policy: dict, strict: bool) -> str:
    default_sev = RULES[rule]["default_severity"]
    if rule in policy["disabled"] or CHECK_NAME in policy["disabled"]:
        return "off"
    sev = policy["severity"].get(rule, policy["severity"].get(CHECK_NAME))
    if sev is None:
        sev = default_sev
    if sev not in ("error", "warning", "off"):
        sev = default_sev
    if strict and sev == "warning":
        sev = "error"
    return sev


def _override_reason(rule: str, policy: dict) -> str | None:
    for key in (rule, CHECK_NAME):
        if key in policy["overrides"]:
            return policy["overrides"][key]
    return None


# ---------------------------------------------------------------------
# combat / action detection
# ---------------------------------------------------------------------

def _combat_cues(cut: dict) -> list[str]:
    cues: list[str] = []
    for key in _COMBAT_BOOL_KEYS:
        if _truthy(cut.get(key)):
            cues.append(f"{key}=true")
    for key in _COMBAT_TAG_KEYS:
        v = cut.get(key)
        vals = v if isinstance(v, (list, tuple)) else [v]
        for it in vals:
            if not isinstance(it, str):
                continue
            s = it.strip().lower()
            if not s:
                continue
            if s in _COMBAT_TAG_WORDS or any(
                    tok in s for tok in ("combat", "fight", "melee", "spar",
                                         "duel", "격투", "전투")):
                cues.append(f"{key}:{it.strip()}")
    txt = _cut_text(cut)
    for hit in _positive_cue_hits(txt, _COMBAT_CUE_RES):
        cue = f"text:{hit}"
        if cue not in cues:
            cues.append(cue)
    return cues


# ---------------------------------------------------------------------
# dimension checkers
# ---------------------------------------------------------------------

def _declared_dim(ap: dict, keys, text: str, cue_res) -> tuple[bool, str, str]:
    """Generic dimension: declaration first (explicit false fails closed),
    else positive text cue."""
    explicit_false = None
    for key in keys:
        if key in ap and ap[key] is not None:
            state = _value_state(ap[key])
            if state == "declared":
                return True, "declared", f"{key} declared"
            if state == "false":
                explicit_false = key
    if explicit_false is not None:
        return False, "false", f"{explicit_false} declared false/empty"
    hits = _positive_cue_hits(text, cue_res)
    if hits:
        return True, "cue", "cue: " + ", ".join(hits[:4])
    return False, "missing", "not declared and no text cue"


def _gap_value_ok(value, min_gap_s: float) -> tuple[bool, str]:
    if isinstance(value, bool):
        return (value, "true" if value else "false")
    num = _as_number(value)
    if num is not None and not isinstance(value, dict):
        if num >= min_gap_s:
            return True, f"{num:g}s >= {min_gap_s:g}s"
        return False, f"{num:g}s < {min_gap_s:g}s minimum"
    if isinstance(value, str):
        state = _value_state(value)
        if state == "declared":
            return True, "declared text"
        return False, "empty/placeholder string"
    if isinstance(value, dict):
        num_keys = [k for k in _GAP_NUM_KEYS if k in value
                    and isinstance(value[k], (int, float))
                    and not isinstance(value[k], bool)]
        if num_keys:
            biggest = max(float(value[k]) for k in num_keys)
            if biggest >= min_gap_s:
                return True, f"{num_keys[0]}={biggest:g}s >= {min_gap_s:g}s"
            return False, f"{num_keys[0]}={biggest:g}s < {min_gap_s:g}s minimum"
        num_fields = [k for k in _GAP_NUM_FIELDS if k in value
                      and isinstance(value[k], (int, float))
                      and not isinstance(value[k], bool)]
        if num_fields:
            total = sum(float(value[k]) for k in num_fields)
            if total >= min_gap_s:
                return True, ("anticipation+recovery total "
                              f"{total:g}s >= {min_gap_s:g}s")
            return False, (f"anticipation+recovery total {total:g}s < "
                           f"{min_gap_s:g}s minimum")
        if any(_value_state(v) == "declared" for v in value.values()):
            return True, "declared fields"
        return False, "empty dict"
    if isinstance(value, (list, tuple)):
        for item in value:
            ok, why = _gap_value_ok(item, min_gap_s)
            if ok:
                return True, why
        return False, "empty list"
    return False, "unsupported value"


def _transition_dim(ap: dict, text: str, min_gap_s: float) -> tuple[bool, str, str]:
    gap_note = ""
    for key in _GAP_KEYS:
        if key in ap and ap[key] is not None:
            ok, why = _gap_value_ok(ap[key], min_gap_s)
            if ok:
                return True, "declared", f"{key} declared ({why})"
            gap_note = f"{key}: {why}"
            return False, "insufficient", gap_note
    parts = []
    for key in _ANTICIPATION_KEYS + _RECOVERY_KEYS:
        if key in ap and ap[key] is not None:
            state = _value_state(ap[key])
            num = _as_number(ap[key])
            if num is not None and not isinstance(ap[key], bool):
                if num >= min_gap_s:
                    parts.append(f"{key}={num:g}s")
                continue
            if state == "declared":
                parts.append(key)
    if parts:
        return True, "declared", "declared: " + ", ".join(parts)
    hits = _positive_cue_hits(text, _TRANSITION_CUE_RES)
    if hits:
        return True, "cue", "cue: " + ", ".join(hits[:4])
    return False, "missing", ""


def _normalise_dotted(key) -> str:
    return str(key).strip().lower().replace("-", "_").replace(" ", "_")


def _declared_fit_key(ap: dict, inner_keys: frozenset) -> str | None:
    for k in inner_keys:
        if k in ap and _value_state(ap[k]) == "declared":
            return k
    for fk in _FIT_KEYS:
        v = ap.get(fk)
        if isinstance(v, dict):
            for k, vv in v.items():
                if _normalise_dotted(k) in inner_keys \
                        and _value_state(vv) == "declared":
                    return f"{fk}.{k}"
    return None


def _infer_reach(text: str) -> str | None:
    if _positive_cue_hits(text, (_SHORT_WEAPON_RE,)):
        return "short"
    if _positive_cue_hits(text, (_LONG_WEAPON_RE,)):
        return "long"
    return None


def _infer_space(text: str) -> str | None:
    if _positive_cue_hits(text, (_CONFINED_SPACE_RE,)):
        return "confined"
    if _positive_cue_hits(text, (_TIGHT_SPACE_RE,)):
        return "tight"
    if _positive_cue_hits(text, (_OPEN_SPACE_RE,)):
        return "open"
    return None


def _weapon_space_dim(ap: dict, prompt_text: str) -> dict:
    """Evaluate weapon_reach x available_space.

    Returns a dict with keys: ok (bool|None), state, evidence, reach,
    reach_source, space, space_source, need, invalid (list of (field, value)).
    Cue scan = the cut's prompt text + the weapon_space_fit / spacing values
    only (so an unrelated 'rear-foot pivot' in footwork_pivot cannot satisfy
    an upper-body twist/lean requirement).
    """
    out: dict = {"ok": None, "state": "missing", "evidence": "",
                 "reach": None, "reach_source": "default_unarmed",
                 "space": None, "space_source": "default_open",
                 "need": None, "invalid": []}
    fit_text = _ap_text({k: ap[k] for k in _FIT_KEYS if k in ap})
    text = "\n".join(p for p in (prompt_text, fit_text) if p)

    reach_raw, reach_key = _first_present(ap, _REACH_KEYS)
    space_raw, space_key = _first_present(ap, _SPACE_KEYS)

    reach = None
    if reach_raw is not None:
        reach = _norm_enum(reach_raw, _REACH_ALIASES)
        if reach is None:
            out["invalid"].append({"field": reach_key, "value": reach_raw,
                                   "allowed": ["unarmed", "short", "long"]})
        else:
            out["reach_source"] = "declared"
    if reach is None:
        inferred = _infer_reach(text)
        if inferred:
            reach, out["reach_source"] = inferred, "inferred"
        else:
            reach, out["reach_source"] = "unarmed", "default_unarmed"

    space = None
    if space_raw is not None:
        space = _norm_enum(space_raw, _SPACE_ALIASES)
        if space is None:
            out["invalid"].append({"field": space_key, "value": space_raw,
                                   "allowed": ["open", "tight", "confined"]})
        else:
            out["space_source"] = "declared"
    if space is None:
        inferred = _infer_space(text)
        if inferred:
            space, out["space_source"] = inferred, "inferred"
        else:
            space, out["space_source"] = "open", "default_open"

    out["reach"], out["space"] = reach, space
    if out["invalid"]:
        # an unknown enum value is reported as action_physics_invalid; the
        # fit dimension itself is not judged on a guessed value
        return out

    fit_text = _ap_text({k: ap[k] for k in _FIT_KEYS if k in ap})
    if reach == "long" and space == "open":
        out["need"] = "spacing"
        hit = _declared_fit_key(ap, _SPACING_KEYS)
        if hit:
            out.update(ok=True, state="declared", evidence=f"declared: {hit}")
            return out
        hits = _positive_cue_hits(text, _SPACING_CUE_RES)
        if hits:
            out.update(ok=True, state="cue",
                       evidence="cue: " + ", ".join(hits[:4]))
            return out
        out.update(ok=False, state="missing",
                   evidence="no spacing recovery declaration/cue")
        return out

    if reach == "long" and space in ("tight", "confined"):
        out["need"] = "adaptation"
        hit = _declared_fit_key(ap, _ADAPT_KEYS)
        if hit:
            out.update(ok=True, state="declared", evidence=f"declared: {hit}")
            return out
        hits = _positive_cue_hits(text, _ADAPT_CUE_RES)
        if hits:
            out.update(ok=True, state="cue",
                       evidence="cue: " + ", ".join(hits[:4]))
            return out
        out.update(ok=False, state="missing",
                   evidence="no upper-body adaptation / short-grip / "
                            "butt-strike declaration or cue")
        return out

    out.update(ok=True, state="fit",
               evidence=f"reach={reach} fits space={space}")
    return out


# ---------------------------------------------------------------------
# hand-contact handedness-flip guard
# ---------------------------------------------------------------------

def _has_frame(mappings, keys) -> bool:
    for m in mappings:
        if not isinstance(m, dict):
            continue
        for k in keys:
            if k in m and m[k] is not None and _value_state(m[k]) == "declared":
                return True
    return False


def _hand_contact_guard(cut: dict, ap: dict | None,
                        declared: bool) -> dict | None:
    """Return ctx dict when a hand-contact cut lacks start+end stills and is
    not split; None when the guard does not apply / is satisfied."""
    ap = ap if isinstance(ap, dict) else {}
    # explicit opt-out
    for m in (cut, ap):
        for k in ("hand_contact", "hand_grab"):
            if k in m and m[k] is False:
                return None
    cues: list[str] = []
    for m, prefix in ((cut, ""), (ap, "action_physics.")):
        for k in _HAND_CONTACT_BOOL_KEYS:
            if k in m and _truthy(m[k]):
                cues.append(f"{prefix}{k}=true")
        for k in _HAND_CONTACT_KEYS:
            v = m.get(k)
            if isinstance(v, (str, dict, list, tuple)) \
                    and _value_state(v) == "declared":
                cues.append(f"{prefix}{k}")
    text = _action_text(cut, ap if declared else None)
    for hit in _positive_cue_hits(text, _HAND_CONTACT_CUE_RES):
        cue = f"text:{hit}"
        if cue not in cues:
            cues.append(cue)
    if not cues:
        return None

    mappings = [cut, ap]
    if any(_truthy(m.get(k)) for m in mappings for k in _SPLIT_KEYS):
        return None
    has_start = _has_frame(mappings, _START_FRAME_KEYS)
    has_end = _has_frame(mappings, _END_FRAME_KEYS)
    if has_start and has_end:
        return None
    missing = []
    if not has_start:
        missing.append("start_frame")
    if not has_end:
        missing.append("end_frame")
    return {"cues": cues, "has_start": has_start, "has_end": has_end,
            "missing": missing}


# ---------------------------------------------------------------------
# mechanical state lock (no unforced reverse transition)
# ---------------------------------------------------------------------

def _first_declared(mapping: dict, keys):
    for k in keys:
        if k in mapping and _value_state(mapping[k]) == "declared":
            return mapping[k], k
    return None, None


def _mechanism_state_guard(cut: dict, ap: dict | None,
                           declared: bool) -> dict | None:
    """When a cut declares a mechanical interaction (hinge / slide / latch /
    sheath / pour / zip / button …) verify mechanism_type + direction/monotone
    lock and no unforced reverse transition; otherwise return ctx."""
    ap = ap if isinstance(ap, dict) else {}
    for m in (cut, ap):
        for k in _MECH_BLOCK_KEYS + ("mechanism_state",):
            if k in m and m[k] is False:
                return None
    found = False
    for src in (cut, ap):
        for k in _MECH_BLOCK_KEYS + _MECH_TYPE_KEYS + _MECH_UNAMBIGUOUS_KEYS:
            v = src.get(k)
            if v is not None and v is not False:
                found = True
    if not found:
        return None

    flat: dict = {}
    for src in (cut, ap):
        for k in _MECH_BLOCK_KEYS:
            v = src.get(k)
            if isinstance(v, dict):
                for kk, vv in v.items():
                    flat.setdefault(kk, vv)
        for k, v in src.items():
            if k in (_MECH_BLOCK_KEYS + _MECH_TYPE_KEYS + _MECH_UNAMBIGUOUS_KEYS
                     + _MECH_STATE_FROM_KEYS + _MECH_STATE_TO_KEYS
                     + _MECH_DIRECTION_KEYS + _MECH_MONOTONE_KEYS
                     + _MECH_OPPOSING_KEYS + _MECH_SEQUENCE_KEYS):
                flat.setdefault(k, v)

    mtype, _mk = _first_declared(flat, _MECH_TYPE_KEYS)
    if isinstance(mtype, dict):
        mtype = None
    direction, _dk = _first_declared(flat, _MECH_DIRECTION_KEYS)
    monotone = any(_truthy(flat.get(k)) for k in _MECH_MONOTONE_KEYS)
    state_from, _fk = _first_declared(flat, _MECH_STATE_FROM_KEYS)
    state_to, _tk = _first_declared(flat, _MECH_STATE_TO_KEYS)
    opposing, _ok = _first_declared(flat, _MECH_OPPOSING_KEYS)

    reversal = False
    seq = None
    for k in _MECH_SEQUENCE_KEYS:
        v = flat.get(k)
        if isinstance(v, (list, tuple)) and len(v) >= 3:
            seq = [str(s).strip().lower() for s in v]
            break
    if seq:
        for i in range(len(seq) - 2):
            if seq[i] == seq[i + 2] and seq[i] != seq[i + 1]:
                reversal = True
                break

    problems: list[str] = []
    if mtype is None:
        problems.append("mechanism_type")
    if direction is None and not monotone:
        problems.append("direction")
    if reversal and opposing is None:
        problems.append("reverse_transition")
    if not problems:
        return None
    return {"problems": problems, "mechanism_type": mtype,
            "state_from": state_from, "state_to": state_to,
            "direction": direction, "monotone": monotone,
            "state_sequence": seq, "opposing_force": opposing}


# ---------------------------------------------------------------------
# detail / fix text
# ---------------------------------------------------------------------

def _fix_for(rule: str, ctx: dict | None = None) -> str:
    c = ctx or {}
    if rule == "action_missing_weight_transfer":
        return ("declare action_physics.weight_transfer (e.g. \"hips drive "
                "forward, weight shifts onto the front foot as he steps in\") "
                "or add a center-of-gravity / stance-shift cue to the prompt — "
                "no weight shift is the mannequin static-root strike "
                "(위치전환·체중싣기 없이 제자리 타격)")
    if rule == "action_missing_recoil_reaction":
        return ("declare action_physics.recoil_reaction (e.g. \"the blade "
                "rebounds on impact, shoulders snap back, follow-through "
                "settles\") or add an impact recoil / follow-through cue — "
                "weak counter-force reads as mime (반작용·후유 누락)")
    if rule == "action_missing_transition_gap":
        return ("declare action_physics.transition_gap (e.g. "
                "{\"anticipation_s\": 0.3, \"recovery_s\": 0.4} — total >= "
                f"{c.get('min_gap_s', DEFAULT_MIN_GAP_S):g}s, or \"winds up, "
                "then resets to guard\") or add anticipation + recovery/reset "
                "cues between consecutive actions — without a gap, 'if close "
                "-> swing' loops the same strike (연속 동작 사이 빈칸 누락)")
    if rule == "action_weapon_space_mismatch":
        if c.get("need") == "spacing":
            return ("long reach in OPEN space needs spacing recovery — declare "
                    "weapon_space_fit.retreat / lateral / spacing (e.g. "
                    "{\"retreat\": \"backstep out of range\"}) or add a "
                    "retreat / sidestep / keep-distance cue — 장무기면 거리를 "
                    "벌리려 할 것이다")
        return ("long reach in a " + str(c.get("space", "tight")) +
                " space needs adaptation — declare "
                "weapon_space_fit with pivot / twist / lean / upper-body "
                "evade or short_grip / butt_strike (e.g. {\"pivot\": true, "
                "\"twist\": true, \"short_grip\": true}) or add an upper-body "
                "twist / lean / pivot or short-grip / butt-strike cue — "
                "장무기는 공간이 없으면 상체를 틀거나 눕히거나 자루를 짧게 "
                "잡아야 한다")
    if rule == "action_missing_footwork_pivot":
        return ("declare action_physics.footwork_pivot (e.g. \"step change: "
                "short shuffle step and rear-foot pivot\") or add a step / "
                "footwork / pivot cue — 스텝을 바꾸거나 발을 내디뎌야 한다")
    if rule == "action_physics_undeclared":
        return ("add an action_physics block to this combat/action cut — "
                "weight_transfer, recoil_reaction, transition_gap, "
                "weapon_reach (unarmed|short|long) + available_space "
                "(open|tight|confined), footwork_pivot (#0.4 ACTION_PHYSICS)")
    if rule == "action_physics_invalid":
        return ("use weapon_reach in unarmed|short|long and available_space "
                "in open|tight|confined; action_physics must be an object or "
                "boolean (detail: " + str(c.get("invalid_detail", "")) + ")")
    if rule == "action_hand_contact_needs_end_frame":
        return _HAND_CONTACT_FIX
    if rule == "action_mechanism_state_unlocked":
        return _MECHANISM_FIX
    return ""


def _detail_for(rule: str, ctx: dict | None = None) -> str:
    c = ctx or {}
    if rule == "action_missing_weight_transfer":
        ev = c.get("evidence") or ""
        return ("weight transfer missing (" + c.get("state", "missing") + ") — "
                "no weight_transfer declaration and no center-of-gravity / "
                "stance-shift cue in the prompt"
                + (f" [{ev}]" if ev else "")
                + "; a strike from a static root reads as a mannequin "
                "(위치전환·체중싣기 없이 제자리 타격 — 마네킹 같음)")
    if rule == "action_missing_recoil_reaction":
        ev = c.get("evidence") or ""
        return ("recoil reaction missing (" + c.get("state", "missing") + ") — "
                "no recoil_reaction declaration and no follow-through / "
                "impact-recoil / counter-force cue"
                + (f" [{ev}]" if ev else "")
                + "; the hit has no reaction (반작용이 약함)")
    if rule == "action_missing_transition_gap":
        ev = c.get("evidence") or ""
        return ("transition gap missing (" + c.get("state", "missing") + ") — "
                "no anticipation + recovery/reset gap between consecutive "
                "actions" + (f" [{ev}]" if ev else "")
                + "; an immediate close->strike trigger repeats the same "
                "swing (연속 동작 사이 빈칸 누락)")
    if rule == "action_weapon_space_mismatch":
        need = ("spacing recovery (retreat / lateral move / keep-distance)"
                if c.get("need") == "spacing"
                else "upper-body evade / twist / lean / pivot or short-grip / "
                     "butt-strike adaptation")
        ev = c.get("evidence") or ""
        return (f"weapon-space mismatch — weapon_reach=long "
                f"({c.get('reach_source', 'declared')}) in available_space="
                f"{c.get('space', 'open')} "
                f"({c.get('space_source', 'declared')}) needs {need}, but no "
                "such declaration or cue was found"
                + (f" [{ev}]" if ev else ""))
    if rule == "action_missing_footwork_pivot":
        ev = c.get("evidence") or ""
        return ("footwork / pivot missing (" + c.get("state", "missing") + ") — "
                "no footwork_pivot declaration and no step / footwork / pivot "
                "cue" + (f" [{ev}]" if ev else "")
                + "; feet stay planted (스텝을 바꾸거나)")
    if rule == "action_physics_undeclared":
        cues = c.get("cues") or []
        return ("combat/action cut has no action_physics declaration — combat "
                "cues: " + (", ".join(cues[:4]) if cues else "none")
                + "; add the block to opt in (weight_transfer, recoil_reaction, "
                "transition_gap, weapon_reach + available_space, footwork_pivot)")
    if rule == "action_physics_invalid":
        return c.get("invalid_detail", "invalid action_physics value")
    if rule == "action_hand_contact_needs_end_frame":
        cues = c.get("cues") or []
        missing = c.get("missing") or []
        return ("hand-contact cut has no start_frame + end_frame pair "
                "(missing: " + (" + ".join(missing) or "none") + ") and is "
                "not split — trigger: "
                + (", ".join(cues[:4]) if cues else "hand_contact")
                + "; handedness flips (right->left hand) happen when the wrist "
                "rotates and a text-only handedness lock does not stop it "
                "(문손잡이 오른손→왼손, 맞잡은 손 좌우 바뀜)")
    if rule == "action_mechanism_state_unlocked":
        problems = c.get("problems") or []
        bits = [f"mechanism_type={c.get('mechanism_type')!r}"]
        if c.get("state_from") is not None or c.get("state_to") is not None:
            bits.append(f"state {c.get('state_from')!r} -> {c.get('state_to')!r}")
        if c.get("direction") is not None:
            bits.append(f"direction={c.get('direction')!r}")
        if c.get("state_sequence"):
            bits.append("sequence=" + " -> ".join(c["state_sequence"][:5]))
        return ("mechanical state transition is unlocked — missing: "
                + ", ".join(problems) + "; declared: "
                + ", ".join(bits)
                + "; an unforced reverse (e.g. open -> closed) plays as a "
                "glitch (문이 열림이 다시 닫힘으로 바뀐다)")
    return rule


# ---------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------

def action_physics_check(cuts, strict: bool = False,
                         options: dict | None = None) -> dict:
    """Combat / melee choreography physics gate (0 paid calls, stdlib only).

    ``cuts``: cut list, ``{"cuts": [...]}`` plan dict or cut-plan JSON path.
    ``strict``: fail-closed — combat/action cuts without an ``action_physics``
    block become errors and their five dimensions are read from prompt cues.
    ``options``: ``overrides`` / ``waivers``, ``severity`` / ``checks``,
    ``disabled``, ``min_gap_s`` (default 0.2).
    """
    opts = {} if options is None else options
    if not isinstance(opts, dict):
        raise TypeError("options must be a dict or None")
    strict_flag = bool(strict) or _truthy(opts.get("strict"))
    min_gap_s = _as_number(opts.get("min_gap_s"))
    if min_gap_s is None or min_gap_s < 0:
        min_gap_s = DEFAULT_MIN_GAP_S

    cut_list = _as_cut_list(cuts)
    if not isinstance(cut_list, list):
        raise ValueError("cuts did not resolve to a cut list (pass a cut list, "
                         "{'cuts': [...]} plan dict or cut-plan JSON path)")
    for idx, card in enumerate(cut_list):
        if not isinstance(card, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")

    errors: list[dict] = []
    warnings: list[dict] = []
    issues: list[dict] = []
    overrides: list[dict] = []
    per_cut: list[dict] = []
    state = "pass"
    n_action = 0
    n_evaluated = 0
    n_skipped = 0

    def bump(st: str) -> None:
        nonlocal state
        if _STATE_RANK.get(st, 0) > _STATE_RANK.get(state, 0):
            state = st

    for idx, cut in enumerate(cut_list):
        label = _cut_label(cut, idx)
        policy = _policy(cut, options)
        ap_raw = cut.get("action_physics")

        def emit(rule: str, ctx: dict) -> None:
            sev = _rule_severity(rule, policy, strict_flag)
            if sev == "off":
                return
            detail = _detail_for(rule, ctx)
            reason = _override_reason(rule, policy)
            if reason:
                overrides.append({"cut_id": label, "rule": rule,
                                  "reason": reason, "detail": detail})
                bump("override")
                return
            issue = {"cut_id": label, "rule": rule, "severity": sev,
                     "detail": detail, "fix": _fix_for(rule, ctx)}
            issues.append(issue)
            if sev == "error":
                errors.append(issue)
                bump("error")
            else:
                warnings.append(issue)
                bump("warning")

        ap_disabled = False
        declared = False
        ap: dict = {}
        invalid_block: str | None = None
        if ap_raw is False or (isinstance(ap_raw, str)
                               and ap_raw.strip().lower() in _FALSE_STRINGS):
            ap_disabled = True
        elif isinstance(ap_raw, dict):
            if "enabled" in ap_raw and _is_false_value(ap_raw.get("enabled")):
                ap_disabled = True
            else:
                declared = True
                ap = ap_raw
        elif ap_raw is True:
            declared = True
            ap = {}
        elif ap_raw is not None:
            invalid_block = (f"action_physics must be an object or boolean, "
                             f"got {type(ap_raw).__name__}: {ap_raw!r}")

        if ap_disabled:
            n_skipped += 1
            per_cut.append({"clip_id": label, "opted_in": False,
                            "action_cut": False, "skipped": True,
                            "skip_reason": "action_physics disabled",
                            "combat_cues": [], "dimensions": {},
                            "missing_dimensions": [], "issues": []})
            continue

        combat = _combat_cues(cut)
        is_combat = bool(combat)
        hand = _hand_contact_guard(cut, ap if declared else None, declared)
        mech = _mechanism_state_guard(cut, ap if declared else None, declared)
        extra: list[tuple[str, dict]] = []
        if hand is not None:
            extra.append(("action_hand_contact_needs_end_frame", hand))
        if mech is not None:
            extra.append(("action_mechanism_state_unlocked", mech))
        if not declared and not is_combat:
            if extra:
                extra_rules = []
                for rule, ctx in extra:
                    emit(rule, ctx)
                    extra_rules.append(rule)
                per_cut.append({"clip_id": label, "opted_in": False,
                                "action_cut": False, "skipped": True,
                                "skip_reason": "physics guard only",
                                "hand_contact": hand is not None,
                                "mechanism_state": mech is not None,
                                "combat_cues": [], "dimensions": {},
                                "missing_dimensions": [], "issues": extra_rules})
                n_skipped += 1
                continue
            n_skipped += 1
            per_cut.append({"clip_id": label, "opted_in": False,
                            "action_cut": False, "skipped": True,
                            "skip_reason": "no combat/action cues",
                            "hand_contact": False, "mechanism_state": False,
                            "combat_cues": [], "dimensions": {},
                            "missing_dimensions": [], "issues": []})
            continue

        n_action += 1
        cut_rules: list[str] = []

        for rule, ctx in extra:
            emit(rule, ctx)
            cut_rules.append(rule)

        if invalid_block is not None:
            emit("action_physics_invalid", {"invalid_detail": invalid_block})
            cut_rules.append("action_physics_invalid")
            per_cut.append({"clip_id": label, "opted_in": False,
                            "action_cut": True, "skipped": True,
                            "skip_reason": "invalid action_physics block",
                            "combat_cues": combat[:8], "dimensions": {},
                            "missing_dimensions": [],
                            "issues": cut_rules})
            n_skipped += 1
            continue

        if not declared:
            # combat/action cue cut without an action_physics block
            emit("action_physics_undeclared", {"cues": combat})
            cut_rules.append("action_physics_undeclared")
            if not strict_flag:
                n_skipped += 1
                per_cut.append({"clip_id": label, "opted_in": False,
                                "action_cut": True, "skipped": True,
                                "skip_reason": "undeclared (warning only)",
                                "combat_cues": combat[:8], "dimensions": {},
                                "missing_dimensions": [],
                                "issues": cut_rules})
                continue
            # strict: fall through and read the five dimensions from cues

        n_evaluated += 1
        # dimension cue scan reads the cut's own prompt text (plus an
        # action_physics.prompt if declared) — never another dimension's
        # declared string (e.g. footwork_pivot "rear-foot pivot" must not
        # satisfy the weapon-space adaptation cue)
        prompt_text = _cut_text(cut)
        ap_prompt = ap.get("prompt") if isinstance(ap, dict) else None
        if declared and isinstance(ap_prompt, str) and ap_prompt.strip():
            prompt_text = prompt_text + "\n" + ap_prompt.strip()
        cut_min_gap = _as_number(ap.get("min_gap_s"))
        if cut_min_gap is None or cut_min_gap < 0:
            cut_min_gap = min_gap_s

        dims: dict[str, bool | None] = {}
        missing: list[str] = []

        # 1) weight_transfer
        ok, st, ev = _declared_dim(ap, _WEIGHT_KEYS, prompt_text,
                                   _WEIGHT_CUE_RES)
        dims["weight_transfer"] = ok
        if not ok:
            missing.append("weight_transfer")
            emit("action_missing_weight_transfer",
                 {"state": st, "evidence": ev})
            cut_rules.append("action_missing_weight_transfer")

        # 2) recoil_reaction
        ok, st, ev = _declared_dim(ap, _RECOIL_KEYS, prompt_text,
                                   _RECOIL_CUE_RES)
        dims["recoil_reaction"] = ok
        if not ok:
            missing.append("recoil_reaction")
            emit("action_missing_recoil_reaction",
                 {"state": st, "evidence": ev})
            cut_rules.append("action_missing_recoil_reaction")

        # 3) transition_gap
        ok, st, ev = _transition_dim(ap, prompt_text, cut_min_gap)
        dims["transition_gap"] = ok
        if not ok:
            missing.append("transition_gap")
            emit("action_missing_transition_gap",
                 {"state": st, "evidence": ev, "min_gap_s": cut_min_gap})
            cut_rules.append("action_missing_transition_gap")

        # 4) weapon_space_fit
        ws = _weapon_space_dim(ap, prompt_text)
        for inv in ws["invalid"]:
            detail = (f"invalid {inv['field']}={inv['value']!r} — allowed: "
                      f"{'|'.join(inv['allowed'])}")
            emit("action_physics_invalid", {"invalid_detail": detail})
            cut_rules.append("action_physics_invalid")
        dims["weapon_space_fit"] = ws["ok"]
        if ws["ok"] is False:
            missing.append("weapon_space_fit")
            emit("action_weapon_space_mismatch", {
                "need": ws["need"], "space": ws["space"],
                "reach_source": ws["reach_source"],
                "space_source": ws["space_source"],
                "evidence": ws["evidence"]})
            cut_rules.append("action_weapon_space_mismatch")

        # 5) footwork_pivot
        ok, st, ev = _declared_dim(ap, _FOOTWORK_KEYS, prompt_text,
                                   _FOOTWORK_CUE_RES)
        dims["footwork_pivot"] = ok
        if not ok:
            missing.append("footwork_pivot")
            emit("action_missing_footwork_pivot",
                 {"state": st, "evidence": ev})
            cut_rules.append("action_missing_footwork_pivot")

        per_cut.append({
            "clip_id": label,
            "opted_in": declared,
            "action_cut": True,
            "skipped": False,
            "hand_contact": hand is not None,
            "mechanism_state": mech is not None,
            "combat_cues": combat[:8],
            "weapon_reach": ws["reach"],
            "reach_source": ws["reach_source"],
            "available_space": ws["space"],
            "space_source": ws["space_source"],
            "dimensions": dims,
            "missing_dimensions": missing,
            "issues": cut_rules,
        })

    passed = not errors
    if state == "pass" and n_evaluated == 0:
        state = "skipped"

    if errors:
        top_fix = errors[0]["fix"]
    elif warnings:
        top_fix = warnings[0]["fix"]
    elif n_evaluated == 0 and n_skipped == len(cut_list):
        top_fix = ("no combat/action cuts found — add an action_physics block "
                   "to combat cuts to opt in (weight_transfer, recoil_reaction, "
                   "transition_gap, weapon_reach + available_space, "
                   "footwork_pivot)")
    else:
        top_fix = ("no change needed — every evaluated action cut declares "
                   "weight transfer, recoil reaction, a transition gap, a "
                   "weapon/space fit and footwork/pivot")

    out: dict = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "action_physics",
        "strict": strict_flag,
        "passed": passed,
        "verdict": "pass" if passed else "fail",
        "counts": {
            "cuts": len(cut_list),
            "action_cuts": n_action,
            "evaluated": n_evaluated,
            "skipped": n_skipped,
            "errors": len(errors),
            "warnings": len(warnings),
            "overrides": len(overrides),
        },
        "checks": {CHECK_NAME: state},
        "errors": errors,
        "warnings": warnings,
        "issues": issues,
        "fix": top_fix,
        "metrics": {
            "min_gap_s": min_gap_s,
            "dimensions": list(DIMENSIONS),
            "dimension_rules": dict(DIMENSION_RULES),
            "rules": {r: {"default_severity": v["default_severity"],
                          "summary": v["summary"]}
                      for r, v in RULES.items()},
            "per_cut": per_cut,
        },
        "limit": _LIMIT,
    }
    if overrides:
        out["overrides"] = overrides
    return out


# brief-compatible alias
check_action_physics = action_physics_check


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="action_physics: combat/action choreography physics gate "
                    "(0 paid calls)")
    parser.add_argument("path", help="cut-plan JSON path")
    parser.add_argument("--strict", action="store_true",
                        help="fail-closed: undeclared combat/action cuts are "
                             "errors and are read from prompt cues")
    parser.add_argument("--override", action="append", default=[],
                        metavar="RULE=REASON",
                        help="override a rule with a reason (repeatable)")
    parser.add_argument("--severity", action="append", default=[],
                        metavar="RULE=LEVEL",
                        help="set a rule severity (error|warning|off)")
    args = parser.parse_args(argv)

    options: dict = {}
    if args.override:
        ov = {}
        for item in args.override:
            if "=" in item:
                k, v = item.split("=", 1)
                ov[k.strip()] = v.strip()
        options["overrides"] = ov
    if args.severity:
        sev = {}
        for item in args.severity:
            if "=" in item:
                k, v = item.split("=", 1)
                sev[k.strip()] = v.strip().lower()
        options["severity"] = sev

    res = action_physics_check(args.path, strict=args.strict,
                               options=options or None)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
