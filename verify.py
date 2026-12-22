"""Two-stage verification helpers: compact verdicts, ``fix`` hints,
``did-you-mean`` suggestions, and the post-generation file gate.

The pipeline is three bands, in this order (see
``guides/compute-gen-verify-architecture.md``):

    [레포 계산]  declaration / schema / hard constraints / forbidden words
        -> ① pre_gen_check   (pre-gen code gate, 0 paid calls)
        -> generation        (Flow etc. — paid, stays outside this server)
        -> ② post_gen_check  (post-gen code gate, 0 paid calls)
        -> eyes / VLM        (only what the code gate could not settle)

This module holds the pure helpers — nothing here imports the MCP server
or calls a generator.  ``pipeline.py`` wires the helpers into the
``pre_gen_check`` / ``post_gen_check`` orchestration tools.

Compact rules (borrowed from Bndrwe/bob's compact ``part_json``):

- omit plain/empty values (``errors: []`` → omitted, count in ``counts``)
- drop duplicated arrays (``lint`` / ``issues`` → ``errors`` / ``warnings`` only)
- replace the 12 x 40-hex ``skill_packs`` map with ``packs_hash`` (12 hex)
- every kept error/warning carries ``fix`` (one-line edit hint) and, when
  the detail names an unknown value with its valid list, ``did_you_mean``.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

# ---------------------------------------------------------------------
# did-you-mean (edit distance) — port of bob's ``closest()``
# ---------------------------------------------------------------------


def levenshtein(a: str, b: str) -> int:
    """Plain Levenshtein edit distance (insert / delete / substitute = 1)."""
    a = str(a).lower()
    b = str(b).lower()
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def closest(word: str, candidates) -> str | None:
    """Closest candidate within the bob threshold ``max(1, len//3 + 1)``.

    Returns None when nothing is close enough or the word is already an
    exact candidate.
    """
    cands = [str(c) for c in candidates]
    if str(word) in cands:
        return None
    limit = max(1, len(str(word)) // 3 + 1)
    best = None
    best_d = None
    for cand in cands:
        d = levenshtein(word, cand)
        if best_d is None or d < best_d:
            best, best_d = cand, d
    if best is None or best_d is None or best_d > limit:
        return None
    return best


def did_you_mean(word: str, candidates) -> dict | None:
    """``{"input", "suggestion", "valid"}`` or None."""
    cands = [str(c) for c in candidates]
    if str(word) in cands:
        return None
    sug = closest(word, cands)
    if sug is None:
        return None
    return {"input": str(word), "suggestion": sug, "valid": cands}


def did_you_mean_message(word: str, candidates, label: str = "value") -> str | None:
    """``unknown preset 'x'; did you mean 'y'? (valid: a, b, c)`` or None."""
    dym = did_you_mean(word, candidates)
    if not dym:
        return None
    return (f"unknown {label} '{dym['input']}'; did you mean "
            f"'{dym['suggestion']}'? (valid: {', '.join(dym['valid'])})")


_UNKNOWN_WORD_RE = re.compile(r"unknown\s+[^'\"\n]*['\"]([^'\"]+)['\"]")
_KNOWN_PAREN_RE = re.compile(r"(?:known|valid):\s*([^)\n]+)")
_KNOWN_LIST_RE = re.compile(r"known=\[(.*?)\]")


def did_you_mean_from_detail(detail: str) -> str | None:
    """Extract ``unknown <kind> '<word>' (known: ...)`` from an engine detail
    string and return the closest valid value (or None).

    Engines (vector_layers, action_blocking, choreo) already list the valid
    values in the detail; this turns that list into a one-word suggestion.
    """
    if not detail:
        return None
    m = _UNKNOWN_WORD_RE.search(detail)
    if not m:
        return None
    word = m.group(1)
    cands: list[str] = []
    pm = _KNOWN_PAREN_RE.search(detail)
    if pm:
        cands = [c.strip().strip("'\"") for c in pm.group(1).split(",")]
    else:
        lm = _KNOWN_LIST_RE.search(detail)
        if lm:
            cands = [c.strip().strip("'\"") for c in lm.group(1).split(",")]
    cands = [c for c in cands if c]
    if not cands:
        return None
    return closest(word, cands)


# ---------------------------------------------------------------------
# trace/1 packs hash (compact replacement for the 12 x 40-hex map)
# ---------------------------------------------------------------------


def packs_hash(pins: dict | None) -> str | None:
    """First 12 hex of sha256 over ``repo@commit`` lines (sorted)."""
    if not isinstance(pins, dict) or not pins:
        return None
    body = "\n".join(f"{k}@{str(v).lower()}"
                     for k, v in sorted(pins.items()))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------
# fix hints — one-line edit advice keyed by rule name
# ---------------------------------------------------------------------

#: Rules that are common enough to get a hand-written fix line.  Unknown
#: rules fall back to suffix heuristics below.
FIXES: dict[str, str] = {
    # --- trace/1 -----------------------------------------------------
    "trace_id_missing":
        "add `trace_id: beat:<slug>>shot:<slug>>dsl:<slug>` "
        "(or pass beat/shot/dsl_slug to prepare_shot)",
    "trace_id":
        "add trace_id (beat>shot>dsl slugs) so every stage joins — see trace_id_missing",
    "trace_id_format":
        "trace_id must be `<stage>:<slug>` parts joined by `>` with stage "
        "order beat>shot>dsl>frame>check and slug [a-z0-9_-]+",
    "trace_id_order":
        "reorder trace_id stages to beat>shot>dsl>frame>check",
    # --- skill_packs -------------------------------------------------
    "skill_packs_missing":
        "add `skill_packs: choreo@<40-hex>, ...` (prepare_shot/stillgen_compile "
        "fill the 12 local repo pins by default)",
    "skill_packs_format":
        "skill_packs must be `name@<40-hex>` entries separated by commas",
    "skill_packs_unknown":
        "use one of the 12 known pack names (choreo, stillframe, canvaslint, "
        "framecheck, stillgen + 7 skill packs)",
    # --- stillgen declaration / Canvaslint --------------------------
    "five_field_missing":
        "add the missing field line (subject / action / setting / style / lighting)",
    "five_field_empty":
        "fill the declared field with at least one concrete word",
    "five_field_order":
        "declare the fields in order: subject -> action -> setting -> style -> lighting",
    "negative_missing":
        "add a `negative:` line listing what must not appear (e.g. watermark, text)",
    "negative_empty":
        "put at least one term after `negative:`",
    "metadata_missing":
        "add metadata lines model/seed/sampler/steps/guidance (never invented)",
    "metadata_value":
        "use a numeric/plain value for the metadata line (see detail)",
    "metadata_empty":
        "fill the metadata field with its value",
    "condition_conflict":
        "set `condition_conflict: none` or declare which condition wins",
    "condition_conflict_axes":
        "resolve the conflicting condition axes (declare one winner)",
    "duplicate_field":
        "remove the duplicate line — the first declaration wins",
    "weight_syntax":
        "character weights are 0..1 numbers (e.g. confidence: 0.8)",
    "weight_excessive":
        "keep each character weight within 0..1",
    "palette_shares":
        "palette shares must sum to 1.0 (±0.01) — rescale the shares",
    "palette_present":
        "declare 3-4 palette entries (name/hex/share/colorspace)",
    "palette_colorspace":
        "use colorspace srgb on every palette entry",
    "palette_hex":
        "palette hex must be #RRGGBB",
    "total_score":
        "total score must stay within the declared 0..1 range",
    "ab_single_variable":
        "change exactly one variable per A/B comparison",
    # --- I2V anchor / beat window -----------------------------------
    "i2v_start_frame_missing":
        "add `start_frame: <path-or-url>` (stillgen first frame; pin it via "
        "Flow Frames/Ingredients instead of text-only T2V)",
    "i2v_start_frame_empty":
        "fill `start_frame:` with the first-frame path or URL",
    "i2v_start_frame_format":
        "start_frame must be a path/URL string or {ref, prompt}",
    "i2v_character_refs_missing":
        "add `character_refs: [\"sheet1.png\", \"sheet2.png\"]` (identity refs)",
    "i2v_character_refs_empty":
        "list at least one character sheet / identity reference",
    "i2v_character_refs_format":
        "character_refs must be a list of path/URL strings",
    "i2v_t2v_blocked":
        "text-only T2V is blocked: add start_frame + character_refs (I2V anchor)",
    "i2v_mode":
        "set `generation_mode: i2v` and declare start_frame + character_refs",
    "beat_window_missing":
        "add `beat_window: [start_s, end_s]` (1.5-3.5 s effective beat)",
    "beat_window_format":
        "beat_window must be [start_s, end_s] (or {start_s, end_s})",
    "beat_window_range":
        "beat_window must stay within 0.5-8.0 s (1.0-4.0 s warns)",
    "beat_window_length":
        "keep the beat window 1.5-3.5 s (outside 1.0-4.0 s warns)",
    "beat_window_bounds":
        "beat_window must start before it ends and stay inside the clip",
    # --- vector layers ----------------------------------------------
    "vector_cycle_divergence":
        "lower coupling gains so the cycle sum|gain| <= 1, or drop one edge",
    "coupling_cycle_divergence":
        "lower coupling gains so the cycle sum|gain| <= 1, or drop one edge",
    "background_depth_order":
        "make background layer depths increasing (near < mid < far)",
    "background_parallax_sign":
        "background parallax must be opposite to camera velocity (negative k)",
    "background_parallax_depth_monotone":
        "give nearer layers larger |parallax| than farther layers",
    "camera_axis_side_conflict":
        "set the same axis_side (+1 or -1) for subject and camera",
    "camera_axis_side_fixed":
        "pick one axis_side and keep it for the whole shot",
    "style_anchor_radius_exceeded":
        "reduce style.anchor_radius to <= 0.5",
    "style_anchor_missing":
        "declare the style anchor (style.anchor_radius / anchor colour)",
    "double_count":
        "keep exactly one reference frame: emit subject OR camera absolute motion, not both",
    "dial_unknown":
        "use one of the valid dials (realistic, cinematic, cartoon)",
    "coupling_channel_unknown":
        "use a declared channel name for the coupling (see detail)",
    "coupling_transfer_unknown":
        "use a supported transfer: linear, saturating, impulse_decay, spring, hold_step",
    "layer_unknown":
        "use a declared layer name (see detail)",
    # --- action blocking --------------------------------------------
    "blocking_prompt_physics_causation":
        "rewrite as [contact part -> force direction -> collapse/avoid pose] "
        "(result-only knockdowns are blocked)",
    "blocking_prompt_melee_range":
        "declare the contact distance (0.5-1.0 m) for melee/blade/kick actions",
    "blocking_prompt_friendly_fire":
        "state ally/enemy targets clearly; an ally-facing swing reads as friendly fire",
    "blocking_prompt_offhand":
        "pin the off-hand (two-handed grip / tucked at chest) when shooting",
    "blocking_prompt_exaggeration":
        "remove exaggeration triggers (sparks, spinning brass casing, bright muzzle flash)",
    "blocking_prompt_weave":
        "declare the crossing movement in movements[] (path, t_start, t_end)",
    "blocking_prompt_depth_plane":
        "put the action on one shared depth plane; avoid 2D front/back split wording",
    "blocking_physics_causation":
        "add causation {contact_part, force_dir, collapse} to the action",
    "blocking_melee_range":
        "set contact.distance_m within 0.5-1.0 m for melee actions",
    "blocking_offhand_unpinned":
        "add an off_hand pin (e.g. 'off-hand tucked at chest') for shooters",
    "blocking_figure_lock":
        "give every cast entry a lane (left/center/right) or at [x,z], plus facing",
    "blocking_lane_collision":
        "assign different lanes/zones to cast members (no two in one lane)",
    "blocking_faction_contrast":
        "give ally and enemy different silhouettes/colours",
    "blocking_friendly_fire":
        "ally actions must not target an ally; swap the target to an enemy",
    "blocking_target_unknown":
        "use a cast id declared in cast[] as the action target/actor",
    "blocking_move_unannounced":
        "declare the movement in movements[] (path, t_start, t_end)",
    "blocking_layout_missing":
        "declare layout (3/4 diagonal, e.g. 'diagonal_3q')",
    "blocking_layout_plane_split":
        "stage actors on one depth plane instead of 2D front/back split",
    "blocking_exaggeration_trigger":
        "remove exaggeration triggers (sparks, bright muzzle flash, spinning casing)",
    "blocking_format":
        "check the blocking declaration shape (layout, cast[], actions[])",
    # --- stillframe --------------------------------------------------
    "object_in_frame":
        "move/resize the object inside the frame, or declare the crop in setting if intentional",
    "light_role_missing":
        "declare the missing light role (key/fill/rim) or accept the warning",
    "light_role_duplicate":
        "use one light per role",
    "object_overlap":
        "separate overlapping objects or declare the occlusion in setting",
    "object_size":
        "resize the object to the declared scale",
    "object_occupancy":
        "reduce the object's screen occupancy",
    "total_occupancy":
        "rebalance subject+object occupancy",
    "count_consistency":
        "make the declared subject count match the wording",
    "subject_declaration":
        "declare the subject line",
    "action_declaration":
        "declare the action line",
    "fields_present":
        "declare all 5 fields: subject, action, setting, style, lighting",
    "fields_order":
        "order the fields subject -> action -> setting -> style -> lighting",
    "palette_sum":
        "palette shares must sum to 1.0",
    "depth_order":
        "fix the declared depth order (near object in front)",
    "intent_declared":
        "declare the directing intent",
    # --- stillgen ----------------------------------------------------
    "field_subject": "declare the `subject:` line",
    "field_action": "declare the `action:` line",
    "field_setting": "declare the `setting:` line",
    "field_style": "declare the `style:` line",
    "field_lighting": "declare the `lighting:` line",
    "character_id":
        "add character_lock.character_id (unique id for the locked character)",
    "forbidden_changes":
        "add character_lock.forbidden_changes (e.g. 'extra fingers')",
    "reference_image":
        "add at least one reference image entry {role, ref, priority}",
    "reference_roles":
        "use valid reference roles (identity, costume, prop, ...)",
    "joints_present":
        "declare skeleton joints as {name: [x, y]}",
    "joints_in_frame":
        "move skeleton joints inside [0,1]x[0,1] frame coordinates",
    "edges_resolve":
        "skeleton edges must name declared joints",
    "edges_nonzero":
        "skeleton edges need distinct endpoints",
    "contacts_resolve":
        "skeleton contacts must name declared joints",
    "bone_ratio":
        "fix the bone-length ratio inside the skeleton",
    "condition_strength":
        "keep condition strength within 0..1",
    # --- choreo timeline / timeline_compile -------------------------
    "entity_time_rate":
        "entity_time rate must be >= 0 (0 = freeze, >1 = accelerate)",
    "entity_time_color":
        "use a valid entity_time color (full, desaturated, monochrome)",
    "entity_time_release":
        "release_on_contact must name an entity in the same segment",
    "transition_enum":
        "use a defined transition (hard_cut, match_cut, j_cut, l_cut, whip_pan, action_cut)",
    "segment_time":
        "segments need t_start < t_end and must not overlap/leave gaps",
    "segment_overlap":
        "make timeline segments contiguous without overlap",
    "camera_numeric":
        "camera lens_mm must be a number (e.g. 35)",
    "future_knowledge":
        "do not narrate events the character cannot know yet",
    "law_cannot_violated":
        "respect the declared world law (see detail)",
    "law_ref_missing":
        "reference an existing world law id",
    "law_ref_unknown":
        "use a declared world law id",
    "voice_undeclared":
        "declare the speaker's voice before a line",
    "sentence_too_long":
        "split the sentence (one action per sentence)",
    "vague_adjective":
        "replace the vague adjective with a measurable detail",
    "background_horizon_range":
        "keep the background horizon within 0..1 (horizon_y)",
    "subject_camera_confusion":
        "state subject motion and camera motion separately",
    "clamped_to_short_segment":
        "shorten anticipation/strike values to fit the segment length",
    # --- Framecheck (post-gen) --------------------------------------
    "palette_mismatch":
        "readjust the palette in the prompt or declare the observed palette; "
        "see suggestions[].target=palette",
    "dimensions_mismatch":
        "regenerate at the declared dimensions (or update review_spec.dimensions)",
    "black_frame":
        "the frame is (nearly) all black — check generator output / lighting before review",
    "video_stream_missing":
        "output has no video stream — re-export the clip",
    "audio_stream_missing":
        "output has no audio stream — include audio or set require_audio=False",
    "audio_silent":
        "audio track is silent — check the generation audio or add sound",
    "duration_out_of_range":
        "trim the clip to the declared beat window (see post_edit_concat)",
    "file_missing":
        "generate the frame first or fix the path",
    "file_empty":
        "the file is 0 bytes — re-export it",
    "file_unreadable":
        "re-export the frame as PNG/JPEG/WebP",
    "frame_size_mixed":
        "all frames of one sequence must share the same dimensions",
    "video_time":
        "flicker/drift detected between frames — regenerate or stabilise the shot",
    "contact":
        "declared contact proxy missing — check the colour masks or review by eye",
    "penetration":
        "attack colour intrudes into the torso bbox — reduce penetration or re-stage",
    "formation":
        "formation slots are not occupied as declared — re-stage",
}


def fix_for(rule: str | None, detail: str = "", stage: str | None = None) -> str | None:
    """One-line edit hint for a rule (hand-written table + suffix fallback)."""
    if not rule:
        return None
    r = str(rule)
    if r in FIXES:
        return FIXES[r]
    # blocking_*_prompt_* aliases and prefix families
    if r.startswith("blocking_prompt_"):
        alt = "blocking_" + r[len("blocking_prompt_"):]
        if alt in FIXES:
            return FIXES[alt]
    if r.endswith("_missing"):
        return f"add the missing '{r[:-len('_missing')]}' field/declaration (see detail)"
    if r.endswith("_empty"):
        return f"fill the '{r[:-len('_empty')]}' field with a concrete value (see detail)"
    if r.endswith("_format"):
        return f"fix the '{r[:-len('_format')]}' value format (see detail)"
    if r.endswith("_unknown"):
        return f"use one of the valid '{r[:-len('_unknown')]}' values listed in detail"
    if r.endswith("_exceeded"):
        return "reduce the value below the declared limit (see detail)"
    if r.endswith("_conflict"):
        return "resolve the conflicting declarations (see detail)"
    if r.endswith("_invalid"):
        return "replace the invalid value with a valid one (see detail)"
    return None


# ---------------------------------------------------------------------
# compact issue / verdict builders
# ---------------------------------------------------------------------


def compact_issue(item, stage: str | None = None) -> dict:
    """One compact error/warning dict: stage + severity + rule + detail +
    line (violation coordinate, when the engine gave one) + fix +
    did_you_mean."""
    if isinstance(item, str):
        item = {"detail": item}
    if not isinstance(item, dict):
        item = {"detail": str(item)}
    out: dict = {}
    if stage:
        out["stage"] = stage
    sev = item.get("severity")
    if sev:
        out["severity"] = sev
    rule = item.get("rule")
    if rule:
        out["rule"] = rule
    if item.get("line") is not None:
        out["line"] = item["line"]
    detail = item.get("detail")
    if detail:
        out["detail"] = detail
    dym = did_you_mean_from_detail(detail or "")
    if dym:
        out["did_you_mean"] = dym
    fx = fix_for(rule, detail or "", stage)
    if fx:
        out["fix"] = fx
    elif dym:
        out["fix"] = f"use the closest valid value '{dym}' (did you mean)"
    return out


def compact_verdict(verdict: dict, stage: str | None = None) -> dict:
    """Compact a verdict/1 dict (Canvaslint / stillgen / stillframe).

    Drops the duplicated ``lint[]`` / ``issues[]`` arrays (only failures
    stay, as ``errors`` / ``warnings``), replaces ``skill_packs`` (12 x
    40-hex) with ``packs_hash`` + count, and adds ``fix`` /
    ``did_you_mean`` to every kept issue.  Empty arrays are omitted; the
    counts live in ``counts``.  The full verdict is always reachable from
    the engine/repo wrapper with ``full=True``.
    """
    if not isinstance(verdict, dict):
        return verdict
    out: dict = {
        "schema": verdict.get("schema"),
        "tool": verdict.get("tool"),
        "passed": verdict.get("passed"),
    }
    if "dial" in verdict:
        out["dial"] = verdict["dial"]
    errs = [compact_issue(i, stage) for i in (verdict.get("errors") or [])]
    warns = [compact_issue(i, stage) for i in (verdict.get("warnings") or [])]
    if errs:
        out["errors"] = errs
    if warns:
        out["warnings"] = warns
    out["counts"] = {"errors": len(errs), "warnings": len(warns)}
    for key in ("trace_id", "content_hash"):
        if verdict.get(key) is not None:
            out[key] = verdict[key]
    pins = verdict.get("skill_packs")
    if isinstance(pins, dict):
        out["packs_hash"] = packs_hash(pins)
        out["skill_packs_count"] = len(pins)
    # small structured summaries that carry information (drop None)
    for key in ("changed_fields", "i2v_anchor", "vector_layers",
                "edge_count", "cycle_count"):
        if key in verdict and verdict[key] is not None:
            out[key] = verdict[key]
    if isinstance(verdict.get("error"), str):      # engine parse errors
        out["error"] = verdict["error"]
    return out


# ---------------------------------------------------------------------
# forbidden words (pre-gen gate)
# ---------------------------------------------------------------------

#: Placeholder / unfinished text that must never reach a paid generator.
FORBIDDEN_PLACEHOLDERS = ("todo", "tbd", "fixme", "placeholder", "lorem ipsum")


def scan_forbidden(text: str, words=None) -> list[dict]:
    """Case-insensitive whole-word scan → [{word, count, positions}]."""
    if not text:
        return []
    hits: list[dict] = []
    for word in (words or FORBIDDEN_PLACEHOLDERS):
        w = str(word).strip()
        if not w:
            continue
        pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(w) + r"(?![A-Za-z0-9_])",
                         re.IGNORECASE)
        positions = [m.start() for m in pat.finditer(text)]
        if positions:
            hits.append({"word": w, "count": len(positions),
                         "positions": positions[:8]})
    return hits


# ---------------------------------------------------------------------
# post-gen file gate (0-cost: PIL histogram + ffprobe / ffmpeg)
# ---------------------------------------------------------------------

_BLACK_LUMA = 16.0
_BLACK_RATIO = 0.98
_SILENCE_DB = -50.0


def _tool(name: str) -> str | None:
    if os.path.sep in name or (os.path.altsep and os.path.altsep in name):
        return name if Path(name).is_file() else None
    return shutil.which(name)


def check_image_file(path: str, *, width: int | None = None,
                     height: int | None = None,
                     black_luma: float = _BLACK_LUMA,
                     black_ratio: float = _BLACK_RATIO) -> dict:
    """Lightweight 0-cost image file gate: exists, decodes, size, black frame.

    Uses Pillow (already a Framecheck dependency).  Black frame = share of
    pixels with luma <= ``black_luma`` >= ``black_ratio``.
    """
    p = Path(str(path))
    out: dict = {"path": str(path), "exists": p.is_file()}
    if not out["exists"]:
        out.update({"ok": False, "error": "file_missing"})
        return out
    out["bytes"] = p.stat().st_size
    if out["bytes"] == 0:
        out.update({"ok": False, "error": "file_empty"})
        return out
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - Pillow is a dependency
        out.update({"ok": True, "decoded": False,
                    "note": "Pillow not installed; image decode skipped"})
        return out
    try:
        with Image.open(p) as im:
            im.load()
            out["format"] = im.format
            out["mode"] = im.mode
            out["width"], out["height"] = im.size
            gray = im.convert("L")
            hist = gray.histogram()
            total = sum(hist) or 1
            dark = sum(hist[: int(black_luma) + 1])
            out["black_ratio"] = round(dark / total, 6)
            out["mean_luma"] = round(
                sum(i * c for i, c in enumerate(hist)) / total, 3)
    except Exception as exc:
        out.update({"ok": False, "error": "file_unreadable",
                    "detail": str(exc)[:200]})
        return out
    errors: list[str] = []
    if width is not None and out["width"] != int(width):
        errors.append("dimensions_mismatch")
    if height is not None and out["height"] != int(height):
        errors.append("dimensions_mismatch")
    if out["black_ratio"] >= black_ratio:
        errors.append("black_frame")
    out["errors"] = sorted(set(errors))
    out["ok"] = not out["errors"]
    out["checks"] = {
        "exists": True, "decoded": True,
        "dimensions": "dimensions_mismatch" not in errors,
        "not_black": "black_frame" not in errors,
    }
    return out


def probe_video(path: str, ffprobe: str = "ffprobe") -> dict:
    """ffprobe JSON summary: duration, size, streams.  No ffprobe -> available
    False (the gate reports it as a skipped check, never invents values)."""
    p = Path(str(path))
    out: dict = {"path": str(path), "exists": p.is_file()}
    if not out["exists"]:
        out.update({"available": True, "ok": False, "error": "file_missing"})
        return out
    out["bytes"] = p.stat().st_size
    exe = _tool(ffprobe)
    if not exe:
        out.update({"available": False, "ok": None,
                    "note": "ffprobe not found; duration/audio checks skipped"})
        return out
    try:
        proc = subprocess.run(
            [exe, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(p)],
            capture_output=True, text=True, timeout=60)
    except Exception as exc:
        out.update({"available": False, "ok": None,
                    "note": f"ffprobe failed: {str(exc)[:120]}"})
        return out
    if proc.returncode != 0:
        out.update({"available": True, "ok": False,
                    "error": "file_unreadable",
                    "detail": (proc.stderr or "").strip()[:200]})
        return out
    try:
        import json as _json
        data = _json.loads(proc.stdout or "{}")
    except Exception:
        out.update({"available": True, "ok": False, "error": "file_unreadable"})
        return out
    out["available"] = True
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    try:
        out["duration_s"] = round(float(fmt.get("duration")), 3)
    except (TypeError, ValueError):
        out["duration_s"] = None
    out["format_name"] = fmt.get("format_name")
    v = next((s for s in streams
              if s.get("codec_type") == "video"), None)
    a = next((s for s in streams
              if s.get("codec_type") == "audio"), None)
    out["has_video"] = v is not None
    out["has_audio"] = a is not None
    if v is not None:
        out["video"] = {
            "codec": v.get("codec_name"),
            "width": v.get("width"),
            "height": v.get("height"),
            "fps": v.get("r_frame_rate"),
            "pix_fmt": v.get("pix_fmt"),
        }
    if a is not None:
        out["audio"] = {
            "codec": a.get("codec_name"),
            "sample_rate": a.get("sample_rate"),
            "channels": a.get("channels"),
        }
    out["ok"] = True
    return out


def measure_volume(path: str, ffmpeg: str = "ffmpeg") -> dict:
    """ffmpeg volumedetect → mean/max volume in dB (available False if no
    ffmpeg).  Used for the silence ("무음") check."""
    exe = _tool(ffmpeg)
    if not exe:
        return {"available": False,
                "note": "ffmpeg not found; silence check skipped"}
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", "-nostats", "-i", str(path),
             "-map", "0:a:0?", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120)
    except Exception as exc:
        return {"available": False,
                "note": f"ffmpeg failed: {str(exc)[:120]}"}
    mean = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", proc.stderr or "")
    peak = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", proc.stderr or "")
    if not mean:
        return {"available": True, "measured": False,
                "note": "no audio samples to measure"}
    return {
        "available": True,
        "measured": True,
        "mean_db": float(mean.group(1)),
        "max_db": float(peak.group(1)) if peak else None,
    }
