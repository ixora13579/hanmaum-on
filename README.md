# 한마음ON

공무직 통합 업무포털(인사·복무·소통·안전) 시제품입니다. 모든 기관명·인명·수치는 가상 데이터입니다.
설계는 [docs/설계서.md](docs/설계서.md)를 따릅니다.

## 로컬 실행

```powershell
uv sync                         # 패키지 설치 (.venv 생성)
uv run streamlit run app.py     # http://localhost:8501
uv run pytest                   # 테스트
```

## 시연 계정

| 계정 | 구분 | 역할 |
| :--- | :--- | :--- |
| demo-admin | 관리자(공무원) | 시스템 관리자: 전체 통계·로그기록·권한·전체 공고 (승인·개인별 상세 없음) |
| demo-hq | 관리자(공무원) | 본부 관리자 (본부만) |
| demo-org1 | 관리자(공무원) | 1차 기관 관리자 (B·B-1·B-2) |
| demo-org2 | 관리자(공무원) | 2차 기관 관리자 (B-1만) |
| demo-worker | 근로자(공무직) | 직원 |
| demo-worker1 ~ 20 | 근로자(공무직) | 가상 근로자. demo-worker7 은 근로시간면제자(조합활동 신청 가능), demo-worker20 은 퇴직자라 로그인 불가 |

관리자와 근로자는 계정·화면이 완전히 분리됩니다. 관리자는 관리자 홈·승인 대기·전체 신청 현황·근로자 현황 등
관리자 화면만, 근로자는 홈·휴가·복무 신청·내 신청 현황·내 이력·내 인사정보 등 근로자 화면만 봅니다.
관리자 화면에는 개인 연가 기능이 없습니다 (설계서 4.1, 5.2.7, 9장).

- **Supabase 연결 시**: Supabase Auth 로 로그인합니다. 비밀번호는 `scripts/create_demo_auth_users.py` 로
  정한 공통 비밀번호이며 제출 자료에서 따로 안내합니다. 시연 계정은 비밀번호를 바꿀 수 없습니다.
- **Supabase 미연결 시**: 위 5개 계정으로 세션 기반 임시 로그인 (비밀번호 `demo1234`).
  Supabase 가 설정되어 있으면 이 임시 비밀번호로는 로그인되지 않습니다.

로그인 흐름: 사번(관리자는 계정번호) → `사번@hanmaum.local` 로 Supabase Auth 로그인 → `my_profile()` 로 정보·권한 조회 →
(필요 시) 첫 로그인 비밀번호 변경 → 개인정보 처리 안내 확인 → 계정 유형별 홈(근로자 홈 / 관리자 홈).
로그인 실패 5회면 5분 제한, 30분 동안 사용하지 않으면 자동 로그아웃됩니다.

## Supabase 연결

`.streamlit/secrets.toml.example`을 `.streamlit/secrets.toml`로 복사하고 값을 채웁니다.
`secrets.toml`과 `.env`는 `.gitignore`로 커밋에서 제외됩니다. `service_role` 키는 앱에 넣지 않습니다.
Supabase 대시보드에서 자가 가입(Allow new users to sign up)은 꺼 둡니다 (설계서 7.2).

SQL Editor 실행 순서: `sql/01_tables.sql` → `02_rls.sql` → `03_functions.sql` → `04_seed.sql` →
`05_seed_demo_workers.sql` → (검증) `sql/tests/test_demo_workers.sql`. 모두 여러 번 실행해도 됩니다.
이전 버전 DB 에서 다시 실행하면 04_seed 가 관리자 시연 계정을 근로자 명부에서 분리하고 처리 이력을 채웁니다.

## 배포용 패키지 목록 갱신

```powershell
uv export --no-dev --no-hashes --no-emit-project --format requirements-txt -o requirements.txt
```
