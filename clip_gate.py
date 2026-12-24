"""Pre-generation clip-card lint/gate — pure stdlib, zero dependencies.

A *clip card* is one short clip (≈3 s) of the generation plan, before any
paid generation call.  This module lints the card text/fields for four
failure modes seen in field production (the 「한 치」 Kling 4.5, 28.2 s run)
and returns a structured ``clip-gate/1`` verdict:

1. ``freeze_end_phrasing`` — end-state freeze wording in the prompt text
   (``뻗은 채``, ``멈춘 채``, ``유지한 채``, ``버틴다``, ``holding the pose``,
   ``frozen at``, ``stay still`` …).  A held ``…채`` pose freezes the last
   ~1 s; the hint asks for an end mid-motion instead.
2. ``single_rule`` — more than 2 skill rule lines stuffed onto one 3 s clip.
   A clip card should pull 1 concrete line (never dump whole skill docs).
3. ``victim_reaction`` — a contact/hit event (``has_contact`` / ``events``)
   that omits how the struck body changes/recoils (``victim_reaction``).
4. ``start_frame_anchors`` — ``start_frame_anchors_checked`` missing or not
   covering sashes / belts / garment ends / weapon grip: those are locked
   in the start image, because text prompts cannot fix them.
5. ``seam_continuity`` — when ``prev_clip_id`` is present, ``start_frame_ref``
   must be missing-free and come from the previous clip's actual end frame
   (``prev_end_frame_ref`` / previous card's ``end_frame_ref``).  An
   intentional cut records ``override_reason`` as an override.
6. ``lip_sync_review`` — only when the card declares dialogue/lip-sync
   (``has_dialogue: true``, ``dialogue`` or ``lip_sync``): a non-blocking
   reminder to verify ``post_dialogue_mouth_closed``, ``eyeline_matched``
   and ``full_speed_cut_review`` — mouth drift after the line ends, face
   identity drift at cuts, broken eyeline (Kling lip-sync fails outside
   1-sentence close-up demos).

Every rule is configurable and overridable — no dead ends for stylised
direction (``"물리제약은 필요에따라 없어져야할것"``):

* card/options ``overrides`` (or ``waivers``): ``{rule_or_check: reason}``
  or ``[{"rule": ..., "reason": ...}]`` — recorded in ``overrides[]`` and
  not emitted as a warning (a blank reason is NOT honoured);
* options ``checks`` / ``severity``: rule or check name → ``"error"`` |
  ``"warning"`` | ``"off"`` (``false`` also disables);
* options ``strict: true`` promotes the remaining warnings to errors
  (``require_start_frame_anchors: true`` promotes that one check);
* options ``max_rules_per_clip`` (default 2), ``freeze_phrases`` extra
  patterns, ``ignore_freeze_phrases``, ``required_anchors``,
  ``contact_event_words``, ``clip_duration_s`` (cosmetic, default 3.0).

Input card keys (aliases accepted where noted)::

    clip_id, prompt (prompt_text|text|motion|action|description),
    rule_lines (rules), has_contact, events,
    victim_reaction (victim_reactions|reaction),
    start_frame_anchors_checked (true | dict | list | comma string),
    prev_clip_id, start_frame_ref, prev_end_frame_ref, override_reason,
    end_frame_ref (used by check_clip_cards for the next card's seam),
    has_dialogue (dialogue | lip_sync) + post_dialogue_mouth_closed,
    eyeline_matched, full_speed_cut_review (or a lip_sync_review dict),
    overrides (waivers), checks

Result (``clip-gate/1``)::

    {schema, tool, clip_id?, passed, counts:{errors,warnings,overrides},
     errors:[{rule,severity,detail,fix,...}], warnings:[...],
     overrides:[{rule,clip_id,reason}], checks:{check:state}}

``passed`` is ``errors == 0``.  Warnings do not fail the gate unless a
severity override / ``strict`` turns them into errors.  The lint is text and
field only — whether the generator obeys the card is human review.
"""
from __future__ import annotations

import re

__all__ = [
    "check_clip_card", "check_clip_cards", "lint_clip_card",
    "FREEZE_PATTERNS", "CHECK_NAMES", "RULES", "DEFAULT_REQUIRED_ANCHORS",
    "DEFAULT_CONTACT_WORDS", "LIP_SYNC_CHECKLIST",
]

SCHEMA = "clip-gate/1"
TOOL = "film-pipeline"

_LIMIT = ("clip-card text/field lint only (0 paid calls) — the generator "
          "obeying the card is human review")

DEFAULT_REQUIRED_ANCHORS = ("sash", "belt", "garment_ends", "weapon_grip")

DEFAULT_CONTACT_WORDS = (
    "contact", "hit", "impact", "strike", "clash", "collision", "blow",
    "kick", "punch", "slash", "shove", "thrust", "grab", "bite",
)

LIP_SYNC_CHECKLIST = (
    "post_dialogue_mouth_closed", "eyeline_matched", "full_speed_cut_review",
)

_TEXT_KEYS = ("prompt", "prompt_text", "text", "motion", "action",
              "description")

_CHECK_NAMES = ("freeze_end_phrasing", "single_rule", "victim_reaction",
                "start_frame_anchors", "seam_continuity", "lip_sync_review")
CHECK_NAMES = _CHECK_NAMES

# rule -> (check name, default severity, fix line)
RULES: dict[str, tuple[str, str, str]] = {
    "clip_freeze_end_phrasing": (
        "freeze_end_phrasing", "warning",
        "rewrite the ending mid-motion (e.g. 'still pulling back, hair and "
        "coat trailing' / '동작 도중에 끊어라') — a held end pose freezes "
        "the last ~1 s",
    ),
    "clip_single_rule_overflow": (
        "single_rule", "warning",
        "pull 1 concrete line for this 3 s clip — never dump whole skill "
        "docs; move the other lines to their own clips",
    ),
    "clip_victim_reaction_missing": (
        "victim_reaction", "warning",
        "say how the struck body changes/recoils (e.g. 'head snaps back, "
        "torso folds, staggers two steps') as victim_reaction or per event",
    ),
    "clip_start_frame_anchors_unchecked": (
        "start_frame_anchors", "warning",
        "trace the sash/belt/garment ends/weapon grip in the start image, "
        "then set start_frame_anchors_checked (true or per-anchor booleans) "
        "— text prompts cannot fix these",
    ),
    "clip_seam_start_frame_missing": (
        "seam_continuity", "warning",
        "set start_frame_ref to the previous clip's actual end frame "
        "(prev_end_frame_ref) or record override_reason for an intentional cut",
    ),
    "clip_seam_start_frame_mismatch": (
        "seam_continuity", "warning",
        "use the previous clip's actual end frame as start_frame_ref "
        "({'clip_id': prev, 'frame': 'end'} or the end_frame_ref path), or "
        "record override_reason for an intentional cut",
    ),
    "clip_lip_sync_review": (
        "lip_sync_review", "warning",
        "review at full speed, cut by cut (not slowed/isolated 1-sentence "
        "demos): mouth keeps moving after the line ends, face identity drift "
        "at cuts, eyeline mismatch — set post_dialogue_mouth_closed, "
        "eyeline_matched, full_speed_cut_review",
    ),
}

_FREEZE_FIX_KO = ("end mid-motion instead: '동작 도중에 끊어라' — a held "
                  "end pose freezes the last ~1 s")
_FREEZE_FIX_EN = ("end mid-motion instead: e.g. 'still turning, coat "
                  "trailing' / 'mid-swing, hair following through' — a "
                  "held end pose freezes the last ~1 s")

# (id, lang, regex, display phrase, fix hint)
FREEZE_PATTERNS: tuple[tuple[str, str, str, str, str], ...] = (
    ("ko_뻗은_채", "ko", r"뻗은\s*채", "뻗은 채", _FREEZE_FIX_KO),
    ("ko_뻗친_채", "ko", r"뻗친\s*채", "뻗친 채", _FREEZE_FIX_KO),
    ("ko_멈춘_채", "ko", r"멈춘\s*채", "멈춘 채", _FREEZE_FIX_KO),
    ("ko_유지한_채", "ko", r"유지한\s*채", "유지한 채", _FREEZE_FIX_KO),
    ("ko_고정된_채", "ko", r"고정된\s*채", "고정된 채", _FREEZE_FIX_KO),
    ("ko_정지한_채", "ko", r"정지한\s*채", "정지한 채", _FREEZE_FIX_KO),
    ("ko_버틴다", "ko", r"버틴다", "버틴다", _FREEZE_FIX_KO),
    ("ko_버텨낸다", "ko", r"버텨낸다", "버텨낸다", _FREEZE_FIX_KO),
    ("en_holding_the_pose", "en", r"\bhold(?:s|ing|held)?\s+the\s+pose\b",
     "holding the pose", _FREEZE_FIX_EN),
    ("en_frozen_at", "en",
     r"\b(?:frozen|freez(?:e|es|ing)?)\s+at\b", "frozen at",
     _FREEZE_FIX_EN),
    ("en_stay_still", "en", r"\bstay(?:s|ing)?\s+still\b", "stay still",
     _FREEZE_FIX_EN),
    ("en_frozen_in_place", "en", r"\bfrozen\s+in\s+place\b", "frozen in place",
     _FREEZE_FIX_EN),
    ("en_remains_still", "en", r"\bremain(?:s|ing)?\s+(?:still|frozen|in place)\b",
     "remains still", _FREEZE_FIX_EN),
)

_ANCHOR_ALIASES: dict[str, str] = {
    "sash": "sash",
    "sashes": "sash",
    "띠": "sash",
    "사시": "sash",
    "장식띠": "sash",
    "belt": "belt",
    "belts": "belt",
    "벨트": "belt",
    "허리띠": "belt",
    "garment_ends": "garment_ends",
    "garment_end": "garment_ends",
    "garment": "garment_ends",
    "coat_tail": "garment_ends",
    "coat_tails": "garment_ends",
    "옷자락": "garment_ends",
    "자락": "garment_ends",
    "weapon_grip": "weapon_grip",
    "weapon": "weapon_grip",
    "grip": "weapon_grip",
    "sword_grip": "weapon_grip",
    "무기그립": "weapon_grip",
    "무기": "weapon_grip",
    "칼자루": "weapon_grip",
}

_END_WORDS = ("end", "last", "final", "끝", "마지막", "末")

_STATE_RANK = {"pass": 0, "skipped": 0, "override": 1, "warning": 2,
               "error": 3}


# ---------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------

def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


def _nonempty_str(value) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _canon_anchor(name) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    if key in _ANCHOR_ALIASES:
        return _ANCHOR_ALIASES[key]
    for alias in sorted(_ANCHOR_ALIASES, key=len, reverse=True):
        if len(alias) >= 2 and alias in key:
            return _ANCHOR_ALIASES[alias]
    return key  # allow custom anchor names


def _collect_prompt_text(card: dict, text_keys) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key in text_keys:
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            out.append((key, val))
        elif isinstance(val, (list, tuple)):
            parts = [str(it).strip() for it in val
                     if isinstance(it, (str, int, float)) and str(it).strip()]
            if parts:
                out.append((key, "\n".join(parts)))
    return out


def _add_state(states: dict, check: str, state: str) -> None:
    cur = states.get(check, "pass")
    if _STATE_RANK.get(state, 0) >= _STATE_RANK.get(cur, 0):
        states[check] = state


# ---------------------------------------------------------------------
# options / overrides policy
# ---------------------------------------------------------------------

def _policy(card: dict, options: dict | None) -> dict:
    opts = {} if options is None else options
    if not isinstance(opts, dict):
        raise TypeError("options must be a dict or None")
    disabled: set[str] = set()
    severity: dict[str, str] = {}
    overrides: dict[str, str] = {}

    def add_overrides(spec) -> None:
        if spec is None:
            return
        if isinstance(spec, str):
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
    add_overrides(card.get("overrides"))
    add_overrides(card.get("waivers"))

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
    apply_severity_map(card.get("severity"))
    apply_severity_map(opts.get("checks"))
    apply_severity_map(card.get("checks"))

    return {
        "options": opts,
        "disabled": disabled,
        "severity": severity,
        "overrides": overrides,
        "strict": _truthy(opts.get("strict", False)),
        "require_start_frame_anchors": _truthy(
            opts.get("require_start_frame_anchors", False)),
    }


def _rule_severity(rule: str, policy: dict) -> str:
    check, default_sev, _fix = RULES[rule]
    if rule in policy["disabled"] or check in policy["disabled"]:
        return "off"
    sev = policy["severity"].get(rule, policy["severity"].get(check))
    if sev is None:
        sev = default_sev
        if rule == "clip_start_frame_anchors_unchecked" \
                and policy["require_start_frame_anchors"]:
            sev = "error"
        if policy["strict"] and sev == "warning":
            sev = "error"
    return sev


def _override_reason(rule: str, policy: dict) -> str | None:
    check = RULES[rule][0]
    for key in (rule, check):
        if key in policy["overrides"]:
            return policy["overrides"][key]
    return None


def _issue(rule: str, severity: str, detail: str, clip_id,
           **extra) -> dict:
    _check, _default, fix = RULES[rule]
    out: dict = {"rule": rule, "severity": severity, "detail": detail,
                 "fix": fix}
    if clip_id is not None:
        out["clip_id"] = clip_id
    for key, value in extra.items():
        if value is not None:
            out[key] = value
    return out


def _override_record(rule: str, clip_id, reason: str, detail: str | None = None) -> dict:
    out: dict = {"rule": rule, "reason": reason}
    if clip_id is not None:
        out["clip_id"] = clip_id
    if detail:
        out["detail"] = detail
    return out


# ---------------------------------------------------------------------
# individual checks — each returns list of "candidate" dicts
# (rule, detail, extras) that the caller turns into warning/error/override
# ---------------------------------------------------------------------

def _check_freeze_end_phrasing(card: dict, text_keys, opts: dict):
    texts = _collect_prompt_text(card, text_keys)
    if not texts:
        return None  # skipped: no prompt text on the card
    extra_patterns = opts.get("freeze_phrases") or []
    ignore = {str(p).strip().lower() for p in (opts.get("ignore_freeze_phrases") or [])
              if str(p).strip()}
    patterns = list(FREEZE_PATTERNS)
    for i, pat in enumerate(extra_patterns):
        if isinstance(pat, dict):
            phrase = str(pat.get("phrase") or pat.get("pattern") or "").strip()
            regex = str(pat.get("regex") or re.escape(phrase))
            if not regex:
                continue
            patterns.append((f"custom_{i}", str(pat.get("lang") or "any"),
                             regex, phrase or regex,
                             str(pat.get("fix") or "end mid-motion instead")))
        elif isinstance(pat, str) and pat.strip():
            patterns.append((f"custom_{i}", "any", re.escape(pat.strip()),
                             pat.strip(), "end mid-motion instead"))
    hits: list[dict] = []
    for pid, lang, regex, phrase, fix in patterns:
        if phrase.strip().lower() in ignore:
            continue
        flags = re.IGNORECASE if lang == "en" else 0
        try:
            rx = re.compile(regex, flags)
        except re.error:
            continue
        positions: list[int] = []
        for key, text in texts:
            for m in rx.finditer(text):
                positions.append(m.start())
        if positions:
            hits.append({
                "rule": "clip_freeze_end_phrasing",
                "detail": (f"freeze-end phrasing '{phrase}' x{len(positions)} "
                           "in prompt text — a held end pose freezes the "
                           "last ~1 s"),
                "phrase": phrase, "lang": lang, "positions": positions[:8],
                "fix": fix,
            })
    return hits


def _check_single_rule(card: dict, opts: dict):
    raw = card.get("rule_lines")
    if raw is None:
        raw = card.get("rules")
    if raw is None:
        return []
    lines: list[str] = []
    if isinstance(raw, str):
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str) and item.strip():
                lines.append(item.strip())
            elif isinstance(item, dict):
                txt = item.get("line") or item.get("rule") or item.get("text")
                if txt is not None and str(txt).strip():
                    lines.append(str(txt).strip())
    else:
        return []
    try:
        max_rules = int(opts.get("max_rules_per_clip", 2))
    except (TypeError, ValueError):
        max_rules = 2
    max_rules = max(0, max_rules)
    if len(lines) <= max_rules:
        return []
    try:
        dur = float(opts.get("clip_duration_s", 3.0))
    except (TypeError, ValueError):
        dur = 3.0
    return [{
        "rule": "clip_single_rule_overflow",
        "detail": (f"{len(lines)} skill rule lines stuffed on one "
                   f"{dur:g} s clip (max {max_rules}) — pull 1 concrete "
                   "line per clip, never dump whole skill docs"),
        "rule_count": len(lines), "max_rules": max_rules,
    }]


def _is_contact_event(event, contact_words) -> bool:
    if isinstance(event, str):
        low = event.lower()
        return any(w in low for w in contact_words)
    if isinstance(event, dict):
        if _truthy(event.get("contact")) or _truthy(event.get("is_contact")) \
                or _truthy(event.get("has_contact")):
            return True
        for key in ("type", "kind", "event", "name", "action", "verb", "label"):
            val = event.get(key)
            if isinstance(val, str) and any(w in val.lower() for w in contact_words):
                return True
    return False


def _has_reaction(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return bool(value)


def _check_victim_reaction(card: dict, opts: dict):
    contact_words = [str(w).lower() for w in
                     (opts.get("contact_event_words") or DEFAULT_CONTACT_WORDS)
                     if str(w).strip()]
    events = card.get("events")
    if isinstance(events, str):
        events = [events]
    if not isinstance(events, (list, tuple)):
        events = []
    contact_events = [ev for ev in events
                      if _is_contact_event(ev, contact_words)]
    has_contact = _truthy(card.get("has_contact")) or bool(contact_events)
    if not has_contact:
        return []
    global_reaction = (card.get("victim_reaction")
                       or card.get("victim_reactions")
                       or card.get("reaction"))
    if _has_reaction(global_reaction):
        return []
    missing: list[str] = []
    for ev in contact_events:
        if isinstance(ev, dict):
            reaction = (ev.get("victim_reaction") or ev.get("reaction")
                        or ev.get("recoil") or ev.get("target_reaction"))
            if _has_reaction(reaction):
                continue
            name = ev.get("type") or ev.get("kind") or ev.get("name") \
                or ev.get("event") or "contact"
            missing.append(str(name))
        else:
            missing.append(str(ev))
    if contact_events and not missing:
        return []  # every contact event carries its own reaction
    return [{
        "rule": "clip_victim_reaction_missing",
        "detail": ("contact/hit event without victim_reaction — say how the "
                   "struck body changes/recoils"
                   + (f" (events: {', '.join(missing)})" if missing else "")),
        "contact_events": missing,
    }]


def _anchor_status(value, required: tuple[str, ...]):
    """Return (ok, missing, note) for start_frame_anchors_checked."""
    if value is True or (isinstance(value, str) and value.strip().lower() in
                         ("all", "true", "yes", "전부", "*")):
        return True, [], None
    if value is None:
        return False, list(required), "missing"
    if value is False:
        return False, list(required), "false"
    checked: set[str] = set()
    if isinstance(value, dict):
        for key, val in value.items():
            canon = _canon_anchor(key)
            if canon and _truthy(val):
                checked.add(canon)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            if not isinstance(item, str):
                continue
            low = item.strip().lower()
            if low in ("all", "전부", "*"):
                return True, [], None
            canon = _canon_anchor(item)
            if canon:
                checked.add(canon)
    elif isinstance(value, str):
        for part in re.split(r"[,;/]+|\s{2,}", value):
            part = part.strip()
            if not part:
                continue
            if part.lower() in ("all", "전부", "*"):
                return True, [], None
            canon = _canon_anchor(part)
            if canon:
                checked.add(canon)
    else:
        return False, list(required), "format"
    missing = [a for a in required if a not in checked]
    return (not missing), missing, None


def _check_start_frame_anchors(card: dict, opts: dict):
    raw_required = opts.get("required_anchors") or DEFAULT_REQUIRED_ANCHORS
    if isinstance(raw_required, str):
        raw_required = [raw_required]
    required: list[str] = []
    for name in raw_required:
        canon = _canon_anchor(name)
        if canon and canon not in required:
            required.append(canon)
    value = card.get("start_frame_anchors_checked")
    if "start_frame_anchors_checked" not in card and \
            "start_frame_anchors" in card:
        value = card.get("start_frame_anchors")
    ok, missing, note = _anchor_status(value, tuple(required))
    if ok:
        return []
    if note == "format":
        detail = ("start_frame_anchors_checked has an unrecognized format — "
                  "use true or {sash, belt, garment_ends, weapon_grip} booleans")
    elif note == "missing":
        detail = (f"start_frame_anchors_checked missing ({', '.join(missing)}) "
                  "— sashes/belts/garment ends/weapon grip are traced in the "
                  "start image; text prompts cannot fix them")
    elif note == "false":
        detail = (f"start_frame_anchors_checked is false ({', '.join(missing)}) "
                  "— trace sashes/belts/garment ends/weapon grip in the "
                  "start image; text prompts cannot fix them")
    else:
        detail = (f"start_frame_anchors_checked does not cover: "
                  f"{', '.join(missing)} — trace them in the start image; "
                  "text prompts cannot fix them")
    return [{
        "rule": "clip_start_frame_anchors_unchecked",
        "detail": detail,
        "missing_anchors": missing,
    }]


def _ref_descriptor(ref):
    """(raw_ref, clip_id, frame_kind) from a string or dict reference."""
    if isinstance(ref, dict):
        raw = None
        for key in ("ref", "path", "image", "file", "url"):
            val = ref.get(key)
            if isinstance(val, str) and val.strip():
                raw = val.strip()
                break
        cid = None
        for key in ("clip_id", "from_clip", "source_clip",
                    "prev_clip_id", "clip"):
            val = ref.get(key)
            if val is not None and str(val).strip():
                cid = str(val).strip()
                break
        frame = None
        for key in ("frame", "position", "kind", "role", "which", "at"):
            val = ref.get(key)
            if val is not None and str(val).strip():
                frame = str(val).strip().lower()
                break
        if frame is None:
            for key in ("end_frame", "is_end", "end", "last_frame"):
                if ref.get(key) is True:
                    frame = "end"
                    break
        return raw, cid, frame
    if isinstance(ref, str):
        return ref.strip(), None, None
    return None, None, None


def _is_end_word(text) -> bool:
    if text is None:
        return False
    low = str(text).strip().lower()
    return any(word in low for word in _END_WORDS)


def _same_ref(a: str, b: str) -> bool:
    """Refs match if equal after normalisation, or share the same basename."""
    na = re.sub(r"\s+", " ", str(a).strip().lower()).replace("\\", "/")
    nb = re.sub(r"\s+", " ", str(b).strip().lower()).replace("\\", "/")
    if na == nb:
        return True
    base_a = na.rstrip("/").rsplit("/", 1)[-1]
    base_b = nb.rstrip("/").rsplit("/", 1)[-1]
    return bool(base_a) and base_a == base_b


def _seam_matches(start_ref, prev_clip_id, prev_end_frame_ref):
    """Return (ok, detail)."""
    s_raw, s_cid, s_frame = _ref_descriptor(start_ref)
    if prev_end_frame_ref is not None:
        p_raw, p_cid, p_frame = _ref_descriptor(prev_end_frame_ref)
        if p_raw is not None and s_raw is not None:
            if _same_ref(p_raw, s_raw):
                return True, "start_frame_ref equals previous clip's actual end frame"
            return False, (f"start_frame_ref '{s_raw}' != previous clip's "
                           f"actual end frame '{p_raw}'")
        if p_cid and s_cid and str(p_cid) == str(s_cid) \
                and _is_end_word(p_frame or "end") and _is_end_word(s_frame):
            return True, "start_frame_ref is the previous clip's end frame"
        if p_raw is not None and s_cid and prev_clip_id is not None \
                and str(s_cid) == str(prev_clip_id) and _is_end_word(s_frame):
            return True, "start_frame_ref is declared as the previous clip's end frame"
        return False, "start_frame_ref does not match the previous clip's end frame"
    # no explicit previous end-frame ref: infer from the reference itself
    if s_cid and prev_clip_id is not None and str(s_cid) == str(prev_clip_id) \
            and _is_end_word(s_frame):
        return True, "start_frame_ref is declared as the previous clip's end frame"
    if s_raw and prev_clip_id is not None:
        low = s_raw.lower()
        if str(prev_clip_id).lower() in low and _is_end_word(low):
            return True, "start_frame_ref names the previous clip and its end frame"
    if s_frame and _is_end_word(s_frame) and s_cid is None:
        return False, ("start_frame_ref says 'end' but does not name the "
                       "previous clip")
    return False, ("cannot verify start_frame_ref comes from the previous "
                   "clip's actual end frame (no prev_end_frame_ref / "
                   "previous end_frame_ref)")


def _check_lip_sync_review(card: dict, opts: dict):
    dialogue = (card.get("dialogue") or card.get("dialogue_line")
                or card.get("speech"))
    has_dialogue = (_truthy(card.get("has_dialogue"))
                    or _truthy(card.get("lip_sync")))
    if not has_dialogue:
        if isinstance(dialogue, str) and dialogue.strip():
            has_dialogue = True
        elif isinstance(dialogue, (list, tuple, dict)) and dialogue:
            has_dialogue = True
    if not has_dialogue:
        return None  # skipped: no dialogue / lip-sync on this card
    flags: dict[str, bool] = {}
    sources = [card]
    for key in ("lip_sync_review", "dialogue_review", "review_flags"):
        if isinstance(card.get(key), dict):
            sources.append(card[key])
    for src in sources:
        for name in LIP_SYNC_CHECKLIST:
            if name in src:
                flags[name] = _truthy(src[name])
    missing = [name for name in LIP_SYNC_CHECKLIST if not flags.get(name)]
    if not missing:
        return []
    return [{
        "rule": "clip_lip_sync_review",
        "detail": ("dialogue/lip-sync clip — verify at full speed, cut by cut "
                   "(not slowed / isolated 1-sentence demos); unchecked: "
                   f"{', '.join(missing)} (post-dialogue mouth drift, "
                   "cross-cut face drift, eyeline mismatch)"),
        "checklist": list(LIP_SYNC_CHECKLIST),
        "missing_review": missing,
    }]


def _check_seam(card: dict, prev_end_frame_ref, opts: dict):
    prev_clip_id = card.get("prev_clip_id")
    if prev_clip_id is None or str(prev_clip_id).strip() == "":
        return None  # not applicable: first clip / no previous clip
    prev_clip_id = str(prev_clip_id).strip()
    if prev_end_frame_ref is None:
        prev_end_frame_ref = (card.get("prev_end_frame_ref")
                              or card.get("prev_clip_end_frame_ref")
                              or opts.get("prev_end_frame_ref"))
    start_ref = card.get("start_frame_ref")
    has_start = False
    if isinstance(start_ref, str) and start_ref.strip():
        has_start = True
    elif isinstance(start_ref, dict) and any(
            _ref_descriptor(start_ref)):
        has_start = True
    if not has_start:
        return [{
            "rule": "clip_seam_start_frame_missing",
            "detail": (f"prev_clip_id '{prev_clip_id}' is set but "
                       "start_frame_ref is missing — the seam has no start "
                       "anchor from the previous clip's end frame"),
        }]
    ok, detail = _seam_matches(start_ref, prev_clip_id, prev_end_frame_ref)
    if ok:
        return []
    return [{
        "rule": "clip_seam_start_frame_mismatch",
        "detail": f"{detail} (prev_clip_id '{prev_clip_id}')",
    }]


# ---------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------

def check_clip_card(card: dict, *, prev_end_frame_ref=None,
                    options: dict | None = None) -> dict:
    """Lint one pre-generation clip card -> structured ``clip-gate/1`` JSON."""
    if not isinstance(card, dict):
        raise TypeError("card must be a dict (one clip card)")
    policy = _policy(card, options)
    opts = policy["options"]
    clip_id = card.get("clip_id")
    if clip_id is not None:
        clip_id = str(clip_id)
    text_keys = tuple(opts.get("text_keys") or _TEXT_KEYS)

    states: dict[str, str] = {}
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []

    def emit(candidates, check_name: str) -> None:
        if candidates is None:
            _add_state(states, check_name, "skipped")
            return
        for cand in candidates:
            rule = cand["rule"]
            severity = _rule_severity(rule, policy)
            if severity == "off":
                _add_state(states, check_name, "off")
                continue
            detail = cand.get("detail") or ""
            extra = {k: v for k, v in cand.items()
                     if k not in ("rule", "detail")}
            reason = _override_reason(rule, policy)
            if reason:
                overrides.append(_override_record(rule, clip_id, reason, detail))
                _add_state(states, check_name, "override")
                continue
            issue = _issue(rule, severity, detail, clip_id, **extra)
            if severity == "error":
                errors.append(issue)
                _add_state(states, check_name, "error")
            else:
                warnings.append(issue)
                _add_state(states, check_name, "warning")

    emit(_check_freeze_end_phrasing(card, text_keys, opts),
         "freeze_end_phrasing")
    emit(_check_single_rule(card, opts), "single_rule")
    emit(_check_victim_reaction(card, opts), "victim_reaction")
    emit(_check_start_frame_anchors(card, opts), "start_frame_anchors")
    emit(_check_lip_sync_review(card, opts), "lip_sync_review")

    seam_prev = (prev_end_frame_ref if prev_end_frame_ref is not None
                 else (card.get("prev_end_frame_ref")
                       or card.get("prev_clip_end_frame_ref")
                       or opts.get("prev_end_frame_ref")))
    seam_candidates = _check_seam(card, seam_prev, opts)
    if seam_candidates is not None:
        override_reason = _nonempty_str(card.get("override_reason"))
        if override_reason:
            # intentional cut: record the override instead of warning
            for cand in seam_candidates:
                rule = cand["rule"]
                if _rule_severity(rule, policy) == "off":
                    _add_state(states, "seam_continuity", "off")
                    continue
                overrides.append(_override_record(
                    rule, clip_id, override_reason, cand.get("detail")))
                _add_state(states, "seam_continuity", "override")
            seam_candidates = []
        else:
            emit(seam_candidates, "seam_continuity")
    else:
        _add_state(states, "seam_continuity", "skipped")

    for name in _CHECK_NAMES:
        states.setdefault(name, "pass")

    passed = not errors
    out: dict = {
        "schema": SCHEMA,
        "tool": TOOL,
        "passed": passed,
        "counts": {"errors": len(errors), "warnings": len(warnings),
                   "overrides": len(overrides)},
        "checks": {name: states.get(name, "pass") for name in _CHECK_NAMES},
    }
    if clip_id is not None:
        out["clip_id"] = clip_id
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    out["limit"] = _LIMIT
    return out


def check_clip_cards(cards: list, *, options: dict | None = None) -> dict:
    """Lint an ordered list of clip cards and aggregate into one clip-gate/1.

    Each card's ``end_frame_ref`` is passed as the next card's
    ``prev_end_frame_ref`` when its ``prev_clip_id`` points at it (or when the
    cards are simply adjacent), so seam continuity is checked against the
    previous card's actual end frame.
    """
    if not isinstance(cards, (list, tuple)):
        raise TypeError("cards must be a list of clip-card dicts")
    results: list[dict] = []
    end_by_id: dict[str, object] = {}
    prev_id = None
    prev_end = None
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    for idx, card in enumerate(cards):
        if not isinstance(card, dict):
            raise TypeError(f"cards[{idx}] must be a dict")
        pid = card.get("prev_clip_id")
        prev_ref = None
        if pid is not None and str(pid).strip():
            pid_s = str(pid).strip()
            if pid_s in end_by_id:
                prev_ref = end_by_id[pid_s]
            elif prev_id is not None and pid_s == str(prev_id):
                prev_ref = prev_end
        elif prev_id is not None:
            prev_ref = prev_end
        res = check_clip_card(card, prev_end_frame_ref=prev_ref,
                              options=options)
        res["card_index"] = idx
        results.append(res)
        cid = card.get("clip_id")
        if cid is not None:
            end_by_id[str(cid)] = card.get("end_frame_ref") or card.get("end_frame")
        prev_id = cid
        prev_end = card.get("end_frame_ref") or card.get("end_frame")
        for key, bucket in (("errors", errors), ("warnings", warnings),
                            ("overrides", overrides)):
            for item in res.get(key) or []:
                item = dict(item)
                item.setdefault("card_index", idx)
                if cid is not None:
                    item.setdefault("clip_id", str(cid))
                bucket.append(item)

    passed = all(r.get("passed") for r in results)
    out: dict = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "cards",
        "passed": passed,
        "counts": {"cards": len(results), "errors": len(errors),
                   "warnings": len(warnings), "overrides": len(overrides)},
        "cards": results,
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    out["limit"] = _LIMIT
    return out


def lint_clip_card(card: dict, *, prev_end_frame_ref=None,
                   options: dict | None = None) -> dict:
    """Alias of ``check_clip_card`` (lint naming used by other tools)."""
    return check_clip_card(card, prev_end_frame_ref=prev_end_frame_ref,
                           options=options)
