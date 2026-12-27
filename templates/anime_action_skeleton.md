# Anime Action Prompt Skeleton — "The Red Gate" 방식 (참고 템플릿)

> **출처**: Higgsfield Anime Studio "The Red Gate" 제작 브레이크다운 (2026-12-27 공유 `[#79407]` · 승인 `[#79412]`).
> **검증본이 아니라 참고 뼈대다** — `reset_5shot_sequence.json`처럼 0cr 게이트 PASS를 받은 파일이 아니다. 크레딧을 쓰기 전에 아래 경고부터 읽는다.

## ⚠️ 정직한 크레딧·수율 경고 (먼저 읽기)

- **원 사례 수치**: 테이크 **116개**(짧은 씬 6–14초 84개 + 45초 파트 32개) = 생성 영상 **2,308초(38분 28초)** → 건진 결과물 **약 90초**(45초 파트 2개).
  → **수율 ≈ 3.9% · 버림 ≈ 25배**. 도구 홍보 스레드의 숫자 그대로다.
- **45초 롱테이크 가챠를 Flow 유료 크레딧으로 그대로 따라 하지 않는다.** 이 뼈대는 **`#0.5 3D_VS_2D_SPLIT`**과 짝으로만 쓴다:
  - 컷은 **1.0–2.5초**로 유지 (`#0.5 Tier 1`)
  - 손·문·근접전은 **`start_frame` + `end_frame`** 스틸 2장으로 잠근다
  - 손목 회전(handedness flip)·문 힌지(열림↔닫힘) 같은 상태 전환은 2D 모델에 맡기지 말고 **점프 컷**(`split_cut: true`)으로 건너뛴다
- **모델 길이 상한**: `model_fit_check` 기준 `veo-3.1-lite`·`fast`·`full`·`generic`은 컷 최대 **8초**(`model_duration_exceeded`), `muse-video` **10초**. 45초 프롬프트를 한 클립에 넣으면 error다 — 아래 `[0–Xs]` 샷 리스트는 **시퀀스 설계도**이고, 실제 생성은 컷별 카드로 쪼갠다.
- **프롬프트 길이 상한**: `veo-3.1-lite`는 **60단어**(`model_prompt_overloaded`). 원문 레퍼런스 프롬프트(파트1 850단어·파트2 729단어)는 통째로 붙여넣지 말고 컷 하나에 한 비트만 남긴다.

## 1. 프롬프트 스켈레톤 순서 (그대로 복사해 빈칸 채우기)

`Style → Characters & Locations (image_1..N + 반복 텍스트 잠금) → CAMERA LAW → SPEED RAMP → Timed Shot List ([0–Xs]) → Closing Rules`

```
STYLE: Full-colour <ERA> <GENRE> TV anime, hand-drawn 2D, thin sharp lineart, flat cel colour with one hard shadow tone, painted backgrounds, <PALETTE: deep blue-black night lit by orange fire>, fine film grain. Fight animation in the sakuga manner: smear frames, speed lines, impact frames, sparks and embers. <16:9>.

CHARACTERS & LOCATIONS: image_1 is <NAME>, a <AGE>-year-old <ROLE>: same face, hair and <OUTFIT>; <TONIGHT'S STATE: scorched, soot on cheek>, <WEAPON/PROP at left hip>, <SIGNATURE PROP>. image_2 is <NAME>, <ROLE>, <OUTFIT>. image_3 is <ANTAGONIST>: <BODY, HAIR, EYES, WEAPON>. image_4 is <LOCATION 1: shrine courtyard with the red torii gate and the burning main hall>. image_5 is <LOCATION 2: red plank wall of the side building>. image_6 is <LOCATION 3: summer river>.

CAMERA LAW for the whole clip: restless handheld camera from the first frame to the last, never static, never a smooth glide. It runs with the fighters, whip-pans with every change of initiative, crash-zooms into blades and faces, drops low to the paving for kicks and slides, pulls back before a throw or a jump so the landing is visible, and kicks sideways after every hit before it finds the blade or the face again.

SPEED RAMP on every strike: the motion drops into deep slow motion for a blink just before contact, then snaps to faster-than-real-time on the impact frame.

[0–<X> s] <SHOT 1: framing · action · camera move · dialogue 「…」>. Each hit lands on a white impact frame.
[<X>–<Y> s] <SHOT 2: …>.
[<Y>–<Z> s] <SHOT 3: …>.

CLOSING RULES: All speech is in <Japanese>, spoken on screen by the characters. No subtitles, no captions, no on-screen text, no logos. Blood is shown as red anime blood. <NAME>, <NAME> and <ANTAGONIST> keep the same design in every shot.
```

### 절별 한국어 해설

| 순서 | 절 | 적는 것 | 메모 |
|---|---|---|---|
| ① | **Style** | 작화 시대·장르·선·채색·배경·팔레트·필름 그레인·작화 방식(smear frames, speed lines, impact frames, sparks and embers)·화면비 | 팔레트("deep blue-black night lit by orange fire")를 숫자 느낌으로 못 박는다 |
| ② | **Characters & Locations** | `image_N` 번호와 인물·장소를 1:1로 묶고, 외형 고정 문구를 **프롬프트마다 똑같이 다시 쓴다** | 이 필름의 캐스트: `image_1` Ren(검객) · `image_2` Yuki(동생) · `image_3` 그림자 악마 · `image_4` 신사 마당 · `image_5` 붉은 판벽 · `image_6` 여름 강 |
| ③ | **CAMERA LAW** | 클립 전체에 걸리는 카메라 법칙 한 문단 — 정적 금지, 이니셔티브 교체 때 휩팬, 칼·얼굴 크래시 줌, 발차기·슬라이드 때 낮게, 던지기·점프 전엔 뒤로 빠져 착지가 보이게, 타격 뒤 옆으로 킥 | 매 컷 프롬프트가 아니라 **전역 선언**으로 최상단에 |
| ④ | **SPEED RAMP** | 모든 타격에: 접촉 직전 눈깜짝만큼 깊은 슬로모션 → 임팩트 프레임에서 실시간보다 빠르게 스냅 | 임팩트 프레임은 흰 프레임("white impact frame")으로 명시 |
| ⑤ | **Timed Shot List** | `[0–Xs]` 초 단위로 샷마다 프레이밍·동작·카메라·대사를 적는다 | 원 사례는 0.5초 단위 타이밍. 대사는 `「…」` 안에 원어로 |
| ⑥ | **Closing Rules** | 말은 화면 안에서 캐릭터가 <언어>로 말함 · 자막/캡션/화면 텍스트/로고 없음 · 피는 빨간 애니메 피 · 전 샷 동일 디자인 | 매 프롬프트 끝에 똑같이 반복한다 |

## 2. 챙길 액션 기법 4개

1. **전역 `CAMERA LAW` — 쉬지 않는 핸드헬드**
   - "restless handheld camera from the first frame to the last, never static, never a smooth glide"
   - 이니셔티브가 바뀔 때마다 **whip-pan**, 칼·얼굴로 **crash-zoom**, 발차기·슬라이드 때는 **바닥까지 낮게**, 던지기·점프 전엔 **뒤로 빠져 착지 프레임을 살리고**, 모든 타격 뒤엔 **옆으로 킥**한 다음 다시 칼·얼굴을 찾는다.
   - 컷마다 카메라를 새로 고민하지 않고 이 한 문단을 프롬프트 앞머리에 박아 둔다.

2. **모든 타격에 `SPEED RAMP`**
   - "the motion drops into deep slow motion for a blink just before contact, then snaps to faster-than-real-time on the impact frame"
   - 타격이 닿는 순간만 **흰 임팩트 프레임**(white impact frame)으로 끊는다. 체술·검격의 무게가 여기서 생긴다.

3. **`image_N` 참조 + 텍스트 이중 잠금 (매 프롬프트 반복)**
   - 레퍼런스 이미지만으로 부족하고, 문장으로도 외형을 잠그고 **모든 프롬프트에 그대로 다시 쓴다**:
     > "image_1 is Ren, a 19-year-old swordswoman: same face, hair and dark navy haori over black hakama; tonight the haori is scorched, soot on her cheek, a katana in a black scabbard at her left hip, a thin red braided cord with one small brass bell on her right wrist."
   - 마지막 줄에 "Ren, Yuki and the demon keep the same design in every shot."을 붙인다. 이걸 빼면 클립마다 얼굴이 바뀐다(원문 저자 증언).

4. **감정 프레이밍 — `grief edit` (오프닝 비트를 클라이맥스에서 거울처럼 반복)**
   - 파트1 `[0–6s]`에서 Ren의 슬픔(찢어진 얼굴·소매에 번진 눈물·떨리는 입술로 칼을 밀어 넣는 클로즈업)을 잡아 두고,
   - 파트2 `[32–38s]`에서 **같은 찌르기 동작을 풀스피드로** 되풀이하며 열었던 슬픔 클로즈업을 다시 붙인다. 구조는 `도입(슬픔) → 회상(약속) → 전투 → 같은 슬픔으로 마무리`.
   - 최종본의 순서: 짧은 씬 6개(각 6–14초)로 스케치 → 45초 파트 2개로 합침 → CAMERA LAW 전투로 재작성 → grief edit. 언어·화면비도 단계적으로 바꿨다(러시아어·9:16 → 일본어·16:9).

## 3. film-pipeline-mcp 게이트에 옮길 때

| 레드 게이트 문장 | 우리 게이트·필드 | 주의 |
|---|---|---|
| `CAMERA LAW` 한 문단 | 컷별 `shot_purpose`·`camera_intent`에 카메라 이동을 명시 | 정면 bust 2연속(`repeated_front_bust_angle`)·정적 토킹헤드(`static_talking_head_loop`) 금지 |
| `SPEED RAMP on every strike` | `speed_ramp_effect: true` + `playback_speed_x` 1.0–1.35 | `#0.5 ACTION_SPEED_NATURAL` — 램프·의도 대비는 `global_fast_forward_excessive`·`speed_jump_cliff` 면제, 1.0× 미만은 `intentional_slowmo: true` |
| `image_N` + "same design in every shot" | `cast_id` + `cast-manifest/1` `anchor_path` + `entity_lock` | `#0.1 CHARACTER_ID_LOCK`·`#0 WORLD_LOCK` — 오버랩 체인 최대 2연속 |
| `[0–45s]` 타임드 샷 리스트 | 컷당 8초 이하(veo lite)·권장 1.0–2.5초 | `model_fit_check` `model_duration_exceeded` |
| 타격마다 체중·스텝 문장 | `action_physics` 5차원(`weight_transfer`·`recoil_reaction`·`transition_gap`·`weapon_space_fit`·`footwork_pivot`) | `#0.4 ACTION_PHYSICS` — 체중 이동·반작용·전이 간격·무기×공간·풋워크 |
| 문손잡이·맞잡은 손 접촉 | `start_frame` + `end_frame`, 또는 `split_cut: true` | `action_hand_contact_needs_end_frame` |
| `white impact frame`·불꽃·피 | `vfx_purpose` + `vfx_source` + `vfx_target` 3필드 계약 | `vfx_purpose_gate` — 표면 VFX는 3D 표면 결속 문구도(`vfx_unbound_surface`) |
| `No subtitles, no captions, no on-screen text` | 시각 프롬프트에 날 한글·캐릭터 이름 라벨 금지 | `raw_hangul_in_visual_prompt`·`character_name_label_risk` |
| 60단어 상한(veo-3.1-lite) | 컷 하나에 한 비트만 — 전역 문단은 시퀀스 문서에 두고 컷 프롬프트엔 필요한 조각만 | `model_prompt_overloaded` |

## 4. 쓰는 순서 (원 사례 순서 그대로)

1. **생성 전에 이야기를 끝낸다** — 캐릭터 생성보다 먼저 0.5초 단위 샷 리스트가 붙은 짧은 씬들로 스케치.
2. **캐릭터·장소를 먼저 잠그고 생성** — `cast-manifest/1` + `image_1..N` 레퍼런스.
3. **컷별 카드로 쪼개고 0cr 게이트 통과** — `clip_gate_check`(directing+pregen)·`identity_gate_check`·`action_physics_check`·`model_fit_check`.
4. **유료 생성은 짧은 컷으로, 버림을 전제로** — 원 사례 수율 3.9%를 예산에 미리 반영한다.
5. **마지막에 감정 비트로 수미상관** — 오프닝 비트를 클라이맥스에서 반복.
