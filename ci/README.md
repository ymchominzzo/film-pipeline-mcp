# ci/ — 활성화 대기 중인 3스텝 CI 워크플로

`.github/workflows/test.yml` 업데이트는 Pickle GitHub App 토큰에 `workflows` 권한이 없어
(2026-12-27 `git push` → `refusing to allow a GitHub App to create or update workflow
. github/workflows/test.yml without workflows permission`, REST contents PUT → 403
`Resource not accessible by integration`) 저장소의 실제 워크플로 파일로 올리지 못했다.

이 폴더의 `test.yml` 이 적용 대기본이다 — 3스텝(checkout → Python 3.11/3.12 setup →
`sh scripts/run_tests.sh` 로 `tests/test_*.py` 10개·491 tests 자동 발견 실행).

## 적용 방법 (둘 중 하나)

1. **GitHub 웹 편집 (권한 필요 없음)** — https://github.com/ymchominzzo/film-pipeline-mcp/blob/main/.github/workflows/test.yml 에서 편집을 누르고 `ci/test.yml` 내용을 그대로 붙여넣고 커밋.
2. **App 권한 부여 후 에이전트가 적용** — Pickle GitHub 연결에서 `workflows` 권한을 주면 `ci/test.yml` 을 `.github/workflows/test.yml` 로 복사해 커밋·푸시하면 된다.
