# 한마음ON

공무직 통합 업무포털(인사·복무·소통·안전) 시제품입니다. 모든 기관명·인명·수치는 가상 데이터입니다.
설계는 [docs/설계서.md](docs/설계서.md)를 따릅니다.

## 로컬 실행

```powershell
uv sync                         # 패키지 설치 (.venv 생성)
uv run streamlit run app.py     # http://localhost:8501
uv run pytest                   # 테스트
```

## 시연 계정 (비밀번호 공통: demo1234)

| 사번 | 역할 |
| :--- | :--- |
| demo-admin | 시스템 관리자 |
| demo-hq | 본부 관리자 |
| demo-org1 | 1차 기관 관리자 |
| demo-org2 | 2차 기관 관리자 |
| demo-worker | 직원 |

Supabase 연결 전에는 세션 기반 임시 로그인으로 동작합니다.

## Supabase 연결

`.streamlit/secrets.toml.example`을 `.streamlit/secrets.toml`로 복사하고 값을 채웁니다.
`secrets.toml`과 `.env`는 `.gitignore`로 커밋에서 제외됩니다. `service_role` 키는 앱에 넣지 않습니다.

## 배포용 패키지 목록 갱신

```powershell
uv export --no-dev --no-hashes --no-emit-project --format requirements-txt -o requirements.txt
```
