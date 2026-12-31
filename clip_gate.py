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
7. ``stacked_camera_moves`` — contradictory / stacked camera moves in one
   clip: ``static`` wording together with a move (push-in / pull-out /
   pan / tilt / zoom / orbit / crane / track), opposite moves (zoom in vs
   zoom out, pan left vs pan right, tilt up vs tilt down), or two move
   families at once (``push_in + zoom`` = dolly zoom and ``pan + track``
   are allowed compounds).
8. ``unattributed_quote_dialogue`` — quoted dialogue (``"…"`` / ``“…”`` /
   ``「…」`` / ``『…』`` / ``'…'``) with no speaker name or ``@name`` nearby
   (card ``speaker``/``cast`` or text attribution).  Unattributed quotes
   become invented on-screen subtitles.
9. ``i2v_still_redescription`` — only when the card is image-to-video
   (``mode: "i2v"`` or options ``mode``/``i2v``): the prompt re-describes
   dense static appearance / wardrobe / setting instead of focusing on
   motion and camera.  The i2v start frame already carries the look.
10. ``excessive_vfx_in_midfight`` — a mid-combat clip piles magic / beam /
   glow VFX (lightning, aura, shockwave, fireball …) instead of grounded
   physics (dust, sparks, sleeves, leaves, blade scars).  VFX is a gauge at
   state-transition beats only; the mid-fight block reads physical.
11. ``missing_aftermath_or_payoff`` — a non-ending high-impact beat has no
   aftermath / recoil / environment payoff (recoil duration, embedded mark,
   debris, crouch → rise).  Exempt when the card is explicitly marked
   ``ending_hook: true`` (ending cut without decay).
12. ``missing_reaction_anchor`` — gentle advisory: a phase / escalation
   transition beat has no face or eye close-up (reaction anchor) to read the
   judgement before the effect.
13. ``entity_lock_missing`` — **#0 WORLD_LOCK**: a multi-shot clip card
   (``seq_index > 0`` or ``multi_shot: true``) that lacks an entity lock /
   anchor (``entity_lock`` | ``anchor_frame`` | ``prev_end_frame`` …), or an
   action cut that declares a standalone ``t2v`` mode.  Persistent entities
   ``N`` keep locked space ``(x,y,z)`` · time ``t`` · facing/axis · outgoing
   motion vector and appearance/prop flow across the whole scene; a cut only
   changes how the same locked world is filmed.  Require master anchor
   frames + I2V chaining.  Optional ``appearance_prop_flow`` declares the
   planned appearance/prop change mode — ``cumulative_damage`` (intended
   wounds/dust/tears/wetness/drawn-bloodied blade) or
   ``intentional_transform`` (intended transformation/awakening/costume
   swap); unplanned appearance/prop drift is forbidden.
14. ``action_speed_too_slow`` — **#0.5 ACTION_SPEED_NATURAL**: natural
   generative playback is **1.0–1.35× (default 1.25–1.30×)**.  A declared
   ``playback_speed_x`` below 1.0 reads like slow motion unless
   ``intentional_slowmo: true`` (no declared speed = natural 1.0×, not
   flagged).  Achievement of speed/punch comes from core trimming (cut dead
   lead/tail), tight cut timing, impact hitstop/shake, whip transitions and
   diegetic audio transients — not from speeding every layer up.
15. ``vfx_unbound_surface`` — **#0 WORLD_LOCK · VFX_PHYSICAL_BINDING
   (No Wallpaper · No Stamp)**: prompt/card mentions residual surface VFX
   (blood, bloody, gore, blood-soaked, splatter, 피, 혈흔, 피투성이, 그을음,
   soot, scorch, 얼룩, stain …) without a declared physical host/surface
   binding (``vfx_surface_binding`` / ``surface_anchor``) and without
   host + causal propagation phrasing (skin/blade/shutter/floor/sleeve +
   drip/seep/spread/arc/from impact/따라 번/흐르/묻어).  Effects bind to
   real 3D surfaces (not a 2D wallpaper on the lens), propagate contact
   point → arc → spread/soak (not stamped on), and mood-only
   bloody/gore wording needs cause → surface → propagation.
16. ``global_fast_forward_excessive`` — **#0.5 ACTION_SPEED_NATURAL**: a
   declared ``playback_speed_x`` above 1.35× — uniform ``setpts`` speeds up
   rain, cloth, background and all characters together (global
   fast-forward, not perceived action speed).  Allowed only when marked
   ``intentional_fast_forward: true`` or ``speed_ramp_effect: true``.
17. ``speed_jump_cliff`` — adjacent-cut speed continuity: the speed delta
   from the previous cut (``prev_playback_speed_x`` or the previous card in
   ``check_clip_cards``) must stay ≤ 0.25× unless ramped/eased
   (``speed_ramp_effect``) or marked ``intentional_speed_contrast: true``.
   Prevents ``1.5× → 2.43×`` speed cliffs.
18. ``prop_deform_without_contact`` — rigid-prop causality: a prompt that
   asks a rigid prop (metal shutter, concrete wall, glass, door, steel …)
   to dent/bend/buckle/ripple/wobble without any physical contact word
   (hit/slam/strike/impact/collide or Korean 충돌/격돌/부딪/타격/맞아).
   Rigid props react only through ``contact event → local dent/scar``,
   never pre-contact ripple or whole-sheet cloth-like buckling.
19. ``negative_vfx_trigger`` — positive-only material constraint: negative
   effect phrases (``no burst``, ``no shockwave``, ``no energy``, ``no
   splash``, ``no anime``, ``no vfx``, ``no magic``, 버스트 없, 충격파 없,
   효과 없, 이펙트 없) tend to trigger the unwanted AI splash/burst VFX.
   Carries a structured ``rewrite_hint`` proposing a positive-only
   second-pass prompt phrasing (describe only the grounded physical
   aftermath) so callers can rewrite before a 2nd generation.
20. ``pregen_declaration_missing`` / ``pregen_declaration_vague`` /
   ``pregen_declaration_invalid`` — **Gate 5 STRICT PRE-GENERATION
   DECLARATION CONTRACT** (opt-in: options ``pregen_declaration: true``, or
   ``check_pregen_declaration(cuts)``).  Before a single paid Flow call every
   cut must explicitly declare all five fields — ``shot_purpose``,
   ``entity_lock``, ``appearance_prop_flow``, ``playback_speed_x``,
   ``handle_overlap``.  Missing/empty -> missing; placeholder or meaningless
   text (``tbd`` / ``n/a`` / ``none`` / ``any`` / ``없음`` / ``미정`` / a bare
   boolean where an anchor is required ...) -> vague; wrong type or
   out-of-contract value (speed outside 1.0–1.35×, overlap_s outside the
   2.0–3.0 s handle, k != 1.000, unknown appearance mode, handle_overlap
   contradicting the cut's seed) -> invalid.  Every error carries the field
   and a concrete per-field ``fix`` so the plan is fixed in [레포 계산] and
   re-checked (0 paid calls) instead of discovering the defect after a
   credit was spent.
21. ``mid_transition_keyframe_split`` — **#0.7 TRANSITION_KEYFRAME_SPLIT**
   (opt-in: declared transition fields, or options
   ``mid_transition_split: true`` to also scan prompt text).  One clip
   that holds 2+ state transitions (closed -> open -> closed, right hand
   <-> left hand, 90°+ rotation then return ...) — or 1 transition on a
   long >= 5 s take — must be split into separate IMAGE keyframes
   ``A (start) -> B (mid) -> C (end)``, each a 1.5-2.5 s clip, generated in
   PARALLEL from the clean original master anchor.  A long 5-10 s
   single-action take gets padded with model slow-motion, so the short
   split also wins on playback tempo.  A declared split
   (``keyframe_split`` / ``transition_keyframes`` with 3 keyframes and
   ``keyframe_durations_s`` inside 1.5-2.5 s) satisfies the rule.
22. ``frame_chaining_drift_risk`` — **#0.7** (same opt-in): never
   re-extract a previous video's last frame as the next transition
   keyframe (``keyframe_source: "prev_end_frame"``, ``frame_chaining: true``,
   a start/seed reference to a previous clip end frame, or prompt text
   asking to extract the last frame).  A/B/C chained from video end frames
   drift — face, lighting and sharpness degrade step by step.  When no
   clean master-anchor source is declared for the transition keyframes the
   check reminds the caller to declare ``keyframe_source`` (e.g.
   ``master_anchor:anchors/lead_v5.png``).
23. ``turnaround_in_video_prompt`` — **#0.7** (opt-in: declared turnaround
   fields, or options ``turnaround_separation: true`` to also scan prompt
   text).  The six-face turnaround (top/bottom/left/right/front/back,
   정면·후면·좌·우·위·아래) is an IMAGE anchor generation rule only — listing
   it in the video model's text prompt overloads the prompt and a 2D
   pixel-probability model forgets it as soon as the wrist or door moves.
24. ``motion_breakdown`` — opt-in cut-card ``motion: {start, action, end}``
   block (only when ``motion`` is a dict; a plain string ``motion`` keeps
   its legacy role as a prompt-text alias).  Shape: all three slots must be
   non-empty strings (``clip_motion_shape_invalid``, error).  Camera wording
   (``CAMERA_MOVE_PATTERNS`` families + a bare camera reference) inside
   ``motion.action`` mixes the subject action with the camera
   (``clip_motion_camera_action_mixed``, warning — one core action verb in
   ``action``, the move goes to ``camera`` / ``camera_intent``).  The
   existing ``_check_freeze_end_phrasing`` patterns run on ``motion.end``
   (``clip_motion_freeze_end``, error — ``뻗은 채`` / ``holding the pose``
   freezes the last ~1 s; the clip must end mid-motion).  Pure helper
   ``compile_motion_text(motion)`` joins the three slots into one sequential
   prompt line (no new MCP tool).
25. ``take_review`` — opt-in per-shot take ledger ``review: {verdict, note}``
   (``templates/take_ledger.json`` shows the row shape).  ``verdict`` must
   be one of ``KEEP`` | ``CHECK`` | ``revise``
   (``clip_take_review_invalid_verdict``, error); ``CHECK`` / ``revise``
   need a non-blank ``note`` (``clip_take_review_note_missing``, error);
   ``KEEP`` on a card whose ``review_output.verdict`` or ``post_gen_check.verdict``
   for the same ``trace_id`` is failing (``fail`` /
   ``review_failed``) raises ``clip_take_review_contradiction`` (warning).
26. ``language_declaration`` — opt-in ``voice_lang`` / ``sub_lang`` per cut.
   Both must be non-empty strings when present (``none`` allowed for
   ``sub_lang`` or a silent cut; ``clip_language_field_invalid``, error).
   ``sub_lang`` set to a real language while ``allow_text_in_frame`` is not
   true raises ``clip_subtitle_text_risk`` (error, same family as
   ``raw_hangul_in_visual_prompt`` / ``character_name_label_risk`` — the
   video model renders in-frame text as floating gibberish).  Pure helper
   ``compile_language_clause(voice_lang, sub_lang)`` builds the short
   English closing clause ("Spoken language: Korean; no on-screen
   subtitles.").
27. ``stitch_frame_stability`` — opt-in mid-action seam declaration
   (``motion_cut: true`` / ``motion_cut: "match_on_motion"`` /
   ``stitch_frame: {mode, state}`` / ``seam: {mode, frame_state}`` /
   ``match_on_motion: true``).  A seam that joins MID-ACTION
   (``match-on-motion`` / ``mid_action_cut``) on a frame marked unstable —
   ``airborne`` / ``takeoff`` / ``jump_start`` / ``feet_off_ground`` /
   ``mid_air`` ... — raises ``clip_stitch_frame_airborne`` (warning, never
   an error): move the stitch to a stable in-progress frame (e.g. 0.25 s
   earlier, feet on the ground).  A grounded/planted state, a hard cut, or
   no declaration stays pass/skipped.
   [가설/힌트] 2026-12-29 3편(손오공 vs 메두사, 시댄스 실사풍 74초) 실전
   메모 기반 힌트; A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님.
28. ``previz_proxies`` — opt-in previz / doll blocking proxy declaration
   (``previz_proxies`` / ``previz_proxy`` / ``previs_proxies`` /
   ``proxy_objects``, or nested ``previz.proxies`` / ``blocking.
   previz_proxies``).  When a fluid or particle (water droplets, splash,
   fire, flame, smoke, fog, dust, sparks, rain, snow, blood, liquid,
   particles ...) is declared as a proxy in the previz, raises
   ``clip_previz_fluid_shape_proxy`` (warning): a simple-shape proxy in the
   reference video can render beads/shapes even when the prompt text says
   'real water splash' — remove fluids/particles from the previz.  Entries
   marked removed / disabled / proxy none are ignored.
   [가설/힌트] 2026-12-29 3편(손오공 vs 메두사, 시댄스 실사풍 74초) 실전
   메모 기반 힌트; A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님.
29. ``sky_cloud_sea_gradient`` — opt-in visual style reference rule
   (2026-12-31, 영민 님 제공 레퍼런스 영상 + 사용자 원문 3줄: 하늘은 세로
   방향으로 뚜렷한 변화 — 채도 높음→낮음, 명도 낮음→높음 / 구름은 외곽선이
   선명하고 내부는 부드러우며 배경은 매끄러움 / 청록색 그라데이션 바다
   표면에 가느다란 은빛 반짝임이 일렁임).  Opt-in: the card declares
   ``sky_cloud_sea_gradient`` (or ``sky_cloud_sea`` / a ``style_rules``
   entry / options flag).  Warning only — a prompt text proxy: when the
   chosen prompt lacks one of the three principles
   (``clip_sky_cloud_sea_gradient_missing``) it carries
   ``rewrite_hint`` = ``SKY_CLOUD_SEA_CLAUSE``; wording that contradicts
   them (flat/uniform sky, cloudless sky, 단색 하늘 ...) raises
   ``clip_sky_cloud_sea_gradient_conflict``.  Pure helper
   ``compile_sky_cloud_sea_clause()`` returns the clause; no new MCP tool.
   [원문] 사용자 제공 레퍼런스(2026-12-31) 기반 규칙 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
30. ``mucha_closed_loop_gaze`` — opt-in composition reference rule
   (2026-12-31, 영민 님 제공 이미지 레퍼런스(무하 구도 번호 주석 ①~⑤) —
   꽃과 줄기로 얼굴을 한 바퀴 감싸 시선이 ①→②→③→④(얼굴)→⑤→① 폐루프를
   돌아 프레임 밖으로 새지 않음).  Opt-in: the card declares
   ``mucha_closed_loop_gaze`` (or ``mucha_gaze_loop`` /
   ``closed_loop_gaze`` / a ``composition_rules`` entry / options flag).
   When the prompt (or ``loop_steps``) lacks enclosing flowers/curves or the
   closed-loop gaze path -> ``clip_mucha_closed_loop_missing`` (with
   ``rewrite_hint`` = ``compile_mucha_closed_loop_clause()``); wording that
   sends the gaze out of the frame -> ``clip_mucha_gaze_leak`` (negated
   forms like 'never out of the frame' are ignored).  Pure helper
   ``compile_mucha_closed_loop_clause()``; no new MCP tool.
   [원문] 사용자 제공 레퍼런스(2026-12-31) 기반 규칙 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
31. ``reference_sheet_leak_guard`` — opt-in check for a card whose first
   frame is a reference sheet (``first_frame_is_reference_sheet: true``;
   aliases ``first_frame_reference_sheet`` /
   ``reference_sheet_first_frame`` / options ``reference_sheet_leak_guard``).
   Tallies a prompt-text proxy against the 2026-12-31 reference digest
   (#39 うきよ): (a) declaration that the first frame is a reference sheet
   and not part of the film, a hard cut to shot 1 and never shown again ->
   ``clip_reference_sheet_declaration_missing``; (b) a panel/grid white-
   background / divider-line exclusion clause ->
   ``clip_reference_sheet_panel_exclusion_missing`` (both warning, strict
   promotes).  Pure helper ``compile_reference_sheet_header(panels,
   mob_desaturation)`` returns the canonical 3-sentence English
   ``REFERENCE SHEET.`` header + optional panel-role lines + mob
   desaturation note + exclusion clause; no new MCP tool.
   [원문] 사용자 제공 레퍼런스 요약(2026-12-31) 기반 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
32. ``identity_marker_floor`` — opt-in when ``identity_markers`` (list of
   marker strings) and/or ``rigid_parts`` / ``soft_parts`` are declared on
   the card or a character spec (``character`` / ``character_spec`` /
   ``identity`` / ``identity_spec`` / ``character_specs`` …).  Every shot
   must mention at least ``min_visible_markers`` (default 2) declared
   markers in its prompt (case-insensitive substring/token match) ->
   ``clip_identity_marker_floor_unmet``.  A declared rigid part directly
   paired with a bend/stretch/deform verb in the same clause ->
   ``clip_rigid_part_deform`` (negated verbs like 'never bends' ignored).
   Both warning; no new MCP tool.
   [원문] 사용자 제공 레퍼런스 요약(2026-12-31) 기반 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
33. ``repair_3line_contract`` — opt-in when ``repair_mode: true`` or a
   ``repair_contract`` dict/list is supplied (options ``repair_mode`` /
   ``repair_3line_contract`` too).  All 3 lines must be non-empty:
   ``keep`` (남길 것) · ``fix`` (고칠 것) · ``pass_criterion`` (합격 눈표) ->
   ``clip_repair_contract_incomplete``; a ``pass_criterion`` without a
   visible outcome (gap/background/between/보일/틈 …) ->
   ``clip_repair_pass_criterion_not_visible`` (both warning).  No new MCP
   tool.  Pure helper ``diagnose_frame_drift(shape_mismatch,
   position_mismatch, repeated_action)`` routes a bad frame: shape ->
   ``"reference_sheet"``, position -> ``"previous_cut_last_frame"``,
   repeated action with shape & position matching -> ``"trim_edit_point"``
   (combined flags keep every needed step in priority order).
   [원문] 사용자 제공 레퍼런스 요약(2026-12-31) 기반 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
34. ``end_frame_guard`` — opt-in when an end frame is declared on the card
   (``end_frame`` / ``has_end_frame: true`` / ``end_frame_spec``; options
   ``end_frame_guard``).  Default is end frame OFF; chaining the previous
   clip's last frame to the next clip's START frame (``start_frame_ref`` /
   ``prev_end_frame_ref`` / ``start_frame_is_previous_last``) is allowed and
   does NOT trigger this guard.  A bare ``has_end_frame: true`` / ``end_frame``
   without the 4-condition checklist -> ``clip_end_frame_checklist_missing``;
   an ``end_frame_spec`` dict missing any of ``is_exact_end_moment`` ·
   ``reachable_in_duration`` · ``result_state_not_pose`` ·
   ``same_headcount_and_positions`` -> ``clip_end_frame_spec_incomplete``
   (both warning, ``rewrite_hint`` = ``END_FRAME_CHECKLIST_HINT``).
   [원문] @DeepDive_KR 9원칙 ① (2026-12-31) 기반 — 생성기 강제 아님,
   opt-in 카드에만 돈다.
35. ``camera_facing_gaze_guard`` — opt-in when the card/options declare
   ``enforce_non_camera_gaze`` / ``camera_facing_gaze_guard``.  Korean or
   English prompt wording that turns the actor's chest/face/eyes toward the
   lens (``가슴을 렌즈`` · ``카메라를 향해`` · ``chest toward camera`` ·
   ``facing the camera`` · ``looking directly at camera`` …; negated forms
   ignored) -> ``clip_camera_facing_gaze`` (warning).  Explicit
   ``allow_fourth_wall: true`` or a declared symbolic loop
   (``mucha_closed_loop_gaze`` / ``is_symbolic_loop: true``) auto-allows
   fourth-wall gaze (conflict resolution #3); no new MCP tool.
   [원문] @DeepDive_KR 9원칙 ④ (2026-12-31) 기반 — opt-in 카드에만 돈다.
36. ``single_color_light_bleed_guard`` — opt-in when the card/options declare
   ``enforce_light_falloff`` / ``single_color_light_bleed_guard``.  A bare
   colored artificial/local light phrase (``붉은 조명`` · ``파란 빛`` ·
   ``red lighting`` · ``neon blue light``) that lacks the local falloff /
   radius constraint (``1m`` · ``이내`` · ``within 1m`` · ``localized`` ·
   ``falloff`` · ``around the lamp``) or the explicit surface base colors
   (``회색`` · ``흰색`` · ``gray concrete`` · ``neutral``) ->
   ``clip_single_color_light_bleed`` (warning).  Natural atmospheric
   gradients (하늘 · 바다 · 그라데이션 · sky · sea · ocean · gradient) are
   exempt even when ``sky_cloud_sea_gradient`` is declared (conflict
   resolution #2).  [원문] @DeepDive_KR 9원칙 ⑤ (2026-12-31) 기반.
37. ``handoff_and_obstacle_side_guard`` — opt-in when the card/options
   declare ``handoff_action`` / ``obstacle_side_required`` /
   ``two_hand_action`` (or structured ``handoff_recipient_hand`` /
   ``obstacle_side``).  A handoff scene without which hand the receiver
   uses -> ``clip_handoff_recipient_hand_missing``; a rigid obstacle
   (난간 · 기둥 · railing · pillar) without which side the person is on ->
   ``clip_obstacle_side_missing``; a two-handed task without both hands'
   roles -> ``clip_two_hand_roles_missing`` (all warning).
   [원문] @DeepDive_KR 9원칙 ⑧·⑨ (2026-12-31) 기반.
38. ``multishot_min_duration_and_carryover`` — opt-in when
   ``multishot_cuts`` and/or ``carryover_states`` lists are declared.  A cut
   whose generation duration is under 1.0 s -> ``clip_multishot_cut_too_short``;
   a carryover state (broken window, injury, wet clothes, prop state …)
   missing from the current shot prompt -> ``clip_carryover_state_missing``.
   Separate ``gen_duration_s`` (enforced >= 1.0 s) and ``edit_duration_s``
   (short 0.2–0.9 s allowed, info note ``"trim in post"`` in ``notes[]``) are
   supported (conflict resolution #4).  [원문] @DeepDive_KR 9원칙 ②·⑦
   (2026-12-31) 기반.
39. ``rule_conflict_resolution`` — deterministic cross-rule conflict layer
   (no new MCP tool, optional ``notes[]`` in the verdict): (1) a reference
   sheet first frame plus frame chaining / start-from-previous-last ->
   ``clip_conflict_first_frame_mode`` with a structured ``resolution``
   (keep previous_last_frame as frame 1 and move the reference sheet to an
   ``@ImageN`` design-reference slot, or disable chaining); (2) natural
   atmospheric gradients exempt from the light-bleed guard; (3)
   ``mucha_closed_loop_gaze`` / ``is_symbolic_loop`` / ``allow_fourth_wall``
   auto-allow fourth-wall gaze; (4) ``gen_duration_s`` vs ``edit_duration_s``
   split (trim in post note); (5) ``shot_size`` ECU/SILHOUETTE relaxes the
   identity marker floor to 1 and INSERT/DETAIL to 0.  Stays ``skipped``
   when no conflict pair is present.
   [원문] Zoharvan12/kolbo-skills (MIT License, Copyright (c) 2026 Kolbo.AI)
   ``kolbo-creative-director/references/failure-catalog.md`` +
   ``blocking-continuity.md`` (pushed 2026-12-29) 기반 — 생성기 강제 아님,
   opt-in·warning 전용, 미실행 시 ``unexecuted[]``에 ``status: "skipped"`` +
   ``unexecuted_reason`` 명시.
40. ``no_prior_take_frame_ref`` — opt-in when ``model_mode`` is declared.
   ``model_mode`` missing/unrecognized -> ``skipped``
   (``model_mode_undeclared``).  ``model_mode == "flow_i2v_chain"`` (Flow
   single-I2V chaining) -> ``skipped``
   (``conflict_resolved_flow_i2v_chain``, recorded in
   ``rule_conflict_resolution``).  Only ``model_mode ==
   "seedance_multi_dna"`` plus a storyboard still / prior-take frame
   reference (``storyboard_still`` · ``reference_kind`` · ``refs`` ·
   ``frame_chain`` · prev-end ``start_frame_ref`` · prompt wording) ->
   ``clip_prior_take_frame_ref`` (unless ``user_requested_reference`` /
   ``allow_prior_take_frame``: true).
41. ``camera_axis_side_and_geography`` — opt-in when ``camera.axis_side`` /
   ``geography_block`` / multi-shot single-dialogue context
   (``multi_shot_single_dialogue`` · ``single_dialogue_shots`` ...) is
   declared; otherwise ``skipped`` (``camera_axis_undeclared``).
   ``camera.axis_side`` flipping across consecutive shots without an
   explicit transition (field or prompt wording) ->
   ``clip_camera_axis_side_flip`` (an explicit transition passes and is
   recorded in ``rule_conflict_resolution``).  Multi-shot singles /
   geography block missing screen-left/screen-right + camera side + main
   light -> ``clip_camera_axis_geography_missing``.
42. ``realtime_no_slowmo_and_jump_beats`` — opt-in when an action/jump shot
   or ``realtime_policy`` / ``slow_motion`` is declared; otherwise
   ``skipped`` (``motion_policy_undeclared``).  A jump beat that names
   airborne height/peak without crouch · push · ~1 s duration · bent-knee
   landing -> ``clip_jump_beat_incomplete``; ``slow_motion: false`` (or a
   real-time policy) whose prompt lacks "real time" / "no slow motion" ->
   ``clip_realtime_policy_unstated``.  Intentional slow motion
   (``slow_motion: true`` / ``intentional_slowmo``) passes and is recorded
   in ``rule_conflict_resolution``.
43. ``negative_two_cast_tag_guard`` — warns ``clip_negative_two_cast_tag``
   ONLY when one sentence/clause carries a negation (no · never · don't ·
   without · 금지 · 말고) AND >= 2 ``@Name`` cast tags (attachment tags
   @Image1/@Audio1 do not count).  0 or 1 cast tag in negative clauses
   ("no text, no watermark") -> ``skipped``
   (``fewer_than_two_cast_tags``).
44. ``no_music_extended_guard`` — ``audio_policy: "music"`` / ``"bgm"``
   -> ``skipped`` (``conflict_resolved_music_mode``, recorded in
   ``rule_conflict_resolution``).  Neither ``audio_policy: "no_music"``
   nor "no music" in the prompt -> ``skipped``
   (``no_music_policy_undeclared``).  "no music" requested without
   excluding riser · stinger · drone · bass hit ->
   ``clip_no_music_underspecified``.
45. ``unnamed_standin_guard`` — opt-in when ``cast_tags`` / ``dna_tags``
   are declared; otherwise ``skipped`` (``cast_tags_undeclared``).  An
   untagged stand-in ("a third man", "another woman", "a stranger",
   "another guy", "someone else" ...) -> ``clip_unnamed_standin``
   (negated forms and clauses that tag the stand-in with an @Name are
   ignored).
46. ``call_budget_and_start_state_guard`` — call budget: shots marked
   dialogue/props/contact count their ``gen_duration_s`` only against
   <= 7 shots / <= 20 s (``call_kind == "repair"``: <= 5 shots / <= 14 s)
   -> ``clip_call_budget_exceeded`` (a fast-MV edit_duration_s split is
   recorded in ``rule_conflict_resolution``).  No call metadata ->
   ``skipped`` (``call_metadata_undeclared``, sub_check call_budget).
   ``call_index >= 2`` without ``[START STATE]`` / ``start_state`` ->
   ``clip_start_state_missing``; ``call_index`` undeclared -> ``skipped``
   (``call_index_undeclared``, sub_check start_state).

   The 2026-12-31 kolbo addition also extends ``rule_conflict_resolution``:
   (6) ``no_prior_take_frame_ref`` vs frame_chain / end_frame_guard (Flow
   single-I2V chaining) — ``model_mode`` gate (flow_i2v_chain skips the
   guard: ``conflict_resolved_flow_i2v_chain``; seedance_multi_dna with
   chaining keeps DNA references); (7) ``no_music_extended_guard`` vs
   MV/BGM tracks (``audio_policy`` music/bgm skips the guard:
   ``conflict_resolved_music_mode``); (8) ``call_budget_and_start_state_guard``
   vs fast MV montage (``edit_duration_s`` vs ``gen_duration_s`` — only
   ``gen_duration_s`` and dialogue/props/contact shots count, trim in
   post); (9) ``realtime_no_slowmo_and_jump_beats`` vs intentional slow
   motion (``slow_motion: true`` / ``intentional_slowmo`` passes);
   (10) ``camera_axis_side_and_geography`` flip vs an explicit transition
   (named camera-side change passes).  Info-only resolutions land in
   ``notes[]``.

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
    camera (camera_move | camera_motion | camera_state),
    speaker (dialogue_speaker | speakers | cast | cast_names | characters),
    mode (gen_mode | generation_mode; "i2v" = image-to-video), i2v,
    beat (beat_type | beat_role | phase | clip_role | combat_phase | stage),
    vfx (effects | effect | visual_effects | fx), ending_hook, aftermath,
    payoff, reaction_anchor, is_midfight, transition,
    seq_index (shot_index), multi_shot,
    entity_lock (world_anchor | anchor_frame | prev_end_frame),
    appearance_prop_flow ({mode: cumulative_damage|intentional_transform}),
    playback_speed_x (speed_multiplier), intentional_slowmo,
    intentional_fast_forward (speed_ramp_effect), prev_playback_speed_x,
    intentional_speed_contrast, vfx_surface_binding (surface_anchor |
    surface_binding), handle_overlap (bool | "overlap" | "anchor" |
    {enabled, overlap_s, in_s, k, match_mode, seed_from}), overrides
    (waivers), checks,
    #0.7 (opt-in): state_transitions (transitions | state_changes |
    transition_sequence | state_sequence | action_physics.mechanism_state
    .state_sequence), transition_count, hand_sequence (handedness_sequence),
    hand_switches, handedness_switch, rotation_events, duration_s,
    keyframe_split (transition_keyframes | split_keyframes | keyframe_plan),
    keyframe_durations_s (segment_durations_s | split_durations_s),
    keyframe_source (transition_keyframe_source | keyframes_source),
    frame_chaining, turnaround (turnaround_views | turnaround_sheet),
    # 2026-12-29 opt-in warnings (3편 실전 메모, [가설/힌트]):
    #   motion_cut (bool | str | dict), stitch_frame (str | {mode, state}),
    #   seam ({mode, frame_state}), match_on_motion, mid_action_cut,
    #   stitch_frame_state, airborne / takeoff / jump_start / feet_off_ground;
    #   previz_proxies (list | dict), previz_proxy, previs_proxies,
    #   proxy_objects, previz.proxies, blocking.previz_proxies
    # 2026-12-31 opt-in visual style / composition reference rules:
    #   sky_cloud_sea_gradient (bool | str | dict), sky_cloud_sea;
    #   mucha_closed_loop_gaze (bool | str | dict), mucha_gaze_loop,
    #   closed_loop_gaze; style_rules / visual_style_rules /
    #   composition_rules / style_rule / style_preset / composition (names)
    # 2026-12-31 opt-in reference rules (#39 うきよ / #28 PENGUINJA):
    #   first_frame_is_reference_sheet (bool | str | dict),
    #   first_frame_reference_sheet, reference_sheet_first_frame,
    #   reference_sheet_panels / panel_roles / panels, mob_desaturation;
    #   identity_markers (list | str), rigid_parts, soft_parts,
    #   min_visible_markers (default 2), character / character_spec /
    #   identity / character_specs specs;
    #   repair_mode (bool), repair_contract ({keep, fix, pass_criterion} |
    #   [keep, fix, pass_criterion]), repair_keep / repair_fix /
    #   repair_pass_criterion
    # 2026-12-31 opt-in DeepDive 9원칙 rules (5 checks) + conflict layer:
    #   end_frame (path | dict), has_end_frame (bool | dict), end_frame_spec
    #   ({is_exact_end_moment, reachable_in_duration, result_state_not_pose,
    #   same_headcount_and_positions}); enforce_non_camera_gaze,
    #   camera_facing_gaze_guard, allow_fourth_wall, is_symbolic_loop;
    #   enforce_light_falloff, single_color_light_bleed_guard;
    #   handoff_action, obstacle_side_required, two_hand_action,
    #   handoff_recipient_hand, obstacle_side; multishot_cuts (list of
    #   {cut_id, gen_duration_s, edit_duration_s, duration_s, prompt}),
    #   carryover_states (list | str), shot_size / shot_scale
    # 2026-12-31 opt-in kolbo failure-catalog rules (7 checks, MIT
    # Zoharvan12/kolbo-skills — every skip carries an explicit
    # unexecuted_reason in out["unexecuted"]):
    #   model_mode ("seedance_multi_dna" | "flow_i2v_chain"), storyboard_still,
    #   reference_kind, refs, user_requested_reference / allow_prior_take_frame;
    #   camera ({axis_side, ...} | axis_side), camera_axis_side / axis_side,
    #   prev_camera_axis_side, geography_block, multi_shot_single_dialogue,
    #   single_dialogue_shots, axis_cross / camera_crosses_line;
    #   realtime_policy, slow_motion, jump_beat / is_jump, action_shot,
    #   beat / shot_type (jump ...); cast_tags / dna_tags;
    #   audio_policy ("no_music" | "music" | "bgm"); call_shots (list of
    #   {gen_duration_s, edit_duration_s, dialogue, props, contact}),
    #   call_duration_s, call_kind ("repair" | ...), call_index, start_state
    # options: mid_transition_split, turnaround_separation,
    #          sky_cloud_sea_gradient, mucha_closed_loop_gaze, style_rules,
    #          reference_sheet_leak_guard, repair_3line_contract,
    #          repair_mode, min_visible_markers, end_frame_guard,
    #          camera_facing_gaze_guard, enforce_non_camera_gaze,
    #          enforce_light_falloff, handoff_and_obstacle_side_guard,
    #          multishot_min_duration_and_carryover

Result (``clip-gate/1``)::

    {schema, tool, clip_id?, passed, counts:{errors,warnings,overrides},
     errors:[{rule,severity,detail,fix,...}], warnings:[...],
     overrides:[{rule,clip_id,reason}], checks:{check:state},
     notes?:[{kind,conflict,note,...}]   # info-only (conflict resolutions,
                                          # "trim in post")
     unexecuted?:[{check,status:"skipped",unexecuted_reason,sub_check?}]
                                          # explicit non-execution records
                                          # (kolbo 7 checks, never a silent
                                          #  fake pass)


``passed`` is ``errors == 0``.  Warnings do not fail the gate unless a
severity override / ``strict`` turns them into errors.  The lint is text and
field only — whether the generator obeys the card is human review.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = [
    "check_clip_card", "check_clip_cards", "lint_clip_card",
    "check_sequence_directing_gates", "check_pregen_declaration",
    "PREGEN_DECLARATION_FIELDS",
    "compile_motion_text", "compile_language_clause",
    "compile_sky_cloud_sea_clause", "compile_mucha_closed_loop_clause",
    "MOTION_SLOT_FIELDS", "TAKE_REVIEW_VERDICTS",
    "STITCH_FRAME_SUGGESTED_OFFSET_S", "STITCH_MID_ACTION_MODES",
    "STITCH_UNSTABLE_STATES", "PREVIZ_PROXY_KEYS",
    "SKY_CLOUD_SEA_CLAUSE", "MUCHA_CLOSED_LOOP_CLAUSE",
    "SKY_CLOUD_SEA_ELEMENTS", "MUCHA_LOOP_ELEMENTS",
    "SKY_CLOUD_SEA_RULE_KEYS", "MUCHA_LOOP_RULE_KEYS",
    "compile_reference_sheet_header", "REFERENCE_SHEET_HEADER",
    "REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE", "MOB_DESATURATION_NOTE",
    "REFERENCE_SHEET_RULE_KEYS", "IDENTITY_MARKER_FLOOR_DEFAULT",
    "REPAIR_CONTRACT_FIELDS", "REPAIR_3LINE_HINT",
    "diagnose_frame_drift", "FRAME_DRIFT_ACTIONS",
    "END_FRAME_CONDITIONS", "END_FRAME_CHECKLIST_HINT",
    "CAMERA_FACING_GAZE_RULE_KEYS", "LIGHT_BLEED_RULE_KEYS",
    "HANDOFF_OBSTACLE_RULE_KEYS", "MULTISHOT_MIN_DURATION_S",
    "MULTISHOT_RULE_KEYS", "FIRST_FRAME_MODE_CONFLICT_RULE",
    "SHOT_SCALE_MARKER_CAPS",
    "MODEL_MODE_SEEDANCE_MULTI_DNA", "MODEL_MODE_FLOW_I2V_CHAIN",
    "NO_MUSIC_EXCLUSIONS",
    "CALL_BUDGET_NORMAL", "CALL_BUDGET_REPAIR", "UNEXECUTED_REASONS",
    "FREEZE_PATTERNS", "CHECK_NAMES", "RULES", "DEFAULT_REQUIRED_ANCHORS",
    "DEFAULT_CONTACT_WORDS", "LIP_SYNC_CHECKLIST",
    "CAMERA_MOVE_PATTERNS", "I2V_MODES", "STATIC_APPEARANCE_PATTERNS",
    "MOTION_CAMERA_PATTERNS",
    "VFX_PURPOSE_PATTERNS", "VFX_PURPOSE_FIELDS", "HANGUL_PROMPT_RE",
    "DIRECTING_GATE_CHECKS",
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
                "start_frame_anchors", "seam_continuity", "lip_sync_review",
                "stacked_camera_moves", "unattributed_quote_dialogue",
                "i2v_still_redescription", "excessive_vfx_in_midfight",
                "missing_aftermath_or_payoff", "missing_reaction_anchor",
                "entity_lock_missing", "action_speed_too_slow",
                "vfx_unbound_surface", "global_fast_forward_excessive",
                "speed_jump_cliff", "prop_deform_without_contact",
                "negative_vfx_trigger",
                # --- #0.7 mid-transition A->B->C keyframe split + 6-face
                #     turnaround separation (opt-in, declaration or option) ---
                "mid_transition_keyframe_split", "frame_chaining_drift_risk",
                "turnaround_in_video_prompt",
                # --- directing hard gates (opt-in per card / sequence gate) ---
                "missing_shot_purpose", "static_talking_head_loop",
                "vfx_purpose_gate", "hangul_in_visual_prompt",
                "character_name_label_risk", "uniform_viseme_timing",
                # --- Gate 5 strict pre-generation declaration contract ---
                "pregen_declaration",
                # --- 2026-12-29 opt-in card blocks: motion {start,action,end},
                #     take review ledger {verdict,note}, voice_lang/sub_lang ---
                "motion_breakdown", "take_review", "language_declaration",
                # --- 2026-12-29 opt-in warnings (3편 실전 메모, [가설/힌트]):
                #     mid-action stitch frame stability + previz fluid proxy ---
                "stitch_frame_stability", "previz_proxies",
                # --- 2026-12-31 opt-in visual style / composition reference
                #     rules: sky/cloud/sea 3 principles + Mucha closed-loop gaze ---
                "sky_cloud_sea_gradient", "mucha_closed_loop_gaze",
                # --- 2026-12-31 opt-in reference leak / identity / repair rules
                #     (#39 うきよ reference-sheet leak guard + identity marker
                #     floor; #28 PENGUINJA 3-line repair contract) ---
                "reference_sheet_leak_guard", "identity_marker_floor",
                "repair_3line_contract",
                # --- 2026-12-31 opt-in @DeepDive_KR 9원칙 5 rules + the
                #     cross-rule conflict resolution layer ---
                "end_frame_guard", "camera_facing_gaze_guard",
                "single_color_light_bleed_guard",
                "handoff_and_obstacle_side_guard",
                "multishot_min_duration_and_carryover",
                "rule_conflict_resolution",
                # --- 2026-12-31 opt-in kolbo failure-catalog rules (MIT
                #     Zoharvan12/kolbo-skills) — every skip carries an
                #     explicit unexecuted_reason in out["unexecuted"] ---
                "no_prior_take_frame_ref",
                "camera_axis_side_and_geography",
                "realtime_no_slowmo_and_jump_beats",
                "negative_two_cast_tag_guard",
                "no_music_extended_guard",
                "unnamed_standin_guard",
                "call_budget_and_start_state_guard")
CHECK_NAMES = _CHECK_NAMES
DIRECTING_GATE_CHECKS = (
    "missing_shot_purpose", "repeated_front_bust_angle",
    "static_talking_head_loop", "vfx_purpose_gate",
    "hangul_in_visual_prompt", "character_name_label_risk",
    "uniform_viseme_timing",
)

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
    "clip_stacked_camera_moves": (
        "stacked_camera_moves", "warning",
        "one clip, one camera move: drop the static wording or the move, "
        "or keep a single move (dolly zoom = push_in + zoom and pan + track "
        "are allowed compounds)",
    ),
    "clip_unattributed_quote_dialogue": (
        "unattributed_quote_dialogue", "warning",
        "attribute every quoted line to a speaker right next to it "
        "(@name: \"…\" / Kai says \"…\" / 한치가 \"…\" 라고 말한다) or set "
        "speaker on the card — unattributed quotes turn into invented "
        "on-screen subtitles",
    ),
    "clip_i2v_still_redescription": (
        "i2v_still_redescription", "warning",
        "i2v: the start frame already carries appearance/wardrobe/setting — "
        "drop the still description and write only motion + camera (e.g. "
        "'she turns toward the camera, coat trailing; slow push-in')",
    ),
    "clip_excessive_vfx_in_midfight": (
        "excessive_vfx_in_midfight", "warning",
        "move the VFX to a state-transition beat (arrival / first test / power "
        "reveal / reversal / ending ignition) and keep the mid-fight clip "
        "grounded in physics: dust, sparks, sleeves, leaves, blade scars",
    ),
    "clip_missing_aftermath_or_payoff": (
        "missing_aftermath_or_payoff", "warning",
        "pay the hit off: recoil / stagger duration, embedded mark, debris, "
        "crouch then rise on the environment or the struck body — unless the "
        "beat is an ending hook cut without decay (ending_hook: true)",
    ),
    "clip_missing_reaction_anchor": (
        "missing_reaction_anchor", "warning",
        "add a face or eye close-up (reaction cut) on the transition so the "
        "audience reads the judgement before the effect — gentle advisory, "
        "override for a deliberate off-face reveal",
    ),
    "clip_entity_lock_missing": (
        "entity_lock_missing", "warning",
        "#0 WORLD_LOCK: lock the persistent entities N across cuts — give "
        "the card entity_lock / anchor_frame / prev_end_frame and chain from "
        "the previous shot's end frame (I2V chaining); standalone t2v redraws "
        "a new world per cut. Declare planned appearance/prop change via "
        "appearance_prop_flow (cumulative_damage | intentional_transform)",
    ),
    "clip_action_speed_too_slow": (
        "action_speed_too_slow", "warning",
        "#0.5 ACTION_SPEED_NATURAL: natural generative playback is 1.0–1.35× "
        "(default 1.25–1.30×) — below 1.0× reads like slow motion; set "
        "playback_speed_x to 1.25–1.30× or intentional_slowmo: true for a "
        "deliberate slow-motion beat; get punch from core trim, cut timing, "
        "hitstop/shake, whip transitions and diegetic audio transients",
    ),
    "clip_global_fast_forward_excessive": (
        "global_fast_forward_excessive", "warning",
        "#0.5 ACTION_SPEED_NATURAL: >1.35× is global fast-forward — uniform "
        "setpts speeds up rain, cloth, background and all characters "
        "together. Keep 1.0–1.35× (default 1.25–1.30×) and get speed from "
        "core trimming, tight cut timing, impact hitstop/shake, whip "
        "transitions and diegetic audio transients — or mark "
        "intentional_fast_forward: true / speed_ramp_effect: true",
    ),
    "clip_speed_jump_cliff": (
        "speed_jump_cliff", "warning",
        "#0.5 adjacent-cut speed continuity: keep consecutive cuts within "
        "0.25× (ease/ramp with speed_ramp_effect, or mark "
        "intentional_speed_contrast: true) — a sudden 1.5× → 2.43× cliff "
        "reads as a speed jump",
    ),
    "clip_prop_deform_without_contact": (
        "prop_deform_without_contact", "warning",
        "rigid-prop causality: a metal shutter, concrete wall, glass or door "
        "must not wobble/deform like cloth or react before physical contact — "
        "write the contact event first (slam/hit/strike/impact/collide or "
        "충돌/격돌/부딪/타격/맞아) and then a local dent/scar at that point",
    ),
    "clip_negative_vfx_trigger": (
        "negative_vfx_trigger", "warning",
        "positive-only material constraint: drop the negative effect wording "
        "and describe ONLY the grounded physical aftermath positively for the "
        "2nd-pass prompt (e.g. 'bare practical camera footage; faint dust, "
        "rain spray, and localized metallic dent only') — naming unwanted "
        "effects ('no burst') can trigger them",
    ),
    "clip_vfx_unbound_surface": (
        "vfx_unbound_surface", "warning",
        "#0 WORLD_LOCK · VFX_PHYSICAL_BINDING — No Wallpaper(3D 표면 부착) · "
        "No Stamp(접촉점→궤적→번짐): bind every residue to a real 3D surface "
        "(skin · blade · shutter · floor · sleeve) and write host + "
        "propagation (drip/seep/spread/arc/from impact/따라 번/흐르/묻어), "
        "or declare vfx_surface_binding / surface_anchor; never use "
        "mood-only bloody/gore wording without a cause",
    ),
    # ------------------------------------------------------------------
    # #0.7 TRANSITION_KEYFRAME_SPLIT (opt-in — declaration or option)
    # ------------------------------------------------------------------
    "mid_transition_keyframe_split": (
        "mid_transition_keyframe_split", "warning",
        "#0.7: one clip, one state transition — split 2+ transitions into "
        "separate IMAGE keyframes A (start) -> B (mid) -> C (end), each a "
        "1.5-2.5 s clip, generated in PARALLEL from the clean original master "
        "anchor stills (keyframe_source: 'master_anchor:...'), never by "
        "re-extracting the previous video's last frame. A long 5-10 s "
        "single-action take gets padded with model slow-motion, so the short "
        "1.5-2.5 s A->B->C split also wins on playback tempo",
    ),
    "frame_chaining_drift_risk": (
        "frame_chaining_drift_risk", "warning",
        "#0.7: never re-extract a previous video's last frame as the next "
        "transition keyframe (A, B, C chained from video end frames drift — "
        "face, lighting and sharpness degrade step by step). Generate A, B, C "
        "as clean still images in PARALLEL, each referenced to the original "
        "master anchor (anchor sheet + state), then drive the short clips "
        "from those stills",
    ),
    "turnaround_in_video_prompt": (
        "turnaround_in_video_prompt", "warning",
        "the six-face turnaround (top/bottom/left/right/front/back) is an "
        "IMAGE anchor generation rule only — keep it out of the video "
        "model's text prompt (prompt overload; a 2D pixel-probability video "
        "model forgets it as soon as the wrist or door moves). Put the 6-view "
        "turnaround on the character/prop anchor sheet (image model), then "
        "drive the video with that anchor still + motion/camera text only",
    ),
    # ------------------------------------------------------------------
    # DIRECTING HARD GATES (fail-closed errors) — Gates 2/3/4
    # ------------------------------------------------------------------
    "clip_missing_shot_purpose": (
        "missing_shot_purpose", "error",
        "every cut must declare why it exists (shot_purpose) and what the "
        "camera is doing and why (camera_intent) — no shot without a purpose",
    ),
    "clip_repeated_front_bust_angle": (
        "repeated_front_bust_angle", "error",
        "break the repeated shot with a different (angle, framing): 2+ "
        "consecutive static front-facing bust/medium-closeup/closeup cuts (or "
        "3+ identical angle+framing) reads as a stuck camera — change angle "
        "(30° rule) or shot size and give each cut its own shot_purpose",
    ),
    "clip_static_talking_head_loop": (
        "static_talking_head_loop", "error",
        "a talking/singing character cannot sit on a static motion_intent for "
        "consecutive cuts — add camera/body motion or declare the dramatic "
        "hold explicitly (intentional_hold: true + hold_reason)",
    ),
    "clip_unmotivated_vfx_blocked": (
        "vfx_purpose_gate", "error",
        "#0.1 VFX_PURPOSE_CONTRACT: a prompt with any VFX/effect token must "
        "declare the scenario contract — vfx_purpose (서사 목적: why now), "
        "vfx_source (물리적 발생원: what emits it) and vfx_target (affected "
        "subject/space). No floating effects without a scenario — otherwise "
        "remove the effect wording or set no_vfx: true and describe only "
        "grounded physics",
    ),
    "clip_vfx_token_contradicts_no_vfx": (
        "vfx_purpose_gate", "error",
        "no_vfx: true contradicts the prompt text — remove every VFX/effect "
        "token (flare/glow/spark/burst/particles/aura/bloom/magic/energy/"
        "beam/플레어/글로우/스파크/파티클/오라/발광/충격파/이펙트/마법/에너지) "
        "or drop no_vfx and fill vfx_purpose + vfx_source + vfx_target",
    ),
    "clip_raw_hangul_in_visual_prompt": (
        "hangul_in_visual_prompt", "error",
        "never put raw Korean lyric strings / Hangul (U+AC00–D7A3, "
        "U+1100–11FF, U+3130–318F) in the visual generation prompt — the "
        "video model renders floating gibberish text (e.g. '아에수 항각'). "
        "Convert lyrics to English mouth-shape viseme descriptions ONLY via "
        "hangul_visemes.build_viseme_prompt_hint(text, syllable_timings=...). "
        "If on-screen text is genuinely wanted, set allow_text_in_frame: true",
    ),
    "clip_character_name_label_risk": (
        "character_name_label_risk", "error",
        "character display names (e.g. 'Kang Doyun:' / 'Oh Miso:' / '(Oh "
        "Miso)') in a visual prompt get rendered as floating on-screen text "
        "labels — refer to the registered cast_id (cast_1..cast_N) and its "
        "appearance description only, never the name",
    ),
    "clip_uniform_viseme_timing": (
        "uniform_viseme_timing", "error",
        "evenly-divided (정박) viseme timing cannot follow real singing — "
        "pass syllable_timings [(syllable, start_s, end_s) in post-cut "
        "coordinates] to hangul_visemes.build_viseme_prompt_hint so held "
        "vowels keep their long span, fast pickups their short span and rest "
        "gaps say 'lips softly closed/resting'; or set "
        "allow_uniform_viseme: true for a deliberate even delivery",
    ),
    # ------------------------------------------------------------------
    # GATE 5 — STRICT PRE-GENERATION DECLARATION CONTRACT (fail-closed)
    # ------------------------------------------------------------------
    "clip_pregen_declaration_missing": (
        "pregen_declaration", "error",
        "declare every required pre-generation field before any paid call: "
        "shot_purpose, entity_lock, appearance_prop_flow, playback_speed_x, "
        "handle_overlap (each error names the field and its concrete fix)",
    ),
    "clip_pregen_declaration_vague": (
        "pregen_declaration", "error",
        "replace the placeholder/vague value with a concrete declaration — "
        "tbd / n/a / none / any / 없음 / 미정 / a bare boolean are rejected; "
        "each error names the field and shows an accepted example",
    ),
    "clip_pregen_declaration_invalid": (
        "pregen_declaration", "error",
        "write the field in its contract shape: entity_lock names a real "
        "anchor ref, appearance_prop_flow is cumulative_damage / "
        "intentional_transform / unchanged (+ what changes), playback_speed_x "
        "is a number in 1.0–1.35×, handle_overlap agrees with the cut's seed",
    ),
    # ------------------------------------------------------------------
    # 2026-12-29 — opt-in card blocks: motion {start,action,end},
    # take review ledger {verdict,note}, voice_lang / sub_lang
    # ------------------------------------------------------------------
    "clip_motion_shape_invalid": (
        "motion_breakdown", "error",
        "a motion block is {start, action, end} — three non-empty strings: "
        "start = frame-0 state carried from the seed, action = one core "
        "subject action, end = the mid-motion state the clip cuts on",
    ),
    "clip_motion_camera_action_mixed": (
        "motion_breakdown", "warning",
        "keep camera wording out of motion.action: write the single core "
        "subject action there and move the move (push-in / pan / tilt / zoom "
        "/ orbit / crane / track) to the card's camera / camera_intent — "
        "state subject motion and camera motion separately",
    ),
    "clip_motion_freeze_end": (
        "motion_breakdown", "error",
        "motion.end must describe the mid-motion state the clip cuts on "
        "(e.g. 'still turning, coat trailing' / '동작 도중에 끊어라') — a "
        "held end pose (뻗은 채 / holding the pose) freezes the last ~1 s",
    ),
    "clip_take_review_invalid_verdict": (
        "take_review", "error",
        "review.verdict must be one of the ledger enum values — KEEP | CHECK "
        "| revise (case-sensitive); an unknown verdict cannot be tallied in "
        "the take ledger",
    ),
    "clip_take_review_note_missing": (
        "take_review", "error",
        "a CHECK or revise take needs a concrete review.note saying what to "
        "look at / what to change before the next paid take",
    ),
    "clip_take_review_contradiction": (
        "take_review", "warning",
        "review.verdict KEEP contradicts the same trace_id's failing gate "
        "verdict (review_output.verdict review_failed / post_gen_check."
        "verdict fail) — re-check the take or change the verdict",
    ),
    "clip_language_field_invalid": (
        "language_declaration", "error",
        "voice_lang / sub_lang must be a non-empty string when present "
        "(e.g. 'ko', 'en', 'ja', or 'Korean'); use 'none' for no on-screen "
        "subtitles or for a silent cut",
    ),
    "clip_subtitle_text_risk": (
        "language_declaration", "error",
        "sub_lang asks for on-screen subtitles while allow_text_in_frame is "
        "not true — the video model renders in-frame text as floating "
        "gibberish (same family as raw_hangul_in_visual_prompt / "
        "character_name_label_risk). Set sub_lang: 'none' and add subtitles "
        "in post, or set allow_text_in_frame: true if on-screen text is "
        "genuinely wanted",
    ),
    # ------------------------------------------------------------------
    # 2026-12-29 — opt-in warnings from the 3rd film postmortem
    # (손오공 vs 메두사, 시댄스 실사풍 74초).  [가설/힌트] 실전 메모 기반 —
    # A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님.  Warning only.
    # ------------------------------------------------------------------
    "clip_stitch_frame_airborne": (
        "stitch_frame_stability", "warning",
        "발이 땅에 붙은 0.25초 앞 칸 등 안정된 진행 프레임으로 이동 권장 — "
        "mid-action seam (match-on-motion / mid_action_cut) stitched on an "
        "airborne / takeoff / jump_start / feet_off_ground frame: move the "
        "stitch to a stable in-progress frame (e.g. 0.25 s earlier, feet on "
        "the ground). [가설/힌트] 2026-12-29 3편 실전 메모 기반, A/B 대조군 "
        "없음·중간 업데이트 혼재 → 인과 확정 아님",
    ),
    "clip_previz_fluid_shape_proxy": (
        "previz_proxies", "warning",
        "단순 도형 프록시를 참조 영상에 넣으면 '실제 물보라'를 글로 써도 "
        "구슬/도형으로 렌더될 수 있음 — 유체·입자는 프리비즈에서 제거 권장 "
        "(a simple-shape proxy in the previz reference video can render as "
        "beads/shapes even when the prompt says 'real water splash'; remove "
        "fluids/particles from the previz). [가설/힌트] 2026-12-29 3편 실전 "
        "메모 기반, A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님",
    ),
    # ------------------------------------------------------------------
    # 2026-12-31 — opt-in visual style / composition reference rules
    # (영민 님 제공 레퍼런스: 하늘·구름·바다 3원칙 영상 + 무하 순환 시선 구도
    # 이미지).  Warning only, 'skipped' unless the card declares the rule.
    # [원문] 사용자 제공 레퍼런스(2026-12-31) 기반 — 생성기 강제 아님.
    # ------------------------------------------------------------------
    "clip_sky_cloud_sea_gradient_missing": (
        "sky_cloud_sea_gradient", "warning",
        "하늘·구름·바다 3원칙: prompt에 하늘 세로 그라데이션(채도 높음→낮음·"
        "명도 낮음→높음), 구름(선명한 외곽선·부드러운 내부·매끄러운 하늘 "
        "배경), 바다(청록 그라데이션 표면·가느다란 은빛 반짝임) 세 원칙을 "
        "넣거나 "
        "rewrite_hint(compile_sky_cloud_sea_clause())를 덧붙이세요 "
        "[원문] 사용자 제공 레퍼런스(2026-12-31)",
    ),
    "clip_sky_cloud_sea_gradient_conflict": (
        "sky_cloud_sea_gradient", "warning",
        "하늘·구름·바다 3원칙을 켠 카드에 '단색/평평한 하늘'·'구름 없는 "
        "하늘' 같은 상충 표현이 있음 — rewrite_hint(compile_sky_cloud_sea_"
        "clause()) 조항으로 교체하세요 [원문] 사용자 제공 레퍼런스"
        "(2026-12-31)",
    ),
    "clip_mucha_closed_loop_missing": (
        "mucha_closed_loop_gaze", "warning",
        "꽃·줄기·곡선으로 얼굴을 한 바퀴 감싸고 시선을 ①→②→③→④(얼굴)→"
        "⑤→① 폐루프로 돌리는 구도를 prompt·loop_steps에 선언하거나 "
        "rewrite_hint(compile_mucha_closed_loop_clause())를 덧붙이세요 "
        "[원문] 사용자 제공 레퍼런스(2026-12-31)",
    ),
    "clip_mucha_gaze_leak": (
        "mucha_closed_loop_gaze", "warning",
        "무하 순환 시선 구도를 켠 카드에 '화면 밖 응시' 같은 표현이 있음 — "
        "시선이 프레임 안 폐루프(①→②→③→④ 얼굴→⑤→①)를 돌게 고치세요 "
        "[원문] 사용자 제공 레퍼런스(2026-12-31)",
    ),
    # ------------------------------------------------------------------
    # 2026-12-31 — opt-in reference-sheet leak guard, identity marker floor,
    # 3-line repair contract (#39 うきよ · #28 PENGUINJA).  Warning only,
    # 'skipped' unless the card declares the opt-in fields.
    # [원문] 사용자 제공 레퍼런스 요약(2026-12-31) 기반 — 생성기 강제 아님.
    # ------------------------------------------------------------------
    "clip_reference_sheet_declaration_missing": (
        "reference_sheet_leak_guard", "warning",
        "첫 프레임이 설정화(reference sheet)이며 본편이 아님을 선언하고(바로 다음 "
        "프레임에서 shot 1로 하드 컷, 설정화·패널은 다시 보이지 않음), "
        "rewrite_hint(compile_reference_sheet_header())의 3문장 헤더를 "
        "프롬프트에 넣으세요 [원문] #39 うきよ (2026-12-31 레퍼런스 요약)",
    ),
    "clip_reference_sheet_panel_exclusion_missing": (
        "reference_sheet_leak_guard", "warning",
        "설정화의 흰 배경·패널 구분선·격자(panel grid)를 화면에 노출하지 "
        "말라는 배제 조항을 넣으세요 — rewrite_hint(REFERENCE_SHEET_PANEL_"
        "EXCLUSION_CLAUSE) [원문] #39 うきよ (2026-12-31 레퍼런스 요약)",
    ),
    "clip_identity_marker_floor_unmet": (
        "identity_marker_floor", "warning",
        "선언한 identity_markers 중 최소 min_visible_markers(기본 2)개가 모든 "
        "컷의 프롬프트에 보이게 하세요 — 빠진 식별점을 rewrite_hint로 "
        "덧붙이세요 [원문] #39 うきよ (2026-12-31 레퍼런스 요약)",
    ),
    "clip_rigid_part_deform": (
        "identity_marker_floor", "warning",
        "절대 변형 안 되는 rigid_parts(금속 장식·안경·뿔 등)를 bend/stretch/"
        "deform 같은 변형 동사와 같은 절에서 묶지 말고, 흔들림은 soft_parts"
        "(머리·리본·꼬리)로 분리해 서술하세요 [원문] #39 うきよ "
        "(2026-12-31 레퍼런스 요약)",
    ),
    "clip_repair_contract_incomplete": (
        "repair_3line_contract", "warning",
        "수정·재생성 요청은 3줄 포맷으로: keep(남길 것) / fix(고칠 것) / "
        "pass_criterion(합격 눈표) 세 줄을 모두 채우세요 — "
        "rewrite_hint(REPAIR_3LINE_HINT) [원문] #28 PENGUINJA "
        "(2026-12-31 레퍼런스 요약)",
    ),
    "clip_repair_pass_criterion_not_visible": (
        "repair_3line_contract", "warning",
        "pass_criterion(합격 눈표)은 '무엇이 보이면 성공인가'를 눈에 보이는 "
        "문장으로 쓰세요(예: 두 윤곽 사이에 배경 틈이 보일 것) — "
        "rewrite_hint(REPAIR_3LINE_HINT) [원문] #28 PENGUINJA "
        "(2026-12-31 레퍼런스 요약)",
    ),
    # ------------------------------------------------------------------
    # 2026-12-31 — opt-in @DeepDive_KR 9원칙 5 rules + cross-rule conflict
    # resolution layer.  Warning only, 'skipped' unless the card declares the
    # opt-in fields.  [원문] @DeepDive_KR (2026-12-31) 기반 — 생성기 강제 아님.
    # ------------------------------------------------------------------
    "clip_end_frame_checklist_missing": (
        "end_frame_guard", "warning",
        "끝 프레임(has_end_frame/end_frame)을 쓰려면 end_frame_spec에 4조건 "
        "— is_exact_end_moment · reachable_in_duration · "
        "result_state_not_pose · same_headcount_and_positions — 을 모두 "
        "선언하세요(기본은 끝 프레임 OFF, 앞 컷 마지막→다음 컷 시작 체이닝은 "
        "OK) [원문] @DeepDive_KR 9원칙 ① (2026-12-31)",
    ),
    "clip_end_frame_spec_incomplete": (
        "end_frame_guard", "warning",
        "end_frame_spec의 4조건 중 빠진 항목을 채우세요 — 동작이 끝나는 바로 그 "
        "순간인가·정한 시간 안에 갈 수 있는 거리인가·자세가 아니라 달라진 "
        "결과인가·시작 그림과 사람 수·자리가 같은가 "
        "[원문] @DeepDive_KR 9원칙 ① (2026-12-31)",
    ),
    "clip_camera_facing_gaze": (
        "camera_facing_gaze_guard", "warning",
        "가슴·얼굴·눈을 렌즈가 아니라 상대나 하는 일을 향하게 고치세요 — 얼굴이 "
        "꼭 필요하면 배우 대신 카메라를 상대 어깨 너머로 이동(의도된 4의 벽이면 "
        "allow_fourth_wall: true) [원문] @DeepDive_KR 9원칙 ④ (2026-12-31)",
    ),
    "clip_single_color_light_bleed": (
        "single_color_light_bleed_guard", "warning",
        "색 이름(붉은 조명·파란 빛·red lighting …)만 쓰지 말고 물건마다 원래 색을 "
        "명시(회색 콘크리트·때 묻은 흰 천장)하고 불빛 색은 전등 1m 이내로 "
        "제한(localized/within 1m/falloff)하세요 "
        "[원문] @DeepDive_KR 9원칙 ⑤ (2026-12-31)",
    ),
    "clip_handoff_recipient_hand_missing": (
        "handoff_and_obstacle_side_guard", "warning",
        "건네는 물건은 누가 어느 손으로 받는지 명시하세요(handoff_recipient_hand "
        "필드 또는 '오른손으로 받는다'/'takes it with her left hand') — 안 적으면 "
        "봉투가 가슴에 붙음 [원문] @DeepDive_KR 9원칙 ⑧ (2026-12-31)",
    ),
    "clip_obstacle_side_missing": (
        "handoff_and_obstacle_side_guard", "warning",
        "난간·기둥 같은 단단한 물건은 사람이 어느 쪽에 있는지 명시하세요(앞/뒤/"
        "안쪽/바깥쪽/왼쪽/오른쪽/behind/in front of, 또는 obstacle_side 필드) — "
        "관통 방지 [원문] @DeepDive_KR 9원칙 ⑨ (2026-12-31)",
    ),
    "clip_two_hand_roles_missing": (
        "handoff_and_obstacle_side_guard", "warning",
        "양손 동작은 양손 각각의 역할을 명시하세요(한 손=고정, 다른 손=동작 / "
        "left hand… right hand…) [원문] @DeepDive_KR 9원칙 ⑧ (2026-12-31)",
    ),
    "clip_multishot_cut_too_short": (
        "multishot_min_duration_and_carryover", "warning",
        "멀티샷 컷의 생성 길이(gen_duration_s/duration_s)는 컷당 1초 안팎으로 "
        "적으세요 — 0.35초 같은 짧은 컷은 비슷한 컷들이 합쳐짐. 짧게 자르는 건 "
        "편집(edit_duration_s)에서 [원문] @DeepDive_KR 9원칙 ② (2026-12-31)",
    ),
    "clip_carryover_state_missing": (
        "multishot_min_duration_and_carryover", "warning",
        "앞 컷에서 깨지고 다치고 젖고 바뀐 것(누적 상태)을 다음 컷마다 전부 다시 "
        "기재하세요 [원문] @DeepDive_KR 9원칙 ⑦ (2026-12-31)",
    ),
    "clip_conflict_first_frame_mode": (
        "rule_conflict_resolution", "warning",
        "프레임1은 하나뿐입니다 — previous_last_frame을 프레임1로 두고 설정화는 "
        "@ImageN 디자인 레퍼런스 슬롯으로 옮기거나(권장), 체이닝"
        "(start_frame_is_previous_last/frame_chain)을 끄세요 "
        "[규칙 충돌 해소] (2026-12-31)",
    ),
    # ------------------------------------------------------------------
    # 2026-12-31 — opt-in kolbo failure-catalog 7 checks.  Warning only,
    # opt-in; every skip carries an explicit unexecuted_reason.  [원문]
    # Zoharvan12/kolbo-skills (MIT License, Copyright (c) 2026 Kolbo.AI)
    # kolbo-creative-director/references/failure-catalog.md +
    # blocking-continuity.md (pushed 2026-12-29) 기반 — 생성기 강제 아님.
    # ------------------------------------------------------------------
    "clip_prior_take_frame_ref": (
        "no_prior_take_frame_ref", "warning",
        "Seedance 멀티-DNA 영화 컷은 캐릭터·장소 Visual DNA + 프롬프트 + "
        "@Audio만 넘기세요 — 콘티 스틸(storyboard still)이나 다른 테이크의 "
        "프레임을 참조로 넣지 마세요(frame_chain → 캐릭터/장소 DNA로 대체). "
        "사용자가 명시적으로 요청한 경우만 allow_prior_take_frame: true "
        "[원문] Zoharvan12/kolbo-skills failure-catalog §1.3 (MIT, 2026-12-29)",
    ),
    "clip_camera_axis_side_flip": (
        "camera_axis_side_and_geography", "warning",
        "인접 컷에서 camera.axis_side가 명시적 전환 없이 뒤집혔습니다 — 같은 "
        "geography_block을 말 그대로 반복해 같은 쪽에서 찍거나, 의도한 "
        "라인 크로스면 축 전환을 필드(axis_cross: true / transition)나 문장"
        "으로 명시하세요 [원문] Zoharvan12/kolbo-skills failure-catalog §4 "
        "+ blocking-continuity (MIT, 2026-12-29)",
    ),
    "clip_camera_axis_geography_missing": (
        "camera_axis_side_and_geography", "warning",
        "멀티샷 싱글 대화 / geography_block에는 누가 screen-left·screen-right"
        "에 서는지, 카메라가 어느 쪽에 머무는지(camera side), 주광(main "
        "light)이 어디인지가 모두 있어야 합니다 [원문] Zoharvan12/"
        "kolbo-skills failure-catalog §1.7 (MIT, 2026-12-29)",
    ),
    "clip_jump_beat_incomplete": (
        "realtime_no_slowmo_and_jump_beats", "warning",
        "점프 비트가 공중 높이/정점만 적고 준비 동작을 빠뜨렸습니다 — "
        "crouch(웅크림) → push off(발로 박차) → about one second in the air "
        "→ bent-knee landing(무릎 굽힌 착지)을 모두 적으세요(없으면 점프가 "
        "둥둥 뜸) [원문] Zoharvan12/kolbo-skills failure-catalog §4 (MIT)",
    ),
    "clip_realtime_policy_unstated": (
        "realtime_no_slowmo_and_jump_beats", "warning",
        "slow_motion: false(또는 real-time 정책)를 선언했는데 프롬프트에 "
        "\"Real time, no slow motion\"이 없습니다 — 슬로모션이 그 비트의 "
        "의도가 아니라면 그 문장을 넣으세요 [원문] Zoharvan12/kolbo-skills "
        "failure-catalog §1 Read and decide (MIT, 2026-12-29)",
    ),
    "clip_negative_two_cast_tag": (
        "negative_two_cast_tag_guard", "warning",
        "한 문장에 부정(no/never/don't/without/금지/말고)과 @Name 캐스트 태그 "
        "2개 이상이 같이 있으면 금지한 바로 그 장면이 나올 수 있습니다 — "
        "\"no @A and @B\" 대신 '실제로 있는 것'을 긍정문으로 다시 쓰세요 "
        "[원문] Zoharvan12/kolbo-skills failure-catalog §1 Read and decide (MIT)",
    ),
    "clip_no_music_underspecified": (
        "no_music_extended_guard", "warning",
        "\"no music\"만으로는 라이저·스팅어·드론·베이스 히트를 막지 못합니다 "
        "— \"no music, no riser, no stinger, no drone, no bass hit\"를 "
        "함께 쓰세요 [원문] Zoharvan12/kolbo-skills failure-catalog §1.10 (MIT)",
    ),
    "clip_unnamed_standin": (
        "unnamed_standin_guard", "warning",
        "이름·태그 없는 대역('a third man'·'another woman'·'a stranger'·"
        "'another guy'·'someone else')은 DNA 얼굴을 빌려 뭉개집니다 — "
        "캐스트 태그(@Name)로 고정하거나 장면에서 빼세요 "
        "[원문] Zoharvan12/kolbo-skills failure-catalog §1.9 (MIT)",
    ),
    "clip_call_budget_exceeded": (
        "call_budget_and_start_state_guard", "warning",
        "대사·소품·접촉이 있는 컷은 한 콜에 7컷/20초 안팎(repair는 5컷/14초 "
        "안팎)으로 묶으세요 — 10컷·20~28초를 한 번에 뽑으면 컷이 합쳐지고 "
        "동작이 빠지며 연기가 급해집니다. edit_duration_s가 아니라 "
        "gen_duration_s로 세고, 빠른 컷은 편집에서 자르세요 "
        "[원문] Zoharvan12/kolbo-skills failure-catalog §1.5 (MIT)",
    ),
    "clip_start_state_missing": (
        "call_budget_and_start_state_guard", "warning",
        "한 장면의 두 번째 콜(call_index >= 2)부터는 [START STATE](또는 "
        "start_state)로 인물 위치·의상·소품 자리·부상·쓰러진 사람을 "
        "적어야 합니다 — AI는 앞 콜을 기억하지 못합니다 "
        "[원문] Zoharvan12/kolbo-skills failure-catalog §1.6 (MIT, 2026-12-29)",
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

I2V_MODES = frozenset(("i2v", "img2v", "img2vid", "img2video", "image_to_video",
                       "image-to-video", "i2v_mode"))

# (id, family, direction, lang, regex, display) — camera wording rules
# (rule 7 stacked_camera_moves).  family: static | push_in | pull_out | pan |
# tilt | zoom | orbit | crane | track.
CAMERA_MOVE_PATTERNS: tuple[tuple[str, str, str | None, str, str, str], ...] = (
    # --- static (contradicts any move) ---
    ("en_static", "static", None, "en", r"\bstatic\b", "static"),
    ("en_locked", "static", None, "en",
     r"\blocked[\s-]*(?:off|camera|shot|frame)\b", "locked-off"),
    ("en_fixed_camera", "static", None, "en",
     r"\bfixed\s+camera\b|\bcamera\s+(?:is\s+|stays?\s+|remains?\s+)?"
     r"(?:fixed|locked|static|still|motionless)\b", "fixed camera"),
    ("en_no_camera_move", "static", None, "en",
     r"\b(?:no|without)\s+camera\s+(?:movement|motion|move)\b",
     "no camera movement"),
    ("en_tripod", "static", None, "en", r"\btripod\s+shot\b", "tripod shot"),
    ("ko_static", "static", None, "ko",
     r"고정\s*(?:카메라|샷|화면|구도|촬영)|카메라\s*고정|"
     r"정지\s*(?:화면|카메라|샷|구도)|"
     r"카메라는?\s*(?:고정|정지|움직이지\s*않)", "고정 카메라"),
    # --- push in ---
    ("en_push_in", "push_in", "in", "en",
     r"\bpush(?:es|ing)?[\s-]*in(?:to)?\b", "push-in"),
    ("en_dolly_in", "push_in", "in", "en",
     r"\bdolly(?:s|ing)?[\s-]*(?:in|inward|forward)\b", "dolly in"),
    ("en_slow_push", "push_in", "in", "en", r"\bslow\s+push\b",
     "slow push"),
    ("ko_push_in", "push_in", "in", "ko",
     r"푸시\s*인|돌리\s*인|카메라가?\s*(?:천천히\s*)?다가", "푸시 인"),
    # --- pull out ---
    ("en_pull_out", "pull_out", "out", "en",
     r"\bpull(?:s|ing)?[\s-]*(?:out|back|away)\b|\bpull[\s-]*away\b",
     "pull-out"),
    ("en_dolly_out", "pull_out", "out", "en",
     r"\bdolly(?:s|ing)?[\s-]*(?:out|outward|back)\b", "dolly out"),
    ("ko_pull_out", "pull_out", "out", "ko",
     r"풀\s*아웃|돌리\s*아웃|카메라가?\s*(?:뒤로|물러)", "풀 아웃"),
    # --- pan ---
    ("en_pan_left", "pan", "left", "en",
     r"\bpan(?:s|ning)?\s+(?:to\s+the\s+)?left\b", "pan left"),
    ("en_pan_right", "pan", "right", "en",
     r"\bpan(?:s|ning)?\s+(?:to\s+the\s+)?right\b", "pan right"),
    ("en_pan", "pan", None, "en", r"\bpan(?:s|ning|ned)?\b", "pan"),
    ("ko_pan", "pan", None, "ko", r"좌우\s*팬|팬\s*(?:좌|우)", "팬"),
    # --- tilt ---
    ("en_tilt_up", "tilt", "up", "en", r"\btilt(?:s|ing)?\s+up\b",
     "tilt up"),
    ("en_tilt_down", "tilt", "down", "en",
     r"\btilt(?:s|ing)?\s+down\b", "tilt down"),
    ("en_tilt", "tilt", None, "en", r"\btilt(?:s|ing|ed)?\b", "tilt"),
    ("ko_tilt", "tilt", None, "ko", r"틸트", "틸트"),
    # --- zoom ---
    ("en_zoom_in", "zoom", "in", "en",
     r"\bzoom(?:s|ing)?\s+in\b", "zoom in"),
    ("en_zoom_out", "zoom", "out", "en",
     r"\bzoom(?:s|ing)?\s+out\b", "zoom out"),
    ("en_zoom", "zoom", None, "en", r"\bzoom(?:s|ing|ed)?\b", "zoom"),
    ("ko_zoom", "zoom", None, "ko", r"줌\s*(?:인|아웃)", "줌"),
    # --- orbit ---
    ("en_orbit", "orbit", None, "en", r"\borbit(?:s|ing|ed)?\b", "orbit"),
    ("en_arc_around", "orbit", None, "en",
     r"\barc(?:s|ing)?\s+(?:around|round)\b|"
     r"\b(?:sweep|circle|circles|circling)\s+around\b", "arc around"),
    ("ko_orbit", "orbit", None, "ko",
     r"오빗|궤도\s*회전|(?:대상|인물)\s*주위를?\s*(?:돌|회전)", "오빗"),
    # --- crane / jib ---
    ("en_crane", "crane", None, "en",
     r"\bcrane(?:s|d|ing)?\b|\bjib\b|\bboom\s+(?:up|down|shot)\b",
     "crane"),
    # --- track / truck ---
    ("en_track", "track", None, "en",
     r"\btrack(?:s|ing)?\s+(?:shot|with|alongside|beside|behind|ahead)\b|"
     r"\bfollow(?:s|ing)?\s+shot\b", "tracking shot"),
    ("ko_track", "track", None, "ko", r"트래킹\s*샷", "트래킹 샷"),
)

# Families that are one legitimate compound move (not a conflict).
_CAMERA_ALLOWED_COMPOUNDS = (
    frozenset(("push_in", "zoom")),   # dolly zoom (zolly / vertigo effect)
    frozenset(("pan", "track")),      # trucking pan
)
_CAMERA_OPPOSITE_PAIRS = (("in", "out"), ("left", "right"), ("up", "down"))

_CAMERA_TEXT_KEYS = ("camera", "camera_move", "camera_motion", "camera_state")

# Quoted-dialogue wording (rule 8 unattributed_quote_dialogue).
_QUOTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("double", re.compile(r'"([^"\n]{1,200})"')),
    ("curly", re.compile(r"“([^”\n]{1,200})”")),
    ("corner", re.compile(r"「([^」\n]{1,200})」")),
    ("white_corner", re.compile(r"『([^』\n]{1,200})』")),
    ("single_curly", re.compile(r"‘([^’\n]{1,200})’")),
    ("single", re.compile(r"(?<![A-Za-z0-9])'([^'\n]{2,200})'(?![A-Za-z0-9])")),
)
_SPEAKER_HANDLE_RE = re.compile(r"@[\w\uac00-\ud7a3][\w\uac00-\ud7a3.\-]*")
_NON_DIALOGUE_CUE_RE = re.compile(
    r"\b(?:reads?|sign|label(?:s|led|ed)?|titled?|written|inscription|"
    r"placard|banner|tattoo|title\s+card|word)\b[^.\n]{0,24}$",
    re.IGNORECASE)
_KR_VERBS = (
    r"(?:말한다|말했다|외친다|외쳤다|속삭인다|속삭였다|중얼거린다|"
    r"중얼거렸다|소리친다|소리쳤다|물었다|답했다|묻는다|"
    r"말하듯|장난스레)"
)
_KR_SPEECH_VERB_RE = re.compile(
    r"(?:라고|하고)\s*([가-힣]{1,5})(?:이|가|는|은|도)?\s*" + _KR_VERBS
    + r"|([가-힣]{2,5})(?:이|가|는|은)?\s*" + _KR_VERBS)
_KR_SPEECH_AFTER_RE = re.compile(r"^(?:라고|하고)\s*(?:[가-힣]{1,5}(?:이|가|는|은|도)?\s*)?" + _KR_VERBS)
_KR_SUBJECT_BEFORE_RE = re.compile(r"([가-힣]{1,3}\s?[가-힣]{1,2})(?:이|가|는|은)\s*$")
_KR_PRONOUNS = frozenset(("그", "그녀", "그가", "그녀가", "그는", "그녀는",
                          "나", "내가", "너", "네가", "우리", "그들"))
_KR_NON_NAMES = frozenset(("라고", "하고"))
_QUOTE_CLOSERS = " \"'”」』‘\t\n"
_NAME_TOKEN_RE = re.compile(r"\b([A-Z][a-z]{1,})\b")
_NAME_COLON_RE = re.compile(r"\b([A-Z][A-Za-z][\w-]{1,20})\s*[:：]\s*$")
_NAME_STOPWORDS = frozenset((
    "The", "A", "An", "He", "She", "They", "It", "His", "Her", "Their",
    "Its", "Camera", "Close", "Cut", "Shot", "Then", "Suddenly", "Both",
    "But", "And", "As", "In", "On", "At", "With", "From", "When", "While",
    "After", "Before", "Now", "Slowly", "Wide", "Medium", "Extreme", "Finally",
    "Meanwhile", "Up", "Down", "Out", "Over", "Into", "Behind", "Beside",
    "Across", "Through", "Against", "We", "You", "This", "That", "These",
    "Those", "There", "Here", "All", "One", "Two", "No", "Yes", "Static",
    "Hard", "Soft", "Quick", "Quickly", "Then", "Next", "Later", "Inside",
    "Outside", "Above", "Below", "Under", "Between", "Before", "Or", "So",
    "If", "Do", "Not", "Don't", "Stop", "Run", "Go", "Wait", "Hey", "Oh",
))
_SPEAKER_CARD_KEYS = ("speaker", "dialogue_speaker", "speakers", "cast",
                      "cast_names", "characters")

# i2v still re-description (rule 9 i2v_still_redescription).
STATIC_APPEARANCE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p, re.IGNORECASE) for p in (
    # appearance / wardrobe
    r"\b(?:hair|hairstyle|braid|ponytail|bangs|beard|scar|tattoo|freckles|makeup|lipstick)\b",
    r"\b(?:eyes|eyebrows|eyelashes|complexion|skin|face)\b",
    r"\b(?:wears?|wearing|dressed|outfit|costume|coat|jacket|cloak|armou?r|robe|dress|hanbok|hoodie|shirt|blouse|pants|trousers|skirt|boots|shoes|gloves|scarf|hat|helmet|cape|sash|belt|uniform|kimono|suit|jewelry|earrings|necklace)\b",
    # setting
    r"\b(?:background|setting|scenery|backdrop|room|alley|street|forest|mountain|sky|clouds|sunset|city|village|buildings?|tower|castle|walls?|floor|ground|trees|grass|snow|rain|sea|ocean|river|desk|table|window|door|interior|exterior|bricks?|concrete|neon\s+signs?)\b",
    # korean
    r"머리카락|머리|눈동자|화장|복장|의상|외투|코트|갑옷|한복|드레스|셔츠|바지|치마|부츠|장화|장갑|스카프|모자|망토|배경|골목|거리|숲|하늘|구름|도시|마을|건물|벽|바닥|나무|풀|바다|강|창문",
))
MOTION_CAMERA_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:move|moves|moving|movement|turn|turns|turning|step|steps|stepping|walk|walks|walking|run|runs|running|lunge|lunges|swing|swings|swinging|slash|slashes|thrust|thrusts|reach|reaches|lift|lifts|raise|raises|breathe|breathes|breathing|blink|blinks|draw|draws|spin|spins|spinning|jerk|jerks|drift|drifts|sway|sways|trail|trails|trailing|flap|flaps|flutter|flutters|whirl|whirls|dodge|dodges|strike|strikes|dash|dashes|leap|leaps|falls|recoil|recoils|shake|shakes|camera|push|pushes|pan|pans|tilt|zooms?|orbit|orbits|dolly|tracks?|nod|nods|pull|pulls|charge|charges|grip|grips)\b",
    r"움직|돌아|돌아선|걷|걸어|뛰|달려|휘두|넘어|돌진|회전|스윙|휘저|밀고|당기|기울|흔들|카메라|줌|팬|들어올|내려|잡아|던지|막아|베어|찌르|숨을|호흡|깜빡",
))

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


def _camera_texts(card: dict, text_keys) -> list[tuple[str, str]]:
    out = list(_collect_prompt_text(card, text_keys))
    for key in _CAMERA_TEXT_KEYS:
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            out.append((key, val))
        elif isinstance(val, (list, tuple)):
            parts = [str(it).strip() for it in val
                     if isinstance(it, str) and it.strip()]
            if parts:
                out.append((key, "\n".join(parts)))
    return out


def _check_stacked_camera_moves(card: dict, text_keys, opts: dict):
    texts = _camera_texts(card, text_keys)
    if not texts:
        return None  # skipped: no prompt text / camera wording on the card
    hits: dict[str, dict] = {}
    for _pid, family, direction, lang, regex, display in CAMERA_MOVE_PATTERNS:
        flags = re.IGNORECASE if lang == "en" else 0
        try:
            rx = re.compile(regex, flags)
        except re.error:
            continue
        for key, text in texts:
            m = rx.search(text)
            if not m:
                continue
            fam = hits.setdefault(family, {"terms": [], "directions": [],
                                           "sources": []})
            if display not in fam["terms"]:
                fam["terms"].append(display)
            if direction and direction not in fam["directions"]:
                fam["directions"].append(direction)
            if key not in fam["sources"]:
                fam["sources"].append(key)
    families = set(hits)
    if not families:
        return []
    conflicts: list[str] = []
    moving = families - {"static"}
    if "static" in families and moving:
        conflicts.append(
            "static alongside " + ", ".join(sorted(moving))
            + " (the camera cannot stay static and "
            + "/".join(sorted(moving)) + " in one clip)")
    if len(moving) >= 2 and moving not in _CAMERA_ALLOWED_COMPOUNDS:
        conflicts.append(
            "stacked camera moves: " + " + ".join(sorted(moving))
            + f" ({len(moving)} move families on one clip)")
    for family in sorted(moving):
        dirs = set(hits[family]["directions"])
        for a, b in _CAMERA_OPPOSITE_PAIRS:
            if a in dirs and b in dirs:
                conflicts.append(
                    f"opposite moves: {family} {a} vs {family} {b}")
    if not conflicts:
        return []
    terms = {family: hits[family]["terms"] for family in sorted(hits)}
    return [{
        "rule": "clip_stacked_camera_moves",
        "detail": "; ".join(conflicts),
        "conflicts": conflicts,
        "families": sorted(families),
        "terms": terms,
    }]


def _speaker_declared(card: dict) -> bool:
    for key in _SPEAKER_CARD_KEYS:
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, (list, tuple, set, dict)) and val:
            return True
    return False


def _attribution_window(text: str, start: int, end: int, radius: int = 60,
                        stop: str = "\n") -> str:
    """Text around a quote up to the nearest line / sentence terminator,
    with the quoted content itself cut out (so 'Run!' is not a name)."""
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    for sep in (stop, ".", "。", "!", "?"):
        cut = text.rfind(sep, lo, start)
        if cut != -1:
            lo = max(lo, cut + 1)
        nxt = text.find(sep, end, hi)
        if nxt != -1:
            hi = min(hi, nxt + 1)
    return text[lo:start] + " " + text[end:hi]


def _quote_is_attributed(outside: str, before: str, after: str) -> bool:
    if _SPEAKER_HANDLE_RE.search(outside):
        return True
    for m in _KR_SPEECH_VERB_RE.finditer(outside):
        name = (m.group(1) or m.group(2) or "").strip()
        if name and name not in _KR_NON_NAMES and name not in _KR_PRONOUNS:
            return True
    bare_before = before.rstrip(_QUOTE_CLOSERS)
    bare_after = after.lstrip(_QUOTE_CLOSERS)
    if _NAME_COLON_RE.search(bare_before):
        return True
    # 한치가 "…"라고 말한다 — subject name before the quote, verb after it
    subj = _KR_SUBJECT_BEFORE_RE.search(bare_before)
    if subj and subj.group(1).replace(" ", "") not in _KR_PRONOUNS \
            and _KR_SPEECH_AFTER_RE.match(bare_after):
        return True
    for m in _NAME_TOKEN_RE.finditer(outside):
        if m.group(1) not in _NAME_STOPWORDS:
            return True
    return False


def _check_unattributed_quote_dialogue(card: dict, text_keys, opts: dict):
    texts = _collect_prompt_text(card, text_keys)
    if not texts:
        return None  # skipped: no prompt text on the card
    if _speaker_declared(card):
        return []  # speaker/cast on the card attributes every quote
    unattributed: list[dict] = []
    total = 0
    for key, text in texts:
        seen: set[tuple[int, int]] = set()
        for _kind, rx in _QUOTE_PATTERNS:
            for m in rx.finditer(text):
                start, end = m.span(1)
                if (start, end) in seen:
                    continue
                quote = m.group(1).strip()
                if not re.search(r"[^\W\d_]", quote):
                    continue  # no letters in the quotes (numbers / symbols)
                before = text[max(0, start - 40):start]
                if _NON_DIALOGUE_CUE_RE.search(before):
                    continue  # a sign / label / title, not spoken dialogue
                seen.add((start, end))
                total += 1
                outside = _attribution_window(text, start, end)
                if _quote_is_attributed(outside, before, text[end:end + 40]):
                    continue
                if len(unattributed) < 8:
                    unattributed.append({
                        "text": quote[:120], "source": key,
                        "position": m.start(1),
                    })
    if not unattributed:
        return []
    snippet = unattributed[0]["text"]
    return [{
        "rule": "clip_unattributed_quote_dialogue",
        "detail": (f"{total} quoted line(s) without a speaker name / @name "
                   f"nearby (e.g. \"{snippet}\") — generators invent "
                   "on-screen subtitles from unattributed quotes"),
        "quotes": unattributed,
        "quote_count": total,
    }]


def _card_mode(card: dict, opts: dict) -> str | None:
    for source in (opts, card):
        for key in ("mode", "gen_mode", "generation_mode"):
            val = source.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
        if _truthy(source.get("i2v")):
            return "i2v"
    return None


def _check_i2v_still_redescription(card: dict, text_keys, opts: dict):
    mode = _card_mode(card, opts)
    if mode not in I2V_MODES:
        return None  # skipped: not an image-to-video card
    texts = _collect_prompt_text(card, text_keys)
    if not texts:
        return None
    text = "\n".join(t for _k, t in texts)
    static_hits = sum(len(rx.findall(text)) for rx in STATIC_APPEARANCE_PATTERNS)
    motion_hits = sum(len(rx.findall(text)) for rx in MOTION_CAMERA_PATTERNS)
    try:
        min_static = int(opts.get("i2v_min_static_terms", 3))
    except (TypeError, ValueError):
        min_static = 3
    try:
        ratio = float(opts.get("i2v_static_motion_ratio", 2.0))
    except (TypeError, ValueError):
        ratio = 2.0
    if not (static_hits >= min_static and static_hits >= ratio * motion_hits):
        return []
    return [{
        "rule": "clip_i2v_still_redescription",
        "detail": (f"i2v prompt re-describes the start frame: {static_hits} "
                   f"static appearance/wardrobe/setting terms vs "
                   f"{motion_hits} motion/camera terms — the i2v start "
                   "image already carries the look; describe only motion "
                   "and camera"),
        "static_terms": static_hits,
        "motion_terms": motion_hits,
    }]


# ---------------------------------------------------------------------
# Ref 1+2 alignment — VFX gauge / aftermath payoff / reaction anchor
# ---------------------------------------------------------------------
# Measured against the two 2026-12-24 reference studies (work/ref-vfx-*
# study): VFX concentrated at 5 state-transition beats, mid-fight block 47 s
# carries only physical dust/leaves/sleeves; every peak pays off by recoil /
# embedded mark / debris; every phase transition lands on a face or eye CU.

_VFX_TEXT_KEYS = ("vfx", "effects", "effect", "visual_effects", "fx")
_BEAT_KEYS = ("beat", "beat_type", "beat_role", "phase", "clip_role",
              "combat_phase", "beat_stage", "stage", "shot_role")

_VFX_STRONG_TERMS = (
    "magic", "magical", "spell", "magic circle", "rune", "sigil",
    "lightning", "thunderbolt", "lightning bolt", "electric arc",
    "electricity", "beam", "laser", "plasma", "energy blast",
    "energy beam", "energy wave", "shockwave", "aura", "fireball",
    "fire blast", "flame burst", "holy light", "portal", "telekinesis",
    "summon", "barrier", "energy shield", "radiant burst",
    "뇌전", "번개", "전격", "마법", "주술", "법진", "광선", "빛줄기",
    "오라", "충격파", "화염구", "화염탄", "불덩이", "결계", "소환", "마력",
)
_VFX_WEAK_TERMS = (
    "glow", "glowing", "glows", "radiant", "radiance", "sparkle",
    "sparkles", "shimmer", "luminous", "energy", "light burst",
    "flash of light", "발광", "섬광", "번쩍", "빛무리",
)
_MIDFIGHT_WORDS = (
    "midfight", "mid-fight", "mid_fight", "fight", "combat", "exchange",
    "clash", "grapple", "duel", "brawl", "melee", "격투", "전투", "교전",
    "난전", "근접전",
)
_COMBAT_ACTION_TERMS = (
    "slash", "slashes", "strike", "strikes", "hit", "hits", "swing",
    "swings", "thrust", "thrusts", "parry", "block", "blocks", "lunge",
    "lunges", "punch", "punches", "kick", "kicks", "clash", "clashes",
    "grapple", "grapples", "dodge", "dodges", "blade", "sword", "blow",
    "검", "칼", "베기", "찌르기", "막기", "타격", "교전", "격투",
)
_TRANSITION_BEAT_WORDS = (
    "state_transition", "state-transition", "state transition", "transition",
    "phase_change", "phase change", "phase shift", "power_up", "power-up",
    "powerup", "reveal", "awakening", "escalation", "reversal", "climax",
    "arrival", "first_test", "ending_hook", "ending_hook", "ending cut",
    "ending", "hook", "turn the tide", "각성", "역전", "등장", "전환",
    "점화", "엔딩", "훅",
)
_GROUNDED_PHYSICS_TERMS = (
    "dust", "spark", "sparks", "embers", "ember", "sleeve", "sleeves",
    "leaves", "leaf", "debris", "cloth", "smoke", "sweat", "dirt",
    "soil", "blade scar", "scars", "scar", "scratch", "footprint",
    "footprints", "gravel", "pebble", "ash", "rain", "mist", "먼지",
    "흙먼지", "낙엽", "소매", "불티", "불똥", "파편", "검흔", "자국",
    "연기", "잔해", "땀", "흙", "자갈", "빗줄기",
)
_IMPACT_TERMS = (
    "impact", "climax", "finisher", "heavy hit", "explosion", "blast",
    "eruption", "crash", "smash", "decisive blow", "decisive hit",
    "big hit", "결정타", "임팩트", "폭발", "일격", "필살", "충돌",
)
_AFTERMATH_TERMS = (
    "recoil", "staggers", "stagger", "staggers back", "stumbles",
    "stumble", "snaps back", "snap back", "folds", "fold", "collapse",
    "collapses", "collapsed", "crouch", "crouches", "crouching", "hunch",
    "rises", "rise", "gets up", "get up", "gets back up", "stands up",
    "embedded", "embeds", "impaled", "stuck", "debris", "rubble",
    "settles", "settle", "aftermath", "payoff", "consequence",
    "residue", "lingering", "trembles", "slumps", "thrown back",
    "flung back", "skid", "skids", "slides", "cracked", "shattered",
    "splinters", "broken", " destroyed", "휘청", "비틀", "쓰러", "웅크",
    "기립", "일어서", "박혀", "박힌", "잔해", "파편", "자국", "검흔",
    "여운", "후유", "잔류", "반동", "밀려나", "튕겨", "주저앉", "무너",
    "갈라", "금이", "흔적",
)
_ENDING_HOOK_TERMS = (
    "ending hook", "ending_hook", "ending cut", "end hook", "cliffhanger",
    "cut without decay", "no decay", "without decay", "cut on the flash",
    "엔딩 훅", "엔딩훅", "후유 없이", "후유없이", "감쇠 없이", "감쇠없이",
)
_PHASE_TRANSITION_TERMS = (
    "phase transition", "phase shift", "phase change", "phase-change",
    "phase_shift", "state change", "state-change", "state transition",
    "state-transition", "transition beat", "transition", "escalation",
    "escalate", "power-up", "power up", "powerup", "turning point",
    "turn the tide", "reversal", "awakening", "second phase", "phase 2",
    "phase two", "final phase", "climax", "reveal", "escalation beat",
    "국면 전환", "국면전환", "전환점", "역전", "각성", "에스컬레이션",
    "페이즈", "2페이즈", "파워업", "상태 변화", "상태변화", "전환",
)
_REACTION_ANCHOR_TERMS = (
    "face close-up", "face closeup", "close-up on the face",
    "close-up of the face", "face fills the frame", "eyes close-up",
    "eye close-up", "eye closeup", "eyes fill the frame",
    "extreme close-up", "ecu", "cut to his face", "cut to her face",
    "cut to the face", "reaction shot", "reaction cut",
    "reaction close-up", "eyeline", "eyelids", "eyes widen", "iris",
    "expression", "smiles", "smile", "grins", "gaze", "glance",
    "jaw tightens", "얼굴 클로즈업", "얼굴클로즈업", "눈 클로즈업",
    "눈클로즈업", "눈동자", "눈빛", "눈가", "표정", "미소", "반응 컷",
    "반응컷", "얼굴이 프레임", "미간", "눈썹", "입술", "한숨",
)


def _match_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    """Return distinct terms found in text (word-boundary for ASCII)."""
    low = (text or "").lower()
    hits: list[str] = []
    for term in terms:
        t = term.lower()
        if not t or t in hits:
            continue
        if t.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])",
                         low):
                hits.append(term)
        elif t in low:
            hits.append(term)
    return hits


def _card_text(card: dict, keys) -> str:
    parts: list[str] = []
    for key in keys:
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val)
        elif isinstance(val, (list, tuple)):
            for it in val:
                if isinstance(it, str) and it.strip():
                    parts.append(it)
                elif isinstance(it, dict):
                    parts.append(" ".join(str(v) for v in it.values()
                                          if isinstance(v, str)))
    return "\n".join(parts)


def _beat_text(card: dict) -> str:
    return _card_text(card, _BEAT_KEYS)


def _check_excessive_vfx_in_midfight(card: dict, text_keys, opts: dict):
    prompt_texts = _collect_prompt_text(card, text_keys)
    vfx_text = _card_text(card, _VFX_TEXT_KEYS)
    if not prompt_texts and not vfx_text.strip():
        return None  # skipped: nothing to read
    text = "\n".join(t for _k, t in prompt_texts) + "\n" + vfx_text
    beat = _beat_text(card)
    vfx_hits = _match_terms(text, _VFX_STRONG_TERMS + _VFX_WEAK_TERMS)
    if not vfx_hits:
        return []
    transition = bool(_match_terms(beat, _TRANSITION_BEAT_WORDS)
                      or _match_terms(text, _TRANSITION_BEAT_WORDS))
    explicit_mid = _truthy(card.get("is_midfight")) or _truthy(
        card.get("midfight")) or bool(_match_terms(beat, _MIDFIGHT_WORDS))
    combat = bool(_match_terms(text, _COMBAT_ACTION_TERMS))
    midfight = explicit_mid or (combat and not transition)
    if not midfight or transition:
        return []  # VFX belongs at state-transition beats
    strong = [t for t in vfx_hits if t in _VFX_STRONG_TERMS]
    min_terms = int(opts.get("min_vfx_terms", 2))
    if not strong and len(vfx_hits) < min_terms:
        return []
    grounded = _match_terms(text, _GROUNDED_PHYSICS_TERMS)
    return [{
        "rule": "clip_excessive_vfx_in_midfight",
        "detail": ("mid-combat clip piles "
                   f"{len(vfx_hits)} VFX cue(s) ({', '.join(vfx_hits)}) — "
                   "VFX is a gauge at state-transition beats only; keep the "
                   "mid-fight grounded (dust, sparks, sleeves, leaves, "
                   "blade scars)"),
        "vfx_terms": vfx_hits,
        "grounded_terms": grounded,
    }]


def _is_ending_hook(card: dict, text: str) -> bool:
    for key in ("ending_hook", "is_ending_hook", "ending_cut",
                "is_ending_cut"):
        if _truthy(card.get(key)):
            return True
    beat = _beat_text(card)
    if _match_terms(beat, ("ending_hook", "ending_hook", "ending",
                           "cliffhanger", "final_hook", "ending_cut",
                           "엔딩", "훅")):
        return True
    return bool(_match_terms(text, _ENDING_HOOK_TERMS))


def _has_any_value(card: dict, keys) -> bool:
    for key in keys:
        if _has_reaction(card.get(key)):
            return True
    return False


def _check_missing_aftermath_or_payoff(card: dict, text_keys, opts: dict):
    prompt_texts = _collect_prompt_text(card, text_keys)
    if not prompt_texts:
        return None  # skipped: no prompt text on the card
    text = "\n".join(t for _k, t in prompt_texts)
    reaction_fields = _card_text(card, (
        "victim_reaction", "victim_reactions", "reaction", "reaction_shot",
        "aftermath", "payoff", "consequence", "recoil"))
    events = card.get("events")
    if isinstance(events, str):
        events = [events]
    if not isinstance(events, (list, tuple)):
        events = []
    contact_words = [str(w).lower() for w in
                     (opts.get("contact_event_words") or DEFAULT_CONTACT_WORDS)
                     if str(w).strip()]
    contact_events = [ev for ev in events
                      if _is_contact_event(ev, contact_words)]
    has_contact = _truthy(card.get("has_contact")) or bool(contact_events) \
        or _truthy(card.get("impact")) or _truthy(card.get("is_high_impact"))
    impact_terms = _match_terms(text, _IMPACT_TERMS)
    if not has_contact and not impact_terms:
        return []  # not a high-impact beat
    ending_hook = _is_ending_hook(card, text + "\n" + reaction_fields
                                  + "\n" + _beat_text(card))
    if ending_hook:
        return []  # ending cut without decay is intentional
    combined = text + "\n" + reaction_fields
    for ev in events:
        if isinstance(ev, dict):
            for key in ("victim_reaction", "reaction", "recoil",
                        "target_reaction"):
                val = ev.get(key)
                if isinstance(val, str) and val.strip():
                    combined += "\n" + val
    aftermath = _match_terms(combined, _AFTERMATH_TERMS)
    has_aftermath_field = _has_any_value(card, (
        "victim_reaction", "victim_reactions", "reaction", "aftermath",
        "payoff", "consequence", "recoil"))
    event_reaction = any(
        isinstance(ev, dict) and any(
            isinstance(ev.get(k), str) and ev.get(k).strip()
            for k in ("victim_reaction", "reaction", "recoil",
                      "target_reaction"))
        for ev in events)
    if aftermath or has_aftermath_field or event_reaction:
        return []
    return [{
        "rule": "clip_missing_aftermath_or_payoff",
        "detail": ("high-impact beat with no aftermath/payoff — show recoil "
                   "duration, embedded mark, debris or crouch → rise on the "
                   "target/environment (or mark ending_hook: true for an "
                   "ending cut without decay)"),
        "impact_terms": impact_terms,
        "has_contact": bool(has_contact),
    }]


def _check_missing_reaction_anchor(card: dict, text_keys, opts: dict):
    prompt_texts = _collect_prompt_text(card, text_keys)
    beat = _beat_text(card)
    text = "\n".join(t for _k, t in prompt_texts) + "\n" + beat
    if not prompt_texts and not beat.strip():
        return None  # skipped: nothing to read
    transition = bool(_match_terms(text, _PHASE_TRANSITION_TERMS)) or _truthy(
        card.get("is_transition")) or _truthy(card.get("transition")) \
        or _truthy(card.get("escalation"))
    if not transition:
        return []
    anchor_field = _card_text(card, (
        "reaction_anchor", "reaction_shot", "reaction_cut", "face_cut",
        "eye_closeup"))
    if anchor_field.strip() or _match_terms(text,
                                            _REACTION_ANCHOR_TERMS):
        return []
    transition_terms = _match_terms(text, _PHASE_TRANSITION_TERMS)
    return [{
        "rule": "clip_missing_reaction_anchor",
        "detail": ("phase/escalation transition without a face or eye "
                   "close-up — add a reaction anchor so the audience reads "
                   "the judgement before the effect"
                   + (f" ({', '.join(transition_terms)})"
                      if transition_terms else "")),
        "transition_terms": transition_terms,
    }]


# ---------------------------------------------------------------------
# #0 WORLD_LOCK + #0.5 ACTION_SPEED_FLOOR (2026-12-24)
# ---------------------------------------------------------------------
# [#73372] 캐릭터 전체씬에서의 "공간시간위치흐름과 캐릭터 외형및소품변화흐름까지"고정.
# [#73383] 대신 외형변화는 설계치(의도된상처등인지 아니면 트랜스폼인지 묻고정한뒤).
# Persistent entities N keep locked space (x,y,z) · time t · position/axis ·
# outgoing motion vector and appearance/prop flow across the whole scene;
# camera/directing only chooses how the SAME locked world is filmed.  Planned
# appearance/prop change is declared upfront via appearance_prop_flow
# ("cumulative_damage" | "intentional_transform"); unplanned drift is forbidden.

_ENTITY_LOCK_KEYS = (
    "entity_lock", "entity_lock_id", "entity_lock_ref", "world_anchor",
    "master_anchor", "anchor_frame", "anchor_frames",
    "prev_end_frame", "prev_end_frame_ref", "prev_clip_end_frame_ref",
    "start_frame_ref",
)
_APPEARANCE_PROP_FLOW_KEYS = (
    "appearance_prop_flow", "appearance_flow", "prop_flow", "prop_evolution",
    "appearance_and_prop_flow",
)
_APPEARANCE_FLOW_MODES = ("cumulative_damage", "intentional_transform")
_T2V_MODES = frozenset((
    "t2v", "txt2v", "txt2vid", "text2video", "text_to_video",
    "text-to-video", "t2v_mode",
))
_SEQ_INDEX_KEYS = ("seq_index", "shot_index", "sequence_index", "cut_index")
_MULTI_SHOT_KEYS = ("multi_shot", "is_multi_shot", "multi_shot_sequence",
                    "multi_cut", "multi_shot_clip")
_ACTION_FLAG_KEYS = ("is_action", "action", "action_clip", "is_combat",
                     "combat", "is_midfight", "midfight")
_SPEED_KEYS = ("playback_speed_x", "speed_multiplier", "playback_speed",
               "playback_speed_multiplier", "action_speed", "speed_x")
_INTENTIONAL_SLOWMO_KEYS = ("intentional_slowmo", "intentional_slow_motion",
                            "intentional_slow_mo", "slowmo_intentional")
_INTENTIONAL_FAST_FORWARD_KEYS = (
    "intentional_fast_forward", "fast_forward_intentional",
    "intentional_fastforward", "fast_forward_intended")
_SPEED_RAMP_KEYS = ("speed_ramp_effect", "speed_ramp", "ramp_effect",
                    "speed_ease", "eased_speed")
_INTENTIONAL_SPEED_CONTRAST_KEYS = (
    "intentional_speed_contrast", "speed_contrast_intentional",
    "intentional_speed_jump")
_PREV_SPEED_KEYS = ("prev_playback_speed_x", "prev_speed_multiplier",
                    "prev_speed_x", "prev_action_speed",
                    "previous_playback_speed_x")
# #0.5 ACTION_SPEED_NATURAL (2026-12-25): natural generative playback is
# 1.0–1.35× (default 1.25–1.30×); >1.35× = global fast-forward, delta >0.25× =
# adjacent-cut speed cliff.
_ACTION_SPEED_MIN = 1.0
_ACTION_SPEED_NATURAL_MAX = 1.35
_ACTION_SPEED_MAX_DELTA = 0.25


def _present_value(card: dict, keys):
    """Return (key, value) of the first key carrying a non-empty value."""
    for key in keys:
        val = card.get(key)
        if val is None or val is False:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        if isinstance(val, (list, tuple, dict)) and len(val) == 0:
            continue
        return key, val
    return None, None


def _seq_index(card: dict) -> int | None:
    for key in _SEQ_INDEX_KEYS:
        val = card.get(key)
        if val is None or isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            return int(val)
        if isinstance(val, str) and val.strip():
            try:
                return int(float(val.strip()))
            except ValueError:
                continue
    return None


def _is_multi_shot(card: dict) -> bool:
    idx = _seq_index(card)
    if idx is not None and idx > 0:
        return True
    return any(_truthy(card.get(key)) for key in _MULTI_SHOT_KEYS)


def _is_action_card(card: dict, text_keys) -> bool:
    if any(_truthy(card.get(key)) for key in _ACTION_FLAG_KEYS):
        return True
    if _truthy(card.get("has_contact")) or _truthy(card.get("impact")) \
            or _truthy(card.get("is_high_impact")):
        return True
    if _match_terms(_beat_text(card), _MIDFIGHT_WORDS):
        return True
    text = "\n".join(t for _k, t in _collect_prompt_text(card, text_keys))
    return bool(_match_terms(text, _COMBAT_ACTION_TERMS))


def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            return float(value.strip().rstrip("x×").strip())
        except ValueError:
            return None
    return None


def _check_entity_lock_missing(card: dict, opts: dict):
    multi = _is_multi_shot(card)
    mode = _card_mode(card, opts)
    t2v = mode in _T2V_MODES or _truthy(card.get("t2v"))
    if not multi and not t2v:
        return None  # skipped: single cut with no standalone t2v claim
    text_keys = tuple(opts.get("text_keys") or _TEXT_KEYS)
    action = _is_action_card(card, text_keys)
    if t2v and (multi or action):
        return [{
            "rule": "clip_entity_lock_missing",
            "detail": ("standalone t2v mode on an action/multi-shot cut — "
                       "t2v redraws a new world per cut; use a master "
                       "entity/environment anchor frame + I2V chaining "
                       "(prev_end_frame or locked world anchor)"),
            "mode": mode or "t2v",
            "multi_shot": bool(multi),
            "is_action": bool(action),
        }]
    if not multi:
        return None  # t2v on a non-action single cut: no world to lock
    lock_key, _lock_val = _present_value(card, _ENTITY_LOCK_KEYS)
    if lock_key is not None:
        return []
    flow_key, flow_val = _present_value(card, _APPEARANCE_PROP_FLOW_KEYS)
    flow_mode = flow_val.get("mode") if isinstance(flow_val, dict) else None
    return [{
        "rule": "clip_entity_lock_missing",
        "detail": ("multi-shot clip card has no entity_lock / anchor_frame / "
                   "prev_end_frame — lock the persistent entities N (space "
                   "x,y,z · time t · facing/axis · outgoing motion vector · "
                   "appearance/prop flow) and chain from the previous shot's "
                   "end frame; declare planned appearance/prop change via "
                   "appearance_prop_flow (cumulative_damage | "
                   "intentional_transform)"),
        "seq_index": _seq_index(card),
        "multi_shot": True,
        "appearance_prop_flow": (flow_mode if flow_mode in _APPEARANCE_FLOW_MODES
                                 else flow_key),
    }]


def _check_action_speed_too_slow(card: dict, text_keys, opts: dict):
    """#0.5 ACTION_SPEED_NATURAL: flags a declared speed below 1.0× (unless slowmo).

    No declared speed is natural 1.0× — not flagged (the old 1.5× floor that
    pushed H-1 into 2.4× global fast-forward is gone).
    """
    if not _is_action_card(card, text_keys):
        return None  # skipped: not a combat/action clip
    if any(_truthy(card.get(key)) for key in _INTENTIONAL_SLOWMO_KEYS):
        return []  # deliberate slow-motion beat
    speed_key, speed_val = _present_value(card, _SPEED_KEYS)
    speed = _as_number(speed_val)
    try:
        floor = float(opts.get("min_action_speed", _ACTION_SPEED_MIN))
    except (TypeError, ValueError):
        floor = _ACTION_SPEED_MIN
    if speed is None or speed >= floor:
        return []
    detail = (f"combat/action clip playback speed {speed:g}× is below the "
              f"{floor:g}× natural generative floor — natural generative "
              "playback is 1.0–1.35× (default 1.25–1.30×); below 1.0× reads "
              "like slow motion — set 1.25–1.30× or intentional_slowmo: true "
              "for a deliberate slow-motion beat")
    extra: dict = {"playback_speed_x": speed, "min_speed": floor}
    if speed_key is not None:
        extra["speed_key"] = speed_key
    return [{"rule": "clip_action_speed_too_slow", "detail": detail, **extra}]


def _check_global_fast_forward_excessive(card: dict, opts: dict):
    """#0.5: a declared playback speed above 1.35× = global fast-forward."""
    speed_key, speed_val = _present_value(card, _SPEED_KEYS)
    speed = _as_number(speed_val)
    if speed is None:
        return None  # skipped: no playback speed declared
    try:
        above = float(opts.get("max_natural_speed", _ACTION_SPEED_NATURAL_MAX))
    except (TypeError, ValueError):
        above = _ACTION_SPEED_NATURAL_MAX
    if speed <= above + 1e-9:
        return []
    if any(_truthy(card.get(key)) for key in
           _INTENTIONAL_FAST_FORWARD_KEYS + _SPEED_RAMP_KEYS):
        return []  # explicitly marked fast-forward / speed-ramp effect
    return [{
        "rule": "clip_global_fast_forward_excessive",
        "detail": (f"playback_speed_x={speed:g}× exceeds {above:g}× — uniform "
                   "setpts speeds up rain, cloth, background and all "
                   "characters together (global fast-forward, not perceived "
                   "action speed). Natural generative playback is 1.0–1.35× "
                   "(default 1.25–1.30×); get punch from core trimming, tight "
                   "cut timing, impact hitstop/shake, whip transitions and "
                   "diegetic audio transients — or mark "
                   "intentional_fast_forward: true / speed_ramp_effect: true"),
        "playback_speed_x": speed,
        "recommended_max": above,
        **({} if speed_key is None else {"speed_key": speed_key}),
    }]


def _prev_speed_from(card: dict, opts: dict):
    """Adjacent-cut previous speed: card prev_* fields or options prev_speed_x."""
    key, val = _present_value(card, _PREV_SPEED_KEYS)
    if val is None and opts.get("prev_speed_x") is not None:
        key, val = "prev_speed_x", opts.get("prev_speed_x")
    return key, _as_number(val)


def _check_speed_jump_cliff(card: dict, opts: dict):
    """#0.5 adjacent-cut continuity: |speed − prev speed| > 0.25× is a cliff."""
    speed_key, speed_val = _present_value(card, _SPEED_KEYS)
    speed = _as_number(speed_val)
    prev_key, prev = _prev_speed_from(card, opts)
    if speed is None or prev is None:
        return None  # skipped: no adjacent speed pair
    try:
        max_delta = float(opts.get("max_speed_delta", _ACTION_SPEED_MAX_DELTA))
    except (TypeError, ValueError):
        max_delta = _ACTION_SPEED_MAX_DELTA
    delta = abs(speed - prev)
    if delta <= max_delta + 1e-9:
        return []
    if any(_truthy(card.get(key)) for key in
           _SPEED_RAMP_KEYS + _INTENTIONAL_SPEED_CONTRAST_KEYS) \
            or _truthy(opts.get("prev_speed_ramp_effect")) \
            or _truthy(card.get("prev_speed_ramp_effect")) \
            or _truthy(card.get("prev_intentional_speed_contrast")):
        return []  # ramped/eased or intentional contrast
    return [{
        "rule": "clip_speed_jump_cliff",
        "detail": (f"speed delta {delta:.2f}× from the previous cut ({prev:g}×) "
                   f"to {speed:g}× exceeds the {max_delta:g}× adjacent-cut "
                   "continuity limit — a sudden 1.5× → 2.43× cliff reads as a "
                   "speed jump; keep consecutive cuts within 0.25× (ease/ramp "
                   "it with speed_ramp_effect, or mark "
                   "intentional_speed_contrast: true)"),
        "prev_speed_x": prev,
        "speed_x": speed,
        "delta_x": round(delta, 4),
        "max_delta_x": max_delta,
        **({} if speed_key is None else {"speed_key": speed_key}),
        **({} if prev_key is None else {"prev_speed_key": prev_key}),
    }]


# ---------------------------------------------------------------------
# #0 WORLD_LOCK sub-rule — VFX_PHYSICAL_BINDING (No Wallpaper · No Stamp)
# ---------------------------------------------------------------------
# [#73434] 효과를 아무렇게나 쳐바르는 경향.
# [#73439] 물리적 공간을 벽지처럼 생각해 허공을 벽 삼아 붙어 버림.
# [#73444] 팔에도 번져 나오지 도장처럼 쾅 찍힘.
# Residual surface VFX must bind to a real 3D host surface's coordinates and
# propagate contact point → arc/spray → spread/soak; mood-only gore words
# without a cause → surface → propagation are flagged (non-blocking).

_VFX_SURFACE_TERMS = (
    "blood", "bloody", "gore", "blood-soaked", "bloodsoaked",
    "blood soaked", "splatter", "splatters", "splattered", "splattering",
    "soot", "scorch", "scorched", "scorch mark", "scorch marks",
    "stain", "stains", "stained",
    "혈흔", "피투성이", "그을음", "그을린", "얼룩", "얼룩진",
)
_KO_PI_RE = re.compile(
    r"(?<![가-힣])피(?:가|를|는|의|에|도|만|와|과|엔|다)?(?![가-힣])")
_VFX_SURFACE_FIELD_KEYS = (
    "vfx_surface_binding", "surface_binding", "surface_anchor",
    "vfx_surface_anchor", "vfx_surface", "vfx_physical_binding",
)
_VFX_HOST_TERMS = (
    "skin", "blade", "shutter", "floor", "ground", "sleeve", "sleeves",
    "cheek", "forehead", "arm", "forearm", "hand", "knuckles", "face",
    "wall", "door", "cloth", "coat", "collar", "stone", "concrete",
    "wood", "pavement", "torso", "shoulder", "chest", "jaw", "lip",
    "steel", "knife",
    "피부", "칼날", "셔터", "바닥", "소매", "팔뚝", "손등", "손", "뺨",
    "이마", "얼굴", "벽", "철문", "문", "옷자락", "코트", "깃", "돌",
    "콘크리트", "나무", "흙바닥", "어깨", "가슴", "턱", "입술", "몸",
)
_VFX_PROPAGATION_TERMS = (
    "drip", "drips", "dripping", "dripped", "seep", "seeps", "seeping",
    "seeped", "spread", "spreads", "spreading", "spread out", "arc",
    "arcs", "arcing", "arced", "spurt", "spurts", "spurting",
    "spray", "sprays", "spraying", "sprayed", "mist", "mists",
    "run down", "runs down", "running down", "ran down", "trickle",
    "trickles", "trickling", "trail", "trails", "trailing", "curl",
    "curls", "curling", "splash", "splashes", "splashed", "ooze",
    "oozes", "oozing", "from the impact", "from impact", "impact point",
    "impact site", "from the cut", "from the wound",
    "따라 번", "번지", "번져", "번진", "번짐", "흐르", "흘러", "묻어",
    "묻은", "묻힌", "튀어", "비산", "스며", "스몄", "적셔",
    "젖어", "퍼지", "퍼져", "쏟아", "쏟아져", "분출", "뻗어",
)


def _match_vfx_surface_terms(text: str) -> list[str]:
    """Residual surface VFX words; Korean standalone 피 uses particle guard
    so 피부 / 피격 / 피해 are not flagged."""
    hits = _match_terms(text, _VFX_SURFACE_TERMS)
    if _KO_PI_RE.search(text or "") and "피" not in hits:
        hits.append("피")
    return hits


def _check_vfx_unbound_surface(card: dict, text_keys, opts: dict):
    prompt_texts = _collect_prompt_text(card, text_keys)
    vfx_text = _card_text(card, _VFX_TEXT_KEYS)
    if not prompt_texts and not vfx_text.strip():
        return None  # skipped: nothing to read
    text = "\n".join(t for _k, t in prompt_texts) + "\n" + vfx_text
    hits = _match_vfx_surface_terms(text)
    if not hits:
        return []  # no residual surface VFX mentioned
    bind_key, _bind_val = _present_value(card, _VFX_SURFACE_FIELD_KEYS)
    if bind_key is not None:
        return []  # declared physical host/surface binding
    host_terms = _match_terms(text, _VFX_HOST_TERMS)
    propagate_terms = _match_terms(text, _VFX_PROPAGATION_TERMS)
    if host_terms and propagate_terms:
        return []  # host + causal propagation phrasing
    missing: list[str] = []
    if not host_terms:
        missing.append("host surface (skin/blade/shutter/floor/sleeve …)")
    if not propagate_terms:
        missing.append("propagation cue (drip/seep/spread/arc/"
                       "from impact/따라 번/흐르/묻어 …)")
    return [{
        "rule": "clip_vfx_unbound_surface",
        "detail": ("residual surface VFX "
                   f"({', '.join(hits)}) with no declared surface binding — "
                   "No Wallpaper(3D 표면 부착) · No Stamp(접촉점→궤적→번짐): "
                   "pin the effect to a real 3D surface (skin · blade · "
                   "shutter · floor · sleeve) that moves with the object, "
                   "and write contact point → arc/spray → spread/soak; "
                   "missing " + " and ".join(missing))
                   + ". Set vfx_surface_binding / surface_anchor or add "
                   "host + propagation phrasing; no mood-only bloody/gore.",
        "vfx_terms": hits,
        "host_terms": host_terms,
        "propagation_terms": propagate_terms,
        "missing": missing,
    }]


# ---------------------------------------------------------------------
# Rigid-prop causality (prop_deform_without_contact) + positive-only
# VFX suppression (negative_vfx_trigger) — 2026-12-25
# ---------------------------------------------------------------------
_RIGID_PROP_TERMS = (
    "metal shutter", "steel shutter", "shutter", "steel door", "metal door",
    "iron gate", "iron door", "concrete wall", "concrete", "stone wall",
    "brick wall", "wall", "glass door", "glass window", "glass", "window",
    "door", "steel beam", "steel panel", "metal panel", "rebar", "pipe",
    "metal pipe", "railing", "guardrail", "locker", "steel",
    "셔터", "철문", "철제", "철망", "콘크리트", "벽면", "담벼락", "벽돌",
    "유리문", "유리창", "유리", "창문", "문짝", "철판", "배관", "파이프",
    "난간",
)
_RIGID_DEFORM_TERMS = (
    "dent", "dents", "dented", "denting", "buckle", "buckles", "buckled",
    "buckling", "bend", "bends", "bending", "bent", "warp", "warps",
    "warped", "warping", "crumple", "crumples", "crumpled", "crumpling",
    "wobble", "wobbles", "wobbling",
    "ripple", "ripples", "rippling", "deform", "deforms", "deformed",
    "deformation", "shudder", "shudders", "shuddering",
    "cave in", "caves in", "caved in", "collapse", "collapses",
    "collapsed", "crack", "cracks", "cracked", "cracking", "shatter",
    "shatters", "shattered", "shattering",
    "breaks", "broken",
    "찌그러", "휘어", "휘청", "출렁", "꺾", "구부러", "오그라", "함몰",
    "균열", "갈라", "부서", "파손", "들썩", "흔들", "만곡", "찢어",
)
_RIGID_CONTACT_TERMS = tuple(DEFAULT_CONTACT_WORDS) + (
    "hits", "hitting", "impacts", "strikes", "striking", "clashes",
    "collisions", "blows", "kicks", "kicked", "kicking", "punches",
    "punching", "slashes", "slashing", "shoves", "shoving", "thrusts",
    "grabs", "bites",
    "slam", "slams", "slammed", "slamming", "collide", "collides",
    "collided", "crash", "crashes", "crashed", "smash", "smashes",
    "smashed", "ram", "rams", "rammed", "bump", "bumps", "bumped",
    "press", "pressed", "body check", "collides with",
    "충돌", "격돌", "부딪", "타격", "맞아", "맞히", "강타", "충격",
    "치여", "때려", "후려", "걷어", "밀려", "박혀", "찍혀", "들이받",
)


def _check_prop_deform_without_contact(card: dict, text_keys, opts: dict):
    """Rigid-prop causality: a rigid prop must not deform without contact."""
    prompt_texts = _collect_prompt_text(card, text_keys)
    if not prompt_texts:
        return None  # skipped: no prompt text on the card
    text = "\n".join(t for _k, t in prompt_texts)
    props = _match_terms(text, _RIGID_PROP_TERMS)
    if not props:
        return []  # no rigid prop named
    deform = _match_terms(text, _RIGID_DEFORM_TERMS)
    if not deform:
        return []  # prop is not asked to deform/wobble
    contact = _match_terms(text, _RIGID_CONTACT_TERMS)
    if contact:
        return []  # physical contact is specified
    return [{
        "rule": "clip_prop_deform_without_contact",
        "detail": (f"rigid prop ({', '.join(props)}) asked to deform "
                   f"({', '.join(deform)}) with no physical contact word — "
                   "rigid-body causality: a metal shutter, concrete wall, "
                   "glass or door must NOT wobble/deform like cloth or react "
                   "before actual contact. Write the contact event first "
                   "(hit/slam/strike/impact/collide or 충돌/격돌/부딪/타격/맞아) "
                   "and then a local dent/scar at that point"),
        "prop_terms": props,
        "deform_terms": deform,
        "contact_terms": [],
        "missing_contact": True,
    }]


_NEG_VFX_RE = re.compile(
    r"\bno\s+(?:bursts?|shockwaves?|energy|splash(?:es)?|anime|vfx|magic|"
    r"effects?|impact\s+bursts?|energy\s+bursts?)\b"
    r"|(?:버스트\s*없|충격파\s*없|이펙트\s*없|효과\s*없)",
    re.IGNORECASE)
_POSITIVE_VFX_PHRASING = ("bare practical camera footage; faint dust, "
                          "rain spray, and localized metallic dent only")


def _check_negative_vfx_trigger(card: dict, text_keys, opts: dict):
    """Positive-only material constraint: negative effect phrases trigger VFX."""
    prompt_texts = _collect_prompt_text(card, text_keys)
    if not prompt_texts:
        return None  # skipped: no prompt text on the card
    text = "\n".join(t for _k, t in prompt_texts)
    matches: list[str] = []
    seen: set[str] = set()
    for m in _NEG_VFX_RE.finditer(text):
        phrase = m.group(0).strip()
        key = phrase.lower()
        if key not in seen:
            seen.add(key)
            matches.append(phrase)
    if not matches:
        return []  # positive-only / clean phrasing
    return [{
        "rule": "clip_negative_vfx_trigger",
        "detail": ("negative effect wording (" + ", ".join(matches) + ") "
                   "tends to trigger unwanted AI impact burst/splash VFX — "
                   "negative phrasing can fire the very effect it tries to "
                   "suppress. Rewrite the 2nd-pass prompt positive-only: "
                   "describe only the grounded physical aftermath "
                   f"('{_POSITIVE_VFX_PHRASING}')"),
        "matches": matches,
        "rewrite_hint": {
            "strategy": "positive_only_second_pass",
            "drop_phrases": matches,
            "positive_phrasing": _POSITIVE_VFX_PHRASING,
            "instruction": (
                "Remove the negative effect phrase(s) and describe ONLY the "
                "grounded physical aftermath positively for the 2nd-pass "
                "prompt — e.g. 'bare practical camera footage; faint dust, "
                "rain spray, and localized metallic dent only'. Do not name "
                "the unwanted effect."),
        },
    }]


# ---------------------------------------------------------------------
# #0.7 TRANSITION_KEYFRAME_SPLIT — mid-transition A -> B -> C keyframe
# split + frame-chaining drift risk + 6-face turnaround separation
# (opt-in, 2026-12-28, 0 paid calls)
#
# Field finding (경계 60s MV 컷, 2026-12-27): one 2D video-model clip that
# holds 2+ state transitions (closed -> open -> closed, right hand <->
# left hand, 90°+ rotation then return) reverses / flips inside the shot.
# Fix: split the transition into separate IMAGE keyframes
#   A (start) -> B (mid) -> C (end), each a 1.5-2.5 s clip,
# generated in PARALLEL from clean original master-anchor stills — never by
# re-extracting the previous video's last frame (frame-chaining drift).
# A long 5-10 s single-action take also gets padded with model
# slow-motion, so the short 1.5-2.5 s A->B->C split wins on playback tempo
# too.
#
# The six-face turnaround (top/bottom/left/right/front/back) is an IMAGE
# anchor generation rule only — listing it in the video model's text
# prompt overloads the prompt and a 2D pixel-probability model forgets it
# as soon as the wrist or door moves.
#
# Opt-in (legacy behaviour unchanged — otherwise the checks stay
# "skipped"):
#   * declaration opt-in — a card that declares transitions / keyframes
#     (state_transitions, state_sequence, transitions,
#     action_physics.mechanism_state.state_sequence, hand_sequence,
#     rotation_events, transition_count, keyframe_split,
#     transition_keyframes, keyframe_source, frame_chaining ...) or the
#     turnaround (turnaround, turnaround_views, turnaround_sheet ...);
#   * options opt-in — {"mid_transition_split": true} also scans the
#     prompt text for transition cues; {"turnaround_separation": true}
#     also scans the prompt text for a six-face turnaround listing.
# ---------------------------------------------------------------------

_MID_TRANSITION_OPTION_KEYS = ("mid_transition_split", "keyframe_split_gate",
                               "transition_keyframe_split")
_TURNAROUND_OPTION_KEYS = ("turnaround_separation", "turnaround_anchor_only",
                           "six_face_separation")

_TRANSITION_SEQ_KEYS = ("state_transitions", "transitions", "state_changes",
                        "transition_sequence", "state_sequence",
                        "transition_events")
_TRANSITION_COUNT_KEYS = ("transition_count", "state_transition_count",
                          "transitions_count")
_HAND_SEQ_KEYS = ("hand_sequence", "handedness_sequence",
                  "hand_switch_sequence")
_HAND_SWITCH_COUNT_KEYS = ("hand_switches", "handedness_switches")
_HAND_SWITCH_FLAG_KEYS = ("handedness_switch", "hand_swap", "hand_switch",
                          "hands_switch")
_ROTATION_KEYS = ("rotation_events", "rotation_sequence")
_KEYFRAME_SPLIT_KEYS = ("keyframe_split", "transition_keyframes",
                        "split_keyframes", "keyframe_plan",
                        "transition_keyframe_split")
_KEYFRAME_DURATION_KEYS = ("keyframe_durations_s", "segment_durations_s",
                           "split_durations_s", "transition_durations_s")
_KEYFRAME_SOURCE_KEYS = ("keyframe_source", "transition_keyframe_source",
                         "keyframes_source", "split_frame_source",
                         "keyframe_anchor_source", "transition_frame_source")
_FRAME_CHAINING_KEYS = ("frame_chaining", "keyframe_chaining",
                        "chain_keyframes_from_prev_end",
                        "transition_frame_chaining",
                        "keyframe_chain_from_previous_video")
_TURNAROUND_DECL_KEYS = ("turnaround", "turnaround_views", "turnaround_sheet",
                         "six_view_sheet", "six_face_turnaround",
                         "turnaround_anchor")
_CLIP_DURATION_KEYS = ("duration_s", "clip_duration_s", "cut_duration_s",
                       "planned_duration_s")
_KF_DESC_FIELDS = frozenset((
    "duration_s", "duration", "length_s", "len_s", "clip_s", "source",
    "from", "anchor", "ref", "image", "path", "seed", "state", "id",
    "label", "name", "prompt", "style", "chain_from", "chained_from",
    "start_s", "end_s", "start_image",
))

_MIN_SPLIT_CLIP_S = 1.5
_MAX_SPLIT_CLIP_S = 2.5
_LONG_TAKE_S = 5.0
_LONG_TAKE_TEMPO_NOTE = (
    "a long 5-10 s single-action take tends to be padded with model "
    "slow-motion; the short 1.5-2.5 s A->B->C split also wins on playback "
    "tempo")

_ARROW_RE = re.compile(r"-->|->|=>|→|⇒|⟶")
_SWAP_RE = re.compile(r"↔|⇄|⇆|<->|<-->")
_ANGLE_RE = re.compile(r"(?:90|180|270|360)\s*(?:°|º|deg(?:rees?)?|도)", re.I)
_RETURN_RE = re.compile(
    r"\b(?:back|returns?|returning|reverses?|undo(?:es)?)\b|복귀|되돌|원위치|돌아",
    re.I)
_OPEN_CLOSE_RE = re.compile(
    r"\b(?:opens?|opening|opened)\b|\b(?:closes?|closing)\b(?!\s*-?\s*up|\s+to\b)"
    r"|\b(?:swings?|slams?)\s+shut\b"
    r"|열(?:린다|렸다|리고|리며|려|고|어)|닫(?:는다|았다|히고|힌다|혀|고|아)",
    re.I)
_HAND_SWAP_RE = re.compile(
    r"(?:right|오른)\s*(?:hand|손)[^.\n]{0,40}(?:to|into|→|->|에서|으로)\s*(?:the\s+)?(?:left|왼)\s*(?:hand|손)"
    r"|(?:left|왼)\s*(?:hand|손)[^.\n]{0,40}(?:to|into|→|->|에서|으로)\s*(?:the\s+)?(?:right|오른)\s*(?:hand|손)"
    r"|\b(?:switches?|swaps?|passes?|transfers?)\b[^.\n]{0,30}\b(?:hand|hands)\b"
    r"|\bhandedness\s+(?:flip|swap|switch)\b"
    r"|(?:오른손|왼손)\s*(?:↔|⇄|<->|과|와|에서)\s*(?:왼손|오른손)"
    r"|손(?:을|이)?\s*(?:바꿔|바꾼다|바꾸며|옮겨|스위치)",
    re.I)
_ALTERNATE_RE = re.compile(
    r"\b(?:back\s+and\s+forth|alternat(?:es?|ing|ion))\b|왕복|왔다갔다|교대",
    re.I)
_FRAME_CHAIN_TEXT_RE = re.compile(
    r"\b(?:last|final|end)\s+frame\s+of\s+(?:the\s+)?(?:previous|last|prior|preceding|prev)\s+(?:clip|video|shot)\b"
    r"|\b(?:extract|re-?extract|grab|pull|take)\b[^.\n]{0,40}\b(?:last|final|end)\s+frame\b"
    r"|\b(?:use|as)\b[^.\n]{0,40}\b(?:last|final|end)\s+frame\b[^.\n]{0,40}\b(?:start|seed|first frame|keyframe|image|still)\b"
    r"|(?:이전|직전|앞)\s*(?:영상|컷|클립|비디오)\s*(?:의\s*)?(?:끝|마지막|최종)\s*(?:프레임)?[^.\n]{0,24}(?:추출|재추출|사용|시작|키프레임|씨드|이어)"
    r"|(?:끝|마지막)\s*프레임\s*(?:을\s*)?(?:재추출|추출|뽑아|이어|사용)",
    re.I)
_PREV_END_SOURCE_TOKENS = (
    "prev_end_frame", "previous_end_frame", "prev_video_end",
    "previous_video_end", "video_end_frame", "last_frame_of_prev",
    "prev_last_frame", "previous_clip_end", "prev_clip_end",
    "extract_last_frame", "extract_end_frame", "video_last_frame",
    "last_video_frame", "prev_video_last_frame", "end_frame_of",
    "previous video", "prev video", "이전 영상", "이전 컷", "끝 프레임",
    "마지막 프레임", "재추출",
)
_PREV_END_EXACT = frozenset(("end_frame", "prev_end", "end", "video_end",
                             "last_frame", "final_frame"))
_MASTER_ANCHOR_TOKENS = (
    "master_anchor", "master anchor", "master-anchor", "original_anchor",
    "original anchor", "clean_image", "clean image", "clean still",
    "clean_still", "anchor:", "anchor_sheet", "anchor sheet",
    "turnaround_sheet", "character_anchor", "cast_anchor", "master",
    "anchor", "앵커", "원본",
)
_TURNAROUND_DIRECT_RE = re.compile(
    r"\bturn[\s-]?around\b|\bsix[\s-]?(?:view|views|face|faces|angle|angles|sided)\b"
    r"|\b6[\s-]?(?:view|views|face|faces|angle|angles)\b"
    r"|턴\s*어라운드|6면|육면|여섯\s*면"
    r"|상\s*[·,、/]?\s*하\s*[·,、/]?\s*좌\s*[·,、/]?\s*우\s*[·,、/]?\s*앞\s*[·,、/]?\s*뒤"
    r"|상하좌우앞뒤|앞\s*뒤\s*좌\s*우\s*상\s*하",
    re.I)
_SIX_VIEW_GROUPS = (
    ("front", "front view", "정면", "앞면", "앞모습"),
    ("back", "rear", "back view", "후면", "뒷면", "뒤모습"),
    ("left", "left side", "left view", "좌측", "왼쪽", "좌면"),
    ("right", "right side", "right view", "우측", "오른쪽", "우면"),
    ("top", "above", "upper side", "상단", "위쪽", "상면", "위에서"),
    ("bottom", "below", "under side", "하단", "아래쪽", "하면", "아래에서"),
)


def _arrow_transition_count(text: str) -> int:
    """Arrow chain = 1 transition per arrow; a <-> swap counts as 2."""
    if not isinstance(text, str) or not text.strip():
        return 0
    swaps = len(_SWAP_RE.findall(text))
    rest = _SWAP_RE.sub(" ", text)
    return len(_ARROW_RE.findall(rest)) + 2 * swaps


def _flatten_strings(value, depth: int = 0) -> list[str]:
    if depth > 4 or value is None or value is False:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_flatten_strings(item, depth + 1))
        return out
    if isinstance(value, dict):
        out = []
        for item in value.values():
            out.extend(_flatten_strings(item, depth + 1))
        return out
    return []


def _as_float_list(value) -> list[float]:
    out: list[float] = []
    if value is None or value is False:
        return out
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    if isinstance(value, str):
        for tok in re.split(r"[,;\s/]+", value.strip()):
            num = _as_number(tok)
            if num is not None:
                out.append(num)
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_as_float_list(item))
        return out
    if isinstance(value, dict):
        for k in ("duration_s", "duration", "length_s", "len_s", "clip_s",
                  "durations", "durations_s"):
            if k in value:
                out.extend(_as_float_list(value[k]))
        return out
    return out


def _count_transitions_value(value) -> tuple[int, list[str]]:
    """Count declared state transitions in one value -> (count, evidence)."""
    if value is None or value is False:
        return 0, []
    if isinstance(value, bool):
        return (1, ["true"]) if value else (0, [])
    if isinstance(value, (int, float)):
        n = int(value)
        return (n, [str(value)]) if n > 0 else (0, [])
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return 0, []
        n = _arrow_transition_count(s)
        if n:
            return n, [s]
        parts = [p.strip() for p in re.split(r"[,/;|]", s) if p.strip()]
        if len(parts) >= 3 and all(len(p) <= 24 for p in parts):
            return len(parts) - 1, [s]
        return 0, []
    if isinstance(value, dict):
        for k in ("sequence", "states", "state_sequence", "transitions",
                  "events", "chain"):
            if k in value:
                return _count_transitions_value(value[k])
        for k in ("count", "transition_count", "n"):
            if k in value and not isinstance(value[k], bool):
                num = _as_number(value[k])
                if num is not None:
                    return max(0, int(num)), [
                        json.dumps(value, ensure_ascii=False, sort_keys=True)]
        if any(k in value for k in ("from", "state_from", "to", "state_to",
                                    "state", "transition")):
            return 1, [json.dumps(value, ensure_ascii=False, sort_keys=True)]
        return 0, []
    if isinstance(value, (list, tuple)):
        items = list(value)
        if not items:
            return 0, []
        ev = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list))
              else str(v) for v in items]
        arrow_total = 0
        for v in items:
            if isinstance(v, str):
                arrow_total += _arrow_transition_count(v)
            elif isinstance(v, dict):
                arrow_total += _arrow_transition_count(
                    " ".join(str(x) for x in v.values()
                             if isinstance(x, (str, int, float))))
        if arrow_total:
            return arrow_total, ev
        if all(isinstance(v, dict) for v in items):
            total = 0
            for v in items:
                if any(k in v for k in ("sequence", "states", "state_sequence")):
                    total += _count_transitions_value(v)[0]
                else:
                    total += 1
            return total, ev
        toks = [str(v).strip() for v in items if str(v).strip()]
        if len(toks) >= 2 and all(re.fullmatch(r"[^\s]+", t) for t in toks):
            return len(toks) - 1, ev  # ["open", "closed", "open"] -> 2
        return len(toks), ev
    return 0, []


def _count_text_rotation(text: str) -> tuple[int, list[str]]:
    """>=90 deg rotation = 1 transition; +1 more if it returns/backs."""
    count = 0
    ev: list[str] = []
    for m in _ANGLE_RE.finditer(text):
        tail = text[m.end():m.end() + 70]
        rm = _RETURN_RE.search(tail)
        n = 2 if rm else 1
        count += n
        ev.append((m.group(0) + (f" ... {rm.group(0)}" if rm else ""))[:80])
    return count, ev


def _rotation_transition_count(value) -> tuple[int, list[str]]:
    if value is None or value is False:
        return 0, []
    if isinstance(value, bool):
        return (1, ["true"]) if value else (0, [])
    if isinstance(value, dict):
        angle = None
        for k in ("angle_deg", "angle", "degrees", "deg", "rotation_deg"):
            if k in value:
                angle = _as_number(value[k])
                if angle is not None:
                    break
        returns = any(_truthy(value.get(k)) for k in
                      ("returns", "return", "back", "returns_to_start",
                       "return_to_start", "reverses", "reverse", "복귀"))
        base = 1 if (angle is None or angle >= 90) else 0
        n = base + (1 if (returns and base) else 0)
        if not n:
            return 0, []
        return n, [json.dumps(value, ensure_ascii=False, sort_keys=True)]
    if isinstance(value, (list, tuple)):
        total = 0
        ev: list[str] = []
        for v in value:
            n, e = _rotation_transition_count(v)
            total += n
            ev.extend(e)
        return total, ev
    if isinstance(value, str) and value.strip():
        return _count_text_rotation(value)
    if isinstance(value, (int, float)):
        return (1, [str(value)]) if value >= 90 else (0, [])
    return 0, []


def _text_transition_count(text: str) -> dict:
    """Heuristic state-transition count from prompt text (opt-in only)."""
    if not isinstance(text, str) or not text.strip():
        return {"count": 0, "evidence": []}
    count = 0
    evidence: list[str] = []
    work = text

    # 1) hand swaps — right hand <-> left hand (counted as 2: both hands
    #    exchange roles; handedness flips are a known 2D-model failure)
    for m in _HAND_SWAP_RE.finditer(work):
        count += 2
        evidence.append(m.group(0).strip()[:80])
    work = _HAND_SWAP_RE.sub(" ", work)

    # 2) rotation events: >=90° = 1; ... then return/back = 2
    for m in _ANGLE_RE.finditer(work):
        tail = work[m.end():m.end() + 70]
        rm = _RETURN_RE.search(tail)
        count += 2 if rm else 1
        evidence.append((m.group(0) + (f" ... {rm.group(0)}" if rm else ""))[:80])
    work = _ANGLE_RE.sub(" ", work)

    # 3) explicit arrow / swap state chains (open -> closed -> open)
    arrows = _arrow_transition_count(work)
    if arrows:
        count += arrows
        evidence.append(f"arrow chain x{arrows}")
    work = _SWAP_RE.sub(" ", work)
    work = _ARROW_RE.sub(" ", work)

    # 4) open / close / shut event verbs ("the door opens, then closes")
    oc = [m.group(0) for m in _OPEN_CLOSE_RE.finditer(work)]
    if oc:
        count += len(oc)
        evidence.append("state-change verbs: " + ", ".join(oc[:5]))

    # 5) alternation wording (back and forth / 교대 / 왕복)
    alt = [m.group(0) for m in _ALTERNATE_RE.finditer(work)]
    if alt:
        count += 2 * len(alt)
        evidence.append("alternation: " + ", ".join(alt[:3]))

    return {"count": count, "evidence": evidence[:6]}


def _declared_transition_info(card: dict) -> dict:
    """Collect declared state transitions from a clip card (opt-in fields)."""
    declared = False
    evidence: list[str] = []
    seq_count = 0
    count_direct = 0

    def take_seq(value, label: str) -> None:
        nonlocal declared, seq_count
        if value in (None, "", [], {}):
            return
        n, ev = _count_transitions_value(value)
        declared = True
        if n > seq_count:
            seq_count = n
            if ev:
                evidence[:0] = [f"{label}: {e[:80]}" for e in ev[:2]]

    for key in _TRANSITION_COUNT_KEYS:
        val = card.get(key)
        if isinstance(val, bool):
            continue
        num = _as_number(val)
        if num is not None:
            declared = True
            count_direct = max(count_direct, int(num))
            evidence.append(f"{key}={val}")
    for key in _TRANSITION_SEQ_KEYS:
        take_seq(card.get(key), key)

    # nested mechanism / action_physics state declarations
    for holder_key in ("mechanism_state", "action_physics"):
        holder = card.get(holder_key)
        if not isinstance(holder, dict):
            continue
        ms = holder.get("mechanism_state")
        if not isinstance(ms, dict):
            ms = holder
        for key in ("state_sequence", "state_transitions", "transitions"):
            take_seq(ms.get(key), f"{holder_key}.{key}")

    hand = 0
    for key in _HAND_SWITCH_COUNT_KEYS:
        val = card.get(key)
        if isinstance(val, bool):
            if val:
                declared = True
                hand = max(hand, 2)
                evidence.append(f"{key}=true")
            continue
        num = _as_number(val)
        if num is not None:
            declared = True
            hand = max(hand, 2 if num >= 1 else 0)
            evidence.append(f"{key}={val}")
    for key in _HAND_SWITCH_FLAG_KEYS:
        if _truthy(card.get(key)):
            declared = True
            hand = max(hand, 2)
            evidence.append(f"{key}=true")
    for key in _HAND_SEQ_KEYS:
        val = card.get(key)
        if val in (None, "", [], {}):
            continue
        declared = True
        n, ev = _count_transitions_value(val)
        hand = max(hand, max(n, 2))
        evidence.extend(f"{key}: {e[:60]}" for e in ev[:2])

    rot = 0
    for key in _ROTATION_KEYS:
        val = card.get(key)
        if val in (None, "", [], {}):
            continue
        declared = True
        n, ev = _rotation_transition_count(val)
        if n > rot:
            rot = n
            evidence.extend(f"{key}: {e[:60]}" for e in ev[:2])

    seq_total = max(seq_count, count_direct)
    return {"declared": declared, "count": seq_total + hand + rot,
            "seq_count": seq_total, "hand": hand, "rotation": rot,
            "evidence": evidence[:6]}


def _keyframe_labels(value) -> list[str]:
    """Extract keyframe labels (A / B / C ...) from a split declaration."""
    if value is None or value is False:
        return []
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return []
        if _arrow_transition_count(s) or any(sep in s for sep in
                                             ("->", "→", "⇒", "↔")):
            parts = [p.strip() for p in re.split(
                r"(?:-->|->|=>|→|⇒|⟶|↔|⇄|⇆|<->)", s) if p.strip()]
            if len(parts) >= 2:
                return parts
        if "," in s:
            parts = [p.strip() for p in s.split(",") if p.strip()]
            if len(parts) >= 2:
                return parts
        return [s]
    if isinstance(value, (list, tuple)):
        labels: list[str] = []
        for i, item in enumerate(value):
            if isinstance(item, dict):
                lab = None
                for k in ("id", "label", "name", "keyframe", "letter"):
                    if item.get(k) not in (None, ""):
                        lab = str(item[k])
                        break
                labels.append(lab or f"K{i + 1}")
            elif isinstance(item, str) and item.strip():
                sub = _keyframe_labels(item)
                labels.extend(sub or [item.strip()])
        return labels
    if isinstance(value, dict):
        for k in ("keyframes", "frames", "steps", "labels", "sequence",
                  "split"):
            if k in value and isinstance(value[k], (list, tuple, dict, str)):
                return _keyframe_labels(value[k])
        keys = [str(k) for k in value.keys()]
        if keys and all(k not in _KF_DESC_FIELDS for k in keys):
            return keys
    return []


def _collect_split_details(value, out: dict, depth: int = 0) -> None:
    """Walk a keyframe split declaration: labels, durations, sources."""
    if depth > 4 or value is None or value is False:
        return
    if isinstance(value, str):
        labels = _keyframe_labels(value)
        if labels and not out["labels"]:
            out["labels"] = labels
        return
    if isinstance(value, (list, tuple)):
        if not out["labels"]:
            out["labels"] = _keyframe_labels(value)
        for item in value:
            if isinstance(item, dict):
                dur = None
                for k in ("duration_s", "duration", "length_s", "len_s",
                          "clip_s"):
                    if k in item:
                        dur = _as_number(item[k])
                        if dur is not None:
                            break
                if dur is not None:
                    out["durations"].append(dur)
                for k in ("source", "from", "anchor", "ref", "image", "path",
                          "seed", "chained_from", "chain_from", "start_image"):
                    v = item.get(k)
                    if isinstance(v, (str, dict, list, tuple)):
                        out["sources"].extend(_flatten_strings(v))
        return
    if isinstance(value, dict):
        container = None
        for k in ("keyframes", "frames", "steps", "labels", "sequence",
                  "split"):
            if k in value:
                container = value[k]
                break
        if container is not None:
            _collect_split_details(container, out, depth + 1)
        for k in _KEYFRAME_DURATION_KEYS + ("durations_s", "durations"):
            if k in value and value[k] not in (None, "", [], {}):
                out["durations"].extend(_as_float_list(value[k]))
        for k in ("source", "anchor", "keyframe_source"):
            v = value.get(k)
            if v not in (None, "", [], {}):
                out["sources"].extend(_flatten_strings(v))
        if container is None:
            keys = [str(k) for k in value.keys()]
            if keys and all(k not in _KF_DESC_FIELDS for k in keys):
                if not out["labels"]:
                    out["labels"] = keys
                for k in keys:
                    v = value[k]
                    if isinstance(v, dict):
                        _collect_split_details([v], out, depth + 1)
                    elif isinstance(v, (int, float)) and not isinstance(v, bool):
                        out["durations"].append(float(v))
        return


def _declared_keyframe_split(card: dict) -> dict:
    out: dict = {"declared": False, "labels": [], "durations": [],
                 "sources": []}
    for key in _KEYFRAME_SPLIT_KEYS:
        val = card.get(key)
        if val in (None, "", [], {}):
            continue
        out["declared"] = True
        _collect_split_details(val, out)
    for key in _KEYFRAME_DURATION_KEYS:
        val = card.get(key)
        if val in (None, "", [], {}):
            continue
        out["declared"] = True
        out["durations"].extend(_as_float_list(val))
    for key in _KEYFRAME_SOURCE_KEYS:
        val = card.get(key)
        if val in (None, "", [], {}):
            continue
        out["declared"] = True
        out["sources"].extend(_flatten_strings(val))
    # de-duplicate while keeping order
    for field in ("labels", "sources", "durations"):
        seen = []
        for item in out[field]:
            if item in seen:
                continue
            seen.append(item)
        out[field] = seen
    return out


def _source_kind(text) -> str:
    """Classify a keyframe-source string: prev video end / master anchor."""
    if not isinstance(text, str) or not text.strip():
        return "unknown"
    low = text.strip().lower()
    if any(tok in low for tok in _PREV_END_SOURCE_TOKENS) \
            or low in _PREV_END_EXACT:
        return "prev_end_frame"
    if any(tok in low for tok in _MASTER_ANCHOR_TOKENS):
        return "master_anchor"
    return "unknown"


def _check_mid_transition_keyframe_split(card: dict, text_keys, opts: dict):
    """2+ state transitions in one clip -> split into A -> B -> C stills."""
    opt_in = any(_truthy(opts.get(k)) for k in _MID_TRANSITION_OPTION_KEYS) \
        or _truthy(card.get("mid_transition_split"))
    decl = _declared_transition_info(card)
    split = _declared_keyframe_split(card)
    texts = _collect_prompt_text(card, text_keys)
    text = "\n".join(t for _k, t in texts)
    text_res = {"count": 0, "evidence": []}
    if opt_in and text:
        text_res = _text_transition_count(text)

    if not decl["declared"] and not split["declared"] and not (opt_in and text):
        return None  # skipped: not opted in (legacy behaviour unchanged)

    count = max(decl["count"], text_res["count"])
    evidence = (decl["evidence"] + text_res["evidence"])[:6]
    duration = None
    for k in _CLIP_DURATION_KEYS:
        v = _as_number(card.get(k))
        if v is not None:
            duration = v
            break
    long_take = duration is not None and duration >= _LONG_TAKE_S

    if count <= 0 and not split["declared"]:
        return []  # nothing transition-like declared / detected
    needs_split = count >= 2 or (count >= 1 and long_take)
    if not needs_split:
        return []  # 1 transition on a short clip: A (start) -> C (end) stills

    n_kf = len(split["labels"])
    dur_bad = [d for d in split["durations"]
               if d < _MIN_SPLIT_CLIP_S - 0.05 or d > _MAX_SPLIT_CLIP_S + 0.05]
    if split["declared"] and n_kf >= 3 and not dur_bad:
        return []  # already split into A -> B -> C with 1.5-2.5 s segments

    problems: list[str] = []
    if count >= 2:
        problems.append(f"{count} state transition(s) inside one clip")
    elif long_take:
        problems.append(
            f"single-action long take ({duration:g} s >= {_LONG_TAKE_S:g} s) "
            "with a state transition")
    if split["declared"]:
        if n_kf and n_kf < 3:
            problems.append(
                f"declared keyframe split has only {n_kf} keyframe(s) — "
                "A(start) -> B(mid) -> C(end) needs 3")
        if dur_bad:
            problems.append(
                "keyframe duration(s) outside 1.5-2.5 s: "
                + ", ".join(f"{d:g}s" for d in dur_bad))
    detail = (
        "; ".join(problems)
        + " — split into separate IMAGE keyframes A (start) -> B (mid) -> "
        "C (end), each a 1.5-2.5 s clip, and generate them in PARALLEL from "
        "the clean original master anchor (an anchor sheet + state), never by "
        "re-extracting the previous video's last frame. Practical note: "
        + _LONG_TAKE_TEMPO_NOTE + ".")
    return [{
        "rule": "mid_transition_keyframe_split",
        "detail": detail,
        "transitions": count,
        "transition_evidence": evidence,
        "recommended_clip_s": [_MIN_SPLIT_CLIP_S, _MAX_SPLIT_CLIP_S],
        "keyframes": ["A (start)", "B (mid)", "C (end)"],
        "long_take_s": duration if long_take else None,
        "practical_note": _LONG_TAKE_TEMPO_NOTE,
    }]


def _check_frame_chaining_drift_risk(card: dict, text_keys, opts: dict):
    """Forbid re-extracting the previous video's end frame as A/B/C."""
    opt_in = any(_truthy(opts.get(k)) for k in _MID_TRANSITION_OPTION_KEYS) \
        or _truthy(card.get("mid_transition_split"))
    decl = _declared_transition_info(card)
    split = _declared_keyframe_split(card)
    flags = [k for k in _FRAME_CHAINING_KEYS if _truthy(card.get(k))]

    kf_sources = list(split["sources"])
    for key in _KEYFRAME_SOURCE_KEYS:
        val = card.get(key)
        if val not in (None, "", [], {}):
            kf_sources.extend(_flatten_strings(val))
    kf_sources = list(dict.fromkeys(kf_sources))

    ref_sources: list[str] = []
    for key in ("seed_source", "start_frame_ref", "anchor_frame", "anchor",
                "master_anchor"):
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            ref_sources.append(val.strip())
        elif isinstance(val, (dict, list, tuple)):
            ref_sources.extend(_flatten_strings(val))
    ref_sources = list(dict.fromkeys(ref_sources))

    texts = _collect_prompt_text(card, text_keys)
    text = "\n".join(t for _k, t in texts)
    text_chain: list[str] = []
    text_trans = {"count": 0, "evidence": []}
    if opt_in and text:
        text_chain = [m.group(0).strip()[:80]
                      for m in _FRAME_CHAIN_TEXT_RE.finditer(text)]
        text_trans = _text_transition_count(text)

    ctx = (decl["declared"] or split["declared"] or bool(flags)
           or bool(kf_sources) or bool(text_chain)
           or text_trans["count"] >= 2)
    if not ctx:
        return None  # skipped: no transition / keyframe declaration

    chained = [s for s in kf_sources if _source_kind(s) == "prev_end_frame"]
    chained_refs = [s for s in ref_sources
                    if _source_kind(s) == "prev_end_frame"]
    if chained_refs and not (decl["count"] >= 1 or split["declared"]
                             or text_trans["count"] >= 1):
        chained_refs = []
    anchor_found = [s for s in kf_sources + ref_sources
                    if _source_kind(s) == "master_anchor"]

    problems: list[str] = []
    if flags:
        problems.append("frame chaining flag(s): " + ", ".join(flags))
    if chained:
        problems.append("keyframe source from a previous video end frame: "
                        + ", ".join(chained[:3]))
    if chained_refs:
        problems.append("start/seed reference is a previous video end frame: "
                        + ", ".join(chained_refs[:3]))
    if text_chain:
        problems.append("prompt asks to re-extract a video end frame: "
                        + "; ".join(text_chain[:3]))

    if problems:
        return [{
            "rule": "frame_chaining_drift_risk",
            "detail": (
                "chaining transition keyframes from a previous VIDEO end frame "
                "is forbidden — " + " | ".join(problems)
                + "; re-extracting the previous video's last frame as the next "
                "keyframe (A, B, C in series) drifts — face, lighting and "
                "sharpness degrade step by step"),
            "chaining_evidence": list(dict.fromkeys(
                flags + chained + chained_refs + text_chain))[:6],
        }]
    duration = None
    for k in _CLIP_DURATION_KEYS:
        v = _as_number(card.get(k))
        if v is not None:
            duration = v
            break
    long_take = duration is not None and duration >= _LONG_TAKE_S
    split_ctx = (decl["count"] >= 2 or text_trans["count"] >= 2
                 or split["declared"] or long_take)
    if not split_ctx:
        return []  # a single transition on a short clip: nothing to split
    if not anchor_found:
        return [{
            "rule": "frame_chaining_drift_risk",
            "detail": (
                "transition keyframes need a clean original master-anchor "
                "source — no anchor reference was declared for the A/B/C "
                "keyframes (declare keyframe_source, e.g. "
                "'master_anchor:anchors/lead_v5.png', or a per-keyframe "
                "source); generate A, B, C as clean still images in PARALLEL "
                "from the master anchor, never from the previous video's last "
                "frame"),
            "missing_master_anchor": True,
        }]
    return []


def _six_view_groups(text: str) -> list[str]:
    hits: list[str] = []
    for group in _SIX_VIEW_GROUPS:
        found = _match_terms(text, group)
        if found:
            hits.append(found[0])
    return hits


def _check_turnaround_in_video_prompt(card: dict, text_keys, opts: dict):
    """6-face turnaround belongs to the IMAGE anchor, not the video prompt."""
    declared_turnaround = any(
        card.get(k) not in (None, "", False, [], {})
        for k in _TURNAROUND_DECL_KEYS)
    opt_in = any(_truthy(opts.get(k)) for k in _TURNAROUND_OPTION_KEYS) \
        or _truthy(card.get("turnaround_separation"))
    if not declared_turnaround and not opt_in:
        return None  # skipped: not opted in (legacy behaviour unchanged)
    texts = _collect_prompt_text(card, text_keys)
    if not texts:
        return None  # skipped: no video prompt text on the card
    text = "\n".join(t for _k, t in texts)
    direct = [m.group(0).strip()
              for m in _TURNAROUND_DIRECT_RE.finditer(text)]
    groups = _six_view_groups(text)
    if not direct and len(groups) < 4:
        return []  # clean video prompt (turnaround kept in the image anchor)
    matched = direct[:4] + groups
    return [{
        "rule": "turnaround_in_video_prompt",
        "detail": (
            "six-face turnaround listed in the VIDEO prompt text ("
            + ", ".join(matched[:8])
            + ") — the top/bottom/left/right/front/back turnaround is an "
            "IMAGE anchor generation rule only: build the character/prop "
            "turnaround sheet with the image model, attach it as the "
            "anchor/start frame, and keep the video model's text prompt to "
            "motion + camera. Listing the six faces in the video prompt "
            "overloads the prompt and a 2D pixel-probability video model "
            "forgets it as soon as the wrist or door moves"),
        "matched": matched[:8],
        "views_found": groups,
        "turnaround_declared": declared_turnaround,
    }]


# ---------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------

# ---------------------------------------------------------------------
# DIRECTING HARD GATES (fail-closed errors) — Gates 2 / 3 / 4
#
#   Gate 2 directing_variety_gate : repeated_front_bust_angle,
#                                   missing_shot_purpose,
#                                   static_talking_head_loop
#   Gate 3 vfx_purpose_gate       : unmotivated_vfx_blocked,
#                                   vfx_token_contradicts_no_vfx
#   Gate 4 hangul_in_visual_prompt + character_name_label_risk
#   + uniform_viseme_timing (non-even syllable timing)
#
# The user's mandate: "차단게이트 무조건 박아야됨." — these are hard
# `error`s (pass/fail closed), never advisory warnings.  They run in
# `check_sequence_directing_gates(cuts)` (plan gate) and, per card, inside
# `check_clip_card` / `check_clip_cards` when options `directing_gates: true`
# is passed (legacy single-card behaviour is unchanged otherwise).
# ---------------------------------------------------------------------

def _clip_label(card: dict):
    for key in ("clip_id", "cut_id", "id", "shot_id", "cut"):
        if card.get(key) not in (None, ""):
            return str(card[key])
    return None


# ---- shared helpers -------------------------------------------------

def _as_cut_list_local(cuts) -> list:
    if isinstance(cuts, (str, Path)):
        p = Path(str(cuts))
        if not p.is_file():
            raise ValueError(f"cuts file not found: {cuts}")
        return _as_cut_list_local(json.loads(p.read_text(encoding="utf-8")))
    if isinstance(cuts, dict):
        for key in ("cuts", "cards", "cut_plan", "clips", "shots"):
            if isinstance(cuts.get(key), list):
                return cuts[key]
        raise ValueError("cuts dict needs a list under cuts/cards/cut_plan")
    if isinstance(cuts, (list, tuple)):
        return list(cuts)
    raise TypeError("cuts must be a list of cut dicts, a dict, or a JSON path")


def _opts_dict(options) -> dict:
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise TypeError("options must be a dict or None")
    return options


# ---- Gate 2a: missing_shot_purpose ----------------------------------

def _check_missing_shot_purpose(card: dict, opts: dict):
    missing = []
    if not _nonempty_str(card.get("shot_purpose")):
        missing.append("shot_purpose")
    if not _nonempty_str(card.get("camera_intent")):
        missing.append("camera_intent")
    if not missing:
        return []
    return [{
        "rule": "clip_missing_shot_purpose",
        "detail": ("shot purpose contract missing: " + ", ".join(missing)
                   + " — every cut must say why it exists (shot_purpose) and "
                   "what the camera is doing and why (camera_intent)"),
        "missing_fields": missing,
    }]


# ---- Gate 2b: static_talking_head_loop -------------------------------

_STATIC_MOTION_WORDS = (
    "static", "none", "still", "fixed", "locked", "no_motion", "nomotion",
    "no motion", "정지", "고정", "없음",
)
_TALKING_PROMPT_RE = re.compile(
    r"\bsing(?:s|ing)\b|\blip[-\s]?sync\s*(?::\s*)?on\b|"
    r"\bspeaks?\s+the\s+line\b|\btalking\b",
    re.I)


def _motion_intent(card: dict):
    for key in ("motion_intent", "character_motion_intent", "motion_mode"):
        val = _nonempty_str(card.get(key))
        if val:
            return val
    return None


def _is_static_motion(card: dict) -> bool:
    mi = _motion_intent(card)
    if mi is None:
        return False
    m = re.sub(r"[\s\-]+", "_", mi.strip().lower())
    for w in _STATIC_MOTION_WORDS:
        ww = re.sub(r"[\s\-]+", "_", w)
        if m == ww or ww in m:
            return True
    return False


def _is_talking_singing(card: dict, text_keys=()) -> bool:
    for key in ("has_dialogue", "lip_sync", "singing", "sing", "is_singing"):
        if _truthy(card.get(key)):
            return True
    lip = card.get("lip")
    if isinstance(lip, str) and lip.strip().lower() in (
            "on", "true", "yes", "1", "lip-sync", "sync"):
        return True
    for _key, text in _collect_prompt_text(card, text_keys or _TEXT_KEYS):
        if _TALKING_PROMPT_RE.search(text):
            return True
    return False


def _has_intentional_hold(card: dict) -> bool:
    return (_truthy(card.get("intentional_hold"))
            and bool(_nonempty_str(card.get("hold_reason"))))


def _is_static_talking_head(card: dict, text_keys=()) -> bool:
    if not _is_static_motion(card):
        return False
    if _has_intentional_hold(card):
        return False
    return _is_talking_singing(card, text_keys)


def _check_static_talking_head_loop(card: dict, text_keys, opts: dict):
    if not _is_static_talking_head(card, text_keys):
        return []
    return [{
        "rule": "clip_static_talking_head_loop",
        "detail": ("motion_intent is static/none on a talking/singing "
                   "character without an intentional dramatic hold "
                   "(intentional_hold: true + hold_reason) — give the cut "
                   "camera or body motion"),
        "motion_intent": _motion_intent(card),
    }]


# ---- Gate 2c: repeated_front_bust_angle (sequence level) -------------

_FRONT_ANGLE_ALIASES = frozenset((
    "front", "frontal", "front_facing", "front_on", "front_view",
    "eye_level", "eye_level_front", "straight_on", "straight_on_front",
    "centered_front", "centred_front",
))
_BUST_FRAMING_ALIASES = frozenset((
    "bust", "bust_shot", "head_shoulders", "head_and_shoulders",
    "medium_closeup", "medium_close_up", "mcu", "closeup", "close_up", "cu",
))
_FRAMING_TEXT_PATTERNS = (
    ("extreme_closeup", re.compile(
        r"\bextreme\s+close[-\s]?up\b|\bECU\b")),
    ("medium_closeup", re.compile(
        r"\bmedium\s+close[-\s]?up\b|\bMCU\b")),
    ("bust", re.compile(
        r"\bbust\s+shot\b|\bhead[-\s]and[-\s]shoulders\b")),
    ("closeup", re.compile(r"\bclose[-\s]?up\b")),
    ("medium", re.compile(
        r"\bmedium\s+shot\b|\bcowboy\s+shot\b")),
    ("wide", re.compile(
        r"\bwide\s+(?:shot|view|cinematic\s+view|establishing|frame)\b|"
        r"\bestablishing\s+shot\b|\bfull\s+shot\b|\blong\s+shot\b")),
)
_ANGLE_TEXT_PATTERNS = (
    ("front", re.compile(
        r"\bdirectly\s+toward\s+the\s+camera\b|\btoward\s+the\s+camera\b|"
        r"\bfacing\s+the\s+camera\b|\bfront[-\s]facing\b|\bstraight\s+on\b")),
    ("over_shoulder", re.compile(r"\bover[-\s]the[-\s]shoulder\b")),
    ("profile", re.compile(r"\bprofile\b|\bside\s+view\b")),
    ("back", re.compile(r"\bfrom\s+behind\b")),
    ("low_angle", re.compile(r"\blow[-\s]angle\b")),
    ("high_angle", re.compile(r"\bhigh[-\s]angle\b")),
)
_FRAMING_KEYS = ("framing", "shot_size", "shot_scale", "frame_size", "shot_framing")
_ANGLE_KEYS = ("angle", "camera_angle", "shot_angle", "camera_angle_deg")


def _norm_token(value):
    if not isinstance(value, str) or not value.strip():
        return None
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def _cut_angle_framing(card: dict, text_keys=()) -> dict:
    """(angle, framing) of one cut: declared fields first, then a
    conservative prompt-text fallback (only for clear phrases)."""
    angle_raw = None
    for key in _ANGLE_KEYS:
        angle_raw = _nonempty_str(card.get(key))
        if angle_raw:
            break
    framing_raw = None
    for key in _FRAMING_KEYS:
        framing_raw = _nonempty_str(card.get(key))
        if framing_raw:
            break
    source = "declared" if (angle_raw or framing_raw) else "text"
    angle = _norm_token(angle_raw) if angle_raw else None
    framing = _norm_token(framing_raw) if framing_raw else None
    if angle is None or framing is None:
        text = "\n".join(t for _k, t in _collect_prompt_text(card, text_keys or _TEXT_KEYS))
        if angle is None:
            for name, pat in _ANGLE_TEXT_PATTERNS:
                if pat.search(text):
                    angle = name
                    break
        if framing is None:
            for name, pat in _FRAMING_TEXT_PATTERNS:
                if pat.search(text):
                    framing = name
                    break
    return {"angle": angle, "framing": framing,
            "declared": bool(angle_raw or framing_raw),
            "text_fallback": (angle is not None or framing is not None)
                             and not (angle_raw or framing_raw)}


# ---- Gate 3: vfx_purpose_gate (NO math/weight heuristic) -------------

VFX_PURPOSE_FIELDS = ("vfx_purpose", "vfx_source", "vfx_target")

VFX_PURPOSE_PATTERNS = (
    ("lens flare", re.compile(r"\blens\s+flares?\b", re.I)),
    ("golden flare", re.compile(r"\bgolden\s+flares?\b", re.I)),
    ("rim glow", re.compile(r"\brim\s+glow(?:s|ing)?\b", re.I)),
    ("flare", re.compile(r"\bflares?\b|\bflared\b|\bflaring\b", re.I)),
    ("glow", re.compile(r"\bglow(?:s|ing|ed)?\b", re.I)),
    ("spark", re.compile(r"\bsparks?\b|\bsparkl(?:e|es|ed)\b", re.I)),
    ("burst", re.compile(r"\bbursts?\b|\bbursting\b", re.I)),
    ("shockwave", re.compile(r"\bshock\s?wave\b", re.I)),
    ("particles", re.compile(r"\bparticles?\b|\bparticulate\b", re.I)),
    ("aura", re.compile(r"\bauras?\b", re.I)),
    ("bloom", re.compile(r"\bblooms?\b|\bblooming\b", re.I)),
    ("magic", re.compile(r"\bmagic(?:al)?\b", re.I)),
    ("energy", re.compile(r"\benergy\b|\benergies\b", re.I)),
    ("beam", re.compile(r"\bbeams?\b", re.I)),
    ("플레어", re.compile(r"플레어")),
    ("글로우", re.compile(r"글로우")),
    ("스파크", re.compile(r"스파크")),
    ("파티클", re.compile(r"파티클")),
    ("오라", re.compile(r"오라")),
    ("발광", re.compile(r"발광")),
    ("충격파", re.compile(r"충격파")),
    ("빛무리", re.compile(r"빛무리")),
    ("빛줄기", re.compile(r"빛줄기")),
    ("이펙트", re.compile(r"이펙트")),
    ("특수효과", re.compile(r"특수효과")),
    ("마법", re.compile(r"마법")),
    ("에너지", re.compile(r"에너지")),
)
# benign normal words masked before the VFX scan (never effects)
_VFX_BENIGN_PHRASES = (
    "light bulb", "light bulbs", "lightbulb", "피부", "피격", "피해",
)


def _mask_benign_vfx(text: str) -> str:
    out = text
    for phrase in _VFX_BENIGN_PHRASES:
        out = re.sub(re.escape(phrase), " ", out, flags=re.I)
    return out


def _scan_vfx_tokens(text: str) -> dict:
    masked = _mask_benign_vfx(text)
    hits: dict[str, int] = {}
    for name, pat in VFX_PURPOSE_PATTERNS:
        n = len(pat.findall(masked))
        if n:
            hits[name] = n
    return hits


def _vfx_contract_values(card: dict) -> dict:
    contract = card.get("vfx_contract")
    if not isinstance(contract, dict):
        contract = {}
    out = {}
    for field, short in (("vfx_purpose", "purpose"),
                         ("vfx_source", "source"),
                         ("vfx_target", "target")):
        val = card.get(field)
        if not _nonempty_str(val):
            val = contract.get(field) or contract.get(short)
        out[field] = _nonempty_str(val)
    return out


def _check_vfx_purpose_gate(card: dict, text_keys, opts: dict):
    texts = _collect_prompt_text(card, text_keys)
    total: dict[str, int] = {}
    snippets: list[str] = []
    for _key, text in texts:
        hits = _scan_vfx_tokens(text)
        for name, n in hits.items():
            total[name] = total.get(name, 0) + n
        if hits and len(snippets) < 4:
            for name, pat in VFX_PURPOSE_PATTERNS:
                if name in hits:
                    m = pat.search(_mask_benign_vfx(text))
                    if m:
                        s = max(0, m.start() - 30)
                        e = min(len(text), m.end() + 30)
                        sn = text[s:e].replace("\n", " ")
                        if sn not in snippets:
                            snippets.append(sn)
                    break
    no_vfx = _truthy(card.get("no_vfx"))
    if total and no_vfx:
        return [{
            "rule": "clip_vfx_token_contradicts_no_vfx",
            "detail": ("no_vfx: true contradicts the visual prompt — VFX "
                       "tokens found: " + ", ".join(sorted(total))),
            "vfx_tokens": total, "snippets": snippets,
        }]
    if not total:
        return []
    contract = _vfx_contract_values(card)
    missing = [f for f in VFX_PURPOSE_FIELDS if not contract.get(f)]
    if not missing:
        return []
    return [{
        "rule": "clip_unmotivated_vfx_blocked",
        "detail": ("VFX/effect token(s) in the visual prompt without the "
                   "3-field scenario contract — tokens: "
                   + ", ".join(f"{k} x{v}" for k, v in sorted(total.items()))
                   + "; missing: " + ", ".join(missing)),
        "vfx_tokens": total,
        "missing_fields": missing,
        "snippets": snippets,
    }]


# ---- Gate 4a: raw_hangul_in_visual_prompt ----------------------------

HANGUL_PROMPT_RE = re.compile(r"[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]+")


def _check_hangul_in_visual_prompt(card: dict, text_keys, opts: dict):
    if _truthy(card.get("allow_text_in_frame")):
        return []
    hit_fields = []
    snippets: list[str] = []
    total = 0
    for key, text in _collect_prompt_text(card, text_keys):
        matches = list(HANGUL_PROMPT_RE.finditer(text))
        if not matches:
            continue
        hit_fields.append(key)
        total += len(matches)
        for m in matches[:4]:
            s = max(0, m.start() - 16)
            e = min(len(text), m.end() + 16)
            sn = text[s:e].replace("\n", " ")
            if sn not in snippets:
                snippets.append(sn)
    if not total:
        return []
    return [{
        "rule": "clip_raw_hangul_in_visual_prompt",
        "detail": ("raw Hangul found in the visual generation prompt "
                   f"({total} match(es) in {', '.join(hit_fields)}) — the "
                   "video model renders floating gibberish text; convert the "
                   "lyric to English mouth-shape viseme descriptions with "
                   "hangul_visemes.py instead"),
        "matches": total, "fields": hit_fields, "snippets": snippets[:5],
    }]


# ---- Gate 4b: character_name_label_risk ------------------------------

_NAME_LABEL_RE = re.compile(
    r"(?:^|[.!?]\s+)([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){0,2})\s*:")
_PAREN_NAME_RE = re.compile(
    r"\(([A-Z][A-Za-z'’\-]+\s+[A-Z][A-Za-z'’\-]+)\)")
_NAME_LABEL_EXCLUDE_WORDS = frozenset((
    "scene", "lighting", "audio", "style", "camera", "composition", "mood",
    "action", "subject", "character", "setting", "shot", "note", "notes",
    "prompt", "wardrobe", "time", "location", "background", "foreground",
    "lens", "format", "aspect", "motion", "expression", "title",
    "transition", "music", "sound", "sfx", "vfx", "duration", "resolution",
    "lip", "sync", "off", "on", "voice", "language", "text", "subtitle",
    "speaker", "dialogue", "lyric", "lyrics", "tempo", "rhythm", "color",
    "colour", "grade", "palette", "frame", "framing", "angle", "focus",
    "depth", "output", "input", "reference", "references", "visual",
))


def _declared_character_names(card: dict, opts: dict) -> list[str]:
    names: list[str] = []

    def add(v):
        if isinstance(v, str) and v.strip():
            names.append(v.strip())
        elif isinstance(v, (list, tuple)):
            for item in v:
                add(item)
        elif isinstance(v, dict):
            for key in ("name", "display_name", "label"):
                if isinstance(v.get(key), str) and v[key].strip():
                    names.append(v[key].strip())

    for src in (opts.get("character_names"), card.get("character_names"),
                card.get("cast_names"), card.get("cast_display_names")):
        add(src)
    return names


def _check_character_name_label_risk(card: dict, text_keys, opts: dict):
    names = _declared_character_names(card, opts)
    labels: list[str] = []
    snippets: list[str] = []
    for _key, text in _collect_prompt_text(card, text_keys):
        for nm in names:
            if nm and nm.lower() in text.lower() and nm not in labels:
                labels.append(nm)
                idx = text.lower().find(nm.lower())
                snippets.append(text[max(0, idx - 24):idx + len(nm) + 24].replace("\n", " "))
        for m in _NAME_LABEL_RE.finditer(text):
            label = m.group(1).strip()
            words = [w.lower() for w in re.split(r"\s+", label)]
            if any(w in _NAME_LABEL_EXCLUDE_WORDS for w in words):
                continue
            # single generic capitalized word + colon is too ambiguous
            # unless it is a declared character name
            if label not in labels:
                labels.append(label)
            snippets.append(text[max(0, m.start(1) - 24):m.end(1) + 24].replace("\n", " "))
        for m in _PAREN_NAME_RE.finditer(text):
            label = m.group(1).strip()
            if label not in labels:
                labels.append(label)
            snippets.append(text[max(0, m.start() - 12):m.end() + 12].replace("\n", " "))
    if not labels:
        return []
    return [{
        "rule": "clip_character_name_label_risk",
        "detail": ("character display-name label(s) in the visual prompt: "
                   + ", ".join(f"'{x}'" for x in labels[:6])
                   + " — the video model renders them as floating on-screen "
                   "text; use the registered cast_id + appearance description"),
        "labels": labels[:12], "snippets": snippets[:5],
    }]


# ---- Gate 4c / timing: uniform_viseme_timing -------------------------

def _hangul_syllable_count(text: str) -> int:
    return sum(1 for ch in text if 0xAC00 <= ord(ch) <= 0xD7A3)


def _has_syllable_timings(card: dict) -> bool:
    for key in ("syllable_timings", "syllable_timing", "viseme_timings"):
        val = card.get(key)
        if isinstance(val, (list, tuple)) and len(val) > 0:
            return True
    return False


def _check_uniform_viseme_timing(card: dict, text_keys, opts: dict):
    if _truthy(card.get("allow_uniform_viseme")):
        return []
    if not _is_talking_singing(card, text_keys):
        return []
    if _has_syllable_timings(card):
        return []
    lyric = card.get("lyric")
    if not isinstance(lyric, str) or not lyric.strip():
        lyric = "\n".join(t for _k, t in _collect_prompt_text(card, text_keys or _TEXT_KEYS))
    n = _hangul_syllable_count(lyric or "")
    timing_mode = _nonempty_str(card.get("timing_mode"))
    flagged = n >= 4 or (timing_mode or "").lower() == "uniform_estimate"
    if not flagged:
        return []
    return [{
        "rule": "clip_uniform_viseme_timing",
        "detail": (f"singing/lip-sync cut with {n} Hangul syllables uses "
                   "evenly-divided (uniform_estimate) viseme timing and "
                   "declares no syllable_timings — held vowels and fast "
                   "pickup syllables will be out of beat"),
        "syllable_count": n,
    }]


# ---- GATE 5: strict pre-generation declaration contract -------------
# full_v5 evidence (2026-12-26): the 42-cut plan declared none of
# shot_purpose / entity_lock / appearance_prop_flow / playback_speed_x /
# handle_overlap — 5 required fields x 42 cuts with nothing declared, so
# the paid generator silently used its own defaults.  Before any Flow credit
# is spent every cut must explicitly declare all five; missing, vague or
# out-of-contract values are hard errors with a concrete per-field fix.

PREGEN_DECLARATION_FIELDS = (
    "shot_purpose", "entity_lock", "appearance_prop_flow",
    "playback_speed_x", "handle_overlap",
)

_PRE_DECL_VAGUE = frozenset((
    "", "-", "--", "---", "?", "??", "???", "...", "…", ".", "/",
    "n/a", "na", "n.a.", "n.a", "tbd", "tba", "todo", "fixme",
    "pending", "none", "null", "nil", "nan", "any", "anything",
    "whatever", "unknown", "unset", "unspecified", "default", "auto",
    "automatic", "same", "same as above", "as above", "see above",
    "see above.", "ditto", "x", "xx", "xxx", "yes", "no", "true",
    "false", "ok", "okay", "test", "sample", "example", "misc",
    "etc", "etc.", "later", "soon", "기타", "미정", "추후",
    "추후결정", "추후 결정", "아무거나", "대충", "위와같음", "위와 같음",
    "동일", "상동", "같음", "자동", "기본값", "확인필요", "확인 필요",
    "나중에", "없음", "미상", "불명", "그냥",
))

_SHOT_PURPOSE_FIX = (
    "write one concrete sentence saying WHY this cut exists in the story — "
    "e.g. shot_purpose: 'establish the rainy street and the hero's "
    "hesitation before he pushes the cafe door'"
)
_ENTITY_LOCK_FIX = (
    "name the locked world anchor for this cut — e.g. entity_lock: "
    "'prev_end_frame:r01' (previous cut's end frame), 'anchor:lead_v5.png' "
    "(canonical cast anchor) or a non-empty object like {\"anchor\": "
    "\"prev_end_frame:r01\", \"entities\": [\"cast_1\"], \"world_anchor\": "
    "\"street_crossing_v5\"}"
)
_APPEARANCE_FLOW_FIX = (
    "declare the planned appearance/prop flow — appearance_prop_flow: "
    "{'mode': 'cumulative_damage', 'changes': ['rain sheen on blazer "
    "shoulders and hair']} or {'mode': 'intentional_transform', 'changes': "
    "[...]} or {'mode': 'unchanged'}; never leave it empty or a placeholder"
)
_SPEED_FIX = (
    "set playback_speed_x to a number in 1.0–1.35× (default 1.25–1.30×), "
    "e.g. playback_speed_x: 1.25 — below 1.0× needs intentional_slowmo: "
    "true, above 1.35× needs intentional_fast_forward: true or "
    "speed_ramp_effect: true"
)
_HANDLE_OVERLAP_FIX = (
    "declare handle_overlap for this cut — false (anchor/still cut, no "
    "handle) or {'enabled': true, 'overlap_s': 2.5, 'in_s': 2.5, 'k': 1.0, "
    "'match_mode': 'hard_cut_at_match', 'seed_from': '<prev_cut_id>'} with "
    "overlap_s in 2.0–3.0s, k 1.000, and seed_source 'overlap:<prev>@f<n>'"
)

_APPEARANCE_MODE_ALIASES = {
    "cumulative_damage": "cumulative_damage", "cumulative": "cumulative_damage",
    "damage": "cumulative_damage", "누적_손상": "cumulative_damage",
    "누적손상": "cumulative_damage", "누적_변화": "cumulative_damage",
    "누적변화": "cumulative_damage",
    "intentional_transform": "intentional_transform",
    "transform": "intentional_transform",
    "transformation": "intentional_transform",
    "의도된_변형": "intentional_transform",
    "의도적_변형": "intentional_transform",
    "의도한_변형": "intentional_transform",
    "unchanged": "unchanged", "no_change": "unchanged",
    "nochange": "unchanged", "none": "unchanged", "locked": "unchanged",
    "keep": "unchanged", "변화_없음": "unchanged", "변화없음": "unchanged",
}
_APPEARANCE_DETAIL_KEYS = ("changes", "change", "items", "detail", "details",
                           "note", "description", "delta", "summary")
_APPEARANCE_MODES = ("cumulative_damage", "intentional_transform",
                     "unchanged")

_HANDLE_OVERLAP_ENABLED_WORDS = frozenset((
    "overlap", "handle_overlap", "enabled", "on", "true", "yes",
))
_HANDLE_OVERLAP_DISABLED_WORDS = frozenset((
    "none", "off", "disabled", "false", "no", "anchor", "anchor_reset",
    "hard_cut", "no_overlap", "reset",
))
_HANDLE_OVERLAP_MATCH_MODES = ("hard_cut_at_match",
                               "angle_cut_or_whip_fallback")
_HANDLE_OVERLAP_MIN_S = 2.0
_HANDLE_OVERLAP_MAX_S = 3.0
_HANDLE_OVERLAP_FIXED_K = 1.0

_SEED_SOURCE_KEYS = ("seed_source", "seed_type", "seed_kind", "seed_from",
                     "seed_anchor", "seed")
_SEED_OVERLAP_KEYS = ("seed_overlap", "overlap_seed", "is_overlap_seed",
                      "overlap_from")
_SEED_ANCHOR_KEYS = ("cast_seed", "seed_cast_id")
_OVERLAP_SEED_HEADS = ("overlap", "overlap_seed", "overlap-frame",
                       "overlap_frame", "prev_end", "prev_end_frame", "prev")
_ANCHOR_SEED_HEADS = ("still", "anchor", "cast", "cast_id", "cast-anchor",
                      "cast_anchor", "anchor_cast")


def _is_vague_text(value) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip().lower()
    return s in _PRE_DECL_VAGUE or len(s) < 2


def _meaningful_text(value, min_len: int = 2) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip()
    if len(s) < min_len:
        return False
    return s.lower() not in _PRE_DECL_VAGUE


def _decl_cand(rule: str, field: str, detail: str, fix: str, **extra) -> dict:
    cand = {"rule": rule, "field": field, "detail": detail, "fix": fix}
    cand.update(extra)
    return cand


def _decl_shot_purpose(card: dict) -> list:
    val = card.get("shot_purpose")
    if val is None or (isinstance(val, str) and not val.strip()):
        return [_decl_cand(
            "clip_pregen_declaration_missing", "shot_purpose",
            "pre-generation declaration missing 'shot_purpose' — the plan "
            "must say why this cut exists before any paid call",
            _SHOT_PURPOSE_FIX)]
    if not isinstance(val, str):
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "shot_purpose",
            f"shot_purpose must be a sentence string, got {type(val).__name__}",
            _SHOT_PURPOSE_FIX)]
    s = val.strip()
    words = [w for w in re.split(r"\s+", s) if w]
    if _is_vague_text(s) or len(s.replace(" ", "")) < 6 or len(words) < 3:
        return [_decl_cand(
            "clip_pregen_declaration_vague", "shot_purpose",
            f"shot_purpose '{s}' is vague/too short — it must say why this "
            "cut exists (at least a 3-word concrete phrase)",
            _SHOT_PURPOSE_FIX)]
    return []


def _decl_entity_lock(card: dict) -> list:
    key, val = _present_value(card, _ENTITY_LOCK_KEYS)
    if key is None:
        return [_decl_cand(
            "clip_pregen_declaration_missing", "entity_lock",
            "pre-generation declaration missing 'entity_lock' — the locked "
            "world anchor (space/time/position/appearance flow) must be "
            "named before generation",
            _ENTITY_LOCK_FIX)]
    extra = {} if key == "entity_lock" else {"matched_key": key}
    if isinstance(val, bool):
        return [_decl_cand(
            "clip_pregen_declaration_vague", "entity_lock",
            f"entity_lock ({key}) is a bare boolean — true names no anchor",
            _ENTITY_LOCK_FIX, **extra)]
    if isinstance(val, str):
        s = val.strip()
        if _is_vague_text(s) or len(s) < 3 or re.fullmatch(r"[\d\W_]+", s):
            return [_decl_cand(
                "clip_pregen_declaration_vague", "entity_lock",
                f"entity_lock ({key}) value '{s}' names no anchor reference",
                _ENTITY_LOCK_FIX, **extra)]
        return []
    if isinstance(val, (list, tuple)):
        if not any(_meaningful_text(x, 3) for x in val):
            return [_decl_cand(
                "clip_pregen_declaration_vague", "entity_lock",
                "entity_lock list has no meaningful anchor reference",
                _ENTITY_LOCK_FIX, **extra)]
        return []
    if isinstance(val, dict):
        for v in val.values():
            if isinstance(v, str) and _meaningful_text(v, 2):
                return []
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return []
            if isinstance(v, (list, tuple)) and any(
                    _meaningful_text(x, 2) for x in v):
                return []
        return [_decl_cand(
            "clip_pregen_declaration_vague", "entity_lock",
            f"entity_lock object ({key}) has no concrete anchor value — "
            "empty or placeholder values only",
            _ENTITY_LOCK_FIX, **extra)]
    return [_decl_cand(
        "clip_pregen_declaration_invalid", "entity_lock",
        f"entity_lock must be a string, list or object, got "
        f"{type(val).__name__}", _ENTITY_LOCK_FIX, **extra)]


def _normalize_flow_mode(value):
    if not isinstance(value, str):
        return None
    key = re.sub(r"[\s\-]+", "_", value.strip().lower())
    return _APPEARANCE_MODE_ALIASES.get(key)


def _flow_detail_ok(value) -> bool:
    if isinstance(value, str):
        return _meaningful_text(value, 2) and len(value.strip()) >= 3
    if isinstance(value, (list, tuple)):
        return any(_meaningful_text(x, 2) for x in value)
    if isinstance(value, dict):
        return any(_flow_detail_ok(v) for v in value.values())
    return False


def _decl_appearance_prop_flow(card: dict) -> list:
    key, val = _present_value(card, _APPEARANCE_PROP_FLOW_KEYS)
    if key is None:
        return [_decl_cand(
            "clip_pregen_declaration_missing", "appearance_prop_flow",
            "pre-generation declaration missing 'appearance_prop_flow' — "
            "planned appearance/prop change must be declared upfront "
            "(cumulative_damage | intentional_transform | unchanged)",
            _APPEARANCE_FLOW_FIX)]
    extra = {} if key == "appearance_prop_flow" else {"matched_key": key}
    if isinstance(val, str):
        mode = _normalize_flow_mode(val)
        if mode is None:
            rule = ("clip_pregen_declaration_vague" if _is_vague_text(val)
                    else "clip_pregen_declaration_invalid")
            return [_decl_cand(
                rule, "appearance_prop_flow",
                f"appearance_prop_flow '{val}' is not a declared mode — use "
                "cumulative_damage, intentional_transform or unchanged",
                _APPEARANCE_FLOW_FIX, **extra)]
        if mode != "unchanged":
            return [_decl_cand(
                "clip_pregen_declaration_invalid", "appearance_prop_flow",
                f"appearance_prop_flow mode '{mode}' must say what changes — "
                "use {'mode': '%s', 'changes': [...]}" % mode,
                _APPEARANCE_FLOW_FIX, **extra)]
        return []
    if isinstance(val, dict):
        mode_raw = None
        for mk in ("mode", "type", "kind"):
            if val.get(mk) not in (None, ""):
                mode_raw = val.get(mk)
                break
        if mode_raw is None:
            return [_decl_cand(
                "clip_pregen_declaration_vague", "appearance_prop_flow",
                "appearance_prop_flow object does not name a mode — add "
                "mode: cumulative_damage | intentional_transform | unchanged",
                _APPEARANCE_FLOW_FIX, **extra)]
        mode = _normalize_flow_mode(mode_raw if isinstance(mode_raw, str)
                                    else None)
        if mode is None:
            rule = ("clip_pregen_declaration_vague"
                    if _is_vague_text(str(mode_raw))
                    else "clip_pregen_declaration_invalid")
            return [_decl_cand(
                rule, "appearance_prop_flow",
                f"appearance_prop_flow.mode '{mode_raw}' is not a declared "
                "mode — use cumulative_damage, intentional_transform or "
                "unchanged", _APPEARANCE_FLOW_FIX, **extra)]
        if mode != "unchanged":
            detail = None
            for dk in _APPEARANCE_DETAIL_KEYS:
                if val.get(dk) not in (None, "", [], {}):
                    detail = val.get(dk)
                    break
            if not _flow_detail_ok(detail):
                return [_decl_cand(
                    "clip_pregen_declaration_invalid", "appearance_prop_flow",
                    f"appearance_prop_flow mode '{mode}' needs a non-empty "
                    "'changes' — name what accumulates/changes (e.g. "
                    "changes: ['rain sheen on blazer shoulders and hair'])",
                    _APPEARANCE_FLOW_FIX, **extra)]
        return []
    return [_decl_cand(
        "clip_pregen_declaration_invalid", "appearance_prop_flow",
        f"appearance_prop_flow must be a mode string or object, got "
        f"{type(val).__name__}", _APPEARANCE_FLOW_FIX, **extra)]


def _decl_playback_speed(card: dict) -> list:
    key, val = _present_value(card, _SPEED_KEYS)
    if key is None:
        return [_decl_cand(
            "clip_pregen_declaration_missing", "playback_speed_x",
            "pre-generation declaration missing 'playback_speed_x' — the "
            "playback speed must be declared explicitly (1.0–1.35×, "
            "default 1.25–1.30×)", _SPEED_FIX)]
    extra = {} if key == "playback_speed_x" else {"matched_key": key}
    if isinstance(val, bool):
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "playback_speed_x",
            "playback_speed_x must be a number (1.0–1.35×), got boolean",
            _SPEED_FIX, **extra)]
    if isinstance(val, str) and _is_vague_text(val):
        return [_decl_cand(
            "clip_pregen_declaration_vague", "playback_speed_x",
            f"playback_speed_x '{val}' is a placeholder — write the number",
            _SPEED_FIX, **extra)]
    speed = _as_number(val)
    if speed is None:
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "playback_speed_x",
            f"playback_speed_x '{val}' is not a number (use 1.25 etc.)",
            _SPEED_FIX, **extra)]
    if speed <= 0:
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "playback_speed_x",
            f"playback_speed_x={speed:g}× is not a positive playback speed",
            _SPEED_FIX, **extra)]
    if speed < _ACTION_SPEED_MIN and not any(
            _truthy(card.get(k)) for k in _INTENTIONAL_SLOWMO_KEYS):
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "playback_speed_x",
            f"playback_speed_x={speed:g}× is below 1.0× without "
            "intentional_slowmo: true — natural playback is 1.0–1.35×",
            _SPEED_FIX, **extra)]
    if speed > _ACTION_SPEED_NATURAL_MAX and not any(
            _truthy(card.get(k)) for k in
            _INTENTIONAL_FAST_FORWARD_KEYS + _SPEED_RAMP_KEYS):
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "playback_speed_x",
            f"playback_speed_x={speed:g}× exceeds 1.35× (global fast-forward) "
            "without intentional_fast_forward / speed_ramp_effect",
            _SPEED_FIX, **extra)]
    return []


def _seed_kind_of_value(value):
    if isinstance(value, (list, tuple)) and value:
        return _seed_kind_of_value(value[0])
    if isinstance(value, dict):
        for k in ("kind", "type", "seed_kind", "seed_type", "source"):
            if value.get(k):
                return _seed_kind_of_value(value[k])
        return None
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if not s:
        return None
    head = s.split(":", 1)[0].split("/", 1)[0].strip()
    if head in _OVERLAP_SEED_HEADS or "overlap" in head:
        return "overlap"
    if head in _ANCHOR_SEED_HEADS:
        return "anchor"
    if head in ("reused", "reuse", "pilot", "external"):
        return "reused"
    return "other"


def _cut_seed_kind(card: dict):
    """Provenance of one cut's seed (overlap | anchor | reused | other)."""
    for key in _SEED_SOURCE_KEYS:
        val = card.get(key)
        if val in (None, "", []):
            continue
        kind = _seed_kind_of_value(val)
        if kind:
            return kind
    for key in _SEED_OVERLAP_KEYS:
        if _truthy(card.get(key)):
            return "overlap"
    for key in _SEED_ANCHOR_KEYS:
        if card.get(key):
            return "anchor"
    return None


def _decl_handle_overlap(card: dict) -> list:
    if "handle_overlap" not in card:
        return [_decl_cand(
            "clip_pregen_declaration_missing", "handle_overlap",
            "pre-generation declaration missing 'handle_overlap' — say "
            "whether this cut chains from the previous cut's handle frame "
            "(cut_out - 2.5s) or resets to a cast anchor",
            _HANDLE_OVERLAP_FIX)]
    val = card.get("handle_overlap")
    if val is None or (isinstance(val, str) and not val.strip()) or (
            isinstance(val, (dict, list, tuple)) and not val):
        return [_decl_cand(
            "clip_pregen_declaration_missing", "handle_overlap",
            "handle_overlap is empty — declare false (anchor cut) or "
            "'overlap' / {'enabled': true, 'overlap_s': 2.5, 'k': 1.0}",
            _HANDLE_OVERLAP_FIX)]
    enabled = None
    out: list = []
    if isinstance(val, bool):
        enabled = val
    elif isinstance(val, str):
        norm = re.sub(r"[\s\-]+", "_", val.strip().lower())
        if norm in _HANDLE_OVERLAP_ENABLED_WORDS:
            enabled = True
        elif norm in _HANDLE_OVERLAP_DISABLED_WORDS:
            enabled = False
        elif norm in _HANDLE_OVERLAP_MATCH_MODES:
            enabled = True
        else:
            rule = ("clip_pregen_declaration_vague" if _is_vague_text(val)
                    else "clip_pregen_declaration_invalid")
            return [_decl_cand(
                rule, "handle_overlap",
                f"handle_overlap '{val}' is not a declaration — use false / "
                "'overlap' / {'enabled': true, 'overlap_s': 2.5, 'k': 1.0, "
                "'match_mode': 'hard_cut_at_match'}", _HANDLE_OVERLAP_FIX)]
    elif isinstance(val, dict):
        mode_tok = val.get("mode") or val.get("type") or val.get("kind")
        if "enabled" in val:
            ev = val.get("enabled")
            if isinstance(ev, bool):
                enabled = ev
            elif isinstance(ev, str) and ev.strip().lower() in (
                    "true", "yes", "on", "enabled"):
                enabled = True
            elif isinstance(ev, str) and ev.strip().lower() in (
                    "false", "no", "off", "disabled"):
                enabled = False
            else:
                out.append(_decl_cand(
                    "clip_pregen_declaration_vague", "handle_overlap",
                    f"handle_overlap.enabled '{ev}' is not a boolean",
                    _HANDLE_OVERLAP_FIX))
        elif mode_tok is not None:
            nt = re.sub(r"[\s\-]+", "_", str(mode_tok).strip().lower())
            if nt in _HANDLE_OVERLAP_ENABLED_WORDS:
                enabled = True
            elif nt in _HANDLE_OVERLAP_DISABLED_WORDS:
                enabled = False
            elif nt in _HANDLE_OVERLAP_MATCH_MODES:
                enabled = True
            else:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.mode '{mode_tok}' is unknown — use "
                    "enabled/disabled or hard_cut_at_match / "
                    "angle_cut_or_whip_fallback", _HANDLE_OVERLAP_FIX))
        elif any(k in val for k in ("overlap_s", "handle_s", "in_s")):
            enabled = True
        else:
            out.append(_decl_cand(
                "clip_pregen_declaration_vague", "handle_overlap",
                "handle_overlap object does not say enabled or mode — add "
                "enabled: true|false", _HANDLE_OVERLAP_FIX))
        for okey in ("overlap_s", "handle_s", "in_s"):
            if okey not in val or val[okey] is None:
                continue
            ov = val[okey]
            if isinstance(ov, str) and _is_vague_text(ov):
                out.append(_decl_cand(
                    "clip_pregen_declaration_vague", "handle_overlap",
                    f"handle_overlap.{okey} '{ov}' is a placeholder — write "
                    "the seconds (2.0–3.0)", _HANDLE_OVERLAP_FIX))
                continue
            num = None if isinstance(ov, bool) else _as_number(ov)
            if num is None:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.{okey} '{ov}' is not a number of seconds",
                    _HANDLE_OVERLAP_FIX))
            elif num < _HANDLE_OVERLAP_MIN_S - 1e-9 or \
                    num > _HANDLE_OVERLAP_MAX_S + 1e-9:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.{okey}={num:g}s is outside the "
                    "2.0–3.0s handle window (default 2.5s)",
                    _HANDLE_OVERLAP_FIX))
        for kkey in ("k", "speed_k", "playback_k", "rate"):
            if kkey not in val or val[kkey] is None:
                continue
            kv = val[kkey]
            num = None if isinstance(kv, bool) else _as_number(kv)
            if num is None:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.{kkey} '{kv}' is not a number",
                    _HANDLE_OVERLAP_FIX))
            elif abs(num - _HANDLE_OVERLAP_FIXED_K) > 1e-6:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.{kkey}={num:g} — k must stay 1.000 "
                    "(speed warp is rejected for handle overlap)",
                    _HANDLE_OVERLAP_FIX))
            break
        for mkey in ("match_mode", "landing", "fallback"):
            if mkey not in val or val[mkey] is None:
                continue
            mv = re.sub(r"[\s\-]+", "_", str(val[mkey]).strip().lower())
            if mv not in _HANDLE_OVERLAP_MATCH_MODES:
                out.append(_decl_cand(
                    "clip_pregen_declaration_invalid", "handle_overlap",
                    f"handle_overlap.{mkey} '{val[mkey]}' is not a match "
                    "mode — use hard_cut_at_match or "
                    "angle_cut_or_whip_fallback", _HANDLE_OVERLAP_FIX))
            break
        for skey in ("seed_from", "from"):
            if skey not in val or val[skey] is None:
                continue
            if not _meaningful_text(val[skey], 2):
                out.append(_decl_cand(
                    "clip_pregen_declaration_vague", "handle_overlap",
                    f"handle_overlap.{skey} '{val[skey]}' does not name the "
                    "previous cut", _HANDLE_OVERLAP_FIX))
            break
    else:
        return [_decl_cand(
            "clip_pregen_declaration_invalid", "handle_overlap",
            f"handle_overlap must be a boolean, string or object, got "
            f"{type(val).__name__}", _HANDLE_OVERLAP_FIX)]

    if enabled is not None:
        seed_kind = _cut_seed_kind(card)
        if enabled and seed_kind != "overlap":
            out.append(_decl_cand(
                "clip_pregen_declaration_invalid", "handle_overlap",
                "handle_overlap is enabled but this cut's seed is "
                f"{seed_kind or 'not declared'} — an overlap chain needs "
                "seed_source 'overlap:<prev_cut_id>@f<frame>'; for an "
                "anchor/still cut set handle_overlap: false",
                _HANDLE_OVERLAP_FIX, seed_kind=seed_kind))
        elif (not enabled) and seed_kind == "overlap":
            out.append(_decl_cand(
                "clip_pregen_declaration_invalid", "handle_overlap",
                "handle_overlap is disabled but this cut uses an overlap seed "
                "(seed_source overlap:...) — enable handle_overlap (overlap_s "
                "2.5, k 1.0) or reset the seed to a cast anchor",
                _HANDLE_OVERLAP_FIX, seed_kind=seed_kind))
    return out


def _check_pregen_declaration(card: dict, opts: dict):
    """Gate 5 — all five strict pre-generation declaration fields."""
    candidates: list = []
    candidates.extend(_decl_shot_purpose(card))
    candidates.extend(_decl_entity_lock(card))
    candidates.extend(_decl_appearance_prop_flow(card))
    candidates.extend(_decl_playback_speed(card))
    candidates.extend(_decl_handle_overlap(card))
    return candidates


def check_pregen_declaration(cuts, options: dict | None = None) -> dict:
    """Strict pre-generation declaration contract over a cut list (0 paid).

    Fail-closed Gate 5: every cut must declare shot_purpose, entity_lock,
    appearance_prop_flow, playback_speed_x and handle_overlap.  Missing,
    vague/placeholder or out-of-contract values are hard errors carrying the
    field and a concrete ``fix`` so the plan is corrected in [레포 계산]
    before a single Flow credit is spent.

    Returns ``clip-gate/1`` (``mode: \"pregen_declaration\"``, ``passed``,
    ``verdict``, ``counts``, ``checks``, ``field_checks``, ``metrics``).
    """
    options = _opts_dict(options)
    cut_list = _as_cut_list_local(cuts)
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    states: dict[str, str] = {}
    labels: list[str] = []
    per_field: dict[str, dict[str, int]] = {
        f: {"missing": 0, "vague": 0, "invalid": 0}
        for f in PREGEN_DECLARATION_FIELDS}

    for idx, card in enumerate(cut_list):
        if not isinstance(card, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")
        label = _clip_label(card) or f"index_{idx}"
        labels.append(label)
        for cand in _check_pregen_declaration(card, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)

    for bucket in (errors, warnings):
        for item in bucket:
            field = item.get("field")
            if field not in per_field:
                continue
            rule = item.get("rule", "")
            for tag in ("missing", "vague", "invalid"):
                if rule.endswith("_" + tag):
                    per_field[field][tag] += 1
    field_checks = {}
    for f in PREGEN_DECLARATION_FIELDS:
        bad_error = any(e.get("field") == f for e in errors)
        bad_warn = any(w.get("field") == f for w in warnings)
        field_checks[f] = ("error" if bad_error else
                           "warning" if bad_warn else "pass")
    passed = not errors
    out = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "pregen_declaration",
        "passed": passed,
        "verdict": "pass" if passed else "fail",
        "counts": {"cuts": len(cut_list), "errors": len(errors),
                   "warnings": len(warnings), "overrides": len(overrides)},
        "checks": {"pregen_declaration": states.get("pregen_declaration",
                                                    "pass")},
        "field_checks": field_checks,
        "metrics": {
            "required_fields": list(PREGEN_DECLARATION_FIELDS),
            "cuts": labels,
            "per_field": per_field,
        },
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    out["limit"] = ("strict pre-generation declaration contract (0 paid "
                    "calls) — field presence/shape only; whether the "
                    "generator obeys the declared shot is human review")
    return out


# ---------------------------------------------------------------------
# 2026-12-29 — opt-in card blocks (motion 3-slot / take review ledger /
# voice_lang + sub_lang).  All three stay 'skipped' (None) on a card that
# does not declare the block, so legacy cards behave as before.
# ---------------------------------------------------------------------

MOTION_SLOT_FIELDS = ("start", "action", "end")
TAKE_REVIEW_VERDICTS = ("KEEP", "CHECK", "revise")

# A bare camera reference or generic camera wording that CAMERA_MOVE_PATTERNS
# does not list (a move family such as push-in / pan / tilt / zoom / orbit /
# crane / track is already caught by the shared vocabulary).
_MOTION_CAMERA_TOKEN_RE = re.compile(
    r"\bcamera\b|\bhand[- ]?held\b|\bwhip[- ]?pan\b|\btracking\b|"
    r"\bcrash[- ]?zoom\b|카메라|휩\s*팬|핸드헬드",
    re.IGNORECASE)

# written verdict -> English language name for the closing clause
_LANGUAGE_NAMES = {
    "ko": "Korean", "kor": "Korean", "en": "English", "eng": "English",
    "ja": "Japanese", "jp": "Japanese", "jpn": "Japanese",
    "zh": "Chinese", "cmn": "Chinese", "fr": "French", "fra": "French",
    "de": "German", "deu": "German", "es": "Spanish", "spa": "Spanish",
    "it": "Italian", "pt": "Portuguese", "ru": "Russian",
    "ar": "Arabic", "hi": "Hindi", "vi": "Vietnamese", "th": "Thai",
    "id": "Indonesian", "tl": "Filipino",
}


def _motion_slot_camera_hits(text: str) -> dict:
    """Camera wording inside a motion.action slot (existing vocabulary)."""
    families: list[str] = []
    terms: list[str] = []
    for _pid, family, _direction, lang, regex, display in CAMERA_MOVE_PATTERNS:
        flags = re.IGNORECASE if lang == "en" else 0
        try:
            rx = re.compile(regex, flags)
        except re.error:
            continue
        if rx.search(text):
            if family not in families:
                families.append(family)
            if display not in terms:
                terms.append(display)
    m = _MOTION_CAMERA_TOKEN_RE.search(text)
    if m:
        phrase = m.group(0).strip()
        if phrase.lower() not in [t.lower() for t in terms]:
            terms.append(phrase)
        if "camera_reference" not in families:
            families.append("camera_reference")
    return {"families": families, "terms": terms}


def _check_motion_breakdown(card: dict, text_keys, opts: dict):
    """Opt-in ``motion: {start, action, end}`` cut-card block.

    Only runs when ``card['motion']`` is a dict — a plain string ``motion``
    keeps its legacy role as a prompt-text alias (``_TEXT_KEYS``).  Returns
    None (skipped) when no motion block is declared.
    """
    raw = card.get("motion")
    if not isinstance(raw, dict):
        return None
    candidates: list[dict] = []
    clean: dict[str, str] = {}
    bad: list[str] = []
    for slot in MOTION_SLOT_FIELDS:
        val = raw.get(slot)
        if isinstance(val, str) and val.strip():
            clean[slot] = val.strip()
        else:
            bad.append(slot)
    if bad:
        candidates.append({
            "rule": "clip_motion_shape_invalid",
            "detail": ("motion block needs three non-empty string slots "
                       "start, action, end — missing/blank/invalid: "
                       + ", ".join(bad)),
            "missing_slots": bad,
            "accepted_slots": list(MOTION_SLOT_FIELDS),
        })
    action = clean.get("action")
    if action:
        hits = _motion_slot_camera_hits(action)
        if hits["families"]:
            candidates.append({
                "rule": "clip_motion_camera_action_mixed",
                "detail": ("motion.action mixes camera wording ("
                           + ", ".join(hits["terms"])
                           + ") with the subject action — one core action "
                           "verb in action; move the camera move to camera / "
                           "camera_intent (subject motion and camera motion "
                           "stated separately)"),
                "slot": "action",
                "families": hits["families"],
                "terms": hits["terms"],
            })
    end = clean.get("end")
    if end:
        # reuse the freeze-end phrasing patterns exactly as written for the
        # prompt text (custom freeze_phrases / ignore_freeze_phrases apply).
        pseudo = {"motion_end": end}
        for hit in (_check_freeze_end_phrasing(pseudo, ("motion_end",),
                                               opts) or []):
            candidates.append({
                "rule": "clip_motion_freeze_end",
                "detail": (f"motion.end uses freeze-end phrasing "
                           f"'{hit.get('phrase')}' — a held end pose "
                           "freezes the last ~1 s; write the mid-motion "
                           "state the clip cuts on instead"),
                "slot": "end",
                "phrase": hit.get("phrase"),
                "lang": hit.get("lang"),
                "positions": hit.get("positions"),
            })
    return candidates


def compile_motion_text(card_or_motion) -> str:
    """Compile a ``motion: {start, action, end}`` block into one clean
    sequential prompt line: ``<start>. <action>. <end>.`` (pure helper, no
    MCP tool).

    Accepts the motion block itself or a clip card carrying ``motion``.
    Whitespace is collapsed and trailing periods are stripped per slot before
    joining; raises ``ValueError`` when a slot is missing or blank.
    """
    motion = card_or_motion
    if isinstance(motion, dict) and isinstance(motion.get("motion"), dict) \
            and not any(k in motion for k in MOTION_SLOT_FIELDS):
        motion = motion["motion"]
    if not isinstance(motion, dict):
        raise ValueError("motion must be a dict {start, action, end}")
    parts: list[str] = []
    missing: list[str] = []
    for slot in MOTION_SLOT_FIELDS:
        val = motion.get(slot)
        if not isinstance(val, str) or not val.strip():
            missing.append(slot)
            continue
        text = re.sub(r"\s+", " ", val.strip()).rstrip(". ")
        if not text:
            missing.append(slot)
            continue
        parts.append(text)
    if missing:
        raise ValueError("motion block needs non-empty start, action, end "
                         "strings — missing/blank: " + ", ".join(missing))
    return ". ".join(parts) + "."


def _first_trace_id(obj) -> str | None:
    if not isinstance(obj, dict):
        return None
    for key in ("trace_id", "trace"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _failing_gate_verdicts(card: dict, review: dict) -> list[dict]:
    """Failing review_output / post_gen_check verdicts carried on the card
    (or inside the review entry) whose trace_id matches this take's."""
    review_trace = _first_trace_id(review) or _first_trace_id(card)
    found: list[dict] = []
    for holder in (card, review):
        for source in ("review_output", "post_gen_check"):
            gate = holder.get(source)
            gates = gate if isinstance(gate, list) else [gate]
            for item in gates:
                if not isinstance(item, dict):
                    continue
                verdict = item.get("verdict")
                if not (isinstance(verdict, str)
                        and verdict.strip().lower() in ("fail",
                                                        "review_failed")):
                    continue
                gate_trace = _first_trace_id(item)
                if review_trace and gate_trace and review_trace != gate_trace:
                    continue  # a different take / trace_id
                found.append({
                    "source": source,
                    "verdict": verdict.strip(),
                    "trace_id": gate_trace or review_trace,
                })
    return found


def _check_take_review(card: dict, opts: dict):
    """Opt-in per-shot take ledger entry ``review: {verdict, note}``."""
    raw = card.get("review")
    if raw is None:
        return None  # skipped: no take ledger entry on the card
    if not isinstance(raw, dict):
        return [{
            "rule": "clip_take_review_invalid_verdict",
            "detail": ("review must be an object {verdict, note} — verdict "
                       "one of KEEP | CHECK | revise; got "
                       f"{type(raw).__name__}"),
            "field": "review",
            "accepted_verdicts": list(TAKE_REVIEW_VERDICTS),
        }]
    candidates: list[dict] = []
    verdict = raw.get("verdict")
    note = raw.get("note")
    verdict_ok = isinstance(verdict, str) and verdict in TAKE_REVIEW_VERDICTS
    if not verdict_ok:
        guess = None
        if isinstance(verdict, str) and verdict.strip():
            for allowed in TAKE_REVIEW_VERDICTS:
                if verdict.strip().lower() == allowed.lower():
                    guess = allowed
                    break
        shown = repr(verdict) if verdict is not None else "missing"
        cand = {
            "rule": "clip_take_review_invalid_verdict",
            "detail": (f"review.verdict {shown} is not one of the allowed "
                       "verdicts KEEP | CHECK | revise"
                       + (f" — did you mean '{guess}'?" if guess else "")),
            "field": "review.verdict",
            "accepted_verdicts": list(TAKE_REVIEW_VERDICTS),
        }
        if guess:
            cand["did_you_mean"] = guess
        candidates.append(cand)
    note_txt = note.strip() if isinstance(note, str) else ""
    if verdict in ("CHECK", "revise") and not note_txt:
        candidates.append({
            "rule": "clip_take_review_note_missing",
            "detail": (f"review.verdict is {verdict!r} but review.note is "
                       "empty — say what to check / what to change in the "
                       "next take"),
            "field": "review.note",
            "verdict": verdict,
        })
    if verdict == "KEEP":
        failing = _failing_gate_verdicts(card, raw)
        if failing:
            summary = ", ".join(
                f"{f['source']}.verdict '{f['verdict']}'" for f in failing)
            trace = next((f.get("trace_id") for f in failing
                          if f.get("trace_id")), None)
            candidates.append({
                "rule": "clip_take_review_contradiction",
                "detail": (f"review.verdict 'KEEP' contradicts a failing gate "
                           f"verdict for this take: {summary}"
                           + (f" (trace_id {trace})" if trace else "")),
                "field": "review.verdict",
                "contradictions": failing,
            })
    return candidates


def _check_language_declaration(card: dict, opts: dict):
    """Opt-in per-cut ``voice_lang`` / ``sub_lang`` declaration."""
    fields = ("voice_lang", "sub_lang")
    present = {f: (f in card and card.get(f) is not None) for f in fields}
    if not any(present.values()):
        return None  # skipped: no language declaration on the card
    candidates: list[dict] = []
    invalid: list[dict] = []
    for field in fields:
        if not present[field]:
            continue
        val = card.get(field)
        if not (isinstance(val, str) and val.strip()):
            invalid.append({"field": field, "value": val})
    if invalid:
        candidates.append({
            "rule": "clip_language_field_invalid",
            "detail": ("language field(s) must be a non-empty string — "
                       + ", ".join(f"{i['field']}={i['value']!r}"
                                   for i in invalid)
                       + "; e.g. voice_lang 'ko', sub_lang 'none'"),
            "invalid_fields": invalid,
        })
    sub = card.get("sub_lang")
    if isinstance(sub, str) and sub.strip() \
            and sub.strip().lower() != "none" \
            and not _truthy(card.get("allow_text_in_frame")):
        candidates.append({
            "rule": "clip_subtitle_text_risk",
            "detail": (f"sub_lang '{sub.strip()}' asks for on-screen "
                       "subtitles while allow_text_in_frame is not true — "
                       "the video model renders in-frame text as floating "
                       "gibberish (raw_hangul_in_visual_prompt / "
                       "character_name_label_risk family). Set sub_lang: "
                       "'none' and add subtitles in post, or set "
                       "allow_text_in_frame: true if on-screen text is "
                       "genuinely wanted"),
            "sub_lang": sub.strip(),
        })
    return candidates


# ---------------------------------------------------------------------
# 2026-12-29 — opt-in warnings from the 3rd film postmortem
# (손오공 vs 메두사, 시댄스 실사풍 74초, 12/29 정리 메모).
#
# [가설/힌트] 2026-12-29 3편(손오공 vs 메두사, 시댄스 실사풍 74초) 실전
# 메모 기반 힌트; A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님.
# Both checks are opt-in (declaration only, None -> 'skipped'), warning-only
# (never an error), and add no MCP tool (55 tools stay).
# ---------------------------------------------------------------------

STITCH_FRAME_SUGGESTED_OFFSET_S = 0.25
STITCH_FRAME_BLOCK_KEYS = ("stitch_frame", "seam", "stitch", "seam_cut",
                           "motion_cut")
STITCH_FRAME_STATE_KEYS = ("stitch_frame_state", "seam_frame_state",
                           "motion_cut_state", "stitch_state")
STITCH_FRAME_MODE_KEYS = ("motion_cut_mode", "seam_mode", "stitch_mode")
# canonical (lowercase, non-alnum -> '_') mid-action seam mode tokens
STITCH_MID_ACTION_MODES = frozenset((
    "match_on_motion", "match_motion", "motion_match", "match_on_move",
    "mid_action_cut", "mid_action", "mid_action_match", "action_cut",
    "action_match", "motion_cut", "mid_motion_cut", "moving_cut",
    "cut_on_motion", "on_motion", "motion_continuation", "continuation_cut",
    "동작_이음", "동작_도중", "동작도중", "움직임_이음",
))
# frames that are NOT a stable in-progress stitch point
STITCH_UNSTABLE_STATES = (
    "airborne", "midair", "mid_air", "air", "takeoff", "take_off",
    "jump", "jumping", "jump_start", "jumpstart", "feet_off_ground",
    "feet_off", "off_ground", "offground", "leaving_ground",
    "leaves_ground", "leap", "leaping", "launch", "launching", "apex",
    "springing", "jumping_off", "bounce", "bouncing",
    "공중", "도약", "점프", "뛰어오름", "뛰어오르", "이륙",
    "발이_땅에서_뜸", "발이_땅에서_떨어",
)
STITCH_STABLE_STATES = (
    "grounded", "feet_on_ground", "foot_on_ground", "feet_on_floor",
    "planted", "feet_planted", "on_ground", "stable", "anchored",
    "contact_ground", "땅에_붙", "발이_땅", "안정",
)
_PREVIZ_PROXY_KEYS = ("previz_proxies", "previz_proxy", "previs_proxies",
                      "proxy_objects")
PREVIZ_PROXY_KEYS = _PREVIZ_PROXY_KEYS
_PREVIZ_ENTRY_KEYS = (
    "name", "label", "element", "type", "kind", "effect", "fluid",
    "particle", "source", "item", "what", "description", "proxy", "shape",
    "geometry", "primitive", "representation", "replacement", "as",
    "drawn_as", "visual", "enabled", "removed", "include", "included",
    "present", "active",
)
_PREVIZ_FLUID_RE = re.compile(
    r"\b(?:water|droplets?|drops?|splash(?:es)?|spray(?:s|ed)?|mist|foam|"
    r"rain|blood(?:y)?|liquid|fluid|fire|flames?|blaze|embers?|sparks?|"
    r"smoke|fog|haze|steam|vapou?r|dust|sand|snow(?:fall)?|particles?|"
    r"bubbles?)\b|"
    r"물방울|물보라|물줄기|물기둥|물결|수류|액체|유체|불꽃|화염|불길|불티|"
    r"연기|연무|안개|증기|스팀|먼지|모래|눈보라|파티클|입자|스파크|혈액|"
    r"혈흔|피투성이|핏빛|"
    r"(?:^|[^가-힣])(?:물|불|피|눈|비)(?:$|[^가-힣])",
    re.IGNORECASE)
_PREVIZ_SIMPLE_SHAPE_RE = re.compile(
    r"\b(?:white\s+balls?|balls?|spheres?|orbs?|circles?|dots?|cubes?|"
    r"boxes?|blocks?|cones?|cylinders?|capsules?|discs?|disks?|polygons?|"
    r"primitives?|simple\s+shapes?|simple\s+geometry|placeholders?|"
    r"proxy|proxies)\b|"
    r"흰\s*공|공\s*모양|공으로|구\s*모양|구체|도형|원형|사각형|큐브|박스|"
    r"실린더|캡슐|프록시|대체물",
    re.IGNORECASE)
_PREVIZ_REMOVED_RE = re.compile(
    r"\b(?:removed?|excluded|omit(?:ted)?|not\s+included|none)\b|제거|뺌|빼",
    re.IGNORECASE)


def _stitch_norm(value) -> str:
    if isinstance(value, bool):
        return "true" if value else ""
    if value is None:
        return ""
    s = str(value).strip().lower()
    s = re.sub(r"[^0-9a-z가-힣]+", "_", s)
    return s.strip("_")


def _stitch_collect(card: dict) -> dict:
    """Collect seam mode / frame-state evidence from the opt-in fields."""
    modes: list[tuple[str, str]] = []
    states: list[tuple[str, str]] = []
    declared = False
    for key in STITCH_FRAME_BLOCK_KEYS:
        if key not in card or card.get(key) is None:
            continue
        declared = True
        val = card.get(key)
        if isinstance(val, bool):
            if val:
                if key == "motion_cut":
                    modes.append((key, "mid_action_cut"))
                else:
                    states.append((key, key))
            continue
        if isinstance(val, str):
            if val.strip():
                modes.append((key, val))
                states.append((key, val))
            continue
        if isinstance(val, dict):
            for mk in ("mode", "type", "kind", "cut_mode", "seam_mode",
                       "stitch_mode", "cut_type", "transition"):
                mv = val.get(mk)
                if isinstance(mv, str) and mv.strip():
                    modes.append((f"{key}.{mk}", mv))
            for sk in ("state", "frame_state", "motion_state", "pose",
                       "pose_state", "status", "phase", "frame"):
                sv = val.get(sk)
                if isinstance(sv, str) and sv.strip():
                    states.append((f"{key}.{sk}", sv))
            for flag in ("airborne", "takeoff", "jump_start",
                         "feet_off_ground", "mid_air", "off_ground"):
                if _truthy(val.get(flag)):
                    states.append((f"{key}.{flag}", flag))
            for flag in ("match_on_motion", "mid_action_cut", "on_motion",
                         "match_motion"):
                if _truthy(val.get(flag)):
                    modes.append((f"{key}.{flag}", flag))
    for key in STITCH_FRAME_STATE_KEYS:
        sv = _nonempty_str(card.get(key))
        if sv is not None:
            declared = True
            states.append((key, sv))
    for key in STITCH_FRAME_MODE_KEYS:
        sv = _nonempty_str(card.get(key))
        if sv is not None:
            declared = True
            modes.append((key, sv))
    for flag in ("match_on_motion", "mid_action_cut", "match_motion"):
        if flag in card and _truthy(card.get(flag)):
            declared = True
            modes.append((flag, flag))
    for flag in ("airborne", "takeoff", "jump_start", "feet_off_ground",
                 "mid_air", "off_ground"):
        if flag in card and _truthy(card.get(flag)):
            declared = True
            states.append((flag, flag))
    return {"declared": declared, "modes": modes, "states": states}


def _stitch_mid_action(modes) -> tuple[bool, str | None, str | None]:
    for field, raw in modes:
        t = _stitch_norm(raw)
        if not t:
            continue
        for term in STITCH_MID_ACTION_MODES:
            if term in t:
                return True, field, raw
    return False, None, None


def _stitch_unstable_hit(states) -> dict | None:
    for field, raw in states:
        t = _stitch_norm(raw)
        if not t:
            continue
        tokens = [w for w in t.split("_") if w]
        # explicit negation ("not_airborne", "no_jump") or a grounded state
        if any(w in ("not", "no", "without") for w in tokens):
            continue
        if any(s in t for s in STITCH_STABLE_STATES):
            continue
        # compound / Korean terms first, then single English tokens
        for kw in STITCH_UNSTABLE_STATES:
            if "_" in kw or any(ord(ch) > 127 for ch in kw):
                if kw in t:
                    return {"field": field, "value": raw, "matched": kw}
        for kw in STITCH_UNSTABLE_STATES:
            if "_" not in kw and not any(ord(ch) > 127 for ch in kw) \
                    and kw in tokens:
                return {"field": field, "value": raw, "matched": kw}
    return None


def _check_stitch_frame_stability(card: dict, opts: dict):
    """Opt-in mid-action stitch-frame stability (3편 실전 메모, [가설/힌트])."""
    ev = _stitch_collect(card)
    if not ev["declared"]:
        return None  # skipped: no stitch / motion_cut declaration
    mid, mode_field, mode_val = _stitch_mid_action(ev["modes"])
    if not mid:
        return []  # declared seam but not mid-action (or not a seam mode)
    hit = _stitch_unstable_hit(ev["states"])
    if hit is None:
        return []
    return [{
        "rule": "clip_stitch_frame_airborne",
        "detail": (
            f"mid-action seam ({mode_field} '{mode_val}') is stitched on an "
            f"unstable frame ({hit['field']} '{hit['value']}' — matched "
            f"'{hit['matched']}'): 발이 땅에 붙은 0.25초 앞 칸 등 안정된 "
            "진행 프레임으로 이동 권장 — a stitch on the instant the "
            "character springs off / is airborne can read as jumping up and "
            "landing again [가설/힌트] 2026-12-29 3편 실전 메모"),
        "seam_mode": mode_val,
        "seam_mode_field": mode_field,
        "frame_state": hit["value"],
        "frame_state_field": hit["field"],
        "matched_state": hit["matched"],
        "recommended_shift_s": STITCH_FRAME_SUGGESTED_OFFSET_S,
    }]


def _previz_collect(card: dict) -> tuple[bool, list[tuple[str, object]]]:
    found: list[tuple[str, object]] = []
    for key in _PREVIZ_PROXY_KEYS:
        if key in card and card.get(key) is not None:
            found.append((key, card.get(key)))
    for holder_key in ("previz", "blocking"):
        holder = card.get(holder_key)
        if isinstance(holder, dict):
            for key in ("previz_proxies", "proxies", "proxy_objects"):
                if key in holder and holder.get(key) is not None:
                    found.append((f"{holder_key}.{key}", holder.get(key)))
    return bool(found), found


def _previz_entries(raw) -> list[dict]:
    entries: list[dict] = []
    if isinstance(raw, str):
        if raw.strip():
            entries.append({"name": raw.strip()})
        return entries
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                entries.append(item)
            elif isinstance(item, str) and item.strip():
                entries.append({"name": item.strip()})
        return entries
    if isinstance(raw, dict):
        if any(k in raw for k in _PREVIZ_ENTRY_KEYS):
            entries.append(raw)
        else:
            for k, v in raw.items():
                if not (isinstance(k, str) and k.strip()):
                    continue
                if isinstance(v, str):
                    entries.append({"name": k.strip(), "proxy": v.strip()})
                elif isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("name", k.strip())
                    entries.append(entry)
                elif v is True:
                    entries.append({"name": k.strip()})
    return entries


def _previz_entry_texts(entry: dict) -> tuple[list[str], list[str]]:
    """(all texts, proxy/shape descriptions) of one proxy entry."""
    texts: list[str] = []
    shape_texts: list[str] = []
    shape_keys = ("proxy", "shape", "geometry", "primitive",
                  "representation", "replacement", "as", "drawn_as",
                  "visual")
    for key, val in entry.items():
        if isinstance(val, str) and val.strip():
            texts.append(val.strip())
            if str(key).lower() in shape_keys:
                shape_texts.append(val.strip())
    if not texts:
        texts = _flatten_strings(entry)
    return texts, shape_texts


def _previz_entry_removed(entry: dict, texts: list[str]) -> bool:
    for key in ("removed", "excluded", "omit", "omitted"):
        if _truthy(entry.get(key)):
            return True
    for key in ("enabled", "include", "included", "present", "active"):
        if key in entry and entry.get(key) is False:
            return True
    for key in ("proxy", "shape", "representation", "replacement"):
        v = _nonempty_str(entry.get(key))
        if v and _stitch_norm(v) in ("none", "removed", "off", "omitted",
                                     "no_proxy", "제거", "없음", "빼기"):
            return True
    joined = " | ".join(texts)
    return bool(_PREVIZ_REMOVED_RE.search(joined))


def _check_previz_proxies(card: dict, opts: dict):
    """Opt-in previz / doll blocking fluid-proxy warning (3편 메모, [가설/힌트])."""
    declared, sources = _previz_collect(card)
    if not declared:
        return None  # skipped: no previz proxy declaration
    candidates: list[dict] = []
    for source, raw in sources:
        for entry in _previz_entries(raw):
            texts, shape_texts = _previz_entry_texts(entry)
            if not texts:
                continue
            if _previz_entry_removed(entry, texts):
                continue
            joined = " | ".join(texts)
            m = _PREVIZ_FLUID_RE.search(joined)
            if not m:
                continue
            shape_join = " | ".join(shape_texts)
            shape_m = _PREVIZ_SIMPLE_SHAPE_RE.search(shape_join or joined)
            proxy_val = entry.get("proxy")
            proxy_desc = (shape_texts[0] if shape_texts else
                          (proxy_val if isinstance(proxy_val, str) else None))
            label = None
            for key in ("name", "label", "element", "type", "kind", "effect",
                        "fluid", "particle", "item", "what"):
                if isinstance(entry.get(key), str) and entry[key].strip():
                    label = entry[key].strip()
                    break
            label = label or joined[:80]
            candidates.append({
                "rule": "clip_previz_fluid_shape_proxy",
                "detail": (
                    f"previz/doll proxy declares fluid/particle "
                    f"'{m.group(0).strip()}' ({label})"
                    + (f" as simple-shape proxy '{proxy_desc}'"
                       if proxy_desc else " as a proxy")
                    + f" [{source}]: 단순 도형 프록시를 참조 영상에 넣으면 "
                    "'실제 물보라'를 글로 써도 구슬/도형으로 렌더될 수 있음 "
                    "— 유체·입자는 프리비즈에서 제거 권장 "
                    "[가설/힌트] 2026-12-29 3편 실전 메모"),
                "source_field": source,
                "declared_fluid": m.group(0).strip(),
                "proxy_label": label,
                "proxy_shape": proxy_desc,
                "simple_shape_proxy": bool(shape_m),
            })
    return candidates


def _language_label(value: str) -> str:
    raw = value.strip()
    key = raw.lower().replace("_", "-")
    if key in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[key]
    primary = key.split("-")[0]
    if primary in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[primary]
    return raw


def compile_language_clause(voice_lang=None, sub_lang=None) -> str:
    """Compile ``voice_lang`` / ``sub_lang`` into one short English closing
    clause for the prompt tail (pure helper, no MCP tool).

    Accepts ``(voice_lang, sub_lang)`` or a clip card dict carrying them::

        voice_lang 'ko', sub_lang 'none' -> "Spoken language: Korean; no
            on-screen subtitles."
        voice_lang 'ko', sub_lang 'en'   -> "Spoken language: Korean;
            on-screen subtitles in English."
        voice_lang 'none' (silent), sub_lang 'none' -> "Silent; no on-screen
            subtitles."
        nothing declared -> ""
    """
    if isinstance(voice_lang, dict) and sub_lang is None:
        card = voice_lang
        voice_lang = card.get("voice_lang")
        sub_lang = card.get("sub_lang")
    voice = (voice_lang.strip() if isinstance(voice_lang, str)
             and voice_lang.strip() else None)
    sub = (sub_lang.strip() if isinstance(sub_lang, str)
           and sub_lang.strip() else None)
    parts: list[str] = []
    if voice and voice.lower() != "none":
        parts.append(f"Spoken language: {_language_label(voice)}")
    elif voice is not None and voice.lower() == "none":
        parts.append("Silent")
    if sub and sub.lower() == "none":
        parts.append("no on-screen subtitles")
    elif sub:
        parts.append(f"on-screen subtitles in {_language_label(sub)}")
    if not parts:
        return ""
    clause = "; ".join(parts)
    return clause[0].upper() + clause[1:] + "."


# ---------------------------------------------------------------------
# 2026-12-31 — opt-in visual style / composition reference rules
# (영민 님 제공 레퍼런스 2건: 하늘·구름·바다 3원칙 영상 + 무하 순환 시선 구도
#  이미지).  Warning only; 'skipped' unless the card opts in.
# [원문] 사용자 제공 레퍼런스(2026-12-31) 기반 — 생성기 강제 아님.
# ---------------------------------------------------------------------

SKY_CLOUD_SEA_RULE_KEYS = ("sky_cloud_sea_gradient", "sky_cloud_sea",
                           "sky_sea_gradient")
MUCHA_LOOP_RULE_KEYS = ("mucha_closed_loop_gaze", "mucha_gaze_loop",
                        "closed_loop_gaze")
_STYLE_RULE_HOLDER_KEYS = ("style_rules", "visual_style_rules",
                           "composition_rules", "style_rule",
                           "style_preset", "composition")
_STYLE_RULE_NAMES = {
    "sky": ("sky_cloud_sea_gradient", "sky_cloud_sea", "sky_sea_gradient",
            "하늘·구름·바다", "하늘구름바다"),
    "mucha": ("mucha_closed_loop_gaze", "mucha_gaze_loop",
              "closed_loop_gaze", "mucha", "무하"),
}
_STYLE_RULE_OFF_VALUES = ("off", "no", "none", "false", "0",
                          "disabled")

# English prompt clause, faithful to the user's 3 lines (2026-12-31 [원문]):
#   1. 하늘은 세로 방향으로 뚜렷한 변화 — 채도 높음→낮음, 명도 낮음→높음
#   2. 구름은 외곽선이 선명, 내부는 부드러움, 배경(하늘)은 매끄러움
#   3. 청록색 그라데이션 바다 표면에 가느다란 은빛 반짝임이 일렁임
SKY_CLOUD_SEA_CLAUSE = (
    "Sky: a clear vertical gradient — saturation high at the top and low "
    "at the horizon, brightness dark at the top and brightening toward "
    "the horizon. Clouds: crisp, defined outer outlines with soft "
    "interiors against a smooth sky background. Sea: a teal gradient "
    "surface with thin silver sparkles shimmering across it."
)

# Mucha closed-loop gaze (2026-12-31 [원문]): 꽃·줄기·곡선으로 얼굴을 한 바퀴
# 감싸 시선이 ①→②→③→④(얼굴)→⑤→① 폐루프로 돌게 해 프레임 밖으로 새지 않게.
MUCHA_CLOSED_LOOP_CLAUSE = (
    "Composition (Mucha closed-loop gaze): flowers, stems and curved "
    "elements wrap one full turn around the figure so the face sits inside "
    "the loop; the gaze travels in a closed loop ① → ② → ③ → ④ (face) → "
    "⑤ → ① and never leaks out of the frame."
)

# (element name, subject pattern, property pattern) — prompt-text proxy only.
SKY_CLOUD_SEA_ELEMENTS = (
    ("sky_vertical_gradient",
     r"(?:sky|하늘)",
     r"(?:gradient|gradation|그라데이션|vertical|세로|top|upper|상단|위쪽|"
     r"horizon|지평선|채도|saturation|brightness|명도)"),
    ("cloud_outline_soft_interior",
     r"(?:clouds?|구름)",
     r"(?:outline|outlines|윤곽|외곽선|테두리|crisp|선명|soft|부드러|"
     r"smooth|매끄러)"),
    ("sea_teal_silver_sparkle",
     r"(?:sea|ocean|water\s+surface|바다|수면|해수)",
     r"(?:teal|청록|turquoise|silver|은빛|은색|sparkle|sparkles|glint|"
     r"shimmer|glitter|반짝|일렁)"),
)

# (element name, subject pattern, property pattern) — property "" = subject only.
MUCHA_LOOP_ELEMENTS = (
    ("enclosing_flowers_curves",
     r"(?:flowers?|petals?|blooms?|blossoms?|stems?|vines?|leaves|floral|"
     r"garland|wreath|꽃|줄기|잎|덩굴|화환|곡선)",
     r"(?:wrap|wraps|wrapping|surround|surrounds|encircle|encircles|"
     r"enclose|encloses|around|frames?|framed|cradle|cradles|감싸|에워|"
     r"둘러|두르|한\s*바퀴|한바퀴)"),
    ("closed_loop_gaze_path",
     r"(?:closed[\s-]?loop|gaze\s+(?:loop|cycle|path)|"
     r"loop\s+of\s+(?:the\s+)?gaze|폐루프|순환\s*시선|시선\s*순환|"
     r"시선[^.\n]{0,16}돌|한\s*바퀴[^.\n]{0,8}돌|번호\s*순서|"
     r"①[^①]{0,40}②[^②]{0,40}③|1\s*(?:→|->)\s*2\s*(?:→|->)\s*3|"
     r"\b1\b[^0-9]{0,12}\b2\b[^0-9]{0,12}\b3\b[^0-9]{0,12}\b4\b|"
     r"맴돌)",
     r""),
)

_SKY_FLAT_CONFLICT_RE = re.compile(
    r"\b(?:flat|uniform|solid|plain|single[\s-]?colou?r)\s+(?:blue\s+)?"
    r"sky\b|\bcloudless\s+sky\b|\b(?:no|without)\s+clouds?\b|"
    r"\bflat[\s-]?colou?red\s+clouds?\b|"
    r"단색\s*하늘|균일한\s*하늘|평평한\s*하늘|구름\s*없는\s*하늘|구름\s*없이",
    re.IGNORECASE)

_MUCHA_GAZE_LEAK_RE = re.compile(
    r"\b(?:look(?:s|ing)?|gaz(?:e|es|ing)|glanc(?:e|es|ing))\s+"
    r"(?:out|off)\b[^.\n]{0,24}?\b(?:frame|picture|image|canvas)\b|"
    r"\boff[\s-]?frame\b|\bout\s+of\s+(?:the\s+)?frame\b|"
    r"화면\s*밖|프레임\s*밖|그림\s*밖|시선이\s*밖|밖으로\s*새",
    re.IGNORECASE)

_MUCHA_NEGATION_RE = re.compile(
    r"\b(?:never|not|no|without|avoid|avoids|avoiding|prevent|prevents|"
    r"don'?t|doesn'?t|does\s+not|do\s+not|won'?t|stays?\s+inside)\b|"
    r"않|말|금지",
    re.IGNORECASE)


def _style_rule_value_on(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return False
        return s.lower() not in _STYLE_RULE_OFF_VALUES
    if isinstance(value, dict):
        if value.get("enabled") is False:
            return False
        if "enabled" in value and _truthy(value.get("enabled")):
            return True
        return any(v is not False and v is not None for v in value.values())
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return True


def _style_rule_requested(card: dict, opts: dict, kind: str):
    """(requested, source) — did the card/options opt in to this rule?"""
    keys = SKY_CLOUD_SEA_RULE_KEYS if kind == "sky" else MUCHA_LOOP_RULE_KEYS
    names = _STYLE_RULE_NAMES[kind]
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in keys:
            if key in holder and _style_rule_value_on(holder.get(key)):
                return True, f"{holder_name}.{key}"
        for key in _STYLE_RULE_HOLDER_KEYS:
            if key not in holder:
                continue
            for text in _flatten_strings(holder.get(key)):
                low = text.lower()
                if any(n in low for n in names):
                    return True, f"{holder_name}.{key}"
    return False, None


def _style_rule_text(card: dict, text_keys, extra_keys) -> str:
    parts = [t for _k, t in _collect_prompt_text(card, text_keys)]
    for key in extra_keys:
        if key in card:
            parts.extend(_flatten_strings(card.get(key)))
    return "\n".join(p for p in parts if p.strip())


def compile_sky_cloud_sea_clause() -> str:
    """Canonical English clause for the sky/cloud/sea 3-principle rule
    (pure helper, no MCP tool; 2026-12-31 [원문] 사용자 제공 레퍼런스)."""
    return SKY_CLOUD_SEA_CLAUSE


def compile_mucha_closed_loop_clause(loop_steps=None) -> str:
    """Canonical English clause for the Mucha closed-loop gaze rule (pure
    helper, no MCP tool).  ``loop_steps`` may be an ordered sequence of 3+
    labels (e.g. ``['①', '②', '③', '④ (face)', '⑤']``), an arrow-joined string,
    or a card dict carrying ``loop_steps`` / ``gaze_loop`` /
    ``mucha_closed_loop_gaze``; omitted -> the default ①→②→③→④(face)→⑤→① path.
    """
    if isinstance(loop_steps, dict):
        card = loop_steps
        loop_steps = None
        for key in ("loop_steps", "gaze_loop", "mucha_closed_loop_gaze",
                    "closed_loop_gaze"):
            val = card.get(key)
            if isinstance(val, (list, tuple)) and val:
                loop_steps = val
                break
    if loop_steps is None:
        return MUCHA_CLOSED_LOOP_CLAUSE
    if isinstance(loop_steps, str):
        loop_steps = re.split(r"\s*(?:→|->|>)\s*", loop_steps.strip())
    if not isinstance(loop_steps, (list, tuple)):
        raise ValueError("loop_steps must be a sequence of 3+ labels")
    steps = [str(s).strip() for s in loop_steps if str(s).strip()]
    if len(steps) < 3:
        raise ValueError("loop_steps needs at least 3 non-empty labels "
                         "(e.g. ['①', '②', '③', '④ (face)', '⑤'])")
    path = " → ".join(steps + [steps[0]])
    return (
        "Composition (Mucha closed-loop gaze): flowers, stems and curved "
        "elements wrap one full turn around the figure so the face sits "
        f"inside the loop; the gaze travels in a closed loop {path} and "
        "never leaks out of the frame."
    )


def _check_sky_cloud_sea_gradient(card: dict, text_keys, opts: dict):
    """Opt-in sky/cloud/sea 3-principle reference rule (2026-12-31 [원문])."""
    requested, source = _style_rule_requested(card, opts, "sky")
    if not requested:
        return None  # skipped: the card did not opt in
    text = _style_rule_text(
        card, text_keys,
        ("sky_cloud_sea_gradient", "sky_cloud_sea", "sky_sea_gradient",
         "style", "style_note", "background", "sky"))
    has_text = bool(text.strip())
    missing = [name for name, subj, prop in SKY_CLOUD_SEA_ELEMENTS
               if not has_text
               or not (re.search(subj, text, re.IGNORECASE)
                       and re.search(prop, text, re.IGNORECASE))]
    out: list[dict] = []
    conflict = _SKY_FLAT_CONFLICT_RE.search(text) if has_text else None
    if conflict:
        phrase = conflict.group(0).strip()
        out.append({
            "rule": "clip_sky_cloud_sea_gradient_conflict",
            "detail": (
                f"sky/cloud/sea 3원칙을 켠 카드({source})에 상충 표현 "
                f"'{phrase}' — 하늘은 세로 그라데이션(채도 높음→낮음·명도 "
                "낮음→높음), 구름은 선명한 외곽선·부드러운 내부, 바다 "
                "표면은 청록 그라데이션·가느다란 은빛 반짝임으로 표현하세요 "
                "[원문] 사용자 제공 레퍼런스(2026-12-31)"),
            "style_rule_source": source,
            "conflict_phrase": phrase,
            "rewrite_hint": SKY_CLOUD_SEA_CLAUSE,
        })
    if missing:
        out.append({
            "rule": "clip_sky_cloud_sea_gradient_missing",
            "detail": (
                f"sky/cloud/sea 3원칙을 켠 카드({source})의 프롬프트에 빠진 "
                f"원칙: {', '.join(missing)} — 하늘 세로 그라데이션(채도 "
                "높음→낮음·명도 낮음→높음) / 구름 선명한 외곽선·부드러운 "
                "내부·매끄러운 하늘 배경 / 바다 청록 그라데이션·가느다란 "
                "은빛 반짝임을 넣거나 rewrite_hint를 덧붙이세요 "
                "[원문] 사용자 제공 레퍼런스(2026-12-31)"),
            "style_rule_source": source,
            "missing_elements": missing,
            "rewrite_hint": SKY_CLOUD_SEA_CLAUSE,
        })
    return out


def _negated_before(text: str, pos: int, window: int = 32) -> bool:
    return bool(_MUCHA_NEGATION_RE.search(text[max(0, pos - window):pos]))


def _check_mucha_closed_loop_gaze(card: dict, text_keys, opts: dict):
    """Opt-in Mucha closed-loop gaze composition rule (2026-12-31 [원문])."""
    requested, source = _style_rule_requested(card, opts, "mucha")
    if not requested:
        return None  # skipped: the card did not opt in
    text = _style_rule_text(
        card, text_keys,
        ("mucha_closed_loop_gaze", "mucha_gaze_loop", "closed_loop_gaze",
         "loop_steps", "gaze_loop", "composition", "composition_note",
         "gaze"))
    missing: list[str] = []
    for name, subj, prop in MUCHA_LOOP_ELEMENTS:
        if not re.search(subj, text, re.IGNORECASE) or (
                prop and not re.search(prop, text, re.IGNORECASE)):
            missing.append(name)
    out: list[dict] = []
    for m in _MUCHA_GAZE_LEAK_RE.finditer(text):
        if _negated_before(text, m.start()):
            continue
        phrase = m.group(0).strip()
        out.append({
            "rule": "clip_mucha_gaze_leak",
            "detail": (
                f"mucha_closed_loop_gaze를 켠 카드({source})에 시선을 프레임 "
                f"밖으로 보내는 표현 '{phrase}' — 꽃·줄기·곡선으로 얼굴을 "
                "한 바퀴 감싸 시선이 ①→②→③→④(얼굴)→⑤→① 폐루프를 돌게 "
                "고치세요 [원문] 사용자 제공 레퍼런스(2026-12-31)"),
            "style_rule_source": source,
            "conflict_phrase": phrase,
            "rewrite_hint": compile_mucha_closed_loop_clause(card),
        })
        break
    if missing:
        out.append({
            "rule": "clip_mucha_closed_loop_missing",
            "detail": (
                f"mucha_closed_loop_gaze를 켠 카드({source})의 프롬프트·"
                f"loop_steps에 빠진 요소: {', '.join(missing)} — 꽃·줄기·"
                "곡선으로 얼굴을 한 바퀴 감싸고(①→②→③→④ 얼굴→⑤→①) 시선이 "
                "그림 안 폐루프를 돌게 선언하거나 rewrite_hint를 덧붙이세요 "
                "[원문] 사용자 제공 레퍼런스(2026-12-31)"),
            "style_rule_source": source,
            "missing_elements": missing,
            "rewrite_hint": compile_mucha_closed_loop_clause(card),
        })
    return out


# ---------------------------------------------------------------------
# 2026-12-31 — opt-in reference-sheet leak guard, identity marker floor,
# 3-line repair contract (#39 うきよ · #28 PENGUINJA).
# Warning only; 'skipped' unless the card declares the opt-in fields.
# [원문] 사용자 제공 레퍼런스 요약(2026-12-31) 기반 참고 규칙 — 생성기 강제
# 아님, opt-in 카드에만 돈다.  텍스트 프록시 판정이며 생성기가 실제로 그린
# 그림(픽셀)을 판정하지 않는다.
# ---------------------------------------------------------------------

REFERENCE_SHEET_RULE_KEYS = ("first_frame_is_reference_sheet",
                             "first_frame_reference_sheet",
                             "reference_sheet_first_frame",
                             "reference_sheet_leak_guard")
_REF_SHEET_RULE_KEYS = REFERENCE_SHEET_RULE_KEYS
_REF_SHEET_TEXT_KEYS = ("reference_sheet_header", "reference_sheet_clause",
                        "reference_sheet", "first_frame", "first_frame_note",
                        "sheet_note", "opening", "prompt_prefix")
_REF_SHEET_CARD_KEYS = ("clip_id", "prompt", "prompt_text",
                        "first_frame_is_reference_sheet",
                        "reference_sheet_panels", "panel_roles", "panels",
                        "sheet_panels")

# Canonical English header, faithful to the 2026-12-31 reference digest
# (#39 うきよ — 3 numbered sentences [원문]):
#   1. The first frame is not part of the film: it is a reference sheet.
#   2. The sheet is silent and is not shown: ... hard cut to shot 1, full
#      frame, and never shows the sheet or its panels again.
#   3. The panels are design reference only. People and places look exactly
#      like their panels. Poses, framing and action come only from the text.
#      All timings count from the cut.
REFERENCE_SHEET_HEADER = (
    "REFERENCE SHEET. "
    "The first frame is not part of the film: it is a reference sheet. "
    "The sheet is silent and is not shown: the film begins on the very next "
    "frame with a hard cut to shot 1, full frame, and never shows the sheet "
    "or its panels again. "
    "The panels are design reference only. People and places look exactly "
    "like their panels. Poses, framing and action come only from the text. "
    "All timings count from the cut."
)
REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE = (
    "Exclusion: no white background, no white divider lines between panels "
    "and no panel grid — only the film frame fills the screen."
)
MOB_DESATURATION_NOTE = (
    "Background mobs: desaturate the costumes of background extras and "
    "supporting characters so the protagonist stands out."
)

_REF_SHEET_IDENTITY_RE = re.compile(
    r"reference\s+sheet|character\s+(?:reference\s+)?sheet|model\s+sheet|"
    r"turnaround\s+sheet|설정화|캐릭터\s*시트|레퍼런스\s*시트",
    re.IGNORECASE)
_REF_SHEET_NOT_PART_RE = re.compile(
    r"\bnot\s+part\s+of\s+(?:the\s+)?(?:film|movie|video|clip|scene|story)\b|"
    r"\bnot\s+(?:in|inside)\s+(?:the\s+)?(?:film|movie|video|clip)\b|"
    r"\boutside\s+(?:the\s+)?(?:film|movie|video|clip)\b|"
    r"(?:본편|영상|영화|필름)(?:의|은|이|에는)?\s*(?:일부가\s*)?"
    r"(?:아님|아니다|아니|밖|빠짐|제외)|본편\s*아님",
    re.IGNORECASE)
_REF_SHEET_HARD_CUT_RE = re.compile(r"hard\s+cut|하드\s*컷|하드컷",
                                    re.IGNORECASE)
_REF_SHEET_SHOT1_RE = re.compile(
    r"\b(?:shot|cut)\s*(?:#|no\.?\s*)?1\b|\bshot\s+one\b|"
    r"\bfirst\s+(?:shot|cut)\b|1\s*번\s*(?:컷|숏|샷)|첫\s*(?:컷|숏|샷|장면)",
    re.IGNORECASE)
_REF_SHEET_NEVER_AGAIN_RE = re.compile(
    r"\bnever\s+(?:be\s+)?(?:shows?|shown|appears?|returns?|seen|again|"
    r"reappears?|re-?appears?)\b|\bnot\s+(?:shown|seen|displayed|"
    r"appearing)\s+again\b|"
    r"(?:다시|이후|뒤에)[^.。\n]{0,12}(?:나오지|등장하지|보이지|나타나지)\s*않|"
    r"다시\s*(?:나오지|등장하지|보이지|나타나지)\s*않",
    re.IGNORECASE)
_REF_SHEET_WHITE_OR_DIVIDER_RE = re.compile(
    r"\bwhite\s+back\s*ground\b|\bwhite\s+(?:dividers?|lines?|panel\s+"
    r"dividers?|panel\s+grid|gutter|gutters|margins?|borders?)\b|"
    r"\bdivider\s+lines?\b|\bpanel\s+(?:dividers?|separators?|borders?|grid|"
    r"lines?|frames?)\b|\bgrid\s+lines?\b|"
    r"흰\s*배경|하얀\s*배경|흰\s*구분선|패널\s*(?:구분선|경계선|테두리|격자)|"
    r"구분선|격자\s*선",
    re.IGNORECASE)
_EXCLUSION_NEG_RE = re.compile(
    r"\b(?:no|not|never|without|none|excludes?|excluded|excluding|omits?|"
    r"omitted|hidden|hides?|hide|removed?|disabled?|invisible|suppressed?|"
    r"avoid)\b|없|금지|않|빼고|제외|감춰|숨겨|보이지\s*않|나타나지\s*않",
    re.IGNORECASE)


def _reference_sheet_panel_lines(panels) -> list[str]:
    entries: list[str] = []
    if panels is None or panels is False:
        return entries
    if isinstance(panels, str):
        raw = re.split(r"[\n;]+", panels)
        return [r.strip().rstrip(".") for r in raw if r.strip()]
    if isinstance(panels, dict):
        for pos, role in panels.items():
            if isinstance(role, dict):
                role = (role.get("role") or role.get("content")
                        or role.get("description") or role.get("what") or "")
            if isinstance(role, (list, tuple)):
                role = ", ".join(str(x).strip() for x in role
                                 if str(x).strip())
            text = str(role).strip().rstrip(".") if role is not None else ""
            if text:
                entries.append(f"{str(pos).strip()}: {text}")
        return entries
    if isinstance(panels, (list, tuple)):
        for item in panels:
            if isinstance(item, str) and item.strip():
                entries.append(item.strip().rstrip("."))
            elif isinstance(item, dict):
                pos = None
                role = None
                for k in ("panel", "position", "region", "where", "slot",
                          "side"):
                    v = item.get(k)
                    if isinstance(v, str) and v.strip():
                        pos = v.strip()
                        break
                for k in ("role", "content", "description", "what", "look"):
                    v = item.get(k)
                    if isinstance(v, str) and v.strip():
                        role = v.strip().rstrip(".")
                        break
                if pos and role:
                    entries.append(f"{pos}: {role}")
                elif role:
                    entries.append(role)
        return entries
    return entries


def compile_reference_sheet_header(panels=None, mob_desaturation=True, *,
                                   include_exclusion: bool = True) -> str:
    """Canonical English ``REFERENCE SHEET.`` header (pure helper, no MCP
    tool; 2026-12-31 [원문] #39 うきよ — 설정화 본편 누출 방지).

    Returns the 3-sentence declaration (first frame is not part of the film
    ... hard cut to shot 1 ... never shown again ...), optional panel-role
    assignment lines, the background-mob desaturation note and the white-
    background / divider-line exclusion clause.

    ``panels`` may be a ``{position: role}`` dict, a list of strings /
    ``{"panel": ..., "role": ...}`` dicts, or one string; a clip-card dict
    is also accepted (reads ``reference_sheet_panels`` / ``panel_roles`` /
    ``panels`` and ``mob_desaturation``).  ``mob_desaturation=False`` omits
    the note and a string replaces it.  ``include_exclusion=False`` omits
    the exclusion clause.
    """
    if isinstance(panels, dict) and any(
            k in panels for k in _REF_SHEET_CARD_KEYS):
        card = panels
        panels = None
        for key in ("reference_sheet_panels", "panel_roles", "panels",
                    "sheet_panels"):
            val = card.get(key)
            if val is not None and not isinstance(val, bool):
                panels = val
                break
        if mob_desaturation is True and "mob_desaturation" in card:
            mob_desaturation = card.get("mob_desaturation")
    parts = [REFERENCE_SHEET_HEADER]
    role_entries = _reference_sheet_panel_lines(panels)
    if role_entries:
        parts.append("Panel roles: " + "; ".join(role_entries) + ".")
    if mob_desaturation:
        note = (mob_desaturation.strip()
                if isinstance(mob_desaturation, str)
                and mob_desaturation.strip() else MOB_DESATURATION_NOTE)
        parts.append(note)
    if include_exclusion:
        parts.append(REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE)
    return "\n".join(parts)


def _reference_sheet_requested(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _REF_SHEET_RULE_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                return True, f"{holder_name}.{key}"
    return False, None


def _check_reference_sheet_leak_guard(card: dict, text_keys, opts: dict):
    """Opt-in reference-sheet leak guard (2026-12-31 [원문] #39 うきよ)."""
    requested, source = _reference_sheet_requested(card, opts)
    if not requested:
        return None  # skipped: the card did not opt in
    text = _style_rule_text(card, text_keys, _REF_SHEET_TEXT_KEYS)
    has_text = bool(text.strip())
    missing_parts: list[str] = []
    if not has_text or not (
            _REF_SHEET_IDENTITY_RE.search(text)
            and _REF_SHEET_NOT_PART_RE.search(text)):
        missing_parts.append("first_frame_is_reference_sheet_not_part_of_film")
    if not has_text or not (
            _REF_SHEET_HARD_CUT_RE.search(text)
            and _REF_SHEET_SHOT1_RE.search(text)):
        missing_parts.append("hard_cut_to_shot_1")
    if not has_text or not _REF_SHEET_NEVER_AGAIN_RE.search(text):
        missing_parts.append("never_shown_again")
    exclusion_ok = False
    if has_text:
        for clause in re.split(r"[.!?;\n]+|—|–|--|\s-\s", text):
            if _REF_SHEET_WHITE_OR_DIVIDER_RE.search(clause) \
                    and _EXCLUSION_NEG_RE.search(clause):
                exclusion_ok = True
                break
    out: list[dict] = []
    if missing_parts:
        out.append({
            "rule": "clip_reference_sheet_declaration_missing",
            "detail": (
                f"first_frame_is_reference_sheet를 켠 카드({source})에 설정화 "
                f"누출 차단 선언이 빠짐: {', '.join(missing_parts)} — 첫 "
                "프레임은 본편이 아닌 설정화임을 선언하고, 바로 다음 프레임에서 "
                "shot 1로 하드 컷(full frame), 설정화·패널은 다시 보이지 "
                "않는다는 3문장 헤더를 rewrite_hint로 넣으세요 "
                "[원문] #39 うきよ (2026-12-31 레퍼런스 요약)"),
            "reference_sheet_source": source,
            "missing_parts": missing_parts,
            "rewrite_hint": compile_reference_sheet_header(card),
        })
    if not exclusion_ok:
        out.append({
            "rule": "clip_reference_sheet_panel_exclusion_missing",
            "detail": (
                f"first_frame_is_reference_sheet를 켠 카드({source})에 흰 배경·"
                "패널 구분선·격자(panel grid)를 화면에 노출하지 말라는 배제 "
                "조항이 없음 — rewrite_hint(REFERENCE_SHEET_PANEL_EXCLUSION_"
                "CLAUSE)를 덧붙이세요 "
                "[원문] #39 うきよ (2026-12-31 레퍼런스 요약)"),
            "reference_sheet_source": source,
            "rewrite_hint": REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE,
        })
    return out


# ---- identity marker floor (#39 うきよ ③ — 식별점 4개 + 강성/연성 분리) ----

IDENTITY_MARKER_FLOOR_DEFAULT = 2
_IDENTITY_MARKER_KEYS = ("identity_markers", "identity_marker", "id_markers",
                         "character_markers")
_RIGID_PART_KEYS = ("rigid_parts", "rigid_part", "rigid_features",
                    "fixed_parts", "rigid")
_SOFT_PART_KEYS = ("soft_parts", "soft_part", "soft_features",
                   "flexible_parts", "soft")
_IDENTITY_SPEC_HOLDER_KEYS = ("character", "character_spec", "identity",
                              "identity_spec")
_IDENTITY_SPEC_LIST_KEYS = ("character_specs", "characters", "cast_specs")
_IDENTITY_TEXT_KEYS = ("appearance_note", "character_note", "identity_note")
# bend / stretch / deform verbs that must not be paired with a rigid part
_RIGID_DEFORM_VERB_RE = re.compile(
    r"\b(?:bend(?:s|ing|ed)?|bent|stretch(?:es|ing|ed)?|squash(?:es|ing|ed)?|"
    r"deform(?:s|ing|ed)?|warp(?:s|ing|ed)?|flex(?:es|ing|ed)?|"
    r"melt(?:s|ing|ed)?|crumpl(?:es|ing|ed)?|twist(?:s|ing|ed)?|"
    r"distort(?:s|ing|ed)?|elongat(?:es|ing|ed)?|compress(?:es|ing|ed)?|"
    r"shrink(?:s|ing|ed)?|flatten(?:s|ing|ed)?)\b|"
    r"휘어|휘지|구부|늘어나|늘어남|찌그러|변형되|변형된|변형시|일그러|"
    r"비틀어|비틀리|눌려|수축|신축",
    re.IGNORECASE)
_RIGID_NEGATION_RE = re.compile(
    r"\b(?:not|never|no|doesn'?t|does\s+not|don'?t|do\s+not|won'?t|"
    r"will\s+not|without|avoid|avoids|prevent|prevents)\b|않|없|금지|말",
    re.IGNORECASE)
# Korean negation trails the verb stem ("휘어지지 않는다") — look just after it
_RIGID_NEGATION_AFTER_RE = re.compile(r"않|없|금지|말")


def _dedupe_strings(items) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = str(item).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(str(item).strip())
    return out


def _string_list(value) -> list[str]:
    if value is None or value is False:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,;/·|\n]+", value)
        return [p.strip() for p in parts if p.strip()]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                for k in ("name", "part", "marker", "feature", "label",
                          "text"):
                    v = item.get(k)
                    if isinstance(v, str) and v.strip():
                        out.append(v.strip())
                        break
        return out
    return []


def _marker_regex(marker: str) -> re.Pattern[str]:
    marker = marker.strip()
    esc = re.escape(marker)
    pre = (r"(?<![A-Za-z0-9])"
           if marker[0].isascii() and marker[0].isalnum() else "")
    plural = (r"(?:s|es)?"
              if marker[-1].isascii() and marker[-1].isalpha() else "")
    post = (r"(?![A-Za-z0-9])"
            if marker[-1].isascii() and marker[-1].isalnum() else "")
    return re.compile(pre + esc + plural + post, re.IGNORECASE)


def _marker_in_text(marker: str, text: str) -> bool:
    if not isinstance(marker, str) or not marker.strip():
        return False
    return bool(_marker_regex(marker).search(text))


def _identity_marker_hint(markers, min_visible: int) -> str:
    listed = ", ".join(str(m) for m in markers)
    return (f"Show at least {min_visible} identity markers in every shot: "
            f"{listed}.")


def _identity_marker_specs(card: dict) -> list[tuple[str, dict]]:
    specs: list[tuple[str, dict]] = [("card", card)]
    for key in _IDENTITY_SPEC_HOLDER_KEYS:
        val = card.get(key)
        if isinstance(val, dict):
            specs.append((f"card.{key}", val))
    for key in _IDENTITY_SPEC_LIST_KEYS:
        val = card.get(key)
        if isinstance(val, (list, tuple)):
            for i, item in enumerate(val):
                if isinstance(item, dict):
                    specs.append((f"card.{key}[{i}]", item))
    return specs


def _identity_spec_collect(spec: dict):
    markers: list[str] = []
    for k in _IDENTITY_MARKER_KEYS:
        markers.extend(_string_list(spec.get(k)))
    rigid: list[str] = []
    for k in _RIGID_PART_KEYS:
        rigid.extend(_string_list(spec.get(k)))
    soft: list[str] = []
    for k in _SOFT_PART_KEYS:
        soft.extend(_string_list(spec.get(k)))
    return (_dedupe_strings(markers), _dedupe_strings(rigid),
            _dedupe_strings(soft))


def _as_int(value, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _check_identity_marker_floor(card: dict, text_keys, opts: dict):
    """Opt-in identity marker floor + rigid-part deform guard
    (2026-12-31 [원문] #39 うきよ ③)."""
    specs = []
    for label, spec in _identity_marker_specs(card):
        markers, rigid, soft = _identity_spec_collect(spec)
        if markers or rigid or soft:
            specs.append((label, spec, markers, rigid, soft))
    if not specs:
        return None  # skipped: no identity_markers / rigid_parts / soft_parts
    text = _style_rule_text(card, text_keys, _IDENTITY_TEXT_KEYS)
    has_text = bool(text.strip())
    out: list[dict] = []
    for label, spec, markers, rigid, soft in specs:
        if markers:
            # explicit min_visible_markers wins; otherwise the declared
            # shot_size/shot_scale auto-relaxes the floor (conflict #5):
            # INSERT/DETAIL -> 0, ECU/SILHOUETTE -> 1, CU/MCU/MS/WS -> 2.
            explicit_min = None
            for src in (spec, card, opts):
                if isinstance(src, dict) and "min_visible_markers" in src:
                    explicit_min = _as_int(src.get("min_visible_markers"),
                                           IDENTITY_MARKER_FLOOR_DEFAULT)
                    break
            shot_scale, _scale_key = _shot_scale_value(card, opts)
            shot_cap = _shot_scale_marker_cap(shot_scale)
            if explicit_min is not None:
                min_visible = explicit_min
            elif shot_cap is not None:
                min_visible = shot_cap
            else:
                min_visible = IDENTITY_MARKER_FLOOR_DEFAULT
            matched = [m for m in markers
                       if has_text and _marker_in_text(m, text)]
            if len(matched) < min_visible:
                missing = [m for m in markers if m not in matched]
                out.append({
                    "rule": "clip_identity_marker_floor_unmet",
                    "detail": (
                        f"{label}의 identity_markers {len(markers)}개 중 "
                        f"{len(matched)}개만 컷 프롬프트에 노출 (최소 "
                        f"{min_visible}개 필요) — 빠진 식별점: "
                        f"{', '.join(missing)}. 모든 컷에서 최소 {min_visible}개가 "
                        "보이게 프롬프트에 명시하세요 "
                        "[원문] #39 うきよ (2026-12-31 레퍼런스 요약)"),
                    "identity_source": label,
                    "min_visible_markers": min_visible,
                    "matched_markers": matched,
                    "missing_markers": missing,
                    "declared_markers": markers,
                    "rewrite_hint": _identity_marker_hint(markers, min_visible),
                })
        if rigid and has_text:
            seen_pairs: set[tuple[str, str]] = set()
            for clause in re.split(
                    r"[.,;!?\n]+|\b(?:but|while|whereas|as|when)\b|그리고|"
                    r"하지만|그런데|반면", text, flags=re.IGNORECASE):
                clause = clause.strip()
                if not clause:
                    continue
                for part in rigid:
                    if not _marker_regex(part).search(clause):
                        continue
                    for vm in _RIGID_DEFORM_VERB_RE.finditer(clause):
                        before = clause[max(0, vm.start() - 32):vm.start()]
                        after = clause[vm.end():vm.end() + 12]
                        if _RIGID_NEGATION_RE.search(before) \
                                or _RIGID_NEGATION_AFTER_RE.search(after):
                            continue
                        key = (part, clause[:120])
                        if key in seen_pairs:
                            break
                        seen_pairs.add(key)
                        out.append({
                            "rule": "clip_rigid_part_deform",
                            "detail": (
                                f"{label}의 강성 부위(rigid_parts) '{part}'가 "
                                f"같은 절에서 변형 동사 '{vm.group(0)}'와 "
                                f"직접 묶임 — \"{clause[:160]}\". 절대 변형 "
                                "안 되는 부위는 고정 서술하고 흔들림은 "
                                "soft_parts(머리·리본·꼬리 등)로 분리하세요 "
                                "[원문] #39 うきよ (2026-12-31 레퍼런스 요약)"),
                            "identity_source": label,
                            "rigid_part": part,
                            "deform_verb": vm.group(0),
                            "clause": clause[:200],
                            "soft_parts": soft or None,
                        })
                        break
    return out


# ---- 3-line repair contract (#28 PENGUINJA ③ 수정 요청 3줄 포맷) ----

REPAIR_CONTRACT_FIELDS = ("keep", "fix", "pass_criterion")
REPAIR_3LINE_HINT = (
    "Repair 3-line format — keep (남길 것: background, blocking, locked pose) / "
    "fix (고칠 것: the merged outlines) / pass_criterion (합격 눈표: what must "
    "be visible when fixed, e.g. background visible between the two "
    "outlines)."
)
_REPAIR_KEEP_KEYS = ("keep", "keep_lines", "keep_this", "남길것", "남길_것",
                     "유지")
_REPAIR_FIX_KEYS = ("fix", "fix_lines", "to_fix", "고칠것", "고칠_것",
                    "수정")
_REPAIR_PASS_KEYS = ("pass_criterion", "pass_criteria", "pass",
                     "acceptance", "acceptance_criterion", "success_criterion",
                     "visible_check", "합격눈표", "합격_눈표", "합격기준")
_REPAIR_VISIBLE_RE = re.compile(
    r"\b(?:visible|visibly|see|seen|seeing|shown|show|appears?|clear|"
    r"clearly|gap|gaps|between|background|space|reveals?|revealed|"
    r"exposed)\b|보이|보일|보여|보임|틈|간격|배경|드러나|나뉘|분리",
    re.IGNORECASE)


def _repair_requested(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in ("repair_3line_contract", "repair_mode"):
            if key in holder and _style_rule_value_on(holder.get(key)):
                return True, f"{holder_name}.{key}"
        if holder.get("repair_contract") is not None:
            return True, f"{holder_name}.repair_contract"
    return False, None


def _repair_line_value(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        parts = [str(x).strip() for x in value
                 if isinstance(x, (str, int, float)) and str(x).strip()]
        return " ".join(parts).strip()
    return ""


def _repair_pick(mapping, keys) -> str:
    if not isinstance(mapping, dict):
        return ""
    for k in keys:
        if k in mapping:
            val = _repair_line_value(mapping.get(k))
            if val:
                return val
    return ""


def _repair_contract_lines(card: dict, opts: dict) -> dict[str, str]:
    """Extract the keep / fix / pass_criterion lines ('' when missing)."""
    contract = None
    for holder in (card, opts):
        if isinstance(holder, dict) and holder.get("repair_contract") is not None:
            contract = holder.get("repair_contract")
            break
    lines = {"keep": "", "fix": "", "pass_criterion": ""}
    if isinstance(contract, dict):
        lines["keep"] = _repair_pick(contract, _REPAIR_KEEP_KEYS)
        lines["fix"] = _repair_pick(contract, _REPAIR_FIX_KEYS)
        lines["pass_criterion"] = _repair_pick(contract, _REPAIR_PASS_KEYS)
    elif isinstance(contract, (list, tuple)):
        vals = [_repair_line_value(v) for v in contract]
        for field, val in zip(REPAIR_CONTRACT_FIELDS, vals):
            lines[field] = val
    for src in (card, opts):
        if not isinstance(src, dict):
            continue
        if not lines["keep"]:
            lines["keep"] = _repair_line_value(src.get("repair_keep"))
        if not lines["fix"]:
            lines["fix"] = _repair_line_value(src.get("repair_fix"))
        if not lines["pass_criterion"]:
            lines["pass_criterion"] = _repair_line_value(
                src.get("repair_pass_criterion",
                        src.get("repair_pass_criteria")))
    if isinstance(card, dict) and card.get("repair_contract") is None:
        # repair_mode opted in without a contract block: bare card fields
        if not lines["keep"]:
            lines["keep"] = _repair_pick(card, _REPAIR_KEEP_KEYS)
        if not lines["fix"]:
            lines["fix"] = _repair_pick(card, _REPAIR_FIX_KEYS)
        if not lines["pass_criterion"]:
            lines["pass_criterion"] = _repair_pick(card, _REPAIR_PASS_KEYS)
    return lines


def _check_repair_3line_contract(card: dict, opts: dict):
    """Opt-in 3-line repair contract (2026-12-31 [원문] #28 PENGUINJA ③)."""
    requested, source = _repair_requested(card, opts)
    if not requested:
        return None  # skipped: not in repair mode / no repair_contract
    lines = _repair_contract_lines(card, opts)
    missing = [f for f in REPAIR_CONTRACT_FIELDS if not lines.get(f)]
    out: list[dict] = []
    if missing:
        out.append({
            "rule": "clip_repair_contract_incomplete",
            "detail": (
                f"repair_3line_contract({source})에 빠진 줄: "
                f"{', '.join(missing)} — 수정·재생성 요청은 3줄 포맷으로: "
                "keep(남길 것: 배경·인물 배치·확정 포즈) / fix(고칠 것: 한 "
                "덩어리로 보이는 두 윤곽) / pass_criterion(합격 눈표: 무엇이 "
                "보이면 성공인지 — 예: 두 윤곽 사이에 배경이 보일 것) "
                "[원문] #28 PENGUINJA (2026-12-31 레퍼런스 요약)"),
            "repair_source": source,
            "missing_lines": missing,
            "rewrite_hint": REPAIR_3LINE_HINT,
        })
    pass_line = lines.get("pass_criterion") or ""
    if pass_line and not _REPAIR_VISIBLE_RE.search(pass_line):
        out.append({
            "rule": "clip_repair_pass_criterion_not_visible",
            "detail": (
                f"repair_3line_contract({source})의 pass_criterion(합격 눈표) "
                f"'{pass_line[:120]}'에 화면에 보이는 결과(틈·배경·간격 등)가 "
                "없음 — '무엇이 보이면 성공인가'를 눈에 보이는 문장으로 "
                "쓰세요(예: '두 윤곽 사이에 배경(흰 눈 틈)이 보일 것') "
                "[원문] #28 PENGUINJA (2026-12-31 레퍼런스 요약)"),
            "repair_source": source,
            "pass_criterion": pass_line,
            "rewrite_hint": REPAIR_3LINE_HINT,
        })
    return out


# ---- frame drift routing (#28 PENGUINJA ① 3장 나란히 비교) ----

FRAME_DRIFT_ACTIONS = ("reference_sheet", "previous_cut_last_frame",
                       "trim_edit_point")
_FRAME_DRIFT_ACTION_INFO = {
    "reference_sheet": {
        "return_to": "first appearance reference sheet (설정화·첫 등장)",
        "reason": ("체형·비율이 다름 — 이상 프레임을 첫 등장 설정화와 나란히 "
                   "놓고 설정화·첫 등장으로 복귀"),
        "regenerate": True,
    },
    "previous_cut_last_frame": {
        "return_to": "previous cut's last frame (직전 컷 마지막 프레임)",
        "reason": ("위치·진행 방향이 다름 — 직전 컷 마지막 프레임과 나란히 "
                   "놓고 그 컷으로 복귀"),
        "regenerate": True,
    },
    "trim_edit_point": {
        "return_to": "trim edit point (프레임 트림)",
        "reason": ("형태·위치가 맞는데 동작이 두 번 반복됨 — 재생성하지 말고 "
                   "쓸 구간만 프레임 단위로 잘라 이음"),
        "regenerate": False,
    },
}
_FRAME_DRIFT_COMPARE = ("reference_sheet_first_appearance",
                        "previous_cut_last_frame", "current_bad_frame")


def diagnose_frame_drift(shape_mismatch: bool = False,
                         position_mismatch: bool = False,
                         repeated_action: bool = False) -> dict:
    """Route an off frame to its recovery source (2026-12-31 [원문] #28
    PENGUINJA ① — pure helper, no MCP tool).

    Put the first appearance reference sheet, the previous cut's last frame
    and the bad frame side by side:

    * ``shape_mismatch`` (체형·비율이 다름) -> ``"reference_sheet"``
    * ``position_mismatch`` (위치·진행 방향이 다름) ->
      ``"previous_cut_last_frame"``
    * ``repeated_action`` with shape & position matching ->
      ``"trim_edit_point"`` (do not regenerate — search the frame trim point)

    Combined flags return a prioritized ``actions`` list that keeps every
    needed step (shape first, then position, then the trim as a follow-up).
    A dict of flags may be passed as the first argument.  Returns
    ``{flags, diagnosis, primary, actions, action_names, regenerate,
    trim_only, compare}``.
    """
    if isinstance(shape_mismatch, dict) and position_mismatch is False \
            and repeated_action is False:
        spec = shape_mismatch
        shape_mismatch = _truthy(spec.get("shape_mismatch")
                                 or spec.get("shape")
                                 or spec.get("proportion_mismatch")
                                 or spec.get("shape_drift"))
        position_mismatch = _truthy(spec.get("position_mismatch")
                                    or spec.get("position")
                                    or spec.get("direction_mismatch")
                                    or spec.get("position_drift"))
        repeated_action = _truthy(spec.get("repeated_action")
                                  or spec.get("repeat_action")
                                  or spec.get("action_repeated")
                                  or spec.get("repeated"))
    shape = bool(shape_mismatch)
    position = bool(position_mismatch)
    repeated = bool(repeated_action)
    flags = {"shape_mismatch": shape, "position_mismatch": position,
             "repeated_action": repeated}
    actions: list[dict] = []

    def add(action: str, conditional: bool = False) -> None:
        info = _FRAME_DRIFT_ACTION_INFO[action]
        actions.append({
            "order": len(actions) + 1,
            "action": action,
            "return_to": info["return_to"],
            "reason": info["reason"],
            "regenerate": info["regenerate"],
            "conditional": conditional,
        })

    if shape:
        add("reference_sheet")
    if position:
        add("previous_cut_last_frame")
    if repeated:
        # trim only when shape & position match; otherwise it is a follow-up
        # step after the anchor is restored (kept, not dropped)
        add("trim_edit_point", conditional=bool(shape or position))
    if shape and position:
        diagnosis = "shape_and_position_mismatch"
    elif shape:
        diagnosis = "shape_mismatch"
    elif position:
        diagnosis = "position_mismatch"
    elif repeated:
        diagnosis = "repeated_action"
    else:
        diagnosis = "no_drift_detected"
    action_names = [a["action"] for a in actions]
    return {
        "flags": flags,
        "diagnosis": diagnosis,
        "primary": action_names[0] if action_names else None,
        "actions": actions,
        "action_names": action_names,
        "regenerate": any(a["regenerate"] for a in actions),
        "trim_only": action_names == ["trim_edit_point"],
        "compare": list(_FRAME_DRIFT_COMPARE),
    }


# ---------------------------------------------------------------------
# 2026-12-31 — opt-in @DeepDive_KR 9원칙 deterministic rules + cross-rule
# conflict resolution layer.  Warning only; 'skipped' unless declared;
# prompt-text proxy only (does not judge rendered pixels).
# [원문] @DeepDive_KR 「AI 영상 크레딧 절약 9원칙」 (2026-12-31)
# ---------------------------------------------------------------------

END_FRAME_CONDITIONS = ("is_exact_end_moment", "reachable_in_duration",
                        "result_state_not_pose",
                        "same_headcount_and_positions")
END_FRAME_CHECKLIST_HINT = (
    "End-frame 4-point checklist (use an end_frame only when all four hold): "
    "1) is_exact_end_moment — the still is the exact instant the action ends; "
    "2) reachable_in_duration — the distance is actually reachable within the "
    "clip duration; 3) result_state_not_pose — draw the changed result "
    "(broken glass, pressed pedal), not a held pose; "
    "4) same_headcount_and_positions — same number of people and the same "
    "standing positions as the start frame. Default is end frame OFF; "
    "chaining the previous clip's last frame to the next clip's START frame "
    "is allowed and is not an end frame."
)
END_FRAME_GUARD_FLAG_KEYS = ("end_frame_guard", "enforce_end_frame_guard")
_END_FRAME_DECL_KEYS = ("end_frame_spec", "end_frame_specs", "has_end_frame",
                        "end_frame")

CAMERA_FACING_GAZE_RULE_KEYS = ("enforce_non_camera_gaze",
                                "camera_facing_gaze_guard",
                                "non_camera_gaze_guard")
_FOURTH_WALL_KEYS = ("allow_fourth_wall", "allow_camera_facing",
                     "is_symbolic_loop", "symbolic_loop")
_GAZE_TO_LENS_RE = re.compile(
    r"\b(?:chest|torso|face|eyes?|gaze|eyeline|head|body)\b[^.\n]{0,32}"
    r"\b(?:toward|towards|to|into|at)\s+(?:the\s+)?(?:camera|lens)\b|"
    r"\b(?:facing|faces?|turns?\s+(?:to|toward|towards)|turned\s+"
    r"(?:to|toward|towards))\s+(?:the\s+)?(?:camera|lens)\b|"
    r"\b(?:look(?:s|ing)?|gaz(?:e|es|ing)|glanc(?:e|es|ing)|"
    r"star(?:e|es|ing))\s+(?:directly\s+|straight\s+)?(?:at|into)\s+"
    r"(?:the\s+)?(?:camera|lens)\b|"
    r"\b(?:look(?:s|ing)?|gaz(?:e|es|ing)|glanc(?:e|es|ing))\s+"
    r"(?:directly\s+)?(?:at|into)\s+(?:the\s+)?(?:viewer|audience)\b|"
    r"\b(?:camera|lens)[\s-]facing\b|"
    r"\bbreak(?:s|ing)?\s+the\s+fourth\s+wall\b|"
    r"(?:가슴|얼굴|눈|시선|몸|상체)(?:을|이|은|를)?\s*(?:카메라|렌즈)\s*"
    r"(?:쪽으로|로|를|에|에게)?|"
    r"(?:카메라|렌즈)\s*(?:를|로|쪽으로|에)?\s*향(?:해|한|하여|한다|하고|하는)|"
    r"(?:카메라|렌즈)\s*(?:정면\s*)?(?:을\s*)?(?:똑바로\s*)?응시|"
    r"카메라\s*정면|"
    r"(?:카메라|렌즈)(?:를|로|쪽으로|에)\s*(?:돌아|돌려|돌린|바라)|"
    r"4의\s*벽|제4의\s*벽",
    re.IGNORECASE)
_GAZE_NEG_RE = re.compile(
    r"\b(?:not|never|no|without|avoid|avoids|avoiding|don'?t|doesn'?t|"
    r"does\s+not|do\s+not|won'?t|will\s+not|instead\s+of|rather\s+than)\b|"
    r"않|말|금지|대신|아니라|아니고|빼고|피하",
    re.IGNORECASE)

LIGHT_BLEED_RULE_KEYS = ("enforce_light_falloff",
                         "single_color_light_bleed_guard",
                         "light_bleed_guard", "enforce_light_bleed_guard")
_COLOR_KO = (r"붉은|빨간|빨강|파란|푸른|파랑|초록|녹색|노란|노랑|보라|"
             r"자줏빛|자주빛|분홍|핑크|주황|청록|하늘색")
_COLOR_EN = (r"red|blue|green|yellow|amber|orange|purple|violet|pink|"
             r"magenta|cyan|teal|crimson|scarlet|golden")
_LIGHT_NOUN_KO = r"조명|전등|네온|램프|등불|빛"
_LIGHT_NOUN_EN = r"lighting|lights?|lamps?|neon|glow"
_COLOR_LIGHT_FWD_RE = re.compile(
    rf"(?:{_COLOR_KO}|(?<![A-Za-z])(?:{_COLOR_EN})(?![A-Za-z]))"
    rf"(?:\s+[A-Za-z가-힣]+){{0,2}}?\s*"
    rf"(?:{_LIGHT_NOUN_KO}|(?<![A-Za-z])(?:{_LIGHT_NOUN_EN})(?![A-Za-z]))",
    re.IGNORECASE)
_COLOR_LIGHT_REV_RE = re.compile(
    rf"(?:{_LIGHT_NOUN_KO}|(?<![A-Za-z])(?:{_LIGHT_NOUN_EN})(?![A-Za-z]))"
    rf"\s*(?:은|는|이|가)?\s*"
    rf"(?:is|are|was|were|turns?|becomes?|glows?)?\s*"
    rf"(?:{_COLOR_KO}|(?<![A-Za-z])(?:{_COLOR_EN})(?![A-Za-z]))",
    re.IGNORECASE)
_NATURAL_ATMOSPHERE_RE = re.compile(
    r"하늘|바다|노을|석양|일출|일몰|지평선|수평선|물결|파도|호수|강물|"
    r"그라데이션|하늘빛|바다빛|수면|해수|"
    r"\b(?:sky|skies|sea|ocean|horizon|sunset|sunrise|dawn|dusk|waves?|"
    r"water|gradient|gradients|seascape|skyline|clouds?)\b",
    re.IGNORECASE)
_LIGHT_FALLOFF_RE = re.compile(
    r"\b(?:within|inside|in)\s+(?:a\s+|the\s+)?\d+(?:\.\d+)?\s*"
    r"(?:m|meters?|metres?|ft|feet)\b|"
    r"\b\d+(?:\.\d+)?\s*(?:m|meters?|metres?)\b|"
    r"\b(?:radius|falloff|fall-off|fall\s+off|local(?:ized|ised)?|"
    r"around\s+the\s+(?:lamp|light|bulb|fixture|source)|"
    r"near\s+the\s+(?:lamp|light|bulb|fixture|source)|"
    r"spill(?:s|ing)?\s+only|only\s+within)\b|"
    r"1\s*m|1\s*미터|이내|반경|근처|주변(?:만|에만|으로|에서만)|안에서만",
    re.IGNORECASE)
_SURFACE_BASE_COLOR_RE = re.compile(
    r"회색|흰색|하얀색|회색빛|베이지|갈색|검정|검은색|원래\s*색|본래\s*색|"
    r"고유\s*색|때\s*묻은\s*흰|흰\s*천장|하얀\s*천장|회색\s*콘크리트|"
    r"콘크리트\s*본래|"
    r"\b(?:gray|grey|white|off-white|beige|brown|tan|neutral|slate|"
    r"ivory|charcoal|black|silver)\b",
    re.IGNORECASE)

HANDOFF_OBSTACLE_RULE_KEYS = ("handoff_and_obstacle_side_guard",
                              "handoff_action", "obstacle_side_required",
                              "two_hand_action")
_HANDOFF_RECIPIENT_HAND_KEYS = ("handoff_recipient_hand", "receiver_hand",
                                "handoff_receiver_hand", "recipient_hand")
_OBSTACLE_SIDE_KEYS = ("obstacle_side", "obstacle_person_side")
_HANDOFF_CUE_RE = re.compile(
    r"건네|건넨|건네받|내밀|수령|받는다|받아\s*든|hand(?:s|ed|ing)?\s+over|"
    r"\bhandover\b|\bhands?\b[^.\n]{0,24}\b(?:to|toward|over to)\b|"
    r"\b(?:gives?|passes?|offers?|extends?|holds?\s+out|takes?|accepts?)\b",
    re.IGNORECASE)
_RECEIVER_HAND_RE = re.compile(
    r"\b(?:(?:his|her|their|the|receiver'?s?)\s+)?(?:right|left)\s+hand\b"
    r"[^.\n]{0,32}\b(?:receiv|takes?|grabs?|accepts?|holds?\s+out|"
    r"reaches?)\w*|\b(?:receiv|takes?|grabs?|accepts?)\w*\b[^.\n]{0,32}"
    r"\b(?:right|left)\s+hand\b|"
    r"\b(?:with|in)\s+(?:his|her|their)\s+(?:right|left)\s+hand\b|"
    r"(?:오른손|왼손)(?:으로|을|이|에)?[^.\n]{0,12}(?:받|잡|쥐|들|내밀|뻗)|"
    r"받는\s*손|수령\s*손|(?:오른손|왼손)\s*손으로\s*받|건네받",
    re.IGNORECASE)
_OBSTACLE_RE = re.compile(
    r"난간|기둥|\brailing\b|\bbanister\b|\bpillar\b|\bcolumn\b|"
    r"\bhandrail\b|\bpost\b", re.IGNORECASE)
_OBSTACLE_SIDE_RE = re.compile(
    r"앞|뒤|안쪽|바깥쪽|왼쪽|오른쪽|옆|너머|이쪽|저쪽|"
    r"\bleft\b|\bright\b|\bbehind\b|\bin\s+front\s+of\b|\binside\b|"
    r"\boutside\b|\bbeside\b|\bnext\s+to\b|"
    r"\bon\s+the\s+(?:inner|outer|near|far|left|right)\s+side\b|"
    r"\b(?:near|far)\s+side\b", re.IGNORECASE)
_TWO_HAND_ROLES_RE = re.compile(
    r"\bleft\s+hand\b[^.\n]{0,50}\bright\s+hand\b|"
    r"\bright\s+hand\b[^.\n]{0,50}\bleft\s+hand\b|"
    r"\bone\s+hand\b[^.\n]{0,50}\b(?:the\s+)?other\s+hand\b|"
    r"\b(?:both|two)\s+hands?\b[^.\n]{0,30}\b(?:each|separate|respectively)\b|"
    r"(?:왼손|오른손)[^.\n]{0,40}(?:오른손|왼손)|"
    r"한\s*손[^.\n]{0,40}(?:다른|나머지)\s*손|"
    r"(?:양손|두\s*손)(?:으로|을|이)?\s*(?:각각|따로|나눠)",
    re.IGNORECASE)
_TWO_HAND_CUE_RE = re.compile(
    r"양손|두\s*손|\bboth\s+hands?\b|\btwo\s+hands?\b|"
    r"(?:왼손|오른손)[^.\n]{0,40}(?:오른손|왼손)|"
    r"\bleft\s+hand\b[^.\n]{0,50}\bright\s+hand\b|"
    r"\bright\s+hand\b[^.\n]{0,50}\bleft\s+hand\b",
    re.IGNORECASE)

MULTISHOT_MIN_DURATION_S = 1.0
MULTISHOT_RULE_KEYS = ("multishot_min_duration_and_carryover",
                       "multishot_cuts", "multishot_shots",
                       "carryover_states", "carryover_state")
_MULTISHOT_CUT_KEYS = ("multishot_cuts", "multishot_shots")
_CARRYOVER_KEYS = ("carryover_states", "carryover_state")
_GEN_DURATION_KEYS = ("gen_duration_s", "generation_duration_s",
                      "gen_duration", "gen_s")
_EDIT_DURATION_KEYS = ("edit_duration_s", "final_duration_s",
                       "edit_duration", "edit_s")
_GENERIC_DURATION_KEYS = ("duration_s", "duration", "length_s", "seconds",
                         "dur")
_CARRYOVER_STOP = frozenset((
    "the", "a", "an", "of", "on", "in", "with", "is", "are", "was",
    "were", "to", "and", "or", "from", "at", "by", "for", "has",
    "have", "still", "that", "this", "her", "his", "their",
))

FIRST_FRAME_MODE_CONFLICT_RULE = "clip_conflict_first_frame_mode"
_FIRST_FRAME_SHEET_KEYS = ("first_frame_is_reference_sheet",
                           "first_frame_reference_sheet",
                           "reference_sheet_first_frame")
_FRAME_CHAIN_CONFLICT_KEYS = ("frame_chain", "frame_chaining",
                              "start_frame_is_previous_last",
                              "start_frame_from_previous_last",
                              "start_frame_from_prev_last",
                              "chain_from_previous_last")
SHOT_SCALE_MARKER_CAPS = {"insert": 0, "detail": 0, "ecu": 1,
                           "silhouette": 1}


def _opt_in_source(card: dict, opts: dict, keys):
    """(requested, source) — did the card/options switch this rule on?"""
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in keys:
            if key in holder and _style_rule_value_on(holder.get(key)):
                return True, f"{holder_name}.{key}"
    return False, None


def _field_present(card: dict, opts: dict, keys):
    """(present, source, value) for a structured non-empty field."""
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in keys:
            val = holder.get(key)
            if val is None or val is False:
                continue
            if isinstance(val, str):
                s = val.strip()
                if s and s.lower() not in _STYLE_RULE_OFF_VALUES:
                    return True, f"{holder_name}.{key}", val
            elif isinstance(val, (list, tuple, dict)):
                if val:
                    return True, f"{holder_name}.{key}", val
            else:
                return True, f"{holder_name}.{key}", val
    return False, None, None


def _condition_ok(value) -> bool:
    """Truthy checklist condition (bool / non-empty string / dict)."""
    if value is None or value is False:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        return bool(s) and s not in _STYLE_RULE_OFF_VALUES
    if isinstance(value, dict):
        for k in ("ok", "met", "passed", "pass", "satisfied", "value",
                  "enabled"):
            if k in value:
                return _condition_ok(value[k])
        return bool(value)
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, (list, tuple)):
        return bool(value)
    return bool(value)


def _end_frame_spec_info(card: dict, opts: dict):
    """(spec_dict | None, declared, source) for end_frame / has_end_frame /
    end_frame_spec.  start_frame_ref / prev_end_frame_ref (chaining the
    previous clip's last frame to the next clip's START) never count."""
    declared = False
    source = None
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _END_FRAME_DECL_KEYS + END_FRAME_GUARD_FLAG_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            if isinstance(val, dict) and val and any(
                    c in val for c in END_FRAME_CONDITIONS):
                return val, True, f"{holder_name}.{key}"
            if key in _END_FRAME_DECL_KEYS and _style_rule_value_on(val):
                declared = True
                source = source or f"{holder_name}.{key}"
    return None, declared, source


def _check_end_frame_guard(card: dict, opts: dict):
    """Opt-in end-frame 4-condition guard (2026-12-31 [원문] @DeepDive_KR ①)."""
    spec, declared, source = _end_frame_spec_info(card, opts)
    requested, _req_source = _opt_in_source(card, opts,
                                            END_FRAME_GUARD_FLAG_KEYS)
    if not declared and not requested:
        return None  # skipped: no end frame declared (start-frame chaining is OK)
    if spec is None:
        if not declared:
            return []  # opted in, but the card uses no end frame -> pass
        return [{
            "rule": "clip_end_frame_checklist_missing",
            "detail": (
                f"끝 프레임({source})을 선언했지만 4조건 체크리스트가 없음 — "
                "기본은 끝 프레임 OFF이고, 넣으려면 end_frame_spec에 "
                "is_exact_end_moment · reachable_in_duration · "
                "result_state_not_pose · same_headcount_and_positions를 모두 "
                "선언해야 합니다 [원문] @DeepDive_KR 9원칙 ① (2026-12-31)"),
            "end_frame_source": source,
            "missing_conditions": list(END_FRAME_CONDITIONS),
            "rewrite_hint": END_FRAME_CHECKLIST_HINT,
        }]
    missing = [c for c in END_FRAME_CONDITIONS
               if not _condition_ok(spec.get(c))]
    if missing:
        return [{
            "rule": "clip_end_frame_spec_incomplete",
            "detail": (
                f"end_frame_spec({source})의 4조건 중 빠짐/거짓: "
                f"{', '.join(missing)} — 4조건을 모두 참으로 선언하세요 "
                "[원문] @DeepDive_KR 9원칙 ① (2026-12-31)"),
            "end_frame_source": source,
            "missing_conditions": missing,
            "declared_conditions": list(END_FRAME_CONDITIONS),
            "rewrite_hint": END_FRAME_CHECKLIST_HINT,
        }]
    return []


def _check_camera_facing_gaze_guard(card: dict, text_keys, opts: dict):
    """Opt-in non-camera gaze guard (2026-12-31 [원문] @DeepDive_KR ④)."""
    requested, source = _opt_in_source(card, opts,
                                       CAMERA_FACING_GAZE_RULE_KEYS)
    if not requested:
        return None  # skipped: not opted in
    text = _style_rule_text(card, text_keys,
                            ("gaze_note", "eyeline_note", "gaze"))
    if not text.strip():
        return []
    # conflict breakthrough #3: closed-loop / symbolic composition or an
    # explicit allow_fourth_wall auto-allows fourth-wall gaze.
    mucha_on, _mucha_src = _style_rule_requested(card, opts, "mucha")
    allowed = bool(mucha_on)
    for holder in (card, opts):
        if not isinstance(holder, dict):
            continue
        for key in _FOURTH_WALL_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                allowed = True
    matches: list[str] = []
    for clause in re.split(r"[.!?;\n]+", text):
        clause = clause.strip()
        if not clause:
            continue
        for m in _GAZE_TO_LENS_RE.finditer(clause):
            before = clause[max(0, m.start() - 36):m.start()]
            after = clause[m.end():m.end() + 16]
            if _GAZE_NEG_RE.search(before) or _GAZE_NEG_RE.search(after):
                continue
            matches.append(m.group(0).strip()[:80])
    matches = list(dict.fromkeys(matches))
    if not matches or allowed:
        return []
    return [{
        "rule": "clip_camera_facing_gaze",
        "detail": (
            f"배우의 가슴·얼굴·눈이 렌즈를 향하는 지시({'; '.join(matches[:3])}) "
            "— 상대나 하는 일을 향하게 고치세요. 얼굴이 꼭 필요하면 배우 대신 "
            "카메라를 상대 어깨 너머로 이동(의도한 4의 벽이면 "
            "allow_fourth_wall: true / is_symbolic_loop: true) "
            "[원문] @DeepDive_KR 9원칙 ④ (2026-12-31)"),
        "gaze_source": source,
        "matches": matches,
        "allow_flag": "allow_fourth_wall",
    }]


def _check_single_color_light_bleed_guard(card: dict, text_keys, opts: dict):
    """Opt-in colored-light falloff / base-color guard
    (2026-12-31 [원문] @DeepDive_KR ⑤)."""
    requested, source = _opt_in_source(card, opts, LIGHT_BLEED_RULE_KEYS)
    if not requested:
        return None  # skipped: not opted in
    text = _style_rule_text(card, text_keys,
                            ("lighting_note", "light_note", "lighting"))
    if not text.strip():
        return []
    phrases: list[str] = []
    for clause in re.split(r"[.!?;\n]+", text):
        clause = clause.strip()
        if not clause:
            continue
        found = [m.group(0).strip()
                 for m in _COLOR_LIGHT_FWD_RE.finditer(clause)]
        found += [m.group(0).strip()
                  for m in _COLOR_LIGHT_REV_RE.finditer(clause)]
        if not found:
            continue
        # conflict breakthrough #2: natural atmospheric gradients are exempt
        if _NATURAL_ATMOSPHERE_RE.search(clause):
            continue
        phrases.extend(found)
    phrases = list(dict.fromkeys(phrases))
    if not phrases:
        return []
    missing: list[str] = []
    if not _LIGHT_FALLOFF_RE.search(text):
        missing.append("local_falloff_constraint")
    if not _SURFACE_BASE_COLOR_RE.search(text):
        missing.append("surface_base_colors")
    if not missing:
        return []
    return [{
        "rule": "clip_single_color_light_bleed",
        "detail": (
            f"색 이름만 있는 인공/국소 조명 표현({'; '.join(phrases[:3])})에 "
            f"빠진 항목: {', '.join(missing)} — 물건마다 원래 색을 명시(회색 "
            "콘크리트·때 묻은 흰 천장)하고 불빛 색은 전등 1m 이내로 "
            "제한(localized/within 1m/falloff)하세요 "
            "[원문] @DeepDive_KR 9원칙 ⑤ (2026-12-31)"),
        "light_source": source,
        "colored_phrases": phrases,
        "missing": missing,
        "rewrite_hint": (
            "Name each surface's base color (e.g. gray concrete walls, a "
            "stained white ceiling) and keep the colored light local — within "
            "1 m of the lamp (localized falloff)."),
    }]


def _check_handoff_and_obstacle_side_guard(card: dict, text_keys, opts: dict):
    """Opt-in handoff-hand / obstacle-side / two-hand roles guard
    (2026-12-31 [원문] @DeepDive_KR ⑧·⑨)."""
    master, _msrc = _opt_in_source(card, opts,
                                   ("handoff_and_obstacle_side_guard",))
    handoff_flag, _hsrc = _opt_in_source(card, opts, ("handoff_action",))
    obstacle_flag, _osrc = _opt_in_source(card, opts,
                                          ("obstacle_side_required",))
    twohand_flag, _tsrc = _opt_in_source(card, opts, ("two_hand_action",))
    handoff_field, handoff_field_src, _hv = _field_present(
        card, opts, _HANDOFF_RECIPIENT_HAND_KEYS)
    obstacle_field, obstacle_field_src, _ov = _field_present(
        card, opts, _OBSTACLE_SIDE_KEYS)
    if not (master or handoff_flag or obstacle_flag or twohand_flag
            or handoff_field or obstacle_field):
        return None  # skipped: not opted in
    text = _style_rule_text(card, text_keys,
                            ("handoff_note", "action_note", "shot_note"))
    has_text = bool(text.strip())
    out: list[dict] = []

    # (1) handoff — which hand does the receiver use?
    if (handoff_flag or master) and not handoff_field:
        run = bool(handoff_flag) or bool(_HANDOFF_CUE_RE.search(text))
        if run and not (has_text and _RECEIVER_HAND_RE.search(text)):
            out.append({
                "rule": "clip_handoff_recipient_hand_missing",
                "detail": (
                    "건네는 물건을 받는 사람이 어느 손으로 받는지가 프롬프트에 "
                    "없음 — '오른손으로 받는다'/'takes it with her left hand' "
                    "또는 handoff_recipient_hand 필드로 명시하세요(안 적으면 "
                    "봉투가 가슴에 붙음) "
                    "[원문] @DeepDive_KR 9원칙 ⑧ (2026-12-31)"),
                "rewrite_hint": (
                    "The receiver takes it with her right hand (name the "
                    "receiving hand explicitly)."),
            })

    # (2) rigid obstacle — which side is the person on?
    if (obstacle_flag or master) and not obstacle_field:
        if has_text:
            seen_obstacles: set[tuple[str, str]] = set()
            for clause in re.split(r"[.!?;\n]+", text):
                clause = clause.strip()
                if not clause:
                    continue
                for m in _OBSTACLE_RE.finditer(clause):
                    if _OBSTACLE_SIDE_RE.search(clause):
                        continue
                    key = (m.group(0), clause[:120])
                    if key in seen_obstacles:
                        continue
                    seen_obstacles.add(key)
                    out.append({
                        "rule": "clip_obstacle_side_missing",
                        "detail": (
                            f"단단한 물건 '{m.group(0)}'이 나오는데 사람이 어느 "
                            f"쪽에 있는지가 없음 — \"{clause[:160]}\". "
                            "앞/뒤/안쪽/바깥쪽/왼쪽/오른쪽/behind/in front of "
                            "또는 obstacle_side 필드로 명시하세요(관통 방지) "
                            "[원문] @DeepDive_KR 9원칙 ⑨ (2026-12-31)"),
                        "obstacle": m.group(0),
                        "clause": clause[:200],
                        "rewrite_hint": (
                            "Say which side of the railing/pillar the person is "
                            "on (e.g. 'he stands in front of the railing')."),
                    })

    # (3) two-handed task — roles of both hands
    if (twohand_flag or master):
        run = bool(twohand_flag) or bool(_TWO_HAND_CUE_RE.search(text))
        if run and not (has_text and _TWO_HAND_ROLES_RE.search(text)):
            out.append({
                "rule": "clip_two_hand_roles_missing",
                "detail": (
                    "양손 동작인데 양손 각각의 역할이 프롬프트에 없음 — "
                    "'한 손은 고정, 다른 손은 동작'/'left hand … right hand …' "
                    "처럼 양손의 역할을 각각 명시하세요 "
                    "[원문] @DeepDive_KR 9원칙 ⑧ (2026-12-31)"),
                "rewrite_hint": (
                    "Both hands: the left hand holds the frame steady while "
                    "the right hand pulls the latch."),
            })
    return out


def _duration_number(value):
    """Parse a duration field (number or '0.35s' / '0.35초' / '350ms')."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        s = value.strip().lower()
        ms = re.match(r"^(\d+(?:\.\d+)?)\s*ms$", s)
        if ms:
            return float(ms.group(1)) / 1000.0
        s = s.replace("seconds", "").replace("second", "")
        s = s.replace("secs", "").replace("sec", "").replace("초", "")
        s = s.rstrip("s").strip()
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _cut_duration_value(cut, keys):
    if isinstance(cut, dict):
        for k in keys:
            if k in cut:
                n = _duration_number(cut.get(k))
                if n is not None:
                    return n, k
    elif isinstance(cut, (int, float)) and not isinstance(cut, bool):
        return float(cut), "value"
    return None, None


def _multishot_cuts_value(card: dict, opts: dict):
    for holder in (card, opts):
        if not isinstance(holder, dict):
            continue
        for key in _MULTISHOT_CUT_KEYS:
            if key in holder and isinstance(holder.get(key), (list, tuple)):
                return list(holder.get(key))
    return None


def _carryover_states_value(card: dict, opts: dict):
    for holder in (card, opts):
        if not isinstance(holder, dict):
            continue
        for key in _CARRYOVER_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            if isinstance(val, str):
                return [p.strip() for p in re.split(r"[,;/|\n]+", val)
                        if p.strip()]
            if isinstance(val, (list, tuple)):
                return list(val)
    return None


def _carryover_state_present(state: str, text: str) -> bool:
    if not isinstance(state, str) or not state.strip():
        return True
    if not text or not text.strip():
        return False
    low_text = text.lower()
    low_state = state.lower().strip()
    if low_state in low_text:
        return True
    tokens = re.findall(r"[A-Za-z0-9]+|[가-힣]+", low_state)
    meaningful: list[str] = []
    for t in tokens:
        if re.match(r"^[a-z0-9]+$", t):
            if len(t) < 3 or t in _CARRYOVER_STOP:
                continue
        elif len(t) < 2:
            continue
        meaningful.append(t)
    if not meaningful:
        return False
    for t in meaningful:
        if t.isascii():
            if not _marker_in_text(t, text):
                return False
        elif t not in low_text:
            return False
    return True


def _check_multishot_min_duration_and_carryover(card: dict, text_keys,
                                                opts: dict):
    """Opt-in multishot min generation duration + carryover state guard
    (2026-12-31 [원문] @DeepDive_KR ②·⑦)."""
    cuts = _multishot_cuts_value(card, opts)
    states = _carryover_states_value(card, opts)
    if cuts is None and states is None:
        return None  # skipped: no multishot_cuts / carryover_states declared
    out: list[dict] = []
    if cuts is not None:
        for idx, cut in enumerate(cuts):
            cut_id = None
            if isinstance(cut, dict):
                for k in ("cut_id", "id", "name", "shot", "cut"):
                    v = cut.get(k)
                    if isinstance(v, (str, int)) and str(v).strip():
                        cut_id = str(v).strip()
                        break
            gen, gen_key = _cut_duration_value(cut, _GEN_DURATION_KEYS)
            edit, edit_key = _cut_duration_value(cut, _EDIT_DURATION_KEYS)
            generic, generic_key = _cut_duration_value(
                cut, _GENERIC_DURATION_KEYS)
            if gen is None and generic is not None:
                gen, gen_key = generic, generic_key
            label = f"multishot_cuts[{idx}]" + (f" ({cut_id})" if cut_id else "")
            if gen is not None and gen < MULTISHOT_MIN_DURATION_S:
                out.append({
                    "rule": "clip_multishot_cut_too_short",
                    "detail": (
                        f"{label}의 생성 길이 {gen_key}={gen:g}s < "
                        f"{MULTISHOT_MIN_DURATION_S:g}s — 컷당 1초 안팎으로 "
                        "적으세요(0.35초 같은 짧은 컷은 비슷한 컷들이 합쳐짐). "
                        "짧게 자르는 건 편집에서: edit_duration_s로 적으면 "
                        "'trim in post' [원문] @DeepDive_KR 9원칙 ② (2026-12-31)"),
                    "cut_index": idx,
                    "cut_id": cut_id,
                    "duration_s": gen,
                    "duration_key": gen_key,
                    "min_duration_s": MULTISHOT_MIN_DURATION_S,
                })
            # conflict breakthrough #4: a short edit_duration_s is allowed —
            # generation keeps the >= 1.0 s buffer, the trim happens in post.
            if edit is not None and edit < MULTISHOT_MIN_DURATION_S:
                out.append({
                    "info_only": True,
                    "kind": "conflict_resolution",
                    "conflict": "multishot_min_duration_vs_fast_cut",
                    "note": "trim in post",
                    "note_ko": (
                        f"{label}의 편집 길이 {edit_key}={edit:g}s < 1s — "
                        "생성은 gen_duration_s(>=1s)로 넉넉히 뽑고 편집에서 "
                        "자릅니다 (trim in post)"),
                    "cut_index": idx,
                    "cut_id": cut_id,
                    "edit_duration_s": edit,
                    "gen_duration_s": gen,
                })
    if states is not None:
        parts = [t for _k, t in _collect_prompt_text(card, text_keys)]
        for key in ("shot_prompt", "current_prompt", "shot_prompt_text"):
            if key in card:
                parts.extend(_flatten_strings(card.get(key)))
        for cut in cuts or []:
            if isinstance(cut, dict):
                for k in ("prompt", "prompt_text", "text", "shot_prompt"):
                    val = cut.get(k)
                    if isinstance(val, str) and val.strip():
                        parts.append(val)
        text = "\n".join(p for p in parts if isinstance(p, str)
                        and p.strip())
        for i, st in enumerate(states or []):
            label = st
            if isinstance(st, dict):
                label = None
                for k in ("state", "name", "label", "text", "what"):
                    v = st.get(k)
                    if isinstance(v, str) and v.strip():
                        label = v.strip()
                        break
            if not isinstance(label, str) or not label.strip():
                continue
            if not _carryover_state_present(label, text):
                out.append({
                    "rule": "clip_carryover_state_missing",
                    "detail": (
                        f"carryover_states[{i}] '{label}'이 현재 샷 프롬프트에 "
                        "없음 — AI는 앞 컷을 기억하지 못하므로 깨짐·부상·젖음·"
                        "소품 상태를 다음 컷마다 전부 다시 기재하세요 "
                        "[원문] @DeepDive_KR 9원칙 ⑦ (2026-12-31)"),
                    "state": label,
                    "state_index": i,
                    "rewrite_hint": (
                        f"Carry over from the previous cut: {label} (repeat "
                        "it verbatim in this shot prompt)."),
                })
    return out


def _shot_scale_value(card: dict, opts: dict):
    for holder in (card, opts):
        if not isinstance(holder, dict):
            continue
        for key in ("shot_size", "shot_scale"):
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip(), key
    return None, None


def _shot_scale_marker_cap(shot_scale) -> int | None:
    """Identity marker floor cap for a declared shot scale (conflict #5):
    INSERT/DETAIL -> 0, ECU/SILHOUETTE -> 1, CU/MCU/MS/WS -> 2 (default),
    unknown -> None (keep the default)."""
    if isinstance(shot_scale, (tuple, list)):
        shot_scale = shot_scale[0] if shot_scale else None
    if not isinstance(shot_scale, str) or not shot_scale.strip():
        return None
    s = shot_scale.strip().lower().replace("_", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s)
    if "insert" in s or "detail" in s or "디테일" in s:
        return SHOT_SCALE_MARKER_CAPS["insert"]
    if re.search(r"\becu\b", s) or "extreme close" in s or "익스트림" in s \
            or "극접" in s:
        return SHOT_SCALE_MARKER_CAPS["ecu"]
    if "silhouette" in s or "실루엣" in s:
        return SHOT_SCALE_MARKER_CAPS["silhouette"]
    if re.search(r"\b(?:cu|mcu|ms|ws|mws|close ?up|medium|wide|full shot)\b",
                 s):
        return 2
    return None


def _check_rule_conflict_resolution(card: dict, opts: dict):
    """Lightweight deterministic cross-rule conflict detector/resolver
    (2026-12-31).  Returns None when no conflict pair is present."""
    out: list[dict] = []

    # --- #1 reference_sheet_leak_guard vs frame_chain / end_frame_guard ---
    sheet_src = None
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _FIRST_FRAME_SHEET_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                sheet_src = f"{holder_name}.{key}"
                break
        if sheet_src:
            break
    chain_src = None
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _FRAME_CHAIN_CONFLICT_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                chain_src = f"{holder_name}.{key}"
                break
        if chain_src:
            break
        for key in ("start_frame_ref", "start_frame_source"):
            val = holder.get(key)
            if isinstance(val, str) and val.strip() \
                    and _source_kind(val) == "prev_end_frame":
                chain_src = f"{holder_name}.{key}"
                break
        if chain_src:
            break
    if sheet_src and chain_src:
        out.append({
            "rule": FIRST_FRAME_MODE_CONFLICT_RULE,
            "detail": (
                "규칙 충돌: 설정화 첫 프레임(first_frame_is_reference_sheet="
                f"{sheet_src})과 프레임 체이닝({chain_src})이 동시에 켜짐 — "
                "프레임1은 하나뿐입니다. previous_last_frame을 프레임1로 두고 "
                "설정화는 @ImageN 디자인 레퍼런스 슬롯으로 옮기거나(권장), "
                "체이닝을 끄세요 [규칙 충돌 해소] (2026-12-31)"),
            "conflict": "reference_sheet_vs_frame_chain",
            "conflict_sources": {"reference_sheet": sheet_src,
                                 "frame_chain": chain_src},
            "resolution": {
                "preferred": ("keep_previous_last_frame_as_frame1_and_move_"
                              "reference_sheet_to_imageN_slot"),
                "preferred_ko": (
                    "previous_last_frame을 프레임1로 유지하고 설정화는 "
                    "@ImageN 디자인 레퍼런스 슬롯으로 이동"),
                "alternative": "disable_frame_chaining",
                "alternative_ko": (
                    "frame_chain/start_frame_is_previous_last를 끄기"),
                "keep_as_frame1": "previous_last_frame",
                "move_reference_sheet_to": "@ImageN design-reference slot",
            },
            "advice": (
                "Keep previous_last_frame as frame 1 and move the reference "
                "sheet to an @ImageN design-reference slot (or disable "
                "chaining)."),
        })

    # --- #2 light bleed guard vs natural sky/sea gradient ---
    light_on, light_src = _opt_in_source(card, opts, LIGHT_BLEED_RULE_KEYS)
    sky_on, sky_src = _style_rule_requested(card, opts, "sky")
    if light_on and sky_on:
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "light_bleed_vs_natural_gradient",
            "note": ("natural atmospheric gradients are exempt from "
                     "single_color_light_bleed_guard"),
            "note_ko": (
                "자연 대기 그라데이션(하늘·바다·그라데이션/sky·sea·ocean·"
                "gradient)은 single_color_light_bleed_guard에서 제외 — "
                "인공/국소 조명 표현(조명·전등·네온·램프·lighting·lamp·neon)만 "
                "검사"),
            "sources": {"light_bleed": light_src, "sky_cloud_sea": sky_src},
        })

    # --- #3 camera-facing gaze guard vs Mucha closed-loop / symbolic loop ---
    gaze_on, gaze_src = _opt_in_source(card, opts,
                                       CAMERA_FACING_GAZE_RULE_KEYS)
    mucha_on, mucha_src = _style_rule_requested(card, opts, "mucha")
    symbolic_src = None
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in ("is_symbolic_loop", "symbolic_loop"):
            if key in holder and _style_rule_value_on(holder.get(key)):
                symbolic_src = f"{holder_name}.{key}"
                break
        if symbolic_src:
            break
    if gaze_on and (mucha_on or symbolic_src):
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "camera_facing_gaze_vs_symbolic_loop",
            "note": ("fourth-wall gaze auto-allowed for a symbolic / "
                     "closed-loop composition"),
            "note_ko": (
                "상징적 폐루프 구도(mucha_closed_loop_gaze/is_symbolic_loop)는 "
                "4의 벽 시선을 자동 허용 — 서사 상호작용 컷의 의도치 않은 "
                "렌즈 응시만 경고"),
            "sources": {"gaze_guard": gaze_src,
                        "symbolic_loop": mucha_src or symbolic_src},
        })

    # --- #5 identity marker floor vs shot scale (ECU/INSERT/DETAIL/SIL) ---
    identity_declared = False
    for label, spec in _identity_marker_specs(card):
        markers, rigid, soft = _identity_spec_collect(spec)
        if markers or rigid or soft:
            identity_declared = True
            break
    shot_scale, scale_key = _shot_scale_value(card, opts)
    cap = _shot_scale_marker_cap(shot_scale)
    if identity_declared and cap is not None and cap != 2:
        explicit_min = None
        for holder in (card, opts):
            if isinstance(holder, dict) and "min_visible_markers" in holder:
                explicit_min = _as_int(holder.get("min_visible_markers"),
                                       IDENTITY_MARKER_FLOOR_DEFAULT)
                break
        if explicit_min is None:
            out.append({
                "info_only": True,
                "kind": "conflict_resolution",
                "conflict": "identity_marker_floor_vs_shot_scale",
                "note": (f"min_visible_markers auto-relaxed to {cap} for "
                         f"shot scale '{shot_scale}'"),
                "note_ko": (
                    f"샷 스케일({scale_key}={shot_scale})에 맞게 식별점 하한을 "
                    f"{IDENTITY_MARKER_FLOOR_DEFAULT}→{cap}로 자동 완화"),
                "shot_scale": shot_scale,
                "shot_scale_key": scale_key,
                "min_visible_markers": cap,
                "default_min_visible_markers": IDENTITY_MARKER_FLOOR_DEFAULT,
            })

    # ==================================================================
    # 2026-12-31 kolbo failure-catalog conflicts (#6-#10) — MIT
    # Zoharvan12/kolbo-skills (failure-catalog.md + blocking-continuity.md)
    # ==================================================================
    text_keys = tuple(opts.get("text_keys") or _TEXT_KEYS)
    prompt_text = _style_rule_text(card, text_keys, ())

    # --- #6 no_prior_take_frame_ref (Seedance multi-DNA) vs Flow single-I2V
    #        chaining (frame_chain / end_frame_guard) ------------------
    mode, mode_src, _mode_raw = _model_mode_value(card, opts)
    chain_src = _flow_chain_source(card, opts)
    if mode == MODEL_MODE_FLOW_I2V_CHAIN:
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "no_prior_take_frame_vs_frame_chain",
            "note": ("model_mode=flow_i2v_chain: Flow single-I2V chaining "
                     "(previous last frame -> next START frame) is "
                     "legitimate; no_prior_take_frame_ref is skipped "
                     "(conflict_resolved_flow_i2v_chain)"),
            "note_ko": (
                "규칙 충돌 해소: Flow 단일 I2V 체이닝 모드(model_mode="
                "flow_i2v_chain)에서는 앞 컷 마지막 프레임→다음 컷 시작 "
                "체이닝이 정상이라 Seedance 전용 no_prior_take_frame_ref를 "
                "건너받(unexecuted_reason=conflict_resolved_flow_i2v_chain)"),
            "guard": "no_prior_take_frame_ref",
            "guard_status": "skipped",
            "unexecuted_reason": "conflict_resolved_flow_i2v_chain",
            "sources": {"model_mode": mode_src,
                        **({"flow_chain": chain_src} if chain_src else {})},
        })
    elif mode == MODEL_MODE_SEEDANCE_MULTI_DNA and chain_src:
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "no_prior_take_frame_vs_frame_chain",
            "note": ("model_mode=seedance_multi_dna wins: Flow single-I2V "
                     "chaining (frame_chain / end_frame) conflicts with the "
                     "Seedance pre-payment rule — drop the prior-take frame "
                     "reference and pass character/location Visual DNA + "
                     "prompt + @Audio"),
            "note_ko": (
                "규칙 충돌 해소: seedance_multi_dna 모드에서는 Flow식 "
                "frame_chain/끝 프레임 체이닝 대신 캐릭터·장소 Visual DNA + "
                "프롬프트 + @Audio 참조를 넘김(우선: 체이닝 제거)"),
            "guard": "no_prior_take_frame_ref",
            "resolution": {
                "preferred": "drop_frame_chain_use_character_location_dna",
                "preferred_ko": ("frame_chain 제거, 캐릭터·장소 Visual DNA + "
                                 "프롬프트 + @Audio로 대체"),
            },
            "sources": {"model_mode": mode_src, "flow_chain": chain_src},
        })

    # --- #7 no_music_extended_guard vs MV/BGM track ---------------------
    audio_policy, audio_src = _audio_policy_value(card, opts)
    if _is_music_mode_policy(audio_policy):
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "no_music_vs_music_mode",
            "note": ("audio_policy=music/bgm: the MV/BGM track owns the "
                     "sound; no_music_extended_guard is skipped "
                     "(conflict_resolved_music_mode)"),
            "note_ko": (
                "규칙 충돌 해소: MV/BGM 트랙(audio_policy=music/bgm)에서는 "
                "사운드를 트랙이 소유하므로 no_music_extended_guard를 건너받"
                "(unexecuted_reason=conflict_resolved_music_mode)"),
            "guard": "no_music_extended_guard",
            "guard_status": "skipped",
            "unexecuted_reason": "conflict_resolved_music_mode",
            "sources": {"audio_policy": audio_src},
        })

    # --- #8 call_budget_and_start_state_guard vs fast MV montage --------
    call_shots, call_shots_src = _call_shots_value(card, opts)
    call_dur, call_dur_src = _call_duration_value(card, opts)
    edit_src = None
    if card.get("edit_duration_s") is not None \
            or card.get("edit_s") is not None:
        edit_src = "card.edit_duration_s"
    for idx_cut, cut in enumerate(call_shots or []):
        if isinstance(cut, dict) and any(k in cut for k in _EDIT_DURATION_KEYS):
            edit_src = edit_src or (
                f"{call_shots_src}[{idx_cut}].edit_duration_s")
    multishot_cuts = _multishot_cuts_value(card, opts)
    for cut in multishot_cuts or []:
        if isinstance(cut, dict) and any(k in cut for k in _EDIT_DURATION_KEYS):
            edit_src = edit_src or "multishot_cuts.edit_duration_s"
    if multishot_cuts is not None and edit_src is None:
        edit_src = "card.multishot_cuts"
    if (call_shots is not None or call_dur is not None) and edit_src:
        out.append({
            "info_only": True,
            "kind": "conflict_resolution",
            "conflict": "call_budget_vs_fast_mv_montage",
            "note": ("fast MV montage (edit_duration_s) vs call budget: "
                     "only gen_duration_s and shots marked dialogue/props/"
                     "contact count toward <= 7 shots / <= 20 s (repair "
                     "<= 5 / <= 14 s); a short edit_duration_s is an edit "
                     "concern (trim in post)"),
            "note_ko": (
                "규칙 충돌 해소: 빠른 MV 몽타주(edit_duration_s) vs 콜 예산 — "
                "예산에는 dialogue/props/contact 표시 컷의 gen_duration_s만 "
                "셈(일반 ≤7컷/≤20초, repair ≤5컷/≤14초), 짧은 "
                "edit_duration_s는 편집 몫(trim in post)"),
            "guard": "call_budget_and_start_state_guard",
            "resolution": {
                "counted_duration_field": "gen_duration_s",
                "counted_shots": "dialogue|props|contact",
                "edit_duration_policy": "trim in post",
            },
            "sources": {"call_metadata": call_shots_src or call_dur_src,
                        "edit_duration": edit_src},
        })

    # --- #9 realtime guard vs intentional slow motion -------------------
    if _slowmo_intended(card, opts):
        rp, rp_src = _realtime_policy_value(card, opts)
        sm, sm_src = _slowmo_decl(card, opts)
        jb, jb_src = _jump_beat_declared(card, opts)
        ac, ac_src = _action_shot_declared(card, opts)
        if rp is not None or sm is not None or jb or ac:
            out.append({
                "info_only": True,
                "kind": "conflict_resolution",
                "conflict": "realtime_vs_intentional_slowmo",
                "note": ("slow motion is the point of this beat — the "
                         "real-time policy guard passes for this beat "
                         "(no real-time wording required)"),
                "note_ko": (
                    "규칙 충돌 해소: 이 비트는 슬로모션이 의도된 비트"
                    "(slow_motion: true / intentional_slowmo) — 실시간·"
                    "무슬로모션 문구를 요구하지 않고 통과"),
                "guard": "realtime_no_slowmo_and_jump_beats",
                "guard_status": "pass",
                "sources": {k: v for k, v in (
                    ("realtime_policy", rp_src), ("slow_motion", sm_src),
                    ("jump_beat", jb_src), ("action_shot", ac_src)) if v},
            })

    # --- #10 camera axis flip vs explicit transition --------------------
    axis_side, axis_src = _axis_side_declared(card, opts)
    prev_side, prev_axis_src = _prev_axis_side(card, opts)
    if axis_side and prev_side and axis_side != prev_side:
        geo_text, _geo_src = _geography_block_text(card, opts)
        combined = "\n".join(p for p in (prompt_text, geo_text)
                              if p and p.strip())
        tr_src = _explicit_axis_transition(card, opts, combined)
        if tr_src:
            out.append({
                "info_only": True,
                "kind": "conflict_resolution",
                "conflict": "camera_axis_flip_vs_explicit_transition",
                "note": ("camera.axis_side flips across consecutive shots "
                         "with an explicit transition — allowed (name the "
                         "camera-side change in the edit plan)"),
                "note_ko": (
                    "규칙 충돌 해소: camera.axis_side가 이웃 컷과 다르지만 "
                    "명시적 축 전환(axis_cross/transition/문장)이 있어 "
                    "경고 없이 통과"),
                "guard": "camera_axis_side_and_geography",
                "guard_status": "pass",
                "sources": {"axis_side": axis_src,
                            "prev_axis_side": prev_axis_src,
                            "transition": tr_src},
            })
    return out or None  # skipped when no conflict pair is present


# ======================================================================
# 2026-12-31 — opt-in kolbo failure-catalog rules (7 checks)
#
# [원문] Zoharvan12/kolbo-skills (MIT License, Copyright (c) 2026 Kolbo.AI)
#        kolbo-creative-director/references/failure-catalog.md
#        kolbo-creative-director/references/blocking-continuity.md
#        (repository pushed 2026-12-29; failure-catalog.md commit
#         f7990ae4af38d6416f6acd37a8d560d1c6284028)
# Deterministic prompt/field lint only — warning only, opt-in (0 LLM calls,
# 0 new MCP tools -> 55 stay).  A check that cannot run on the card returns a
# skip sentinel (_skip_result) so the verdict carries checks[name] ==
# "skipped" AND an explicit out["unexecuted"] record
# {check, status: "skipped", unexecuted_reason} — never a silent fake pass.
# ======================================================================

UNEXECUTED_REASONS = (
    "model_mode_undeclared",
    "conflict_resolved_flow_i2v_chain",
    "camera_axis_undeclared",
    "motion_policy_undeclared",
    "fewer_than_two_cast_tags",
    "conflict_resolved_music_mode",
    "no_music_policy_undeclared",
    "cast_tags_undeclared",
    "call_metadata_undeclared",
    "call_index_undeclared",
)

MODEL_MODE_SEEDANCE_MULTI_DNA = "seedance_multi_dna"
MODEL_MODE_FLOW_I2V_CHAIN = "flow_i2v_chain"


def _skip_result(unexecuted_reason: str, sub_check: str | None = None,
                 detail: str | None = None) -> dict:
    """Skip sentinel: this check did NOT execute on the card and says WHY
    (``checks[name] == "skipped"`` + an explicit ``unexecuted_reason`` record
    in ``out["unexecuted"]``)."""
    out: dict = {"_unexecuted_reason": unexecuted_reason}
    if sub_check:
        out["sub_check"] = sub_check
    if detail:
        out["unexecuted_detail"] = detail
    return out


# ---- 1. no_prior_take_frame_ref --------------------------------------

_MODEL_MODE_KEYS = ("model_mode", "model_pipeline_mode")
_PRIOR_TAKE_DECL_KEYS = ("storyboard_still", "storyboard_ref",
                         "use_storyboard_still", "use_prior_take_frame",
                         "prior_take_frame", "use_previous_take_frame")
_PRIOR_TAKE_STRING_KEYS = ("reference_kind", "ref_kind", "reference_type",
                           "reference_source", "reference_mode")
_PRIOR_TAKE_LIST_KEYS = ("refs", "references", "reference_images",
                         "reference_attachments", "reference_inputs")
_PRIOR_TAKE_USER_KEYS = ("user_requested_reference",
                         "allow_prior_take_frame",
                         "user_requested_prior_frame",
                         "user_requested_storyboard")
_PRIOR_TAKE_TOKENS = ("storyboard", "conti", "콘티", "스토리보드",
                      "previous take", "prior take", "earlier take",
                      "another take", "other take",
                      "last frame of the previous",
                      "previous clip's last frame",
                      "previous clip last frame", "prev_end_frame",
                      "previous end frame",
                      "이전 테이크", "앞 테이크", "다른 테이크",
                      "지난 테이크", "이전 컷의 마지막", "앞 컷의 마지막",
                      "앞 컷 마지막")


def _model_mode_value(card: dict, opts: dict):
    """(normalized_mode | None, source, raw): 'seedance_multi_dna' or
    'flow_i2v_chain'.  Missing / unrecognized -> (None, ...)."""
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _MODEL_MODE_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                norm = re.sub(r"[\s\-]+", "_", val.strip().lower())
                src = f"{holder_name}.{key}"
                if "flow" in norm:
                    return MODEL_MODE_FLOW_I2V_CHAIN, src, val
                if "seedance" in norm:
                    return MODEL_MODE_SEEDANCE_MULTI_DNA, src, val
                return None, src, val
    return None, None, None


def _flow_chain_source(card: dict, opts: dict):
    """Source string when the card declares Flow single-I2V chaining
    (frame_chain / start-from-previous-last / prev-end start ref /
    end-frame declaration)."""
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _FRAME_CHAIN_CONFLICT_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                return f"{holder_name}.{key}"
        for key in ("start_frame_ref", "start_frame_source"):
            val = holder.get(key)
            if isinstance(val, str) and val.strip() \
                    and _source_kind(val) == "prev_end_frame":
                return f"{holder_name}.{key}"
        if _nonempty_str(holder.get("prev_end_frame_ref")):
            return f"{holder_name}.prev_end_frame_ref"
        for key in _END_FRAME_DECL_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                return f"{holder_name}.{key}"
    return None


def _prior_take_frame_cues(card: dict, opts: dict, text: str) -> list[str]:
    cues: list[str] = []

    def add(value):
        if value and value not in cues:
            cues.append(value)

    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _PRIOR_TAKE_DECL_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                add(f"{holder_name}.{key}")
        for key in _PRIOR_TAKE_STRING_KEYS:
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                low = val.lower()
                if any(tok in low for tok in _PRIOR_TAKE_TOKENS):
                    add(f"{holder_name}.{key}={val.strip()[:60]}")
        for key in _PRIOR_TAKE_LIST_KEYS:
            val = holder.get(key)
            if val is None:
                continue
            for item in _flatten_strings(val):
                low = item.lower()
                if any(tok in low for tok in _PRIOR_TAKE_TOKENS):
                    add(f"{holder_name}.{key}={item.strip()[:60]}")
        for key in _FRAME_CHAIN_CONFLICT_KEYS:
            if key in holder and _style_rule_value_on(holder.get(key)):
                add(f"{holder_name}.{key}")
        for key in ("start_frame_ref", "start_frame_source"):
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                low = val.lower()
                if _source_kind(val) == "prev_end_frame" \
                        or any(tok in low for tok in _PRIOR_TAKE_TOKENS):
                    add(f"{holder_name}.{key}={val.strip()[:60]}")
        if _nonempty_str(holder.get("prev_end_frame_ref")):
            add(f"{holder_name}.prev_end_frame_ref")
    if text:
        low = text.lower()
        for tok in _PRIOR_TAKE_TOKENS:
            if tok in low:
                add(f"prompt:'{tok}'")
    return cues


def _check_no_prior_take_frame_ref(card: dict, text_keys, opts: dict):
    """Opt-in Seedance multi-DNA rule: never pass a storyboard still or a
    frame from another take as a reference (kolbo failure-catalog §1.3).
    Gated by model_mode; flow_i2v_chain resolves the conflict by skipping."""
    mode, mode_src, raw = _model_mode_value(card, opts)
    if mode is None:
        return _skip_result(
            "model_mode_undeclared",
            detail=("model_mode가 없거나 지정된 두 모드(seedance_multi_dna / "
                    "flow_i2v_chain)가 아니어서 이 규칙을 실행하지 않음"
                    + (f" (지정값: {raw!r})" if raw else "")))
    if mode == MODEL_MODE_FLOW_I2V_CHAIN:
        return _skip_result(
            "conflict_resolved_flow_i2v_chain",
            detail=("model_mode=flow_i2v_chain — Flow 단일 I2V 체이닝은 앞 컷 "
                    "마지막 프레임→다음 컷 시작 체이닝이 정상이라 규칙을 "
                    "건너뜀 (rule_conflict_resolution에 기록)"))
    if any(_truthy(holder.get(k))
           for holder in (card, opts) if isinstance(holder, dict)
           for k in _PRIOR_TAKE_USER_KEYS):
        return []  # the user explicitly asked for the frame reference
    text = _style_rule_text(card, text_keys, ("reference_note", "ref_note"))
    cues = _prior_take_frame_cues(card, opts, text)
    if not cues:
        return []
    return [{
        "rule": "clip_prior_take_frame_ref",
        "detail": (
            f"seedance_multi_dna 모드인데 콘티 스틸/다른 테이크 프레임 참조가 "
            f"보임({'; '.join(cues[:4])}) — Seedance 영화 컷은 캐릭터·장소 "
            "Visual DNA + 프롬프트 + @Audio 참조만 넘기고, 콘티 스틸이나 "
            "다른 테이크의 프레임은 쓰지 마세요(사용자가 요청했으면 "
            "allow_prior_take_frame: true) "
            "[원문] Zoharvan12/kolbo-skills failure-catalog §1.3 (MIT, 2026-12-29)"),
        "model_mode": mode,
        "model_mode_source": mode_src,
        "cues": cues,
        "rewrite_hint": (
            "Pass the character and location Visual DNA, a detailed prompt "
            "and @Audio references only — no storyboard still or frame from "
            "another take."),
    }]


# ---- 2. camera_axis_side_and_geography --------------------------------

_PREV_AXIS_KEYS = ("prev_camera_axis_side", "prev_axis_side")
_GEOGRAPHY_BLOCK_KEYS = ("geography_block", "geography", "scene_geography")
_MS_SINGLE_DIALOGUE_KEYS = ("multi_shot_single_dialogue",
                            "single_dialogue_shots", "dialogue_singles",
                            "dialogue_shot_sequence",
                            "singles_dialogue_scene")
_AXIS_CROSS_KEYS = ("axis_cross", "camera_crosses_line", "crosses_the_line",
                    "axis_change_intentional", "camera_axis_crossing",
                    "cross_line_intentional")
_AXIS_CROSS_VALUE_TOKENS = ("axis_cross", "cross_line", "cross_the_line",
                            "line_cross", "axis_change", "axis_break",
                            "revealed_camera_side", "camera_cross",
                            "crosses_line", "축", "선 넘", "반대편")

_SCREEN_LEFT_RE = re.compile(
    r"screen[\s-]?left|화면\s*(?:왼쪽|좌측|좌)|프레임\s*(?:왼쪽|좌측)|"
    r"스크린\s*레프트", re.IGNORECASE)
_SCREEN_RIGHT_RE = re.compile(
    r"screen[\s-]?right|화면\s*(?:오른쪽|우측|우)|프레임\s*(?:오른쪽|우측)|"
    r"스크린\s*라이트", re.IGNORECASE)
_CAMERA_SIDE_RE = re.compile(
    r"\bcamera\s+(?:stays?|remains?|is|sits?|holds?)\s+(?:on\s+)?"
    r"(?:the\s+)?(?:same\s+)?(?:left|right|same)\b|"
    r"\bcamera[\s-]?side\b|\bcamera\s+on\s+the\s+(?:left|right)\b|"
    r"\b(?:stays?|staying|remains?)\s+on\s+(?:the\s+)?(?:same\s+)?"
    r"(?:left|right)\s+side\b|\baxis[\s-]?side\b|"
    r"\bsame\s+side\s+of\s+the\s+(?:line|axis)\b|"
    r"\bsame\s+camera\s+side\b|"
    r"카메라(?:는|가|를)?\s*(?:왼쪽|오른쪽|같은)\s*(?:쪽|편|측)|"
    r"카메라\s*(?:사이드|축|측)|같은\s*(?:쪽|편)(?:에서|으로)\s*촬영|"
    r"카메라가\s*머무", re.IGNORECASE)
_MAIN_LIGHT_RE = re.compile(
    r"\b(?:main|key)\s+light(?:ing)?\b|"
    r"\blight(?:ing)?\s+(?:comes?\s+|is\s+)?from\b|"
    r"주\s*광원|주광|메인\s*라이트|주\s*조명|"
    r"(?:빛|조명)(?:은|이)\s*(?:왼쪽|오른쪽|위|뒤|앞|정면|측면|위쪽|뒤쪽)"
    r"(?:에서|쪽)", re.IGNORECASE)
_AXIS_CROSS_TEXT_RE = re.compile(
    r"\bcamera\s+cross(?:es|ed|ing)?\s+(?:over\s+)?(?:the\s+)?"
    r"(?:180[\s-]?degree\s+)?(?:axis|line)\b|"
    r"\bcross(?:es|ed|ing)?\s+(?:over\s+)?(?:the\s+)?"
    r"(?:180[\s-]?degree\s+)?line\b|"
    r"\baxis\s+(?:cross(?:es|ed|ing)?|break|change|flip|switch)\b|"
    r"\b(?:deliberate|intentional|revealed|explicit)\s+"
    r"(?:camera[\s-]?side|axis)\s*(?:change|cross|break)?\b|"
    r"\bcamera\s+moves?\s+to\s+the\s+other\s+side\b|"
    r"\breveal(?:s|ed|ing)?\s+the\s+other\s+side\b|"
    r"선\s*을\s*넘|축\s*을\s*넘|카메라가\s*반대\s*(?:편|쪽)으로|"
    r"반대\s*(?:편|쪽)에서\s*(?:보여|촬영)|"
    r"카메라\s*측(?:이|\s*을)?\s*(?:바뀐|바꿔|전환)", re.IGNORECASE)


def _normalize_axis_side(value):
    if isinstance(value, dict):
        for k in ("axis_side", "camera_axis_side", "side", "camera_side"):
            if k in value:
                return _normalize_axis_side(value.get(k))
        return None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str) and value.strip():
        s = value.strip().lower()
        s_norm = re.sub(r"[\s\-]+", "_", s)
        if s_norm in ("left", "screen_left", "camera_left", "left_side",
                      "l", "a", "좌", "왼쪽", "좌측"):
            return "left"
        if s_norm in ("right", "screen_right", "camera_right", "right_side",
                      "r", "b", "우", "오른쪽", "우측"):
            return "right"
        if "left" in s_norm or "왼쪽" in s or "좌측" in s:
            return "left"
        if "right" in s_norm or "오른쪽" in s or "우측" in s:
            return "right"
    return None


def _axis_side_declared(card: dict, opts: dict):
    """(side | None, source | None) — source is set whenever the field is
    declared, even if the value is not a recognized left/right."""
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        cam = holder.get("camera")
        if isinstance(cam, dict):
            for k in ("axis_side", "camera_axis_side", "camera_side"):
                if k in cam and cam.get(k) not in (None, "", False):
                    return (_normalize_axis_side(cam.get(k)),
                            f"{holder_name}.camera.{k}")
        for k in ("camera_axis_side", "axis_side", "camera_side"):
            if k in holder and holder.get(k) not in (None, "", False):
                return (_normalize_axis_side(holder.get(k)),
                        f"{holder_name}.{k}")
    return None, None


def _prev_axis_side(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for k in _PREV_AXIS_KEYS:
            if k in holder and holder.get(k) not in (None, "", False):
                return (_normalize_axis_side(holder.get(k)),
                        f"{holder_name}.{k}")
    return None, None


def _geography_block_text(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _GEOGRAPHY_BLOCK_KEYS:
            val = holder.get(key)
            if val:
                parts = [t for t in _flatten_strings(val) if t.strip()]
                if parts:
                    return "\n".join(parts), f"{holder_name}.{key}"
    return "", None


def _explicit_axis_transition(card: dict, opts: dict, text: str):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for k in _AXIS_CROSS_KEYS:
            if k in holder and _style_rule_value_on(holder.get(k)):
                return f"{holder_name}.{k}"
        tr = holder.get("transition")
        if tr is not None and tr is not False:
            for s in _flatten_strings(tr):
                low = s.lower()
                if any(tok in low for tok in _AXIS_CROSS_VALUE_TOKENS):
                    return f"{holder_name}.transition={s.strip()[:60]}"
    if text:
        m = _AXIS_CROSS_TEXT_RE.search(text)
        if m:
            return f"prompt:'{m.group(0).strip()[:60]}'"
    return None


def _check_camera_axis_side_and_geography(card: dict, text_keys, opts: dict):
    """Opt-in camera axis / geography guard (kolbo failure-catalog §1.7 +
    §4 'screen sides flip at a cut', blocking-continuity).  Needs
    camera.axis_side / geography_block / multi-shot single-dialogue context;
    otherwise skipped (camera_axis_undeclared)."""
    side, side_src = _axis_side_declared(card, opts)
    geo_text, geo_src = _geography_block_text(card, opts)
    ms_decl, ms_src = _opt_in_source(card, opts, _MS_SINGLE_DIALOGUE_KEYS)
    if side_src is None and geo_src is None and not ms_decl:
        return _skip_result(
            "camera_axis_undeclared",
            detail=("camera.axis_side · geography_block · 멀티샷 싱글 대화 "
                    "문맥(multi_shot_single_dialogue) 중 아무것도 선언되지 "
                    "않아 축/지리 규칙을 실행하지 않음"))
    text = _style_rule_text(card, text_keys, ())
    combined = "\n".join(p for p in (text, geo_text) if p and p.strip())
    out: list[dict] = []
    prev, prev_src = _prev_axis_side(card, opts)
    if side and prev and side != prev:
        tr = _explicit_axis_transition(card, opts, combined)
        if tr is None:
            out.append({
                "rule": "clip_camera_axis_side_flip",
                "detail": (
                    f"camera.axis_side가 인접 컷 사이에서 {prev}({prev_src}) → "
                    f"{side}({side_src})로 명시적 전환 없이 뒤집힘 — 같은 "
                    "geography_block을 말 그대로 반복해 같은 쪽에서 찍거나, "
                    "의도한 라인 크로스면 axis_cross: true / transition 또는 "
                    "문장으로 명시하세요 [원문] Zoharvan12/kolbo-skills "
                    "failure-catalog §4 (MIT, 2026-12-29)"),
                "axis_side": side,
                "axis_side_source": side_src,
                "prev_axis_side": prev,
                "prev_axis_side_source": prev_src,
                "rewrite_hint": (
                    "Keep the same camera side and geography block word for "
                    "word; name the crossing (\"the camera crosses the "
                    "line\") when the flip is intended."),
            })
    if ms_decl or geo_src is not None:
        missing: list[str] = []
        if not _SCREEN_LEFT_RE.search(combined):
            missing.append("screen_left")
        if not _SCREEN_RIGHT_RE.search(combined):
            missing.append("screen_right")
        if not (side or _CAMERA_SIDE_RE.search(combined)):
            missing.append("camera_side")
        if not _MAIN_LIGHT_RE.search(combined):
            missing.append("main_light")
        if missing:
            out.append({
                "rule": "clip_camera_axis_geography_missing",
                "detail": (
                    f"멀티샷 싱글 대화/지리 블록에 빠진 항목: "
                    f"{', '.join(missing)} — 누가 screen-left·screen-right에 "
                    "서는지, 카메라가 어느 쪽에 머무는지, 주광(main light)이 "
                    "어디인지 모두 적으세요 [원문] Zoharvan12/kolbo-skills "
                    "failure-catalog §1.7 (MIT, 2026-12-29)"),
                "missing": missing,
                "geography_source": geo_src,
                "multi_shot_context": ms_src,
                "rewrite_hint": (
                    "State who is screen-left and screen-right, which side "
                    "the camera stays on, and where the main light comes "
                    "from."),
            })
    return out


# ---- 3. realtime_no_slowmo_and_jump_beats -----------------------------

_REALTIME_POLICY_KEYS = ("realtime_policy", "real_time_policy",
                         "motion_realtime_policy")
_SLOWMO_FIELD_KEYS = ("slow_motion", "slowmo")
_JUMP_DECL_KEYS = ("jump_beat", "is_jump", "jump_shot")
_ACTION_DECL_KEYS = ("action_shot", "is_action_shot")
_BEAT_KIND_KEYS = ("beat", "beat_type", "beat_role", "shot_type",
                   "action_type")
_JUMP_KIND_RE = re.compile(
    r"\b(?:jumps?|leaps?|vaults?|hops?)\b|도약|점프|뛰어오르|뛰어넘", re.IGNORECASE)
_ACTION_KIND_RE = re.compile(
    r"\b(?:action|fight|combat|stunt|chase|run)\b|액션|전투|격투",
    re.IGNORECASE)
_REALTIME_PHRASE_RE = re.compile(
    r"real[\s-]?time|\bno\s+slow[\s-]?mo(?:tion)?\b|\bno\s+slowmo\b|"
    r"without\s+slow[\s-]?mo(?:tion)?|"
    r"실시간|슬로\s*모션\s*없|슬로우\s*모션\s*없", re.IGNORECASE)
_AIRBORNE_RE = re.compile(
    r"\bairborne\b|\b(?:in|into|through)\s+the\s+air\b|\bmid[\s-]?air\b|"
    r"\bapex\b|\bpeak\s+of\s+the\s+jump\b|\btop\s+of\s+the\s+jump\b|"
    r"\bhigh\s+in\s+the\s+air\b|\bair\s+time\b|"
    r"\b(?:jumps?|leaps?)\s+(?:high|(?:up\s+)?into\s+the\s+air)\b|"
    r"공중|허공|정점|최고점|높이\s*뛰어|뛰어올라\s*공중|공중에\s*뜬",
    re.IGNORECASE)
_JUMP_CROUCH_RE = re.compile(
    r"\bcrouch(?:es|ed|ing)?\b|\bsquat(?:s|ted|ting)?\b|"
    r"\bknees?\s+bend\s+before\b|"
    r"\bbends?\s+(?:his|her|their)?\s*knees?\s+before\b|"
    r"웅크|무릎\s*굽힌\s*준비|앉은\s*자세에서", re.IGNORECASE)
_JUMP_PUSH_RE = re.compile(
    r"\bpush(?:es|ed|ing)?\s+off\b|\bkick(?:s|ed|ing)?\s+off\b|"
    r"\bkicks?\s+off\s+the\s+(?:ground|floor|earth)\b|"
    r"발로\s*(?:차|박차|밀어)|박차|지면을\s*밀어", re.IGNORECASE)
_JUMP_DURATION_RE = re.compile(
    r"\b(?:about|around|roughly|some|~|≈)?\s*(?:one|a|1(?:\.0)?)\s*"
    r"(?:seconds?|secs?|s)\b|"
    r"(?:약\s*)?(?:1|한)\s*초(?:\s*(?:남짓|정도|가량|동안|여))?", re.IGNORECASE)
_JUMP_LANDING_RE = re.compile(
    r"\bbent[\s-]?knee(?:d)?\s+landing\b|"
    r"\blands?\s+with\s+(?:his|her|their)?\s*knees?\s+bent\b|"
    r"\bknees?\s+bend\s+(?:on|as|when)\s+(?:he|she|they)\s+lands?|"
    r"\blanding\s+with\s+(?:his|her|their)?\s*knees?\s+bent\b|"
    r"\bbent[\s-]?knee(?:d)?\s+land\b|"
    r"무릎\s*굽(?:힌|히며|혀)\s*착지|착지\s*(?:하며|시)\s*무릎|"
    r"무릎을\s*굽히며\s*내려|굽힌\s*무릎으로\s*착지|무릎\s*굽히며\s*착지",
    re.IGNORECASE)


def _realtime_policy_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _REALTIME_POLICY_KEYS:
            val = holder.get(key)
            if val is None or val is False:
                continue
            if isinstance(val, bool):
                return ("real_time" if val else None), f"{holder_name}.{key}"
            if isinstance(val, str) and val.strip():
                norm = re.sub(r"[\s\-]+", "_", val.strip().lower())
                if norm in _STYLE_RULE_OFF_VALUES:
                    continue
                return norm, f"{holder_name}.{key}"
    return None, None


def _slowmo_decl(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _SLOWMO_FIELD_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            src = f"{holder_name}.{key}"
            if isinstance(val, bool):
                return val, src
            if isinstance(val, str) and val.strip():
                s = val.strip().lower()
                if s in ("false", "no", "off", "none", "0"):
                    return False, src
                if s in ("true", "yes", "on", "1", "slow", "slowmo",
                         "slow_motion"):
                    return True, src
                return None, src
            return None, src
    return None, None


def _beat_kind_declared(card: dict, opts: dict, pattern):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _BEAT_KIND_KEYS:
            val = holder.get(key)
            if isinstance(val, str) and pattern.search(val):
                return True, f"{holder_name}.{key}={val.strip()[:40]}"
    return False, None


def _jump_beat_declared(card: dict, opts: dict):
    ok, src = _opt_in_source(card, opts, _JUMP_DECL_KEYS)
    if ok:
        return True, src
    return _beat_kind_declared(card, opts, _JUMP_KIND_RE)


def _action_shot_declared(card: dict, opts: dict):
    ok, src = _opt_in_source(card, opts, _ACTION_DECL_KEYS)
    if ok:
        return True, src
    return _beat_kind_declared(card, opts, _ACTION_KIND_RE)


def _slowmo_intended(card: dict, opts: dict) -> bool:
    slowmo, _ = _slowmo_decl(card, opts)
    if slowmo is True:
        return True
    policy, _ = _realtime_policy_value(card, opts)
    if policy and "slow" in policy and "no_slow" not in policy \
            and "without" not in policy:
        return True
    for holder in (card, opts):
        if isinstance(holder, dict):
            for key in ("intentional_slowmo", "slowmo_intended",
                        "slow_motion_intended"):
                if key in holder and _truthy(holder.get(key)):
                    return True
    return False


def _check_realtime_no_slowmo_and_jump_beats(card: dict, text_keys,
                                             opts: dict):
    """Opt-in real-time policy + jump-beat guard (kolbo failure-catalog
    §1 'Real time, no slow motion' + §4 'A jump floats')."""
    policy, policy_src = _realtime_policy_value(card, opts)
    slowmo, slowmo_src = _slowmo_decl(card, opts)
    jump_decl, jump_src = _jump_beat_declared(card, opts)
    action_decl, action_src = _action_shot_declared(card, opts)
    if policy is None and slowmo is None and not jump_decl \
            and not action_decl:
        return _skip_result(
            "motion_policy_undeclared",
            detail=("action/jump 샷 선언도 realtime_policy / slow_motion "
                    "필드도 없어 실시간·점프 규칙을 실행하지 않음"))
    if _slowmo_intended(card, opts):
        return []  # slow motion is the point of this beat (conflict note)
    text = _style_rule_text(card, text_keys,
                            ("motion_note", "action_note", "timing_note"))
    out: list[dict] = []
    has_jump_word = bool(_JUMP_KIND_RE.search(text or ""))
    has_airborne = bool(_AIRBORNE_RE.search(text or ""))
    jump_context = bool(jump_decl) or (bool(action_decl) and has_jump_word) \
        or (has_jump_word and has_airborne)
    if jump_context and has_airborne:
        missing: list[str] = []
        if not _JUMP_CROUCH_RE.search(text):
            missing.append("crouch")
        if not _JUMP_PUSH_RE.search(text):
            missing.append("push_off")
        if not _JUMP_DURATION_RE.search(text):
            missing.append("duration_about_1s")
        if not _JUMP_LANDING_RE.search(text):
            missing.append("bent_knee_landing")
        if missing:
            out.append({
                "rule": "clip_jump_beat_incomplete",
                "detail": (
                    f"점프 비트가 공중 높이/정점을 적었는데 빠진 준비·착지 "
                    f"요소: {', '.join(missing)} — crouch(웅크림) → push off"
                    "(발로 박차) → about one second in the air → "
                    "bent-knee landing(무릎 굽힌 착지)을 모두 적으세요 "
                    "[원문] Zoharvan12/kolbo-skills failure-catalog §4 "
                    "(MIT, 2026-12-29)"),
                "missing": missing,
                "jump_source": jump_src or action_src,
                "rewrite_hint": (
                    "Crouch, push off, about one second in the air, "
                    "bent-knee landing."),
            })
    realtime_requested = slowmo is False or (
        policy is not None and ("real" in policy or "no_slow" in policy))
    if realtime_requested and not _REALTIME_PHRASE_RE.search(text or ""):
        out.append({
            "rule": "clip_realtime_policy_unstated",
            "detail": (
                "slow_motion: false(또는 real-time 정책)를 선언했는데 "
                "프롬프트에 \"Real time, no slow motion\"이 없음 — "
                f"선언: {slowmo_src or policy_src}. 슬로모션이 그 비트의 "
                "의도가 아니라면 그 문장을 프롬프트에 넣으세요 "
                "[원문] Zoharvan12/kolbo-skills failure-catalog §1 "
                "Read and decide (MIT, 2026-12-29)"),
            "slow_motion_source": slowmo_src,
            "realtime_policy_source": policy_src,
            "rewrite_hint": "Real time, no slow motion.",
        })
    return out


# ---- 4. negative_two_cast_tag_guard ------------------------------------

_NEGATION_CLAUSE_RE = re.compile(
    r"\b(?:no|never|don['’]?t|without)\b|금지|말고", re.IGNORECASE)
_CAST_TAG_RE = re.compile(r"@[A-Za-z_가-힣][A-Za-z0-9_가-힣]*")
_ATTACHMENT_TAG_RE = re.compile(
    r"@(?:image|img|audio|video|vid|ref|sheet|frame)\d+\b", re.IGNORECASE)


def _cast_tags_in(text: str) -> list[str]:
    tags = [t for t in _CAST_TAG_RE.findall(text or "")
            if not _ATTACHMENT_TAG_RE.fullmatch(t)]
    return list(dict.fromkeys(tags))


def _check_negative_two_cast_tag_guard(card: dict, text_keys, opts: dict):
    """Warn ONLY when one sentence/clause carries a negation AND >= 2 @Name
    cast tags (kolbo failure-catalog §1 Read and decide)."""
    text = _style_rule_text(card, text_keys, ())
    if not text.strip():
        return _skip_result(
            "fewer_than_two_cast_tags",
            detail="프롬프트 텍스트가 없어 부정 문장의 캐스트 태그를 셀 수 "
                   "없음(0개)")
    offending: list[tuple[str, list[str]]] = []
    max_tags = 0
    for clause in re.split(r"[.!?;\n]+", text):
        clause = clause.strip()
        if not clause or not _NEGATION_CLAUSE_RE.search(clause):
            continue
        tags = _cast_tags_in(clause)
        max_tags = max(max_tags, len(tags))
        if len(tags) >= 2:
            offending.append((clause, tags))
    if not offending:
        return _skip_result(
            "fewer_than_two_cast_tags",
            detail=(f"부정 문장에 @Name 캐스트 태그가 2개 이상인 절이 없음"
                    f"(부정 절 최대 태그 {max_tags}개) — 'no text, no "
                    "watermark' 류는 검사 대상 아님"))
    return [{
        "rule": "clip_negative_two_cast_tag",
        "detail": (
            f"한 문장에 부정(no/never/don't/without/금지/말고)과 @Name 캐스트 "
            f"태그 2개 이상({', '.join(tags)})이 함께 있음 — "
            f"\"{clause[:200]}\". 금지한 바로 그 장면이 나올 수 있으니 "
            "'실제로 있는 것'을 긍정문으로 다시 쓰세요 "
            "[원문] Zoharvan12/kolbo-skills failure-catalog §1 "
            "Read and decide (MIT, 2026-12-29)"),
        "clause": clause[:240],
        "cast_tags": tags,
        "rewrite_hint": (
            "Rewrite as what is true: e.g. \"@Mina and @Joon stand apart, "
            "hands down\" instead of \"no @Mina and @Joon touching\"."),
    } for clause, tags in offending]


# ---- 5. no_music_extended_guard ----------------------------------------

_AUDIO_POLICY_KEYS = ("audio_policy", "sound_policy", "music_policy")
_MUSIC_MODE_VALUES = frozenset((
    "music", "bgm", "music_mode", "bgm_mode", "with_music", "with_bgm",
    "mv", "song", "ost", "soundtrack", "music_track", "bgm_track"))
_NO_MUSIC_VALUES = frozenset((
    "no_music", "nomusic", "no_bgm", "nobgm", "silent", "mute", "muted",
    "no_music_policy", "no_soundtrack"))
_NO_MUSIC_PROMPT_RE = re.compile(
    r"\bno\s+music\b|음악\s*없|음악\s*(?:은|을)?\s*(?:빼|넣지)|"
    r"배경음악\s*없", re.IGNORECASE)
NO_MUSIC_EXCLUSIONS = (
    ("riser", r"\brisers?\b|라이저"),
    ("stinger", r"\bstingers?\b|스팅어"),
    ("drone", r"\bdrones?\b|드론"),
    ("bass_hit", r"\bbass[\s-]?hits?\b|베이스\s*히트"),
)


def _audio_policy_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _AUDIO_POLICY_KEYS:
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                norm = re.sub(r"[\s\-]+", "_", val.strip().lower())
                if norm in _STYLE_RULE_OFF_VALUES:
                    continue
                return norm, f"{holder_name}.{key}"
    return None, None


def _is_music_mode_policy(policy) -> bool:
    if not policy or policy in _NO_MUSIC_VALUES:
        return False
    if policy in _MUSIC_MODE_VALUES:
        return True
    return any(tok in policy for tok in ("music", "bgm", "song", "ost", "mv"))


def _check_no_music_extended_guard(card: dict, text_keys, opts: dict):
    """Opt-in no-music guard: 'no music' must also exclude riser / stinger /
    drone / bass hit (kolbo failure-catalog §1.10).  An MV/BGM track
    (audio_policy music/bgm) resolves the conflict by skipping."""
    policy, policy_src = _audio_policy_value(card, opts)
    if _is_music_mode_policy(policy):
        return _skip_result(
            "conflict_resolved_music_mode",
            detail=("audio_policy=music/bgm — MV/BGM 트랙이 사운드를 소유하므로 "
                    "no_music 규칙을 건너뜀 (rule_conflict_resolution에 기록)"))
    text = _style_rule_text(card, text_keys,
                            ("audio_note", "sound_note", "music_note"))
    requested = policy in _NO_MUSIC_VALUES \
        or bool(_NO_MUSIC_PROMPT_RE.search(text))
    if not requested:
        return _skip_result(
            "no_music_policy_undeclared",
            detail=("audio_policy=no_music도 없고 프롬프트에 'no music'도 없어 "
                    "무음악 확장 규칙을 실행하지 않음"))
    missing = [name for name, pat in NO_MUSIC_EXCLUSIONS
               if not re.search(pat, text, re.IGNORECASE)]
    if not missing:
        return []
    return [{
        "rule": "clip_no_music_underspecified",
        "detail": (
            f"\"no music\"을 요청했지만 빠진 배제 항목: {', '.join(missing)} — "
            "\"no music\"만으로는 라이저·스팅어·드론·베이스 히트를 막지 "
            "못합니다. \"no music, no riser, no stinger, no drone, no bass "
            "hit\"를 함께 쓰세요 [원문] Zoharvan12/kolbo-skills "
            "failure-catalog §1.10 (MIT, 2026-12-29)"),
        "missing": missing,
        "audio_policy_source": policy_src,
        "rewrite_hint": "no music, no riser, no stinger, no drone, no bass hit",
    }]


# ---- 6. unnamed_standin_guard ------------------------------------------

_CAST_TAG_DECL_KEYS = ("cast_tags", "dna_tags")
_STANDIN_RE = re.compile(
    r"\ba\s+third\s+(?:man|woman|person|guy|figure|character|stranger)\b|"
    r"\banother\s+(?:man|woman|person|guy|figure|character|stranger)\b|"
    r"\ba\s+stranger\b|\bsome\s+(?:guy|man|woman|person|stranger)\b|"
    r"\bsomeone\s+else\b|\ba\s+random\s+(?:man|woman|person|guy)\b|"
    r"\ban\s+unnamed\s+(?:man|woman|person|guy|figure|character)\b|"
    r"\ban\s+unidentified\s+(?:man|woman|person|guy|figure|character)\b|"
    r"또\s*다른\s*(?:남자|여자|사람|인물|남|여)|"
    r"세\s*번째\s*(?:남자|여자|사람|인물)|"
    r"낯선\s*(?:남자|여자|사람|인물)|"
    r"모르는\s*(?:남자|여자|사람)|"
    r"누군가\s*다른|어떤\s*(?:남자|여자|사람)|"
    r"이름\s*없는\s*(?:남자|여자|사람|인물|엑스트라)", re.IGNORECASE)
_STANDIN_NEG_RE = re.compile(
    r"\b(?:no|not|never|without|don['’]?t|doesn['’]?t|does\s+not|"
    r"do\s+not)\b|금지|말고|않|없", re.IGNORECASE)


def _cast_tags_declared(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _CAST_TAG_DECL_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                return True, f"{holder_name}.{key}"
            if isinstance(val, (list, tuple, dict)) and val:
                return True, f"{holder_name}.{key}"
            if isinstance(val, bool) and val:
                return True, f"{holder_name}.{key}"
    return False, None


def _check_unnamed_standin_guard(card: dict, text_keys, opts: dict):
    """Opt-in untagged stand-in guard (kolbo failure-catalog §1.9)."""
    declared, decl_src = _cast_tags_declared(card, opts)
    if not declared:
        return _skip_result(
            "cast_tags_undeclared",
            detail="cast_tags / dna_tags가 선언되지 않아 대역 규칙을 "
                   "실행하지 않음")
    text = _style_rule_text(card, text_keys, ())
    matches: list[str] = []
    for clause in re.split(r"[.!?;\n]+", text):
        clause = clause.strip()
        if not clause:
            continue
        for m in _STANDIN_RE.finditer(clause):
            before = clause[max(0, m.start() - 28):m.start()]
            after = clause[m.end():m.end() + 14]
            if _STANDIN_NEG_RE.search(before) or _STANDIN_NEG_RE.search(after):
                continue
            if _cast_tags_in(clause):
                continue  # the stand-in is tagged with @Name in this clause
            matches.append(m.group(0).strip())
    matches = list(dict.fromkeys(matches))
    if not matches:
        return []
    return [{
        "rule": "clip_unnamed_standin",
        "detail": (
            f"태그 없는 대역 표현({'; '.join(matches[:4])}) — 이름·태그가 없는 "
            "대역은 넘긴 DNA의 얼굴을 빌려 뭉개집니다. 캐스트 태그(@Name)로 "
            "고정하거나 장면에서 빼세요 [원문] Zoharvan12/kolbo-skills "
            "failure-catalog §1.9 (MIT, 2026-12-29)"),
        "cast_tags_source": decl_src,
        "matches": matches,
        "rewrite_hint": (
            "Replace the untagged stand-in with a declared cast tag "
            "(@Name) or remove them from the shot."),
    }]


# ---- 7. call_budget_and_start_state_guard ------------------------------

CALL_BUDGET_NORMAL = {"max_shots": 7, "max_seconds": 20.0}
CALL_BUDGET_REPAIR = {"max_shots": 5, "max_seconds": 14.0}
_CALL_SHOT_KEYS = ("call_shots", "call_shot_list", "planned_call_shots")
_CALL_DURATION_KEYS = ("call_duration_s", "call_gen_duration_s",
                       "call_total_duration_s", "call_seconds")
_CALL_KIND_KEYS = ("call_kind", "call_type")
_CALL_INDEX_KEYS = ("call_index", "call_number", "call_no")
_MARKED_SHOT_MARKER_KEYS = (
    "dialogue", "has_dialogue", "dialogue_line", "line", "speaks",
    "props", "has_props", "prop",
    "contact", "has_contact", "hit",
    "carries_dialogue", "carries_props", "carries_contact",
)
_START_STATE_FIELD_KEYS = ("start_state", "start_state_block")
_START_STATE_TEXT_RE = re.compile(r"\[\s*START\s+STATE\s*\]", re.IGNORECASE)


def _call_shots_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _CALL_SHOT_KEYS:
            val = holder.get(key)
            if isinstance(val, (list, tuple)):
                return list(val), f"{holder_name}.{key}"
    return None, None


def _call_duration_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _CALL_DURATION_KEYS:
            if key not in holder:
                continue
            n = _duration_number(holder.get(key))
            if n is not None:
                return n, f"{holder_name}.{key}"
    return None, None


def _call_kind_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _CALL_KIND_KEYS:
            val = holder.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower(), f"{holder_name}.{key}"
    return None, None


def _call_index_value(card: dict, opts: dict):
    for holder_name, holder in (("card", card), ("options", opts)):
        if not isinstance(holder, dict):
            continue
        for key in _CALL_INDEX_KEYS:
            if key not in holder:
                continue
            val = holder.get(key)
            if isinstance(val, bool) or val is None:
                continue
            if isinstance(val, int):
                return val, f"{holder_name}.{key}"
            if isinstance(val, float) and val.is_integer():
                return int(val), f"{holder_name}.{key}"
            if isinstance(val, str) and val.strip().isdigit():
                return int(val.strip()), f"{holder_name}.{key}"
    return None, None


def _shot_marked(shot) -> bool:
    if not isinstance(shot, dict):
        return False
    for key in _MARKED_SHOT_MARKER_KEYS:
        if key in shot and _condition_ok(shot.get(key)):
            return True
    return False


def _start_state_present(card: dict, text_keys, opts: dict) -> bool:
    text = _style_rule_text(card, text_keys, _START_STATE_FIELD_KEYS)
    if _START_STATE_TEXT_RE.search(text or ""):
        return True
    for holder in (card, opts):
        if isinstance(holder, dict):
            for key in _START_STATE_FIELD_KEYS:
                val = holder.get(key)
                if isinstance(val, str) and val.strip():
                    return True
                if isinstance(val, (list, tuple, dict)) and val:
                    return True
    return False


def _check_call_budget_and_start_state_guard(card: dict, text_keys,
                                             opts: dict):
    """Opt-in Seedance call budget + [START STATE] guard (kolbo
    failure-catalog §1.5·§1.6)."""
    out: list[dict] = []
    shots, shots_src = _call_shots_value(card, opts)
    call_dur, call_dur_src = _call_duration_value(card, opts)
    kind, kind_src = _call_kind_value(card, opts)
    # --- (a) call budget on dialogue/props/contact shots -----------------
    if shots is None and call_dur is None:
        out.append(_skip_result(
            "call_metadata_undeclared", sub_check="call_budget",
            detail=("call_shots / call_duration_s 같은 콜 메타데이터가 없어 "
                    "콜 예산(7컷·20초 / repair 5컷·14초)을 계산하지 않음")))
    else:
        limits = CALL_BUDGET_REPAIR if kind == "repair" \
            else CALL_BUDGET_NORMAL
        marked_count = 0
        marked_duration = 0.0
        have_shot_durations = False
        for shot in shots or []:
            if not _shot_marked(shot):
                continue
            marked_count += 1
            gen, _gk = _cut_duration_value(shot, _GEN_DURATION_KEYS)
            if gen is None:
                gen, _gk = _cut_duration_value(shot, _GENERIC_DURATION_KEYS)
            if gen is not None:
                marked_duration += gen
                have_shot_durations = True
        if not have_shot_durations and call_dur is not None:
            marked_duration = call_dur
        over_shots = marked_count > limits["max_shots"]
        over_time = marked_duration > limits["max_seconds"] + 1e-9
        if over_shots or over_time:
            problems: list[str] = []
            if over_shots:
                problems.append(
                    f"{marked_count} marked shots > {limits['max_shots']}")
            if over_time:
                problems.append(
                    f"{marked_duration:g} s > {limits['max_seconds']:g} s")
            out.append({
                "rule": "clip_call_budget_exceeded",
                "detail": (
                    f"콜 예산 초과({'; '.join(problems)}) — 대사·소품·접촉이 "
                    "있는 컷(dialogue/props/contact)만 gen_duration_s로 세면 "
                    f"{'repair' if kind == 'repair' else '일반'} 한도는 "
                    f"{limits['max_shots']}컷 / {limits['max_seconds']:g}초 "
                    "안팎입니다. 한 콜에 10컷·20~28초를 뽑으면 컷이 합쳐지고 "
                    "동작이 빠지며 연기가 급해집니다 — 짧은 편집 컷은 "
                    "edit_duration_s로 두고 편집에서 자르세요 "
                    "[원문] Zoharvan12/kolbo-skills failure-catalog §1.5 "
                    "(MIT, 2026-12-29)"),
                "call_kind": kind or "film",
                "call_kind_source": kind_src,
                "marked_shot_count": marked_count,
                "marked_duration_s": round(marked_duration, 3),
                "limits": dict(limits),
                "counted_markers": "dialogue|props|contact",
                "counted_duration_field": "gen_duration_s",
                "shot_source": shots_src,
                "duration_source": call_dur_src,
            })
    # --- (b) [START STATE] from the 2nd call of a scene on ---------------
    call_index, idx_src = _call_index_value(card, opts)
    if call_index is None:
        out.append(_skip_result(
            "call_index_undeclared", sub_check="start_state",
            detail=("call_index가 없어 두 번째 콜부터의 [START STATE] 요구를 "
                    "적용하지 않음")))
    elif call_index >= 2 and not _start_state_present(card, text_keys, opts):
        out.append({
            "rule": "clip_start_state_missing",
            "detail": (
                f"call_index={call_index}인데 [START STATE](또는 start_state)"
                "가 없음 — 두 번째 콜부터는 인물 위치·의상·소품 자리·부상·"
                "쓰러진 사람을 적어야 합니다(AI는 앞 콜을 기억하지 못함) "
                "[원문] Zoharvan12/kolbo-skills failure-catalog §1.6 "
                "(MIT, 2026-12-29)"),
            "call_index": call_index,
            "call_index_source": idx_src,
            "rewrite_hint": (
                "[START STATE] positions, wardrobe, each prop's place, "
                "wounds, and who is down."),
        })
    return out


# ---- sequence gate ---------------------------------------------------

def _emit_into(cand: dict, card: dict, options: dict, label, idx,
               errors: list, warnings: list, overrides: list,
               states: dict) -> None:
    policy = _policy(card, options)
    rule = cand["rule"]
    check = RULES[rule][0]
    severity = _rule_severity(rule, policy)
    if severity == "off":
        _add_state(states, check, "off")
        return
    detail = cand.get("detail") or ""
    extra = {k: v for k, v in cand.items() if k not in ("rule", "detail")}
    reason = _override_reason(rule, policy)
    if reason:
        rec = _override_record(rule, label, reason, detail)
        rec["card_index"] = idx
        overrides.append(rec)
        _add_state(states, check, "override")
        return
    issue = _issue(rule, severity, detail, label, **extra)
    issue["card_index"] = idx
    if severity == "error":
        errors.append(issue)
        _add_state(states, check, "error")
    else:
        warnings.append(issue)
        _add_state(states, check, "warning")


def check_sequence_directing_gates(cuts, options: dict | None = None) -> dict:
    """HARD fail-closed directing gates over an ordered cut list / plan.

    Runs the three requested hard gates plus the hangul/name/timing gates:

    * **Gate 2 directing_variety_gate**
      - ``missing_shot_purpose`` — cut lacks ``shot_purpose`` or ``camera_intent``
      - ``static_talking_head_loop`` — 2+ consecutive cuts with static/none
        ``motion_intent`` on a talking/singing character without
        ``intentional_hold: true`` + ``hold_reason``
      - ``repeated_front_bust_angle`` — 2+ consecutive cuts sharing the same
        front-facing bust / medium-closeup / closeup (``angle`` + ``framing``
        fields, conservative prompt-text fallback), or 3+ consecutive cuts
        with identical (angle, framing) of any type
    * **Gate 3 vfx_purpose_gate** (scenario contract, no math weights)
      - ``unmotivated_vfx_blocked`` — any VFX token without all three of
        ``vfx_purpose`` + ``vfx_source`` + ``vfx_target``
      - ``vfx_token_contradicts_no_vfx`` — ``no_vfx: true`` but VFX token
        still in the prompt
    * **Gate 4 hangul_in_visual_prompt + character_name_label_risk**
      - ``raw_hangul_in_visual_prompt`` — raw Hangul in the visual prompt
        (unless ``allow_text_in_frame: true``)
      - ``character_name_label_risk`` — character display name label
    * **uniform_viseme_timing** — singing cut >= 4 syllables with no
      ``syllable_timings`` unless ``allow_uniform_viseme: true``

    With ``options['pregen_declaration']`` truthy the Gate 5 strict
    pre-generation declaration contract (``_check_pregen_declaration``) is
    merged into the same verdict and ``checks['pregen_declaration']`` is
    reported.

    Returns ``clip-gate/1`` (``mode: "sequence_directing"``, ``passed``,
    ``verdict``, ``errors``, ``checks``, ``metrics``).
    """
    options = _opts_dict(options)
    cut_list = _as_cut_list_local(cuts)
    text_keys = tuple(options.get("text_keys") or _TEXT_KEYS)
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    states: dict[str, str] = {}
    labels: list[str] = []
    af: list[dict] = []

    def card_of(idx):
        card = cut_list[idx]
        if not isinstance(card, dict):
            raise TypeError(f"cuts[{idx}] must be a dict")
        return card

    for idx, card in enumerate(cut_list):
        card = card_of(idx)
        label = _clip_label(card) or f"index_{idx}"
        labels.append(label)
        af.append(_cut_angle_framing(card, text_keys))
        for cand in _check_missing_shot_purpose(card, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)
        for cand in _check_vfx_purpose_gate(card, text_keys, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)
        for cand in _check_hangul_in_visual_prompt(card, text_keys, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)
        for cand in _check_character_name_label_risk(card, text_keys, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)
        for cand in _check_uniform_viseme_timing(card, text_keys, options):
            _emit_into(cand, card, options, label, idx, errors, warnings,
                       overrides, states)

    pregen = _truthy(options.get("pregen_declaration", False))
    if pregen:
        for idx, card in enumerate(cut_list):
            for cand in _check_pregen_declaration(card, options):
                _emit_into(cand, card, options, labels[idx], idx, errors,
                           warnings, overrides, states)

    # ---- static talking-head runs (2+ consecutive) --------------------
    run_start = None
    for idx in range(len(cut_list) + 1):
        hit = (idx < len(cut_list)
               and _is_static_talking_head(card_of(idx), text_keys))
        if hit and run_start is None:
            run_start = idx
        if not hit and run_start is not None:
            run_end = idx - 1
            if run_end > run_start:
                run = labels[run_start:run_end + 1]
                for j in range(run_start + 1, run_end + 1):
                    cand = {
                        "rule": "clip_static_talking_head_loop",
                        "detail": (
                            f"static talking-head loop: {run_end - run_start + 1} "
                            f"consecutive cuts ({' -> '.join(run)}) have "
                            "motion_intent static/none on a talking/singing "
                            "character without intentional_hold + hold_reason"),
                        "run": run,
                    }
                    _emit_into(cand, card_of(j), options, labels[j], j,
                               errors, warnings, overrides, states)
            run_start = None
    # single static talking-head cuts still emit a per-cut error
    for idx in range(len(cut_list)):
        if _is_static_talking_head(card_of(idx), text_keys):
            # only when the run did not already emit for this cut
            already = any(e.get("rule") == "clip_static_talking_head_loop"
                          and e.get("card_index") == idx for e in errors)
            if not already:
                run_len = 1
                for cand in _check_static_talking_head_loop(
                        card_of(idx), text_keys, options):
                    _emit_into(cand, card_of(idx), options, labels[idx],
                               idx, errors, warnings, overrides, states)

    # ---- repeated_front_bust_angle (consecutive same angle+framing) ---
    runs: list[dict] = []
    i = 0
    n = len(cut_list)
    while i < n:
        a = af[i]["angle"]
        f = af[i]["framing"]
        if not a or not f:
            i += 1
            continue
        j = i + 1
        while j < n and af[j]["angle"] == a and af[j]["framing"] == f:
            j += 1
        if j - i >= 2:
            runs.append({"angle": a, "framing": f,
                         "start_index": i, "end_index": j - 1,
                         "run_length": j - i,
                         "cuts": labels[i:j]})
        i = j

    for run in runs:
        a, f = run["angle"], run["framing"]
        front_bust = a in _FRONT_ANGLE_ALIASES and f in _BUST_FRAMING_ALIASES
        length = run["end_index"] - run["start_index"] + 1
        start_emit = run["start_index"] + 1 if front_bust else (
            run["start_index"] + 2 if length >= 3 else None)
        if start_emit is None:
            continue
        for j in range(start_emit, run["end_index"] + 1):
            why = ("static front-facing bust/closeup repeated"
                   if front_bust else "identical (angle, framing) x3+")
            cand = {
                "rule": "clip_repeated_front_bust_angle",
                "detail": (
                    f"repeated shot: {length} consecutive cuts "
                    f"({ ' -> '.join(run['cuts']) }) share the same "
                    f"(angle={a}, framing={f}) — {why}"),
                "angle": a, "framing": f, "run": run["cuts"], "run_length": length,
            }
            _emit_into(cand, card_of(j), options, labels[j], j, errors,
                       warnings, overrides, states)

    for name in DIRECTING_GATE_CHECKS:
        states.setdefault(name, "pass")
    check_names = list(DIRECTING_GATE_CHECKS)
    if pregen:
        states.setdefault("pregen_declaration", "pass")
        check_names.append("pregen_declaration")
    passed = not errors
    checks = {name: states.get(name, "pass") for name in check_names}
    undeclared = [labels[k] for k in range(n)
                  if not af[k]["angle"] or not af[k]["framing"]]
    metrics = {
        "cuts": n,
        "angles_framings": [
            {"cut_id": labels[k], "angle": af[k]["angle"],
             "framing": af[k]["framing"],
             "source": ("declared" if af[k]["declared"] else
                        ("text_fallback" if af[k]["text_fallback"] else "none"))}
            for k in range(n)],
        "undeclared_angle_framing_cuts": undeclared,
        "repeated_runs": runs,
        "talking_singing_cuts": [labels[k] for k in range(n)
                                 if _is_talking_singing(card_of(k), text_keys)],
    }
    out = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "sequence_directing",
        "passed": passed,
        "verdict": "pass" if passed else "fail",
        "counts": {"cuts": n, "errors": len(errors),
                   "warnings": len(warnings), "overrides": len(overrides)},
        "checks": checks,
        "metrics": metrics,
    }
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    out["limit"] = ("directing hard gates (0 paid calls) — declaration/text "
                    "contract lint only; the generator obeying the card and "
                    "the final picture are human review")
    return out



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
    notes: list[dict] = []
    unexecuted: list[dict] = []

    def emit(candidates, check_name: str) -> None:
        if candidates is None:
            _add_state(states, check_name, "skipped")
            return
        if isinstance(candidates, dict):
            candidates = [candidates]
        before_state = states.get(check_name)
        saw_skip_note = False
        for cand in candidates:
            if "_unexecuted_reason" in cand:
                # explicit non-execution: status skipped + unexecuted_reason
                rec: dict = {
                    "check": check_name,
                    "status": "skipped",
                    "unexecuted_reason": cand["_unexecuted_reason"],
                }
                if cand.get("sub_check"):
                    rec["sub_check"] = cand["sub_check"]
                if cand.get("unexecuted_detail"):
                    rec["detail"] = cand["unexecuted_detail"]
                unexecuted.append(rec)
                saw_skip_note = True
                continue
            if cand.get("info_only"):
                note = {k: v for k, v in cand.items() if k != "info_only"}
                note.setdefault("check", check_name)
                notes.append(note)
                continue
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
        if saw_skip_note and states.get(check_name) == before_state:
            # every sub-part that could run stayed skipped -> skipped
            _add_state(states, check_name, "skipped")

    emit(_check_freeze_end_phrasing(card, text_keys, opts),
         "freeze_end_phrasing")
    emit(_check_single_rule(card, opts), "single_rule")
    emit(_check_victim_reaction(card, opts), "victim_reaction")
    emit(_check_start_frame_anchors(card, opts), "start_frame_anchors")
    emit(_check_lip_sync_review(card, opts), "lip_sync_review")
    emit(_check_stacked_camera_moves(card, text_keys, opts),
         "stacked_camera_moves")
    emit(_check_unattributed_quote_dialogue(card, text_keys, opts),
         "unattributed_quote_dialogue")
    emit(_check_i2v_still_redescription(card, text_keys, opts),
         "i2v_still_redescription")
    emit(_check_excessive_vfx_in_midfight(card, text_keys, opts),
         "excessive_vfx_in_midfight")
    emit(_check_missing_aftermath_or_payoff(card, text_keys, opts),
         "missing_aftermath_or_payoff")
    emit(_check_missing_reaction_anchor(card, text_keys, opts),
         "missing_reaction_anchor")
    emit(_check_entity_lock_missing(card, opts), "entity_lock_missing")
    emit(_check_action_speed_too_slow(card, text_keys, opts),
         "action_speed_too_slow")
    emit(_check_global_fast_forward_excessive(card, opts),
         "global_fast_forward_excessive")
    emit(_check_speed_jump_cliff(card, opts), "speed_jump_cliff")
    emit(_check_prop_deform_without_contact(card, text_keys, opts),
         "prop_deform_without_contact")
    emit(_check_negative_vfx_trigger(card, text_keys, opts),
         "negative_vfx_trigger")
    emit(_check_vfx_unbound_surface(card, text_keys, opts),
         "vfx_unbound_surface")

    # --- #0.7 mid-transition A->B->C keyframe split + 6-face turnaround
    #     separation (opt-in: declared fields or options; else "skipped") ---
    emit(_check_mid_transition_keyframe_split(card, text_keys, opts),
         "mid_transition_keyframe_split")
    emit(_check_frame_chaining_drift_risk(card, text_keys, opts),
         "frame_chaining_drift_risk")
    emit(_check_turnaround_in_video_prompt(card, text_keys, opts),
         "turnaround_in_video_prompt")

    # --- directing hard gates (Gates 2/3/4) — opt-in per card ---
    if _truthy(opts.get("directing_gates", False)):
        emit(_check_missing_shot_purpose(card, opts), "missing_shot_purpose")
        emit(_check_static_talking_head_loop(card, text_keys, opts),
             "static_talking_head_loop")
        emit(_check_vfx_purpose_gate(card, text_keys, opts), "vfx_purpose_gate")
        emit(_check_hangul_in_visual_prompt(card, text_keys, opts),
             "hangul_in_visual_prompt")
        emit(_check_character_name_label_risk(card, text_keys, opts),
             "character_name_label_risk")
        emit(_check_uniform_viseme_timing(card, text_keys, opts),
             "uniform_viseme_timing")
    else:
        for _name in ("missing_shot_purpose", "static_talking_head_loop",
                      "vfx_purpose_gate", "hangul_in_visual_prompt",
                      "character_name_label_risk", "uniform_viseme_timing"):
            _add_state(states, _name, "skipped")

    # --- Gate 5 strict pre-generation declaration contract — opt-in ---
    if _truthy(opts.get("pregen_declaration", False)):
        emit(_check_pregen_declaration(card, opts), "pregen_declaration")
    else:
        _add_state(states, "pregen_declaration", "skipped")

    # --- 2026-12-29 opt-in card blocks: motion {start,action,end}, take
    #     review ledger {verdict,note}, voice_lang / sub_lang — each stays
    #     "skipped" (None) when the card does not declare the block ---
    emit(_check_motion_breakdown(card, text_keys, opts), "motion_breakdown")
    emit(_check_take_review(card, opts), "take_review")
    emit(_check_language_declaration(card, opts), "language_declaration")
    # --- 2026-12-29 opt-in warnings from the 3rd film postmortem
    #     ([가설/힌트] — 3편 실전 메모 기반, A/B 대조군 없음): mid-action
    #     stitch frame stability + previz fluid proxy — each stays
    #     "skipped" (None) when the card does not declare the block ---
    emit(_check_stitch_frame_stability(card, opts), "stitch_frame_stability")
    emit(_check_previz_proxies(card, opts), "previz_proxies")
    # --- 2026-12-31 opt-in visual style / composition reference rules
    #     (하늘·구름·바다 3원칙 + 무하 순환 시선 구도) — each stays "skipped"
    #     (None) unless the card/options opt in ---
    emit(_check_sky_cloud_sea_gradient(card, text_keys, opts),
         "sky_cloud_sea_gradient")
    emit(_check_mucha_closed_loop_gaze(card, text_keys, opts),
         "mucha_closed_loop_gaze")
    # --- 2026-12-31 opt-in reference leak / identity / repair rules
    #     (#39 うきよ reference-sheet leak guard + identity marker floor;
    #     #28 PENGUINJA 3-line repair contract) — each stays "skipped" (None)
    #     unless the card/options declare the opt-in fields ---
    emit(_check_reference_sheet_leak_guard(card, text_keys, opts),
         "reference_sheet_leak_guard")
    emit(_check_identity_marker_floor(card, text_keys, opts),
         "identity_marker_floor")
    emit(_check_repair_3line_contract(card, opts), "repair_3line_contract")
    # --- 2026-12-31 opt-in @DeepDive_KR 9원칙 5 rules + the cross-rule
    #     conflict resolution layer — each stays "skipped" (None) unless the
    #     card/options declare the opt-in fields.  Info-only conflict notes
    #     land in out["notes"], never as warnings ---
    emit(_check_end_frame_guard(card, opts), "end_frame_guard")
    emit(_check_camera_facing_gaze_guard(card, text_keys, opts),
         "camera_facing_gaze_guard")
    emit(_check_single_color_light_bleed_guard(card, text_keys, opts),
         "single_color_light_bleed_guard")
    emit(_check_handoff_and_obstacle_side_guard(card, text_keys, opts),
         "handoff_and_obstacle_side_guard")
    emit(_check_multishot_min_duration_and_carryover(card, text_keys, opts),
         "multishot_min_duration_and_carryover")
    emit(_check_rule_conflict_resolution(card, opts),
         "rule_conflict_resolution")
    # --- 2026-12-31 opt-in kolbo failure-catalog rules (7 checks, MIT
    #     Zoharvan12/kolbo-skills) — warning only; every skip carries an
    #     explicit unexecuted_reason record in out["unexecuted"] ---
    emit(_check_no_prior_take_frame_ref(card, text_keys, opts),
         "no_prior_take_frame_ref")
    emit(_check_camera_axis_side_and_geography(card, text_keys, opts),
         "camera_axis_side_and_geography")
    emit(_check_realtime_no_slowmo_and_jump_beats(card, text_keys, opts),
         "realtime_no_slowmo_and_jump_beats")
    emit(_check_negative_two_cast_tag_guard(card, text_keys, opts),
         "negative_two_cast_tag_guard")
    emit(_check_no_music_extended_guard(card, text_keys, opts),
         "no_music_extended_guard")
    emit(_check_unnamed_standin_guard(card, text_keys, opts),
         "unnamed_standin_guard")
    emit(_check_call_budget_and_start_state_guard(card, text_keys, opts),
         "call_budget_and_start_state_guard")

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
    if notes:
        out["notes"] = notes
    if unexecuted:
        out["unexecuted"] = unexecuted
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
    seq_directing = bool(isinstance(options, dict)
                         and _truthy(options.get("directing_gates")))
    per_card_options = options
    if seq_directing:
        per_card_options = dict(options)
        per_card_options.pop("directing_gates", None)
        # the sequence gate already merges Gate 5 at sequence level
        per_card_options.pop("pregen_declaration", None)
    results: list[dict] = []
    end_by_id: dict[str, object] = {}
    prev_id = None
    prev_end = None
    prev_speed = None
    prev_ramped = False
    prev_axis = None
    errors: list[dict] = []
    warnings: list[dict] = []
    overrides: list[dict] = []
    notes: list[dict] = []
    unexecuted: list[dict] = []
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
        card_opts = per_card_options
        if prev_speed is not None \
                and not any(card.get(k) is not None for k in _PREV_SPEED_KEYS):
            card_opts = (dict(per_card_options)
                         if isinstance(per_card_options, dict) else {})
            card_opts.setdefault("prev_speed_x", prev_speed)
            if prev_ramped:
                card_opts.setdefault("prev_speed_ramp_effect", True)
        if prev_axis is not None \
                and not any(card.get(k) is not None for k in _PREV_AXIS_KEYS):
            if card_opts is per_card_options:
                card_opts = (dict(per_card_options)
                             if isinstance(per_card_options, dict) else {})
            card_opts.setdefault("prev_axis_side", prev_axis)
        res = check_clip_card(card, prev_end_frame_ref=prev_ref,
                              options=card_opts)
        res["card_index"] = idx
        results.append(res)
        cid = card.get("clip_id")
        if cid is not None:
            end_by_id[str(cid)] = card.get("end_frame_ref") or card.get("end_frame")
        prev_id = cid
        prev_end = card.get("end_frame_ref") or card.get("end_frame")
        _sk, _sv = _present_value(card, _SPEED_KEYS)
        prev_speed = _as_number(_sv)
        prev_ramped = any(_truthy(card.get(k)) for k in
                         _SPEED_RAMP_KEYS + _INTENTIONAL_SPEED_CONTRAST_KEYS)
        _cur_axis, _cur_axis_src = _axis_side_declared(card, {})
        prev_axis = _cur_axis if _cur_axis_src is not None else None
        for key, bucket in (("errors", errors), ("warnings", warnings),
                            ("overrides", overrides), ("notes", notes),
                            ("unexecuted", unexecuted)):
            for item in res.get(key) or []:
                item = dict(item)
                item.setdefault("card_index", idx)
                if cid is not None:
                    item.setdefault("clip_id", str(cid))
                bucket.append(item)

    seq = None
    if seq_directing:
        seq = check_sequence_directing_gates(cards, options=options)
        for item in seq.get("errors") or []:
            item = dict(item)
            item.setdefault("scope", "sequence_directing")
            errors.append(item)
        for item in seq.get("overrides") or []:
            item = dict(item)
            item.setdefault("scope", "sequence_directing")
            overrides.append(item)

    passed = (all(r.get("passed") for r in results)
              and (seq is None or seq.get("passed")))
    out: dict = {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "cards",
        "passed": passed,
        "counts": {"cards": len(results), "errors": len(errors),
                   "warnings": len(warnings), "overrides": len(overrides)},
        "cards": results,
    }
    if seq is not None:
        out["sequence_directing_gates"] = seq
    if errors:
        out["errors"] = errors
    if warnings:
        out["warnings"] = warnings
    if overrides:
        out["overrides"] = overrides
    if notes:
        out["notes"] = notes
    if unexecuted:
        out["unexecuted"] = unexecuted
    out["limit"] = _LIMIT
    return out


def lint_clip_card(card: dict, *, prev_end_frame_ref=None,
                   options: dict | None = None) -> dict:
    """Alias of ``check_clip_card`` (lint naming used by other tools)."""
    return check_clip_card(card, prev_end_frame_ref=prev_end_frame_ref,
                           options=options)


# ---------------------------------------------------------------------
# CLI — card / cards / sequence directing gates (0 paid calls)
# ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="clip_gate: clip-card lint + directing hard gates")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_card = sub.add_parser("card", help="lint one clip card (JSON file)")
    p_card.add_argument("path")
    p_card.add_argument("--directing", action="store_true",
                        help="enable the directing hard gates (Gates 2/3/4)")
    p_card.add_argument("--pregen", action="store_true",
                        help="enable the strict pre-generation declaration contract")
    p_card.add_argument("--mid-transition", action="store_true",
                        help="#0.7: also scan prompt text for 2+ state transitions (A->B->C split)")
    p_card.add_argument("--turnaround", action="store_true",
                        help="#0.7: also scan prompt text for a six-face turnaround listing")
    p_card.add_argument("--sky-cloud-sea", action="store_true",
                        dest="sky_cloud_sea",
                        help="opt-in: sky/cloud/sea 3-principle reference rule check")
    p_card.add_argument("--mucha-gaze", action="store_true",
                        dest="mucha_gaze",
                        help="opt-in: Mucha closed-loop gaze composition rule check")
    p_card.add_argument("--reference-sheet", action="store_true",
                        dest="reference_sheet",
                        help="opt-in: first-frame reference-sheet leak guard")
    p_card.add_argument("--repair-contract", action="store_true",
                        dest="repair_contract",
                        help="opt-in: 3-line repair contract (keep/fix/pass_criterion)")
    p_card.add_argument("--end-frame-guard", action="store_true",
                        dest="end_frame_guard",
                        help="opt-in: end-frame 4-condition guard")
    p_card.add_argument("--gaze-guard", action="store_true",
                        dest="gaze_guard",
                        help="opt-in: non-camera (no lens-facing) gaze guard")
    p_card.add_argument("--light-falloff", action="store_true",
                        dest="light_falloff",
                        help="opt-in: colored-light falloff / base-color guard")
    p_card.add_argument("--handoff-guard", action="store_true",
                        dest="handoff_guard",
                        help="opt-in: handoff hand / obstacle side / two-hand roles guard")
    p_card.add_argument("--multishot-guard", action="store_true",
                        dest="multishot_guard",
                        help="opt-in: multishot min duration + carryover state guard")

    p_cards = sub.add_parser("cards", help="lint an ordered card list (JSON)")
    p_cards.add_argument("path")
    p_cards.add_argument("--directing", action="store_true")
    p_cards.add_argument("--pregen", action="store_true")
    p_cards.add_argument("--mid-transition", action="store_true")
    p_cards.add_argument("--turnaround", action="store_true")
    p_cards.add_argument("--sky-cloud-sea", action="store_true",
                         dest="sky_cloud_sea")
    p_cards.add_argument("--mucha-gaze", action="store_true",
                         dest="mucha_gaze")
    p_cards.add_argument("--reference-sheet", action="store_true",
                         dest="reference_sheet")
    p_cards.add_argument("--repair-contract", action="store_true",
                         dest="repair_contract")
    p_cards.add_argument("--end-frame-guard", action="store_true",
                         dest="end_frame_guard")
    p_cards.add_argument("--gaze-guard", action="store_true",
                         dest="gaze_guard")
    p_cards.add_argument("--light-falloff", action="store_true",
                         dest="light_falloff")
    p_cards.add_argument("--handoff-guard", action="store_true",
                         dest="handoff_guard")
    p_cards.add_argument("--multishot-guard", action="store_true",
                         dest="multishot_guard")

    p_seq = sub.add_parser("sequence", help="run the directing hard gates on a cut plan / card list")
    p_seq.add_argument("path")
    p_seq.add_argument("--pregen", action="store_true",
                       help="also run the strict pre-generation declaration contract")

    p_pre = sub.add_parser("pregen", help="strict pre-generation declaration contract (Gate 5)")
    p_pre.add_argument("path")

    p_mf = sub.add_parser("model-fit", help="model capability profile fit check (model_profiles.json)")
    p_mf.add_argument("path", nargs="?", help="cut-plan JSON path (omit with --list)")
    p_mf.add_argument("--model", default="generic",
                      help="profile name (veo-3.1-lite|veo-3.1-fast|veo-3.1-full|muse-video|generic)")
    p_mf.add_argument("--list", action="store_true", dest="list_models",
                      help="list the supported models with evidence status")

    p_ap = sub.add_parser("action-physics", help="#0.4 ACTION_PHYSICS combat/action choreography physics gate (action_physics.py)")
    p_ap.add_argument("path", help="cut-plan JSON path")
    p_ap.add_argument("--strict", action="store_true",
                      help="fail-closed: undeclared combat/action cuts are errors and are read from prompt cues")

    args = parser.parse_args(argv)
    if args.cmd == "action-physics":
        import action_physics as AP
        res = AP.action_physics_check(args.path, strict=args.strict)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("passed") else 1
    if args.cmd == "model-fit":
        import model_profiles as MP
        if getattr(args, "list_models", False) or not args.path:
            res = MP.check_model_fit(None)
        else:
            res = MP.check_model_fit(args.path, model=args.model)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("passed") else 1
    data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    options = {} if (getattr(args, "directing", False)
                     or getattr(args, "pregen", False)
                     or getattr(args, "mid_transition", False)
                     or getattr(args, "turnaround", False)
                     or getattr(args, "sky_cloud_sea", False)
                     or getattr(args, "mucha_gaze", False)
                     or getattr(args, "reference_sheet", False)
                     or getattr(args, "repair_contract", False)
                     or getattr(args, "end_frame_guard", False)
                     or getattr(args, "gaze_guard", False)
                     or getattr(args, "light_falloff", False)
                     or getattr(args, "handoff_guard", False)
                     or getattr(args, "multishot_guard", False)) else None
    if getattr(args, "directing", False):
        options["directing_gates"] = True
    if getattr(args, "pregen", False):
        options["pregen_declaration"] = True
    if getattr(args, "mid_transition", False):
        options["mid_transition_split"] = True
    if getattr(args, "turnaround", False):
        options["turnaround_separation"] = True
    if getattr(args, "sky_cloud_sea", False):
        options["sky_cloud_sea_gradient"] = True
    if getattr(args, "mucha_gaze", False):
        options["mucha_closed_loop_gaze"] = True
    if getattr(args, "reference_sheet", False):
        options["reference_sheet_leak_guard"] = True
    if getattr(args, "repair_contract", False):
        options["repair_3line_contract"] = True
    if getattr(args, "end_frame_guard", False):
        options["end_frame_guard"] = True
    if getattr(args, "gaze_guard", False):
        options["camera_facing_gaze_guard"] = True
    if getattr(args, "light_falloff", False):
        options["enforce_light_falloff"] = True
    if getattr(args, "handoff_guard", False):
        options["handoff_and_obstacle_side_guard"] = True
    if getattr(args, "multishot_guard", False):
        options["multishot_min_duration_and_carryover"] = True
    if args.cmd == "card":
        res = check_clip_card(data, options=options)
    elif args.cmd == "cards":
        res = check_clip_cards(_as_cut_list_local(data), options=options)
    elif args.cmd == "pregen":
        res = check_pregen_declaration(data, options=None)
    else:
        res = check_sequence_directing_gates(data, options=options)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
