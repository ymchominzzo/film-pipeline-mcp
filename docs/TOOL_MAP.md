# TOOL_MAP — film-pipeline-mcp 55 도구 지도 (1장)

기준: `server.py`의 `@mcp.tool()` **55개** 전수(커밋 `e978296`, 2026-12-29). 모든 도구는 0원(`paid_calls: 0`)이며 생성기(Flow)를 호출하지 않는다.
**입구는 `pre_gen_check()` → `post_gen_check()` 둘뿐** — 샷 하나를 돌릴 때 55개 중에서 골라 쓰지 않는다. 나머지 53개는 이 두 게이트 안에 묶여 돌거나, 컷 플랜·픽셀 레벨 보조 게이트다.

- "감싸는 곳" = 이 도구가 실제로 호출하는 레포/모듈.
- 표기: `passed: true`·`verdict`는 게이트 판정. "프록시"는 색 마스크·luma 등 픽셀 통계 기반 측정(의미 판정 아님).

## 0. 입구 2-게이트 — Core entry gates (6)

| 도구 | 감싸는 곳 | 실제로 잡는 것 / 하는 일 |
|---|---|---|
| `prepare_shot` | `pipeline.py` → Stillframe · stillgen · Canvaslint · choreo(`prompt_compile`/`timeline_compile`) · vector_layers · action_blocking · I2V anchor | Flow 앞단 컴파일: `flow.prompt`/`negative`/`palette`/`dimensions`/`start_frame`/`character_refs`/`beat_window` + `review_spec` + `trace/1`. 게이트가 아님(통과 여부는 `stage_passed`에만) |
| `pre_gen_check` | `prepare_shot` 전체(`full=True`) + `verify.scan_forbidden` | **① 생성 전 게이트 `gate/1`**: Stillframe·stillgen·Canvaslint·`timeline_compile`·vector_layers·blocking·i2v_anchor 오류 + 컴파일 프롬프트 금지어. `passed: true`일 때만 `prompt`·`negative`·`review_spec` 지급. **컷 플랜 게이트(`clip_gate_check`·`pregen_declaration_check`·`model_fit_check`·`action_physics_check`·`identity_gate_check`)는 여기 번들 아님 — 따로 호출** |
| `post_gen_check` | `pipeline.py` + `verify.check_image_file`/`probe_video`/`measure_volume` → Framecheck(`review_output`) | **② 생성 후 게이트 `gate/1`**: 프레임 — 존재·디코드·해상도 vs 선언·`black_frame`(luma 히스토그램) / 영상 — ffprobe 길이·비디오·오디오 스트림·해상도·volumedetect 무음 / `review_spec`의 Framecheck 프록시. `verdict: pass\|human_review\|fail`, 남은 것은 `human_review.items` |
| `review_output` | `pipeline.py` → Framecheck | 프레임 + `review_spec` → 체크별 verdict·`failed_checks`·`skipped`·`human_review`·역제안(`suggestions`). `post_gen_check`가 내부 호출 |
| `post_edit_concat` | `pipeline.py` (ffmpeg CLI) | 클립 `[start_s, end_s]` 비트 트림 + 선택 `speed` + concat 명령 생성(`execute=True`면 실행·길이 probe). 게이트 아님 |
| `trim_beat_clips` | `post_edit_concat` 별칭 | 비트 창 트림·연결 |

## 1. clip_gate · action_physics · identity · motion_qa · overlap · hangul (10)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `clip_gate_check` | `clip_gate.py` | 컷 카드/컷 플랜 사전 린트 `clip-gate/1`: freeze-end 문구·단일 규칙 초과·피격 반동 누락·시작 그림 앵커·이음매 연속성·대사 립싱크 리마인더 · WORLD_LOCK(`entity_lock_missing`) · 선언 배속 `playback_speed_x`(1.0–1.35×)·`speed_jump_cliff`(인접 ≤0.25×)·VFX 표면 결속·강체 인과. 옵트인: directing gates(Gates 2/3/4 — 반복 정면 앵글·`shot_purpose` 누락·무목적 VFX·날 한글·이름 라벨·균등 비짐), `pregen_declaration`(Gate 5), #0.7 전환 분할/체이닝 드리프트/턴어라운드, `motion` 3슬롯, `take_review`, `language_declaration`, 경고 2종(`stitch_frame_stability`·`previz_proxies`), 2026-12-31 옵트인 시각 레퍼런스 2종(`sky_cloud_sea_gradient`·`mucha_closed_loop_gaze` — warning 전용, 미선언 시 skipped), 2026-12-31 옵트인 레퍼런스 누출·식별점·수리 3줄 3종(`reference_sheet_leak_guard`·`identity_marker_floor`·`repair_3line_contract` — warning 전용, 미선언 시 skipped; 순수 헬퍼 `compile_reference_sheet_header`·`diagnose_frame_drift`), 2026-12-31 옵트인 @DeepDive_KR 9원칙 5종(`end_frame_guard`·`camera_facing_gaze_guard`·`single_color_light_bleed_guard`·`handoff_and_obstacle_side_guard`·`multishot_min_duration_and_carryover` — warning 전용, 미선언 시 skipped) + 교차 규칙 충돌 해소 레이어(`rule_conflict_resolution` — `clip_conflict_first_frame_mode`·`notes[]` 5충돌 해소), 2026-12-31 옵트인 kolbo failure-catalog 7종(MIT Zoharvan12/kolbo-skills — `no_prior_take_frame_ref`·`camera_axis_side_and_geography`·`realtime_no_slowmo_and_jump_beats`·`negative_two_cast_tag_guard`·`no_music_extended_guard`·`unnamed_standin_guard`·`call_budget_and_start_state_guard` — warning 전용, 미실행 시 `unexecuted[]`에 `status:"skipped"`+`unexecuted_reason` 명시, `rule_conflict_resolution` 6~10 확장·`notes[]`). 전 규칙 override 가능 |
| `pregen_declaration_check` | `clip_gate.py` | **Gate 5**: 컷마다 `shot_purpose`·`entity_lock`·`appearance_prop_flow`·`playback_speed_x`·`handle_overlap` 5필드 누락/모호/범위 위반 → fail-closed error |
| `model_fit_check` | `model_profiles.py` + `model_profiles.json` | 모델 5종 프로파일 대조: 길이·해상도·독립 피사체·빠른 동작·소품 수 보존·프롬프트 단어 cap·컷 간 동일인물 + `recommended_model` |
| `action_physics_check` | `action_physics.py` | 전투 5차원(`weight_transfer`·`recoil_reaction`·`transition_gap`·`weapon_space_fit`·`footwork_pivot`) + `hand_contact` end_frame 가드·`mechanism_state` 가드. 옵트인, `strict=True`면 fail-closed |
| `identity_gate_check` | `identity_gate.py` | overlap-chain depth > 2(`overlap_chain_too_deep`) · `cast_id` 미등록 · `compare_cut_identity` 픽셀 프록시(팔레트·스타일·피부톤·커버리지·컷 내부 start↔tail 드리프트) |
| `video_audit_check` | `video_audit.py` | 완성 mp4 감사 `video-audit/1`: `frozen_share`·`still_runs`·`black_cuts`·`letterbox`·`cut_rate`(flash cut/fast pace)·`long_still`·−14 LUFS `loudness`·9:16 `delivery` + 비차단 `diagnostics`(rhythm_grid·silence_vacuum·palette_flip_events·peak_highfreq_note) |
| `motion_qa_check` | `motion_qa.py` (h3-combat-impact MIT 이식) | 24fps 모션 곡선: `end_stall`·`opening_weak`·`low_motion_span_s`·`peak_count`·`footplant_slide`·`sharpness`; `clip_b` 주면 seam dead-spot |
| `match_overlap_frame_check` | `overlap_match.py` | `next_clip` raw [1.8, 3.5]s에서 물리 착지 프레임 k*(visual MAE·edge·`bg_shift_px`·motion 방향) → `hard_cut_at_match` \| `angle_cut_or_whip_fallback` |
| `extract_overlap_seed_check` | `overlap_match.py` | C(n−1)의 `cut_out_s − overlap_s`(2.0–3.0s 핸들) 프레임을 C(n) I2V 시드 PNG로 추출 |
| `hangul_viseme_prompt_check` | `hangul_visemes.py` | 한글 음절 → 입모양 비짐 비트(순음 `ㅁㅂㅃㅍ` = LIPS_CLOSED 앵커) + 100% 영어 `prompt_hint`; `syllable_timings`로 비정박 타이밍 |

## 2. Canvaslint (3)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `canvaslint_lint` | `Canvaslint/canvaslint.py` | 선언 텍스트 lint verdict/1 — `trace_id`·`content_hash`·`packs_hash`, `require_i2v=True`면 I2V 앵커 누락 error |
| `canvaslint_lint_file` | `Canvaslint/canvaslint.py` | 같은 판, 파일 입력 |
| `canvaslint_compare_ab` | `Canvaslint/canvaslint.py` | A/B 한 변수만 변경 검사 |

## 3. Stillframe (3)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `stillframe_check` | `Stillframe/engine.py` | 이미지 명세 DSL 문법·의미 검사(평가 없음) |
| `stillframe_evaluate` | `Stillframe/engine.py` | DSL 판정 verdict/1 + `palette` + `summary` |
| `stillframe_palette` | `Stillframe/engine.py` | DSL 정규 팔레트 `palette/1` |

## 4. stillgen (3)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `stillgen_compile` | `stillgen/stillgen.py`(+`vector_body`·`skeleton_extract`) | DSL → 생성 요청 + Canvaslint 텍스트 + framecheck spec |
| `stillgen_validate` | `stillgen/stillgen.py` | 요청 전체 선언 판정 verdict/1 |
| `stillgen_extract_style` | `stillgen/stillgen.py` | 선언 팔레트/픽셀 샘플 → 스타일 프로필 |

## 5. choreo (14, 상태 도구는 `session_id` 격리)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `motion_eval` | `choreo/engine.py` | 동작 DSL 실행 + lint, 세션 격리(차단 오류 시 롤백) |
| `motion_check` | `choreo/engine.py` | 문법·의미 검사만(상태 변경 없음) |
| `motion_inspect` | `choreo/engine.py` | 그 세션의 커밋된 씬 상태 |
| `motion_tx` | `choreo/engine.py` | 세션 스냅샷 `snapshot\|restore\|list` |
| `motion_export` | `choreo/engine.py` | 커밋 타임라인 JSON + 렌즈 투영 프레임(선택 previz) |
| `motion_prompt_compile` | `choreo/prompt_compile.py` | 선언 dict → 시각 프롬프트 조각 + 손실 기록 |
| `motion_timeline_compile` | `choreo/prompt_compile.py` | 타임라인 스펙 → 3갈래 컴파일 + lint(+blocking 산문 스캔) |
| `motion_video_extract` | `choreo/video_extract.py` | 프레임 시퀀스 → 벡터(역추출) |
| `motion_vector_presets` | `choreo/vector_layers.py` | 벡터 층 장르 프리셋(`sword_clash`·`chase`·`static_dialogue`) |
| `motion_vector_lint` | `choreo/vector_layers.py` | gain 합·패럴랙스 부호·`camera.axis_side` 일관성(**한 선언 안**)·앵커 반경·이중 계산·affect 역추론 |
| `motion_vector_eval` | `choreo/vector_layers.py` | 궤적 시뮬레이션 + 불변식(추종 `lagged_correlation`·스타일 임팩트 상관·앵커 거리·패럴랙스 오차/부호/단조성·팔레트 합) |
| `motion_vector_compile` | `choreo/vector_layers.py` | 프롬프트 조각 + 체크리스트(기준 좌표 1개 규칙) |
| `motion_action_blocking_lint` | `choreo/action_blocking.py` | 산문 스캔 + 선언 검증: 무예고 횡단·2D 평면 분리·근접 0.5–1.0m·아군 오사·결과만 쓰러짐·사격 off-hand·3/4 사선·진영 대비·lane/`at`/facing 잠금 |
| `motion_action_blocking_compile` | `choreo/action_blocking.py` | 블로킹 선언 → 영어 프롬프트 조각 + 손실 기록 |

## 6. Framecheck (13)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `framecheck_palette` | `Framecheck/framecheck.py` | 선언 팔레트 대조(없으면 측정만) |
| `framecheck_dimensions` | `Framecheck/framecheck.py` | 치수·종횡비 vs 선언 |
| `framecheck_label` | `Framecheck/framecheck.py` | 보호 bbox 안 픽셀 동일성(라벨·로고 보존) |
| `framecheck_text` | `Framecheck/framecheck.py` | OCR 기대 vs 관측 텍스트 대조 |
| `framecheck_ocr` | `Framecheck/framecheck.py` | 외부 tesseract OCR(미설치면 `available: false`) |
| `framecheck_drift` | `Framecheck/framecheck.py` | 두 이미지 평균 색 드리프트 |
| `framecheck_contact` | `Framecheck/framecheck.py` | 색 마스크 접촉 프록시(마스크 없으면 `human_review`) |
| `framecheck_penetration` | `Framecheck/framecheck.py` | 공격 색 → torso bbox 침범 프록시 |
| `framecheck_formation` | `Framecheck/framecheck.py` | 진형 슬롯 점유 프록시 |
| `framecheck_motion` | `Framecheck/framecheck.py` | contact/penetration/formation 묶음 실행 |
| `framecheck_video_time` | `Framecheck/video_check.py` | 시간축 프록시: mean-colour jump(`flicker_frames`)·`palette_drift_first_last`·궤적 centroid·접촉 시각·관통 프레임 |
| `framecheck_vector_layers` | `Framecheck/video_check.py` | 카메라 추종 `lagged_correlation`·패럴랙스 부호/깊이 단조·팔레트 비중·스타일 드리프트. measurable vs declaration-only 변수 목록 반환(`camera.axis_side`는 declaration-only) |
| `framecheck_entity_time` | `Framecheck/video_check.py` | `freeze`(비주인공 영역 차분·색 격리·동결 객체 이동·해제 연속) / `speed_contrast`(주인공 vs 다른 개체 모션 에너지 비율). 마스크 없으면 `human_review` |

## 7. skills · repo_status (3)

| 도구 | 감싸는 곳 | 실제로 잡는 것 |
|---|---|---|
| `skills_index` | `skills_index.py` | 7개 스킬 팩 `SKILL.md` 인덱스(제목·요약·헤딩·해시) |
| `skill_get` | `skills_index.py` | 한 스킬 전문(`content`) |
| `repo_status` | `loader.py` | 12개 레포 위치·커밋 핀·로드된 모듈 |

## 이미 있는 것 (What is already covered) — 3편 실패 유형별

| 실패 유형 | 이미 있는 검사 |
|---|---|
| 위치·좌우 배치 | `motion_action_blocking_lint`(lane·at·facing·진영 잠금) · `framecheck_formation`(슬롯 점유) · `action_physics_check`(`hand_contact` end_frame 가드) |
| 속도 — 선언 | `clip_gate_check` 선언 배속 1.0–1.35×·`global_fast_forward_excessive`·`speed_jump_cliff`(인접 ≤0.25×) · Gate 5 `playback_speed_x` |
| 속도 — 상대 | `framecheck_vector_layers`(px/frame 속도·패럴랙스) · `framecheck_entity_time.speed_contrast`(주인공 vs 다른 개체 비율) |
| 화풍 갈림 | `framecheck_drift` · `framecheck_vector_layers` palette/style drift · `identity_gate_check`(팔레트·스타일·피부톤·컷 내부 드리프트) · `clip_gate` `frame_chaining_drift_risk`(#0.7) |
| 인과 역전 (색 마스크 프록시) | `framecheck_vector_layers` `lagged_correlation` · `framecheck_contact` · `framecheck_penetration` · `clip_gate` `prop_deform_without_contact` · `action_physics_check` |
| 이음매 · 암전 | `clip_gate` `stitch_frame_stability` · `match_overlap_frame_check` · `framecheck_video_time` · `post_gen_check` `black_frame` · `video_audit_check` `black_cuts` · `motion_qa_check` seam dead-spot |
| 선언 계약 | `pregen_declaration_check`(Gate 5) · `clip_gate_check` directing gates · `model_fit_check` · `canvaslint_lint` |
| 렌더 감사 | `video_audit_check`(frozen / still / cut rate / loudness / delivery) · `motion_qa_check` · `post_gen_check` |

## Known verified gaps (2026-12-29 Ep.3 audit) — 진짜 빈칸 3개

| # | 빈칸 | 코드 근거 | 지금 대신하는 것 |
|---|---|---|---|
| 1 | **컷 간 `camera.axis_side` 180° 축 반전 자동 비교** 없음 | `Framecheck/video_check.py`의 `DECLARATION_ONLY_VARIABLES`에 `camera.axis_side`(픽셀 측정 불가로 분류). `choreo/vector_layers.py`의 `camera_axis_side_conflict`는 **한 선언 안** 부호 일관성만 검사 — 컷 A↔B 비교는 없음 | 컷별 `axis_side` 선언 + 사람 육안 |
| 2 | **화이트아웃 / 전체 밝은 플래시 프레임** 검사 없음(`black_frames`의 반대) | `post_gen_check`의 `black_frame`(luma ≤ 16 비율 ≥ 0.98)과 `video_audit_check` `black_cuts`는 암전만. `video_audit_check → diagnostics.palette_flip_events.monochrome_flashes`가 2–7프레임 무채색 플래시를 `bright_flash: luma ≥ 128` 플래그로 기록하지만 **비차단 텔레메트리**(판정 불변) | `diagnostics.palette_flip_events` 값 눈으로 확인 / `human_review.items` |
| 3 | **절대 체공 시간 / 미선언 슬로모 길이** 검사 없음(raw mp4 픽셀 기준) | 기존 속도 검사는 **선언** `playback_speed_x`(`clip_gate`·Gate 5) 또는 **상대 비율** `speed_contrast_proxy`. 선언 없이 생성기가 4–5초를 허공에 띄운 절대 duration을 raw mp4 픽셀에서 잡는 룰 없음(`video_audit_check`의 `frozen_share`/`long_still`은 정지 프레임용) | `motion_qa_check`의 `end_stall`/`low_motion_span_s` 진단 + 사람 육안 |

**시맨틱 인과 한계 (gap 아님 — 프록시의 한계)**: `framecheck_vector_layers`의 `lagged_correlation`(리더→팔로워 시간 지연 상관)은 **색상 마스크** 기반이다. 실사풍에서 "물기 전에 띠가 먼저 당겨졌다" 같은 의미적 cause→effect 순서 역전은 판정하지 못한다 — `framecheck_contact`·`framecheck_penetration`·`prop_deform_without_contact`도 물리 프록시일 뿐, **사람/육안(`human_review.items`) 검수** 영역이다.
