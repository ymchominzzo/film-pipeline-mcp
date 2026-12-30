# 시각 연출 레퍼런스 규칙 2종 (2026-12-31) — 옵트인 참고 규칙

> 출처: 영민 님 제공 레퍼런스 2건(2026-12-31 — 영상 레퍼런스 1건 + 무하 이미지 레퍼런스 1건)과 사용자 원문.
> 성격: **옵트인·경고 전용 참고 규칙** — 모든 씬이 바다 풍경이나 무하 구도가 아니므로 하드 게이트가 아니다.
> `clip_gate_check`의 `sky_cloud_sea_gradient` · `mucha_closed_loop_gaze` 검사는 카드(또는 options)에 해당 규칙을 선언했을 때만 돈다. 미선언 카드는 `skipped`.

## 1. sky_cloud_sea_gradient — 하늘·구름·바다 3원칙 (사용자 원문)

> 이런 스타일의 영상은 다음 몇 가지만 주의하면 바보라도 완벽하게 만들 수 있다:
> 1. 하늘은 세로 방향으로 뚜렷한 변화가 있고, 채도는 높음에서 낮음으로, 명도는 낮음에서 높음으로 변한다.
> 2. 구름의 외곽선은 선명하고, 내부는 부드러우며, 배경은 매끄럽다.
> 3. 청록색 그라데이션의 바다 표면에는 가느다란 은빛 반짝임이 일렁인다.

### 프롬프트에 붙여 쓰는 영문 조항 (`compile_sky_cloud_sea_clause()`)

```
Sky: a clear vertical gradient — saturation high at the top and low at the horizon, brightness dark at the top and brightening toward the horizon. Clouds: crisp, defined outer outlines with soft interiors against a smooth sky background. Sea: a teal gradient surface with thin silver sparkles shimmering across it.
```

### 옵트인 방법

- 카드: `"sky_cloud_sea_gradient": true` (또는 `sky_cloud_sea` · `sky_sea_gradient`, 문자열/`{enabled: true}`)
- 카드 목록: `"style_rules": ["sky_cloud_sea_gradient"]` · `style_rule` · `style_preset`
- options: `{"sky_cloud_sea_gradient": true}` / CLI `--sky-cloud-sea`

### 경고

| rule | 조건 |
|---|---|
| `clip_sky_cloud_sea_gradient_missing` | prompt(+`style`·`background`·`sky` 노트)에 세 원칙 중 빠진 것 — `missing_elements` + `rewrite_hint` |
| `clip_sky_cloud_sea_gradient_conflict` | `flat/uniform/solid blue sky`·`cloudless sky`·`no clouds`·`단색 하늘`·`구름 없는 하늘` 같은 상충 표현 — `conflict_phrase` + `rewrite_hint` |

## 2. mucha_closed_loop_gaze — 무하 순환 시선 구도 (사용자 레퍼런스)

> 시선이 밖으로 새면 좋은 그림도 금방 지나치기 쉬워요. 안에서 맴돌게 묶어 두면 더 오래 보게 돼요.
> 무하는 꽃과 줄기로 얼굴을 한 바퀴 감싸, 시선이 번호 순서대로 돌게 했어요. 구도 잡을 때 참고해 보세요.

- 시선 경로: `① → ② → ③ → ④(얼굴) → ⑤ → ①` **폐루프** — 프레임 밖으로 새지 않음.

### 프롬프트에 붙여 쓰는 영문 조항 (`compile_mucha_closed_loop_clause()`)

```
Composition (Mucha closed-loop gaze): flowers, stems and curved elements wrap one full turn around the figure so the face sits inside the loop; the gaze travels in a closed loop ① → ② → ③ → ④ (face) → ⑤ → ① and never leaks out of the frame.
```

- `compile_mucha_closed_loop_clause(loop_steps)` — 3개 이상 라벨 시퀀스(`["①", "②", "③", "④ (face)", "⑤"]`), 화살표 문자열(`"A → B → C"`), 또는 `loop_steps`/`gaze_loop`를 가진 카드 dict를 주면 그 경로로 조항을 만든다.

### 옵트인 방법

- 카드: `"mucha_closed_loop_gaze": true` (또는 `mucha_gaze_loop` · `closed_loop_gaze`)
- 카드 목록: `"composition_rules": ["mucha_closed_loop_gaze"]` · `composition`
- 보조 선언: `"loop_steps": ["①", "②", "③", "④ (face)", "⑤"]`
- options: `{"mucha_closed_loop_gaze": true}` / CLI `--mucha-gaze`

### 경고

| rule | 조건 |
|---|---|
| `clip_mucha_closed_loop_missing` | prompt·`loop_steps`·`composition`에 감싸는 꽃·줄기·곡선(`enclosing_flowers_curves`) 또는 폐루프 시선 경로(`closed_loop_gaze_path`)가 빠짐 — `missing_elements` + `rewrite_hint` |
| `clip_mucha_gaze_leak` | `looks off-frame`·`out of frame`·`화면 밖` 같은 시선 이탈 표현 — `conflict_phrase` + `rewrite_hint`. `never`·`not`·`않` 등 부정형은 무시 |

## 공통

- 둘 다 **warning 전용** — `passed`(errors == 0)를 막지 않는다. `overrides`/`waivers`, `checks`/`severity`, `strict: true`(경고→error 승격)를 다른 규칙과 동일하게 따른다.
- 판정은 프롬프트 텍스트 키워드 프록시이며, 생성 결과 픽셀을 보지 않는다.
- 새 MCP 도구 없음(55개 유지).
