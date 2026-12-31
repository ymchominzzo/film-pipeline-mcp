# film-pipeline-mcp

> ## 🚪 입구 룰 — 샷 하나를 돌릴 때는 두 게이트만 부른다 (2026-12-29)
>
> **55개 도구 중에서 골라 쓰지 않는다.** 생성 전 `pre_gen_check()` → 생성(Flow, 이 서버 밖) → 생성 후 `post_gen_check()` — 이 두 리시트가 전부이고, 나머지 53개는 이 두 게이트 안에 묶여 돌거나 보조 점검이다. 55개 지도: [`docs/TOOL_MAP.md`](docs/TOOL_MAP.md)
>
> 1. **생성 전 — `pre_gen_check()`** (0원, `paid_calls: 0`, `gate/1`) → `passed: true` 리시트가 나와야만 생성기에 넣는다.
>    - 묶여 도는 것: Stillframe evaluate · stillgen compile/validate · Canvaslint · choreo `compile_prompt`/`timeline_compile` · vector_layers · blocking · I2V anchor(`start_frame`/`character_refs`/`beat_window`) · 컴파일 프롬프트 금지어 스캔.
>    - `passed: false`면 `errors[]`의 `fix`/`did_you_mean`만 고쳐 다시 `pre_gen_check()` — 생성 호출 금지. 통과 리시트의 `prompt`·`negative`·`review_spec`을 그대로 넘긴다.
>    - 컷 플랜 단위 선언 게이트(`clip_gate_check`·`pregen_declaration_check`·`model_fit_check`·`action_physics_check`·`identity_gate_check`)는 여기 번들되지 않는다 — 생성 전에 따로 돌려 `passed: true`를 확인한다.
> 2. **생성 후 — `post_gen_check(frames, review_spec)`** (0원, `gate/1`) → `verdict: pass` 리시트가 나와야만 concat/upscale(`post_edit_concat`)로 넘긴다.
>    - `file_checks`(파일 존재·디코드·해상도·`black_frame`), `video`면 ffprobe 길이·스트림·volumedetect 무음, `framecheck`(`review_spec`의 Framecheck 프록시: palette·dimensions·contact·video_time·vector_layers·entity_time …).
>    - `verdict: fail` → `errors[]`대로 그 컷만 고쳐 재생성. `verdict: human_review` → `human_review.items`를 눈/VLM으로 확인한 뒤에만 다음 단계.
>
> **경고 — README·스킬 글을 읽는 것만으로는 막지 못한다.** 3편 「손오공 vs 메두사」는 글만 참고하고 MCP 게이트를 한 번도 실행하지 않아, 이미 있는 검사(이음매·암전·드리프트·인과 프록시 등)도 걸리지 않은 채 나갔다. 글은 참고, 차단은 `pre_gen_check()`·`post_gen_check()` 리시트가 한다.

https://github.com/ymchominzzo/film-pipeline-mcp

> ## #0 WORLD_LOCK (최상위 불변 원칙 — 모든 게이트·VFX·타이밍 규칙에 우선)
>
> **[#73372] 캐릭터 전체씬에서의 "공간시간위치흐름과 캐릭터 외형및소품변화흐름까지"고정.**
> **[#73383] 대신 외형변화는 설계치(의도된상처등인지 아니면 트랜스폼인지 묻고정한뒤).**
>
> 1. **공간 · 시간 · 위치 · 흐름 고정** — 지속 개체 `N`(hero, z1~zN, props/scars, blade)은 컷을 넘어
>    같은 3D 공간 `(x,y,z)` · 시간 `t` · 위치·방향/축 · 상처·환경 흉터, 그리고 **나가는 동작 벡터(outgoing motion vector)**를 전체 씬 내내 유지한다.
> 2. **캐릭터 외형 및 소품 변화 흐름 고정** — 외형·소품은 단조 변화 흐름(마모·찢김, 먼지·젖음, 상처·흉터, 칼집→발도→피 묻은 칼날, 셔터 찌그러짐→칼자국)으로만 이어진다.
>    **계획되지 않은 외형·소품 드리프트는 금지.**
> 3. **설계된 외형 변화만 허용 — 생성 전에 묻고 고정(제안 → 선택)** — `cumulative_damage`(의도된 상처·먼지·찢어짐·젖음·발도/혈흔 등 단조 누적) 또는 `intentional_transform`(의도된 변신·각성·복장 교체)으로 선언·잠금된 변화만 통과. 선택 필드 `appearance_prop_flow`.
> 4. **연출·카메라만 바뀐다** — 컷별 변경은 같은 잠긴 월드를 어떻게 찍을지(카메라 위치·렌즈·앵글·컷 타이밍)뿐이다.
> 5. **단독 T2V 금지(다중 컷 액션 시퀀스 기본값)** — 마스터 개체/환경 앵커 프레임 + **I2V 체이닝**(직전 샷 끝 프레임 또는 잠긴 월드 앵커). `clip_gate_check`가 `entity_lock_missing`으로 검사.
>
> ## #0.5 ACTION_SPEED_NATURAL (자연 동작 배속 — 2026-12-25 개정)
>
> - **자연 생성 재생 속도는 `1.0–1.35×`(기본 `1.25–1.30×`)**. `1.35×` 초과는 비·옷자락·배경·주인공부터 좀비까지 함께 빨라지는 **전역 빨리감기(global fast-forward)** — `intentional_fast_forward: true` 또는 `speed_ramp_effect: true` 명시 비트만. `clip_gate_check`가 `global_fast_forward_excessive`로 검사.
> - **인접 컷 속도 연속성**: 연속 컷 배속 차이 **`≤ 0.25×`**(램프/의도 대비 제외) — `1.5× → 2.43×` 속도 절벽(`speed_jump_cliff`) 금지.
> - **체감 속도 ≠ 전역 빨리감기**: 코어 트림 · 컷 타이밍 · 임팩트 히트스톱/셰이크 · 휩 전환 · 디제틱 사운드 트랜지언트로. `1.0×` 미만은 **명시적 의도 슬로 모션 비트**(`intentional_slowmo: true`)뿐(`action_speed_too_slow`).
>
> ## #0.6 HANDLE_OVERLAP (I2V 핸들 겹침 물리 매칭 — 2026-12-25)
>
> - **연속 I2V 체인은 블라인드 `2.5s` 컷 금지** — `C(n)` 시작 프레임은 `C(n-1)`의 **`cut_out - overlap_s`(기본 `2.5s`, `2.0–3.0s` 핸들)** 프레임이다(`extract_overlap_seed_check`). 생성 후 `match_overlap_frame_check`가 `C(n)` raw `[1.8, 3.5]s` 안에서 **위치·실루엣(visual+edge) + 배경 정렬(`bg_shift_px`) + 동작 방향 연속성(`motion_dir_delta_deg`)** 합산 `composite_error ≤ ε`(기본 `0.18`)인 착지 프레임 `k*`를 찾아 **`hard_cut_at_match`** 한다.
> - `composite_error > ε`면 억지 하드 컷 금지 — **`angle_cut_or_whip_fallback`**(`30°` 앵글 컷 / 4–6프레임 휩 블러). 개막·하드 컷 단독 샷의 `2.0–3.0s` 프리롤 규칙은 그대로 유지.
>
> ## #0.1 CHARACTER_ID_LOCK (신원 고정 — 하드 차단, 2026-12-25)
>
> - **캐스트 정본 매니페스트 `cast-manifest/1`** — `cast_1`…`cast_N`에 `anchor_path`(정본 앵커 시트)·`hair_color_hint`·`eye_color_hint`·`outfit_lock`·`style_ref`, 선택 `anchor_signature`. 모든 캐릭터 컷은 등록된 `cast_id`를 선언한다 (**`missing_cast_id`/`unregistered_cast_id` 하드 error**).
> - **오버랩 체인 깊이 `max_chain=2`** — `overlap:*` 시드는 최대 2연속, 다음은 반드시 정본 앵커(`still:`·`anchor:`·`cast_id`)로 리셋. 3연속부터 **`overlap_chain_too_deep` 하드 error**.
> - **앵커 대조 `compare_cut_identity`** — 팔레트 유사도(0.75↓)·스타일(0.65↓, median)·피부톤 Δhue(30°↑)·커버리지 비(0.20↓) + **컷 내부 start↔tail 드리프트**(팔레트 0.78↓·스타일 0.60↓·피부 luma 35↑) → **`identity_drift_blocked`/`style_drift_blocked` 하드 error**. 픽셀 프록시 한계(얼굴 임베딩 모델이 더 강함)를 `limit`에 명시.
> - **지시 하드 게이트(Gates 2/3/4)** — `clip_gate.check_sequence_directing_gates(cuts)` (또는 `clip_gate_check(..., options={"directing_gates": true})`): `missing_shot_purpose`(`shot_purpose`·`camera_intent` 누락), `repeated_front_bust_angle`(정면 bust/MCU/CU 2연속·동일 (angle,framing) 3연속), `static_talking_head_loop`(static 말하는 컷 2연속 — `intentional_hold`+`hold_reason` 예외), **`vfx_purpose_gate`**(VFX 토큰이 있으면 `vfx_purpose`+`vfx_source`+`vfx_target` 3필드 계약 필수, `no_vfx: true`와 VFX 토큰 모순은 `vfx_token_contradicts_no_vfx`), **`raw_hangul_in_visual_prompt`**(시각 프롬프트 내 날 한글 금지 — `hangul_visemes` 영어 입모양 묘사만, `allow_text_in_frame: true` 예외), `character_name_label_risk`(캐릭터 표시 이름 라벨 금지), `uniform_viseme_timing`(정박 균등분할 비짐 금지 — `syllable_timings` 필수, `allow_uniform_viseme: true` 예외). 전부 **하드 error (fail-closed)**.
>
> ## #0.2 PREGEN_DECLARATION (Gate 5 — 생성 전 선언 계약, 2026-12-26)
>
> - **full_v5 적발**: 시퀀스 게이트 114 error(시퀀스) + Gate 1 비교 컷 1 error — 42컷 전부 선언이 비어 있어 지불 생성기가 기본값으로 채워졌다. 이제 유료 호출 **전에** 모든 컷이 다섯 필드를 명시 선언한다.
> - `pregen_declaration_check(cuts)` 또는 `clip_gate_check(cuts, options={"directing_gates": true, "pregen_declaration": true})` (0원, fail-closed):
>   1. **`shot_purpose`** — 이 컷이 존재하는 이유를 문장으로(3단어 이상, 자리표시자 금지)
>   2. **`entity_lock`** — 잠긴 세계 앵커(`prev_end_frame:<cut>` / `anchor:<파일>` / `{anchor, entities, world_anchor}`), 맨 boolean 금지
>   3. **`appearance_prop_flow`** — `cumulative_damage` / `intentional_transform`(+ `changes` 내용) 또는 `unchanged`
>   4. **`playback_speed_x`** — 숫자 1.0–1.35× (기본 1.25–1.30×); 1.0× 미만은 `intentional_slowmo`, 1.35× 초과는 `intentional_fast_forward`/`speed_ramp_effect`
>   5. **`handle_overlap`** — `false`(앵커 컷) 또는 `{enabled: true, overlap_s: 2.0–3.0, in_s, k: 1.000, match_mode: hard_cut_at_match|angle_cut_or_whip_fallback, seed_from}`; `seed_source: overlap:<prev>@f<n>` 시드와 반드시 일치
> - **누락** → `clip_pregen_declaration_missing`, **모호·자리표시자**(`tbd`/`n/a`/`none`/`any`/`없음`/`미정`/맨 boolean…) → `clip_pregen_declaration_vague`, **형식·범위 위반**(속도 1.35× 초과, `overlap_s` 2.0–3.0s 밖, `k≠1.000`, 모르는 모드, 시드와 `handle_overlap` 모순) → `clip_pregen_declaration_invalid`. 각 오류는 `field`와 필드별 전체 `fix`를 싣는다.
> - **리셋용 5컷 스타터**: `templates/reset_5shot_sequence.json` + `templates/reset_5shot_cast_manifest.json` — Flow 리셋(**2027-01-21 23:22 KST**) 직후 바로 쓸 5컷(50cr) PASS 검증본. `tests/test_reset_5shot_template.py`가 `clip_gate_check`(directing+pregen)·`identity_gate`·`check_pregen_declaration`로 다시 검증하고, 컷 하나를 망가뜨린 변이 4종이 차단되는지도 확인한다.
> - **CI**: 3스텝(checkout → Python setup → `sh scripts/run_tests.sh` 전체 스위트 자동 발견·실행) 워크플로를 `ci/test.yml`에 준비했다. Pickle GitHub App에 `workflows` 권한이 없어 `.github/workflows/test.yml` 반영은 대기 중 (`ci/README.md` 적용 방법 — GitHub 웹에서 붙여넣기 또는 권한 부여).
>
> ## #0.3 MODEL_PROFILES (모델별 능력 프로파일 — 2026-12-27)
>
> - **한 모델 기준을 전 모델에 들이대지 않는다** — `model_profiles.json`이 단일 소스이며, 모델별 한계를 선언한다. 새 모델(Sora/Runway/Kling/Flow v4…)은 JSON 엔트리 하나 추가로 끝(파이썬 수정 0).
> - **`model_fit_check(cuts, model="generic")`** (0원, 순수 표준 라이브러리, MCP 도구 54번째 · CLI `python3 model_profiles.py <plan.json> --model <name>` / `python3 clip_gate.py model-fit <plan.json> --model <name>`): `model_duration_exceeded`(error) · `model_resolution_exceeded` · `model_subject_count_exceeded`(lite **error**, fast·full·muse·generic warning) · `model_fast_action_risk`(lite **error** — 분할·감속 또는 `veo-3.1-fast`/`veo-3.1-full` 업그레이드 제안) · `model_prop_conservation_risk`(`strict_prop_count` 무앵커) · `model_prompt_overloaded` · `model_cross_clip_identity_risk` · `model_profile_unverified`(미검증 프로파일 상시 경고). 모든 이슈와 최상위에 **`fix` + `recommended_model`**. `cuts=None`/`model="list"`이면 `supported_models`(증거 상태 포함), 모르는 모델은 fail-closed `model_profile_unknown` + `supported_models`.
> - **지원 모델 5종과 증거 상태** (MCP `inputSchema`의 `model.enum`·도구 설명·`supported_models`에 동일하게 명시):
>
> | 모델 | 표시 | 증거 상태 | 핵심 한계 |
> |---|---|---|---|
> | `veo-3.1-lite` | Veo 3.1 Lite (Google Flow) | **measured/reviewed** — 2026 리뷰 + BiBi 12/23 랩 테스트 | 720p · 8s · 독립 피사체 2 · 빠른 동작 위험 high · 소품 수 보존 weak(I2V 앵커 필수) · 컷 간 동일인물 none · 프롬프트 cap 60단어 |
> | `veo-3.1-fast` | Veo 3.1 Fast (Google Flow) | **reviewed, not lab-measured** — 벤더 주장 + 리뷰 | 4K 상한 · 8s · 피사체 3 · 빠른 동작 moderate · 소품 수 보존 moderate(소품 수·끝 프레임 주의) · cap 100단어 |
> | `veo-3.1-full` | Veo 3.1 (Full / Quality) | **reviewed, not lab-measured** — 벤더 주장 + 리뷰 | 4K 상한 · 8s · 피사체 4 · 복합 요소·물리 허용(빠른 동작 경고 off) · 컷 간 앵커 리셋 권장 · cap 120단어 |
> | `muse-video` | **Muse 영상 생성 도구 (underlying model undisclosed; conservative baseline / unverified)** | **conservative baseline / unverified** (`unverified_vendor_cap`) — 밝혀진 것: 관찰된 10s 클립 1건(`slK3QsqbZG6q`)·실패모드 8종(3 + 경계 60s MV 5종·생성기 미확인) | 720p(보수적) · **10s(관찰)** · 피사체 2(보수적) · 빠른 동작 moderate_to_high · 소품 수 보존 unknown · 컷 간 고정 unknown · cap 60단어 |
> | `generic` | Generic conservative baseline (model unspecified — safe default) | **conservative baseline** — 측정 모델 아님 | 720p · 8s · 피사체 2 · 빠른 동작 moderate · 소품 수 보존 unknown · 컷 간 고정 unknown · cap 60단어 |
>
> - **`muse-video` 정직성**: 툴 표시명은 `Muse 영상 생성 도구`뿐(underlying model 미공개 — 2026-12-27 Muse 답변). `max_duration_s=10`만 pre-update Muse Video 1.0 공유 클립 `https://muse.ai/share/m/slK3QsqbZG6q`에서 직접 관찰했고, 나머지 수치는 전부 보수적 기본값이다. 같은 클립에서 사용자 관찰 실패모드 3종을 `known_failure_modes`로 기록: `subject_disappearance`(사람이 사라짐) · `friendly_fire_target_confusion`(아군사격) · `static_root_weightless_strike`(위치전환·체중싣기 없이 제자리 타격 — 마네킹 같음), `observed_on: "Muse Video 1.0 pre-update (slK3QsqbZG6q)"`. 사용자 첨부 **경계 60s MV 컷**(2026-12-27, **생성기 미확인**)에서 5종을 더 관찰해 같은 목록에 정직하게 태그했다(`observed_on: "경계 60s MV cut (2026-12-27; generator unverified)"`): `handedness_flip_within_shot`(문손잡이 오른손→왼손) · `hand_interlock_chirality_swap`(46s 맞잡은 손 좌우 구조 뒤집힘) · `eye_color_drift`(40s대 서준 눈 초록→갈색) · `lip_sync_prompt_only_miss`(텍스트 비짐 프롬프트로는 가창 한글 음절 안 맞음) · `prop_state_reversal_within_shot`(문 열림→닫힘 역전). `muse-video` 검사에는 매번 `model_profile_unverified` 경고가 붙어 검증된 pass로 오인되지 않는다.
> - **리셋 템플릿 검증**: `templates/reset_5shot_sequence.json`은 `model_fit_check(model="veo-3.1-lite")`에서 **error 0**(passed=true) — 경고 1은 r03의 162단어 프롬프트(비짐 힌트 포함 > cap 60)뿐. `tests/test_model_profiles.py`(36 tests)가 5개 프로파일·모든 위반 트리거·미지 모델 fail-closed·CLI·MCP `inputSchema` enum을 검증한다.
>
> ## #0.4 ACTION_PHYSICS (전투·체술 물리 게이트 — 2026-12-27)
>
> - **왜**: pre-update `muse-video` 클립 `slK3QsqbZG6q` 사용자 관찰 — "위치전환없이 체중싣기없이 바로 제자리에서 딱 때림 완전 마네킹같음" · "체술 목적에 맞는 체중이동이 없고, 반작용이 약함" · "가까우면 무조건 꿀밤만때림"(연속 동작 사이 빈칸 없음) · "장무기면 거리를 벌리려할테고 공간이없으면 상체만틀던 … 눕히던 돌리던" · "스텝을바꾸거나".
> - **`action_physics_check(cuts, strict=False, options?)`** (0원, 순수 표준 라이브러리, MCP 도구 55번째 · CLI `python3 action_physics.py <plan.json> [--strict]` / `python3 clip_gate.py action-physics <plan.json> [--strict]`): 컷이 `action_physics` 블록을 선언하면 옵트인 → 다섯 물리 차원을 검사(누락은 **error**). 블록이 없는 컷은 건너뛰고(기존 테스트 비파괴), 전투·격투 큐가 있는 컷에만 `action_physics_undeclared` 경고. `strict=True`는 fail-closed — 미선언 전투 컷도 프롬프트 큐로 판정해 error.
>
> | 차원 | 규칙 | 요구 |
> |---|---|---|
> | `weight_transfer` | `action_missing_weight_transfer` | 무게중심·스탠스 이동이 타격·이동 의도와 정렬(`weight_transfer` 또는 "shifts her weight / steps in / hips rotate"·"체중을 실어" 큐) |
> | `recoil_reaction` | `action_missing_recoil_reaction` | 후유·임팩트 반동·반작용(`recoil_reaction` 또는 "recoils / follow-through / snaps back / 반동" 큐) |
> | `transition_gap` | `action_missing_transition_gap` | 연속 동작 사이 예비 + 회복/리셋 간격(합계 기본 ≥ 0.2 s; `anticipation_s`+`recovery_s` 또는 텍스트). `if close -> swing` 즉시 반복 차단 |
> | `weapon_space_fit` | `action_weapon_space_mismatch` | `weapon_reach`(`unarmed`/`short`/`long`) × `available_space`(`open`/`tight`/`confined`): **long+open**은 거리 회복(retreat/lateral/keep-distance), **long+tight·confined**는 상체 evade/twist/lean/pivot 또는 short-grip/butt-strike 적응 |
> | `footwork_pivot` | `action_missing_footwork_pivot` | 스텝 전환·풋워크·피벗 선언(`footwork_pivot` 또는 step/pivot/스텝 큐) |
>
> - **부가 가드(경고)**: `action_hand_contact_needs_end_frame` — `hand_contact: true`(문손잡이·맞잡은 손) 컷에 `start_frame`+`end_frame` 둘 다 없고 `split_cut: true`도 아니면 경고("Text-only handedness lock fails when the wrist rotates…"). `action_mechanism_state_unlocked` — `mechanism_state`(hinge/slide/latch/sheath/pour/zip/button…)가 `mechanism_type` + `direction`/`monotone` 잠금 없이, 또는 반대 힘(`opposing_force`) 없는 역전(`state_sequence: open -> closed -> open`)이면 경고. 그래도 못 고치는 픽셀 문제는 아래 `#0.5 3D_VS_2D_SPLIT` · 정직한 한계.
>
> ## #0.5 3D_VS_2D_SPLIT (3D 구조 vs 2D 렌더러 원칙 — 2026-12-27)
>
> **뿌리 원인 하나**: 손 좌우 반전(`handedness_flip_within_shot`) · 문 열림→닫힘 역전(`prop_state_reversal_within_shot`) · 마네킹 타격(`static_root_weightless_strike`) · 사람이 사라짐(`subject_disappearance`)은 모두 **3D 강체·골격 물리를 2D 픽셀 확률로 근사**해서 생긴다. 프롬프트 문장을 아무리 잠가도 3D 상태를 강제하지 못한다.
>
> 1. **Tier 1 — 추가 툴링 0 (오늘 바로)**: 컷은 **1.0–2.5초**로 유지, 손·문·근접전은 **`start_frame` + `end_frame`** 스틸 2장으로 잠근다. 손목 회전·상태 전환은 2D 모델에 보간을 맡기지 말고 **점프 컷**(`split_cut`)으로 건너뛴다.
> 2. **Tier 2 — 진짜 3D 앵커 (세팅 비용 큼)**: 문 힌지·근접전 궤적·카메라 무빙을 단순 회색 3D 프리비즈/마네킹(depth·pose 패스)으로 잡고 스타일만 V2V/ControlNet으로 입힌다. **정직하게: Veo·Muse는 아직 depth/pose 가이드를 네이티브로 받지 않는다.**
> 3. **Tier 3 — 묻지 말 것(Do-not-ask)**: 문 열기 10초 연속 테이크 · 전신 근접전 · 노래 클로즈업 립싱크를 현행 2D 비디오 모델에 통째로 맡기지 않는다 — 몽타주 컷 또는 **오디오 구동 후처리 립싱크**로 해결한다.
>
> ## #0.7 TRANSITION_KEYFRAME_SPLIT (상태 전환 중간 키프레임 A→B→C + 6면 턴어라운드 용도 분리 — 2026-12-28)
>
> - **한 클립에 상태 전환 2회 이상**(닫힘→열림→닫힘, 오른손↔왼손 교대, 90°+ 회전 후 복귀 …) 또는 **5초 이상 긴 컷의 단일 상태 전환**은 `A(시작) → B(중간) → C(끝)` **별도 이미지 키프레임 3장**으로 분할 — 각 컷 **`1.5–2.5s`**. `clip_gate_check`가 `mid_transition_keyframe_split`으로 경고(전환·키프레임 필드를 선언한 카드이거나 `options={"mid_transition_split": true}`로 프롬프트 텍스트까지 스캔). 분할 선언(`keyframe_split: ["A","B","C"]` + `keyframe_durations_s` 1.5–2.5s)이 맞으면 pass.
> - **영상 끝 프레임 재추출 체이닝 금지**(`frame_chaining_drift_risk`): `A·B·C`는 이전 영상 끝 프레임을 뽑아 이어 붙이지 말고 **원본 마스터 앵커 참조의 깨끗한 이미지로 병렬 생성**(`keyframe_source: "master_anchor:anchors/lead_v5.png"`). 끝 프레임 체이닝은 얼굴·조명·선명도가 단계마다 뭉개진다(drift).
> - **실전 메모**: 5–10s 긴 컷의 단일 동작은 모델이 **슬로우모션으로 시간을 때우는** 경향 — 짧은 `1.5–2.5s` `A→B→C` 분할이 **재생 템포에도 유리**하다.
> - **6면 턴어라운드(상·하·좌·우·앞·뒤) 용도 분리** — **이미지 앵커 생성 규칙으로만** 쓰고(이미지 모델에서 정면·후면·좌·우·위·아래 시트 1장), **영상 모델 텍스트 프롬프트에 직접 나열하지 않는다**(프롬프트 과적·2D 픽셀 확률 모델 망각). `turnaround_in_video_prompt` 경고 — 카드에 `turnaround_sheet` 등을 선언했거나 `options={"turnaround_separation": true}`일 때만 스캔. 옵트인 밖(평소 호출)에서는 새 검사 3종 모두 `skipped`로 기존 결과 무변경.

영상 스킬 레포 **12개**(엔진 5 + 스킬 팩 7)를 하나의 MCP 서버(stdio)로 묶는 얇은 통합 뼈대.
Google Flow의 **앞단**(비트·샷·선언 → 프롬프트·팔레트·검수 스펙)과 **뒷단**(생성 프레임 → 픽셀 검수·`human_review`)을 도구 두 개로 잇는다.
Flow 자체는 MCP 밖에 남는다 — 이 서버는 생성기를 호출하지 않는다.

```
[상류 선언] beat/shot · declaration(choreo compile_prompt / timeline_compile) · stillframe DSL
     │  prepare_shot  ── Stillframe evaluate → stillgen compile → Canvaslint lint
     ▼
  Flow 앞단 산출물: prompt · negative · palette · dimensions · review_spec · trace/1
     │  (사람/에이전트가 Google Flow 등에서 생성 — 이 서버 밖)
     ▼
[생성 프레임 경로들] + review_spec
     │  review_output ── Framecheck (palette/dimensions/motion/video_time …)
     ▼
  passed/verdict · human_review · inverse suggestions
```

## 12개 레포

| 구분 | 레포 (pack 이름 / 디렉터리) | 이 서버에서 하는 일 |
|---|---|---|
| 엔진 | `choreo` (`choreo`) | `compile_prompt`·`timeline_compile`·`action_blocking`(실사 액션 블로킹 린트·컴파일)·동작 DSL `eval/check/export`·`video_extract` |
| 엔진 | `stillframe` (`Stillframe`) | 이미지 명세 DSL 판정·canonical palette |
| 엔진 | `stillgen` (`stillgen`) | 명세 → 생성 요청 컴파일, canvaslint 선언 export, framecheck spec export |
| 엔진 | `canvaslint` (`Canvaslint`) | 선언 lint, `trace/1` 검증, `content_hash`, `skill_packs` |
| 엔진 | `framecheck` (`Framecheck`) | 생성 후 픽셀 검수(팔레트·치수·마스크 프록시·video_time) |
| 스킬 팩 | `affectskill`(4) · `characterskill`(4) · `scenarioskill`(4) · `directingskill`(14) · `worldskill`(4) · `danceskill`(16) · `swordskill`(32) | `SKILL.md` **78개** 인덱스·조회 (`skills_index` / `skill_get` / `skill://`) |

`swordskill`은 2026-12-22 `32f45ee`에서 무기·맨몸 11종(일반격투 `unarmed`·검방술 `sword-shield`·창술 `polearm`·총검술 `bayonet`·사격술 `firearms`·복싱 `boxing`·태권도 `taekwondo`·우슈 `wushu`·주짓수 `bjj`·영춘권 `wing-chun`·절권도 `jeet-kune-do`)이 추가되어 21→32개로 늘었다.

레포 간 import는 없다(규약 재사용). 모든 모듈은 `loader.py`가
`importlib.util.spec_from_file_location`으로 **고유 모듈 이름**(`film_pipeline_vendor_<repo>_<module>`)으로 로드한다.
`choreo/engine.py`와 `Stillframe/engine.py`처럼 파일명이 겹치는 `engine.py`가 서로 덮어쓰지 않는다.
`steel_parallel`·`framecheck`·`vector_body`·`skeleton_extract`는 레포 내부에서 자연 이름으로 import하므로 로드 시 같은 모듈 객체를 `sys.modules`에 별칭 등록한다.

## 레포 위치 규칙 (`loader.py`)

레포별로 아래 순서로 디렉터리를 찾는다.

1. `$FILM_PIPELINE_REPOS_DIR/<repo>`
2. `film-pipeline-mcp/vendor/<repo>` (선택 — 서브모듈/복사본)
3. `film-pipeline-mcp/../video-skill-audit/<repo>` (현재 워크스페이스 배치)
4. `film-pipeline-mcp/../../work/video-skill-audit/<repo>`

이 저장소는 `vendor/`를 포함하지 않는다(로컬 클론 옆에서 동작). 다른 위치에 두려면
`FILM_PIPELINE_REPOS_DIR`를 12개 레포 상위 디렉터리로 지정하거나 `vendor/<repo>`로 클론하면 된다.
`file`만 `.git`이 있는 체크아웃이면 `git rev-parse HEAD`로 **커밋 핀**(40-hex)을 읽어 trace/1 `skill_packs`에 넣는다.

하위 레포는 모두 공개다: `https://github.com/ymchominzzo/<repo>` (예: `choreo`, `Stillframe`,
`Canvaslint`, `Framecheck`, `stillgen`, `affectskill`, `characterskill`, `danceskill`, `directingskill`,
`scenarioskill`, `swordskill`, `worldskill` — 대문자 3개는 GitHub 이름 그대로).

## 설치

### 다른 사용자 — 클론 한 번으로 시작

```sh
git clone https://github.com/ymchominzzo/film-pipeline-mcp.git
cd film-pipeline-mcp
sh scripts/clone_repos.sh           # 12개 공개 레포를 vendor/<repo>에 shallow clone (--depth 1)
pip install -r requirements.txt     # mcp>=2.3.0, Pillow
python3 tests/test_pipeline.py      # ALL PASS (87 tests) 확인
python3 server.py                   # MCP stdio 서버 (stdin/stdout JSON-RPC)
```

- `scripts/clone_repos.sh`는 12개 레포가 이미 `vendor/`에 있으면 건너뛰므로 다시 돌려도 안전하다.
  다른 디렉터리에 받으려면 `sh scripts/clone_repos.sh /path/to/repos` 또는
  `FILM_PIPELINE_REPOS_DIR=/path/to/repos`를 지정한다(`loader.py`가 첫 번째로 읽는 위치).
- `vendor/`는 `.gitignore`에 있어 이 저장소 커밋에는 섞이지 않는다.
- `--depth 1` 클론도 `.git`이 있으므로 `git rev-parse HEAD` 커밋 핀(trace/1 `skill_packs`)은 그대로 채워진다.
- 선택 도구: `ffmpeg`(Framecheck 영상 프레임 추출 — 없으면 `available:false`로 보고), `tesseract`(OCR — 없으면 `available:false`).

### 이 워크스페이스(로컬 클론 옆에서 바로)

```sh
cd work/film-pipeline-mcp
pip install -r requirements.txt     # mcp>=2.3.0, Pillow
python3 server.py                   # MCP stdio 서버 (stdin/stdout JSON-RPC)
```

`pipeline.py`·`loader.py`·`skills_index.py`는 `mcp` 패키지 없이도 import·실행·테스트된다
(`server.py`만 `mcp`를 쓴다). `pyproject.toml`의 콘솔 스크립트는 `film-pipeline-mcp = server:main`이다.

## MCP stdio 연결 예시

아래 경로 `/workspace/work/film-pipeline-mcp/server.py` 는 실제 절대 경로로 바꾼다.
`python3` 대신 서버를 설치한 인터프리터(예: venv)를 써도 된다.

### Claude Code

```sh
claude mcp add film-pipeline -- python3 /workspace/work/film-pipeline-mcp/server.py
```

프로젝트 루트 `.mcp.json`에 직접 쓸 경우:

```json
{
  "mcpServers": {
    "film-pipeline": {
      "command": "python3",
      "args": ["/workspace/work/film-pipeline-mcp/server.py"]
    }
  }
}
```

### Cursor

프로젝트 `.cursor/mcp.json` (또는 전역 `~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "film-pipeline": {
      "command": "python3",
      "args": ["/workspace/work/film-pipeline-mcp/server.py"],
      "env": {
        "FILM_PIPELINE_REPOS_DIR": "/workspace/work/video-skill-audit"
      }
    }
  }
}
```

### Antigravity

전역 `~/.gemini/config/mcp_config.json` (워크스페이스별 `.agents/mcp_config.json`).
구버전은 `~/.gemini/antigravity/mcp_config.json`을 읽었다. 구조는 같은 `mcpServers` 맵이다.

```json
{
  "mcpServers": {
    "film-pipeline": {
      "command": "python3",
      "args": ["/workspace/work/film-pipeline-mcp/server.py"],
      "env": {
        "FILM_PIPELINE_REPOS_DIR": "/workspace/work/video-skill-audit"
      }
    }
  }
}
```

세 클라이언트 모두 같은 stdio 서버 정의를 쓰며, `skill://...` 리소스와 구조화 JSON 도구를 그대로 소비한다.
`scripts/clone_repos.sh`로 기본 위치(`vendor/`)에 받았다면 `env`는 필요 없고, `args` 경로만
클론한 `server.py`의 절대 경로로 바꾸면 된다. `FILM_PIPELINE_REPOS_DIR`는 레포를 다른 디렉터리에 둘 때만 지정한다.

## 도구 목록 (55개)

모든 도구는 `-> dict[str, object]` 반환형 덕분에 MCP `outputSchema` + `structuredContent`(JSON 객체)로 노출된다.

### 오케스트레이션 — Flow 앞단·2단 게이트·뒷단·후편집 (16)

| 도구 | 인자 | 반환 |
|---|---|---|
| `prepare_shot` | `declaration?`, `stillframe_dsl?`, `beat?`, `shot?`, `dsl_slug?`, `trace_id?`, `timeline?`, `character_lock?`, `skeleton?`, `negative?`, `metadata?`, `skill_packs?`, `review_checks?`, `entity_time?`, `blocking?`, `start_frame?`, `character_refs?`, `beat_window?`, `require_i2v?`, `full=False` | `shot-pack/1` — **기본 컴팩트**: `flow`(prompt/negative/palette/dimensions/start_frame/character_refs/beat_window), `review_spec`, `trace`(trace_id·content_hash·**packs_hash**·skill_packs_count), `stage_passed`, `i2v_anchor`, `canvaslint`(컴팩트), `counts`, 실패만 `errors`/`warnings`(`fix`/`did_you_mean`), `human_review`. `full=True`면 `stages`·`declarations`·12핀 `skill_packs`까지 기존 풀 출력 그대로 |
| `pre_gen_check` | `prepare_shot`과 같은 입력 + `forbidden?`(금지어 목록) | ① 생성 전 코드 게이트 `gate/1`(0원, `paid_calls:0`) — `passed`·`stage_passed`·`errors`/`warnings`(`fix`/`did_you_mean`)·`counts`·trace. 통과 시 `prompt`·`negative`·`review_spec` 동봉, 실패 시 생성 호출 없이 `[레포 계산]`으로 되돌림 |
| `clip_gate_check` | `card`(클립 카드 dict 또는 카드 목록), `options?`(`overrides`/`waivers`, `checks`/`severity`, `strict`, `max_rules_per_clip`, `required_anchors`, `freeze_phrases`, `contact_event_words` …) | 생성 전 클립 카드 린트 `clip-gate/1`(0원, 순수 표준 라이브러리) — ① 종료 정지 문구(`뻗은 채`·`holding the pose` → 동작 도중 종료 힌트) ② 3초 컷 규칙 2줄 초과(`clip_single_rule_overflow`) ③ 접촉/타격 이벤트 `victim_reaction` 누락 ④ `start_frame_anchors_checked`(띠·벨트·옷자락·무기 그립은 시작 이미지에서 잠금) ⑤ `prev_clip_id` 있으면 `start_frame_ref`가 이전 컷 실제 끝 프레임인지(의도 컷은 `override_reason`으로 override 기록) ⑥ `has_dialogue: true`면 립싱크 검수 체크리스트(`post_dialogue_mouth_closed`·`eyeline_matched`·`full_speed_cut_review`) 비차단 경고. `passed = errors == 0`, 모든 규칙 override/severity로 조정 가능 ⑦ 레퍼런스 정렬(2026-12-24): `excessive_vfx_in_midfight`(중반 격투에 마법·빔·글로우 VFX 남발 경고 — VFX는 상태 전환 비트에만), `missing_aftermath_or_payoff`(비-엔딩 고임팩트 비트 후유/반동/환경 결과물 누락 경고 — `ending_hook: true` 예외), `missing_reaction_anchor`(페이즈/에스컬레이션 전환에 얼굴·눈 클로즈업 앵커 없음 — 약한 안내) ⑧ **#0 WORLD_LOCK**(2026-12-24): `entity_lock_missing`(다중 컷 카드 — `seq_index > 0` 또는 `multi_shot: true` — 에 `entity_lock`/`anchor_frame`/`prev_end_frame` 누락, 또는 액션 컷에 단독 `t2v` 모드 → 앵커 프레임 + I2V 체이닝 요구. `appearance_prop_flow` 선택 필드로 `cumulative_damage`/`intentional_transform` 선언) ⑨ **#0.5 ACTION_SPEED_NATURAL**(2026-12-25 개정): `action_speed_too_slow`(선언한 `playback_speed_x`가 `< 1.0` → 자연 배속 **1.0–1.35×**, 기본 **1.25–1.30×**; 미선언은 자연 1.0×로 통과, `intentional_slowmo: true`면 예외), `global_fast_forward_excessive`(`> 1.35×` 전역 빨리감기 경고 — `intentional_fast_forward`/`speed_ramp_effect` 면제), `speed_jump_cliff`(인접 컷 배속 차이 `> 0.25×` — `prev_playback_speed_x` 또는 `check_clip_cards` 이전 카드에서 연결, `speed_ramp_effect`/`intentional_speed_contrast` 면제) ⑩ **#0 WORLD_LOCK · VFX_PHYSICAL_BINDING**(2026-12-25): `vfx_unbound_surface`(잔류 표면 VFX — `blood`/`bloody`/`gore`/`blood-soaked`/`splatter`/`피`/`혈흔`/`피투성이`/`그을음`/`soot`/`scorch`/`얼룩`/`stain` — 에 3D 표면 결속이 없을 때 경고: `vfx_surface_binding`/`surface_anchor` 필드도 없고 호스트(skin·blade·shutter·floor·ground·sleeve) + 전파 단서(drip/seep/spread/arc/from impact/따라 번/흐르/묻어)도 없으면 **No Wallpaper(3D 표면 부착) · No Stamp(접촉점→궤적→번짐)** 위반) ⑪ **강체 인과**(2026-12-25): `prop_deform_without_contact`(프롬프트가 금속 셔터·콘크리트 벽·유리·문 같은 강체 소품을 출렁/찌그러/휘게 하면서 물리 접촉어(hit/slam/strike/impact/collide·충돌/격돌/부딪/타격/맞아)가 없을 때 경고 — 접촉 전 리플·판 전체 휘어짐 금지) ⑫ **긍정 전용 재질 제약**(2026-12-25): `negative_vfx_trigger`(`no burst`/`no shockwave`/`no energy`/`no splash`/`no anime`/`no vfx`/`no magic`·버스트 없/충격파 없/효과 없/이펙트 없 같은 부정 효과 문구 → 오히려 AI 버스트 VFX를 유발; 구조화 `rewrite_hint`로 2차 생성용 긍정문 재작성안 제시: `bare practical camera footage; faint dust, rain spray, and localized metallic dent only`) ⑬ **#0.1 CHARACTER_ID_LOCK · 지시 하드 게이트**(2026-12-25, `options={"directing_gates": true}` 또는 `check_sequence_directing_gates(cuts)`): `missing_shot_purpose`(`shot_purpose`/`camera_intent`), `repeated_front_bust_angle`(정면 bust·MCU·CU 2연속 또는 동일 (angle,framing) 3연속), `static_talking_head_loop`, `vfx_purpose_gate`(`vfx_purpose`+`vfx_source`+`vfx_target` 3필드 계약 — `unmotivated_vfx_blocked` / `vfx_token_contradicts_no_vfx`), `hangul_in_visual_prompt`(`raw_hangul_in_visual_prompt` — 시각 프롬프트 내 날 한글 금지), `character_name_label_risk`, `uniform_viseme_timing`(`syllable_timings` 필수) — 전부 **하드 error**. `card`에 `{"cuts": [...]}` 플랜 dict·JSON 경로도 받고, `options={"pregen_declaration": true}`면 Gate 5(아래 행)도 함께 돈다 |
| `pregen_declaration_check` | `cuts`(컷 목록·`{"cuts": [...]}` 플랜 dict·cut-plan JSON 경로), `options?`(`overrides`/`waivers`, `checks`/`severity`) | **Gate 5 생성 전 선언 계약 `clip-gate/1`**(0원, `mode: pregen_declaration`) — 컷마다 `shot_purpose`·`entity_lock`·`appearance_prop_flow`·`playback_speed_x`·`handle_overlap` 5필드를 명시 선언. 누락 `clip_pregen_declaration_missing` · 모호/자리표시자(tbd·n/a·none·any·없음·미정·맨 boolean) `clip_pregen_declaration_vague` · 형식/범위 위반(속도 1.0–1.35× 밖, overlap_s 2.0–3.0s 밖, k≠1.000, 시드↔handle_overlap 모순) `clip_pregen_declaration_invalid` — 전부 **하드 error**, 각 오류에 `field`와 필드별 `fix`. `field_checks`·`metrics.per_field`로 컷별 상태 보고 |
| `model_fit_check` | `cuts`(컷 목록·`{"cuts": [...]}` 플랜 dict·cut-plan JSON 경로·`None`=프로파일 목록), `model="generic"`(`veo-3.1-lite`/`veo-3.1-fast`/`veo-3.1-full`/`muse-video`/`generic` — MCP `inputSchema` `enum`), `options?`(`overrides`/`waivers`, `checks`/`severity`, `strict`) | **모델 능력 프로파일 적합성 `model-fit/1`**(0원, 순수 표준 라이브러리, 단일 소스 `model_profiles.json`) — 컷마다 `max_duration_s` 초과 `model_duration_exceeded`(error) · 해상도 상한 `model_resolution_exceeded` · 독립 피사체 `model_subject_count_exceeded`(lite **error**, fast·full·muse·generic warning) · 빠른 동작/전투/rapid-hands 큐 `model_fast_action_risk`(lite **error**, fast·muse warning, full off — 분할·감속·`veo-3.1-fast`/`veo-3.1-full` 업그레이드 제안) · `strict_prop_count` 무앵커 `model_prop_conservation_risk` · 프롬프트 단어 cap 초과 `model_prompt_overloaded` · 멀티컷 무앵커 `model_cross_clip_identity_risk` · 미검증 프로파일 상시 경고 `model_profile_unverified`(muse-video, `known_failure_modes` 8종 상세 반영) · 모르는 모델은 fail-closed `model_profile_unknown` + `supported_models`. 모든 이슈와 최상위에 `fix`·`recommended_model`. `cuts=None`(또는 `model="list"`)이면 5개 모델 `supported_models`(증거 상태 `evidence_status`·`provenance` 포함) 반환. MCP 도구 설명·`model.enum`·`supported_models`에 5개 모델과 증거 상태 명시 |
| `action_physics_check` | `cuts`(컷 목록·`{"cuts": [...]}` 플랜 dict·cut-plan JSON 경로), `strict=False`, `options?`(`overrides`/`waivers`, `severity`/`checks`, `disabled`, `min_gap_s=0.2`) | **#0.4 ACTION_PHYSICS 전투·체술 물리 게이트 `action-physics/1`**(0원, 순수 표준 라이브러리) — `action_physics` 블록을 선언한 컷(옵트인)마다 ① `weight_transfer` → `action_missing_weight_transfer` ② `recoil_reaction` → `action_missing_recoil_reaction` ③ `transition_gap`(예비+회복 합계 ≥ 0.2 s) → `action_missing_transition_gap` ④ `weapon_reach`(`unarmed`/`short`/`long`) × `available_space`(`open`/`tight`/`confined`): long+open = 거리 회복(retreat/lateral/keep-distance), long+tight·confined = 상체 twist/lean/pivot 또는 short-grip/butt-strike → `action_weapon_space_mismatch` ⑤ `footwork_pivot` → `action_missing_footwork_pivot`. 프롬프트 큐(weight shifts·recoil·winds up/resets·steps back·twists·pivot·스텝)로도 충족. 부가 경고: `action_hand_contact_needs_end_frame`(`hand_contact` + `start_frame`+`end_frame` 2장 또는 `split_cut: true` 누락) · `action_mechanism_state_unlocked`(`mechanism_type`+`direction`/`monotone` 누락, 또는 `opposing_force` 없는 역전). 블록 없는 컷은 건너뜀(전투 큐만 `action_physics_undeclared` 경고), `strict=True`는 미선언 전투 컷도 error. 잘못된 enum은 `action_physics_invalid`. 반환: `passed`·`verdict`·`strict`·`errors`·`warnings`·`issues[]`(`cut_id`/`rule`/`severity`/`detail`/`fix`)·`counts`·`checks`·`metrics.per_cut`·`fix` |
| `video_audit_check` | `video`(완성 mp4 경로), `platform="tiktok"`(`tiktok`/`reels`/`shorts`), `options?`(`overrides`/`waivers`, `checks`/`severity`, `strict`, 임계값: `max_frozen_share`, `max_longest_still_s`, `flash_cut_frames`, `fast_pace_cuts_per_s`, `loudness_target_lufs`, `loudness_tolerance_lu`, `true_peak_max_dbtp`, `require_vertical` …), `ffmpeg`, `ffprobe` | 생성 후 렌더 감사 `video-audit/1`(0원, 읽기 전용, 표준 라이브러리+`ffmpeg`/`ffprobe` CLI) — ① `frozen_share`(160×90 회색, 상위 5% 픽셀 변화 < 0.6·비블랙 0.5 s↑, 기본 5%↑ 경고) ② `still_runs`(3 s 창 92%↑ 픽셀이 ±6 이내) ③ `black_cuts`(하드컷→블랙, 직전 luma>25) ④ `letterbox`(베이크된 상·하단 바) ⑤ `cut_rate`(플래시 컷 <9프레임, 패스트 페이스 >0.6 컷/초 · 정상 밴드 0.19–0.52) ⑥ `long_still`(>5.3 s) ⑦ `loudness`(`ebur128`: −14 LUFS ±1.5, 트루피크 ≤ −1 dBTP) ⑧ `delivery`(9:16·폭≥720·플랫폼 길이). 플랫폼 광고 세이프존 px 표(1080×1920: TikTok 240/660/120/120·레일 (900,840), Reels 269/672/65/65, Shorts 288/672/48/192)와 3사 공통 세이프 영역(`safe_area_px`) 포함. ffmpeg 필터·오디오 스트림이 없으면 `skipped[]`에 사유를 적고 건너뜀. `passed = errors == 0`, 경고 기본은 비차단이며 override/severity로 조정. 비차단 진단 `diagnostics`(판정 불변): `rhythm_grid_snap_ratio`(샷 길이 0.5 s 격자 ±0.08 s 비율), `silence_vacuum_pairs`(피크 전 0.4–1.3 s·후 0.25 s 음량 딥), `palette_flip_events`(B>R 교차·2–7프레임 무채색 임팩트 플래시), `peak_highfreq_note`(최대 음량 시각 + 영교차/고역 힌트). `options={'motion_qa': True}`면 `diagnostics.motion_qa`에 `motion-qa/1`(아래 모션 QA 절)도 비차단 진단으로 싣는다(기본 꺼짐 — 같은 단일 디코드에 가지로 합류, 15초 720p 기준 +~3초) |
| `motion_qa_check` | `video`(완성 mp4), `clip_b?`(주면 접합 검사), `options?`(`include_curve`, `footplant`, `sharpness`, `use_numpy`, `sharpness_fps`, 임계값 override …), `ffmpeg`, `ffprobe` | **모션 QA — `h3-combat-impact`(MIT) 이식** (0원, 읽기 전용, 표준 라이브러리+`ffmpeg`/`ffprobe`). `clip_b` 없으면 `motion-qa/1`: 24fps 환산 모션 곡선(`motion_curve_24fps`), `end_stall`(마지막 2 s/중단 < 0.60), `opening_weak`(오프닝 0.8 s < 0.50×중단), `opening_stall`/`opening_stall_frames`/`recommended_head_trim_s`(앞 저모션 워밍업 → 머리 하드컷 초), `low_motion_span_s`(전체의 35% 아래 지속 > 0.8 s), `peak_count`(1.8× 초과 피크 수·24fps 환산, < 4는 액션 클립 권고), `overall_too_static`(24fps 환산 < 14; **연속/저컷 I2V 체인 예외** — 컷 점프 0(`cut_spike_count`/`scene_cut_count`) & `end_stall` false & `low_motion_span_s` 0 & `peak_count` ≥ 2면 `overall_too_static_suppressed` + `overall_static_note: continuous_shot_no_cut_jumps`, `overall_too_static_raw`에 원값 보존), 실제 fps·2:3 pulldown, `footplant_slide`(경계 ≥ 18.5 & 경계/중앙 ≥ 1.35·1 s 버킷 — 휴리스틱), `sharpness`(회색 Laplacian 분산 median/p10). `clip_b`를 주면 `motion-qa-seam/1`: 경계 프레임 차분 < ±8 이웃 중위수의 0.50× = dead seam, < 0.70× weak. `duplicate_head_frame`(B 첫 프레임이 A 마지막 프레임을 반복 — 경계 차분이 weak 미만이면서 B 자체 첫 전환들보다 0.85× 아래) + `recommended_drop_frames`(0 또는 1). `attribution`(MIT, Copyright (c) 2026 ayase0307) 포함 |
| `match_overlap_frame_check` | `prev_clip?` + `prev_cut_out_s?` (또는 `prev_frame?` + `prev_motion_vec?`), `next_clip`, `options?`(`search_start_s=1.8`, `search_end_s=3.5`, `tolerance_epsilon=0.18`, `step_frames`, `top_n`, `work_width=320`, `overlap_s=2.5`, `weights`, `use_numpy`, `bg_shift_scale_px` …), `ffmpeg`, `ffprobe` | **핸들 겹침 물리 프레임 매칭 `overlap-match/1`**(0원, 표준 라이브러리+`ffmpeg`/`ffprobe`, NumPy 선택) — `prev_clip`의 `prev_cut_out_s` 프레임(직전 프레임→컷 벡터 포함)을 기준으로 `next_clip` raw `[1.8, 3.5]s` 후보 프레임을 스캔해 `visual_diff`(MAE)·`edge_diff`(상대 엣지 구조차)·`bg_shift_px`(외곽 4패치 블록 매칭, 소스 px)·`motion_dir_delta_deg`/`motion_cosine`(Lucas-Kanade 블록 광류 방향 연속성) 가중 합 `composite_error` 산출 → `best_frame_idx`, `best_time_s`, `tolerance_epsilon`, `within_tolerance`, `recommended_action`(`hard_cut_at_match` / `angle_cut_or_whip_fallback`), `top_candidates`(상위 5). `composite_error ≤ ε`면 하드 컷, 초과면 30° 앵글 컷·휩 폴백 |
| `extract_overlap_seed_check` | `clip`, `cut_out_s`, `overlap_s=2.5`, `out_path?`, `ffmpeg`, `ffprobe` | **`overlap-seed/1`** — `C(n-1)`의 `cut_out_s - overlap_s` 프레임(기본 `2.5s`, `2.0–3.0s` 핸들)을 `C(n)` I2V 시작 프레임 PNG로 추출(`seed_time_s`, `seed_frame_index`, `overlap_within_rule`, `out_path`, `written`). 그 뒤 생성된 raw에 `match_overlap_frame_check` |
| `hangul_viseme_prompt_check` | `text`, `start_s=0.0`, `duration_s?`, `max_beats=8`, `include_syllables=False`, `syllable_timings?` | **한글 자모→입모양 비짐 `hangul-viseme-prompt/1`**(순수 표준 라이브러리, 0원) — 한글 음절을 (초성·중성·종성)으로 분해하고 훈민정음 오음(순음 `ㅁㅂㅃㅍ`→`LIPS_CLOSED`, 치음→`NARROW_SLIT`, 설음→`SLIGHT_OPEN_TONGUE`, 아음→`OPEN_BACK`, 후음→`NEUTRAL_PASS`)·모음 개구도/원순도(ㅏㅑㅘ `WIDE_OPEN`, ㅓㅕㅝ `MID_OPEN`, ㅗㅛ `ROUND_SMALL`, ㅜㅠ `ROUND_PUCKER`, ㅡ `FLAT_WIDE`, ㅣ `SMILE_SLIT`, 이중모음은 주 형상+짧은 전이)를 물리적 입모양 태그로 매핑. **옛한글** ㅸ(v)→`LOWER_LIP_TEETH`, ㆄ(f)→`LOWER_LIP_TEETH_PUFF`, ㅱ(w)→`ROUNDED_BILABIAL_GLIDE`, ㅿ(z)→`VOICED_TEETH_SLIT`, ㆆ(ʔ)→`GLOTTAL_HOLD`, ㆍ(aw)→`ROUND_LOW_OPEN`, ㆎ(ay)→`ROUND_LOW_OPEN`+`SMILE_SLIT` 전이(+`phoneme_tokens`로 외국어 음소 v/f/z/ʔ/ɒ/ʌ/β/ʐ/pʰ→옛한글 코드). **`prompt_hint`는 100% 영어 입모양 묘사**(자모 글자도 ASCII 라벨 `(m)`/`(b)` — 한글 글리프 0). **`syllable_timings`**(post-cut `(syllable, start_s, end_s)`)로 비정박 타이밍: 긴 모음은 실제 긴 창, 빠른 픽업은 짧은 창, 쉼 갭은 `lips softly closed/resting`, 창마다 속도+길이 태그(`rapid (130ms)`/`steady (320ms)`/`long (640ms)`/`held (950ms)`/`brief rest (200ms, lips softly closed)`). 타이밍 없이 ≥4음절이면 `timing_mode: "uniform_estimate"` 플래그. `visemes`, `bilabial_anchors`, `beats`, `prompt_hint`, `timing_mode` |
| `identity_gate_check` | `cuts?`(cut_plan 목록/경로), `manifest?`(`cast-manifest/1` dict/경로), `clip?`+`cast_id?`, `options?`(`max_chain=2`, `in_s`, `out_s`, `times`, `min_palette_similarity=0.75`, `min_style_similarity=0.65`, `max_skin_tone_shift_deg=30`, `min_internal_palette_similarity=0.78`, `min_internal_style_similarity=0.60`, `min_internal_skin_coverage_ratio=0.30`, `max_internal_skin_luma_shift=35`, `use_numpy`, `skip_anchor_metrics`), `ffmpeg`, `ffprobe` | **`identity-gate/1`**(0원, 순수 표준 라이브러리 + `ffmpeg`/`ffprobe`, NumPy 선택) — ① `check_overlap_chain_depth`: `max_chain`(2) 초과 연속 `overlap:*` 시드 → **`overlap_chain_too_deep`** ② `check_cast_id_registration`: `cast-manifest/1` 미등록/누락 → **`missing_cast_id`/`unregistered_cast_id`** ③ `compare_cut_identity`: 컷(이미지 또는 클립 `in_s`/mid/tail 샘플)을 캐스트 앵커 시그니처와 비교 — 팔레트 코사인·hue 코사인·엣지/라인밀도 스타일 비·피부톤 Δhue/luma·피부 커버리지 비(인물 수/교체 프록시)·**컷 내부 start↔tail 드리프트** → 임계 미달 시 **`identity_drift_blocked`/`style_drift_blocked`**. 반환: `passed`, `verdict`, `errors[]`(`basis`·`value`·`threshold`), `metrics`(samples·worst·median·internal_drift·thresholds), `fix`. `anchor_kind: "turnaround_sheet"` 앵커는 앵커 통계를 건너뛰고 내부 드리프트만 적용 |
| `post_gen_check` | `frames?`(경로/목록), `spec?`(= `review_spec`), `trace_id?`, `extra_checks?`, `video?`, `black_luma=16`, `black_ratio=0.98`, `min_duration_s?`, `max_duration_s?`, `require_audio=False`, `silence_db=-50`, `run_framecheck=True`, `full=False` | ② 생성 후 코드 게이트 `gate/1`(0원) — 파일 존재·디코드·해상도·블랙프레임(루마 히스토그램) + ffprobe 길이/비디오·오디오 스트림 + ffmpeg volumedetect 무음 + Framecheck 측정 프록시. `verdict` `pass|human_review|fail`, 남은 것은 `human_review.items`(눈/VLM) |
| `review_output` | `frames`(경로 또는 경로 목록), `spec?`(= `review_spec`), `trace_id?`, `extra_checks?` | `review-output/1` — `checks`, `passed`, `verdict`, `failed_checks`, `skipped`, `human_review`, `suggestions` |
| `post_edit_concat` | `clips`(`[{input, start_s, end_s, speed?, audio?}]` — `start_s`/`end_s` 대신 `beat_window` 또는 `clip_start_s`/`clip_end_s`), `output`, `speed?`, `execute=False`, `overwrite=False`, `crf=18`, `preset`, `fps?`, `include_audio=True` | `post-edit/1` — 클립별 트림·배속 후 길이, `total_duration_s`, `ffmpeg_command`/`ffmpeg_command_str`, 실행 결과(`returncode`, `output_duration_s`, `duration_matches_expected`), `warnings`, `errors` |
| `trim_beat_clips` | `post_edit_concat`의 별칭 (`clips, output, speed?, execute?, overwrite?, crf?, preset?, fps?, include_audio?`) | `post-edit/1` |

### 스킬 인덱스 (2)

| 도구 | 인자 | 반환 |
|---|---|---|
| `skills_index` | `pack?`, `query?` | `skills-index/1` — 7팩 스킬 요약(제목·한 줄 요약·헤딩·해시·경로) |
| `skill_get` | `skill_id?`(`<pack>/<skill>` 또는 `skill://…`), `pack?`, `skill?`, `include_content?` | `skill/1` — 메타 + `SKILL.md` 전문(`content`) |

### Canvaslint (3)

| 도구 | 반환 |
|---|---|
| `canvaslint_lint(text, require_i2v?, full=False)` | **기본 컴팩트** verdict/1(`errors`/`warnings`만 + `fix`/`did_you_mean`, `packs_hash`, `counts`, `i2v_anchor`) / `full=True`면 기존 풀 verdict(`lint[]`·`issues[]`·12핀 `skill_packs`) (`require_i2v=True`면 I2V 앵커 누락이 오류) |
| `canvaslint_lint_file(path, require_i2v?, full=False)` | 같은 결과(파일 입력) |
| `canvaslint_compare_ab(a, b)` | A/B 한 변수 검사 |

### Stillframe (3)

| 도구 | 반환 |
|---|---|
| `stillframe_check(dsl)` | 문법·의미 검사 `{ok, errors, warnings, unsupported}` |
| `stillframe_evaluate(dsl)` | 선언 판정 verdict/1 + `palette`·`unsupported`·`summary` |
| `stillframe_palette(dsl)` | canonical palette `[{name?, hex?, share, colorspace}]` |

### stillgen (3)

| 도구 | 반환 |
|---|---|
| `stillgen_compile(dsl, character_lock?, skeleton?, negative?, trace_id?, metadata?, skill_packs?, style_profile?, style_mode?, vector_body?, extraction?, rearrange_ops?, full=False)` | **기본 컴팩트**: `request` + `framecheck_spec` + 컴팩트 `canvaslint`/`validate` + `packs_hash`. `full=True`면 `canvaslint_text`·12핀 `skill_packs`·`metadata.skill_packs`까지 기존 그대로 |
| `stillgen_validate(dsl, character_lock?, skeleton?, trace_id?, skill_packs?, vector_body?, extraction?, full=False)` | `validate_request` verdict/1 (기본 컴팩트) |
| `stillgen_extract_style(source)` | 스타일 프로필(증거 태그 포함) |

### choreo — motion (14, 상태 있는 도구는 `session_id`로 격리)

| 도구 | 반환 |
|---|---|
| `motion_eval(dsl, session_id="default", trace_id?)` | 동작 DSL 실행+lint. 차단 오류 시 해당 세션만 롤백(`committed=false`, `rolled_back=true`) |
| `motion_check(dsl)` | 문법·의미 검사만(상태 변경 없음) |
| `motion_inspect(session_id="default")` | 그 세션의 커밋된 씬 상태 |
| `motion_tx(action, name, session_id="default")` | `snapshot|restore|list` (세션별 스냅샷) |
| `motion_export(session_id="default", lens?, style?, passes?, path?, trace_id?)` | 타임라인 JSON + 렌즈 투영 프레임(`passes="previz"`면 previz). `trace_id`가 있으면 echo |
| `motion_prompt_compile(spec)` | `compile_prompt` (프롬프트 조각 + 손실 기록 `unsupported`) |
| `motion_timeline_compile(spec)` | `timeline_compile` (3갈래 컴파일 + lint) |
| `motion_video_extract(frames, specs, fps=24.0, trace_id?)` | 역방향 추출(PPM 경로 또는 픽셀 행) |
| `motion_vector_presets(name?)` | 벡터 층 장르 프리셋(`sword_clash`, `chase`, `static_dialogue`) 목록 또는 선언 |
| `motion_vector_lint(declaration, dial?)` | 벡터 층 선언 린트(순환 gain 합>1, 시차 부호, axis_side, 앵커 반경, 이중 계산, affect 역추론) |
| `motion_vector_eval(declaration?, preset?, inputs?, frames=240, fps=24.0, dial?, include_series=False)` | 벡터 층 궤적 시뮬레이션 + 지표(추종 지연 상관, 시차 오차/부호/단조, 앵커 거리, 팔레트 합) |
| `motion_vector_compile(declaration?, preset?, scene?)` | 벡터 층 프롬프트 컴파일(기준 좌표 1개 규칙 — 이중 계산 금지) + 체크리스트 |
| `motion_action_blocking_lint(text?, declaration?, cast_names?)` | 액션 블로킹 린트(2026-12-19): 산문 스캔(`lint_action_text` — 임의 교차·2D 평면·근접 거리·과장 트리거·물리 인과 3박자·사격 off-hand) + 구조 선언(`validate_blocking` — 레인/facing·3/4 사선·movements·contact 0.5~1.0m·진영 ally/enemy 타깃팅·실루엣 대비·3박자) |
| `motion_action_blocking_compile(declaration)` | 블로킹 선언 → 영어 프롬프트 조각 + 손실 기록(3/4 사선 스테이징, cast 잠금, 진영 대비, brief crisp muzzle pop / black liquid splash) |

choreo 원래 MCP 서버의 전역 단일 씬과 JSON 문자열 반환 대신, 세션을 `session_id`별로 격리하고 dict를 그대로 반환한다.

### Framecheck (13)

| 도구 | 반환 |
|---|---|
| `framecheck_palette(image, declared?, tolerance?, bits?, top_n?, trace_id?)` | `declared` 있으면 팔레트 검사, 없으면 측정만(`measured_only`) |
| `framecheck_dimensions(image, width?, height?, aspect?, aspect_tolerance?, trace_id?)` | 치수·종횡비 측정/판정 |
| `framecheck_label(source, result, bbox, threshold?, channel_tolerance?, trace_id?)` | 보호 영역 픽셀 동일성 |
| `framecheck_text(expected, observed, trace_id?)` | 텍스트 대조(OCR 문자열) |
| `framecheck_ocr(image, expected?, lang?, trace_id?)` | 외부 tesseract OCR(미설치면 `available:false`) |
| `framecheck_drift(source, result, threshold?, trace_id?)` | 평균 색 드리프트 |
| `framecheck_contact(image, colour_a, colour_b, …, trace_id?)` | 색 마스크 접촉 프록시(마스크 없으면 `human_review`) |
| `framecheck_penetration(image, attack_colour, torso_bbox, …, trace_id?)` | 관통 프록시 |
| `framecheck_formation(image, slots, occupant_colour? / background_colour?, …, trace_id?)` | 대형 슬롯 점유 프록시 |
| `framecheck_motion(image, spec, trace_id?)` | contact/penetration/formation 묶음 실행 |
| `framecheck_video_time(frames, fps?, track_colour?, …, trace_id?)` | 시간축 프록시(깜빡임·드리프트·궤적·접촉·관통) |
| `framecheck_vector_layers(frames, subject_colour?, camera_colour?, background_layers?, declared_palette?, camera_direction?, max_lag_frames?, tolerance?, palette_bits?, palette_tolerance?, drift_threshold?, trace_id?)` | 벡터 층 프록시: 카메라 추종 지연 상관, 시차 부호·깊이 단조, 팔레트 비중, 스타일 표류 프록시. 측정 가능/선언 전용 변수 구분 목록 포함 |
| `framecheck_entity_time(frames, freeze?, speed_contrast?, fps=24.0, trace_id?)` | `entity_time` 프록시: `freeze`(비주인공 영역 차분 `freeze_diff`·카메라 시프트 보정, 채도 분리 `color_isolation`, 동결 물건 이동, 해제 첫 프레임 연속성) / `speed_contrast`(가속 구간 주인공 영역 모션 에너지 vs 일반 개체 영역). 마스크 없으면 `human_review` |

모든 Framecheck 도구는 `trace_id`를 결과에 그대로 echo한다(`trace_schema:"trace/1"`).
임계값 기본값은 인자로 덮어쓸 수 있고, 생략하면 레포의 기본값(가정값)을 그대로 쓴다.

### 진단 (1)

| 도구 | 반환 |
|---|---|
| `repo_status()` | 12개 레포 경로·발견 여부·커밋 핀·로드된 모듈 (`film-pipeline-repos/1`) |

### 리소스

| URI | 내용 |
|---|---|
| `skill://index` | `skills_index()` JSON |
| `skill://{pack}/{skill}` | 해당 `SKILL.md` 원문 markdown (예: `skill://affectskill/facial-facs`) |
| `film-pipeline://repos` | 레포 경로·커밋 핀 JSON |

## 2단 검증 게이트와 컴팩트 출력 (2026-12-22)

```
[레포 계산] 선언·스키마·하드 제약·금지어 (0원)
   └─ ① pre_gen_check  (코드 게이트, 0원·paid_calls:0)  ─ 실패 → errors[](reason·fix·did_you_mean·line)를 [레포 계산]으로
         └─ 생성 (Flow 등 유료·최소 호출 — 이 서버 밖)
               └─ ② post_gen_check (코드 게이트, 0원)  ─ 파일·해상도·블랙프레임 → ffprobe 길이·오디오·무음 → Framecheck 프록시
                     └─ 통과분만 눈/VLM (human_review.items)
```

- **컴팩트 기본**: `prepare_shot`·`canvaslint_lint(_file)`·`stillgen_compile`·`stillgen_validate`는 기본이 컴팩트 출력이다.
  평범한/빈 값은 빼고(`counts`로 개수), `lint[]`·`issues[]` 중복을 없애고, 12핀 `skill_packs`를 `packs_hash`(12 hex)로 줄이고,
  남은 오류·경고에 `fix` 힌트와 `did_you_mean`(편집거리 제안)을 붙인다. **`full=True`면 기존 풀 출력과 문자 단위로 동일**하다.
- **fix / did-you-mean**: 규칙 이름 표(`verify.FIXES`, 100여 룰) + 접미 패턴(`_missing`/`_format`/`_unknown`…), 그리고 엔진 detail의
  `unknown … 'x' (known: …)`에서 유효값 목록을 읽어 최근접 값을 제안한다. 프리셋 이름·`dial`·`motion_tx` action·
  `review_output` 미지 검사 키에도 같은 제안이 붙는다.
- **에디터 밖 도구 출력은 그대로**: `review_output`·`stillframe_evaluate`·`motion_*`·`framecheck_*`는 바꾸지 않았다(하위 호환).
- 실패 시 흐름: `pre_gen_check`의 `passed=false` → `errors[]`(각각 `stage`·`rule`·`detail`·`fix`·`did_you_mean`, Canvaslint는 `line`)만 고쳐
  다시 `pre_gen_check`. 생성기 호출 전에 막힌다. `post_gen_check`의 `passed=false` → `errors[]`대로 FAIL 컷만 재생성.

## `prepare_shot` — Flow 앞단 사용법

비트·샷 slug, stillframe DSL(이미지 명세), choreo 선언을 넣으면
`choreo compile_prompt/timeline_compile` + `Stillframe` + `stillgen` + `Canvaslint`(trace/1·content_hash·skill_packs)를 한 번에 돌려
**Flow에 넣을 프롬프트·팔레트**와 **뒷단에 넘길 `review_spec`**을 돌려준다.

```python
import pipeline as P

pack = P.prepare_shot(
    stillframe_dsl=open("../video-skill-audit/stillgen/examples/example.sf").read(),
    declaration={                       # choreo prompt_compile 입력
        "subject": "the crowned knight on the bridge",
        "character_weights": {"confidence": 0.8, "aggression": 0.6},
        "facs": {"AU4": "C", "AU12": "B"},
        "timing": {"cadence": "3s", "anticipation_ms": 160},
        "negative": ["watermark", "text"],
    },
    timeline={                          # choreo timeline-spec (선택)
        "stage": "execute",
        "segments": [{"t_start": 0, "t_end": 4, "subject": "검사", "scene": "골목",
                      "motion": "칼을 들어 올림", "spatial": "화면 왼쪽",
                      "camera": {"lens_mm": 35, "move": "고정"},
                      "transition": "hard_cut", "subtitle": "온다"}],
    },
    beat="duel", shot="wide-1", dsl_slug="knight-v1",   # → trace_id
    character_lock={
        "character_id": "knight-1",
        "invariants": ["gold crown", "red glowing sword only"],
        "references": [{"role": "identity", "ref": "sheet-knight.png", "priority": 1}],
        "forbidden_changes": ["extra fingers"],
    },
    skeleton={"joints": {"shoulder": [0.3, 0.7], "wrist": [0.5, 0.6]},
              "edges": [["shoulder", "wrist"]], "contacts": ["wrist"]},
    negative=["blurry"],
    metadata={"model": "example-model", "seed": 42, "sampler": "euler_a",
              "steps": 30, "guidance": 7.5, "condition_conflict": "none"},
    # 선택: 생성 후 추가로 잴 Framecheck 검사
    review_checks={"contact": {"colour_a": "#FF0000", "colour_b": "#0000FF"}},
)
```

반환(`shot-pack/1`)에서 자주 쓰는 키:

| 키 | 내용 |
|---|---|
| `flow.prompt` | Flow에 넣을 프롬프트 문자열 (stillgen 조각 → choreo 조각 순, 중복 제거) |
| `flow.prompt_fragments` | 조각 목록 (`full=True`만) |
| `flow.negative` | negative 목록 (stillgen negative + lock `forbidden_changes` + declaration negative) |
| `flow.palette` | canonical palette `[{name, hex, share, colorspace}]` (Stillframe 기준) |
| `flow.dimensions` | `{width, height}` (stillgen framecheck spec) |
| `review_spec` | `to_framecheck_spec` 결과 + `checks` — **그대로 `review_output`에 넘긴다** |
| `canvaslint` | 컴팩트 verdict/1 + `trace_id`·`content_hash`·`packs_hash` (`full=True`면 12핀 `skill_packs`) |
| `declarations.canvaslint_text` | Canvaslint가 검사한 라벨 선언 원문(재현 기록, `full=True`만) |
| `trace` | `{trace_id, content_hash, packs_hash, skill_packs_count, skill_packs_missing}` (`full=True`면 12핀 `skill_packs` 맵) |
| `passed` / `stage_passed` | 단계별 통과 여부(선언 완전성 기준) |
| `human_review` | 사람이 볼 항목(비차단 경고) + 항상 사람 판단인 경계 문구 |
| `stages` | stillframe / stillgen / choreo / timeline 원본 출력 (`full=True`만) |
| `counts` / `errors` / `warnings` | 실패·경고만 싣고 개수 요약. 각 항목에 `stage`·`rule`·`line`(있으면)·`fix`·`did_you_mean` |

- `trace_id`는 `trace_id=...`로 직접 주거나 `beat`·`shot`·`dsl_slug`로 조립한다(`beat:duel>shot:wide-1>dsl:knight-v1`).
  셋 다 없으면 만들지 않고 Canvaslint가 `trace_id_missing` **warning**으로 알린다(통과는 막지 않음).
- `metadata`에 빠진 값은 지어내지 않는다 — 선언에서 빠지고 Canvaslint가 누락으로 보고한다.
- `skill_packs`는 기본으로 12개 레포의 로컬 git HEAD 핀을 채운다(override 가능, `{}`면 생략).
- `stillframe_dsl` 없이 `declaration`/`timeline`만으로도 동작하며, 그때는 stillframe/stillgen/canvaslint 단계가 `null`이다.
- `vector_layers`(2026-12-19 추가): 벡터 층 선언 dict, `{declaration, scene}` 또는 프리셋 이름
  (`sword_clash`|`chase`|`static_dialogue`). `choreo.vector_layers.compile_vector_prompt`가
  프롬프트 조각·체크리스트를 만들고 `flow.prompt` 뒤에 붙인다. `scene`은
  `{subject_motion, camera_motion}` 문장. 기준 좌표 1개 규칙으로 피사체 절대 운동과 카메라
  절대 운동을 동시에 쓰지 않는다(카메라 추종 간선이 있으면 피사체가 기준, 카메라는 상대 추종).
  선언에 `proxies` 블록(`{subject_colour, background_layers, camera_direction, …}`)이 있으면
  `review_spec.checks.vector_layers`로 심어 `review_output`이 프레임 시퀀스에서 프록시를 잰다.
  결과는 `stages.vector_layers`(vector-compile/1)와 `stage_passed.vector_layers`.
- `entity_time`(2026-12-19 추가): `entity_time` 블록 `{"segments": [{t_start, t_end,
  entity_time: [{entity, rate, color, release_on_contact?}], evidence?, state_diff?}],
  "proxies": {"freeze": {...}, "speed_contrast": {...}}}`. `segments`는 같은 시간대의
  `timeline.segments`에 병합되어(시간 일치, 없으면 같은 인덱스) choreo `timeline_compile`이
  `entity_time` 린트·동결/가속 프롬프트 조각·rate 양자화 손실을 만들고, `timeline`이 없으면
  `entity_time.segments`가 타임라인이 된다(기본 stage `explore`). `proxies`는
  `review_spec.checks.entity_time`으로 심어져 `review_output`이 `framecheck_entity_time`을
  돌린다(stillframe DSL 없이도 review_spec 생성).
- `start_frame` / `character_refs` / `beat_window` / `require_i2v`(2026-12-20 추가): 하네스 원칙
  1+3. `start_frame`은 `stillgen` 시작 프레임(경로/URL 문자열 또는 `{ref, prompt}` 객체),
  `character_refs`는 캐릭터 시트·아이덴티티 레퍼런스 목록, `beat_window`는 후편집 트림 구간
  `[start_s, end_s]`(또는 `{start_s, end_s}`; 1.5~3.5초 권장, 1.0~4.0초 밖은 경고, 0.5~8.0초 밖은
  `ValueError`). 이 중 하나라도 주거나 `require_i2v=True`면 결과에 `i2v_anchor`
  (`mode`, `start_frame`, `character_refs`, `beat_window`, `complete`, `warnings`, `errors`,
  `passed`)와 `stage_passed.i2v_anchor`가 실리고, `flow.start_frame`/`flow.character_refs`/
  `flow.beat_window`에 그대로 노출된다. 앵커 누락은 기본 **경고**, `require_i2v=True`면 **오류**다.
  `beat_window`를 생략하면 choreo `timeline_compile.recommended_beat_windows[0]`의
  `clip_start_s`/`clip_end_s`를 자동 채택한다(`source: timeline_recommended`).

## 후편집 비트 트림 (`post_edit_concat`, 2026-12-20)

하네스 원칙 1(8초 통짜를 잇지 않고 1.5~3.5초 유효 비트만 트림)의 실행 도구다.
`clips`의 각 항목 `[start_s, end_s]`로 `trim/atrim` → 선택 배속 `setpts=(PTS-STARTPTS)/speed`·
`atempo`(0.25~4.0×, 2.0/0.5 체인) → `concat` 필터를 만들어 `ffmpeg_command`로 돌려준다.
`execute=False`(기본)는 커맨드만, `execute=True`는 실제로 돌리고 ffprobe로 출력 길이를 재
`output_duration_s`·`duration_matches_expected`(±0.25초)를 돌려준다. 오디오는 ffprobe로 감지해
없는 클립은 `anullsrc` 무음으로 채우고, 아무 클립에도 오디오가 없으면 비디오 전용으로 연결한다.
`prepare_shot` 결과의 `stages.timeline.recommended_beat_windows[].clip_start_s/clip_end_s`를
그대로 넘기면 choreo 유효 비트가 편집으로 바로 이어진다.

## 벡터 층 연결 (2026-12-19)

설계 `vector-layer-design-20261219.md`의 4개 레포 연결:

- **choreo** — `motion_vector_presets/lint/eval/compile` (위 표). `vector_layers.py` 엔진:
  변환 5종(`linear`, `saturating`, `impulse_decay`, `spring`, `hold_step`), 불변조건 투영
  (style 앵커 반경·팔레트 합=1, camera axis_side 고정, background 시차 = −k·camera.velocity),
  다이얼 `realistic`/`cinematic`/`cartoon`, 장르 프리셋 3종.
- **Canvaslint** — `vector_*` JSON 줄 린트: 순환 + sum|gain|>1 차단, 시차 부호, axis_side 충돌,
  anchor_radius 상한, 이중 계산, affect 역추론 등.
- **Framecheck** — `framecheck_vector_layers`: 카메라 추종 지연 상관, 시차 방향 부호·깊이 단조,
  팔레트 비중, 스타일 표류 프록시, 측정 가능 vs 선언 전용 변수 분리.
- **film-pipeline** — `prepare_shot(vector_layers=...)` 컴파일 임베드, `review_output`의
  `vector_layers` 체크, 신규 도구 5개.

## 모션 QA (`motion_qa_check`, 2026-12-25) — h3-combat-impact 이식 (MIT)

`ayase0307/h3-combat-impact`(MIT License, Copyright (c) 2026 ayase0307)의
`scripts/measure_motion.py` · `scripts/seam_check.py` · `scripts/measure_sharpness.py`를
이 저장소 규약(표준 라이브러리 + `ffmpeg`/`ffprobe` CLI, NumPy/OpenCV 불필요)으로 이식한 모듈 `motion_qa.py`다.
NumPy가 있으면 Laplacian 분산의 빠른 경로로, 없으면 순수 파이썬 4-이웃 Laplacian으로 폴백한다.

- **`motion_qa_check(video)` → `motion-qa/1`**:
  - `tblend=difference` + `signalstats` YAVG 프레임 차분 곡선(원본 해상도). 24fps 환산 곡선 `motion_curve_24fps` `{t_s[], motion[]}`.
  - `end_stall`: 마지막 2 s / 중단(0.8 s ~ dur−2 s) < **0.60**. `end_ratio` 동봉.
  - `opening_weak`: 오프닝 0.8 s / 중단 < **0.50**. `opening_ratio` 동봉.
  - `opening_stall` / `opening_stall_frames` / `recommended_head_trim_s`: 앞쪽 저모션 워밍업 프레임(프레임 간 모션 < 클립 중앙값 모션의 35%, 최대 1.5 s) → 머리에서 **하드컷**할 초(秒) (`recommended_head_trim_s`, 2프레임 이상일 때 flag). 배속으로 덮지 말고 잘라낸다.
  - `low_motion_span_s`: 전체 평균의 35% 아래 구간 중 최장 > **0.8 s** → `low_motion_dead_zone`.
  - `peak_count`: 전체 평균의 1.8× 초과 프레임 수(24fps 환산). < **4**면 `few_motion_peaks`(액션 클립 권고).
  - `overall_too_static`: 24fps 환산 전체 평균 < **14**. 단, 컷 점프 없는 연속 샷(`cut_spike_count == 0` / `scene_cut_count == 0`, `end_stall` false, `low_motion_span_s == 0`, `peak_count >= 2`)이면 `overall_too_static_suppressed` + `overall_static_note: continuous_shot_no_cut_jumps`로 억제(컷 스파이크·스톨·정지 구간이 있으면 그대로 경고).
  - `fps`·`pulldown`: 패킷 pts 실측 fps + 2:3 pulldown(프레임 간격 교대) 검출.
  - `footplant_slide` (**휴리스틱**): 좌 18%+우 18% 경계 대역 평균 차분 ≥ **18.5** 이고 중앙 코어(가운데 36%폭×중앙 52%높이) 대비 **1.35×** 이상인 1초 버킷(연속 버킷은 `spans`로 병합) — 카메라 팬·배경 흐름도 걸릴 수 있어 프레임 확인 전제.
  - `sharpness`: 2 fps 회색 프레임 Laplacian 분산 `median`·`p10`(업스트림 인덱스 `sorted[len//10]`). NumPy 경로는 원본 해상도(cv2 값과 일치), stdlib 폴백은 폭 320으로 축소(`downscaled: true`).
  - 결과의 `flags`·`advisories`는 모두 **권고(차단 아님)** 이며 `attribution`에 MIT 저작권 표기를 싣는다.
- **`motion_qa_check(video, clip_b)` → `motion-qa-seam/1`**: 두 클립을 `concat`해 접합 경계 프레임 차분을 ±8 이웃 중위수와 비교.
  < 0.50 = `dead_seam`(`verdict: "dead"`, `passed: false`), < 0.70 = `weak_seam`, 그 외 `pass`. (해상도·`pix_fmt`·fps가 다르면 `concat_incompatible`로 보고.)
  - `duplicate_head_frame` / `recommended_drop_frames`: B 첫 프레임이 A 마지막 프레임을 반복하면(경계 차분 < weak 이웃 중위수 비 && B 안쪽 첫 전환 중위수의 0.85× 아래) `true` → B 머리 1프레임 제거 권장(`recommended_drop_frames: 1`).
- **`video_audit_check` 연동**: `options={'motion_qa': True}`면 `diagnostics.motion_qa`에 같은 보고를 넣는다(판정 불변, 기본 꺼짐). `motion_qa_footplant`/`motion_qa_sharpness`/`motion_qa_curve`로 하위 패스 토글.
- **실영상 기준선(2026-12-25)**: `alley-zombie-8arts-blade-v2-15s.mp4`(1.0×, 15 s/24 fps) → `end_stall` true(`end_ratio` 0.34), `low_motion_span_s` 1.50 s, `peak_count` 10, `overall_too_static` true, sharpness 322.6/81.8. `alley-zombie-v2-2x-speed-test.mp4`(2.0×, 7.5 s/30 fps) → `end_ratio` 0.91·`end_stall` false, `low_motion_span_s` 0.07 s, `peak_count` 8, flags 없음, sharpness 342.0/129.6. 두 영상 모두 `footplant_slide` 미검출.

### 단일 디코드 패스 · 꺼진 체크 실스킵 (2026-12-25, H-3 — `ffmpeg_shared.py`)

- `video_audit_check`의 모든 비디오 측정은 **ffmpeg 1회 디코드**(`split` 필터 그래프)를 공유한다: `frozen_share`·`still_runs`·`letterbox`·`cut_rate`/`long_still`·`blackdetect`가 한 프로세스의 가지로 돌고, `options={'motion_qa': True}`면 모션 곡선·footplant 크롭 3개·sharpness 프레임도 **같은 그래프에 합류**한다. 오디오는 PCM(진단)과 `ebur128` 음량이 오디오 전용 1회 디코드를 공유한다. ffprobe는 `shared_probe` 1회 호출(포맷+스트림+비디오 패킷 pts)을 파일 상태별로 캐시해 두 모듈이 나눠 쓴다.
- **꺼진 체크는 그 가지 자체를 넣지 않는다**: `checks: {name: "off"}` → 해당 패스·측정값·의존 진단을 생략하고 `checks[name] = "off"`. 전부 끄면 ffmpeg 호출 0회(ffprobe 1회). `motion_qa_footplant=False`·`motion_qa_sharpness=False`(또는 `motion_qa_check`의 `footplant`/`sharpness`)도 크롭·sharpness 가지를 넣지 않는다.
- 출력 스키마·키·수치는 기존과 동일하다(실영상 3편 전수 비교 일치). 결합 패스가 실패하면(필터 누락 등) 각 측정이 기존 개별 패스로 폴백해 **같은 `skipped[]` 사유**를 보고한다.
- 실측(`alley-zombie-8arts-blade-v2-15s.mp4`, 15 s 1280×720 24 fps): `video_audit` 6.55→3.32 s(ffmpeg 7→2), `motion_qa` 7.43→3.90 s(ffmpeg 5→1), 결합 13.61→6.33 s(ffmpeg 12→2, 비디오 풀디코드 12→1), 전 체크 off 6.41→0.04 s(ffmpeg 7→0).

## 핸들 겹침 프레임 매칭 (`match_overlap_frame_check` · `extract_overlap_seed_check`, 2026-12-25)

연속 I2V 체인에서 `C(n)`을 `C(n-1)` 마지막 프레임으로 시작해 앞 `2.5s`를 블라인드 컷하면 `C(n-1) 끝` vs `C(n) +2.5s`의 2.5초 시공간 점프가 생긴다. 대신 **핸들 겹침(handle-overlap)** 으로 물리 오차 범위 안의 착지 프레임을 찾는다 (0원, `overlap_match.py`, 표준 라이브러리 + `ffmpeg`/`ffprobe` CLI, NumPy는 선택 빠른 경로).

1. **시드**: `extract_overlap_seed_check(clip, cut_out_s, overlap_s=2.5)` → `C(n-1)`의 `cut_out_s - overlap_s` 프레임(`2.0–3.0s` 핸들)을 PNG로 추출 → `C(n)` I2V 시작 프레임으로 사용(`extract_overlap_seed()` 동일).
2. **후보 스캔**: `match_overlap_frame_check(prev_clip, next_clip, prev_cut_out_s)` → `next_clip` raw `[search_start_s=1.8, search_end_s=3.5]s` 프레임을 1프레임(또는 `step_frames`) 간격으로 채점.
   - `visual_diff`: 320폭 회색 프레임 정규화 MAE(0..1)
   - `edge_diff`: 상대 엣지 구조차 `mean|Δedge| / max(mean edge, 1)` (0..1, 실루엣·포지션 정렬)
   - `bg_shift_px`: 외곽 4패치 블록 매칭 배경 이동(소스 해상도 px, `bg_shift_scale_px`=폭 3%에서 penalty 1)
   - `motion_dir_delta_deg` / `motion_cosine`: 직전 프레임→컷 벡터 vs 후보 `k→k+1` 벡터(블록 Lucas-Kanade, 역방향 = penalty 1)
   - `composite_error = 0.40·visual + 0.25·edge + 0.15·bg + 0.20·motion`(모션 불가 시 나머지로 재정규화)
3. **판정**: `composite_error ≤ tolerance_epsilon`(기본 `0.18`) → `within_tolerance: true`, `recommended_action: "hard_cut_at_match"`; 초과 → `"angle_cut_or_whip_fallback"`(30° 앵글 컷·4–6프레임 휩 블러). `top_candidates` 상위 5개로 사람이 확인.
4. **실측 기준선(2026-12-25, 구 파일럿)**: `c01_raw.mp4` f160(`prev_cut_out_s=6.6667`) ↔ `c02_raw.mp4` — 구 C02는 C01 마지막 프레임 시드(≠ `-2.5s`)이므로 `best_frame_idx 44 (1.833s)`, `composite_error 0.4315`, `visual_diff 0.1168`, `edge_diff 0.8402`, `bg_shift_px 34.93`, `motion_dir_delta_deg 51.9°` → `within_tolerance false` / `angle_cut_or_whip_fallback`. 새 `-2.5s` 시드 체인의 기준선은 이 값보다 크게 낮아야 한다.

## 한글 자모 → 입모양 비짐 (`hangul_viseme_prompt_check`, 2026-12-25)

`hangul_visemes.py`(순수 표준 라이브러리)가 한글 음절(`U+AC00..U+D7A3`)을 `(초성, 중성, 종성)`으로 분해하고 훈민정음 오음·개구도/원순도를 물리적 입모양 태그로 매핑한다.

- **자음(초성·종성)**: 순음 `ㅁ ㅂ ㅃ ㅍ` → `LIPS_CLOSED`(입술 완전 폐쇄·개방 — 모든 발생을 `bilabial_anchors`에 강조), 치음 `ㅅ ㅆ ㅈ ㅉ ㅊ` → `NARROW_SLIT`, 설음 `ㄴ ㄷ ㄸ ㅌ ㄹ` → `SLIGHT_OPEN_TONGUE`, 아음 `ㄱ ㄲ ㅋ` → `OPEN_BACK`, 후음 `ㅇ ㅎ` → `NEUTRAL_PASS`(모음 형상 따름). 종성 겹받침(`ㄳ ㄵ ㄶ ㄺ ㄻ ㄼ ㄽ ㄾ ㄿ ㅀ ㅄ`)은 대표음으로 단순화(`ㄻ→ㅁ`, `ㄿ→ㅂ`, `ㅄ→ㅂ`).
- **모음**: `ㅏ ㅑ ㅘ` → `WIDE_OPEN`, `ㅓ ㅕ ㅝ` → `MID_OPEN`, `ㅗ ㅛ` → `ROUND_SMALL`, `ㅜ ㅠ` → `ROUND_PUCKER`, `ㅡ` → `FLAT_WIDE`, `ㅣ` → `SMILE_SLIT`. 이중모음 `ㅐ ㅒ ㅔ ㅖ ㅚ ㅟ ㅙ ㅞ ㅢ`는 주 형상 + 짧은 전이 태그(`brief: true`).
- **API**: `decompose_hangul(text)`, `syllables_to_visemes(text)`(연속 동일 비짐 병합 + `bilabial_anchors`), `build_viseme_prompt_hint(text, start_s=0.0, duration_s=None, max_beats=8, syllable_timings=None)`(간결한 영어 긍정문 프롬프트 한 줄), `viseme_prompt_report(...)`(`hangul-viseme-prompt/1` 구조 JSON, `timing_mode` 포함), `classify_pace(ms, kind)`(`rapid`/`steady`/`long`/`held`/`brief rest`/`rest`), `phoneme_tokens(text)`(v/f/z/ʔ/ɒ/ʌ/β/ʐ/pʰ → 옛한글 비짐). CLI: `python3 hangul_visemes.py "멍든 모서리로 웃어 보네" --duration 3.81 --prompt-only` / `--timings '[["그",0.0,0.09],["래",0.09,0.17],["도",0.25,1.25]]'`.
- 프롬프트 예(실측 Chorus 1): `Lip-sync mouth shapes — 0.00–1.15s: lips press closed (m) then mid-open then lips ajar then lips press closed (m); … Close the lips fully on every bilabial m/b and release into the vowel. Keep the lips moving on every syllable from the first frame.` — **자모 글자도 ASCII 라벨 `(m)`/`(b)`로 출력** (한글 글리프 0 → `raw_hangul_in_visual_prompt` 통과).
- **비정박(강박) 타이밍 예**: `syllable_timings=[("그",0.0,0.09),("래",0.09,0.17),("도",0.25,1.25)]` → `0.00–0.09s: … — rapid (90ms); 0.09–0.17s: … — rapid (80ms); 0.17–0.25s: brief rest (80ms, lips softly closed); 0.25–1.25s: … — held (1000ms). Follow these exact syllable windows; rest gaps stay softly closed.` 타이밍 없이 ≥4음절이면 `timing_mode: "uniform_estimate"` + `timing_note`(clip_gate `uniform_viseme_timing` 하드 오류).

## #0.1 CHARACTER_ID_LOCK — `identity_gate_check` (2026-12-25)

캐스트 정본 매니페스트 `cast-manifest/1` + 앵커 시그니처로 신원을 하드 차단한다(0원, `identity_gate.py`, 표준 라이브러리 + `ffmpeg`/`ffprobe` CLI, NumPy 선택 빠른 경로).

- **`check_overlap_chain_depth(cuts, max_chain=2)`** — `overlap:*` 시드가 `max_chain`(2) 초과 연속이면 **`overlap_chain_too_deep`** 하드 error. `still:`/`anchor:`/`cast_id` 시드가 체인을 리셋. 결과 `metrics.chains`에 앵커→연속 구간을 그대로 던진다.
- **`check_cast_id_registration(cuts, manifest)`** — 캐릭터가 있는 컷은 `cast_id`/`cast_ids`/`characters`로 등록된 `cast_id`를 선언해야 한다 → **`missing_cast_id`/`unregistered_cast_id`**.
- **`compare_cut_identity(cut_image_or_clip, cast_id, manifest, options?)`** — 컷(이미지, 또는 클립을 `in_s`/mid/tail 샘플)을 앵커 시그니처(4×4×4 RGB 팔레트·hue 히스토그램·엣지/라인 밀도·피부톤·피부 커버리지)와 비교 + **컷 내부 start↔tail 드리프트** → 미달 시 **`identity_drift_blocked` / `style_drift_blocked`**. 기본 임계: 팔레트 0.75, 스타일(median) 0.65, 피부톤 Δhue 30°, 커버리지 0.20, 내부 팔레트 0.78 / 스타일 0.60 / 피부 luma 35 / 피부 hue 30°, 내부 커버리지 0.30 — 전부 `options`로 조정. `limit`: 픽셀 프록시로 못 잡는 세밀한 얼굴 동일성은 **얼굴 임베딩 모델**이 더 강하다(정직 표기). `anchor_kind: "turnaround_sheet"` 앵커는 앵커 통계를 건너뛰고 내부 드리프트만 본다.
- **CLI**:
  ```sh
  python3 identity_gate.py sign    --image anchors_v5/lead_v5.png
  python3 identity_gate.py chain   --cuts full_v5/cut_plan.json
  python3 identity_gate.py manifest --manifest cast_manifest.json --cuts full_v5/cut_plan.json
  python3 identity_gate.py compare --clip clips/c01_raw.mp4 --cast-id cast_1 --manifest cast_manifest.json --in-s 2.5 --out-s 5.0
  python3 clip_gate.py sequence full_v5/cut_plan.json     # Gates 2/3/4 시퀀스 하드 게이트
  ```
- **실데이터 증거(2026-12-25, full_v5 읽기 전용)**: `work/gyeonggye_mv/hard_gate_proof_v5/HARD_GATE_PROOF_v5.md` — chain 10컷(c36–c42 9연속 포함), cast_id 42/42 누락, c24 모프 하드 차단, c35 팔레트 0.708 FAIL, c01/c04/c17/c34 PASS(실측 점수 표), VFX 31컷·한글 10컷·이름 라벨 18컷·shot_purpose 42컷.

## #0.4 ACTION_PHYSICS — `action_physics_check` (2026-12-27)

`action_physics.py`(순수 표준 라이브러리, 0원)가 전투·체술 컷의 다섯 물리 차원을 선언/프롬프트 큐로 검사한다.

- **옵트인**: 컷에 `action_physics` 블록을 선언하면 검사 대상(error). 블록이 없으면 건너뛰고, 전투·격투 큐(주먹·발차기·strike·slash·격투…)가 있는 컷에만 `action_physics_undeclared` 경고. `strict=True`면 미선언 전투 컷도 프롬프트 큐로 판정해 fail-closed.
- **차원별 규칙**: `action_missing_weight_transfer` · `action_missing_recoil_reaction` · `action_missing_transition_gap` · `action_weapon_space_mismatch` · `action_missing_footwork_pivot` — 위 #0.4 표 참고. 차원 판정의 텍스트 큐는 **그 컷의 프롬프트(+ `weapon_space_fit` 값)**만 읽는다(다른 차원 선언 문자열이 섞여 충족되지 않는다). 부정 문구(`without shifting weight`·`no recoil`·`제자리`·`없이`)는 큐로 세지 않는다.
- **손 접촉 가드**: `action_hand_contact_needs_end_frame`(경고) — `hand_contact: true` 또는 "door handle / interlocked hands / 문손잡이 / 손을 맞잡" 큐가 있는데 `start_frame`+`end_frame` 둘 다 없고 `split_cut: true`도 없으면 경고. `fix`: "Text-only handedness lock fails when the wrist rotates. Either supply both start_frame + end_frame stills, or split into two cuts skipping the wrist-rotation frame."
- **기계 상태 잠금**: `action_mechanism_state_unlocked`(경고) — `mechanism_state`가 `mechanism_type` + `direction`/`monotone`/`single_direction` 잠금 없이, 또는 `state_sequence`가 반대 힘(`opposing_force`/`force_event`) 없이 역전(`open -> closed -> open`)하면 경고. `fix`: "Declare mechanism_type + single-direction state transition (e.g. closed->open; no reverse without opposing force) and consider start_frame+end_frame stills."
- **선언 예**:

```json
"action_physics": {
  "weapon_reach": "long",
  "available_space": "confined",
  "weight_transfer": "hips drive forward, weight onto the front foot",
  "recoil_reaction": "blade rebounds on impact, shoulders snap back",
  "transition_gap": {"anticipation_s": 0.3, "recovery_s": 0.4},
  "weapon_space_fit": {"pivot": true, "twist": true, "short_grip": true},
  "footwork_pivot": "short shuffle step, rear-foot pivot",
  "hand_contact": true,
  "start_frame": "stills/c07_start.png",
  "end_frame": "stills/c07_end.png",
  "mechanism_state": {"mechanism_type": "hinge", "state_from": "closed",
                      "state_to": "open", "direction": "opening", "monotone": true}
}
```

- **반환 `action-physics/1`**: `passed`, `verdict`, `strict`, `errors`, `warnings`, `issues[]`(`cut_id`·`rule`·`severity`·`detail`·`fix`), `counts`(`cuts`·`action_cuts`·`evaluated`·`skipped`·`errors`·`warnings`·`overrides`), `checks`, `metrics`(컷별 `dimensions`·`missing_dimensions`·`weapon_reach`/`available_space`·`reach_source`/`space_source`), `fix`, `limit`.
- **CLI**: `python3 action_physics.py plan.json [--strict] [--override RULE=REASON] [--severity RULE=warning]` / `python3 clip_gate.py action-physics plan.json [--strict]` (exit 0 pass / 1 fail).
- **실전 전략**: 아래 `#0.5 3D_VS_2D_SPLIT`.
- **테스트**: `tests/test_action_physics.py`(68 tests) — 마네킹 타격·반작용 누락·전이 빈칸(`close -> immediate strike`)·장무기×밀폐/개방·손 접촉 가드·기계 상태 잠금·옵트인 호환·CLI exit code·MCP 등록(도구 55개).

## #0.5 3D_VS_2D_SPLIT — 3D 구조 vs 2D 렌더러 원칙 (2026-12-27)

**뿌리 원인**: 손 좌우 반전·문 열림→닫힘 역전·마네킹 타격·사람이 사라짐은 모두 3D 강체·골격 물리를 2D 픽셀 확률로 근사하기 때문에 생긴다. 프롬프트 문장(텍스트 잠금)은 3D 상태를 강제하지 못하므로, 깃 게이트가 잡는 것은 **선언 누락·모순**까지다.

| 티어 | 전략 | 비용·한계 |
|---|---|---|
| **Tier 1 — 추가 툴링 0 (오늘 바로)** | 컷 **1.0–2.5초** 유지 · 손·문·근접전은 **`start_frame` + `end_frame`** 스틸 2장으로 잠금 · 손목 회전·상태 전환은 **점프 컷**(`split_cut: true`)으로 건너뛰기 | 추가 도구 없음. 2D 모델에 3D 보간을 요구하지 않는다 |
| **Tier 2 — 진짜 3D 앵커 (세팅 비용 큼)** | 문 힌지·근접전 궤적·카메라 무빙을 단순 **회색 3D 프리비즈/마네킹(depth·pose 패스)**으로 잡고 **V2V/ControlNet**으로 스타일만 입힘 | **정직하게: Veo·Muse는 아직 depth/pose 가이드를 네이티브로 받지 않는다** |
| **Tier 3 — 묻지 말 것 (Do-not-ask)** | 문 열기 **10초 연속 테이크** · 전신 근접전 · 노래 **클로즈업 립싱크**를 현행 2D 비디오 모델에 통째로 맡기지 않기 | 몽타주 컷 또는 **오디오 구동 후처리 립싱크**로 해결 |

## #0.7 TRANSITION_KEYFRAME_SPLIT — 중간 키프레임 분할 · 드리프트 경고 · 6면 턴어라운드 (2026-12-28)

**문제**: 한 클립(샷) 안에 상태 전환이 2회 이상 들어가면(닫힘→열림→닫힘, 오른손↔왼손 교대, 90°+ 회전 후 복귀 …) 2D 비디오 모델이 그 안에서 반전·역전된다(경계 60s MV 컷 관찰). **해법**: 전환을 **별도 이미지 키프레임 `A(시작) → B(중간) → C(끝)` 3장**으로 쪼개 각 **`1.5–2.5s`** 짧은 컷으로 병렬 생성한다.

`clip_gate.py`에 추가된 **옵트인** 검사 3종(기존 동작 무변경, 새 MCP 도구 없음 · 도구 55개 유지):

| 규칙(check) | 기본 | 발동 조건 | 내용 |
|---|---|---|---|
| `mid_transition_keyframe_split` | warning | 전환·키프레임 필드 선언 카드 **또는** `options={"mid_transition_split": true}`(텍스트 스캔) | 상태 전환 2회 이상, 또는 1회라도 `duration_s ≥ 5.0` 긴 컷 → `A (start) → B (mid) → C (end)` 분할·각 1.5–2.5s 안내. `keyframe_split: ["A","B","C"]` + `keyframe_durations_s`(1.5–2.5s) 선언이면 pass |
| `frame_chaining_drift_risk` | warning | 같은 옵트인 문맥 | 영상 끝 프레임 재추출 체이닝 금지(`keyframe_source: "prev_end_frame"`·`frame_chaining: true`·`start_frame_ref`가 이전 컷 end·프롬프트의 "last frame of the previous clip" 등) / 마스터 앵커 소스 미선언 시 `keyframe_source` 선언 안내 |
| `turnaround_in_video_prompt` | warning | `turnaround_sheet` 등 선언 카드 **또는** `options={"turnaround_separation": true}` | 6면 턴어라운드(상·하·좌·우·앞·뒤 / front·back·left·right·top·bottom)를 **영상 프롬프트 텍스트**에 나열하면 경고 — **이미지 앵커 생성 규칙 전용**(프롬프트 과적·2D 픽셀 확률 모델 망각) |

**선언 예** (전환 2회 → A→B→C 분할 정상 통과):

```json
{
  "clip_id": "c07",
  "duration_s": 6.0,
  "state_transitions": ["closed -> open -> closed"],
  "keyframe_split": ["A", "B", "C"],
  "keyframe_durations_s": [1.5, 2.0, 2.0],
  "keyframe_source": "master_anchor:anchors/lead_v5.png",
  "turnaround_sheet": "anchors/lead_six_view.png",
  "prompt": "Use the uploaded anchor still as the exact first frame; slow push-in, coat trailing"
}
```

- **전환 감지 입력**: `state_transitions` / `transitions` / `state_changes` / `transition_sequence` / `state_sequence`(문자열 화살표 `a -> b -> c`, `↔` 교대 = 2회), `action_physics.mechanism_state.state_sequence`, `hand_sequence`, `handedness_switch`, `hand_switches`, `rotation_events`(`{angle_deg: 90, returns: true}` = 2회), `transition_count`. 옵션 스캔 시 프롬프트의 `opens…closes…opens`, `right hand -> left hand`, `90° … back/returns`, `back and forth/교대/왕복`도 감지.
- **A·B·C 분할 선언**: `keyframe_split` / `transition_keyframes` / `split_keyframes` / `keyframe_plan`(리스트·`A->B->C` 문자열·`{A,B,C}` 딕셔너리), 각 키프레임의 `duration_s`(또는 `keyframe_durations_s`) 1.5–2.5s.
- **드리프트 금지 실전 메모**: 이전 영상 끝 프레임을 재추출해 `Start`로 3~4번 이어 붙이면 화질·얼굴·조명이 점점 뭉개진다 — `A·B·C` 전부 **원본 마스터 앵커 참조의 깨끗한 이미지**로 먼저 뽑고 각 1.5–2.5s 컷을 **병렬 생성**해 붙인다. 긴 컷(5–10s) 단일 동작은 모델이 **슬로우모션으로 시간을 때우는** 경향이 있어 짧은 `A→B→C` 분할이 **재생 템포에도 유리**하다.
- **6면 턴어라운드(상·하·좌·우·앞·뒤)**: **이미지 앵커 생성 규칙으로만** 쓴다(이미지 모델에서 `정면·후면·좌·우·위·아래` 턴어라운드/상태 시트 1장 → 열린 문(Start)·닫힌 문(End) 픽셀 고정). 영상 모델 텍스트 프롬프트에 나열하면 프롬프트 과적으로 평균화되고 손목·문이 움직이는 순간 잊혀진다. 이미지 앵커 프롬프트 필드(`anchor_prompt` 등)는 스캔 대상이 아니다.
- **오버라이드**: 다른 규칙과 동일 — `overrides`/`waivers`, `severity`/`checks`(`"error"`로 승격 가능), `strict: true`.
- **CLI**: `python3 clip_gate.py card plan.json [--mid-transition] [--turnaround]` / `cards`.
- **테스트**: `tests/test_transition_keyframe_split.py`(44 tests) — 선언 전환·손 교대·회전 복귀·긴 컷 템포 메모·A→B→C 정상 분할·2키프레임/구간 위반·드리프트 소스·턴어라운드 임계(4/6면)·옵트인 밖 skipped·오버라이드·CLI·MCP 55툴.

## 컷 카드 옵트인 블록 3종 — motion 3슬롯 · 테이크 원장 · voice_lang/sub_lang (2026-12-29)

`clip_gate.py`에 추가된 **옵트인** 블록 3종(새 MCP 도구 없음 · 도구 55개 유지, 0원). 카드에 해당 블록을 **선언한 경우에만** 검사가 돌고, 없으면 기존 3종과 같이 `checks[name] == "skipped"`로 남아 옛 카드 결과는 그대로다.

| check | 선언 필드 | 규칙 |
|---|---|---|
| `motion_breakdown` | `motion: {start, action, end}` (dict일 때만 — 문자열 `motion`은 기존 프롬프트 별칭 그대로) | `clip_motion_shape_invalid`(error — 세 슬롯 모두 비어 있지 않은 문자열) · `clip_motion_camera_action_mixed`(warning — `motion.action`에 기존 `CAMERA_MOVE_PATTERNS` 카메라 어휘/`camera`·`카메라`·handheld 등이 섞이면: 핵심 동작 하나만 남기고 카메라는 `camera`/`camera_intent`로) · `clip_motion_freeze_end`(error — 기존 `_check_freeze_end_phrasing` 패턴을 `motion.end`에 그대로 적용, `뻗은 채`·`holding the pose`면 동작 도중 종료로 고쳐야 함) |
| `take_review` | `review: {verdict, note}` (+ 카드의 `review_output`/`post_gen_check` verdict, `trace_id`) | `clip_take_review_invalid_verdict`(error — enum `KEEP` \| `CHECK` \| `revise`, case-sensitive, 대소문자만 다르면 `did_you_mean`) · `clip_take_review_note_missing`(error — `CHECK`/`revise`인데 `note`가 공백) · `clip_take_review_contradiction`(warning — `KEEP`인데 같은 `trace_id`의 `review_output.verdict` `review_failed` / `post_gen_check.verdict` `fail`) |
| `language_declaration` | `voice_lang`, `sub_lang` | `clip_language_field_invalid`(error — 있으면 비어 있지 않은 문자열, `none`은 `sub_lang`·무음 컷에 허용) · `clip_subtitle_text_risk`(error — `sub_lang`이 `none`이 아닌데 `allow_text_in_frame: true`가 없으면 화면 텍스트 뭉개짐 위험: `raw_hangul_in_visual_prompt`·`character_name_label_risk`와 같은 계열, 자막은 후편집으로) |

**선언 예**:

```json
{
  "clip_id": "c03",
  "prompt": "Use the uploaded anchor as the exact first frame; she turns toward the doorway, coat trailing mid-step",
  "motion": {
    "start": "frame 0 holds the anchor still: hand on the door edge, shoulders squared to the frame",
    "action": "she pulls the door open and steps through in one stride",
    "end": "still turning inside the doorway, coat hem swinging behind her"
  },
  "voice_lang": "ko",
  "sub_lang": "none",
  "review": {"verdict": "CHECK", "note": "door hinge direction around 0.8 s — watch at full speed"}
}
```

- **순수 컴파일 헬퍼(새 도구 아님)**: `clip_gate.compile_motion_text(motion_or_card)` → `"<start>. <action>. <end>."` 연속 프롬프트 텍스트(공백 정리·슬롯 끝 마침표 제거, 빈 슬롯이면 `ValueError`). `clip_gate.compile_language_clause(voice_lang, sub_lang)`(= 카드 dict도 받음) → `"Spoken language: Korean; no on-screen subtitles."` / `"Spoken language: Korean; on-screen subtitles in English."` / `"Silent; no on-screen subtitles."` / 미선언 `""`. 둘 다 `clip_gate.__all__`에 export.
- **테이크 원장 예시**: `templates/take_ledger.json`(`take-ledger/1`) — `{cut_id, take, trace_id, verdict, note}` 행 모양, 각 행에 `review_output`/`post_gen_check`의 `{verdict, trace_id}`를 붙이는 규약. 같은 `review` 블록을 컷 카드에 그대로 넣으면 `take_review`가 돈다.
- **오버라이드**: 다른 규칙과 동일 — `overrides`/`waivers`, `severity`/`checks`, `strict: true`. `clip_subtitle_text_risk`는 `allow_text_in_frame: true`로도 꺼진다.
- **테스트**: `tests/test_motion_review_lang_optin.py` — 3블록 유효/무효/엣지·미선언 skipped(기존 카드 무변경)·오버라이드·헬퍼·CLI·MCP 55툴.

## 컷 카드 옵트인 경고 2종 — 이음매 프레임 안정성 · 프리비즈 유체 프록시 (2026-12-29)

3편 「손오공 vs 메두사」(시댄스 실사풍 74초) 실전 정리 메모에서 나온 두 가지 관찰을 **옵트인 경고(warning 전용, error 아님)** 로 추가했다. 새 MCP 도구 없음(55개 유지). 카드에 해당 필드를 선언한 경우에만 돌고, 없으면 `checks[name] == "skipped"`로 남는다.

> **정직한 출처**: 2026-12-29 3편(손오공 vs 메두사, 시댄스 실사풍 74초) 실전 메모 기반 힌트; A/B 대조군 없음·중간 업데이트 혼재 → 인과 확정 아님(`[가설/힌트]`). 각 관찰은 3편에서 한 번씩 겪은 사례다.

| check | 선언 필드 | 규칙 |
|---|---|---|
| `stitch_frame_stability` | `motion_cut`(bool/str/dict), `stitch_frame`(str 또는 `{mode, state}`), `seam`(`{mode, frame_state}`), `match_on_motion`/`mid_action_cut: true`, 평면 `stitch_frame_state`·`seam_mode` 등 | 동작 도중 이음(`match-on-motion` / `mid_action_cut`)인데 이음 프레임이 막 뛰어오르는/발이 뜬 상태(`airborne`·`takeoff`·`jump_start`·`feet_off_ground`·`mid_air`·`공중`·`도약`·`점프` 등)로 표시되면 `clip_stitch_frame_airborne`(warning): **"발이 땅에 붙은 0.25초 앞 칸 등 안정된 진행 프레임으로 이동 권장"**. `grounded`·`planted`·`feet_on_ground` 같은 안정 상태, `hard_cut` 등 비(非)동작 이음, 미선언 카드는 pass/skipped. |
| `previz_proxies` | `previz_proxies`(list/dict/str), `previz_proxy`·`previs_proxies`·`proxy_objects`, 또는 `previz.proxies`·`blocking.previz_proxies` | 프리비즈·인형 동선 프록시에서 유체/입자(물방울·물보라·불꽃·화염·연기·안개·증기·먼지·스파크·비·눈·혈액·파티클 등)를 단순 도형(흰 공·구·원·큐브 등) 프록시로 선언하면 `clip_previz_fluid_shape_proxy`(warning): **"단순 도형 프록시를 참조 영상에 넣으면 '실제 물보라'를 글로 써도 구슬/도형으로 렌더될 수 있음 — 유체·입자는 프리비즈에서 제거 권장"**. `removed: true`·`enabled: false`·`proxy: "none"` 등 제거 표시는 무시. |

**선언 예**:

```json
{
  "clip_id": "c07",
  "prompt": "...",
  "motion_cut": {"mode": "match_on_motion", "state": "airborne"},
  "previz_proxies": [
    {"name": "water splash", "proxy": "white ball"},
    {"name": "smoke", "proxy": "none", "removed": true}
  ]
}
```

- **옵트인·호환**: 두 필드가 없는 기존 카드는 `checks["stitch_frame_stability"] == "skipped"`, `checks["previz_proxies"] == "skipped"`로 남고 경고 수·통과 결과는 그대로다. 다른 규칙과 동일하게 `overrides`/`waivers`, `checks`/`severity`, `strict: true`(경고→error 승격)를 따른다.
- **상수 export**: `STITCH_FRAME_SUGGESTED_OFFSET_S`(0.25), `STITCH_MID_ACTION_MODES`, `STITCH_UNSTABLE_STATES`, `PREVIZ_PROXY_KEYS`.
- **테스트**: `tests/test_stitch_previz_optin.py` — 이음매 모드·발 뜬 상태별 warning, 안정 프레임/비동작 이음/미선언 skipped, 프록시 유체·제거 표시·중첩 필드, 오버라이드, CLI, MCP 55툴.

## 옵트인 시각 스타일·구도 레퍼런스 규칙 2종 — 하늘·구름·바다 3원칙 · 무하 순환 시선 구도 (2026-12-31)

영민 님 제공 레퍼런스 2건(2026-12-31: 영상 레퍼런스 + 무하 이미지 레퍼런스)에서 정리한 시각 연출 규칙을 **옵트인·경고 전용 참고 규칙**으로 추가했다. 새 MCP 도구 없음(55개 유지). 카드(또는 options)에 해당 규칙을 선언한 경우에만 돌고, 없으면 `checks[name] == "skipped"`로 남는다. 모든 씬이 바다 풍경이나 무하 구도가 아니므로 하드 게이트·생성기 강제가 아니다.

> **출처**: 사용자 제공 레퍼런스(2026-12-31) 원문 기반 규칙(`[원문]`). 프롬프트 텍스트 키워드 프록시 판정이며, 생성기가 실제로 그린 그림을 판정하지 않는다.

### 1. `sky_cloud_sea_gradient` — 하늘·구름·바다 3원칙 (사용자 원문)

1. 하늘은 세로 방향으로 뚜렷한 변화가 있고, 채도는 높음에서 낮음으로, 명도는 낮음에서 높음으로 변한다.
2. 구름의 외곽선은 선명하고, 내부는 부드러우며, 배경은 매끄럽다.
3. 청록색 그라데이션의 바다 표면에는 가느다란 은빛 반짝임이 일렁인다.

| 규칙 | 언제 | 내용 |
|---|---|---|
| `clip_sky_cloud_sea_gradient_missing` | 옵트인 카드의 prompt(+`style`·`background`·`sky` 노트)에 세 원칙 중 하나라도 빠짐 (`missing_elements`) | warning — `rewrite_hint` = `SKY_CLOUD_SEA_CLAUSE`(영문 조항) |
| `clip_sky_cloud_sea_gradient_conflict` | `flat/uniform/solid blue sky`·`cloudless sky`·`no clouds`·`단색 하늘` 같은 상충 표현 (`conflict_phrase`) | warning — 같은 `rewrite_hint` |

- 옵트인: 카드 `sky_cloud_sea_gradient: true`(또는 `sky_cloud_sea`·`sky_sea_gradient`, 문자열/불리언/`{enabled: true}`), `style_rules: ["sky_cloud_sea_gradient"]`·`style_rule`·`style_preset` 이름, 또는 `options={"sky_cloud_sea_gradient": true}` / CLI `--sky-cloud-sea`.
- 헬퍼: `compile_sky_cloud_sea_clause()` → `SKY_CLOUD_SEA_CLAUSE`(하늘 세로 그라데이션·구름 선명한 외곽선/부드러운 내부/매끄러운 하늘·청록 그라데이션 바다+은빛 반짝임).

### 2. `mucha_closed_loop_gaze` — 무하 순환 시선 구도 (사용자 레퍼런스)

무하(Alphonse Mucha) 구도처럼 **꽃·줄기·곡선 요소로 인물/얼굴을 한 바퀴 감싸**, 시선이 `①→②→③→④(얼굴)→⑤→①` **폐루프**를 돌아 프레임 밖으로 새지 않게 하는 구도.

| 규칙 | 언제 | 내용 |
|---|---|---|
| `clip_mucha_closed_loop_missing` | 옵트인 카드의 prompt·`loop_steps`·`composition`에 감싸는 꽃·줄기·곡선(`enclosing_flowers_curves`) 또는 폐루프 시선 경로(`closed_loop_gaze_path`)가 빠짐 | warning — `rewrite_hint` = `compile_mucha_closed_loop_clause(...)` |
| `clip_mucha_gaze_leak` | `looks off-frame`·`out of frame`·`화면 밖` 같은 시선 이탈 표현 (`conflict_phrase`) — `never`·`not`·`않` 등 부정형은 무시 | warning — 같은 `rewrite_hint` |

- 옵트인: 카드 `mucha_closed_loop_gaze: true`(또는 `mucha_gaze_loop`·`closed_loop_gaze`), `composition_rules: ["mucha_closed_loop_gaze"]`·`composition` 이름, 또는 `options={"mucha_closed_loop_gaze": true}` / CLI `--mucha-gaze`.
- 헬퍼: `compile_mucha_closed_loop_clause(loop_steps=None)` — 기본은 `① → ② → ③ → ④ (face) → ⑤ → ①`, 3개 이상 라벨 시퀀스·화살표 문자열·카드 dict를 주면 그 경로로 조항을 빌드.

### 선언 예

```json
{
  "clip_id": "c08",
  "prompt": "girl on a coastal road, ... Sky: a clear vertical gradient — saturation high at the top and low at the horizon ...",
  "sky_cloud_sea_gradient": true,
  "mucha_closed_loop_gaze": true,
  "loop_steps": ["①", "②", "③", "④ (face)", "⑤"]
}
```

- **옵트인·호환**: 두 규칙 필드가 없는 기존 카드는 `checks["sky_cloud_sea_gradient"] == "skipped"`, `checks["mucha_closed_loop_gaze"] == "skipped"`로 남고 경고 수·통과 결과는 그대로다. `overrides`/`waivers`·`checks`/`severity`·`strict: true`(경고→error 승격)를 다른 규칙과 동일하게 따른다.
- **상수 export**: `SKY_CLOUD_SEA_CLAUSE`, `MUCHA_CLOSED_LOOP_CLAUSE`, `SKY_CLOUD_SEA_ELEMENTS`, `MUCHA_LOOP_ELEMENTS`, `SKY_CLOUD_SEA_RULE_KEYS`, `MUCHA_LOOP_RULE_KEYS`.
- **참고 규칙 문서**: `templates/style_rules_sky_sea_mucha.md`.
- **테스트**: `tests/test_style_rules_optin.py` — 사용자 원문 3줄·무하 원문 통과, 누락/상충/시선 이탈 경고, 부정형 예외, 옵트인 경로·옵트아웃, 커스텀 loop_steps, override/off/strict, 카드별 스코프, CLI 플래그, MCP 55툴.

## 옵트인 레퍼런스 누출·식별점·수리 3줄 규칙 3종 — `reference_sheet_leak_guard` · `identity_marker_floor` · `repair_3line_contract` (2026-12-31)

2026-12-31 영상 레퍼런스 요약(`guides/video-ref-digest-2026-12-31.md`)의 `#39` うきよ(설정화 본편 누출 방지·식별점 4개+강성 분리)와 `#28` PENGUINJA(3장 나란히 비교·수정 요청 3줄 포맷)에서 **결정적으로 기계 검사할 수 있는 규칙만** 옵트인·경고 전용으로 흡수했다. 새 MCP 도구 없음(55개 유지), 선언이 없으면 `checks[name] == "skipped"`다. 모두 프롬프트 텍스트 프록시 판정이며 생성기가 실제로 그린 그림을 판정하지 않는다(`[원문]` 기반 — 생성기 강제 아님).

### 1. `reference_sheet_leak_guard` — 첫 프레임 설정화 누출 방지 (#39 うきよ ①·②)

옵트인: 카드 `first_frame_is_reference_sheet: true`(문자열/딕셔너리 허용, 별칭 `first_frame_reference_sheet`·`reference_sheet_first_frame`), 또는 `options={"reference_sheet_leak_guard": true}` / CLI `--reference-sheet`.

| 규칙 | 언제 | 내용 |
|---|---|---|
| `clip_reference_sheet_declaration_missing` | 옵트인 카드의 prompt(+`reference_sheet_header`·`first_frame`·`opening` 등)에 (a) 첫 프레임이 설정화이며 본편이 아님 선언 · hard cut to shot 1 · never shown again 중 빠진 것 (`missing_parts`) | warning — `rewrite_hint` = `compile_reference_sheet_header(...)` |
| `clip_reference_sheet_panel_exclusion_missing` | 흰 배경·패널 구분선·panel grid를 화면에 노출하지 말라는 배제 조항이 없음 | warning — `rewrite_hint` = `REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE` |

- **헬퍼** `compile_reference_sheet_header(panels=None, mob_desaturation=True, *, include_exclusion=True)` → 영문 3문장 `REFERENCE SHEET.` 헤더 + 선택적 패널 역할 줄(`{위치: 역할}` dict·목록·문자열, 카드 dict도 읽음) + 배경 모브 채도 저하 노트(`MOB_DESATURATION_NOTE`) + 배제 조항. 이 출력을 그대로 프롬프트에 붙이면 두 규칙을 모두 통과한다.

### 2. `identity_marker_floor` — 식별점 하한 + 강성 부위 변형 금지 (#39 うきよ ③)

옵트인: 카드(또는 `character`·`character_spec`·`identity`·`character_specs` 스펙)에 `identity_markers`(문자열 목록/콤마열) 그리고/또는 `rigid_parts`·`soft_parts`를 선언.

| 규칙 | 언제 | 내용 |
|---|---|---|
| `clip_identity_marker_floor_unmet` | 선언한 식별점 중 컷 프롬프트에 언급된 것이 `min_visible_markers`(기본 2)개 미만 (`matched_markers`·`missing_markers`) | warning — 대소문자 무시 부분/토큰 매칭(영문은 단어 경계+복수형 허용, 한글은 부분 문자열). `rewrite_hint`에 모든 컷에서 보일 식별점 목록 |
| `clip_rigid_part_deform` | `rigid_parts`(금속 장식·안경·뿔 등)가 같은 절에서 bend/stretch/squash/deform/warp/휘어/구부/늘어나/변형 같은 변형 동사와 직접 묶임 (`rigid_part`·`deform_verb`·`clause`) | warning — `never bends`·`bend하지 않` 같은 부정형은 무시. 흔들림은 `soft_parts`로 분리 |

### 3. `repair_3line_contract` — 수정 요청 3줄 포맷 (#28 PENGUINJA ③)

옵트인: 카드 `repair_mode: true` 또는 `repair_contract` dict/list 공급(옵션 `repair_mode`·`repair_3line_contract` / CLI `--repair-contract`).

| 규칙 | 언제 | 내용 |
|---|---|---|
| `clip_repair_contract_incomplete` | `keep`(남길 것) · `fix`(고칠 것) · `pass_criterion`(합격 눈표) 중 빈 줄이 있음 (`missing_lines`) | warning — `rewrite_hint` = `REPAIR_3LINE_HINT` |
| `clip_repair_pass_criterion_not_visible` | `pass_criterion`에 화면에 보이는 결과(틈·배경·간격·visible·gap·background·보일·틈 …)가 없음 | warning — “무엇이 보이면 성공인가”를 눈에 보이는 문장으로 |

- `repair_contract`는 `{"keep": ..., "fix": ..., "pass_criterion": ...}`(한글 키 `남길것`·`고칠것`·`합격눈표` 포함) 또는 `[keep, fix, pass_criterion]` 3원소 목록. `repair_mode: true`만 있으면 `repair_keep`·`repair_fix`·`repair_pass_criterion`(또는 `keep`·`fix`·`pass_criterion`)를 읽는다.
- **헬퍼** `diagnose_frame_drift(shape_mismatch=False, position_mismatch=False, repeated_action=False)` — 3장 나란히 비교 라우팅(순수 함수, MCP 도구 아님):
  - `shape_mismatch` → `"reference_sheet"`(형태·비율은 설정화·첫 등장으로 복귀)
  - `position_mismatch` → `"previous_cut_last_frame"`(위치·진행 방향은 직전 컷 마지막 프레임으로 복귀)
  - `repeated_action`(형태·위치가 맞을 때) → `"trim_edit_point"`(재생성 말고 프레임 트림)
  - 겹치면 `actions`에 우선순위(`order` 1,2,3)대로 필요한 단계를 빠뜨리지 않고 담는다(형태→위치→트림, 트림은 조건부 `conditional: true`로 표시). 반환: `{flags, diagnosis, primary, actions, action_names, regenerate, trim_only, compare}`. 플래그 dict를 첫 인자로 넘길 수도 있다.

### 선언 예

```json
{
  "clip_id": "c09",
  "prompt": "REFERENCE SHEET. The first frame is not part of the film: it is a reference sheet. ... Exclusion: no white background, no white divider lines between panels and no panel grid — only the film frame fills the screen.",
  "first_frame_is_reference_sheet": true,
  "reference_sheet_panels": {"left": "full-body three-view", "top right": "face close-up", "bottom right": "background"},
  "identity_markers": ["silver hairpin", "gold ring", "torn ear", "red sash"],
  "rigid_parts": ["gold ring", "metal glasses"],
  "soft_parts": ["hair", "ribbon"],
  "repair_mode": true,
  "repair_contract": {"keep": "background, blocking", "fix": "the merged outlines", "pass_criterion": "a visible gap of background between the two outlines"}
}
```

- **옵트인·호환**: 새 필드가 없는 기존 카드는 세 체크 모두 `skipped`로 남고 경고 수·통과 결과는 그대로다. `overrides`/`waivers`·`checks`/`severity`·`strict: true`(경고→error 승격)를 다른 규칙과 동일하게 따른다.
- **상수 export**: `REFERENCE_SHEET_HEADER`, `REFERENCE_SHEET_PANEL_EXCLUSION_CLAUSE`, `MOB_DESATURATION_NOTE`, `REFERENCE_SHEET_RULE_KEYS`, `IDENTITY_MARKER_FLOOR_DEFAULT`, `REPAIR_CONTRACT_FIELDS`, `REPAIR_3LINE_HINT`, `FRAME_DRIFT_ACTIONS`.
- **테스트**: `tests/test_ref_identity_repair_optin.py` — 헤더 컴파일·통과, 선언/배제 누락, 식별점 하한·강성 변형(부정형 예외, 한글/영문), 3줄 계약·합격 눈표 가시성, 드리프트 라우팅 조합, 스코프·override/off/strict, CLI, MCP 55툴.

## 옵트인 @DeepDive_KR 9원칙 5종 + 규칙 충돌 해소 레이어 (2026-12-31)

`@DeepDive_KR` 「AI 영상 크레딧 절약 9원칙」(2026-12-31, 드라마 *Money Problem EP01* 제작기·실패 로그 150건+)에서 결정적으로 기계 검사할 수 있는 5가지만 옵트인·경고 전용으로 흡수했다. 새 MCP 도구 없음(55개 유지), 선언이 없으면 `checks[name] == "skipped"`다. 모두 프롬프트 텍스트 프록시 판정이며 생성기가 실제로 그린 그림을 판정하지 않는다(`[원문]` 기반 — 생성기 강제 아님). 정보성 해소 결과는 `notes[]`로 나가고 경고로 세지 않는다.

| 체크 | 옵트인(카드/옵션) | 규칙(warning) | 잡는 것 |
|---|---|---|---|
| `end_frame_guard` | `has_end_frame: true` · `end_frame` · `end_frame_spec` (옵션 `end_frame_guard`) | `clip_end_frame_checklist_missing` / `clip_end_frame_spec_incomplete` | 끝 프레임은 기본 OFF. 넣으려면 `end_frame_spec`의 4조건 `is_exact_end_moment`·`reachable_in_duration`·`result_state_not_pose`·`same_headcount_and_positions` 모두 참. **앞 컷 마지막→다음 컷 시작 체이닝(`start_frame_ref`·`prev_end_frame_ref`·`start_frame_is_previous_last`)은 트리거 아님** |
| `camera_facing_gaze_guard` | `enforce_non_camera_gaze: true`/`camera_facing_gaze_guard` | `clip_camera_facing_gaze` | 가슴·얼굴·눈이 렌즈를 향하는 한/영 지시(`가슴을 렌즈`·`카메라를 향해`·`chest toward camera`·`facing the camera`·`looking directly at camera`… 부정형 예외) |
| `single_color_light_bleed_guard` | `enforce_light_falloff: true`/`single_color_light_bleed_guard` | `clip_single_color_light_bleed` | 인공/국소 색 조명 표현(`붉은 조명`·`파란 빛`·`red lighting`·`neon blue light`)이 국소 falloff(`1m`·`이내`·`within 1m`·`localized`·`falloff`·`around the lamp`)나 표면 원래 색(`회색`·`흰색`·`gray concrete`·`neutral`)을 빠뜨림. **자연 대기 그라데이션(하늘·바다·그라데이션·sky·sea·ocean·gradient)은 제외** |
| `handoff_and_obstacle_side_guard` | `handoff_action` / `obstacle_side_required` / `two_hand_action` 또는 `handoff_recipient_hand`·`obstacle_side` | `clip_handoff_recipient_hand_missing` / `clip_obstacle_side_missing` / `clip_two_hand_roles_missing` | 건네는 물건을 받는 손 / 난간·기둥·railing·pillar에서 사람이 어느 쪽(앞·뒤·안쪽·바깥쪽·left·right·behind·in front of)인지 / 양손 각각의 역할 |
| `multishot_min_duration_and_carryover` | `multishot_cuts` · `carryover_states` 리스트 | `clip_multishot_cut_too_short` / `clip_carryover_state_missing` | 컷 생성 길이 `< 1.0s`(0.35초 합쳐짐 방지) · 앞 컷 누적 상태(깨진 창·부상·젖은 옷·소품 상태…)가 현재 샷 프롬프트에 없음 |

- **CLI**: `clip_gate.py card <json> --end-frame-guard --gaze-guard --light-falloff --handoff-guard --multishot-guard`.
- **내보내는 상수**: `END_FRAME_CONDITIONS`, `END_FRAME_CHECKLIST_HINT`, `CAMERA_FACING_GAZE_RULE_KEYS`, `LIGHT_BLEED_RULE_KEYS`, `HANDOFF_OBSTACLE_RULE_KEYS`, `MULTISHOT_MIN_DURATION_S`, `MULTISHOT_RULE_KEYS`, `FIRST_FRAME_MODE_CONFLICT_RULE`, `SHOT_SCALE_MARKER_CAPS`.

### 규칙 충돌 해소 매트릭스 (2026-12-31 신규 규칙 vs 기존 규칙)

같은 날 흡수한 규칙(`2393ca0`·`c2bf73d`·DeepDive 5종)이 서로 어긋나는 5곳을 결정적으로 감지·해소한다(`rule_conflict_resolution` 체크, 미해당 시 `skipped`; 정보성 해소는 `notes[]`, 경고는 충돌 1번뿐).

| # | 충돌 | 해소(돌파구) | 결과 |
|---|---|---|---|
| 1 | `reference_sheet_leak_guard`(프레임1=설정화) vs `frame_chain`/`start_frame_is_previous_last`/`end_frame_guard`(프레임1=실제 첫 컷) | 둘 다 켜지면 `clip_conflict_first_frame_mode`(warning) + `resolution` 필드 — **`previous_last_frame`을 프레임1로 두고 설정화는 `@ImageN` 디자인 레퍼런스 슬롯으로 이동**(권장) 또는 체이닝 끄기 | warning + 구조화 `resolution` |
| 2 | `single_color_light_bleed_guard` vs `sky_cloud_sea_gradient`(청록 바다·채도 높은 하늘) | 가드를 인공/국소 조명 표현으로만 한정, 자연 대기 그라데이션 문구는 절 단위로 제외 | warning 없음 + `notes[]` |
| 3 | `camera_facing_gaze_guard` vs `mucha_closed_loop_gaze`(상징 구도) | `mucha_closed_loop_gaze`/`is_symbolic_loop: true`/`allow_fourth_wall: true`면 4의 벽 시선 자동 허용. 서사 상호작용 컷의 렌즈 응시는 그대로 경고 | 자동 허용 + `notes[]` |
| 4 | `multishot_min_duration`(≥1.0s) vs 빠른 컷 리듬(0.35s 임팩트 컷) | 컷에 `gen_duration_s`(생성, ≥1.0s 강제)와 `edit_duration_s`(편집, 0.2~0.9s 허용)를 분리 — 짧은 편집 컷은 `notes[]`에 `"trim in post"` | 생성만 강제, 편집은 통과 + note |
| 5 | `identity_marker_floor`(최소 2개) vs 샷 스케일(ECU/INSERT/DETAIL/SILHOUETTE) | `shot_size`/`shot_scale` 선언 시 하한 자동 완화 — `INSERT`/`DETAIL` → 0, `ECU`/`SILHOUETTE` → 1, `CU`/`MCU`/`MS`/`WS` → 2 유지. 명시 `min_visible_markers`가 우선 | 완화 + `notes[]` |

- **테스트**: `tests/test_deepdive_9tips_optin.py` — 5체크 통과·경고(한/영)·미선언 skipped·엣지(체이닝 비트리거, `allow_fourth_wall`, 자연 그라데이션 제외, 양손·받는 손·장애물 방향, `gen_duration_s`/`edit_duration_s` 분리, 캐리오버), 충돌 5종 해소, override/off/strict, CLI, MCP 55툴.

## 옵트인 kolbo failure-catalog 7종 + 충돌 해소 확장 (2026-12-31)

`Zoharvan12/kolbo-skills` (**MIT License**, Copyright (c) 2026 Kolbo.AI — `kolbo-creative-director/references/failure-catalog.md` + `blocking-continuity.md`, pushed 2026-12-29; failure-catalog.md commit `f7990ae4`)에서 결정적으로 기계 검사할 수 있는 7가지만 옵트인·경고 전용으로 흡수했다. 새 MCP 도구 없음(55개 유지), 결정적(LLM 0회), 선언/문맥이 없으면 `checks[name] == "skipped"` + `unexecuted[]`에 `{check, status: "skipped", unexecuted_reason}`을 명시한다 — 옛 프롬프트에 거짓 경고도, 조용한 거짓 통과도 없다. 프롬프트 텍스트 프록시 판정이며 생성기가 실제로 그린 그림을 판정하지 않는다(`[원문]` 기반 — 생성기 강제 아님).

| 체크 | 옵트인(카드/옵션) | 규칙(warning) | 잡는 것 |
|---|---|---|---|
| `no_prior_take_frame_ref` | `model_mode` (`seedance_multi_dna` \| `flow_i2v_chain`) | `clip_prior_take_frame_ref` | Seedance 멀티-DNA 영화 컷에 콘티 스틸/다른 테이크 프레임 참조(`storyboard_still`·`reference_kind`·`refs`·`frame_chain`·prev-end `start_frame_ref`·프롬프트 문구) — 사용자가 요청(`allow_prior_take_frame: true`)하면 통과. `flow_i2v_chain`은 충돌 해소로 skipped |
| `camera_axis_side_and_geography` | `camera.axis_side` / `axis_side` · `geography_block` · `multi_shot_single_dialogue` | `clip_camera_axis_side_flip` / `clip_camera_axis_geography_missing` | 이웃 컷과 `axis_side`가 명시적 전환 없이 뒤집힘(카드 목록에서는 `prev_axis_side` 자동 전달) · 멀티샷 싱글/지리 블록에 screen-left·screen-right·camera side·main light 누락 |
| `realtime_no_slowmo_and_jump_beats` | `realtime_policy` · `slow_motion` · `jump_beat`/`is_jump` · `action_shot` · `beat`(jump) | `clip_jump_beat_incomplete` / `clip_realtime_policy_unstated` | 공중 높이/정점만 있고 crouch·push off·~1 s·bent-knee landing 누락 · `slow_motion: false`(또는 real-time 정책)인데 "Real time, no slow motion" 문구 없음. `slow_motion: true`/`intentional_slowmo`는 충돌 해소로 통과 |
| `negative_two_cast_tag_guard` | 프롬프트(상시 스캔, 트리거 엄격) | `clip_negative_two_cast_tag` | 한 문장에 부정(`no`·`never`·`don't`·`without`·`금지`·`말고`)과 `@Name` 캐스트 태그 2개 이상(첨부 태그 `@Image1`/`@Audio1` 제외). 0~1개("no text, no watermark")는 skipped |
| `no_music_extended_guard` | `audio_policy`(`no_music` · `music`/`bgm`) 또는 프롬프트 "no music" | `clip_no_music_underspecified` | "no music"만 요청하고 `riser`·`stinger`·`drone`·`bass hit` 배제 누락. `audio_policy: music`/`bgm`은 충돌 해소로 skipped |
| `unnamed_standin_guard` | `cast_tags` / `dna_tags` 선언 | `clip_unnamed_standin` | 이름·태그 없는 대역("a third man"·"another woman"·"a stranger"·"another guy"·"someone else") — 부정형·같은 절에서 `@Name`으로 태그된 경우 제외 |
| `call_budget_and_start_state_guard` | `call_shots`/`call_duration_s` · `call_kind` · `call_index` · `start_state` | `clip_call_budget_exceeded` / `clip_start_state_missing` | dialogue/props/contact 표시 컷 `gen_duration_s` 합계 > 7컷/20 s(repair 5컷/14 s, `edit_duration_s` 무시) · `call_index >= 2`인데 `[START STATE]`/`start_state` 없음 |

### unexecuted / skip 계약 (거짓 경고·거짓 통과 금지)

7종은 실행할 수 있는 문맥이 없으면 경고 대신 **명시적 미실행**을 낸다: `checks[name] == "skipped"`이고 결과의 `unexecuted[]`에 `{check, status: "skipped", unexecuted_reason, sub_check?, detail?}` 한 줄이 붙는다(예: 옛 카드 그대로면 7체크 모두 skipped + 이유 8줄 — call_budget은 `call_budget`/`start_state` 두 하위부로 나뉨).

| `unexecuted_reason` | 발생 조건 |
|---|---|
| `model_mode_undeclared` | `model_mode`가 없거나 `seedance_multi_dna`/`flow_i2v_chain`이 아닐 때 |
| `conflict_resolved_flow_i2v_chain` | `model_mode == flow_i2v_chain` (Flow 단일 I2V 체이닝 정상 → 충돌 해소, `rule_conflict_resolution`에 기록) |
| `camera_axis_undeclared` | `camera.axis_side`·`geography_block`·`multi_shot_single_dialogue` 모두 없을 때 |
| `motion_policy_undeclared` | action/jump 샷 선언도 `realtime_policy`/`slow_motion` 필드도 없을 때 |
| `fewer_than_two_cast_tags` | 부정 문장에 `@Name` 캐스트 태그가 2개 이상인 절이 없을 때(0개 포함) |
| `conflict_resolved_music_mode` | `audio_policy`가 `music`/`bgm` (MV·BGM 트랙 → 충돌 해소, `rule_conflict_resolution`에 기록) |
| `no_music_policy_undeclared` | `audio_policy: no_music`도, 프롬프트의 "no music"도 없을 때 |
| `cast_tags_undeclared` | `cast_tags`/`dna_tags`가 선언되지 않았을 때 |
| `call_metadata_undeclared` | `call_shots`/`call_duration_s` 등 콜 메타데이터가 없을 때 (`sub_check: call_budget`) |
| `call_index_undeclared` | `call_index`가 없을 때 (`sub_check: start_state`) |

### 규칙 충돌 해소 확장 (기존 `rule_conflict_resolution` 5종 + kolbo 5종 = 10종)

| # | 충돌 | 해소(돌파구) | 결과 |
|---|---|---|---|
| 6 | `no_prior_take_frame_ref`(Seedance 멀티-DNA) vs `frame_chain`/`end_frame_guard`(Flow 단일 I2V 체이닝) | `model_mode` 게이트 — `flow_i2v_chain`은 가드 skipped(`conflict_resolved_flow_i2v_chain`), `seedance_multi_dna`+체이닝은 DNA 참조 우선(체이닝 제거) | `notes[]` (+ 체이닝이면 가드 warning) |
| 7 | `no_music_extended_guard` vs MV/BGM 트랙(`audio_policy: music`/`bgm`) | 트랙이 사운드를 소유 → 가드 skipped(`conflict_resolved_music_mode`) | `notes[]` |
| 8 | `call_budget_and_start_state_guard` vs 빠른 MV 몽타주 | `edit_duration_s`는 예산에서 무시 — dialogue/props/contact 표시 컷의 `gen_duration_s`만 7컷/20 s(repair 5컷/14 s)로 셈, 짧은 컷은 편집 몫(`trim in post`) | `notes[]` |
| 9 | `realtime_no_slowmo_and_jump_beats` vs 의도한 슬로모션(`slow_motion: true`/`intentional_slowmo`) | 슬로모션이 그 비트의 의도면 실시간 문구를 요구하지 않고 가드 pass | `notes[]` |
| 10 | `camera_axis_side_and_geography` 축 뒤집힘 vs 명시적 전환(`axis_cross`/`transition`/문장) | 명시적 축 전환을 이름 붙이면 카메라 측 변경 허용 → 가드 pass | `notes[]` |

- **내보내는 상수**: `MODEL_MODE_SEEDANCE_MULTI_DNA`, `MODEL_MODE_FLOW_I2V_CHAIN`, `NO_MUSIC_EXCLUSIONS`, `CALL_BUDGET_NORMAL`, `CALL_BUDGET_REPAIR`, `UNEXECUTED_REASONS`.
- **테스트**: `tests/test_kolbo_failure_catalog_optin.py` — 7체크 통과·경고·모든 `unexecuted_reason` 경로·충돌 6~10 해소(`notes[]`)·override/off/strict·카드 목록 전파(`prev_axis_side`)·CLI·MCP 55툴 (84 tests).

## `review_output` — Flow 뒷단 사용법

Flow(또는 다른 생성기)에서 받은 프레임 경로와 `review_spec`을 넣으면 Framecheck 검수 + `human_review`를 돌려준다.

```python
result = P.review_output("flow_out/shot-wide-1.png", pack["review_spec"])

# 프레임 시퀀스(영상 시간축) + 추가 검사
result = P.review_output(
    ["flow_out/f01.png", "flow_out/f02.png", "flow_out/f03.png"],
    pack["review_spec"],
    extra_checks={"video_time": {"fps": 24}},
)
```

`review_spec`의 `checks`(또는 `extra_checks`)에 넣을 수 있는 키:
`palette`(tolerance/bits/top_n), `dimensions`(width/height/aspect), `contact`, `penetration`,
`formation`, `motion`, `label`(source+bbox), `drift`(source), `video_time`(fps, track_colour, …),
`vector_layers`(subject_colour, background_layers, camera_colour, declared_palette,
camera_direction, max_lag_frames, drift_threshold … — 2프레임 이상 필요),
`entity_time`(`{"freeze": {...}, "speed_contrast": {...}}` — 2프레임 이상 필요:
`freeze`: protagonist_colour, frozen_objects, freeze_window, release_index, camera_shift,
thresholds …; `speed_contrast`: protagonist_colour, other_colours, min_speed_ratio,
faster(protagonist|others|auto), declared_rates, camera_shift …).
모르는 키나 1프레임뿐인 `video_time`은 **버리지 않고 `skipped` + `human_review.items`에 기록**한다.

반환(`review-output/1`):

| 키 | 내용 |
|---|---|
| `checks` | 검사별 Framecheck 결과(verdict/1). `palette`·`dimensions`는 항상 수행 |
| `passed` / `verdict` | `"pass"` · `"review_failed"` · `"human_review"` |
| `failed_checks` | 실패 검사 목록 |
| `human_review` | `{required, items:[{check, reason}], always_human:[경계 문구]}` |
| `suggestions` | Framecheck `inverse_suggestions` (방향 힌트, 자동 재생성 아님) |
| `skipped` | 실행하지 못한 검사와 이유 |
| `trace_id` / `trace_schema` | 입력 `trace_id`(또는 spec의 trace_id) echo |

집계 규칙: 어느 검사라도 `human_review`(마스크 없음·모호 등)면 전체 `verdict`가 `human_review`이고 `passed=false`,
사람이 먼저 본다. 아니면 실패가 있을 때 `review_failed`, 모두 통과하면 `pass`.
`human_review.always_human`에는 "모델 준수 보장 아님 · 분위기/미학은 사람 · 마스크 프록시는 의미 인식 아님 · 재생성은 사람/에이전트 결정" 네 줄이 항상 들어간다.

## trace/1

| 필드 | 규칙 |
|---|---|
| `trace_id` | `<stage>:<slug>`를 `>`로 연결, 단계 순서 `beat → shot → dsl → frame → check`, slug `[a-z0-9_-]+`. Canvaslint `parse_trace_id`로 검증 |
| `content_hash` | Canvaslint 선언 본문 공백 정규화 후 sha256 앞 12 hex. Canvaslint·stillgen·테스트에서 **같은 값** 확인 |
| `skill_packs` | `{repo: 40-hex commit}` 12개. Canvaslint `KNOWN_SKILL_PACKS`(stillgen 포함)와 이름 일치, `skill_packs: repo@<40hex>, …` 줄로 export |

E2E 확인: `stillgen_compile` → `canvaslint_text` → `canvaslint_lint`가 **errors 0 / warnings 0 / issues 0**,
`stillgen`의 `content_hash`와 Canvaslint의 `content_hash`가 일치, `skill_packs` 12개 모두 Canvaslint `KNOWN_SKILL_PACKS`의 알려진 이름으로 `skill_packs_unknown` 없음.

## 테스트

```sh
cd work/film-pipeline-mcp
python3 tests/test_pipeline.py     # ALL PASS (87 tests), mcp 미설치면 서버 스모크 skip
python3 tests/test_clip_gate.py    # ALL PASS (129 tests)
python3 tests/test_video_audit.py  # ALL PASS (46 tests)
python3 tests/test_motion_qa.py    # ALL PASS (56 tests)
python3 tests/test_overlap_match.py  # ALL PASS (26 tests; 실파일럿 기준선은 파일 있을 때만)
python3 tests/test_hangul_visemes.py # ALL PASS (37 tests; 순수 표준 라이브러리, python3 -S 동작)
python3 tests/test_identity_gate.py # ALL PASS (32 tests; 합성 PNG/MP4 + full_v5 실기준선은 파일 있을 때만)
python3 tests/test_pregen_declaration.py   # ALL PASS (27 tests; Gate 5 누락·모호·범위 위반·시퀀스 연결·CLI)
python3 tests/test_reset_5shot_template.py # ALL PASS (15 tests; templates/reset_5shot_sequence.json PASS 검증 + 변이 차단)
python3 tests/test_model_profiles.py     # ALL PASS (36 tests; 5개 프로파일·위반 트리거·미지 모델·reset 템플릿 lite PASS·CLI·MCP enum)
python3 tests/test_action_physics.py    # ALL PASS (68 tests; 체중·반작용·전이 빈칸·무기×공간·스텝 + 손 접촉/기계 상태 가드·옵트인 호환·CLI·MCP)
python3 tests/test_transition_keyframe_split.py # ALL PASS (44 tests; #0.7 A→B→C 분할·드리프트 경고·6면 턴어라운드·옵트인 skipped·오버라이드·CLI·MCP)
python3 tests/test_ref_identity_repair_optin.py # ALL PASS (49 tests; 2026-12-31 옵트인 3종 — reference_sheet_leak_guard·identity_marker_floor·repair_3line_contract + diagnose_frame_drift)
python3 tests/test_deepdive_9tips_optin.py # ALL PASS (70 tests; 2026-12-31 옵트인 @DeepDive_KR 9원칙 5종 + 규칙 충돌 해소 5종)
python3 tests/test_kolbo_failure_catalog_optin.py # ALL PASS (84 tests; 2026-12-31 옵트인 kolbo failure-catalog 7종 + 충돌 해소 6~10)
sh scripts/run_tests.sh            # 전체 tests/test_*.py 자동 발견 실행 — 18 files · 927 tests
# mcp 설치 환경에서는 서버 도구 55개·리소스·outputSchema 스모크 포함
# CI: ci/test.yml 3스텝(checkout → Python 3.11/3.12 setup → sh scripts/run_tests.sh) — workflows 권한 부족으로 적용 대기, ci/README.md 참고
#     기존 워크플로는 ffmpeg·12개 레포 vendor 클론 후 4개 스위트만 실행; run_tests.sh 는 18개·927 tests 전체
```

포함 범위: 12개 레포 로드(engine.py 충돌 분리), 커밋 핀, 스킬 인덱스 78(디스크 SKILL.md에서 파생 — 하드코딩 없음)·필터·조회,
단일 디코드 패스(아래 H-3 절),
컴팩트 기본 출력(`full=True` 동치)·`fix`/`did_you_mean`·`pre_gen_check`/`post_gen_check` 2단 게이트(블랙프레임·ffprobe 길이·무음),
Canvaslint/Stillframe 래퍼, **stillgen→Canvaslint warning 0 E2E**(stillgen 팩 단독 lint 포함),
`prepare_shot`(프롬프트·팔레트·review_spec·trace/1·content_hash·skill_packs·vector_layers·entity_time·blocking 임베드),
`review_output`(통과·팔레트 불일치·마스크 없음 `human_review`·video_time 깜빡임·vector_layers 프록시·entity_time 동결/가속 프록시·미지 검사),
choreo 세션 격리·롤백·스냅샷·export·compile, 벡터 층 래퍼(프리셋·린트·평가·컴파일·이중 계산), entity_time 타임라인/가속 컴파일·프록시,
action_blocking 래퍼(산문 린트·구조 선언 린트·컴파일·prepare_shot blocking 연계),
beat trim & I2V anchor(prepare_shot `start_frame`/`character_refs`/`beat_window`/`require_i2v`
경고·오류·`require_i2v`·timeline 추천 구간 채택·Canvaslint `i2v_*` 래퍼·새 directingskill 2종 인덱스),
`post_edit_concat`/`trim_beat_clips`(커맨드 생성·별칭·경계 경고·`ValueError` 검증·실제 ffmpeg 트림/배속/
오디오 `anullsrc` 보정/무음 합치기·ffmpeg 누락 오류),
MCP 서버 `outputSchema`·도구 호출·`skill://` 리소스.

## 정직한 한계

- **Flow·생성 모델을 호출하지 않는다.** 프롬프트/스펙을 만들어 주고 픽셀을 재는 것까지다. 모델이 선언을 따르는지는 보장·측정하지 않는다.
- 모든 검수는 **선언 일관성 / 색 마스크 프록시** 한계까지다. 분위기·감정·상징·미학·구도 의도는 `human_review`.
- **자동 재생성 루프가 없다.** `review_output.suggestions`는 방향 힌트이며 사람/에이전트가 적용한다.
- Framecheck 임계값(팔레트 0.15, 치수 0.01, 색 마스크 32 등)과 Stillframe/stillgen/choreo의 수치 기본값은 전부 **가정값**이다. 결과의 `*_basis` 표기를 확인하고 조정하라.
- OCR은 외부 `tesseract`가 있어야 동작한다(없으면 `available:false`, 텍스트를 지어내지 않음). `video_extract`는 ffmpeg 대신 PPM/PGM 입력을 받는다.
- 상류 12개 레포는 PolyForm Noncommercial 1.0.0 라이선스다(상업 이용은 K-Prompt 구매 영수증 + 저작권자 서면 허가 전제). 이 통합 서버는 해당 라이선스를 바꾸지 않는 얇은 접착이며, 이 저장소 자체에는 별도 라이선스 파일을 두지 않았다(공개 소스이지만 상류 라이선스는 그대로).
- `motion_qa.py`의 모션 QA 지표는 MIT 라이선스인 `ayase0307/h3-combat-impact`(Copyright (c) 2026 ayase0307)에서 이식했다 — 모듈 헤더·`ATTRIBUTION`·README·도구 설명에 저작권 표기를 유지한다. 모션 곡선은 **화면 변화** 프록시(피사체 운동 아님)이고 `footplant_slide`는 휴리스틱이다.
- **`model_profiles.json` 수치는 증거 상태와 함께 읽어라** — `veo-3.1-lite`만 measured/reviewed(2026 리뷰 + BiBi 12/23 랩 테스트), `veo-3.1-fast`/`veo-3.1-full`은 리뷰·벤더 주장 기반(reviewed, not lab-measured), `muse-video`는 underlying model 미공개·대부분 미검증(conservative baseline, `unverified_vendor_cap` — 10s 클립 1건만 관찰, 실패모드 8종 관찰 — 5종은 생성기 미확인 경계 60s MV 컷), `generic`은 측정 모델이 아닌 보수적 기본값. `model_fit_check`의 pass는 **그 프로파일 한도 안에 들어온다는 선언 검사**일 뿐 모델 준수·화질 판정이 아니다.
- **깃 게이트가 못 고치는 것 (2026-12-27, 경계 60s MV 컷 검수)** — 텍스트 프롬프트·`choreo`·비짐 힌트는 모델의 픽셀 합성을 이기지 못한다: ① 손목이 회전하는 손·문손잡이·맞잡은 손의 좌우 반전은 `start_frame`+`end_frame` 스틸 2장 또는 손목 회전 프레임을 건너뛰는 점프 컷으로만 피한다 ② 노래 클로즈업 립싱크는 텍스트 비짐으로 안 맞는다 — **오디오 구동 후처리 립싱크** 또는 클로즈업 가창 컷 축소 ③ 문 열림→닫힘 같은 기계 상태 역전은 `mechanism_type` + 단방향 잠금 + `start_frame`/`end_frame` 선언으로 줄이고, 생성 후엔 **썸네일이 아니라 풀해상도 크롭**으로 손·문 프레임을 검수한다. 게이트의 pass는 선언 일관성 판정일 뿐 픽셀 보장이 아니다.
- **"light bloom" 같은 공통 접미 주의** — `clip_gate`의 지시 하드 게이트 `clip_unmotivated_vfx_blocked`는 `bloom`/`glow`/`flare` 같은 VFX 토큰을 3필드 시나리오 계약(`vfx_purpose`+`vfx_source`+`vfx_target`) 없이 쓰면 차단한다. 광원 사유가 없으면 접미에서 빼고, 정당한 광원(예: 창가 역광)이면 계약 3필드로 명시한다.
- **#0.7 중간 키프레임 분할·턴어라운드 게이트의 한계 (2026-12-28)** — `mid_transition_keyframe_split`·`frame_chaining_drift_risk`·`turnaround_in_video_prompt`는 **선언·텍스트 린트**로, 전환을 못 잡아주는 게 아니라 모델이 A→B→C 스틸을 실제로 따르는지는 보장하지 않는다. 텍스트 전환 감지(옵션)는 휴리스틱(`opens…closes`, `right hand -> left hand`, `90° … returns`, `교대/왕복`, 화살표 체인)이며, 옵트인 밖에서는 새 검사 3종이 모두 `skipped`로 기존 결과를 바꾸지 않는다. 6면 턴어라운드도 이미지 모델에서 픽셀 앵커 시트로 뽑아 `start_frame`으로 꽂아야 효력이 있다.

## 파일 구조

```
work/film-pipeline-mcp/
├── pyproject.toml        # mcp>=2.3.0, Pillow, film-pipeline-mcp = server:main
├── requirements.txt
├── README.md
├── .gitignore            # vendor/, .venv/, __pycache__/
├── loader.py             # 12개 레포 탐색 + spec_from_file_location 고유 로드 + 커밋 핀
├── skills_index.py       # 7팩 SKILL.md 인덱스 (skills_index / skill_get)
├── pipeline.py           # 오케스트레이션+래퍼 (mcp 미설치에서도 import·실행·테스트)
├── clip_gate.py          # 생성 전 클립 카드 린트/게이트 (순수 표준 라이브러리, clip-gate/1)
├── video_audit.py        # 생성 후 렌더 감사 (표준 라이브러리+ffmpeg/ffprobe CLI, video-audit/1)
├── motion_qa.py          # 모션 QA — h3-combat-impact(MIT) 이식: 24fps 모션 곡선·정체/개장/저활동/피크·발 미끄러짐 휴리스틱·선예도·접합 dead seam (motion-qa/1, motion-qa-seam/1)
├── overlap_match.py      # 핸들 겹침 물리 매칭 — 시드 추출(-overlap_s)·착지 프레임 탐색(visual/edge/bg_shift/LK 모션) (overlap-match/1, overlap-seed/1)
├── hangul_visemes.py     # 한글 자모→물리 입모양 비짐: 오음·개구도/원순도 매핑·이중모음 전이·ㅁ/ㅂ/ㅃ/ㅍ 폐쇄 앵커·옛한글(ㅸㆄㅱㅿㆆㆍㆎ)·비정박 syllable_timings+속도 태그·영어 전용 프롬프트 힌트 (hangul-visemes/1, hangul-viseme-prompt/1)
├── identity_gate.py      # #0.1 CHARACTER_ID_LOCK 하드 게이트 — 오버랩 체인 깊이(max_chain=2)·cast-manifest/1 등록·앵커 대조(palette/hue/style/skin-tone/skin-coverage + 컷 내부 드리프트) (identity-gate/1, identity-signature/1)
├── model_profiles.py     # 모델별 능력 프로파일 적합성 검사 model_fit_check (순수 표준 라이브러리, model-fit/1) + CLI
├── model_profiles.json   # 모델 프로파일 단일 소스 — veo-3.1-lite / veo-3.1-fast / veo-3.1-full / muse-video / generic (증거 상태·observed·known_failure_modes 포함)
├── action_physics.py     # #0.4 ACTION_PHYSICS 전투·체술 물리 게이트 — 체중 이동·반작용·전이 빈칸·무기×공간·스텝/피벗 + 손 접촉 handedness·기계 상태 잠금 (action-physics/1) + CLI
├── verify.py             # 컴팩트 verdict·fix·did-you-mean·블랙프레임/ffprobe 파일 게이트
├── server.py             # MCPServer("film-pipeline") stdio, 도구 55개 + skill:// 리소스
├── scripts/
│   ├── clone_repos.sh    # 12개 공개 레포 → vendor/<repo> shallow clone
│   └── run_tests.sh      # tests/test_*.py 자동 발견·전체 스위트 실행 (CI 3번째 스텝)
├── templates/
│   ├── anime_action_skeleton.md         # 참고용 액션 프롬프트 뼈대 — Style→image_N 잠금→CAMERA LAW→SPEED RAMP→[0–Xs] 샷리스트→마무리 규칙 + 수율 경고(25× 버림, #0.5와 짝)
│   ├── reset_5shot_sequence.json        # 2027-01-21 23:22 Flow 리셋용 5컷 스타터 (Gate 2~5 PASS)
│   ├── reset_5shot_cast_manifest.json   # 그 템플릿의 cast-manifest/1 (cast_1·cast_4)
│   ├── take_ledger.json                 # 컷·테이크별 검수 원장 예시 스키마 take-ledger/1 (KEEP|CHECK|revise + note, 같은 review 블록을 카드에 부착)
│   └── style_rules_sky_sea_mucha.md     # 2026-12-31 옵트인 시각 스타일·구도 레퍼런스 규칙 2종 — 하늘·구름·바다 3원칙 + 무하 순환 시선 구도(원문·영문 조항·선언 예)
└── tests/
    ├── test_pipeline.py  # 87 tests (mcp 설치 시 서버 스모크 포함)
    ├── test_clip_gate.py # 129 tests — 카드 린트 + 지시 하드 게이트(Gates 2/3/4) (표준 라이브러리만, python3 -S 동작)
    ├── test_video_audit.py # video_audit 단위·합성 클립·실영상 기준선 테스트
    ├── test_motion_qa.py # motion_qa 단위·합성 클립·실영상 1.0×/2.0× 벤치마크·MCP 스모크 테스트
    ├── test_overlap_match.py # overlap_match 점수 함수·합성 겹침/반전/불일치 클립·실파일럿 기준선·MCP 스모크
    ├── test_hangul_visemes.py # hangul_visemes 분해·오음/모음 매핑·앵커·옛한글·비정박 타이밍·영어 전용 힌트·CLI·MCP 스모크
    ├── test_identity_gate.py # identity_gate 오버랩 체인·cast 등록·시그니처 비교(합성 PNG/MP4)·full_v5 실기준선·CLI·MCP 스모크
    ├── test_pregen_declaration.py # Gate 5 누락/모호/범위 위반·handle_overlap↔시드 모순·check_clip_cards 중복 방지·CLI (27 tests)
    ├── test_reset_5shot_template.py # reset_5shot_sequence.json PASS 검증 + 변이 차단 + 비짐 힌트 (15 tests)
    ├── test_model_profiles.py # 모델 프로파일 5종·증거 상태·위반 트리거·미지 모델 fail-closed·reset 템플릿 lite PASS·CLI·MCP enum (36 tests)
    ├── test_action_physics.py # #0.4 물리 5차원·손 접촉/기계 상태 가드·옵트인 호환·strict·CLI·clip_gate subcommand·MCP (68 tests)
    ├── test_transition_keyframe_split.py # #0.7 A→B→C 중간 키프레임 분할·frame_chaining_drift_risk·turnaround_in_video_prompt·옵트인 skipped·오버라이드·CLI·MCP (44 tests)
    ├── test_motion_review_lang_optin.py # 2026-12-29 옵트인 3종: motion_breakdown·take_review·language_declaration·컴파일 헬퍼·미선언 skipped·CLI·MCP 55툴
    ├── test_style_rules_optin.py # 2026-12-31 옵트인 레퍼런스 2종: sky_cloud_sea_gradient(하늘·구름·바다 3원칙)·mucha_closed_loop_gaze(무하 순환 시선 구도)·원문 통과·누락/상충/시선 이탈 warning·부정형 예외·CLI·MCP 55툴 (32 tests)
    ├── test_ref_identity_repair_optin.py # 2026-12-31 옵트인 레퍼런스 누출·식별점·수리 3줄 3종: reference_sheet_leak_guard(설정화 누출 차단+hdr 헬퍼)·identity_marker_floor(식별점 하한+강성 변형)·repair_3line_contract(keep/fix/pass_criterion)·diagnose_frame_drift 라우팅·미선언 skipped·CLI·MCP 55툴 (49 tests)
    ├── test_deepdive_9tips_optin.py # 2026-12-31 옵트인 @DeepDive_KR 9원칙 5종: end_frame_guard·camera_facing_gaze_guard·single_color_light_bleed_guard·handoff_and_obstacle_side_guard·multishot_min_duration_and_carryover + 규칙 충돌 해소 5종(rule_conflict_resolution·notes[])·미선언 skipped·CLI·MCP 55툴 (70 tests)
    ├── test_kolbo_failure_catalog_optin.py # 2026-12-31 옵트인 kolbo failure-catalog 7종(MIT Zoharvan12/kolbo-skills): no_prior_take_frame_ref·camera_axis_side_and_geography·realtime_no_slowmo_and_jump_beats·negative_two_cast_tag_guard·no_music_extended_guard·unnamed_standin_guard·call_budget_and_start_state_guard + unexecuted[] 이유 10종·충돌 해소 6~10·CLI·MCP 55툴 (84 tests)
    └── test_stitch_previz_optin.py # 2026-12-29 옵트인 경고 2종: stitch_frame_stability(동작 이음 발 뜬 프레임)·previz_proxies(유체·입자 도형 프록시)·[가설/힌트] 출처·미선언 skipped·CLI·MCP 55툴
```
