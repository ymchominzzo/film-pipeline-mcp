#!/usr/bin/env python3
"""film-pipeline MCP server (stdio) — thin MCP surface over pipeline.py.

Run:  python3 server.py     (needs ``pip install -r requirements.txt``)

Tools return structured JSON: every tool is annotated ``-> dict[str, object]``
so the MCP SDK emits an ``outputSchema`` and ``structuredContent`` alongside
the JSON text block.  The 7 skill packs' SKILL.md files are exposed as
``skill://...`` resources, plus two diagnostic resources:

    skill://index                     skills_index() JSON
    skill://{pack}/{skill}            raw SKILL.md markdown
    film-pipeline://repos             repo paths + commit pins (trace/1)

Every function delegates to pipeline.py; no orchestration logic lives here.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Literal

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mcp.server.mcpserver import MCPServer  # noqa: E402

import loader  # noqa: E402
import pipeline as P  # noqa: E402

INSTRUCTIONS = (
    "film-pipeline ties 12 video-skill repos behind one MCP server. "
    "Three bands: [레포 계산] -> ① pre_gen_check (0-cost pre-gen code gate) "
    "-> generation (Flow stays outside, paid) -> ② post_gen_check "
    "(0-cost post-gen code gate: file/format/black-frame/ffprobe/measurable "
    "pixel proxies) -> eyes/VLM for the rest. "
    "Flow front-end: call prepare_shot with beat/shot slugs, a stillframe DSL "
    "and/or a choreo declaration (+ optional vector_layers: style/background/"
    "camera state declaration or preset, optional entity_time overlay "
    "{segments?, proxies?}, optional blocking action declaration, optional "
    "start_frame + character_refs I2V anchor and beat_window [start_s, "
    "end_s] effective beat) -> returns the Flow prompt, palette "
    "and a review_spec. Heavy tools are compact by default (failures only, "
    "fix/did-you-mean hints, packs_hash instead of the 12-pin map); pass "
    "full=True for the untouched full output. Flow itself stays outside "
    "(generate there). Post-edit: post_edit_concat (alias trim_beat_clips) "
    "trims each clip's beat window, optionally retimes it and concatenates "
    "with ffmpeg. Flow back-end: call post_gen_check with generated frame "
    "path(s)/video and that review_spec -> code gate + human_review, or "
    "review_output for the full Framecheck result. trace/1: trace_id "
    "(beat>shot>dsl>frame>check), content_hash (Canvaslint), packs_hash "
    "(12 repo commit pins). Pre-gen clip-card lint: clip_gate_check(card or "
    "cards, options?) flags freeze-end phrasing, single-rule overflow, "
    "missing victim reaction, unchecked start-frame anchors, seam breaks "
    "and dialogue lip-sync review reminders (overridable, 0 paid calls). "
    "Post-generation render audit: video_audit_check(video, platform?, "
    "options?) measures the finished mp4 (frozen_share, still_runs, hard "
    "cut to black, letterbox, cut rate / flash cut, longest still, -14 LUFS "
    "loudness, 9:16 delivery) read-only via ffmpeg/ffprobe. "
    "Motion QA (MIT port of h3-combat-impact): motion_qa_check(video, "
    "clip_b?, options?) measures the 24fps-normalised motion curve "
    "(end_stall, opening_weak, low_motion_span_s, peak_count), the "
    "footplant/ground-slide heuristic, sharpness (Laplacian variance) and, "
    "with clip_b, a seam dead-spot check. "
    "Handle-overlap I2V matching: extract_overlap_seed_check(clip, cut_out_s, "
    "overlap_s=2.5) writes the C(n-1) frame at cut_out - overlap_s as the "
    "next shot seed; match_overlap_frame_check(prev_clip, next_clip, "
    "prev_cut_out_s) scans next_clip [1.8, 3.5] s for the physical landing "
    "frame (visual MAE + relative edge diff + background shift + motion "
    "direction continuity) and returns hard_cut_at_match or "
    "angle_cut_or_whip_fallback. hangul_viseme_prompt_check(text, start_s, "
    "duration_s, max_beats) maps Korean lyric syllables to lip/jaw viseme "
    "beats (bilabial ㅁ/ㅂ/ㅃ/ㅍ = LIPS_CLOSED anchors) and a compact "
    "English prompt hint. "
    "#0.1 CHARACTER_ID_LOCK identity hard gate: identity_gate_check(cuts?, "
    "manifest?, clip?, cast_id?, options?) — overlap-chain depth > 2 "
    "(overlap_chain_too_deep), unregistered/missing cast_id against a "
    "cast-manifest/1 (cast_1..cast_N anchor_path + hair/eye/outfit/style), "
    "and compare_cut_identity (palette cosine, hue cosine, edge/line style "
    "ratio, skin-tone shift, skin-coverage proxy, intra-clip start↔tail "
    "drift -> identity_drift_blocked / style_drift_blocked). Directing hard "
    "gates (clip_gate_check options={'directing_gates': true} or "
    "clip_gate.check_sequence_directing_gates): repeated_front_bust_angle, "
    "missing_shot_purpose, static_talking_head_loop, vfx_purpose_gate "
    "(vfx_purpose + vfx_source + vfx_target, no_vfx contradiction), "
    "raw_hangul_in_visual_prompt, character_name_label_risk, "
    "uniform_viseme_timing. hangul_viseme_prompt_check accepts "
    "syllable_timings (post-cut (syllable, start_s, end_s)) for non-even "
    "singing windows + pace tags, and maps archaic Hunminjeongeum "
    "phonemes (ㅸ ㆄ ㅱ ㅿ ㆆ ㆍ ㆎ) to English mouth-shape visemes. "
    "Gate 5 STRICT pre-generation declaration contract: "
    "pregen_declaration_check(cuts, options?) (or clip_gate_check with "
    "options={'pregen_declaration': true}) makes every cut declare "
    "shot_purpose, entity_lock, appearance_prop_flow, playback_speed_x and "
    "handle_overlap before any paid call — missing / vague placeholder / "
    "out-of-contract values are fail-closed errors with the field and a "
    "concrete fix. templates/reset_5shot_sequence.json is the PASS-verified "
    "5-shot starter plan for the Flow credit reset. "
    "Model capability profiles: model_fit_check(cuts?, model='generic') "
    "checks a cut plan against model_profiles.json (max_duration_s, "
    "max_resolution, max_independent_subjects, fast_action_risk, "
    "prop_count_conservation, cross_clip_identity, prompt density) with "
    "actionable fix + recommended_model per issue. Supported models: "
    "veo-3.1-lite (measured/reviewed — 720p, 8s, 2 subjects, high fast-action "
    "risk, weak prop count, no cross-clip identity), veo-3.1-fast (reviewed, "
    "not lab-measured — 4K ceiling, better motion, prop-count/end-frame "
    "caveats), veo-3.1-full (reviewed, not lab-measured — complex "
    "multi-element/physics allowed, still <=8s), muse-video (conservative "
    "baseline / unverified — underlying model undisclosed, observed 10s clip, "
    "specs unverified), generic (conservative baseline safe default when the "
    "model is unspecified). cuts=None lists the profiles with evidence "
    "status; an unknown model fails closed with supported_models. "
    "Everything is declaration/measurement only: "
    "model compliance, mood and aesthetics are human_review, and there is "
    "no automatic regeneration loop. "
    "#0.4 ACTION_PHYSICS combat/melee choreography physics gate: "
    "action_physics_check(cuts?, strict=False, options?) returns "
    "action-physics/1 and checks five physical dimensions per combat/action "
    "cut — weight_transfer (action_missing_weight_transfer), recoil_reaction "
    "(action_missing_recoil_reaction), transition_gap "
    "(action_missing_transition_gap), weapon_reach x available_space "
    "(action_weapon_space_mismatch: long+open needs spacing recovery, "
    "long+tight/confined needs upper-body twist/lean/pivot or short-grip / "
    "butt-strike) and footwork_pivot (action_missing_footwork_pivot). "
    "Opt-in: cuts without an action_physics block are skipped (combat cues "
    "warn action_physics_undeclared); strict=True is fail-closed. Also "
    "action_hand_contact_needs_end_frame — a declared hand_contact cut "
    "(grab, door handle, interlocked hands) without BOTH start_frame and "
    "end_frame (or split_cut) warns because text-only handedness lock fails "
    "when the wrist rotates. 0 paid calls."
)

mcp = MCPServer("film-pipeline", instructions=INSTRUCTIONS)


# =====================================================================
# Orchestration tools (Flow front / back)
# =====================================================================

@mcp.tool()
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
                 full: bool = False) -> dict[str, object]:
    """Flow front-end: beat/shot/declaration -> Flow prompt + palette + review spec.

    Runs choreo compile_prompt/timeline_compile/vector-layer compile, Stillframe
    evaluate, stillgen compile, and Canvaslint (trace_id, content_hash,
    skill_packs) together. vector_layers: declaration dict, {declaration, scene}
    or a preset name -> compiled prompt fragments (one reference frame rule) and
    optional 'proxies' embedded as review_spec.checks.vector_layers.
    entity_time: optional {'segments': [{t_start, t_end, entity_time, evidence?}],
    'proxies': {'freeze': {...}, 'speed_contrast': {...}}} overlay — segments
    merge onto timeline segments (choreo timeline_compile entity_time: rate=0
    freeze / rate>1 acceleration / release boundary / physical-evidence prompt
    fragments) and proxies are embedded as review_spec.checks.entity_time.
    blocking: optional action-blocking declaration {layout, cast (faction
    ally|enemy, lane/zone/at, facing, off_hand, silhouette, colors), actions
    (contact 0.5-1.0 m, causation 3-beat, off-hand pin, line), movements
    (path, t_start/t_end)} -> choreo action_blocking validate + compile
    (3/4 diagonal layout, faction contrast, unannounced-move block) and
    timeline prose scan; adds stage_passed.blocking.
    start_frame / character_refs / beat_window / require_i2v (2026-12-20):
    harness principles 1+3 — stillgen start frame + character sheet I2V
    anchor (Flow Frames/Ingredients; T2V-only is not the default) and the
    [start_s, end_s] effective beat window (1.5-3.5 s ideal) for post-edit
    trim. Missing anchors warn by default, error with require_i2v=True;
    adds flow.start_frame/character_refs/beat_window and i2v_anchor.
    Returns shot-pack/1 (compact by default: flow prompt/negative/palette/
    dimensions, review_spec, trace with packs_hash, failures only with fix/
    did_you_mean, counts; full=True restores stages/declarations/skill_packs).
    """
    return P.prepare_shot(
        declaration=declaration, stillframe_dsl=stillframe_dsl,
        beat=beat, shot=shot, dsl_slug=dsl_slug, trace_id=trace_id,
        timeline=timeline, vector_layers=vector_layers,
        character_lock=character_lock, skeleton=skeleton,
        negative=negative, metadata=metadata, skill_packs=skill_packs,
        review_checks=review_checks, entity_time=entity_time,
        blocking=blocking, start_frame=start_frame,
        character_refs=character_refs, beat_window=beat_window,
        require_i2v=require_i2v, full=full,
    )


@mcp.tool()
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
                  forbidden: list[str] | None = None) -> dict[str, object]:
    """① Pre-generation code gate (0 paid calls): [레포 계산] -> go/no-go.

    Takes the same inputs as prepare_shot and returns gate/1: passed,
    stage_passed, errors/warnings (each with fix + did_you_mean), counts,
    trace fields; when passed it also carries the ready prompt, negative and
    review_spec. On failure the caller fixes errors[] and reruns — no
    generator call.
    """
    return P.pre_gen_check(
        declaration=declaration, stillframe_dsl=stillframe_dsl,
        beat=beat, shot=shot, dsl_slug=dsl_slug, trace_id=trace_id,
        timeline=timeline, vector_layers=vector_layers,
        character_lock=character_lock, skeleton=skeleton,
        negative=negative, metadata=metadata, skill_packs=skill_packs,
        review_checks=review_checks, entity_time=entity_time,
        blocking=blocking, start_frame=start_frame,
        character_refs=character_refs, beat_window=beat_window,
        require_i2v=require_i2v, forbidden=forbidden,
    )


@mcp.tool()
def post_gen_check(frames: list[str] | str | None = None,
                   spec: dict | None = None,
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
                   ffmpeg: str = "ffmpeg") -> dict[str, object]:
    """② Post-generation code gate (0 paid calls): files -> measurable -> eyes.

    File gate: exists, decodes, resolution vs spec dimensions, black frame
    (luma histogram); for video: ffprobe duration/video+audio streams and
    ffmpeg volumedetect silence. Then Framecheck measurable proxies via
    review_output when spec/extra_checks is given. Returns gate/1 (passed,
    verdict pass|human_review|fail, file_checks, framecheck summary,
    errors/warnings with fix, human_review.items for the eye/VLM pass).
    """
    return P.post_gen_check(
        frames=frames, spec=spec, trace_id=trace_id,
        extra_checks=extra_checks, video=video, black_luma=black_luma,
        black_ratio=black_ratio, min_duration_s=min_duration_s,
        max_duration_s=max_duration_s, require_audio=require_audio,
        silence_db=silence_db, run_framecheck=run_framecheck, full=full,
        ffprobe=ffprobe, ffmpeg=ffmpeg,
    )


@mcp.tool()
def post_edit_concat(clips: list,
                     output: str,
                     speed: float | None = None,
                     execute: bool = False,
                     ffmpeg: str = "ffmpeg",
                     overwrite: bool = False,
                     crf: int = 18,
                     preset: str = "veryfast",
                     video_codec: str = "libx264",
                     audio_codec: str = "aac",
                     audio_bitrate: str = "192k",
                     fps: float | None = None,
                     include_audio: bool = True,
                     timeout_s: int = 300) -> dict[str, object]:
    """Post-edit beat trim + optional speed + concat (harness principle 1).

    clips: ordered [{input, start_s, end_s, speed?, audio?}] (start_s/end_s
    also as beat_window [start_s, end_s] or clip_start_s/clip_end_s from
    choreo recommended_beat_windows).  Builds the ffmpeg trim/atrim ->
    setpts/atempo -> concat command; execute=True runs it and probes the
    output duration.  Returns post-edit/1.
    """
    return P.post_edit_concat(
        clips, output, speed=speed, execute=execute, ffmpeg=ffmpeg,
        overwrite=overwrite, crf=crf, preset=preset,
        video_codec=video_codec, audio_codec=audio_codec,
        audio_bitrate=audio_bitrate, fps=fps, include_audio=include_audio,
        timeout_s=timeout_s)


@mcp.tool()
def trim_beat_clips(clips: list,
                    output: str,
                    speed: float | None = None,
                    execute: bool = False,
                    overwrite: bool = False,
                    crf: int = 18,
                    preset: str = "veryfast",
                    fps: float | None = None,
                    include_audio: bool = True) -> dict[str, object]:
    """Alias of post_edit_concat for trimming [start_s, end_s] beat windows
    out of each clip and concatenating them in order."""
    return P.trim_beat_clips(
        clips, output, speed=speed, execute=execute, overwrite=overwrite,
        crf=crf, preset=preset, fps=fps, include_audio=include_audio)


@mcp.tool()
def clip_gate_check(card: dict | list | str | None = None,
                    options: dict | None = None) -> dict[str, object]:
    """Pre-generation clip-card lint/gate (0 paid calls, pure stdlib).

    card: one clip-card dict, an ordered list of clip cards, a {'cuts': [...]}
    plan dict or a cut-plan JSON path. Rules:
    freeze-end phrasing (뻗은 채 / holding the pose -> end mid-motion),
    single-rule overflow (>2 rules on one 3 s clip), missing victim reaction
    on contact/hit events, start_frame_anchors_checked (sash/belt/garment
    ends/weapon grip), seam continuity (start_frame_ref from the previous
    clip's actual end frame; override_reason records an intentional cut),
    and a non-blocking lip-sync review reminder when has_dialogue is true.
    Ref 1+2 alignment: excessive_vfx_in_midfight (mid-fight VFX pile vs
    grounded physics), missing_aftermath_or_payoff (ending_hook exempt),
    missing_reaction_anchor (face/eye CU on a phase/escalation transition).
    Every rule is overridable via overrides/checks/severity/strict.
    Returns clip-gate/1: passed, counts, errors/warnings/overrides, checks.
    options={'directing_gates': true} adds the fail-closed directing hard
    gates (Gates 2/3/4); options={'pregen_declaration': true} adds Gate 5,
    the strict pre-generation declaration contract (shot_purpose,
    entity_lock, appearance_prop_flow, playback_speed_x, handle_overlap).
    #0.7 (opt-in, 2026-12-28): mid_transition_keyframe_split — 2+ state
    transitions in one clip (closed->open->closed, right/left hand swap,
    90°+ rotation then return, ...) or a single transition on a >=5 s take
    get split into IMAGE keyframes A (start) -> B (mid) -> C (end), each
    1.5-2.5 s;
    frame_chaining_drift_risk — never re-extract a previous video's end
    frame for A/B/C (drift), use clean master-anchor stills in parallel;
    turnaround_in_video_prompt — the 6-face turnaround (top/bottom/left/
    right/front/back) is an IMAGE anchor rule only, not video prompt text.
    These run when the card declares transitions/keyframes/turnaround, or
    with options={'mid_transition_split': true} /
    options={'turnaround_separation': true} to also scan prompt text;
    otherwise they stay 'skipped' (legacy results unchanged).
    Opt-in card blocks (2026-12-29, 'skipped' when not declared):
    motion {start, action, end} -> motion_breakdown (shape error;
    camera wording in motion.action -> clip_motion_camera_action_mixed
    warning; freeze-end phrasing in motion.end -> clip_motion_freeze_end
    error; compile_motion_text() joins the slots into one prompt line);
    review {verdict: KEEP|CHECK|revise, note} -> take_review (enum error,
    CHECK/revise with empty note error, KEEP vs failing review_output /
    post_gen_check verdict for the same trace_id -> contradiction warning;
    templates/take_ledger.json); voice_lang / sub_lang ->
    language_declaration (non-empty string error; sub_lang set to a real
    language without allow_text_in_frame: true -> subtitle text risk error;
    compile_language_clause() builds the closing clause).
    Opt-in warnings from the 3rd film postmortem (2026-12-29, [가설/힌트] —
    실전 메모 기반, A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님;
    warning only, 'skipped' when not declared): stitch_frame_stability — a
    mid-action seam (motion_cut / match_on_motion / mid_action_cut via
    motion_cut, stitch_frame, seam, match_on_motion) on an airborne /
    takeoff / jump_start / feet_off_ground frame -> clip_stitch_frame_airborne
    warning (발이 땅에 붙은 0.25초 앞 칸 등 안정된 진행 프레임으로 이동
    권장); previz_proxies — a previz/doll proxy declaring a fluid/particle
    (water droplets, fire, smoke ...) -> clip_previz_fluid_shape_proxy
    warning (단순 도형 프록시를 참조 영상에 넣으면 '실제 물보라'를 글로 써도
    구슬/도형으로 렌더될 수 있음 — 유체·입자는 프리비즈에서 제거 권장).
    Opt-in visual style / composition reference rules (2026-12-31, warning
    only, 'skipped' unless declared): sky_cloud_sea_gradient — 하늘·구름·바다
    3원칙 (하늘은 세로 방향 변화: 채도 높음→낮음·명도 낮음→높음; 구름은
    외곽선 선명·내부 부드러움·배경 매끄러움; 청록 그라데이션 바다 표면에
    가느다란 은빛 반짝임) -> clip_sky_cloud_sea_gradient_missing /
    clip_sky_cloud_sea_gradient_conflict, rewrite_hint =
    compile_sky_cloud_sea_clause(); mucha_closed_loop_gaze —
    무하 순환 시선 구도 (꽃·줄기·곡선으로 얼굴을 한 바퀴 감싸 시선이
    ①→②→③→④(얼굴)→⑤→① 폐루프) -> clip_mucha_closed_loop_missing /
    clip_mucha_gaze_leak, rewrite_hint = compile_mucha_closed_loop_clause().
    Opt-in reference leak / identity / repair rules (2026-12-31, warning
    only, 'skipped' unless declared): reference_sheet_leak_guard —
    first_frame_is_reference_sheet: true ->
    clip_reference_sheet_declaration_missing /
    clip_reference_sheet_panel_exclusion_missing, rewrite_hint =
    compile_reference_sheet_header(panels, mob_desaturation);
    identity_marker_floor — identity_markers / rigid_parts / soft_parts ->
    clip_identity_marker_floor_unmet (min_visible_markers, default 2) /
    clip_rigid_part_deform; repair_3line_contract — repair_mode: true or
    repair_contract {keep, fix, pass_criterion} ->
    clip_repair_contract_incomplete /
    clip_repair_pass_criterion_not_visible. Pure helper
    diagnose_frame_drift(shape_mismatch, position_mismatch,
    repeated_action) -> reference_sheet | previous_cut_last_frame |
    trim_edit_point.
    Opt-in DeepDive 9원칙 rules (2026-12-31, warning only, 'skipped' unless
    declared): end_frame_guard — end_frame / has_end_frame: true /
    end_frame_spec -> clip_end_frame_checklist_missing /
    clip_end_frame_spec_incomplete (is_exact_end_moment ·
    reachable_in_duration · result_state_not_pose ·
    same_headcount_and_positions; previous-last-frame -> next START frame
    chaining does not trigger); camera_facing_gaze_guard —
    enforce_non_camera_gaze: true -> clip_camera_facing_gaze (가슴을 렌즈 ·
    카메라를 향해 · facing the camera · looking directly at camera) unless
    allow_fourth_wall: true; single_color_light_bleed_guard —
    enforce_light_falloff: true -> clip_single_color_light_bleed (붉은 조명 ·
    파란 빛 · red lighting · neon blue light missing falloff / surface base
    colors; natural sky/sea gradients exempt);
    handoff_and_obstacle_side_guard — handoff_action /
    obstacle_side_required / two_hand_action ->
    clip_handoff_recipient_hand_missing / clip_obstacle_side_missing /
    clip_two_hand_roles_missing; multishot_min_duration_and_carryover —
    multishot_cuts / carryover_states -> clip_multishot_cut_too_short /
    clip_carryover_state_missing (gen_duration_s enforced, short
    edit_duration_s -> "trim in post" note). rule_conflict_resolution —
    clip_conflict_first_frame_mode (reference-sheet first frame +
    frame_chain / start_frame_is_previous_last -> keep previous_last_frame
    as frame 1, move the reference sheet to an @ImageN design-reference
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
    A cut-plan dict {'cuts': [...]} is accepted as an ordered card list.
    """
    return P.clip_gate_check(card=card, options=options)


@mcp.tool()
def pregen_declaration_check(cuts: list | dict | str | None = None,
                             options: dict | None = None) -> dict[str, object]:
    """Gate 5 strict pre-generation declaration contract (0 paid calls).

    cuts: ordered cut list, {'cuts': [...]} plan dict, or cut-plan JSON path.
    Every cut must declare all five fields before any paid Flow call:
    shot_purpose (one concrete sentence: why this cut exists), entity_lock
    (the locked world anchor), appearance_prop_flow (cumulative_damage /
    intentional_transform + changes, or unchanged), playback_speed_x
    (1.0–1.35×; below 1.0 needs intentional_slowmo, above 1.35 needs
    intentional_fast_forward / speed_ramp_effect), handle_overlap (false for
    an anchor cut, or {enabled: true, overlap_s: 2.0–3.0, in_s, k: 1.000,
    match_mode, seed_from} agreeing with seed_source overlap:<prev>@f<n>).
    Missing -> clip_pregen_declaration_missing, placeholder/vague (tbd /
    n/a / none / any / 없음 / 미정 / bare boolean) ->
    clip_pregen_declaration_vague, wrong type / out-of-contract ->
    clip_pregen_declaration_invalid.  Returns clip-gate/1
    (mode pregen_declaration) with per-field errors, fix hints, field_checks
    and metrics; passed = errors == 0.
    """
    return P.pregen_declaration_check(cuts=cuts, options=options)


_MODEL_CHOICES = ("veo-3.1-lite", "veo-3.1-fast", "veo-3.1-full",
                  "muse-video", "generic")


@mcp.tool()
def model_fit_check(
    cuts: list | dict | str | None = None,
    model: Literal["veo-3.1-lite", "veo-3.1-fast", "veo-3.1-full",
                   "muse-video", "generic"] = "generic",
    options: dict | None = None,
) -> dict[str, object]:
    """Model capability profile fit check (0 paid calls) — model-fit/1.

    Does this cut plan fit the selected video model? Checks every cut against
    model_profiles.json: max_duration_s (model_duration_exceeded), resolution
    ceiling (model_resolution_exceeded), independent subjects
    (model_subject_count_exceeded — error on veo-3.1-lite, warning on fast),
    fast action / combat / rapid-hand cues (model_fast_action_risk — error on
    lite, warning on fast/muse), strict prop count without an I2V/anchor seed
    (model_prop_conservation_risk), prompt word cap
    (model_prompt_overloaded) and cross-clip identity without an anchor
    (model_cross_clip_identity_risk). Every issue carries an actionable fix +
    recommended_model; the result always returns top-level fix +
    recommended_model.

    Supported models (evidence status):
      - veo-3.1-lite — measured/reviewed (2026 reviews + BiBi 12/23 lab test):
        720p, 8s, 2 subjects, high fast-action risk, weak prop count, no
        cross-clip identity
      - veo-3.1-fast — reviewed, not lab-measured: 4K ceiling, better motion,
        still prop-count / end-frame caveats
      - veo-3.1-full — reviewed, not lab-measured: complex multi-element /
        physics allowed, still <=8s per clip
      - muse-video — conservative baseline / unverified (underlying model
        undisclosed; unverified_vendor_cap): only a 10s clip was observed
        directly; standing model_profile_unverified warning on every check
      - generic — conservative baseline safe default when model is unspecified

    cuts: cut list, {'cuts': [...]} plan dict, or cut-plan JSON path. cuts=None
    (or model='list') returns the supported_models catalogue with evidence
    status; an unknown model is a fail-closed model_profile_unknown error
    that returns supported_models.
    """
    return P.model_fit_check(cuts=cuts, model=model, options=options)


@mcp.tool()
def action_physics_check(
    cuts: list | dict | str | None = None,
    strict: bool = False,
    options: dict | None = None,
) -> dict[str, object]:
    """Combat / melee choreography physics gate (0 paid calls) — action-physics/1.

    Checks five physical choreography dimensions per combat/action cut:
      1. weight_transfer   — center-of-gravity / stance shift aligned with
         the strike (action_missing_weight_transfer)
      2. recoil_reaction   — follow-through / impact recoil / counter-force
         (action_missing_recoil_reaction)
      3. transition_gap    — anticipation + recovery/reset gap (default
         >= 0.2 s total) between consecutive actions; blocks abrupt
         'if close -> swing' loops (action_missing_transition_gap)
      4. weapon_space_fit  — weapon_reach (unarmed|short|long) x
         available_space (open|tight|confined): long+open needs spacing
         recovery (retreat / lateral / keep-distance); long+tight|confined
         needs upper-body evade/twist/lean/pivot or short-grip / butt-strike
         (action_weapon_space_mismatch)
      5. footwork_pivot    — step change / footwork / pivot
         (action_missing_footwork_pivot)

    A cut opts in with an 'action_physics' block:
      {"weapon_reach": "long", "available_space": "confined",
       "weight_transfer": "hips drive forward...",
       "recoil_reaction": "blade rebounds...",
       "transition_gap": {"anticipation_s": 0.3, "recovery_s": 0.4},
       "weapon_space_fit": {"pivot": true, "twist": true},
       "footwork_pivot": "shuffle step, rear-foot pivot"}
    Missing dimensions are errors; prompt/text cues (weight shift, recoil,
    anticipation/recovery, retreat, twist/lean/pivot/short-grip, step/pivot)
    satisfy a dimension when no explicit field is declared.

    Opt-in / non-breaking: cuts without the block are skipped, except combat
    or melee cues emit a warning action_physics_undeclared. strict=True is
    fail-closed: undeclared combat cuts become errors and their dimensions
    are read from the prompt cues.

    Two mechanical guards also run (warnings):
      - action_hand_contact_needs_end_frame — a cut declaring hand_contact
        (grab / door handle / interlocked hands) without BOTH start_frame
        and end_frame (or split_cut: true): text-only handedness lock fails
        when the wrist rotates; supply both stills or split the cut around
        the wrist-rotation frame.
      - action_mechanism_state_unlocked — a declared mechanism_state
        (hinge / slide / latch / sheath / pour / zip / button ...) without
        mechanism_type + direction/monotone lock, or an unforced reverse
        transition (state_sequence open -> closed -> open) without
        opposing_force: declare mechanism_type + single-direction state
        transition (e.g. closed->open; no reverse without opposing force)
        and consider start_frame+end_frame stills.

    Returns action-physics/1: passed, verdict, strict, errors, warnings,
    issues[] (cut_id, rule, severity, detail, fix), counts, checks, metrics
    (per-cut dimension table) and limit. Options: overrides/waivers,
    severity/checks, disabled, min_gap_s. 0 paid calls, pure stdlib.
    """
    return P.action_physics_check(cuts=cuts, strict=strict, options=options)


@mcp.tool()
def video_audit_check(video: str,
                      platform: str = "tiktok",
                      options: dict | None = None,
                      ffmpeg: str = "ffmpeg",
                      ffprobe: str = "ffprobe") -> dict[str, object]:
    """Post-generation render audit (0 paid calls, read-only, stdlib + ffmpeg).

    video: path of the finished mp4. Measures frozen_share, still_runs,
    black_cuts (hard cut to black), letterbox, cut_rate (flash cut < 9
    frames / fast pace > 0.6 cuts/s; band 0.19-0.52), long_still (> 5.3 s),
    loudness (-14 LUFS ± 1.5, true peak <= -1 dBTP via ebur128) and delivery
    (9:16, platform length). platform: tiktok | reels | shorts (safe-zone px
    tables at 1080x1920). options: overrides/waivers, checks/severity,
    strict, thresholds. Returns video-audit/1: passed, verdict, counts,
    checks, warnings/errors/overrides, skipped, measurements, diagnostics
    (non-fatal Ref 1+2 telemetry: rhythm_grid_snap_ratio,
    silence_vacuum_pairs, palette_flip_events, peak_highfreq_note).
    """
    return P.video_audit_check(video=video, platform=platform,
                               options=options, ffmpeg=ffmpeg,
                               ffprobe=ffprobe)


@mcp.tool()
def motion_qa_check(video: str,
                    clip_b: str | None = None,
                    options: dict | None = None,
                    ffmpeg: str = "ffmpeg",
                    ffprobe: str = "ffprobe") -> dict[str, object]:
    """Motion QA on a finished video (0 paid calls, read-only, stdlib + ffmpeg).

    Ported from ayase0307/h3-combat-impact (MIT License, Copyright (c) 2026
    ayase0307). Without clip_b -> motion-qa/1: 24fps-normalised motion curve,
    end_stall (last 2 s / middle < 0.60), opening_weak (opening 0.8 s < 0.50
    x middle), low_motion_span_s (> 0.8 s under 35 % of overall), peak_count
    (< 4 advisory for action clips), footplant_slide (border >= 18.5 and
    border/centre >= 1.35 per second — heuristic), sharpness (grey Laplacian
    variance median / p10), real fps + 2:3 pulldown. With clip_b ->
    motion-qa-seam/1: seam dead-spot check (boundary frame diff < 0.50 x
    median of +-8 neighbouring frames = dead seam; < 0.70 weak). options:
    include_curve, footplant, sharpness, use_numpy, sharpness_fps and
    threshold overrides (end_stall_ratio, opening_weak_ratio,
    low_motion_max_s, peak_count_min, footplant_border_min,
    footplant_ratio_min, seam_dead_ratio, seam_weak_ratio ...).
    """
    return P.motion_qa_check(video=video, clip_b=clip_b, options=options,
                             ffmpeg=ffmpeg, ffprobe=ffprobe)


@mcp.tool()
def match_overlap_frame_check(prev_clip: str | None = None,
                              next_clip: str | None = None,
                              prev_cut_out_s: float | None = None,
                              prev_frame: str | None = None,
                              prev_motion_vec: list | None = None,
                              options: dict | None = None,
                              ffmpeg: str = "ffmpeg",
                              ffprobe: str = "ffprobe") -> dict[str, object]:
    """Physical handle-overlap landing-frame matcher on chained I2V shots.

    Reference = prev_clip at prev_cut_out_s (or prev_frame + optional
    prev_motion_vec [dx,dy] source px/frame). Scans next_clip raw frames in
    [search_start_s, search_end_s] (default 1.8-3.5 s) and scores visual MAE
    (visual_diff), relative edge-structure diff (edge_diff), coarse outer-
    patch background shift (bg_shift_px) and Lucas-Kanade direction
    continuity (motion_dir_delta_deg / motion_cosine). Returns
    overlap-match/1 (0 paid): best_frame_idx, best_time_s, composite_error,
    tolerance_epsilon, within_tolerance, recommended_action
    (hard_cut_at_match | angle_cut_or_whip_fallback) and top_candidates.
    options: search_start_s, search_end_s, step_frames, top_n,
    tolerance_epsilon (0.18), work_width (320), overlap_s (2.5), weights,
    use_numpy, bg_shift_scale_px, include_all_scores.
    """
    return P.match_overlap_frame_check(
        prev_clip=prev_clip, next_clip=next_clip,
        prev_cut_out_s=prev_cut_out_s, prev_frame=prev_frame,
        prev_motion_vec=prev_motion_vec, options=options,
        ffmpeg=ffmpeg, ffprobe=ffprobe)


@mcp.tool()
def extract_overlap_seed_check(clip: str | None = None,
                               cut_out_s: float | None = None,
                               overlap_s: float = 2.5,
                               out_path: str | None = None,
                               ffmpeg: str = "ffmpeg",
                               ffprobe: str = "ffprobe") -> dict[str, object]:
    """Extract C(n-1) at cut_out_s - overlap_s as the C(n) I2V seed PNG.

    overlap_s default 2.5 s inside the 2.0-3.0 s preroll handle. Writes the
    frame to out_path (default: <clip stem>_overlap_seed_<t>s.png next to the
    clip) and returns overlap-seed/1: seed_time_s, seed_frame_index,
    overlap_within_rule, out_path, written, out_bytes.
    """
    return P.extract_overlap_seed_check(
        clip=clip, cut_out_s=cut_out_s, overlap_s=overlap_s,
        out_path=out_path, ffmpeg=ffmpeg, ffprobe=ffprobe)


@mcp.tool()
def hangul_viseme_prompt_check(text: str | None = None,
                               start_s: float = 0.0,
                               duration_s: float | None = None,
                               max_beats: int = 8,
                               include_syllables: bool = False,
                               syllable_timings: list | None = None) -> dict[str, object]:
    """Korean lyric -> physical lip/jaw viseme beats + English prompt hint.

    Pure stdlib (0 paid calls). Decomposes Hangul syllables into
    choseong/jungseong/jongseong and maps Hunminjeongeum articulatory
    categories to visemes: 순음 ㅁ/ㅂ/ㅃ/ㅍ -> LIPS_CLOSED (every occurrence
    listed in bilabial_anchors), 치음 -> NARROW_SLIT, 설음 ->
    SLIGHT_OPEN_TONGUE, 아음 -> OPEN_BACK, 후음 -> NEUTRAL_PASS; vowels ->
    WIDE_OPEN / MID_OPEN / ROUND_SMALL / ROUND_PUCKER / FLAT_WIDE /
    SMILE_SLIT plus brief diphthong transitions. Archaic Hunminjeongeum
    letters (ㅸ v -> LOWER_LIP_TEETH, ㆄ f -> LOWER_LIP_TEETH_PUFF, ㅱ w ->
    ROUNDED_BILABIAL_GLIDE, ㅿ z -> VOICED_TEETH_SLIT, ㆆ glottal stop ->
    GLOTTAL_HOLD, ㆍ aw -> ROUND_LOW_OPEN, ㆎ ay -> ROUND_LOW_OPEN + glide)
    are mapped too. The emitted prompt_hint is 100% English mouth-shape
    descriptions (ASCII labels — no Hangul/jamo glyphs reach the prompt).

    syllable_timings: list of (syllable, start_s, end_s) or dicts in
    POST-CUT coordinates — held vowels get their real long span, fast
    pickup syllables their real short span, and rest gaps explicitly say
    'lips softly closed/resting'. Every window carries pace + duration tags
    (rapid (130ms) / steady (320ms) / long (640ms) / held (950ms) /
    brief rest (200ms, lips softly closed)). Without timings on >= 4
    syllables timing_mode is flagged uniform_estimate. Returns
    hangul-viseme-prompt/1: beats, visemes, bilabial_anchors, prompt_hint,
    timing_mode.
    """
    return P.hangul_viseme_prompt_check(
        text=text, start_s=start_s, duration_s=duration_s,
        max_beats=max_beats, include_syllables=include_syllables,
        syllable_timings=syllable_timings)


@mcp.tool()
def identity_gate_check(cuts: list | dict | str | None = None,
                        manifest: dict | str | None = None,
                        clip: str | None = None,
                        cast_id: str | None = None,
                        options: dict | None = None,
                        max_chain: int | None = None,
                        ffmpeg: str = "ffmpeg",
                        ffprobe: str = "ffprobe") -> dict[str, object]:
    """#0.1 CHARACTER_ID_LOCK fail-closed identity hard gate (0 paid calls).

    Three checks, all identity-gate/1 (passed, verdict, errors, metrics, fix):
    * cuts (+ manifest?) -> overlap-chain depth: more than max_chain (2)
      consecutive overlap-seeded cuts without resetting to a canonical cast
      anchor is a hard overlap_chain_too_deep error; with a cast-manifest/1
      every character-bearing cut must declare a registered cast_id
      (missing_cast_id / unregistered_cast_id).
    * clip + cast_id + manifest -> compare_cut_identity: samples the cut at
      in_s/mid/tail (options in_s, out_s, times) and compares it to the cast
      anchor signature — palette cosine, hue cosine, edge/line style ratio,
      skin-tone shift, skin-coverage (character-count proxy), intra-clip
      drift -> identity_drift_blocked / style_drift_blocked below thresholds
      (tunable: min_palette_similarity 0.75, min_style_similarity 0.65,
      max_skin_tone_shift_deg 30, internal palette 0.78 / style 0.60 /
      skin-luma 35, min internal skin coverage 0.30). Pixel proxies only —
      a face-embedding model is stronger for fine facial identity.
    * manifest only -> manifest validity (cast_anchor_missing).
    """
    return P.identity_gate_check(
        cuts=cuts, manifest=manifest, clip=clip, cast_id=cast_id,
        options=options, max_chain=max_chain, ffmpeg=ffmpeg,
        ffprobe=ffprobe)


@mcp.tool()
def review_output(frames: list[str] | str, spec: dict | None = None,
                  trace_id: str | None = None,
                  extra_checks: dict | None = None) -> dict[str, object]:
    """Flow back-end: generated frame(s) + review spec -> Framecheck + human_review.

    frames: one image path or an ordered list of frame paths. spec: the
    review_spec from prepare_shot (declared_palette, dimensions, checks).
    checks.entity_time runs the freeze / speed-contrast proxies (needs >= 2
    frames). Returns review-output/1: per-check Framecheck verdicts,
    passed/verdict, human_review items, and directional inverse suggestions.
    """
    return P.review_output(frames, spec=spec, trace_id=trace_id,
                           extra_checks=extra_checks)


# =====================================================================
# Skills index tools
# =====================================================================

@mcp.tool()
def skills_index(pack: str | None = None,
                 query: str | None = None) -> dict[str, object]:
    """Index the SKILL.md files across the 7 skill packs (optional filter)."""
    return P.skills_index(pack=pack, query=query)


@mcp.tool()
def skill_get(skill_id: str | None = None, pack: str | None = None,
              skill: str | None = None,
              include_content: bool = True) -> dict[str, object]:
    """Fetch one skill by id '<pack>/<skill>' (or pack+skill). Full text included."""
    return P.skill_get(skill_id=skill_id, pack=pack, skill=skill,
                       include_content=include_content)


# =====================================================================
# Canvaslint tools
# =====================================================================

@mcp.tool()
def canvaslint_lint(text: str, require_i2v: bool = False,
                    full: bool = False) -> dict[str, object]:
    """Canvaslint declaration lint (verdict/1 + trace_id/content_hash/packs_hash).
    Compact by default (failures only + fix/did_you_mean); full=True gives
    the untouched verdict (lint[]/issues[]/12-pin skill_packs).
    require_i2v=True makes missing start_frame/character_refs I2V anchors errors."""
    return P.canvaslint_lint(text, require_i2v=require_i2v, full=full)


@mcp.tool()
def canvaslint_lint_file(path: str, require_i2v: bool = False,
                         full: bool = False) -> dict[str, object]:
    """Canvaslint declaration lint of a file on disk (compact unless full=True)."""
    return P.canvaslint_lint_file(path, require_i2v=require_i2v, full=full)


@mcp.tool()
def canvaslint_compare_ab(a: dict, b: dict) -> dict[str, object]:
    """Canvaslint A/B check: exactly one changed variable passes."""
    return P.canvaslint_compare_ab(a, b)


# =====================================================================
# Stillframe tools
# =====================================================================

@mcp.tool()
def stillframe_check(dsl: str) -> dict[str, object]:
    """Stillframe grammar/semantic check of an image-spec DSL (no evaluation)."""
    return P.stillframe_check(dsl)


@mcp.tool()
def stillframe_evaluate(dsl: str) -> dict[str, object]:
    """Stillframe declaration judgement (verdict/1 + palette + summary)."""
    return P.stillframe_evaluate(dsl)


@mcp.tool()
def stillframe_palette(dsl: str) -> dict[str, object]:
    """Canonical palette of a stillframe DSL: [{name?, hex?, share, colorspace}]."""
    return {"schema": "palette/1", "tool": "film-pipeline",
            "palette": P.stillframe_palette(dsl)}


# =====================================================================
# stillgen tools
# =====================================================================

@mcp.tool()
def stillgen_compile(dsl: str | None = None,
                     character_lock: dict | None = None,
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
                     full: bool = False) -> dict[str, object]:
    """stillframe DSL -> generation request + Canvaslint text + framecheck spec.

    skill_packs defaults to the local 12 repo commit pins. metadata needs
    model/seed/sampler/steps/guidance (missing values are reported by
    Canvaslint, never invented).
    """
    return P.stillgen_compile(
        dsl=dsl, character_lock=character_lock, skeleton=skeleton,
        negative=negative, trace_id=trace_id, metadata=metadata,
        skill_packs=skill_packs, style_profile=style_profile,
        style_mode=style_mode, vector_body=vector_body,
        extraction=extraction, rearrange_ops=rearrange_ops, full=full,
    )


@mcp.tool()
def stillgen_validate(dsl: str, character_lock: dict | None = None,
                      skeleton: dict | None = None,
                      trace_id: str | None = None,
                      skill_packs: dict | None = None,
                      vector_body: dict | None = None,
                      extraction: dict | None = None,
                      full: bool = False) -> dict[str, object]:
    """stillgen whole-request declaration judgement (verdict/1)."""
    return P.stillgen_validate(
        dsl, character_lock=character_lock, skeleton=skeleton,
        trace_id=trace_id, skill_packs=skill_packs, vector_body=vector_body,
        extraction=extraction, full=full,
    )


@mcp.tool()
def stillgen_extract_style(source: dict) -> dict[str, object]:
    """stillgen extract_style: declared palette or pixel sample -> style profile."""
    return P.stillgen_extract_style(source)


# =====================================================================
# choreo (motion) tools — stateful ones isolated per session_id
# =====================================================================

@mcp.tool()
def motion_eval(dsl: str, session_id: str = "default",
                trace_id: str | None = None) -> dict[str, object]:
    """Run choreo DSL + lint in an isolated session; blocking errors roll back."""
    return P.motion_eval(dsl, session_id=session_id, trace_id=trace_id)


@mcp.tool()
def motion_check(dsl: str) -> dict[str, object]:
    """choreo grammar/semantic check only (no physics, no state change)."""
    return P.motion_check(dsl)


@mcp.tool()
def motion_inspect(session_id: str = "default") -> dict[str, object]:
    """Committed scene state of one session (empty true when none)."""
    return P.motion_inspect(session_id=session_id)


@mcp.tool()
def motion_tx(action: str, name: str = "",
              session_id: str = "default") -> dict[str, object]:
    """Per-session snapshots: action=snapshot|restore|list."""
    return P.motion_tx(action=action, name=name, session_id=session_id)


@mcp.tool()
def motion_export(session_id: str = "default", lens: str = "",
                  style: str = "", passes: str = "", path: str = "",
                  trace_id: str | None = None) -> dict[str, object]:
    """Export committed choreo timeline JSON (lens-projected frames, optional previz)."""
    return P.motion_export(session_id=session_id, lens=lens, style=style,
                           passes=passes, path=path, trace_id=trace_id)


@mcp.tool()
def motion_prompt_compile(spec: dict) -> dict[str, object]:
    """choreo compile_prompt: declaration dict -> visual prompt fragments + losses."""
    return P.motion_prompt_compile(spec)


@mcp.tool()
def motion_timeline_compile(spec: dict) -> dict[str, object]:
    """choreo timeline_compile: timeline-spec -> three-way compile + lint."""
    return P.motion_timeline_compile(spec)


@mcp.tool()
def motion_video_extract(frames: list, specs: list, fps: float = 24.0,
                         trace_id: str | None = None) -> dict[str, object]:
    """choreo video_extract: frame sequence (PPM paths or pixel rows) -> vectors."""
    return P.motion_video_extract(frames, specs, fps=fps, trace_id=trace_id)


@mcp.tool()
def motion_vector_presets(name: str | None = None) -> dict[str, object]:
    """choreo vector-layer genre presets (sword_clash, chase, static_dialogue)."""
    return P.motion_vector_presets(name)


@mcp.tool()
def motion_vector_lint(declaration: dict,
                       dial: str | None = None) -> dict[str, object]:
    """choreo vector-layer declaration lint (cycle gain sum, parallax sign,
    axis_side, anchor radius, double count, affect reverse inference)."""
    return P.motion_vector_lint(declaration, dial=dial)


@mcp.tool()
def motion_vector_eval(declaration: dict | None = None,
                       preset: str | None = None,
                       inputs: dict | None = None,
                       frames: int = 240, fps: float = 24.0,
                       dial: str | None = None,
                       include_series: bool = False) -> dict[str, object]:
    """choreo vector-layer trajectory simulation + invariants/metrics
    (camera-subject lagged correlation, style-impact correlation, anchor
    distance, parallax error/sign/monotonicity, palette sum)."""
    return P.motion_vector_eval(
        declaration=declaration, preset=preset, inputs=inputs, frames=frames,
        fps=fps, dial=dial, include_series=include_series)


@mcp.tool()
def motion_vector_compile(declaration: dict | None = None,
                          preset: str | None = None,
                          scene: dict | None = None) -> dict[str, object]:
    """choreo vector-layer compile: prompt fragments + checklist with one
    reference frame (subject absolute and camera absolute never both emitted)."""
    return P.motion_vector_compile(declaration=declaration, preset=preset,
                                   scene=scene)


@mcp.tool()
def motion_action_blocking_lint(text: str | None = None,
                                declaration: dict | None = None,
                                cast_names: list | None = None) -> dict[str, object]:
    """Action blocking lint (2026-12-19): prose scan + structured declaration.

    text: prompt prose -> lint_action_text (unannounced crossing, 2D plane
    split, melee without 0.5-1.0 m contact, friendly-fire wording,
    exaggeration triggers, result-only knockdown without [contact -> force
    -> collapse], shooting without off-hand pin / grapple+shoot mix).
    declaration: blocking dict -> validate_blocking (figure lock, lane,
    3/4 diagonal layout, movements, melee contact band, faction ally/enemy
    targeting + silhouette/colour contrast, causation triad, off-hand pin).
    Returns {'text': verdict|None, 'declaration': verdict|None, 'passed'}.
    """
    if text is None and declaration is None:
        raise ValueError("needs text and/or declaration")
    out: dict[str, object] = {"schema": "action-blocking-lint/1",
                              "text": None, "declaration": None}
    if declaration is not None:
        out["declaration"] = P.motion_action_blocking_validate(declaration)
    if text is not None:
        out["text"] = P.motion_action_blocking_text_lint(
            text, declaration=declaration, cast_names=cast_names)
    passed = True
    for key in ("text", "declaration"):
        val = out.get(key)
        if isinstance(val, dict):
            passed = passed and bool(val.get("passed"))
    out["passed"] = passed
    return out


@mcp.tool()
def motion_action_blocking_compile(declaration: dict) -> dict[str, object]:
    """Blocking declaration -> English prompt fragments + loss record
    (3/4 diagonal staging, cast locks, faction contrast, next actions,
    brief crisp muzzle pop / black liquid splash vocabulary)."""
    return P.motion_action_blocking_compile(declaration)


# =====================================================================
# Framecheck tools
# =====================================================================

@mcp.tool()
def framecheck_palette(image: str, declared: list | None = None,
                       tolerance: float | None = None,
                       bits: int | None = None, top_n: int = 8,
                       trace_id: str | None = None) -> dict[str, object]:
    """Framecheck palette check against declared palette (or measurement only)."""
    return P.framecheck_palette(image, declared=declared, tolerance=tolerance,
                                bits=bits, top_n=top_n, trace_id=trace_id)


@mcp.tool()
def framecheck_dimensions(image: str, width: int | None = None,
                          height: int | None = None,
                          aspect: str | float | None = None,
                          aspect_tolerance: float | None = None,
                          trace_id: str | None = None) -> dict[str, object]:
    """Framecheck measured width/height/aspect vs declared."""
    return P.framecheck_dimensions(image, width=width, height=height,
                                   aspect=aspect,
                                   aspect_tolerance=aspect_tolerance,
                                   trace_id=trace_id)


@mcp.tool()
def framecheck_label(source: str, result: str, bbox: list,
                     threshold: float | None = None,
                     channel_tolerance: int = 0,
                     trace_id: str | None = None) -> dict[str, object]:
    """Framecheck pixel identity inside a protected bbox."""
    return P.framecheck_label(source, result, bbox, threshold=threshold,
                              channel_tolerance=channel_tolerance,
                              trace_id=trace_id)


@mcp.tool()
def framecheck_text(expected: str, observed: str,
                    trace_id: str | None = None) -> dict[str, object]:
    """Framecheck expected vs observed (OCR) text match."""
    return P.framecheck_text(expected, observed, trace_id=trace_id)


@mcp.tool()
def framecheck_ocr(image: str, expected: str | None = None,
                   lang: str | None = None,
                   trace_id: str | None = None) -> dict[str, object]:
    """Framecheck OCR via external tesseract (available false if missing)."""
    return P.framecheck_ocr(image, expected=expected, lang=lang,
                            trace_id=trace_id)


@mcp.tool()
def framecheck_drift(source: str, result: str,
                     threshold: float | None = None,
                     trace_id: str | None = None) -> dict[str, object]:
    """Framecheck mean-colour drift between two images."""
    return P.framecheck_drift(source, result, threshold=threshold,
                              trace_id=trace_id)


@mcp.tool()
def framecheck_contact(image: str, colour_a: str, colour_b: str,
                       tolerance: int | None = None,
                       contact_threshold_px: float | None = None,
                       expect_contact: bool = True,
                       max_mask_share: float | None = None,
                       trace_id: str | None = None) -> dict[str, object]:
    """Framecheck colour-mask contact proxy (human_review if mask missing)."""
    return P.framecheck_contact(
        image, colour_a, colour_b, tolerance=tolerance,
        contact_threshold_px=contact_threshold_px,
        expect_contact=expect_contact, max_mask_share=max_mask_share,
        trace_id=trace_id)


@mcp.tool()
def framecheck_penetration(image: str, attack_colour: str, torso_bbox: list,
                           tolerance: int | None = None,
                           allowed_depth_px: float = 0.0,
                           max_mask_share: float | None = None,
                           trace_id: str | None = None) -> dict[str, object]:
    """Framecheck attack-colour intrusion into a torso bbox (proxy)."""
    return P.framecheck_penetration(
        image, attack_colour, torso_bbox, tolerance=tolerance,
        allowed_depth_px=allowed_depth_px, max_mask_share=max_mask_share,
        trace_id=trace_id)


@mcp.tool()
def framecheck_formation(image: str, slots: list | dict,
                         occupant_colour: str | None = None,
                         background_colour: str | None = None,
                         tolerance: int | None = None,
                         slot_radius_px: float | None = None,
                         expected_count: int | None = None,
                         centroid_tolerance_px: float | None = None,
                         max_mask_share: float | None = None,
                         trace_id: str | None = None) -> dict[str, object]:
    """Framecheck formation-slot occupancy proxy."""
    return P.framecheck_formation(
        image, slots, occupant_colour=occupant_colour,
        background_colour=background_colour, tolerance=tolerance,
        slot_radius_px=slot_radius_px, expected_count=expected_count,
        centroid_tolerance_px=centroid_tolerance_px,
        max_mask_share=max_mask_share, trace_id=trace_id)


@mcp.tool()
def framecheck_motion(image: str, spec: dict,
                      trace_id: str | None = None) -> dict[str, object]:
    """Framecheck combined motion proxies (contact/penetration/formation)."""
    return P.framecheck_motion(image, spec, trace_id=trace_id)


@mcp.tool()
def framecheck_video_time(frames: list, fps: float = 24.0,
                          track_colour: str | None = None,
                          contact_colours: list | None = None,
                          torso_bbox: list | None = None,
                          attack_colour: str | None = None,
                          flicker_threshold: float | None = None,
                          drift_threshold: float | None = None,
                          trace_id: str | None = None) -> dict[str, object]:
    """Framecheck time-axis proxies over an ordered frame sequence."""
    return P.framecheck_video_time(
        frames, fps=fps, track_colour=track_colour,
        contact_colours=contact_colours, torso_bbox=torso_bbox,
        attack_colour=attack_colour, flicker_threshold=flicker_threshold,
        drift_threshold=drift_threshold, trace_id=trace_id)


@mcp.tool()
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
                             trace_id: str | None = None) -> dict[str, object]:
    """Framecheck vector-layer proxies over an ordered frame sequence:
    camera follow lagged correlation, parallax direction sign + depth
    monotonicity, palette shares, style drift proxy; measurable vs
    declaration-only variables listed in the result."""
    return P.framecheck_vector_layers(
        frames, subject_colour=subject_colour, camera_colour=camera_colour,
        background_layers=background_layers, declared_palette=declared_palette,
        camera_direction=camera_direction, max_lag_frames=max_lag_frames,
        tolerance=tolerance, palette_bits=palette_bits,
        palette_tolerance=palette_tolerance, drift_threshold=drift_threshold,
        trace_id=trace_id)


@mcp.tool()
def framecheck_entity_time(frames: list, freeze: dict | None = None,
                           speed_contrast: dict | bool | None = None,
                           fps: float = 24.0,
                           trace_id: str | None = None) -> dict[str, object]:
    """Framecheck entity_time proxies over an ordered frame sequence:
    freeze (non-protagonist region frame diff freeze_diff with camera shift,
    protagonist/background saturation color_isolation, frozen-object movement,
    release continuity) and/or speed_contrast (protagonist region motion
    energy vs other-entity region for rate > 1.0 acceleration).  Missing mask
    => human_review."""
    return P.framecheck_entity_time(frames, freeze=freeze,
                                    speed_contrast=speed_contrast, fps=fps,
                                    trace_id=trace_id)


# =====================================================================
# Repo diagnostics
# =====================================================================

@mcp.tool()
def repo_status() -> dict[str, object]:
    """Where the 12 repos were found, their commit pins (trace/1), loaded modules."""
    return loader.status()


# =====================================================================
# Resources: skill://... and film-pipeline://repos
# =====================================================================

@mcp.resource("skill://index", name="skills-index",
              description="Index of the SKILL.md files across the 7 skill packs",
              mime_type="application/json")
def skill_index_resource() -> dict:
    return P.skills_index()


@mcp.resource("skill://{pack}/{skill}", name="skill-doc",
              description="Raw SKILL.md markdown of one skill (e.g. skill://affectskill/facial-facs)",
              mime_type="text/markdown")
def skill_doc_resource(pack: str, skill: str) -> str:
    return P.skill_get(pack=pack, skill=skill, include_content=True)["content"]


@mcp.resource("film-pipeline://repos", name="repo-pins",
              description="Repo checkout paths, git commit pins (trace/1 skill_packs)",
              mime_type="application/json")
def repo_pins_resource() -> dict:
    return loader.status()


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
