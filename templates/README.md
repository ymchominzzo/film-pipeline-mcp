# templates/ — 생성 전 하드 게이트를 통과한 시작점

| 파일 | 용도 |
|---|---|
| `reset_5shot_sequence.json` | **2027-01-21 23:22 KST Flow 리셋 직후 바로 쏘는 5컷(50cr) 스타터 시퀀스** — Gate 2~5 PASS 검증본 |
| `reset_5shot_cast_manifest.json` | 위 시퀀스의 `cast-manifest/1` (`cast_1`·`cast_4`, 실제 v5 앵커 파일은 `anchors/`에 복사하거나 `anchor_path`를 바꾼다) |
| `take_ledger.json` | 컷·테이크별 검수 원장 예시 스키마 `take-ledger/1` — `{cut_id, take, trace_id, verdict(KEEP\|CHECK\|revise), note}`. 같은 `review` 블록을 컷 카드에 붙이면 `clip_gate`의 옵트인 `take_review` 검사가 돈다 |
| `style_rules_sky_sea_mucha.md` | 2026-12-31 옵트인 시각 연출 레퍼런스 규칙 2종 — `sky_cloud_sea_gradient`(하늘·구름·바다 3원칙) · `mucha_closed_loop_gaze`(무하 순환 시선 구도 ①→②→③→④(얼굴)→⑤→①). 원문·영문 조항·옵트인 선언 예 |

## 쓰는 법

1. `reset_5shot_sequence.json`을 복사해 새 프로젝트의 `cut_plan.json`으로 쓰고, 각 컷의 `prompt`·`cast_id`·`entity_lock`·앵커 경로를 새 곡/장면에 맞춘다.
2. 생성(유료) 전에 0cr 게이트를 통과시킨다:

   ```sh
   python3 clip_gate.py sequence templates/reset_5shot_sequence.json --pregen
   python3 identity_gate.py manifest --manifest templates/reset_5shot_cast_manifest.json --cuts templates/reset_5shot_sequence.json
   python3 tests/test_reset_5shot_template.py
   ```

3. 다섯 필드를 **빈 값·자리표시자 없이** 다 적어야 통과한다 (`tbd` / `n/a` / `none` / `any` / `없음` / `미정` / 맨 `true` 금지):

   | 필드 | 적는 법 |
   |---|---|
   | `shot_purpose` | 이 컷이 존재하는 이유 한 문장 (3단어 이상) |
   | `entity_lock` | 잠긴 세계 앵커 — `prev_end_frame:<컷>` / `anchor:<파일>` / `{anchor, entities, world_anchor}` |
   | `appearance_prop_flow` | `{mode: cumulative_damage, changes: [...]}` / `{mode: intentional_transform, changes: [...]}` / `{mode: unchanged}` |
   | `playback_speed_x` | 숫자 1.0–1.35× (기본 1.25–1.30×). 1.0× 미만은 `intentional_slowmo: true`, 1.35× 초과는 `intentional_fast_forward`/`speed_ramp_effect` |
   | `handle_overlap` | `false`(앵커 컷) 또는 `{enabled: true, overlap_s: 2.0–3.0, in_s, k: 1.0, match_mode: hard_cut_at_match\|angle_cut_or_whip_fallback, seed_from}` |

4. 오버랩은 **최대 2연속**까지만(`r02→r03`), 그다음 컷은 반드시 정본 앵커로 리셋(`r04`). 3연속부터 `identity_gate`가 `overlap_chain_too_deep`로 차단한다.
5. 노래 컷(`r03`)은 한글 가사를 `lyric`에만 두고, 시각 프롬프트에는 `hangul_visemes.build_viseme_prompt_hint(...)`의 ASCII 입모양 묘사만 넣는다. `syllable_timings`(비정박)도 함께 선언한다.

## 검증 결과 (2026-12-27)

- `clip_gate_check(cuts, options={"directing_gates": true, "pregen_declaration": true})` → **passed=true**, errors 0 (warnings 5 = `start_frame_anchors_checked` 안내만, overrides 4 = 오버랩/앵커 리셋 seam)
- `identity_gate_check(cuts, manifest)` → **passed=true**, errors 0, 오버랩 체인 최대 깊이 2, 5/5 `cast_id` 등록
- `pregen_declaration_check` → **passed=true**, 다섯 필드 모두 pass
