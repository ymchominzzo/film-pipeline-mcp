#!/usr/bin/env python3
"""Model capability profiles + ``model_fit_check`` — pure stdlib, 0 paid calls.

``model_profiles.json`` (next to this file) is the single source of truth for
each video model's limits.  Adding a new model (Sora / Runway / Kling / Flow
v4 …) is one JSON entry — no Python edit.

``check_model_fit(cuts, model)`` checks every cut of a plan against the
selected profile:

* ``model_duration_exceeded``          — cut duration > ``max_duration_s`` (error)
* ``model_resolution_exceeded``        — declared resolution above ``max_resolution``
* ``model_subject_count_exceeded``     — independent subjects > ``max_independent_subjects``
                                         (error on veo-3.1-lite, warning on fast …)
* ``model_fast_action_risk``           — fast-action / combat / rapid-hands cues on a
                                         high-risk model (error on lite, warning on fast/muse)
* ``model_prop_conservation_risk``     — ``strict_prop_count`` without an I2V/anchor seed
* ``model_prompt_overloaded``          — prompt word count over the profile cap
* ``model_cross_clip_identity_risk``   — multi-cut plan, no anchor, model has no
                                         cross-clip identity
* ``model_profile_unverified``         — standing warning: profile is an
                                         ``unverified_vendor_cap`` conservative baseline
                                         (muse-video) — never a fabricated verified pass
* ``model_profile_unknown``            — unknown model name (fail-closed error listing
                                         ``supported_models``)

Every issue carries an actionable ``fix`` and a ``recommended_model``; the
result always returns a top-level ``fix`` + ``recommended_model`` too.
``cuts=None`` (or model ``"list"``) returns the profile catalogue with
``supported_models`` (all models + evidence status).

CLI::

    python3 model_profiles.py --list
    python3 model_profiles.py templates/reset_5shot_sequence.json --model veo-3.1-lite
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROFILES_PATH = HERE / "model_profiles.json"

SCHEMA = "model-fit/1"
PROFILE_SCHEMA = "model-profiles/1"
TOOL = "film-pipeline"
CHECK_NAME = "model_fit"
DEFAULT_MODEL = "generic"

_RESOLUTION_RANK = {
    "480p": 480, "sd": 480, "540p": 540, "720p": 720, "hd": 720,
    "1080p": 1080, "fhd": 1080, "fullhd": 1080, "full_hd": 1080,
    "1440p": 1440, "2k": 1440, "qhd": 1440,
    "2160p": 2160, "4k": 2160, "uhd": 2160, "4k_uhd": 2160,
    "4320p": 4320, "8k": 4320,
}

# rule -> (default severity, fix template)
RULES: dict[str, tuple[str, str]] = {
    "model_duration_exceeded": (
        "error",
        "split the cut into <= {max_duration_s}s beats (one clear move per clip) — "
        "the single-clip ceiling of {model} is {max_duration_s}s; trim the beat in "
        "post with beat_window"),
    "model_resolution_exceeded": (
        "warning",
        "declare/request <= {max_resolution} on {model} or move this cut to "
        "{upgrades_or_none} (higher output ceiling)"),
    "model_subject_count_exceeded": (
        "warning",
        "keep <= {max_independent_subjects} independent subjects per clip on {model} "
        "(split the extra subject into its own cut / a single reaction shot) or "
        "upgrade to {upgrades_or_none}"),
    "model_fast_action_risk": (
        "warning",
        "split the fast action into one clear move per clip, slow it down, or "
        "upgrade to {upgrades_or_none}"),
    "model_prop_conservation_risk": (
        "warning",
        "lock the prop count with an I2V anchor: set mode 'i2v' + seed_source "
        "'anchor:<cast>.png' (or 'overlap:<prev>@f<n>') so the start image carries "
        "the props, not the prompt — {model} keeps prop count only weakly/unknown"),
    "model_prompt_overloaded": (
        "warning",
        "trim the prompt to <= {prompt_word_cap} words: one rule + motion + camera; "
        "move the other rules to their own clip — {model} averages overloaded prompts"),
    "model_cross_clip_identity_risk": (
        "warning",
        "reset this cut from a cast anchor (mode 'i2v' + seed_source "
        "'anchor:<cast>.png') or chain 'overlap:<prev>@f<n>' — {model} has no "
        "cross-clip identity of its own (cross_clip_identity={cross_clip_identity})"),
    "model_profile_unverified": (
        "warning",
        "profile '{model}' is a conservative baseline (provenance={provenance}; "
        "underlying model undisclosed) — measure one real clip and update "
        "model_profiles.json (evidence_status / provenance) before trusting the pass"),
    "model_profile_unknown": (
        "error",
        "use one of the supported models ({supported_names}) — or add a profile "
        "entry under 'profiles' in model_profiles.json (no Python edit needed)"),
}

_TEXT_KEYS = ("prompt", "prompt_text", "text")
_ACTION_TEXT_KEYS = ("prompt", "prompt_text", "text", "motion_intent", "motion",
                     "action", "camera", "camera_intent", "description")
_PROMPT_KEYS = ("prompt", "prompt_text", "text")
_DURATION_KEYS = ("duration_s", "clip_duration_s", "duration", "flow_clip_s",
                  "clip_s", "clip_length_s")
_RESOLUTION_KEYS = ("resolution", "target_resolution", "output_resolution")
_SUBJECT_LIST_KEYS = ("cast_id", "cast_ids", "characters", "subjects", "cast")
_SUBJECT_NUM_KEYS = ("independent_subjects", "subject_count", "num_subjects")
_STRICT_PROP_KEYS = ("strict_prop_count", "prop_count_strict", "strict_props",
                     "requires_prop_count_conservation")
_ANCHOR_SEED_HEADS = ("anchor", "overlap", "still", "prev_end_frame", "keyframe",
                      "reused", "reuse", "start_frame", "image")
_ANCHOR_KEYS = ("start_frame_ref", "start_frame", "start_image", "anchor_frame",
                "anchor", "prev_end_frame", "init_image", "image")
_I2V_MODES = ("i2v", "image_to_video", "image-to-video", "image2video",
              "keyframe", "flf2v", "start_frame")
_TAG_KEYS = ("tags", "action_tags", "beat_tags", "beat_type", "beat",
             "beat_role", "action_type", "clip_type", "motion_type")
_BOOL_CUE_KEYS = ("fast_action", "rapid_hands", "is_fast_action",
                  "rapid_action", "combat", "is_combat", "is_action",
                  "action_clip", "has_contact")

_FAST_ACTION_TAG_WORDS = frozenset({
    "fast_action", "fast-action", "fast action", "fast", "rapid", "rapid_hands",
    "rapid-hands", "rapid hands", "quick", "combat", "fight", "fighting", "duel",
    "spar", "sparring", "chase", "action", "action_beat", "impact", "strike",
    "slash", "punch", "kick", "flurry", "barrage", "whip", "whip_pan", "sprint",
    "dash", "hit", "contact", "격투", "전투", "빠른", "주먹", "발차기", "베기",
    "찌르기", "회피", "돌격", "난타",
})

_FAST_ACTION_TEXT_WORDS = (
    "fast action", "fast-action", "fast paced", "fast-paced", "rapid", "rapidly",
    "whip", "flurry", "sprint", "sprints", "sprinting", "dash", "dashes",
    "dashing", "charge", "charges", "charging", "punch", "punches", "punching",
    "kick", "kicks", "kicking", "strike", "strikes", "striking", "slash",
    "slashes", "slashing", "clash", "clashes", "combat", "fight", "fights",
    "fighting", "duel", "duels", "barrage", "leap", "leaps", "dodge", "dodges",
    "somersault", "backflip", "spin", "spins", "spinning", "slam", "slams",
    "smash", "smashing", "explosion", "explodes", "blast", "impact", "collide",
    "collision", "grapple", "tackle", "thrust", "parry", "sword swing",
    "blade swing", "rapid hands", "hands flying", "shooting", "fires a",
    "muzzle flash", "bullet", "bullets",
)
_FAST_ACTION_TEXT_RE = re.compile(
    r"(?<![A-Za-z])(" + "|".join(
        re.escape(w).replace(r"\ ", r"\s+")
        for w in sorted(_FAST_ACTION_TEXT_WORDS, key=len, reverse=True)
    ) + r")(?![A-Za-z])",
    re.IGNORECASE,
)
_FAST_ACTION_KO_RE = re.compile(
    "|".join(("전투", "격투", "빠르게", "주먹", "발차기", "베기", "찌르기",
              "돌격", "회피", "난타", "권격", "검격")))

_STATE_RANK = {"pass": 0, "skipped": 0, "override": 1, "warning": 2,
               "error": 3}


# ---------------------------------------------------------------------
# profile loading
# ---------------------------------------------------------------------

def load_profiles(path: str | Path | None = None) -> dict:
    """Read model_profiles.json at call time (single source of truth)."""
    p = Path(path) if path else PROFILES_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ValueError(f"{p} has no 'profiles' object")
    return data


def _profile_summary(name: str, prof: dict) -> dict:
    """Compact public view of one profile (included in every result)."""
    keys = ("label", "model_family", "tier", "max_resolution",
            "max_resolution_rank", "max_duration_s", "max_duration_note",
            "max_independent_subjects",
            "fast_action_risk", "prop_count_conservation",
            "cross_clip_identity", "prompt_density_limit", "prompt_word_cap",
            "upgrade_path", "evidence_status", "provenance", "evidence_note",
            "observed", "known_failure_modes", "notes")
    out = {"model": name}
    for k in keys:
        if k in prof:
            out[k] = prof[k]
    if "unverified_fields" in prof:
        out["unverified_fields"] = list(prof["unverified_fields"])
    out["verified"] = prof.get("evidence_status") == "measured_reviewed"
    return out


def supported_models(data: dict | None = None) -> list[dict]:
    """All supported model names with their evidence status (JSON order)."""
    data = data if data is not None else load_profiles()
    out = []
    for name, prof in data.get("profiles", {}).items():
        out.append({
            "model": name,
            "label": prof.get("label", name),
            "evidence_status": prof.get("evidence_status", "conservative_baseline"),
            "provenance": prof.get("provenance", "unverified"),
            "evidence_note": prof.get("evidence_note", ""),
        })
    return out


# ---------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------

def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(value)


def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().lower().rstrip("s")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _resolution_rank(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip().lower().replace(" ", "")
    if s in _RESOLUTION_RANK:
        return _RESOLUTION_RANK[s]
    m = re.search(r"(\d{3,4})\s*p", s)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{3,4})\s*x\s*(\d{3,4})", s)
    if m:
        return max(int(m.group(1)), int(m.group(2)))
    return None


def _load_cut_plan(path: str):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(data.get(key), list):
                return list(data[key])
        return [data] if ("clip_id" in data or "prompt" in data) else data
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


def _text_of(card: dict, keys) -> str:
    parts = []
    for key in keys:
        v = card.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
        elif isinstance(v, (list, tuple)):
            parts.extend(str(it).strip() for it in v
                         if isinstance(it, (str, int, float)) and str(it).strip())
    return "\n".join(parts)


def _prompt_words(card: dict) -> int | None:
    txt = _text_of(card, _PROMPT_KEYS)
    if not txt:
        return None
    return len(txt.split())


def _duration_s(card: dict):
    vals = []
    for key in _DURATION_KEYS:
        n = _as_number(card.get(key))
        if n is not None and n > 0:
            vals.append((key, n))
    if not vals:
        return None, None
    key, n = max(vals, key=lambda kv: kv[1])
    return n, key


def _independent_subjects(card: dict):
    for key in _SUBJECT_NUM_KEYS:
        n = _as_number(card.get(key))
        if n is not None and n >= 0:
            return int(n), key
    for key in _SUBJECT_LIST_KEYS:
        v = card.get(key)
        if isinstance(v, str) and v.strip():
            return 1, key
        if isinstance(v, (list, tuple)):
            ids = [str(it).strip() for it in v if str(it).strip()]
            if ids:
                return len(set(ids)), key
    ent = card.get("entity_lock")
    if isinstance(ent, dict) and isinstance(ent.get("entities"), list):
        ids = [str(it).strip() for it in ent["entities"] if str(it).strip()]
        if ids:
            return len(set(ids)), "entity_lock.entities"
    return None, None


def _has_anchor(card: dict) -> bool:
    mode = card.get("mode") or card.get("generation_mode") or card.get("clip_mode")
    if isinstance(mode, str) and mode.strip().lower() in _I2V_MODES:
        return True
    if _truthy(card.get("i2v")):
        return True
    seed = card.get("seed_source")
    seeds = seed if isinstance(seed, (list, tuple)) else [seed]
    for s in seeds:
        if isinstance(s, str) and s.strip():
            head = s.strip().lower().split(":", 1)[0].split("/", 1)[0].strip()
            if head in _ANCHOR_SEED_HEADS or "anchor" in head or "overlap" in head:
                return True
        elif isinstance(s, dict):
            for k in ("kind", "type", "seed_kind", "source"):
                v = s.get(k)
                if isinstance(v, str) and v.strip().lower() in _ANCHOR_SEED_HEADS:
                    return True
    for key in _ANCHOR_KEYS:
        v = card.get(key)
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, (list, tuple, dict)) and v:
            return True
    ent = card.get("entity_lock")
    if isinstance(ent, str) and ent.strip():
        return True
    if isinstance(ent, dict) and ent:
        return True
    return False


def _strict_prop_count(card: dict) -> bool:
    return any(_truthy(card.get(k)) for k in _STRICT_PROP_KEYS)


def _declared_resolution(card: dict):
    for key in _RESOLUTION_KEYS:
        v = card.get(key)
        if v is None:
            continue
        rank = _resolution_rank(v)
        if rank is not None:
            return rank, key, v
    return None, None, None


def _fast_action_cues(card: dict) -> list[str]:
    cues: list[str] = []
    for key in _BOOL_CUE_KEYS:
        if _truthy(card.get(key)):
            cues.append(f"{key}=true")
    for key in _TAG_KEYS:
        v = card.get(key)
        vals = v if isinstance(v, (list, tuple)) else [v]
        for it in vals:
            if not isinstance(it, str):
                continue
            s = it.strip().lower()
            if not s:
                continue
            if s in _FAST_ACTION_TAG_WORDS:
                cues.append(f"{key}:{it.strip()}")
            elif any(tok in s for tok in ("fast", "rapid", "combat", "fight",
                                          "duel", "flurry", "sprint", "dash",
                                          "격투", "전투")):
                cues.append(f"{key}:{it.strip()}")
    txt = _text_of(card, _ACTION_TEXT_KEYS)
    if txt:
        for m in _FAST_ACTION_TEXT_RE.finditer(txt):
            cue = f"text:{m.group(1).lower()}"
            if cue not in cues:
                cues.append(cue)
        for m in _FAST_ACTION_KO_RE.finditer(txt):
            cue = f"text:{m.group(0)}"
            if cue not in cues:
                cues.append(cue)
    return cues


# ---------------------------------------------------------------------
# options / policy (mirrors clip_gate's overrides / severity knobs)
# ---------------------------------------------------------------------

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

    return {
        "disabled": disabled,
        "severity": severity,
        "overrides": overrides,
        "strict": _truthy(opts.get("strict", False)),
    }


def _rule_severity(rule: str, profile: dict, policy: dict) -> str:
    default_sev = RULES[rule][0]
    if rule in policy["disabled"] or CHECK_NAME in policy["disabled"]:
        return "off"
    sev = policy["severity"].get(rule, policy["severity"].get(CHECK_NAME))
    if sev is None:
        sev = (profile.get("severity") or {}).get(rule, default_sev)
    if sev not in ("error", "warning", "off"):
        sev = default_sev
    if policy["strict"] and sev == "warning":
        sev = "error"
    return sev


def _override_reason(rule: str, policy: dict) -> str | None:
    for key in (rule, CHECK_NAME):
        if key in policy["overrides"]:
            return policy["overrides"][key]
    return None


def _fill_fix(rule: str, model: str, prof: dict) -> str:
    ups = [u for u in (prof.get("upgrade_path") or []) if u]
    return RULES[rule][1].format(
        model=model,
        max_duration_s=prof.get("max_duration_s"),
        max_resolution=prof.get("max_resolution"),
        max_independent_subjects=prof.get("max_independent_subjects"),
        prompt_word_cap=prof.get("prompt_word_cap"),
        cross_clip_identity=prof.get("cross_clip_identity"),
        provenance=prof.get("provenance"),
        upgrades_or_none=" / ".join(ups) if ups else "a higher-tier model",
        supported_names="",
    )


def _upgrade_model(model: str, prof: dict, profiles: dict) -> str:
    for cand in prof.get("upgrade_path") or []:
        if cand in profiles and cand != model:
            return cand
    return model


def _make_issue(rule: str, severity: str, detail: str, model: str, prof: dict,
                clip_id, fix: str | None = None, recommended_model: str | None = None,
                **extra) -> dict:
    out: dict = {
        "rule": rule,
        "severity": severity,
        "detail": detail,
        "fix": fix or _fill_fix(rule, model, prof),
    }
    if clip_id is not None:
        out["clip_id"] = clip_id
    if recommended_model:
        out["recommended_model"] = recommended_model
    for k, v in extra.items():
        if v is not None:
            out[k] = v
    return out


# ---------------------------------------------------------------------
# per-cut checks
# ---------------------------------------------------------------------

def _known_failure_ids(prof: dict, rule: str) -> list[str]:
    out = []
    for m in prof.get("known_failure_modes") or []:
        if not isinstance(m, dict):
            continue
        if rule in (m.get("related_rules") or []):
            out.append(f"{m.get('id')} ({m.get('observed_on', 'observed')})")
    return out


def _check_cut(cut: dict, label: str, model: str, prof: dict, profiles: dict,
               is_multi: bool) -> list[dict]:
    """Return candidate dicts: {rule, detail, extras, recommended_model?}."""
    cands: list[dict] = []
    upgrade = _upgrade_model(model, prof, profiles)
    cap_duration = prof.get("max_duration_s")
    cap_subjects = prof.get("max_independent_subjects")
    cap_words = prof.get("prompt_word_cap")
    cap_res = prof.get("max_resolution_rank")
    if cap_res is None:
        cap_res = _resolution_rank(prof.get("max_resolution"))

    # 1) duration (duration_s or the Flow clip length requested)
    dur, dur_key = _duration_s(cut)
    if dur is not None and cap_duration is not None and dur > cap_duration + 1e-9:
        cands.append({
            "rule": "model_duration_exceeded",
            "detail": (f"{dur_key}={dur:g}s exceeds {model} max_duration_s="
                       f"{cap_duration}s"),
            "duration_s": dur, "max_duration_s": cap_duration,
            "recommended_model": model,
        })

    # 2) resolution ceiling (only when the cut declares one)
    res_rank, res_key, res_raw = _declared_resolution(cut)
    if res_rank is not None and cap_res is not None and res_rank > cap_res:
        cands.append({
            "rule": "model_resolution_exceeded",
            "detail": (f"{res_key}={res_raw!r} ({res_rank}p) exceeds {model} "
                       f"max_resolution={prof.get('max_resolution')}"),
            "resolution": res_raw, "max_resolution": prof.get("max_resolution"),
            "recommended_model": upgrade,
        })

    # 3) independent subject count
    subs, subs_key = _independent_subjects(cut)
    if subs is not None and cap_subjects is not None and subs > cap_subjects:
        kfms = _known_failure_ids(prof, "model_subject_count_exceeded")
        cands.append({
            "rule": "model_subject_count_exceeded",
            "detail": (f"{subs_key} -> {subs} independent subjects exceeds "
                       f"{model} max_independent_subjects={cap_subjects}"
                       + (f" — known failure mode: {'; '.join(kfms)}"
                          if kfms else "")),
            "independent_subjects": subs,
            "max_independent_subjects": cap_subjects,
            "recommended_model": upgrade,
        })

    # 4) fast-action / combat / rapid-hands cues
    cues = _fast_action_cues(cut)
    if cues:
        kfms = _known_failure_ids(prof, "model_fast_action_risk")
        cands.append({
            "rule": "model_fast_action_risk",
            "detail": (f"fast-action cues ({', '.join(cues[:4])}"
                       f"{' …' if len(cues) > 4 else ''}) on {model} "
                       f"(fast_action_risk={prof.get('fast_action_risk')}) — "
                       "rapid combat/hands/feet/occlusion cause morphing"
                       + (f" — known failure mode: {'; '.join(kfms)}"
                          if kfms else "")),
            "cues": cues[:8],
            "fast_action_risk": prof.get("fast_action_risk"),
            "recommended_model": upgrade,
        })

    # 5) strict prop count without an I2V anchor
    if _strict_prop_count(cut) and not _has_anchor(cut):
        cons = prof.get("prop_count_conservation")
        if cons != "strong":
            cands.append({
                "rule": "model_prop_conservation_risk",
                "detail": (f"strict_prop_count requested without an I2V/anchor "
                           f"seed — {model} prop_count_conservation={cons} "
                           "(extra props can spawn on tracking cuts)"),
                "prop_count_conservation": cons,
                "recommended_model": model,
            })

    # 6) prompt density
    words = _prompt_words(cut)
    if words is not None and cap_words is not None and words > cap_words:
        cands.append({
            "rule": "model_prompt_overloaded",
            "detail": (f"prompt is {words} words > {model} prompt cap "
                       f"{cap_words} (prompt_density_limit="
                       f"{prof.get('prompt_density_limit')}) — overloaded "
                       "prompts get averaged"),
            "prompt_words": words, "prompt_word_cap": cap_words,
            "recommended_model": model,
        })

    # 7) cross-clip identity on a multi-cut plan without an anchor
    if is_multi and prof.get("cross_clip_identity") in ("none", "unknown") \
            and not _has_anchor(cut):
        cands.append({
            "rule": "model_cross_clip_identity_risk",
            "detail": (f"multi-cut plan but this cut has no I2V/anchor seed — "
                       f"{model} cross_clip_identity="
                       f"{prof.get('cross_clip_identity')} (identity drifts "
                       "between clips without an anchor reset)"),
            "cross_clip_identity": prof.get("cross_clip_identity"),
            "recommended_model": model,
        })

    return cands


# ---------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------

def check_model_fit(cuts=None, model: str = DEFAULT_MODEL,
                    options: dict | None = None,
                    profiles_path: str | Path | None = None) -> dict:
    """Check a cut plan against a model capability profile (0 paid calls).

    ``cuts``: cut list, ``{"cuts": [...]}`` plan dict, cut-plan JSON path —
    or ``None`` (or ``model="list"``) to list the supported models.
    ``model``: profile name from ``model_profiles.json``.
    """
    data = load_profiles(profiles_path)
    profiles: dict = data["profiles"]
    supported = supported_models(data)
    default_model = data.get("default_model", DEFAULT_MODEL)

    list_mode = cuts is None or (isinstance(model, str)
                                 and model.strip().lower() in ("list", "?", "__list__"))
    if list_mode:
        return {
            "schema": SCHEMA,
            "tool": TOOL,
            "mode": "profiles",
            "passed": True,
            "verdict": "list",
            "default_model": default_model,
            "supported_models": supported,
            "profiles": {name: _profile_summary(name, prof)
                         for name, prof in profiles.items()},
            "usage": ("model_fit_check(cuts, model='<name>') — cuts = cut list, "
                      "{'cuts': [...]} plan dict or cut-plan JSON path"),
            "limit": ("profile limits are declared best-known caps (see "
                      "evidence_status / provenance per model); model compliance "
                      "itself is human review"),
        }

    cut_list = _as_cut_list(cuts)
    if not isinstance(cut_list, list):
        raise ValueError("cuts did not resolve to a cut list (pass a cut list, "
                         "{'cuts': [...]} plan dict or cut-plan JSON path)")
    for idx, card in enumerate(cut_list):
        if not isinstance(card, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")

    # --- unknown model: fail-closed, lists the supported models ----------
    if model not in profiles:
        names = [m["model"] for m in supported]
        fix = RULES["model_profile_unknown"][1].format(
            supported_names=", ".join(names))
        issue = {
            "rule": "model_profile_unknown",
            "severity": "error",
            "detail": (f"unknown model profile {model!r} — supported: "
                       f"{', '.join(names)}"),
            "fix": fix,
            "supported_models": names,
        }
        return {
            "schema": SCHEMA,
            "tool": TOOL,
            "mode": "model_fit",
            "model": model,
            "passed": False,
            "verdict": "fail",
            "counts": {"cuts": len(cut_list), "errors": 1, "warnings": 0,
                       "overrides": 0},
            "checks": {CHECK_NAME: "error"},
            "errors": [issue],
            "supported_models": supported,
            "default_model": default_model,
            "recommended_model": default_model,
            "fix": fix,
            "limit": ("fail-closed: an unknown model name never silently falls "
                      "back — pick a supported profile or add one to "
                      "model_profiles.json"),
        }

    prof = profiles[model]
    is_multi = len(cut_list) > 1
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    state = "pass"
    per_cut: list[dict] = []

    def bump(st: str) -> None:
        nonlocal state
        if _STATE_RANK.get(st, 0) > _STATE_RANK.get(state, 0):
            state = st

    def emit(cand: dict, card: dict | None, label: str | None) -> None:
        policy = _policy(card or {}, options)
        rule = cand["rule"]
        sev = _rule_severity(rule, prof, policy)
        if sev == "off":
            return
        rec = cand.get("recommended_model")
        extra = {k: v for k, v in cand.items()
                 if k not in ("rule", "detail", "recommended_model")}
        reason = _override_reason(rule, policy)
        if reason:
            rec_ov = {"rule": rule, "reason": reason,
                      "detail": cand.get("detail", "")}
            if label is not None:
                rec_ov["clip_id"] = label
            overrides.append(rec_ov)
            bump("override")
            return
        issue = _make_issue(rule, sev, cand.get("detail", ""), model, prof,
                            label, recommended_model=rec, **extra)
        if sev == "error":
            errors.append(issue)
            bump("error")
        else:
            warnings.append(issue)
            bump("warning")

    # standing honesty warning for unverified vendor-cap profiles (muse-video)
    if prof.get("provenance") == "unverified_vendor_cap":
        up = prof.get("unverified_fields") or []
        emit({
            "rule": "model_profile_unverified",
            "detail": (f"profile '{model}' is a conservative baseline "
                       f"(provenance=unverified_vendor_cap; underlying model "
                       "undisclosed) — a pass below only means the plan fits the "
                       f"conservative envelope, not that the model was measured"
                       + (f" (unverified fields: {', '.join(up)})" if up else "")),
            "recommended_model": model,
        }, None, None)

    for idx, card in enumerate(cut_list):
        label = _cut_label(card, idx)
        for cand in _check_cut(card, label, model, prof, profiles, is_multi):
            emit(cand, card, label)
        dur, _k = _duration_s(card)
        subs, _sk = _independent_subjects(card)
        per_cut.append({
            "clip_id": label,
            "duration_s": dur,
            "independent_subjects": subs,
            "prompt_words": _prompt_words(card),
            "has_anchor": _has_anchor(card),
            "strict_prop_count": _strict_prop_count(card),
            "fast_action_cues": _fast_action_cues(card)[:8],
        })

    passed = not errors
    # recommended_model: first issue that asks to move to a different model
    rec_model = model
    for bucket in (errors, warnings):
        for issue in bucket:
            rm = issue.get("recommended_model")
            if rm and rm != model:
                rec_model = rm
                break
        if rec_model != model:
            break

    if errors:
        top_fix = errors[0]["fix"]
    elif warnings:
        top_fix = warnings[0]["fix"]
    else:
        top_fix = (f"no change needed — the plan fits {model} within the declared "
                   "profile limits")

    summary = _profile_summary(model, prof)
    out = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "model_fit",
        "model": model,
        "passed": passed,
        "verdict": "pass" if passed else "fail",
        "counts": {"cuts": len(cut_list), "errors": len(errors),
                   "warnings": len(warnings), "overrides": len(overrides)},
        "checks": {CHECK_NAME: state},
        "profile": summary,
        "recommended_model": rec_model,
        "fix": top_fix,
        "metrics": {
            "model": model,
            "evidence_status": prof.get("evidence_status"),
            "provenance": prof.get("provenance"),
            "profile_verified": prof.get("evidence_status") == "measured_reviewed",
            "limits": {
                "max_resolution": prof.get("max_resolution"),
                "max_duration_s": prof.get("max_duration_s"),
                "max_independent_subjects": prof.get("max_independent_subjects"),
                "fast_action_risk": prof.get("fast_action_risk"),
                "prop_count_conservation": prof.get("prop_count_conservation"),
                "cross_clip_identity": prof.get("cross_clip_identity"),
                "prompt_density_limit": prof.get("prompt_density_limit"),
                "prompt_word_cap": prof.get("prompt_word_cap"),
            },
            "cuts": [c["clip_id"] for c in per_cut],
            "per_cut": per_cut,
        },
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    out["limit"] = ("model capability profile fit check (0 paid calls) — checks "
                    "the declared cut plan against model_profiles.json; whether "
                    "the model obeys the shot is human review, and "
                    "evidence_status/provenance say how verified the profile is")
    return out


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="model_profiles: model capability profile fit check "
                    "(0 paid calls)")
    parser.add_argument("path", nargs="?",
                        help="cut-plan JSON path (omit with --list)")
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help="profile name from model_profiles.json (default: generic)")
    parser.add_argument("--list", action="store_true", dest="list_models",
                        help="list the supported models with evidence status")
    parser.add_argument("--override", action="append", default=[],
                        metavar="RULE=REASON",
                        help="override a rule with a reason (repeatable)")
    args = parser.parse_args(argv)

    options = None
    if args.override:
        ov = {}
        for item in args.override:
            if "=" in item:
                k, v = item.split("=", 1)
                ov[k.strip()] = v.strip()
        options = {"overrides": ov}

    if args.list_models or not args.path:
        res = check_model_fit(None)
    else:
        res = check_model_fit(args.path, model=args.model, options=options)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
