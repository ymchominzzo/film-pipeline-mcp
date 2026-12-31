"""film-pipeline orchestration layer (pure Python, no ``mcp`` import).

This is the layer the MCP server in ``server.py`` exposes.  Everything
here can be imported, called and tested without the ``mcp`` package
installed:

    prepare_shot(...)   Flow front-end: beat/shot/declaration -> compiled
                        prompt fragments, canonical palette and the
                        post-generation review spec, tied together by a
                        trace/1 id, content_hash and skill-pack commits.
                        Compact by default (failures only with fix /
                        did_you_mean, packs_hash instead of the 12-pin map);
                        full=True returns the original full shot-pack/1.
    pre_gen_check(...)  ① 0-cost pre-generation gate: prepare_shot +
                        forbidden-word scan -> gate/1 go/no-go.
    post_gen_check(...) ② 0-cost post-generation gate: file/format/black
                        frame/ffprobe/audio gate + measurable Framecheck
                        proxies -> gate/1, remaining items human_review.
    review_output(...)  Flow back-end: generated frame(s) + review spec ->
                        Framecheck measurements, human_review list and
                        inverse edit suggestions.
    engine wrappers     canvaslint_lint, stillframe_evaluate, stillgen_compile,
                        motion_eval (per-session state), framecheck_* ...
    skills_index / skill_get  index over the SKILL.md files of the 7 skill packs.

What the pipeline does NOT do, stated plainly:
- It never calls a generation model or Google Flow.  Flow stays outside.
- Passing a stage means the declaration/measurement is complete and
  self-consistent.  Whether a model obeys it, and anything aesthetic,
  is ``human_review`` territory (returned explicitly).
- No automatic regeneration loop.  Framecheck's inverse suggestions are
  directional only; a human or agent applies them.

Trace/1 shape carried across the stages:

    trace_id      beat:<slug>>shot:<slug>>dsl:<slug>  (then >frame: >check:)
    content_hash  first 12 hex of sha256 over the whitespace-normalised
                  Canvaslint declaration text (same rule as Canvaslint and
                  stillgen; asserted equal in tests)
    skill_packs   {repo: 40-hex commit} for all 12 repos, read from the
                  local checkouts' git HEAD by loader.repo_pins()
"""
from __future__ import annotations

import copy
import json
import math
import re
import shlex
import shutil
import subprocess
import threading
from pathlib import Path

import action_physics
import clip_gate
import hangul_visemes
import identity_gate
import loader
import model_profiles
import motion_qa
import overlap_match
import skills_index as _skills
import verify
import video_audit

__all__ = [
    "prepare_shot", "review_output", "post_edit_concat", "trim_beat_clips",
    "pre_gen_check", "post_gen_check", "clip_gate_check",
    "pregen_declaration_check", "model_fit_check", "action_physics_check",
    "clip_gate_check_cards", "video_audit_check", "motion_qa_check",
    "match_overlap_frame_check", "extract_overlap_seed_check",
    "hangul_viseme_prompt_check", "identity_gate_check",
    "compact_verdict", "packs_hash",
    "normalize_beat_window",
    "skills_index", "skill_get",
    "build_trace_id", "validate_trace_id",
    "canvaslint_lint", "canvaslint_lint_file", "canvaslint_compare_ab",
    "stillframe_check", "stillframe_evaluate", "stillframe_palette",
    "stillgen_compile", "stillgen_validate", "stillgen_extract_style",
    "motion_eval", "motion_check", "motion_inspect", "motion_tx",
    "motion_export", "motion_prompt_compile", "motion_timeline_compile",
    "motion_video_extract",
    "motion_vector_presets", "motion_vector_lint", "motion_vector_eval",
    "motion_vector_compile",
    "framecheck_palette", "framecheck_dimensions", "framecheck_label",
    "framecheck_text", "framecheck_ocr", "framecheck_drift",
    "framecheck_contact", "framecheck_penetration", "framecheck_formation",
    "framecheck_motion", "framecheck_video_time",
    "framecheck_vector_layers",
    "framecheck_freeze_proxy", "framecheck_speed_contrast_proxy",
    "framecheck_entity_time",
    "session_ids", "reset_sessions", "repo_pins",
]

_TRACE_SLUG_RE = re.compile(r"^[a-z0-9_-]+$")

_HUMAN_REVIEW_ALWAYS = [
    "측정은 픽셀에서 가능한 부분만이다 — 생성 모델이 선언을 따랐는지는 보장·측정하지 않는다",
    "분위기·감정·상징·미학·구도 의도는 픽셀 판정 불가(사람 눈)",
    "접촉·관통·대형은 선언 색 마스크 프록시다 — 의미 인식/동일인물 증명이 아니다",
    "재생성 여부·수정량은 사람/에이전트 결정이다 (자동 재생성 루프 없음)",
]


# =====================================================================
# trace/1 helpers
# =====================================================================

def validate_trace_id(trace_id: str) -> bool:
    """Raise ValueError if ``trace_id`` is not a valid trace/1 chain."""
    loader.canvaslint().parse_trace_id(str(trace_id))
    return True


def build_trace_id(trace_id: str | None = None, beat: str | None = None,
                   shot: str | None = None, dsl: str | None = None) -> str | None:
    """Normalise an explicit trace_id, or compose one from beat/shot/dsl.

    Stages are fixed order beat > shot > dsl (frame/check are appended by
    later stages).  Returns None when nothing was supplied — Canvaslint
    then warns ``trace_id_missing`` instead of the pipeline inventing a
    slug.
    """
    if trace_id is not None and str(trace_id).strip():
        normalised = ">".join(seg.strip() for seg in str(trace_id).split(">"))
        validate_trace_id(normalised)  # raises ValueError with the reason
        return normalised
    parts: list[str] = []
    for stage, slug in (("beat", beat), ("shot", shot), ("dsl", dsl)):
        if slug is None or str(slug) == "":
            continue
        value = str(slug).strip()
        if not _TRACE_SLUG_RE.match(value):
            raise ValueError(
                f"{stage} slug '{slug}' must match [a-z0-9_-]+ "
                "(lowercase letters, digits, _ and -)"
            )
        parts.append(f"{stage}:{value}")
    return ">".join(parts) if parts else None


def repo_pins(refresh: bool = False) -> dict[str, str]:
    """Current commit pins for the 12 repos (same as loader.repo_pins)."""
    return loader.repo_pins(refresh=refresh)


# =====================================================================
# Canvaslint wrappers
# =====================================================================

def compact_verdict(verdict: dict, stage: str | None = None) -> dict:
    """Compact verdict/1 (errors/warnings only, ``packs_hash``, ``fix``)."""
    return verify.compact_verdict(verdict, stage)


def packs_hash(pins: dict | None) -> str | None:
    """12-hex hash of the skill-pack commit pins (compact trace/1 form)."""
    return verify.packs_hash(pins)


def canvaslint_lint(text: str, require_i2v: bool = False,
                    full: bool = False) -> dict:
    """Declaration lint of prompt/spec text (verdict/1 + trace fields).

    ``require_i2v=True`` makes missing start_frame / character_refs I2V
    anchors errors instead of warnings (Canvaslint 2026-12-20).

    Returns the compact verdict by default (failures only with ``fix`` /
    ``did_you_mean``, 12-pin ``skill_packs`` -> ``packs_hash``);
    ``full=True`` returns the untouched Canvaslint verdict/1.
    """
    verdict = loader.canvaslint().lint_text(text, require_i2v=require_i2v)
    return verdict if full else verify.compact_verdict(verdict, "canvaslint")


def canvaslint_lint_file(path: str, require_i2v: bool = False,
                         full: bool = False) -> dict:
    """Declaration lint of a file on disk (compact unless ``full=True``)."""
    verdict = loader.canvaslint().lint_file(path, require_i2v=require_i2v)
    return verdict if full else verify.compact_verdict(verdict, "canvaslint")


def canvaslint_compare_ab(a: dict, b: dict) -> dict:
    """A/B one-variable check over two metadata mappings."""
    return loader.canvaslint().compare_ab(a, b)


# =====================================================================
# Stillframe wrappers
# =====================================================================

def stillframe_check(dsl: str) -> dict:
    """Grammar/semantic check of a stillframe DSL declaration."""
    return loader.stillframe_engine().check(dsl)


def stillframe_evaluate(dsl: str) -> dict:
    """Declaration judgement of a stillframe DSL (verdict/1 + palette)."""
    return loader.stillframe_engine().evaluate(dsl)


def stillframe_palette(dsl: str) -> list:
    """Canonical palette [{name?, hex?, share, colorspace}] of a DSL."""
    return loader.stillframe_engine().canonical_palette(dsl)


# =====================================================================
# stillgen wrappers
# =====================================================================

def _resolve_packs(skill_packs: dict | None) -> dict[str, str]:
    """Explicit skill_packs, or the local commit pins when None."""
    if skill_packs is not None:
        return {str(k): str(v).lower() for k, v in dict(skill_packs).items()}
    return loader.repo_pins()


def stillgen_compile(dsl: str | None = None, character_lock: dict | None = None,
                     skeleton: dict | None = None,
                     negative: list[str] | None = None,
                     trace_id: str | None = None,
                     metadata: dict | None = None,
                     skill_packs: dict | None = None,
                     style_profile: dict | None = None,
                     style_mode: str = "fill",
                     vector_body: dict | None = None,
                     extraction: dict | None = None,
                     rearrange_ops: list | None = None,
                     full: bool = False) -> dict:
    """stillframe DSL -> stillgen request + Canvaslint text + review spec.

    Returns a bundle:
      request        compile_request output (prompt fragments, negative,
                     conditions, references, loss record in unsupported)
      canvaslint_text  label-line declaration for Canvaslint
      canvaslint     Canvaslint verdict of that text (trace_id/content_hash/
                     skill_packs echoed)
      framecheck_spec  stillgen export: declared_palette + dimensions +
                     trace_id for Framecheck after generation
      validate       stillgen validate_request verdict/1
      parse_unsupported  DSL lines stillgen's parser does not consume

    ``metadata`` takes model/seed/sampler/steps/guidance/condition_conflict.
    Missing metadata is NOT invented: it is left out of the declaration and
    Canvaslint reports it.  ``skill_packs`` defaults to the local repo
    commit pins (pass ``{}`` to omit the line).

    Compact by default: ``canvaslint`` / ``validate`` are compact verdicts,
    the 12-pin map collapses to ``packs_hash`` and ``canvaslint_text`` /
    ``metadata.skill_packs`` are omitted.  ``full=True`` restores the
    original bundle.
    """
    if dsl is None or not str(dsl).strip():
        raise ValueError("stillgen_compile needs a stillframe DSL string")
    sg = loader.stillgen()
    spec = sg.parse_spec(dsl)
    parse_unsupported = list(spec.get("unsupported") or [])
    if style_profile is not None:
        spec = sg.apply_style(spec, style_profile, mode=style_mode)
    pins = _resolve_packs(skill_packs)
    md = dict(metadata or {})
    if not md.get("skill_packs") and pins:
        md["skill_packs"] = pins
    request = sg.compile_request(
        spec, character_lock=character_lock, skeleton=skeleton,
        negative=negative, trace_id=trace_id, vector_body=vector_body,
        extraction=extraction, rearrange_ops=rearrange_ops,
    )
    text = sg.to_canvaslint_text(spec, request, md)
    fc_spec = sg.to_framecheck_spec(spec, trace_id=trace_id)
    lint = canvaslint_lint(text, full=True)
    validate = sg.validate_request(
        spec, character_lock=character_lock, skeleton=skeleton,
        trace_id=trace_id, skill_packs=md.get("skill_packs") or {},
        vector_body=vector_body, extraction=extraction,
    )
    bundle = {
        "schema": "stillgen-compile/1",
        "tool": "film-pipeline",
        "passed": bool(lint.get("passed")) and bool(validate.get("passed")),
        "trace_id": trace_id,
        "trace_schema": "trace/1",
        "content_hash": lint.get("content_hash"),
        "stillgen_content_hash": sg.content_hash(text),
        "parse_unsupported": parse_unsupported,
        "request": request,
        "canvaslint_text": text,
        "framecheck_spec": fc_spec,
        "canvaslint": lint,
        "validate": validate,
        "metadata": md,
        "skill_packs": md.get("skill_packs") or {},
    }
    if full:
        return bundle
    pins_out = bundle["skill_packs"]
    return {
        "schema": "stillgen-compile/1",
        "tool": "film-pipeline",
        "detail": "compact",
        "passed": bundle["passed"],
        "trace_id": bundle["trace_id"],
        "trace_schema": "trace/1",
        "content_hash": bundle["content_hash"],
        "stillgen_content_hash": bundle["stillgen_content_hash"],
        "parse_unsupported": parse_unsupported,
        "request": request,
        "framecheck_spec": fc_spec,
        "canvaslint": verify.compact_verdict(lint, "canvaslint"),
        "validate": verify.compact_verdict(validate, "stillgen"),
        "metadata": {k: v for k, v in md.items() if k != "skill_packs"},
        "packs_hash": verify.packs_hash(pins_out),
        "skill_packs_count": len(pins_out),
    }


def stillgen_validate(dsl: str, character_lock: dict | None = None,
                      skeleton: dict | None = None,
                      trace_id: str | None = None,
                      skill_packs: dict | None = None,
                      vector_body: dict | None = None,
                      extraction: dict | None = None,
                      full: bool = False) -> dict:
    """Whole-request declaration judgement of a stillframe DSL (verdict/1).

    Compact verdict by default; ``full=True`` returns stillgen's own verdict.
    """
    sg = loader.stillgen()
    spec = sg.parse_spec(dsl)
    pins = _resolve_packs(skill_packs)
    verdict = sg.validate_request(
        spec, character_lock=character_lock, skeleton=skeleton,
        trace_id=trace_id, skill_packs=pins, vector_body=vector_body,
        extraction=extraction,
    )
    return verdict if full else verify.compact_verdict(verdict, "stillgen")


def stillgen_extract_style(source: dict) -> dict:
    """stillgen extract_style: declared palette / pixel sample -> profile."""
    return loader.stillgen().extract_style(source)


# =====================================================================
# choreo wrappers (stateful ones isolated per session_id)
# =====================================================================

_SESSIONS: dict[str, dict] = {}
_SESSIONS_LOCK = threading.RLock()


def _empty_session() -> dict:
    return {"dsl": None, "result": None, "snapshots": {}}


def _session(session_id: str) -> dict:
    key = str(session_id or "default")
    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(key)
        if sess is None:
            sess = _empty_session()
            _SESSIONS[key] = sess
        return sess


def session_ids() -> list[str]:
    with _SESSIONS_LOCK:
        return sorted(_SESSIONS)


def reset_sessions() -> None:
    with _SESSIONS_LOCK:
        _SESSIONS.clear()


def _echo_trace(result: dict, trace_id: str | None) -> dict:
    if trace_id is not None:
        result = dict(result)
        result["trace_id"] = trace_id
        result["trace_schema"] = "trace/1"
    return result


def motion_eval(dsl: str, session_id: str = "default",
                trace_id: str | None = None) -> dict:
    """Run a choreo DSL + lint in its own session.

    Atomic per session: when the result has blocking lint errors the
    session keeps its previous committed state (committed=False,
    rolled_back=True).  Other sessions are untouched.
    """
    ch = loader.choreo_engine()
    sess = _session(session_id)
    try:
        result = ch.evaluate(ch.parse(dsl))
    except Exception as exc:  # parse/evaluate error: state unchanged
        out = {
            "schema": "verdict/1", "tool": "choreo", "passed": False,
            "error": str(exc), "committed": False, "rolled_back": True,
        }
        out["session_id"] = session_id
        return _echo_trace(out, trace_id)
    with _SESSIONS_LOCK:
        if result.get("passed"):
            sess["dsl"] = dsl
            sess["result"] = copy.deepcopy(result)
            out = {**result, "committed": True, "rolled_back": False}
        else:
            out = {**result, "committed": False, "rolled_back": True}
    out["session_id"] = session_id
    return _echo_trace(out, trace_id)


def motion_check(dsl: str) -> dict:
    """Grammar/semantic check only (no physics, no session state change)."""
    return loader.choreo_engine().check(dsl)


def motion_inspect(session_id: str = "default") -> dict:
    """Committed scene state of one session (empty when nothing committed)."""
    sess = _session(session_id)
    with _SESSIONS_LOCK:
        result = copy.deepcopy(sess["result"])
    if result is None:
        return {"empty": True, "session_id": session_id}
    return {
        "session_id": session_id,
        "preset": result.get("preset"),
        "entities": result.get("entities"),
        "attachments": result.get("attachments"),
        "passed": result.get("passed"),
        "events": result.get("events"),
        "lint": result.get("lint"),
        "landing": result.get("landing"),
    }


def motion_tx(action: str, name: str = "", session_id: str = "default") -> dict:
    """Snapshot management per session: action=snapshot|restore|list."""
    sess = _session(session_id)
    with _SESSIONS_LOCK:
        if action == "list":
            return {"snapshots": sorted(sess["snapshots"]),
                    "session_id": session_id}
        if action == "snapshot":
            if sess["result"] is None:
                return {"error": "no committed state", "session_id": session_id}
            sess["snapshots"][name] = copy.deepcopy(
                (sess["dsl"], sess["result"]))
            return {"snapshot": name, "session_id": session_id}
        if action == "restore":
            if name not in sess["snapshots"]:
                out = {"error": f"no snapshot {name}",
                       "session_id": session_id}
                dym = verify.closest(name, sess["snapshots"].keys())
                if dym:
                    out["did_you_mean"] = dym
                return out
            sess["dsl"], sess["result"] = copy.deepcopy(
                sess["snapshots"][name])
            return {"restored": name, "preset": sess["result"].get("preset"),
                    "session_id": session_id}
    out = {"error": f"unknown action {action}", "session_id": session_id}
    dym = verify.closest(action, ("snapshot", "restore", "list"))
    if dym:
        out["did_you_mean"] = dym
    return out


def motion_export(session_id: str = "default", lens: str = "",
                  style: str = "", passes: str = "",
                  path: str = "", trace_id: str | None = None) -> dict:
    """Export committed choreo timeline JSON (lens-projected frames).

    Mirrors choreo's MCP ``export`` but per session, and stamps trace_id
    when given (choreo's own export has no trace field).
    """
    sess = _session(session_id)
    with _SESSIONS_LOCK:
        result = copy.deepcopy(sess["result"])
    if result is None:
        return {"error": "no committed state", "session_id": session_id}
    ch = loader.choreo_engine()
    try:
        projected = ch.build_frames(result, lens or None,
                                    style_spec=style or None)
        previz = (ch.build_previz(result, lens or None,
                                  style_spec=style or None)
                  if passes == "previz" else None)
    except Exception as exc:
        return {"error": str(exc), "session_id": session_id}
    payload = {
        "scene": "film-pipeline",
        "session_id": session_id,
        "preset": result.get("preset"),
        "entities": result.get("entities"),
        "attachments": result.get("attachments"),
        "morphology": result.get("morphology"),
        "style": projected.get("style"),
        "events": result.get("events"),
        "trajectory": result.get("trajectory", []),
        "landing": result.get("landing"),
        "lens": projected.get("lens"),
        "camera": projected.get("camera"),
        "frames": projected.get("frames"),
        "lint": result.get("lint"),
        "passed": result.get("passed"),
    }
    if previz is not None:
        payload["previz"] = previz
    payload = _echo_trace(payload, trace_id)
    if path:
        Path(path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1),
            encoding="utf-8")
        return {"written": path, "events": len(payload.get("events") or []),
                "session_id": session_id,
                **({"trace_id": trace_id,
                    "trace_schema": "trace/1"} if trace_id is not None else {})}
    return payload


def motion_prompt_compile(spec: dict) -> dict:
    """choreo compile_prompt: declaration -> visual prompt fragments + losses."""
    return loader.choreo_prompt_compile().compile_prompt(spec)


def motion_timeline_compile(spec: dict) -> dict:
    """choreo timeline_compile: timeline-spec -> three-way compile + lint."""
    return loader.choreo_prompt_compile().timeline_compile(spec)


def motion_video_extract(frames: list, specs: list, fps: float = 24.0,
                         trace_id: str | None = None) -> dict:
    """choreo video_extract: frame sequence (PPM paths or pixel rows) -> vectors."""
    ve = loader.choreo_video_extract()
    loaded = []
    for frame in frames:
        if isinstance(frame, (str, Path)):
            loaded.append(ve.read_ppm(str(frame)))
        else:
            loaded.append(frame)
    return ve.extract_video(loaded, specs, fps=fps, trace_id=trace_id)


def _vector_preset(name: str) -> dict:
    """Vector-layer preset by name, with a did-you-mean on typos."""
    vl = loader.choreo_vector_layers()
    try:
        return vl.presets(name)
    except ValueError:
        valid = list(getattr(vl, "PRESET_NAMES", ()) or ())
        msg = verify.did_you_mean_message(str(name), valid, "preset")
        if msg:
            raise ValueError(msg) from None
        raise


def _resolve_vector_declaration(declaration: dict | None,
                                preset: str | None = None) -> dict:
    if declaration is not None:
        return declaration
    if preset:
        return _vector_preset(preset)
    raise ValueError("needs a vector_layers declaration or a preset name")


def motion_vector_presets(name: str | None = None) -> dict:
    """Vector-layer genre presets (sword_clash, chase, static_dialogue)."""
    if name:
        return _vector_preset(name)
    return loader.choreo_vector_layers().presets(name)


def motion_vector_lint(declaration: dict,
                       dial: str | None = None) -> dict:
    """Vector-layer declaration lint (cycles/gain sum, parallax sign, ...)."""
    return loader.choreo_vector_layers().validate_declaration(declaration,
                                                              dial=dial)


def motion_vector_eval(declaration: dict | None = None,
                       preset: str | None = None,
                       inputs: dict | None = None,
                       frames: int = 240, fps: float = 24.0,
                       dial: str | None = None,
                       include_series: bool = False) -> dict:
    """Vector-layer trajectory simulation (style/background/camera).

    declaration or preset; inputs {'layer.channel': [per-frame values]}
    (preset without inputs uses the preset's deterministic demo drivers).
    """
    vl = loader.choreo_vector_layers()
    decl = _resolve_vector_declaration(declaration, preset)
    driver = inputs
    if driver is None and preset and declaration is None:
        driver = vl.demo_inputs(preset, frames=frames, fps=fps)
    return vl.evaluate(decl, inputs=driver, frames=frames, fps=fps,
                       dial=dial, series=include_series)


def motion_vector_compile(declaration: dict | None = None,
                          preset: str | None = None,
                          scene: dict | None = None) -> dict:
    """Vector-layer prompt compile with the one-reference-frame rule
    (subject absolute and camera absolute motion are never both emitted)."""
    vl = loader.choreo_vector_layers()
    decl = _resolve_vector_declaration(declaration, preset)
    return vl.compile_vector_prompt(decl, scene=scene)


# =====================================================================
# Action blocking wrappers (2026-12-19)
# =====================================================================

def motion_action_blocking_text_lint(text: str,
                                     declaration: dict | None = None,
                                     cast_names: list | None = None) -> dict:
    """choreo action_blocking.lint_action_text: prompt prose scan.

    Catches unannounced crossing (weaving past each other / darts behind /
    steps over), 2D front/back plane split, melee without contact distance,
    friendly-fire wording, exaggeration triggers (sparks, spinning brass
    casing, bright muzzle flash), result-only knockdowns without the
    [contact → force → collapse] 3-beat and shooting without an off-hand pin.
    A declaration's movements / cast off-hand pin allow the corresponding
    prose.
    """
    return loader.choreo_action_blocking().lint_action_text(
        text, declaration=declaration, cast_names=cast_names)


def motion_action_blocking_validate(declaration: dict) -> dict:
    """choreo action_blocking.validate_blocking: structured blocking lint
    (figure lock, lane, 3/4 diagonal layout, movements, melee 0.5-1.0 m
    contact, faction ally/enemy split, faction silhouette/colour contrast,
    causation triad, off-hand pin, exaggeration triggers)."""
    return loader.choreo_action_blocking().validate_blocking(declaration)


def motion_action_blocking_compile(declaration: dict) -> dict:
    """choreo action_blocking.compile_blocking: blocking declaration ->
    English prompt fragments + loss record."""
    return loader.choreo_action_blocking().compile_blocking(declaration)


# =====================================================================
# Framecheck wrappers
# =====================================================================

def framecheck_palette(image: str, declared: list | None = None,
                       tolerance: float | None = None,
                       bits: int | None = None, top_n: int = 8,
                       trace_id: str | None = None) -> dict:
    """Declared-palette check; with declared=None, palette measurement only."""
    fc = loader.framecheck()
    tol = fc.DEFAULT_PALETTE_TOLERANCE if tolerance is None else tolerance
    b = fc.DEFAULT_QUANTIZE_BITS if bits is None else bits
    if declared is None:
        return fc.extract_palette(image, top_n=top_n, bits=b,
                                  trace_id=trace_id)
    return fc.palette_check(image, declared, tolerance=tol, bits=b,
                            top_n=top_n, trace_id=trace_id)


def framecheck_dimensions(image: str, width: int | None = None,
                          height: int | None = None,
                          aspect=None, aspect_tolerance: float | None = None,
                          trace_id: str | None = None) -> dict:
    """Measured width/height/aspect vs declared (measured_only if none)."""
    fc = loader.framecheck()
    tol = (fc.DEFAULT_ASPECT_TOLERANCE if aspect_tolerance is None
           else aspect_tolerance)
    return fc.check_dimensions(image, expected_width=width,
                               expected_height=height, expected_aspect=aspect,
                               aspect_tolerance=tol, trace_id=trace_id)


def framecheck_label(source: str, result: str, bbox: list,
                     threshold: float | None = None,
                     channel_tolerance: int = 0,
                     trace_id: str | None = None) -> dict:
    """Pixel identity inside a protected bbox (label/logo preservation)."""
    fc = loader.framecheck()
    th = fc.DEFAULT_LABEL_THRESHOLD if threshold is None else threshold
    return fc.label_identity(source, result, tuple(bbox), threshold=th,
                             channel_tolerance=channel_tolerance,
                             trace_id=trace_id)


def framecheck_text(expected: str, observed: str,
                    trace_id: str | None = None) -> dict:
    """Text match judgement between expected and observed (OCR) text."""
    return loader.framecheck().compare_text(expected, observed,
                                            trace_id=trace_id)


def framecheck_ocr(image: str, expected: str | None = None,
                   lang: str | None = None,
                   trace_id: str | None = None) -> dict:
    """External tesseract OCR (available:false when tesseract is missing)."""
    fc = loader.framecheck()
    out = fc.ocr_image(image, lang=lang, trace_id=trace_id)
    if expected is not None and out.get("available") and out.get("text") is not None:
        out = {**out,
               "text_compare": fc.compare_text(expected, out["text"],
                                               trace_id=trace_id)}
    return out


def framecheck_drift(source: str, result: str, threshold: float | None = None,
                     trace_id: str | None = None) -> dict:
    """Mean-colour drift between two images (upscale inspection)."""
    fc = loader.framecheck()
    th = fc.DEFAULT_DRIFT_THRESHOLD if threshold is None else threshold
    return fc.color_drift(source, result, threshold=th, trace_id=trace_id)


def framecheck_contact(image: str, colour_a: str, colour_b: str,
                       tolerance: int | None = None,
                       contact_threshold_px: float | None = None,
                       expect_contact: bool = True,
                       max_mask_share: float | None = None,
                       trace_id: str | None = None) -> dict:
    """Colour-mask contact proxy (human_review when a mask is missing)."""
    fc = loader.framecheck()
    return fc.blade_contact(
        image, colour_a, colour_b,
        tolerance=(fc.DEFAULT_MASK_TOLERANCE if tolerance is None
                   else tolerance),
        contact_threshold_px=(fc.DEFAULT_CONTACT_THRESHOLD_PX
                              if contact_threshold_px is None
                              else contact_threshold_px),
        expect_contact=expect_contact,
        max_mask_share=(fc.DEFAULT_MAX_MASK_SHARE if max_mask_share is None
                        else max_mask_share),
        trace_id=trace_id,
    )


def framecheck_penetration(image: str, attack_colour: str, torso_bbox: list,
                           tolerance: int | None = None,
                           allowed_depth_px: float = 0.0,
                           max_mask_share: float | None = None,
                           trace_id: str | None = None) -> dict:
    """Attack-colour intrusion into a declared torso bbox (proxy)."""
    fc = loader.framecheck()
    return fc.penetration_proxy(
        image, attack_colour, tuple(torso_bbox),
        tolerance=(fc.DEFAULT_MASK_TOLERANCE if tolerance is None
                   else tolerance),
        allowed_depth_px=allowed_depth_px,
        max_mask_share=(fc.DEFAULT_MAX_MASK_SHARE if max_mask_share is None
                        else max_mask_share),
        trace_id=trace_id,
    )


def framecheck_formation(image: str, slots, occupant_colour: str | None = None,
                         background_colour: str | None = None,
                         tolerance: int | None = None,
                         slot_radius_px: float | None = None,
                         expected_count: int | None = None,
                         centroid_tolerance_px: float | None = None,
                         max_mask_share: float | None = None,
                         trace_id: str | None = None) -> dict:
    """Per-slot occupancy of declared formation slots (proxy)."""
    fc = loader.framecheck()
    return fc.formation_proxy(
        image, slots,
        occupant_colour=occupant_colour,
        background_colour=background_colour,
        tolerance=(fc.DEFAULT_MASK_TOLERANCE if tolerance is None
                   else tolerance),
        slot_radius_px=(fc.DEFAULT_SLOT_RADIUS_PX if slot_radius_px is None
                        else slot_radius_px),
        expected_count=expected_count,
        centroid_tolerance_px=centroid_tolerance_px,
        max_mask_share=(fc.DEFAULT_MAX_MASK_SHARE if max_mask_share is None
                        else max_mask_share),
        trace_id=trace_id,
    )


def framecheck_motion(image: str, spec: dict,
                      trace_id: str | None = None) -> dict:
    """Run any combination of contact/penetration/formation from one spec."""
    return loader.framecheck().motion_check(image, spec, trace_id=trace_id)


def framecheck_video_time(frames: list, fps: float = 24.0,
                          track_colour: str | None = None,
                          contact_colours: list | None = None,
                          torso_bbox: list | None = None,
                          attack_colour: str | None = None,
                          flicker_threshold: float | None = None,
                          drift_threshold: float | None = None,
                          trace_id: str | None = None) -> dict:
    """Time-axis proxies over an ordered frame sequence (flicker/drift/...)."""
    vc = loader.framecheck_video()
    kwargs = {}
    if track_colour is not None:
        kwargs["track_colour"] = track_colour
    if contact_colours is not None:
        kwargs["contact_colours"] = list(contact_colours)
    if torso_bbox is not None:
        kwargs["torso_bbox"] = tuple(torso_bbox)
    if attack_colour is not None:
        kwargs["attack_colour"] = attack_colour
    return vc.video_time_check(
        frames, fps=fps,
        flicker_threshold=(25.0 if flicker_threshold is None
                           else flicker_threshold),
        drift_threshold=(30.0 if drift_threshold is None
                         else drift_threshold),
        trace_id=trace_id, **kwargs,
    )


def framecheck_vector_layers(frames: list,
                             subject_colour: str | None = None,
                             camera_colour: str | None = None,
                             background_layers: list | None = None,
                             declared_palette: list | None = None,
                             camera_direction: int | None = None,
                             max_lag_frames: int | None = None,
                             tolerance: int | None = None,
                             palette_bits: int | None = None,
                             palette_tolerance: float | None = None,
                             drift_threshold: float | None = None,
                             trace_id: str | None = None) -> dict:
    """Vector-layer proxies over an ordered frame sequence (2026-12-19).

    Camera follow lagged correlation, parallax direction sign and depth
    monotonicity, palette share and style drift proxy; measurable vs
    declaration-only variables are split in the result.
    """
    vc = loader.framecheck_video()
    kwargs: dict = {}
    if subject_colour is not None:
        kwargs["subject_colour"] = subject_colour
    if camera_colour is not None:
        kwargs["camera_colour"] = camera_colour
    if background_layers is not None:
        kwargs["background_layers"] = list(background_layers)
    if declared_palette is not None:
        kwargs["declared_palette"] = list(declared_palette)
    if camera_direction is not None:
        kwargs["camera_direction"] = camera_direction
    if tolerance is not None:
        kwargs["tolerance"] = tolerance
    if palette_bits is not None:
        kwargs["palette_bits"] = palette_bits
    if palette_tolerance is not None:
        kwargs["palette_tolerance"] = palette_tolerance
    if drift_threshold is not None:
        kwargs["drift_threshold"] = drift_threshold
    kwargs["max_lag_frames"] = (vc.DEFAULT_VECTOR_MAX_LAG
                                 if max_lag_frames is None else max_lag_frames)
    return vc.vector_layer_proxies(frames, **kwargs, trace_id=trace_id)


def framecheck_freeze_proxy(frames: list,
                            protagonist_colour: str | None = None,
                            frozen_objects: list | None = None,
                            freeze_window: list | None = None,
                            release_index: int | None = None,
                            camera_shift=None,
                            max_shift_px: int | None = None,
                            freeze_diff_threshold: float | None = None,
                            saturation_margin: float | None = None,
                            object_step_threshold_px: float | None = None,
                            release_luma_threshold: float | None = None,
                            release_centroid_limit_px: float | None = None,
                            tolerance: int | None = None,
                            max_mask_share: float | None = None,
                            trace_id: str | None = None) -> dict:
    """Time-stop freeze proxies over a frame sequence (entity_time rate 0).

    Non-protagonist region frame diff (freeze_diff, camera shift
    compensation), protagonist vs background saturation (color_isolation),
    frozen-object movement (contact objects may move), and release-frame
    continuity.  Missing mask => human_review.
    """
    vc = loader.framecheck_video()
    kwargs: dict = {}
    if protagonist_colour is not None:
        kwargs["protagonist_colour"] = protagonist_colour
    if frozen_objects is not None:
        kwargs["frozen_objects"] = list(frozen_objects)
    if freeze_window is not None:
        kwargs["freeze_window"] = list(freeze_window)
    if release_index is not None:
        kwargs["release_index"] = release_index
    if camera_shift is not None:
        kwargs["camera_shift"] = camera_shift
    if max_shift_px is not None:
        kwargs["max_shift_px"] = max_shift_px
    if freeze_diff_threshold is not None:
        kwargs["freeze_diff_threshold"] = freeze_diff_threshold
    if saturation_margin is not None:
        kwargs["saturation_margin"] = saturation_margin
    if object_step_threshold_px is not None:
        kwargs["object_step_threshold_px"] = object_step_threshold_px
    if release_luma_threshold is not None:
        kwargs["release_luma_threshold"] = release_luma_threshold
    if release_centroid_limit_px is not None:
        kwargs["release_centroid_limit_px"] = release_centroid_limit_px
    if tolerance is not None:
        kwargs["tolerance"] = tolerance
    if max_mask_share is not None:
        kwargs["max_mask_share"] = max_mask_share
    return vc.freeze_proxy(frames, **kwargs, trace_id=trace_id)


def framecheck_speed_contrast_proxy(frames: list,
                                    protagonist_colour: str | None = None,
                                    other_colours: list | None = None,
                                    camera_shift=None,
                                    max_shift_px: int | None = None,
                                    min_speed_ratio: float | None = None,
                                    faster: str | None = None,
                                    declared_rates: dict | None = None,
                                    tolerance: int | None = None,
                                    max_mask_share: float | None = None,
                                    trace_id: str | None = None) -> dict:
    """Accelerated-segment proxy (entity_time rate > 1.0 vs slower others).

    Protagonist colour-mask motion energy vs the other-entity region
    (declared other_colours, else the complement of the protagonist mask).
    """
    vc = loader.framecheck_video()
    kwargs: dict = {}
    if protagonist_colour is not None:
        kwargs["protagonist_colour"] = protagonist_colour
    if other_colours is not None:
        kwargs["other_colours"] = list(other_colours)
    if camera_shift is not None:
        kwargs["camera_shift"] = camera_shift
    if max_shift_px is not None:
        kwargs["max_shift_px"] = max_shift_px
    if min_speed_ratio is not None:
        kwargs["min_speed_ratio"] = min_speed_ratio
    if faster is not None:
        kwargs["faster"] = faster
    if declared_rates is not None:
        kwargs["declared_rates"] = dict(declared_rates)
    if tolerance is not None:
        kwargs["tolerance"] = tolerance
    if max_mask_share is not None:
        kwargs["max_mask_share"] = max_mask_share
    return vc.speed_contrast_proxy(frames, **kwargs, trace_id=trace_id)


def framecheck_entity_time(frames: list, freeze: dict | None = None,
                           speed_contrast: dict | bool | None = None,
                           fps: float = 24.0,
                           trace_id: str | None = None) -> dict:
    """Combined entity_time proxy check (freeze + accelerated segment).

    freeze: freeze_proxy config dict; speed_contrast: speed_contrast_proxy
    config dict (or True for defaults).  Needs >= 2 frames.
    """
    vc = loader.framecheck_video()
    return vc.entity_time_proxy(frames, fps=fps, freeze=freeze,
                                speed_contrast=speed_contrast,
                                trace_id=trace_id)


# =====================================================================
# skills index tools
# =====================================================================

def skills_index(pack: str | None = None, query: str | None = None) -> dict:
    """Index the SKILL.md files across the 7 skill packs."""
    return _skills.skills_index(pack=pack, query=query)


def skill_get(skill_id: str | None = None, pack: str | None = None,
              skill: str | None = None,
              include_content: bool = True) -> dict:
    """Fetch one skill's metadata and full SKILL.md text."""
    return _skills.skill_get(skill_id=skill_id, pack=pack, skill=skill,
                             include_content=include_content)


# =====================================================================
# Beat trim & I2V anchor (2026-12-20, harness principles 1 + 3)
# =====================================================================
# 4-reference-video analysis: (1) trim the 1.5-3.5 s effective beat out
# of each 8 s Flow clip and assemble in post-edit; (3) never T2V-only —
# pin a stillgen start_frame + character_refs through Flow Frames/
# Ingredients (I2V).  Lengths are ASSUMED starting values shared with
# Canvaslint beat_window rules and choreo prompt_compile.
BEAT_WINDOW_RECOMMENDED = (1.5, 3.5)
BEAT_WINDOW_WARN_BAND = (1.0, 4.0)
BEAT_WINDOW_HARD_BAND = (0.5, 8.0)
I2V_GENERATION_MODES = ("i2v", "frames", "ingredients", "image_to_video",
                        "frames_ingredients", "f_i")
T2V_GENERATION_MODES = ("t2v", "text_to_video", "text2video", "text_only",
                        "text-only", "t2v_only")
_START_FRAME_KEYS = ("ref", "image", "path", "url", "prompt", "id", "file")


def _num(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number")
    return value


def normalize_beat_window(beat_window) -> tuple[float, float]:
    """Validate ``beat_window`` -> ``(start_s, end_s)``.

    Accepts ``[start_s, end_s]`` / ``(start_s, end_s)`` or
    ``{"start_s": a, "end_s": b}`` (also ``start``/``end``).  Raises
    ValueError on bad shape, ``start_s < 0``, ``end_s <= start_s`` or a
    length outside the hard 0.5-8.0 s trim range.
    """
    if isinstance(beat_window, dict):
        start = beat_window.get("start_s", beat_window.get("start"))
        end = beat_window.get("end_s", beat_window.get("end"))
    elif isinstance(beat_window, (list, tuple)) and len(beat_window) == 2:
        start, end = beat_window[0], beat_window[1]
    else:
        raise ValueError(
            "beat_window must be [start_s, end_s] or {start_s, end_s}")
    start = _num(start, "beat_window start_s")
    end = _num(end, "beat_window end_s")
    if start < 0:
        raise ValueError(f"beat_window start_s {start:g} must be >= 0")
    if end <= start:
        raise ValueError(
            f"beat_window [{start:g}, {end:g}] needs end_s > start_s")
    dur = end - start
    if dur < BEAT_WINDOW_HARD_BAND[0] or dur > BEAT_WINDOW_HARD_BAND[1]:
        raise ValueError(
            f"beat_window length {dur:.2f}s is outside the hard trim range "
            f"{BEAT_WINDOW_HARD_BAND[0]:g}-{BEAT_WINDOW_HARD_BAND[1]:g}s "
            f"(recommended effective beat {BEAT_WINDOW_RECOMMENDED[0]:g}-"
            f"{BEAT_WINDOW_RECOMMENDED[1]:g}s)")
    return start, end


def _beat_window_meta(start: float, end: float, source: str = "declared") -> dict:
    dur = end - start
    return {"start_s": round(start, 3), "end_s": round(end, 3),
            "duration_s": round(dur, 3), "source": source,
            "in_recommended_band": bool(
                BEAT_WINDOW_RECOMMENDED[0] <= dur <= BEAT_WINDOW_RECOMMENDED[1])}


def _frame_ref_usable(data: dict) -> bool:
    return any(isinstance(v, str) and v.strip()
               for k, v in data.items() if k in _START_FRAME_KEYS)


def _normalize_start_frame(start_frame):
    """Validate ``start_frame`` -> path/URL string or JSON object dict."""
    if isinstance(start_frame, dict):
        if not _frame_ref_usable(start_frame):
            raise ValueError(
                "start_frame object needs a non-empty one of "
                + ", ".join(_START_FRAME_KEYS))
        return copy.deepcopy(start_frame)
    if not isinstance(start_frame, str):
        raise TypeError("start_frame must be a path/URL string or dict")
    text = start_frame.strip()
    if not text:
        raise ValueError("start_frame must not be empty")
    if text.startswith("["):
        raise ValueError("start_frame must be one frame reference, not a list")
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"start_frame is not valid JSON: {exc}")
        if not isinstance(data, dict) or not _frame_ref_usable(data):
            raise ValueError(
                "start_frame object needs a non-empty one of "
                + ", ".join(_START_FRAME_KEYS))
        return data
    return text


def _normalize_character_refs(character_refs) -> list:
    """Validate ``character_refs`` -> non-empty list of refs."""
    if isinstance(character_refs, str):
        refs = [p.strip() for p in re.split(r"[,;]", character_refs)
                if p.strip()]
    elif isinstance(character_refs, (list, tuple)):
        refs = list(character_refs)
    else:
        raise TypeError(
            "character_refs must be a list of references (or a string)")
    if not refs:
        raise ValueError("character_refs needs at least one reference")
    clean = []
    for i, ref in enumerate(refs):
        if isinstance(ref, str):
            if not ref.strip():
                raise ValueError(f"character_refs[{i}] is empty")
            clean.append(ref.strip())
        elif isinstance(ref, dict):
            if not _frame_ref_usable(ref):
                raise ValueError(
                    f"character_refs[{i}] object needs a non-empty one of "
                    + ", ".join(_START_FRAME_KEYS))
            clean.append(copy.deepcopy(ref))
        else:
            raise ValueError(
                f"character_refs[{i}] must be a string or object")
    return clean


def _i2v_anchor_report(start_frame, character_refs, beat_window_meta, *,
                       require_i2v: bool = False,
                       timeline_windows: list | None = None) -> dict:
    """Build the i2v_anchor block for a prepared shot (no side effects)."""
    in_scope = bool(require_i2v or start_frame is not None
                    or character_refs is not None
                    or beat_window_meta is not None)
    warnings: list[dict] = []
    errors: list[dict] = []
    bw = beat_window_meta
    if in_scope and bw is None and timeline_windows:
        first = timeline_windows[0]
        if isinstance(first, dict) and "clip_start_s" in first:
            clip_start = _num(first["clip_start_s"], "clip_start_s")
            clip_end = _num(first["clip_end_s"], "clip_end_s")
            bw = _beat_window_meta(clip_start, clip_end,
                                   source="timeline_recommended")
            bw["anchor_source"] = first.get("anchor_source")
    if in_scope:
        sev = "error" if require_i2v else "warning"
        if start_frame is None:
            (errors if require_i2v else warnings).append({
                "rule": "i2v_start_frame_missing", "severity": sev,
                "detail": "no start_frame: T2V-only generation is not the "
                          "default — render a stillgen start frame image and "
                          "pin it through Flow Frames/Ingredients (I2V)"})
        if character_refs is None:
            (errors if require_i2v else warnings).append({
                "rule": "i2v_character_refs_missing", "severity": sev,
                "detail": "no character_refs: pin the character sheet / "
                          "identity references so outfits and weapons do not "
                          "drift between cuts"})
        if bw is None:
            warnings.append({
                "rule": "beat_window_missing", "severity": "warning",
                "detail": "no beat_window: declare [start_s, end_s] of the "
                          f"effective beat ({BEAT_WINDOW_RECOMMENDED[0]:g}-"
                          f"{BEAT_WINDOW_RECOMMENDED[1]:g}s) for post-edit trim"})
        elif bw.get("source") == "declared":
            dur = bw["duration_s"]
            if dur < BEAT_WINDOW_WARN_BAND[0] or dur > BEAT_WINDOW_WARN_BAND[1]:
                warnings.append({
                    "rule": "beat_window_length", "severity": "warning",
                    "detail": f"beat_window length {dur:.2f}s is outside the "
                              f"{BEAT_WINDOW_WARN_BAND[0]:g}-"
                              f"{BEAT_WINDOW_WARN_BAND[1]:g}s recommended "
                              f"band (ideal {BEAT_WINDOW_RECOMMENDED[0]:g}-"
                              f"{BEAT_WINDOW_RECOMMENDED[1]:g}s)"})
    passed = not errors
    return {
        "required": bool(require_i2v),
        "in_scope": in_scope,
        "mode": "i2v" if start_frame is not None else "unpinned",
        "start_frame": copy.deepcopy(start_frame) if start_frame is not None else None,
        "character_refs": copy.deepcopy(character_refs),
        "beat_window": bw,
        "complete": bool(start_frame is not None
                         and character_refs is not None),
        "passed": passed,
        "warnings": warnings,
        "errors": errors,
        "limit": ("declaration check only — whether Flow or the model obeys "
                  "the start frame and character references is not measured here"),
    }


# ---------------------------------------------------------------------
# Post-edit trim & concat (harness principle 1 tool)
# ---------------------------------------------------------------------

def _fmt_num(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _atempo_chain(speed: float) -> list[str]:
    """ffmpeg atempo filters for an arbitrary speed (each 0.5-2.0)."""
    filters: list[str] = []
    remaining = float(speed)
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-9:
        filters.append(f"atempo={_fmt_num(remaining)}")
    return filters


def _clip_window(clip: dict, idx: int) -> tuple[float, float]:
    start_s = clip.get("start_s")
    end_s = clip.get("end_s")
    if start_s is None and end_s is None:
        bw = clip.get("beat_window")
        if isinstance(bw, dict):
            start_s = bw.get("start_s", bw.get("clip_start_s",
                                             bw.get("start")))
            end_s = bw.get("end_s", bw.get("clip_end_s", bw.get("end")))
        elif isinstance(bw, (list, tuple)) and len(bw) == 2:
            start_s, end_s = bw[0], bw[1]
        elif clip.get("clip_start_s") is not None or \
                clip.get("clip_end_s") is not None:
            start_s, end_s = clip.get("clip_start_s"), clip.get("clip_end_s")
    if start_s is None or end_s is None:
        raise ValueError(
            f"clips[{idx}] needs start_s and end_s (or beat_window "
            "[start_s, end_s])")
    start = _num(start_s, f"clips[{idx}].start_s")
    end = _num(end_s, f"clips[{idx}].end_s")
    if start < 0:
        raise ValueError(f"clips[{idx}].start_s {start:g} must be >= 0")
    if end <= start:
        raise ValueError(
            f"clips[{idx}] needs end_s > start_s (got {start:g}, {end:g})")
    return start, end


def _normalize_post_clip(clip, idx: int, default_speed: float) -> dict:
    if not isinstance(clip, dict):
        raise TypeError(f"clips[{idx}] must be an object")
    src = clip.get("input", clip.get("path", clip.get("src", clip.get("file"))))
    if not isinstance(src, str) or not src.strip():
        raise ValueError(
            f"clips[{idx}] needs a non-empty input (or path/src/file)")
    start, end = _clip_window(clip, idx)
    sp_raw = clip.get("speed", default_speed)
    speed = _num(sp_raw, f"clips[{idx}].speed")
    if speed <= 0:
        raise ValueError(f"clips[{idx}].speed must be > 0")
    if speed < 0.25 or speed > 4.0:
        raise ValueError(
            f"clips[{idx}].speed {speed:g} is outside the 0.25-4.0 range")
    audio = clip.get("audio")
    if audio is not None and not isinstance(audio, bool):
        raise ValueError(f"clips[{idx}].audio must be true/false if given")
    return {"input": src.strip(), "start_s": round(start, 3),
            "end_s": round(end, 3), "duration_s": round(end - start, 3),
            "speed": speed, "audio": audio}


_PROBE_CACHE: dict[tuple[str, str], object] = {}


def _probe_has_audio(path: str, ffprobe: str) -> bool | None:
    key = ("audio", path, ffprobe)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]  # type: ignore[return-value]
    result: bool | None = None
    if Path(path).is_file() and shutil.which(ffprobe):
        try:
            proc = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "a",
                 "-show_entries", "stream=index", "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=30)
            if proc.returncode == 0:
                result = bool(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            result = None
    _PROBE_CACHE[key] = result
    return result


def _probe_duration(path: str, ffprobe: str) -> float | None:
    key = ("duration", path, ffprobe)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]  # type: ignore[return-value]
    result: float | None = None
    if Path(path).is_file() and shutil.which(ffprobe):
        try:
            proc = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries",
                 "format=duration", "-of",
                 "default=nokey=1:noprint_wrappers=1", path],
                capture_output=True, text=True, timeout=30)
            if proc.returncode == 0:
                result = float(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError, ValueError):
            result = None
    _PROBE_CACHE[key] = result
    return result


def post_edit_concat(clips: list,
                     output: str,
                     speed: float | None = None,
                     execute: bool = False,
                     ffmpeg: str = "ffmpeg",
                     ffprobe: str = "ffprobe",
                     overwrite: bool = False,
                     crf: int = 18,
                     preset: str = "veryfast",
                     video_codec: str = "libx264",
                     audio_codec: str = "aac",
                     audio_bitrate: str = "192k",
                     fps: float | None = None,
                     include_audio: bool = True,
                     timeout_s: int = 300) -> dict:
    """Post-edit trim + optional speed + concat (harness principle 1).

    ``clips``: ordered list of ``{input, start_s, end_s, speed?, audio?}``
    (``start_s``/``end_s`` may be replaced by ``beat_window: [start_s,
    end_s]`` or ``clip_start_s``/``clip_end_s`` from choreo
    ``timeline_compile.recommended_beat_windows``).  Each clip is trimmed to
    ``[start_s, end_s]``, optionally retimed by ``speed`` (default: the
    top-level ``speed`` or 1.0; 0.25-4.0), and concatenated in order with
    ffmpeg ``trim/atrim -> setpts/atempo -> concat``.

    ``execute=False`` (default) only builds and returns the ffmpeg command;
    ``execute=True`` runs it and probes the output duration.  Nothing is
    generated: this is the assembly layer after Flow clips exist.
    """
    if not isinstance(clips, list) or not clips:
        raise ValueError("clips must be a non-empty list")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("output path must be a non-empty string")
    output = output.strip()
    default_speed = 1.0
    if speed is not None:
        default_speed = _num(speed, "speed")
        if default_speed <= 0 or default_speed < 0.25 or default_speed > 4.0:
            raise ValueError("speed must be within 0.25-4.0")
    if fps is not None:
        fps = _num(fps, "fps")
        if fps <= 0:
            raise ValueError("fps must be > 0")
    norm = [_normalize_post_clip(c, i, default_speed)
            for i, c in enumerate(clips)]
    warnings: list[dict] = []
    for i, c in enumerate(norm):
        dur = c["duration_s"]
        if dur < BEAT_WINDOW_WARN_BAND[0] or dur > BEAT_WINDOW_WARN_BAND[1]:
            warnings.append({
                "rule": "beat_window_length", "severity": "warning",
                "detail": f"clips[{i}] trim length {dur:.2f}s is outside the "
                          f"{BEAT_WINDOW_WARN_BAND[0]:g}-"
                          f"{BEAT_WINDOW_WARN_BAND[1]:g}s recommended band "
                          f"(ideal {BEAT_WINDOW_RECOMMENDED[0]:g}-"
                          f"{BEAT_WINDOW_RECOMMENDED[1]:g}s)"})

    # ---- audio plan: probe each clip when possible
    audio_flags: list[bool] = []
    if include_audio:
        for c in norm:
            if c["audio"] is not None:
                audio_flags.append(bool(c["audio"]))
            else:
                probed = _probe_has_audio(c["input"], ffprobe)
                audio_flags.append(True if probed is None else probed)
    with_audio = bool(include_audio and any(audio_flags))
    if include_audio and not with_audio:
        warnings.append({
            "rule": "post_edit_audio_dropped", "severity": "warning",
            "detail": "no clip has an audio stream — concatenating video only"})

    # ---- filter graph
    graph_parts: list[str] = []
    concat_inputs: list[str] = []
    for i, c in enumerate(norm):
        s, e, sp = c["start_s"], c["end_s"], c["speed"]
        if abs(sp - 1.0) < 1e-9:
            vfilter = f"[{i}:v:0]"
            vfilter += (f"trim=start={_fmt_num(s)}:end={_fmt_num(e)},"
                        "setpts=PTS-STARTPTS")
        else:
            vfilter = (f"[{i}:v:0]trim=start={_fmt_num(s)}:end={_fmt_num(e)},"
                       f"setpts=(PTS-STARTPTS)/{_fmt_num(sp)}")
        if fps is not None:
            vfilter += f",fps={_fmt_num(fps)}"
        vfilter += f"[v{i}]"
        graph_parts.append(vfilter)
        trimmed = (e - s) / sp
        c["trimmed_duration_s"] = round(trimmed, 3)
        c["speed_applied"] = abs(sp - 1.0) >= 1e-9
        concat_inputs.append(f"[v{i}]")
        if with_audio:
            if audio_flags[i]:
                afilter = (f"[{i}:a:0]atrim=start={_fmt_num(s)}:end={_fmt_num(e)},"
                           "asetpts=PTS-STARTPTS")
                chain = _atempo_chain(sp)
                if chain:
                    afilter += "," + ",".join(chain)
                afilter += f"[a{i}]"
            else:
                afilter = ("anullsrc=r=48000:cl=stereo,"
                           f"atrim=duration={_fmt_num(trimmed)},"
                           f"asetpts=PTS-STARTPTS[a{i}]")
            graph_parts.append(afilter)
            concat_inputs.append(f"[a{i}]")
    n = len(norm)
    if with_audio:
        graph_parts.append("".join(concat_inputs)
                           + f"concat=n={n}:v=1:a=1[outv][outa]")
    else:
        graph_parts.append("".join(concat_inputs)
                           + f"concat=n={n}:v=1:a=0[outv]")
    filter_complex = ";".join(graph_parts)

    argv: list[str] = [ffmpeg, "-hide_banner", "-loglevel", "error",
                       "-y" if overwrite else "-n"]
    for c in norm:
        argv += ["-i", c["input"]]
    argv += ["-filter_complex", filter_complex, "-map", "[outv]"]
    if with_audio:
        argv += ["-map", "[outa]"]
    argv += ["-c:v", video_codec, "-preset", str(preset), "-crf", str(crf)]
    if with_audio:
        argv += ["-c:a", audio_codec, "-b:a", str(audio_bitrate)]
    else:
        argv += ["-an"]
    argv += ["-movflags", "+faststart", output]

    total = sum(c["trimmed_duration_s"] for c in norm)
    executed = False
    returncode = None
    stderr_tail = ""
    output_duration = None
    errors: list[dict] = []
    passed = True
    if execute:
        if not shutil.which(ffmpeg):
            errors.append({"rule": "ffmpeg_missing", "severity": "error",
                           "detail": f"ffmpeg executable not found: {ffmpeg}"})
            passed = False
        else:
            try:
                Path(output).expanduser().parent.mkdir(parents=True,
                                                      exist_ok=True)
                proc = subprocess.run(argv, capture_output=True, text=True,
                                      timeout=timeout_s)
                returncode = proc.returncode
                stderr_tail = (proc.stderr or "")[-2000:]
                executed = True
                if proc.returncode != 0:
                    passed = False
                    errors.append({
                        "rule": "ffmpeg_failed", "severity": "error",
                        "detail": f"ffmpeg exited {proc.returncode}: "
                                  f"{stderr_tail.strip()[-400:]}"})
                else:
                    output_duration = _probe_duration(output, ffprobe)
            except FileNotFoundError:
                passed = False
                errors.append({"rule": "ffmpeg_missing", "severity": "error",
                               "detail": f"ffmpeg executable not found: "
                                         f"{ffmpeg}"})
            except (OSError, subprocess.SubprocessError) as exc:
                passed = False
                errors.append({"rule": "ffmpeg_failed", "severity": "error",
                               "detail": f"ffmpeg run error: {exc}"})
    duration_ok = None
    if output_duration is not None:
        duration_ok = abs(output_duration - total) <= 0.25
    return {
        "schema": "post-edit/1", "tool": "film-pipeline",
        "passed": passed,
        "clip_count": n,
        "clips": norm,
        "total_duration_s": round(total, 3),
        "speed": default_speed,
        "include_audio": with_audio,
        "ffmpeg_command": argv,
        "ffmpeg_command_str": " ".join(shlex.quote(a) for a in argv),
        "execute": bool(execute), "executed": executed,
        "output": output, "returncode": returncode,
        "stderr_tail": stderr_tail,
        "output_duration_s": (round(output_duration, 3)
                              if output_duration is not None else None),
        "duration_matches_expected": duration_ok,
        "warnings": warnings, "errors": errors,
        "limit": ("trim/speed/concat assembly only — declaration+command "
                  "layer; the trimmed beat is only as clean as the source clip"),
    }


def trim_beat_clips(clips: list,
                    output: str,
                    speed: float | None = None,
                    execute: bool = False,
                    **kwargs) -> dict:
    """Alias of :func:`post_edit_concat` for beat-window trims."""
    return post_edit_concat(clips, output, speed=speed, execute=execute,
                            **kwargs)


# =====================================================================
# Flow front-end: prepare_shot
# =====================================================================

def prepare_shot(declaration: dict | None = None,
                 stillframe_dsl: str | None = None,
                 beat: str | None = None,
                 shot: str | None = None,
                 dsl_slug: str | None = None,
                 trace_id: str | None = None,
                 timeline: dict | None = None,
                 vector_layers: dict | str | None = None,
                 character_lock: dict | None = None,
                 skeleton: dict | None = None,
                 negative: list[str] | None = None,
                 metadata: dict | None = None,
                 skill_packs: dict | None = None,
                 review_checks: dict | None = None,
                 entity_time: dict | None = None,
                 blocking: dict | None = None,
                 start_frame: str | dict | None = None,
                 character_refs: list | str | None = None,
                 beat_window: list | dict | None = None,
                 require_i2v: bool = False,
                 full: bool = False) -> dict:
    """Prepare one shot for the Flow generation step (Flow stays outside).

    Inputs
      declaration    choreo prompt_compile declaration dict (character_weights,
                     facs, palette, timing, performance, negative, ...)
      stillframe_dsl  stillframe DSL text (the image spec)
      timeline       choreo timeline-spec dict (merged into declaration)
      vector_layers  vector-layer declaration dict {dial?, layers?,
                     couplings?, reference_frame?, proxies?} or {declaration,
                     scene} or a preset name (sword_clash|chase|
                     static_dialogue). Compiled into Flow prompt fragments
                     with the one-reference-frame rule (no subject absolute +
                     camera absolute double count); optional 'proxies' block
                     is embedded as review_spec.checks.vector_layers
      beat/shot/dsl_slug  trace/1 slug parts (used when trace_id is absent)
      trace_id       explicit trace/1 chain; wins over the slug parts
      character_lock / skeleton / negative / metadata  passed to stillgen
      skill_packs    override the auto repo commit pins (default: all 12)
      review_checks  extra Framecheck checks to embed in review_spec["checks"]
                     (contact/penetration/formation/motion/label/drift/
                     video_time/vector_layers/entity_time)
      entity_time    optional entity_time block: {"segments": [{t_start,
                     t_end, entity_time: [{entity, rate, color,
                     release_on_contact?}], evidence?}], "proxies": {...}}
                     segments are merged onto matching timeline segments (or
                     become the timeline when timeline is absent); proxies
                     is a config for Framecheck freeze/speed-contrast
                     proxies embedded as review_spec.checks.entity_time
                     {"freeze": {...}, "speed_contrast": {...}}
      blocking       optional action-blocking declaration (2026-12-19):
                     {layout, cast[{id, faction ally|enemy, lane/zone/at,
                     facing, weapon, off_hand, silhouette, colors}],
                     actions[{actor, verb, target, range, contact{part,
                     distance_m}, causation{contact_part, force_dir,
                     collapse}, off_hand, line}], movements[{actor, kind,
                     path, t_start, t_end}]}.  Merged onto the timeline when a
                     timeline is given (choreo timeline_compile also scans the
                     segment prose with the blocking principles and compiles
                     prompt fragments), otherwise compiled through choreo
                     compile_prompt.  Adds stage_passed.blocking.
      start_frame / character_refs / beat_window / require_i2v
                     harness principles 1+3 (2026-12-20): start_frame is the
                     stillgen first frame (Flow Frames/Ingredients), path/URL
                     string or {ref, prompt} object; character_refs is one or
                     more character sheet / identity references; beat_window is
                     [start_s, end_s] (or {start_s, end_s}) of the effective
                     beat to trim in post-edit (1.5-3.5 s ideal, 1.0-4.0 s
                     warns, 0.5-8.0 s hard).  When in scope (any of them given
                     or require_i2v=True) the result carries an i2v_anchor
                     block, flow.start_frame/character_refs/beat_window and
                     stage_passed.i2v_anchor — missing anchors warn by
                     default, error with require_i2v=True.  Without a
                     beat_window the first choreo recommended_beat_window
                     (clip_start_s/clip_end_s) is adopted.

    Returns a compact shot-pack/1 dict by default: flow prompt + negative +
    canonical palette + dimensions, review_spec (hand straight to
    review_output / post_gen_check), trace/1 with ``packs_hash`` and the
    failures only (``errors`` / ``warnings`` with ``fix`` / ``did_you_mean``),
    counts, ``stage_passed`` and ``i2v_anchor``.  The heavy stage bodies
    (``stages`` / ``declarations`` / the 12 x 40-hex ``skill_packs`` map) are
    omitted; ``full=True`` returns the original full shot-pack/1 unchanged.
    """
    if blocking is not None and not isinstance(blocking, dict):
        raise TypeError("blocking must be a dict declaration")
    # validate & normalize the I2V anchor / beat window inputs up front
    sf_norm = None if start_frame is None else _normalize_start_frame(start_frame)
    refs_norm = (None if character_refs is None
                 else _normalize_character_refs(character_refs))
    bw_meta = None
    if beat_window is not None:
        bw_start, bw_end = normalize_beat_window(beat_window)
        bw_meta = _beat_window_meta(bw_start, bw_end, source="declared")
    if not isinstance(require_i2v, bool):
        raise TypeError("require_i2v must be a bool")
    if declaration is None and timeline is None and vector_layers is None \
            and entity_time is None and blocking is None and not (
                stillframe_dsl and str(stillframe_dsl).strip()):
        raise ValueError(
            "prepare_shot needs at least one of: stillframe_dsl, declaration, "
            "timeline, vector_layers, entity_time, blocking")

    tid = build_trace_id(trace_id=trace_id, beat=beat, shot=shot, dsl=dsl_slug)

    # ----- entity_time overlay (per-segment entity_time + proxy config)
    entity_time_proxies = None
    if entity_time is not None:
        if not isinstance(entity_time, dict):
            raise TypeError("entity_time must be a dict with 'segments' "
                            "and/or 'proxies'")
        et_segments = entity_time.get("segments")
        et_proxies = entity_time.get("proxies")
        if et_proxies is not None:
            if not isinstance(et_proxies, dict):
                raise TypeError("entity_time.proxies must be a dict")
            entity_time_proxies = copy.deepcopy(et_proxies)
        if et_segments is not None:
            if not isinstance(et_segments, list) or not et_segments:
                raise ValueError("entity_time.segments must be a non-empty list")
            if timeline is None:
                timeline = {"stage": entity_time.get("stage", "explore"),
                            "segments": copy.deepcopy(et_segments)}
            else:
                timeline = copy.deepcopy(timeline)
                tl_segs = timeline.get("segments")
                if not isinstance(tl_segs, list):
                    raise ValueError("timeline.segments must be a list to "
                                     "merge entity_time")
                for i, et_seg in enumerate(et_segments):
                    if not isinstance(et_seg, dict):
                        raise TypeError(
                            f"entity_time.segments[{i}] must be a dict")
                    match = None
                    if "t_start" in et_seg and "t_end" in et_seg:
                        for ts in tl_segs:
                            if (isinstance(ts, dict)
                                    and ts.get("t_start") == et_seg["t_start"]
                                    and ts.get("t_end") == et_seg["t_end"]):
                                match = ts
                                break
                    if match is None and len(et_segments) == len(tl_segs):
                        match = tl_segs[i]
                    if match is None:
                        raise ValueError(
                            f"entity_time.segments[{i}] "
                            f"({et_seg.get('t_start')}-{et_seg.get('t_end')}s) "
                            "has no matching timeline segment")
                    match["entity_time"] = copy.deepcopy(
                        et_seg.get("entity_time"))
                    if "evidence" in et_seg:
                        match["evidence"] = copy.deepcopy(
                            et_seg["evidence"])
                    if "state_diff" in et_seg and "state_diff" not in match:
                        match["state_diff"] = copy.deepcopy(
                            et_seg["state_diff"])
        if timeline is None and entity_time_proxies is None:
            raise ValueError("entity_time needs 'segments' or 'proxies'")

    # ----- action blocking overlay (2026-12-19)
    if blocking is not None:
        if timeline is not None:
            timeline = copy.deepcopy(timeline)
            timeline["blocking"] = copy.deepcopy(blocking)
        elif declaration is not None:
            declaration = copy.deepcopy(declaration)
            declaration["blocking"] = copy.deepcopy(blocking)

    if skill_packs is None:
        pins = loader.repo_pins()
        missing_pins = loader.missing_pins(pins)
    else:
        pins = {str(k): str(v).lower() for k, v in dict(skill_packs).items()}
        missing_pins = []

    # ----- choreo: compile_prompt (+ timeline_compile when timeline is given)
    choreo_result = None
    timeline_result = None
    if declaration is not None or timeline is not None or blocking is not None:
        decl = dict(declaration or {})
        if timeline is not None:
            decl["timeline"] = timeline
        if blocking is not None and timeline is None and declaration is None:
            decl["blocking"] = copy.deepcopy(blocking)
        if tid is not None:
            decl["trace_id"] = tid
        choreo_result = motion_prompt_compile(decl)
        timeline_result = choreo_result.get("timeline_compile")

    # ----- vector layers (style/background/camera, 2026-12-19)
    vector_compile = None
    vector_decl: dict = {}
    vector_proxies = None
    if vector_layers is not None:
        vl = loader.choreo_vector_layers()
        if isinstance(vector_layers, str):
            vector_decl = _vector_preset(vector_layers)
            vector_scene = {}
        elif isinstance(vector_layers, dict):
            if "declaration" in vector_layers or "scene" in vector_layers:
                vector_decl = vector_layers.get("declaration") or {}
                vector_scene = vector_layers.get("scene") or {}
            else:
                vector_decl = vector_layers
                vector_scene = {}
        else:
            raise TypeError("vector_layers must be a declaration dict or a preset name")
        vector_compile = vl.compile_vector_prompt(vector_decl, scene=vector_scene)
        if isinstance(vector_decl.get("proxies"), dict):
            vector_proxies = dict(vector_decl["proxies"])

    # ----- stillframe + stillgen + Canvaslint
    sf_eval = sf_check = sf_palette = None
    sg = None
    lint = None
    if stillframe_dsl is not None and str(stillframe_dsl).strip():
        sf_eval = stillframe_evaluate(stillframe_dsl)
        sf_check = stillframe_check(stillframe_dsl)
        sf_palette = stillframe_palette(stillframe_dsl)
        sg = stillgen_compile(
            stillframe_dsl, character_lock=character_lock,
            skeleton=skeleton, negative=negative, trace_id=tid,
            metadata=metadata, skill_packs=pins, full=True,
        )
        lint = sg["canvaslint"]

    # ----- Flow prompt assembly (stillgen fragments first, then choreo)
    request = sg["request"] if sg else {}
    sg_fragments = list(request.get("prompt_fragments") or [])
    ch_fragments = list((choreo_result or {}).get("prompt_fragments") or [])
    vl_fragments = list((vector_compile or {}).get("prompt_fragments") or [])
    fragments: list[str] = []
    for frag in sg_fragments + ch_fragments + vl_fragments:
        if isinstance(frag, str) and frag.strip() and frag not in fragments:
            fragments.append(frag.strip())
    prompt = ", ".join(fragments)

    neg: list[str] = []
    for item in list(request.get("negative") or []) + list(
            (declaration or {}).get("negative") or []):
        if isinstance(item, str) and item.strip() and item not in neg:
            neg.append(item.strip())

    palette = sf_palette if sf_palette is not None else list(
        (declaration or {}).get("palette") or [])
    review_spec = copy.deepcopy(sg["framecheck_spec"]) if sg else None
    dimensions = None
    if review_spec and review_spec.get("dimensions"):
        dimensions = dict(review_spec["dimensions"])
    elif request.get("dimensions"):
        dimensions = dict(request["dimensions"])
    if review_spec is not None and review_checks:
        checks = dict(review_spec.get("checks") or {})
        checks.update(review_checks)
        review_spec["checks"] = checks
        if tid is not None and not review_spec.get("trace_id"):
            review_spec["trace_id"] = tid
    if review_spec is not None and vector_proxies is not None:
        checks = dict(review_spec.get("checks") or {})
        checks.setdefault("vector_layers", vector_proxies)
        review_spec["checks"] = checks
        if tid is not None and not review_spec.get("trace_id"):
            review_spec["trace_id"] = tid
    if entity_time_proxies is not None:
        if review_spec is None:
            review_spec = {"checks": {"entity_time": entity_time_proxies}}
            if tid is not None:
                review_spec["trace_id"] = tid
        else:
            checks = dict(review_spec.get("checks") or {})
            checks.setdefault("entity_time", entity_time_proxies)
            review_spec["checks"] = checks
            if tid is not None and not review_spec.get("trace_id"):
                review_spec["trace_id"] = tid

    stage_passed: dict[str, bool] = {}
    if sf_eval is not None:
        stage_passed["stillframe"] = bool(sf_eval.get("passed"))
    if sg is not None:
        stage_passed["stillgen"] = bool(sg["validate"].get("passed"))
        stage_passed["canvaslint"] = bool(lint.get("passed"))
    if timeline_result is not None:
        stage_passed["timeline_compile"] = bool(
            timeline_result.get("passed"))
    if vector_compile is not None:
        stage_passed["vector_layers"] = bool(vector_compile.get("passed"))
    blocking_stage = None
    if timeline_result is not None and timeline_result.get("blocking"):
        blocking_stage = timeline_result["blocking"]
    elif choreo_result is not None and choreo_result.get("blocking_compile"):
        blocking_stage = choreo_result["blocking_compile"]
    if blocking_stage is not None:
        blocking_ok = True
        if blocking_stage.get("validate") is not None:
            blocking_ok = blocking_ok and bool(
                blocking_stage["validate"].get("passed"))
        if blocking_stage.get("text_lint") is not None:
            blocking_ok = blocking_ok and bool(
                blocking_stage["text_lint"].get("passed"))
        stage_passed["blocking"] = blocking_ok

    # ----- beat trim & I2V anchor (2026-12-20, harness principles 1 + 3)
    timeline_bw = None
    if timeline_result is not None:
        timeline_bw = timeline_result.get("recommended_beat_windows") or None
    i2v_anchor = _i2v_anchor_report(
        sf_norm, refs_norm, bw_meta, require_i2v=require_i2v,
        timeline_windows=timeline_bw)
    if i2v_anchor["in_scope"]:
        stage_passed["i2v_anchor"] = bool(i2v_anchor["passed"])
    passed = all(stage_passed.values()) if stage_passed else True

    # ----- human_review / boundary notes (front-end side)
    hr_items: list[dict] = []
    for stage_name, verdict in (("stillframe", sf_eval),
                                ("stillgen", sg["validate"] if sg else None),
                                ("canvaslint", lint)):
        if not verdict:
            continue
        warnings = verdict.get("warnings") or []
        if warnings:
            rules = []
            for w in warnings:
                rule = w.get("rule") if isinstance(w, dict) else str(w)
                if rule and rule not in rules:
                    rules.append(rule)
            hr_items.append({
                "check": stage_name,
                "reason": f"{len(warnings)} warning(s): {', '.join(rules)}",
            })
    if timeline_result is not None and timeline_result.get("warnings"):
        hr_items.append({
            "check": "timeline_compile",
            "reason": f"{len(timeline_result['warnings'])} warning(s)",
        })
    if vector_compile is not None and vector_compile.get("warnings"):
        hr_items.append({
            "check": "vector_layers",
            "reason": f"{len(vector_compile['warnings'])} warning(s)",
        })
    if blocking_stage is not None:
        block_warnings = (list((blocking_stage.get("validate") or {}).get(
            "warnings") or []) + list((blocking_stage.get("text_lint") or {}).get(
                "warnings") or []))
        block_errors = (list((blocking_stage.get("validate") or {}).get(
            "errors") or []) + list((blocking_stage.get("text_lint") or {}).get(
                "errors") or []))
        if block_warnings or block_errors:
            rules_seen = []
            for item in block_warnings + block_errors:
                rule = item.get("rule")
                if rule and rule not in rules_seen:
                    rules_seen.append(rule)
            hr_items.append({
                "check": "blocking",
                "reason": (f"{len(block_warnings)} warning(s), "
                           f"{len(block_errors)} error(s): "
                           f"{', '.join(rules_seen)}"),
            })
    if i2v_anchor["in_scope"] and (i2v_anchor["warnings"]
                                    or i2v_anchor["errors"]):
        i2v_rules = [x["rule"] for x in
                     i2v_anchor["warnings"] + i2v_anchor["errors"]]
        hr_items.append({
            "check": "i2v_anchor",
            "reason": (f"{len(i2v_anchor['warnings'])} warning(s), "
                       f"{len(i2v_anchor['errors'])} error(s): "
                       f"{', '.join(i2v_rules)}"),
        })

    trace = {
        "trace_schema": "trace/1",
        "trace_id": tid,
        "content_hash": lint.get("content_hash") if lint else None,
        "skill_packs": pins,
        "skill_packs_missing": missing_pins,
    }

    pack = {
        "schema": "shot-pack/1",
        "tool": "film-pipeline",
        "passed": passed,
        "stage_passed": stage_passed,
        "trace": trace,
        "trace_id": tid,
        "flow": {
            "prompt": prompt,
            "prompt_fragments": fragments,
            "negative": neg,
            "palette": palette,
            "dimensions": dimensions,
            "references": list(request.get("references") or []),
            "conditions": list(request.get("conditions") or []),
            "start_frame": i2v_anchor["start_frame"],
            "character_refs": i2v_anchor["character_refs"],
            "beat_window": i2v_anchor["beat_window"],
        },
        "i2v_anchor": i2v_anchor,
        "review_spec": review_spec,
        "canvaslint": lint,
        "declarations": {
            "canvaslint_text": sg["canvaslint_text"] if sg else None,
            "framecheck_spec": review_spec,
        },
        "stages": {
            "stillframe": ({"evaluate": sf_eval, "check": sf_check,
                            "palette": sf_palette} if sf_eval else None),
            "stillgen": ({
                "validate": sg["validate"],
                "request": sg["request"],
                "parse_unsupported": sg["parse_unsupported"],
            } if sg else None),
            "choreo": choreo_result,
            "timeline": timeline_result,
            "vector_layers": vector_compile,
            "blocking": blocking_stage,
        },
        "human_review": {
            "required": bool(hr_items) or not passed,
            "items": hr_items,
            "always_human": list(_HUMAN_REVIEW_ALWAYS),
        },
        "limit": ("declaration completeness + compiled prompt only; Flow/model "
                  "compliance is not guaranteed and is not measured here"),
    }
    if full:
        return pack
    return _compact_shot_pack(pack)


# =====================================================================
# Compact shot-pack + two-stage gates (pre_gen_check / post_gen_check)
# =====================================================================

def _collect_pack_violations(pack: dict) -> list[dict]:
    """Flat list of compact issues across every stage of a full shot-pack."""
    stages = pack.get("stages") or {}
    out: list[dict] = []

    def add(items, stage):
        for it in items or []:
            if isinstance(it, dict):
                out.append(verify.compact_issue(it, stage))

    sf = stages.get("stillframe") or {}
    if sf.get("evaluate"):
        add(sf["evaluate"].get("errors"), "stillframe")
        add(sf["evaluate"].get("warnings"), "stillframe")
    sg = stages.get("stillgen") or {}
    if sg.get("validate"):
        add(sg["validate"].get("errors"), "stillgen")
        add(sg["validate"].get("warnings"), "stillgen")
    if pack.get("canvaslint"):
        add(pack["canvaslint"].get("errors"), "canvaslint")
        add(pack["canvaslint"].get("warnings"), "canvaslint")
    tl = stages.get("timeline")
    if tl:
        add(tl.get("errors"), "timeline_compile")
        add(tl.get("warnings"), "timeline_compile")
    vl = stages.get("vector_layers")
    if vl:
        add(vl.get("errors"), "vector_layers")
        add(vl.get("warnings"), "vector_layers")
    bl = stages.get("blocking")
    if bl:
        for key in ("validate", "text_lint"):
            sub = bl.get(key)
            if sub:
                add(sub.get("errors"), "blocking")
                add(sub.get("warnings"), "blocking")
    anc = pack.get("i2v_anchor")
    if anc:
        add(anc.get("errors"), "i2v_anchor")
        add(anc.get("warnings"), "i2v_anchor")
    return out


def _pack_losses(pack: dict) -> int:
    """Count the declared→compiled loss records (unsupported[]) across stages."""
    stages = pack.get("stages") or {}
    n = 0
    sg = stages.get("stillgen") or {}
    n += len(sg.get("parse_unsupported") or [])
    req = sg.get("request") or {}
    n += len(req.get("unsupported") or [])
    ch = stages.get("choreo") or {}
    n += len(ch.get("unsupported") or [])
    tl = stages.get("timeline") or {}
    n += len(tl.get("unsupported") or [])
    return n


def _compact_trace(trace: dict | None) -> dict:
    trace = dict(trace or {})
    pins = trace.pop("skill_packs", None)
    out = {
        "trace_schema": trace.get("trace_schema"),
        "trace_id": trace.get("trace_id"),
        "content_hash": trace.get("content_hash"),
        "packs_hash": verify.packs_hash(pins) if pins is not None else None,
        "skill_packs_count": len(pins) if isinstance(pins, dict) else None,
        "skill_packs_missing": trace.get("skill_packs_missing") or [],
    }
    return out


def _compact_shot_pack(pack: dict) -> dict:
    """Default shot-pack/1 view: summary + violations + core prompt only."""
    violations = _collect_pack_violations(pack)
    errors = [v for v in violations if v.get("severity") == "error"]
    warnings = [v for v in violations if v.get("severity") != "error"]
    flow = pack.get("flow") or {}
    c_flow = {k: flow.get(k) for k in (
        "prompt", "negative", "palette", "dimensions", "start_frame",
        "character_refs", "beat_window")}
    out: dict = {
        "schema": "shot-pack/1",
        "tool": "film-pipeline",
        "detail": "compact",
        "passed": bool(pack.get("passed")),
        "stage_passed": pack.get("stage_passed"),
        "trace": _compact_trace(pack.get("trace")),
        "trace_id": pack.get("trace_id"),
        "flow": c_flow,
        "counts": {"errors": len(errors), "warnings": len(warnings),
                   "losses": _pack_losses(pack)},
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if pack.get("i2v_anchor") is not None:
        out["i2v_anchor"] = pack["i2v_anchor"]
    if pack.get("review_spec") is not None:
        out["review_spec"] = pack["review_spec"]
    if pack.get("canvaslint") is not None:
        out["canvaslint"] = verify.compact_verdict(pack["canvaslint"],
                                                   "canvaslint")
    hr = pack.get("human_review") or {}
    out["human_review"] = {"required": bool(hr.get("required")),
                           "items": hr.get("items") or []}
    out["full_hint"] = ("compact shot-pack: pass full=True for stages / "
                        "declarations / the full skill_packs map")
    out["limit"] = pack.get("limit")
    return out


_GATE_LIMIT = (
    "0-cost code gate only: declaration/schema/hard constraints/forbidden "
    "words (pre_gen) or file/format/histogram/ffprobe/measurable pixel "
    "proxies (post_gen). Model compliance, mood and aesthetics stay with "
    "human_review"
)


def pre_gen_check(declaration: dict | None = None,
                  stillframe_dsl: str | None = None,
                  beat: str | None = None,
                  shot: str | None = None,
                  dsl_slug: str | None = None,
                  trace_id: str | None = None,
                  timeline: dict | None = None,
                  vector_layers: dict | str | None = None,
                  character_lock: dict | None = None,
                  skeleton: dict | None = None,
                  negative: list[str] | None = None,
                  metadata: dict | None = None,
                  skill_packs: dict | None = None,
                  review_checks: dict | None = None,
                  entity_time: dict | None = None,
                  blocking: dict | None = None,
                  start_frame: str | dict | None = None,
                  character_refs: list | str | None = None,
                  beat_window: list | dict | None = None,
                  require_i2v: bool = False,
                  forbidden: list[str] | None = None) -> dict:
    """① Pre-generation code gate (0 paid calls) — the [레포 계산] check.

    Runs the full prepare_shot pipeline (choreo compile/timeline_compile,
    Stillframe, stillgen, Canvaslint, vector layers, blocking, I2V anchor)
    plus a forbidden-word scan of the compiled prompt, and returns a
    compact gate/1 verdict: ``passed``, ``stage_passed``, ``errors`` /
    ``warnings`` (each with ``fix`` and ``did_you_mean``), ``counts``,
    trace fields.  When passed it carries the ready-to-generate ``prompt``,
    ``negative`` and ``review_spec`` so the caller goes straight to the
    paid step; when it fails the caller fixes ``errors[]`` in [레포 계산]
    and reruns — the generator is not called.
    """
    try:
        pack = prepare_shot(
            declaration=declaration, stillframe_dsl=stillframe_dsl,
            beat=beat, shot=shot, dsl_slug=dsl_slug, trace_id=trace_id,
            timeline=timeline, vector_layers=vector_layers,
            character_lock=character_lock, skeleton=skeleton,
            negative=negative, metadata=metadata, skill_packs=skill_packs,
            review_checks=review_checks, entity_time=entity_time,
            blocking=blocking, start_frame=start_frame,
            character_refs=character_refs, beat_window=beat_window,
            require_i2v=require_i2v, full=True,
        )
    except (TypeError, ValueError) as exc:
        detail = str(exc)
        issue = verify.compact_issue(
            {"rule": "input_invalid", "severity": "error",
             "detail": detail}, "input")
        issue.setdefault("fix", "fix the input in [레포 계산] and rerun "
                                "pre_gen_check")
        return {
            "schema": "gate/1", "gate": "pre_gen",
            "tool": "film-pipeline", "passed": False, "paid_calls": 0,
            "counts": {"errors": 1, "warnings": 0},
            "errors": [issue],
            "next": ("fix errors[] in [레포 계산] and rerun pre_gen_check — "
                     "do not call the generator"),
            "limit": _GATE_LIMIT,
        }

    violations = _collect_pack_violations(pack)
    errors = [v for v in violations if v.get("severity") == "error"]
    warnings = [v for v in violations if v.get("severity") != "error"]
    flow = pack.get("flow") or {}
    prompt = flow.get("prompt") or ""
    for hit in verify.scan_forbidden(prompt, forbidden):
        issue = verify.compact_issue(
            {"rule": "forbidden_word", "severity": "error",
             "detail": (f"forbidden word '{hit['word']}' appears "
                        f"{hit['count']}x in the prompt at {hit['positions']}")},
            "prompt")
        issue["fix"] = (f"remove or rephrase '{hit['word']}' in the "
                        "prompt/declaration before generating")
        errors.append(issue)

    passed = bool(pack.get("passed")) and not errors
    trace = pack.get("trace") or {}
    out: dict = {
        "schema": "gate/1",
        "gate": "pre_gen",
        "tool": "film-pipeline",
        "passed": passed,
        "paid_calls": 0,
        "stage_passed": pack.get("stage_passed"),
        "trace_id": pack.get("trace_id"),
        "content_hash": trace.get("content_hash"),
        "packs_hash": verify.packs_hash(trace.get("skill_packs")),
        "counts": {"errors": len(errors), "warnings": len(warnings),
                   "losses": _pack_losses(pack)},
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if passed:
        out["prompt"] = prompt
        out["negative"] = flow.get("negative") or []
        if pack.get("review_spec") is not None:
            out["review_spec"] = pack["review_spec"]
        out["next"] = ("generate with prompt (Flow) -> post_gen_check(frames, "
                       "review_spec)")
    else:
        out["next"] = ("fix errors[] in [레포 계산] and rerun pre_gen_check — "
                       "do not call the generator")
    hr = pack.get("human_review") or {}
    out["human_review"] = {"required": bool(hr.get("required")),
                           "items": hr.get("items") or []}
    out["limit"] = _GATE_LIMIT
    return out


def clip_gate_check(card: dict | list | str | None = None,
                    options: dict | None = None) -> dict:
    """Pre-generation clip-card lint/gate (0 paid calls, pure stdlib).

    ``card`` is one clip-card dict, an ordered list of clip cards, a cut-plan
    dict (``{"cuts": [...]}``) or a cut-plan JSON path.  Runs
    clip_gate.check_clip_card / check_clip_cards: freeze-end phrasing,
    single-rule overflow (>2 skill rules on one 3 s clip), missing victim
    reaction on contact/hit events, start-frame anchors (sash/belt/garment
    ends/weapon grip), seam continuity against the previous clip's end
    frame (override_reason records an intentional cut), and a non-blocking
    lip-sync review reminder when has_dialogue is true.  Every rule is
    overridable via overrides / checks / severity / strict — returns a
    structured clip-gate/1 verdict (passed = errors == 0).

    Pass ``options={'directing_gates': True}`` (card or list) to also run the
    fail-closed directing hard gates (Gates 2/3/4): repeated front
    bust/closeup angle, missing shot_purpose/camera_intent, static
    talking-head loop, unmotivated VFX (vfx_purpose + vfx_source +
    vfx_target contract), raw Hangul in the visual prompt, character-name
    labels and uniform (even) viseme timing.  For a cut list the same gates
    run via ``clip_gate.check_sequence_directing_gates(cuts)``.

    Add ``options={'pregen_declaration': True}`` (with or without
    ``directing_gates``) for the Gate 5 strict pre-generation declaration
    contract: every cut must declare shot_purpose, entity_lock,
    appearance_prop_flow, playback_speed_x and handle_overlap — missing,
    vague/placeholder or out-of-contract values are hard errors (fail-closed,
    each with the field + concrete fix) so no Flow credit is spent on an
    undeclared shot.

    #0.7 (opt-in, 2026-12-28) — mid_transition_keyframe_split (2+ state
    transitions in one clip, or 1 on a >=5 s take -> split into IMAGE
    keyframes A(start)->B(mid)->C(end), each 1.5-2.5 s, generated in
    parallel from the clean master anchor), frame_chaining_drift_risk
    (never re-extract a previous video's end frame for A/B/C) and
    turnaround_in_video_prompt (the 6-face turnaround is an IMAGE anchor
    rule only, not video prompt text).  They run when the card declares
    transitions / keyframes / turnaround, or with
    options={'mid_transition_split': True} /
    options={'turnaround_separation': True} to also scan prompt text;
    otherwise they stay 'skipped'.

    Opt-in card blocks (2026-12-29, each 'skipped' when not declared):
    motion {start, action, end} -> motion_breakdown (shape errors,
    camera-vs-action mixing warning in motion.action, freeze-end error in
    motion.end; compile_motion_text(motion) joins the slots into a prompt
    line); review {verdict: KEEP|CHECK|revise, note} -> take_review (enum /
    note errors, KEEP vs failing review_output/post_gen_check verdict
    contradiction warning for the same trace_id; templates/take_ledger.json);
    voice_lang / sub_lang -> language_declaration (non-empty string check,
    on-screen subtitle text risk error unless allow_text_in_frame: true;
    compile_language_clause(voice_lang, sub_lang) builds the closing clause).
    Opt-in warnings from the 3rd film postmortem (2026-12-29, [가설/힌트] —
    실전 메모 기반, A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님;
    warning only, 'skipped' when not declared): stitch_frame_stability —
    a mid-action seam (motion_cut / match_on_motion / mid_action_cut via
    motion_cut, stitch_frame, seam, match_on_motion fields) stitched on an
    unstable frame (airborne / takeoff / jump_start / feet_off_ground ...)
    -> clip_stitch_frame_airborne warning (발이 땅에 붙은 0.25초 앞 칸 등
    안정된 진행 프레임으로 이동 권장); previz_proxies — a previz/doll proxy
    entry that declares a fluid/particle (water droplets, fire, smoke ...)
    -> clip_previz_fluid_shape_proxy warning (단순 도형 프록시를 참조 영상에
    넣으면 '실제 물보라'를 글로 써도 구슬/도형으로 렌더될 수 있음 — 유체·
    입자는 프리비즈에서 제거 권장).

    Opt-in visual style / composition reference rules (2026-12-31, warning
    only, 'skipped' unless the card/options declare them):
    sky_cloud_sea_gradient — 하늘·구름·바다 3원칙(하늘은 세로 방향 변화:
    채도 높음→낮음·명도 낮음→높음; 구름은 외곽선 선명·내부 부드러움·배경
    매끄러움; 청록 그라데이션 바다 표면에 가느다란 은빛 반짝임). The chosen
    prompt text is a proxy: a missing principle ->
    clip_sky_cloud_sea_gradient_missing, flat/uniform/cloudless sky wording
    -> clip_sky_cloud_sea_gradient_conflict; both carry rewrite_hint =
    compile_sky_cloud_sea_clause(). mucha_closed_loop_gaze — 무하 순환 시선
    구도(꽃·줄기·곡선으로 얼굴을 한 바퀴 감싸 시선이 ①→②→③→④ 얼굴→⑤→①
    폐루프): missing enclosing flowers/curves or the loop path ->
    clip_mucha_closed_loop_missing; gaze-out-of-frame wording ->
    clip_mucha_gaze_leak (negated forms ignored); rewrite_hint =
    compile_mucha_closed_loop_clause().

    Opt-in reference leak / identity / repair rules (2026-12-31, warning
    only, 'skipped' unless the card/options declare them):
    reference_sheet_leak_guard — first_frame_is_reference_sheet: true ->
    a missing declaration (first frame is a reference sheet & not part of
    the film / hard cut to shot 1 / never shown again) ->
    clip_reference_sheet_declaration_missing; a missing white-background /
    divider-line / panel-grid exclusion clause ->
    clip_reference_sheet_panel_exclusion_missing; rewrite_hint =
    compile_reference_sheet_header(panels, mob_desaturation).
    identity_marker_floor — declared identity_markers (and/or rigid_parts /
    soft_parts) -> fewer than min_visible_markers (default 2) mentioned in
    the shot prompt -> clip_identity_marker_floor_unmet; a rigid part paired
    with a bend/stretch/deform verb in the same clause ->
    clip_rigid_part_deform. repair_3line_contract — repair_mode: true or
    repair_contract {keep, fix, pass_criterion} -> empty line ->
    clip_repair_contract_incomplete; pass_criterion without a visible
    outcome -> clip_repair_pass_criterion_not_visible. Pure helper
    diagnose_frame_drift(shape_mismatch, position_mismatch,
    repeated_action) -> reference_sheet | previous_cut_last_frame |
    trim_edit_point.

    Opt-in DeepDive 9원칙 rules (2026-12-31, warning only, 'skipped' unless
    declared): end_frame_guard — end_frame / has_end_frame: true /
    end_frame_spec -> clip_end_frame_checklist_missing, incomplete
    end_frame_spec (is_exact_end_moment · reachable_in_duration ·
    result_state_not_pose · same_headcount_and_positions) ->
    clip_end_frame_spec_incomplete (previous-last-frame -> next START frame
    chaining does not trigger). camera_facing_gaze_guard —
    enforce_non_camera_gaze: true -> lens-facing wording (가슴을 렌즈 ·
    카메라를 향해 · facing the camera · looking directly at camera) ->
    clip_camera_facing_gaze unless allow_fourth_wall: true.
    single_color_light_bleed_guard — enforce_light_falloff: true -> bare
    colored artificial/local light (붉은 조명 · 파란 빛 · red lighting ·
    neon blue light) missing local falloff or surface base colors ->
    clip_single_color_light_bleed (natural sky/sea gradients exempt).
    handoff_and_obstacle_side_guard — handoff_action /
    obstacle_side_required / two_hand_action ->
    clip_handoff_recipient_hand_missing / clip_obstacle_side_missing /
    clip_two_hand_roles_missing. multishot_min_duration_and_carryover —
    multishot_cuts / carryover_states -> generation cut under 1.0 s ->
    clip_multishot_cut_too_short; missing carryover state ->
    clip_carryover_state_missing (gen_duration_s enforced, short
    edit_duration_s allowed with a "trim in post" note).
    rule_conflict_resolution — cross-rule conflict layer:
    clip_conflict_first_frame_mode (reference-sheet first frame +
    frame_chain / start_frame_is_previous_last -> keep previous_last_frame
    as frame 1 and move the reference sheet to an @ImageN design-reference
    slot, or disable chaining); natural gradients exempt; mucha_closed_loop_
    gaze / is_symbolic_loop auto-allow fourth-wall gaze; shot_size ECU /
    SILHOUETTE relaxes the identity marker floor to 1, INSERT / DETAIL to 0.
    Info-only resolutions appear in notes[].

    Opt-in kolbo failure-catalog rules (2026-12-31, MIT License —
    Zoharvan12/kolbo-skills failure-catalog.md + blocking-continuity.md,
    pushed 2026-12-29; warning only, deterministic, 0 new tools): every skip
    records {check, status: "skipped", unexecuted_reason} in unexecuted[].
    no_prior_take_frame_ref — model_mode (seedance_multi_dna |
    flow_i2v_chain) -> storyboard still / prior-take frame ref ->
    clip_prior_take_frame_ref (missing mode -> skipped
    model_mode_undeclared; flow_i2v_chain -> skipped
    conflict_resolved_flow_i2v_chain). camera_axis_side_and_geography —
    camera.axis_side / geography_block / multi_shot_single_dialogue ->
    clip_camera_axis_side_flip / clip_camera_axis_geography_missing (else
    skipped camera_axis_undeclared). realtime_no_slowmo_and_jump_beats —
    jump beat / realtime_policy / slow_motion -> clip_jump_beat_incomplete /
    clip_realtime_policy_unstated (else skipped motion_policy_undeclared).
    negative_two_cast_tag_guard — negation + >= 2 @Name cast tags ->
    clip_negative_two_cast_tag (0/1 tag -> skipped
    fewer_than_two_cast_tags). no_music_extended_guard — audio_policy
    music/bgm -> skipped conflict_resolved_music_mode; no_music /
    "no music" without riser/stinger/drone/bass hit ->
    clip_no_music_underspecified (else skipped no_music_policy_undeclared).
    unnamed_standin_guard — cast_tags / dna_tags -> untagged stand-in ->
    clip_unnamed_standin (else skipped cast_tags_undeclared).
    call_budget_and_start_state_guard — call_shots / call_duration_s ->
    marked shots (dialogue/props/contact) gen_duration_s over <= 7 shots /
    <= 20 s (call_kind repair <= 5 / <= 14 s) -> clip_call_budget_exceeded;
    call_index >= 2 without [START STATE] / start_state ->
    clip_start_state_missing (no metadata -> skipped
    call_metadata_undeclared; no call_index -> skipped
    call_index_undeclared). rule_conflict_resolution extended: (6)
    no_prior_take_frame_ref vs frame_chain / end_frame_guard, (7)
    no_music_extended_guard vs MV/BGM track, (8) call budget vs fast MV
    montage (edit_duration_s vs gen_duration_s, trim in post), (9)
    realtime guard vs intentional slow motion, (10) axis flip vs explicit
    transition.
    """
    if card is None:
        raise ValueError("clip_gate_check needs a clip card dict or a list "
                         "of clip cards")
    if isinstance(card, str):
        card = _load_cut_plan(card)
    if isinstance(card, (list, tuple)):
        return clip_gate.check_clip_cards(list(card), options=options)
    if isinstance(card, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(card.get(key), list):
                return clip_gate.check_clip_cards(list(card[key]),
                                                 options=options)
        return clip_gate.check_clip_card(card, options=options)
    raise TypeError("card must be a clip-card dict or a list of clip cards")


def _load_cut_plan(path: str):
    """Cut-plan JSON path -> list of cut dicts (accepts a plan dict too)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(data.get(key), list):
                return list(data[key])
        return data
    return data


def pregen_declaration_check(cuts: list | dict | str | None = None,
                             options: dict | None = None) -> dict:
    """Gate 5 STRICT pre-generation declaration contract (0 paid calls).

    Every cut in ``cuts`` (list, ``{"cuts": [...]}`` plan dict or JSON path)
    must explicitly declare all five fields before generation:

    * ``shot_purpose`` — one concrete sentence: why this cut exists
    * ``entity_lock`` — the locked world anchor (anchor ref / prev_end_frame /
      non-empty object naming anchor + entities)
    * ``appearance_prop_flow`` — ``cumulative_damage`` / ``intentional_transform``
      (with ``changes`` describing what accumulates/changes) or ``unchanged``
    * ``playback_speed_x`` — numeric 1.0–1.35× (default 1.25–1.30×); below 1.0
      needs intentional_slowmo, above 1.35 needs intentional_fast_forward /
      speed_ramp_effect
    * ``handle_overlap`` — false (anchor/still cut) or an overlap declaration
      ``{enabled: true, overlap_s: 2.0–3.0, in_s, k: 1.000, match_mode:
      hard_cut_at_match | angle_cut_or_whip_fallback, seed_from}`` that agrees
      with the cut's seed (``seed_source: overlap:<prev>@f<n>``)

    Missing / empty -> ``clip_pregen_declaration_missing``; placeholder or
    meaningless text (tbd / n/a / none / any / 없음 / 미정 / bare boolean) ->
    ``clip_pregen_declaration_vague``; wrong type or out-of-contract value ->
    ``clip_pregen_declaration_invalid``.  All are fail-closed errors with the
    ``field`` and a concrete per-field ``fix``.  Overridable like every other
    clip_gate rule via overrides / checks / severity.
    """
    if cuts is None:
        raise ValueError("pregen_declaration_check needs a cut list, plan "
                         "dict or cut-plan JSON path")
    return clip_gate.check_pregen_declaration(cuts, options=options)


def model_fit_check(cuts: list | dict | str | None = None,
                    model: str = "generic",
                    options: dict | None = None) -> dict:
    """Model capability profile fit check (0 paid calls), stdlib only.

    Checks every cut against the profile for ``model`` in model_profiles.json
    (max_duration_s, max_resolution, max_independent_subjects,
    fast_action_risk, prop_count_conservation, crossing clip identity,
    prompt density) and returns ``model-fit/1`` with actionable ``fix`` +
    ``recommended_model`` per issue and at the top level.  ``cuts=None`` (or
    ``model="list"``) lists the supported models with their evidence status;
    an unknown model is a fail-closed ``model_profile_unknown`` error that
    carries ``supported_models``.
    """
    return model_profiles.check_model_fit(cuts, model=model, options=options)


def action_physics_check(cuts: list | dict | str | None = None,
                         strict: bool = False,
                         options: dict | None = None) -> dict:
    """#0.4 ACTION_PHYSICS — combat/action choreography physics gate (0 paid).

    Evaluates five physical choreography dimensions per combat/action cut and
    returns ``action-physics/1``: ``weight_transfer`` (center-of-gravity /
    stance shift), ``recoil_reaction`` (follow-through / impact recoil),
    ``transition_gap`` (anticipation + recovery/reset gap >= 0.2 s between
    consecutive actions), ``weapon_space_fit`` (``weapon_reach`` unarmed /
    short / long x ``available_space`` open / tight / confined) and
    ``footwork_pivot`` (step change / footwork / pivot).

    Opt-in: cuts without an ``action_physics`` block are skipped (combat cues
    only warn ``action_physics_undeclared``); ``strict=True`` is fail-closed
    and reads undeclared combat cuts from their prompt cues.  A declared
    ``action_physics`` block opts in and missing dimensions are errors.
    ``options`` accepts ``overrides`` / ``waivers``, ``severity`` / ``checks``,
    ``disabled`` and ``min_gap_s``.
    """
    return action_physics.action_physics_check(cuts, strict=strict,
                                               options=options)


def clip_gate_check_cards(cards: list,
                          options: dict | None = None) -> dict:
    """Ordered list of clip cards -> aggregated clip-gate/1 (seam chained)."""
    if not isinstance(cards, (list, tuple)):
        raise TypeError("cards must be a list of clip-card dicts")
    return clip_gate.check_clip_cards(list(cards), options=options)


def video_audit_check(video: str | None = None,
                      platform: str = "tiktok",
                      options: dict | None = None,
                      ffmpeg: str = "ffmpeg",
                      ffprobe: str = "ffprobe") -> dict:
    """Post-generation render audit of one finished video (0 paid calls).

    Read-only measurement of the encoded file through video_audit (stdlib +
    ffmpeg/ffprobe CLI): frozen_share, still_runs, black_cuts (hard cut to
    black), letterbox, cut_rate (flash cut / fast pace, band 0.19-0.52
    cuts/s), long_still (> 5.3 s), loudness (-14 LUFS ± 1.5, true peak <= -1
    dBTP), delivery (9:16).  Returns video-audit/1: passed, verdict, counts,
    checks, warnings/errors/overrides, skipped, measurements, diagnostics
    (non-fatal Ref 1+2 telemetry — never changes passed/verdict).  Warnings are
    non-blocking by default; every rule is overridable (options overrides /
    checks / severity / strict / thresholds).
    """
    if video is None or not str(video).strip():
        raise ValueError("video_audit_check needs a video path")
    return video_audit.audit_video(str(video), platform=platform,
                                   options=options, ffmpeg=ffmpeg,
                                   ffprobe=ffprobe)


def motion_qa_check(video: str | None = None, clip_b: str | None = None,
                    options: dict | None = None, ffmpeg: str = "ffmpeg",
                    ffprobe: str = "ffprobe") -> dict:
    """Motion QA on a finished video (0 paid calls, stdlib + ffmpeg/ffprobe).

    Ported from ayase0307/h3-combat-impact (MIT License, Copyright (c) 2026
    ayase0307).  Without ``clip_b`` -> ``motion-qa/1``: 24fps-normalised
    motion curve, end_stall (last 2 s / middle < 0.60), opening_weak
    (opening 0.8 s < 0.50 x middle), low_motion_span_s (> 0.8 s under 35 %
    of overall), peak_count (< 4 advisory for action clips), footplant_slide
    (border >= 18.5 and border/centre >= 1.35 per second — heuristic) and
    sharpness proxy (grey Laplacian variance median / p10) + real fps and
    2:3 pulldown.  With ``clip_b`` -> ``motion-qa-seam/1``: seam dead-spot
    check (boundary frame diff < 0.50 x median of +-8 neighbours = dead
    seam; < 0.70 weak).
    """
    if video is None or not str(video).strip():
        raise ValueError("motion_qa_check needs a video path")
    if clip_b is not None and str(clip_b).strip():
        return motion_qa.check_seam(str(video), str(clip_b), options=options,
                                    ffmpeg=ffmpeg, ffprobe=ffprobe)
    return motion_qa.motion_qa(str(video), options=options, ffmpeg=ffmpeg,
                               ffprobe=ffprobe)


def match_overlap_frame_check(prev_clip: str | None = None,
                              next_clip: str | None = None,
                              prev_cut_out_s: float | None = None,
                              prev_frame: str | None = None,
                              prev_motion_vec: list | None = None,
                              options: dict | None = None,
                              ffmpeg: str = "ffmpeg",
                              ffprobe: str = "ffprobe") -> dict:
    """Physical handle-overlap frame matcher on a chained I2V shot (0 paid).

    Reference = ``prev_clip`` at ``prev_cut_out_s`` (incoming motion vector
    from the previous frame) or ``prev_frame`` + optional ``prev_motion_vec``
    ``[dx, dy]`` source px/frame.  Scans ``next_clip`` raw frames inside
    ``options['search_start_s'..'search_end_s']`` (default 1.8-3.5 s) and
    scores visual MAE, relative edge-structure diff, background alignment
    shift and Lucas-Kanade motion direction continuity.  Returns
    ``overlap-match/1``: best_frame_idx / best_time_s, composite_error,
    visual_diff, edge_diff, motion_dir_delta_deg, bg_shift_px,
    tolerance_epsilon, within_tolerance, recommended_action
    (hard_cut_at_match | angle_cut_or_whip_fallback) and top_candidates.
    """
    if next_clip is None or not str(next_clip).strip():
        raise ValueError("match_overlap_frame_check needs next_clip")
    has_prev_clip = bool(prev_clip and str(prev_clip).strip())
    has_prev_frame = bool(prev_frame and str(prev_frame).strip())
    if not has_prev_clip and not has_prev_frame:
        raise ValueError("match_overlap_frame_check needs prev_clip "
                         "(+ prev_cut_out_s) or prev_frame")
    if has_prev_clip and prev_cut_out_s is None:
        raise ValueError("match_overlap_frame_check needs prev_cut_out_s "
                         "with prev_clip")
    return overlap_match.match_overlap_frame(
        prev_clip=prev_clip, next_clip=next_clip,
        prev_cut_out_s=prev_cut_out_s, options=options,
        prev_frame=prev_frame, prev_motion_vec=prev_motion_vec,
        ffmpeg=ffmpeg, ffprobe=ffprobe)


def extract_overlap_seed_check(clip: str | None = None,
                               cut_out_s: float | None = None,
                               overlap_s: float = 2.5,
                               out_path: str | None = None,
                               ffmpeg: str = "ffmpeg",
                               ffprobe: str = "ffprobe") -> dict:
    """Extract ``C(n-1)`` at ``cut_out_s - overlap_s`` as the next I2V seed.

    Default overlap_s = 2.5 s inside the 2.0-3.0 s preroll handle.  Writes
    the frame PNG to out_path (default next to the clip) and returns
    ``overlap-seed/1``: seed_time_s, seed_frame_index, overlap_within_rule,
    out_path, written.
    """
    if clip is None or not str(clip).strip():
        raise ValueError("extract_overlap_seed_check needs clip")
    if cut_out_s is None:
        raise ValueError("extract_overlap_seed_check needs cut_out_s")
    return overlap_match.extract_overlap_seed(
        clip, cut_out_s, overlap_s=overlap_s, out_path=out_path,
        ffmpeg=ffmpeg, ffprobe=ffprobe)


def hangul_viseme_prompt_check(text: str | None = None,
                               start_s: float = 0.0,
                               duration_s: float | None = None,
                               max_beats: int = 8,
                               include_syllables: bool = False,
                               syllable_timings: list | None = None) -> dict:
    """Hangul lyric -> physical lip/jaw viseme beats + prompt hint (0 paid).

    Pure stdlib.  Decomposes Hangul syllables (choseong/jungseong/jongseong)
    and maps Hunminjeongeum articulatory categories to visceral mouth states
    (순음 ㅁ/ㅂ/ㅃ/ㅍ = LIPS_CLOSED anchors, 치음 = NARROW_SLIT, 설음 =
    SLIGHT_OPEN_TONGUE, 아음 = OPEN_BACK, 후음 = NEUTRAL_PASS; vowels ->
    WIDE_OPEN / MID_OPEN / ROUND_SMALL / ROUND_PUCKER / FLAT_WIDE /
    SMILE_SLIT + brief diphthong transitions).  Archaic Hunminjeongeum
    letters (ㅸ ㆄ ㅱ ㅿ ㆆ ㆍ ㆎ) map to their phoneme visemes.  The emitted
    prompt hint is 100% English mouth-shape descriptions (no Hangul glyphs).

    Pass ``syllable_timings`` [(syllable, start_s, end_s) in post-cut
    coordinates] for non-even timing: held vowels keep their long span,
    fast pickups their short span and rest gaps say 'lips softly closed' —
    every window gets a pace + duration tag (rapid/steady/long/held, brief
    rest).  Without timings on >= 4 syllables ``timing_mode`` is flagged
    ``uniform_estimate``.  Returns ``hangul-viseme-prompt/1``: beats,
    bilabial_anchors, visemes, prompt_hint, timing_mode.
    """
    if text is None:
        raise ValueError("hangul_viseme_prompt_check needs text")
    return hangul_visemes.viseme_prompt_report(
        str(text), start_s=start_s, duration_s=duration_s,
        max_beats=max_beats, include_syllables=include_syllables,
        syllable_timings=syllable_timings)


def identity_gate_check(cuts=None, manifest=None, clip=None, cast_id=None,
                        options: dict | None = None,
                        max_chain: int | None = None,
                        ffmpeg: str = "ffmpeg",
                        ffprobe: str = "ffprobe") -> dict:
    """#0.1 CHARACTER_ID_LOCK hard gate — fail-closed identity lock (0 paid).

    Three checks, all returning ``identity-gate/1`` (``passed``, ``verdict``,
    ``errors``, ``metrics``, ``fix``):

    * ``cuts`` -> ``check_overlap_chain_depth`` (hard ``overlap_chain_too_deep``
      when more than ``max_chain`` (default 2) consecutive cuts seed from
      ``overlap:*`` without resetting to a canonical cast anchor) and, when
      ``manifest`` is given, ``check_cast_id_registration`` (hard
      ``missing_cast_id`` / ``unregistered_cast_id`` against the canonical
      ``cast-manifest/1``: cast_1..cast_N with anchor_path, hair/eye hints,
      outfit_lock, style_ref, optional anchor_signature).
    * ``clip`` + ``cast_id`` + ``manifest`` -> ``compare_cut_identity``:
      samples the cut (image or clip at ``in_s``/mid/tail) and compares it
      against the cast anchor signature — palette cosine, hue cosine,
      edge/line-density style ratio, skin-tone shift, skin-coverage
      (character-count proxy) and intra-clip start↔tail drift.  Hard errors
      ``identity_drift_blocked`` / ``style_drift_blocked`` below thresholds
      (tunable via options: min_palette_similarity 0.75, min_style_similarity
      0.65, max_skin_tone_shift_deg 30, internal palette 0.78 / style 0.60 /
      skin-luma 35 ...).  Pixel proxies only — a face-embedding model is
      stronger for fine facial identity; human review still checks the face.
    * ``manifest`` alone -> manifest validity report (``cast_anchor_missing``).
    """
    return identity_gate.check_identity_gate(
        cuts=cuts, manifest=manifest, clip=clip, cast_id=cast_id,
        options=options, max_chain=max_chain, ffmpeg=ffmpeg,
        ffprobe=ffprobe)


def post_gen_check(frames=None, spec: dict | None = None,
                   trace_id: str | None = None,
                   extra_checks: dict | None = None,
                   video: str | None = None,
                   black_luma: float = 16.0,
                   black_ratio: float = 0.98,
                   min_duration_s: float | None = None,
                   max_duration_s: float | None = None,
                   require_audio: bool = False,
                   silence_db: float = -50.0,
                   run_framecheck: bool = True,
                   full: bool = False,
                   ffprobe: str = "ffprobe",
                   ffmpeg: str = "ffmpeg") -> dict:
    """② Post-generation code gate (0 paid calls) — files first, eyes last.

    Step 1 (always): lightweight file gate — exists, non-empty, decodes,
    resolution vs the declared dimensions, black frame (PIL luma histogram),
    and for ``video``: ffprobe duration / video+audio stream / resolution
    and ffmpeg volumedetect silence.
    Step 2 (when ``spec``/``extra_checks`` given): Framecheck measurable
    proxies through review_output (palette, dimensions, contact,
    video_time, vector_layers, entity_time …).
    Anything the code cannot judge stays in ``human_review.items`` for the
    eye/VLM pass.  ``full=True`` attaches the whole review-output/1.
    """
    if frames is None and video is None:
        raise ValueError("post_gen_check needs frames and/or video")
    spec = dict(spec or {})
    tid = trace_id if trace_id is not None else spec.get("trace_id")
    frame_list: list[str] = []
    if frames is not None:
        if isinstance(frames, (str, Path)):
            frame_list = [str(frames)]
        elif isinstance(frames, (list, tuple)):
            if not frames:
                raise ValueError("frames list is empty")
            frame_list = [str(f) for f in frames]
        else:
            raise TypeError(
                "frames must be an image path or a list of image paths")

    checks_cfg: dict = {}
    if isinstance(spec.get("checks"), dict):
        checks_cfg.update(spec["checks"])
    if extra_checks:
        checks_cfg.update(extra_checks)
    dims = spec.get("dimensions") if isinstance(spec.get("dimensions"), dict) else {}
    dim_cfg = (checks_cfg.get("dimensions")
               if isinstance(checks_cfg.get("dimensions"), dict) else {})
    width = dim_cfg.get("width", dims.get("width"))
    height = dim_cfg.get("height", dims.get("height"))

    errors: list[dict] = []
    warnings: list[dict] = []

    def _add(bucket, rule, detail, stage, fix=None):
        issue = verify.compact_issue(
            {"rule": rule, "severity": "error" if bucket is errors else "warning",
             "detail": detail}, stage)
        if fix and "fix" not in issue:
            issue["fix"] = fix
        bucket.append(issue)

    file_checks: dict = {"frames": [], "video": None}
    for path in frame_list:
        fc = verify.check_image_file(
            path, width=width, height=height,
            black_luma=black_luma, black_ratio=black_ratio)
        file_checks["frames"].append(fc)
        if not fc.get("exists"):
            _add(errors, "file_missing", f"frame not found: {path}",
                 "frame", "generate the frame first or fix the path")
            continue
        if fc.get("error"):
            _add(errors, fc["error"],
                 fc.get("detail") or f"{path}: {fc['error']}", "frame")
            continue
        for rule in fc.get("errors") or []:
            if rule == "black_frame":
                detail = (f"{Path(path).name}: black_ratio "
                          f"{fc.get('black_ratio')} (luma <= {black_luma}) "
                          f"mean_luma {fc.get('mean_luma')}")
            else:
                detail = (f"{Path(path).name}: {fc.get('width')}x"
                          f"{fc.get('height')} != declared {width}x{height}")
            _add(errors, rule, detail, "frame")
    sizes = {(f.get("width"), f.get("height"))
             for f in file_checks["frames"] if f.get("width")}
    if len(sizes) > 1:
        _add(warnings, "frame_size_mixed",
             f"frame sizes differ across the sequence: {sorted(sizes)}",
             "frame")

    if video is not None:
        vp = verify.probe_video(video, ffprobe=ffprobe)
        file_checks["video"] = vp
        if vp.get("available") is False:
            _add(warnings, "ffprobe_unavailable",
                 vp.get("note") or "ffprobe not available", "video")
        elif not vp.get("exists"):
            _add(errors, "file_missing", f"video not found: {video}", "video")
        elif not vp.get("ok"):
            _add(errors, vp.get("error") or "file_unreadable",
                 vp.get("detail") or f"{video}: unreadable", "video")
        else:
            if not vp.get("has_video"):
                _add(errors, "video_stream_missing",
                     f"{Path(video).name}: no video stream", "video")
            dur = vp.get("duration_s")
            if dur is not None:
                if min_duration_s is not None and dur < float(min_duration_s):
                    _add(errors, "duration_out_of_range",
                         f"duration {dur}s < min {min_duration_s}s", "video")
                if max_duration_s is not None and dur > float(max_duration_s):
                    _add(errors, "duration_out_of_range",
                         f"duration {dur}s > max {max_duration_s}s", "video")
            vinfo = vp.get("video") or {}
            if width is not None and vinfo.get("width") not in (None, int(width)):
                _add(errors, "dimensions_mismatch",
                     f"video {vinfo.get('width')}x{vinfo.get('height')} != "
                     f"declared {width}x{height}", "video")
            if height is not None and vinfo.get("height") not in (None, int(height)):
                _add(errors, "dimensions_mismatch",
                     f"video {vinfo.get('width')}x{vinfo.get('height')} != "
                     f"declared {width}x{height}", "video")
            if require_audio and not vp.get("has_audio"):
                _add(errors, "audio_stream_missing",
                     f"{Path(video).name}: no audio stream", "video")
            elif vp.get("has_audio"):
                vol = verify.measure_volume(video, ffmpeg=ffmpeg)
                file_checks["audio"] = vol
                if vol.get("available") is False:
                    _add(warnings, "ffmpeg_unavailable",
                         vol.get("note") or "ffmpeg not available", "video")
                elif vol.get("measured") and vol.get("mean_db") is not None \
                        and vol["mean_db"] <= float(silence_db):
                    bucket = errors if require_audio else warnings
                    _add(bucket, "audio_silent",
                         f"mean_volume {vol['mean_db']} dB <= {silence_db} dB",
                         "video")

    framecheck = None
    review = None
    files_ok = all(f.get("ok") for f in file_checks["frames"])
    if (frame_list and files_ok and run_framecheck
            and (spec or extra_checks)):
        try:
            review = review_output(frame_list, spec=spec or None,
                                   trace_id=tid, extra_checks=extra_checks)
        except Exception as exc:  # missing frame etc. already reported
            _add(errors, "framecheck_error", str(exc)[:200], "framecheck")
        if review is not None:
            framecheck = {
                "passed": review.get("passed"),
                "verdict": review.get("verdict"),
                "checks": {name: (res.get("verdict") if isinstance(res, dict)
                                  else None)
                           for name, res in (review.get("checks") or {}).items()},
                "failed_checks": review.get("failed_checks") or [],
                "skipped": review.get("skipped") or [],
            }
            for failed in review.get("failed_checks") or []:
                name = failed.get("check")
                res = (review.get("checks") or {}).get(name) or {}
                det = None
                for key in ("errors", "warnings"):
                    items = res.get(key) or []
                    if items:
                        det = items[0].get("detail") if isinstance(
                            items[0], dict) else str(items[0])
                        break
                if not det:
                    det = f"framecheck {name}: verdict {res.get('verdict')}"
                _add(errors, name or "framecheck", det, "framecheck")

    human_items: list[dict] = []
    if review is not None:
        human_items.extend((review.get("human_review") or {}).get("items") or [])
        for item in review.get("skipped") or []:
            if item not in human_items:
                human_items.append(item)
    passed = not errors
    if not passed:
        verdict = "fail"
    elif human_items or (review is not None
                         and review.get("verdict") == "human_review"):
        verdict = "human_review"
    else:
        verdict = "pass"
    out: dict = {
        "schema": "gate/1",
        "gate": "post_gen",
        "tool": "film-pipeline",
        "passed": passed,
        "verdict": verdict,
        "paid_calls": 0,
        "frames": frame_list,
        "file_checks": file_checks,
        "counts": {"errors": len(errors), "warnings": len(warnings)},
    }
    if framecheck is not None:
        out["framecheck"] = framecheck
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if review is not None and review.get("suggestions") is not None:
        out["suggestions"] = review.get("suggestions")
    out["human_review"] = {"required": bool(human_items),
                           "items": human_items}
    if full and review is not None:
        out["review_output"] = review
    if tid is not None:
        out["trace_id"] = tid
        out["trace_schema"] = "trace/1"
    out["next"] = (
        "eyes/VLM review of human_review.items (the 20% code cannot settle)"
        if passed else
        "fix errors[] and regenerate only the failed cut")
    out["limit"] = _GATE_LIMIT
    return out


# =====================================================================
# Flow back-end: review_output
# =====================================================================

_SINGLE_FRAME_CHECKS = {"contact", "penetration", "formation", "motion",
                        "label", "drift"}
_KNOWN_REVIEW_CHECKS = {"palette", "dimensions", "video_time",
                        "vector_layers", "entity_time"} | _SINGLE_FRAME_CHECKS


def review_output(frames, spec: dict | None = None,
                  trace_id: str | None = None,
                  extra_checks: dict | None = None) -> dict:
    """Review generated frame(s) against a shot pack's review spec.

    ``frames``  one image path or a list of frame paths (ordered, for
                video_time checks).
    ``spec``    the ``review_spec`` returned by prepare_shot (declared_palette,
                dimensions, optional checks dict) or any equivalent dict.
    ``trace_id`` wins over spec["trace_id"]; echoed into every Framecheck
                result (trace_schema trace/1).
    ``extra_checks`` merged over spec["checks"] (contact/penetration/
                formation/motion/label/drift/video_time configs).

    Returns review-output/1:
      checks       per-check Framecheck results (verdict/1)
      passed       True only when every check passed and nothing needs eyes
      verdict      "pass" | "review_failed" | "human_review"
      human_review {"required", "items": [...], "always_human": [...]}
      suggestions  Framecheck inverse_suggestions (directional edit hints)
    """
    if isinstance(frames, (str, Path)):
        frame_list = [str(frames)]
    elif isinstance(frames, (list, tuple)):
        if not frames:
            raise ValueError("frames list is empty")
        frame_list = [str(f) for f in frames]
    else:
        raise TypeError("frames must be an image path or a list of image paths")
    for path in frame_list:
        if not Path(path).is_file():
            raise FileNotFoundError(f"frame not found: {path}")

    spec = dict(spec or {})
    tid = trace_id if trace_id is not None else spec.get("trace_id")

    checks_cfg: dict = {}
    if isinstance(spec.get("checks"), dict):
        checks_cfg.update(spec["checks"])
    if extra_checks:
        checks_cfg.update(extra_checks)

    primary = frame_list[0]
    results: dict[str, dict] = {}
    skipped: list[dict] = []

    # ----- dimensions
    dims = spec.get("dimensions") if isinstance(spec.get("dimensions"), dict) else {}
    dim_cfg = (checks_cfg.get("dimensions")
               if isinstance(checks_cfg.get("dimensions"), dict) else {})
    width = dim_cfg.get("width", dims.get("width"))
    height = dim_cfg.get("height", dims.get("height"))
    aspect = dim_cfg.get("aspect")
    results["dimensions"] = framecheck_dimensions(
        primary, width=width, height=height, aspect=aspect,
        aspect_tolerance=dim_cfg.get("aspect_tolerance"), trace_id=tid)

    # ----- palette (declared check, or measurement only)
    declared_palette = spec.get("declared_palette")
    pal_cfg = (checks_cfg.get("palette")
               if isinstance(checks_cfg.get("palette"), dict) else {})
    if isinstance(declared_palette, list) and declared_palette:
        results["palette"] = framecheck_palette(
            primary, declared=declared_palette,
            tolerance=pal_cfg.get("tolerance"), bits=pal_cfg.get("bits"),
            top_n=pal_cfg.get("top_n", 8), trace_id=tid)
    else:
        results["palette"] = framecheck_palette(
            primary, declared=None, top_n=pal_cfg.get("top_n", 8),
            trace_id=tid)

    # ----- single-frame proxies / extra checks
    if "contact" in checks_cfg:
        cfg = dict(checks_cfg["contact"] or {})
        cfg.setdefault("trace_id", tid)
        results["contact"] = framecheck_contact(primary, **cfg)
    if "penetration" in checks_cfg:
        cfg = dict(checks_cfg["penetration"] or {})
        cfg.setdefault("trace_id", tid)
        results["penetration"] = framecheck_penetration(primary, **cfg)
    if "formation" in checks_cfg:
        cfg = dict(checks_cfg["formation"] or {})
        cfg.setdefault("trace_id", tid)
        results["formation"] = framecheck_formation(primary, **cfg)
    if "motion" in checks_cfg:
        results["motion"] = framecheck_motion(
            primary, checks_cfg["motion"] or {}, trace_id=tid)
    if "label" in checks_cfg:
        cfg = dict(checks_cfg["label"] or {})
        source = cfg.pop("source")
        bbox = cfg.pop("bbox")
        cfg.setdefault("trace_id", tid)
        results["label"] = framecheck_label(source, primary, bbox, **cfg)
    if "drift" in checks_cfg:
        cfg = dict(checks_cfg["drift"] or {})
        source = cfg.pop("source")
        cfg.setdefault("trace_id", tid)
        results["drift"] = framecheck_drift(source, primary, **cfg)

    # ----- video_time (needs >= 2 frames)
    if "video_time" in checks_cfg:
        vt_cfg = checks_cfg["video_time"]
        if len(frame_list) >= 2:
            vt_cfg = dict(vt_cfg) if isinstance(vt_cfg, dict) else {}
            fps = vt_cfg.pop("fps", 24)
            vt_cfg.setdefault("trace_id", tid)
            results["video_time"] = framecheck_video_time(
                frame_list, fps=fps, **vt_cfg)
        else:
            skipped.append({
                "check": "video_time",
                "reason": "video_time needs >= 2 frames; only 1 given",
            })

    # ----- vector_layers (needs >= 2 frames; colour-mask proxies)
    if "vector_layers" in checks_cfg:
        vl_cfg = checks_cfg["vector_layers"]
        if len(frame_list) >= 2:
            vl_cfg = dict(vl_cfg) if isinstance(vl_cfg, dict) else {}
            vl_cfg.setdefault("trace_id", tid)
            if ("declared_palette" not in vl_cfg
                    and isinstance(declared_palette, list) and declared_palette):
                vl_cfg["declared_palette"] = declared_palette
            results["vector_layers"] = framecheck_vector_layers(
                frame_list, **vl_cfg)
        else:
            skipped.append({
                "check": "vector_layers",
                "reason": "vector_layers needs >= 2 frames; only 1 given",
            })

    # ----- entity_time (needs >= 2 frames; freeze / speed-contrast proxies)
    if "entity_time" in checks_cfg:
        et_cfg = checks_cfg["entity_time"]
        if len(frame_list) >= 2:
            et_cfg = dict(et_cfg) if isinstance(et_cfg, dict) else {}
            et_cfg.setdefault("trace_id", tid)
            results["entity_time"] = framecheck_entity_time(frame_list,
                                                            **et_cfg)
        else:
            skipped.append({
                "check": "entity_time",
                "reason": "entity_time needs >= 2 frames; only 1 given",
            })

    for key in checks_cfg:
        if key not in _KNOWN_REVIEW_CHECKS:
            entry = {"check": str(key),
                     "reason": "unknown check key; not run"}
            dym = verify.closest(str(key), _KNOWN_REVIEW_CHECKS)
            if dym:
                entry["did_you_mean"] = dym
            skipped.append(entry)

    # ----- aggregate
    failed: list[dict] = []
    human_items: list[dict] = []
    for name, res in results.items():
        verdict = res.get("verdict")
        if verdict == "human_review":
            human_items.append({
                "check": name,
                "reason": res.get("human_review_reason")
                          or "measurement not possible; a human must look first",
            })
        elif res.get("passed") is False:
            failed.append({"check": name, "verdict": verdict})
    for item in skipped:
        human_items.append(item)

    if human_items:
        top_verdict = "human_review"
    elif failed:
        top_verdict = "review_failed"
    else:
        top_verdict = "pass"
    passed = not human_items and not failed

    # ----- inverse suggestions (directional only)
    suggestions = None
    vc = loader.framecheck_video()
    pal_res = results.get("palette") or {}
    declared_obs = (pal_res.get("declared_palette")
                    if isinstance(pal_res.get("declared_palette"), list) else None)
    observed = (pal_res.get("observed_top_colours")
                if isinstance(pal_res.get("observed_top_colours"), list) else None)
    sugg_result: dict = {}
    for name in ("video_time", "contact", "penetration", "formation", "motion"):
        res = results.get(name)
        if isinstance(res, dict):
            for key in ("flicker_frames", "penetration_frames",
                        "contact_frames"):
                if key in res and key not in sugg_result:
                    sugg_result[key] = res[key]
    if declared_obs and observed:
        suggestions = vc.inverse_suggestions(
            sugg_result,
            declared_palette=[{"hex": e.get("hex"),
                               "share": e.get("share")} for e in declared_obs],
            observed_palette=[{"hex": e.get("hex"),
                               "share": e.get("share")} for e in observed],
        )
    elif any(k in sugg_result for k in
             ("flicker_frames", "penetration_frames", "contact_frames")):
        suggestions = vc.inverse_suggestions(sugg_result)

    out = {
        "schema": "review-output/1",
        "tool": "film-pipeline",
        "passed": passed,
        "verdict": top_verdict,
        "frames": frame_list,
        "checks": results,
        "failed_checks": failed,
        "skipped": skipped,
        "human_review": {
            "required": bool(human_items),
            "items": human_items,
            "always_human": list(_HUMAN_REVIEW_ALWAYS),
        },
        "suggestions": suggestions,
        "limit": ("framecheck measures only the measurable pixel parts; a pass "
                  "is not a judgement on model compliance, mood or aesthetics"),
    }
    if tid is not None:
        out["trace_id"] = tid
        out["trace_schema"] = "trace/1"
    return out
