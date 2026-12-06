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
- **Supabase 미연결 시**: 위 5개 계정으로 세션 기반 임시 로그인. 비밀번호는 제출 설명서의 시연 안내를 확인하세요.
  Supabase 가 설정되어 있으면 이 임시 로그인은 쓰이지 않습니다.

로그인 흐름: 사번(관리자는 계정번호) → `사번@hanmaum.local` 로 Supabase Auth 로그인 → `my_profile()` 로 정보·권한 조회 →
(필요 시) 첫 로그인 비밀번호 변경 → 개인정보 처리 안내 확인 → 계정 유형별 홈(근로자 홈 / 관리자 홈).
로그인 실패 5회면 5분 제한, 30분 동안 사용하지 않으면 자동 로그아웃됩니다.

## Supabase 연결

`.streamlit/secrets.toml.example`을 `.streamlit/secrets.toml`로 복사하고 값을 채웁니다.
`secrets.toml`과 `.env`는 `.gitignore`로 커밋에서 제외됩니다. `service_role` 키는 앱에 넣지 않습니다.
Supabase 대시보드에서 자가 가입(Allow new users to sign up)은 꺼 둡니다 (설계서 7.2).

SQL Editor 실행 순서: `sql/01_tables.sql` → `02_rls.sql` → `03_functions.sql` → `04_seed.sql` →
`05_seed_demo_workers.sql` → `06_grades.sql`(직무급·단계·이력) → `07_step_rules.sql`(승급 주기·평가 등급) →
`08_certificate_files.sql`(증명서 PDF 버킷·정책) → `09_certificate_issuing.sql`(명의·발급번호·수령 방법) → `10_corrections.sql`(정정 기능·공고 정리) →
(검증) `sql/tests/test_demo_workers.sql`, `test_grades.sql`, `test_step_rules.sql`, `test_certificate_files.sql`,
`test_certificate_issuing.sql`, `test_corrections.sql`. 03·06·07·08·09 를 다시 실행했다면 그 뒤 파일(…→10)도
이어서 실행합니다(뒤 파일이 앞 파일의 함수를 바꿉니다). 06 을 다시 실행했다면 07 도 이어서 실행합니다. 모두 여러 번 실행해도 됩니다.
이전 버전 DB 에서 다시 실행하면 04_seed 가 관리자 시연 계정을 근로자 명부에서 분리하고 처리 이력을 채웁니다.

## 공공 API 연동 (안전보건 화면)

인증키가 없어도 안전보건 화면은 샘플(가상) 데이터로 동작합니다. 화면 상단에 그 사실이 표시되고,
각 영역 아래에 `자료: 기상청 · 샘플(가상) 데이터`처럼 출처가 표시됩니다.

공공데이터포털(data.go.kr)에서 아래 API를 활용신청합니다. 인증키 하나(Decoding 키)를 같이 씁니다.

| API | 화면 |
| :--- | :--- |
| 기상청 단기예보 조회서비스 | 체감온도·옥외작업 위험 단계 |
| 기상청 기상특보 조회서비스 | 기상특보 |
| 한국환경공단 에어코리아 대기오염정보 | 미세먼지 |
| 한국산업안전보건공단 국내 재해사례 | 오늘의 재해사례 |
| 한국천문연구원 특일 정보 | 공휴일 (연차 계산 참고) |

- 긴급재난문자는 재난안전데이터공유플랫폼(safetydata.go.kr) 키(`SAFETYDATA_KEY`)를 따로 받습니다.
- 받은 키는 `.streamlit/secrets.toml`의 `DATA_GO_KR_KEY = "..."`에만 넣습니다. 배포할 때는 Streamlit Cloud Secrets에 넣습니다.
  키를 코드나 문서, 대화에 붙여 넣지 않습니다.
- 키를 넣은 뒤 앱을 다시 시작하면 실제 자료로 바뀝니다. 응답이 실패하면 "정보를 불러올 수 없습니다" 안내와 함께 샘플로 표시됩니다.
- KOSHA 안전보건자료·스마트검색은 요청 주소를 확인한 뒤 `API_URL_SAFETY_MATERIALS`, `API_URL_KOSHA_SEARCH`로 설정합니다.

## 배포용 패키지 목록 갱신

```powershell
uv export --no-dev --no-hashes --no-emit-project --format requirements-txt -o requirements.txt
```
