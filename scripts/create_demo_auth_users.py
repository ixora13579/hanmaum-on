"""시연 계정(Supabase Auth) 생성·확인 도구 — 개발·시연 프로젝트 전용, 로컬에서만 실행.

계정: demo-admin, demo-hq, demo-org1, demo-org2, demo-worker, demo-worker1 ~ demo-worker20
이메일 = 사번@hanmaum.local (설계서 4.4). 이메일 확인은 생략(email_confirm)한다.

보안
- 비밀번호·키를 코드나 파일에 저장하지 않는다. 실행할 때 환경변수 또는 입력 프롬프트로만 받는다.
- service_role 키는 이 스크립트 실행 시에만 환경변수로 넘긴다. 앱 코드·secrets.toml·Streamlit Cloud 에 넣지 않는다.
- 운영 프로젝트에서 실수로 실행하지 않도록 HANMAUM_ENV=demo 일 때만 계정을 만든다.
- 출력에는 사번과 결과만 남긴다 (비밀번호·토큰·키 출력 없음).

사용법 (PowerShell 예)
  $env:SUPABASE_URL = "https://<개발 프로젝트>.supabase.co"
  $env:SUPABASE_SERVICE_ROLE_KEY = "<service_role 키>"    # 생성할 때만
  $env:SUPABASE_KEY = "<anon 키>"                          # 확인할 때
  $env:HANMAUM_ENV = "demo"
  uv run python scripts/create_demo_auth_users.py --dry-run        # 무엇을 만들지 보기 (기본값)
  uv run python scripts/create_demo_auth_users.py --create         # 없는 계정만 생성 (비밀번호는 프롬프트)
  uv run python scripts/create_demo_auth_users.py --reset-password # 이미 있는 계정 비밀번호를 공통 값으로 재설정
  uv run python scripts/create_demo_auth_users.py --verify         # 로그인 → my_profile() 사번·계정 유형 확인
  끝나면 Supabase SQL Editor 에서 04_seed.sql, 05_seed_demo_workers.sql 을 다시 실행해 계정을 연결한다.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys

EMAIL_DOMAIN = "hanmaum.local"
ADMIN_ACCOUNTS = ["demo-admin", "demo-hq", "demo-org1", "demo-org2"]
WORKER_ACCOUNTS = ["demo-worker"] + [f"demo-worker{i}" for i in range(1, 21)]


def accounts(workers_only: bool = False) -> list[str]:
    return list(WORKER_ACCOUNTS) if workers_only else ADMIN_ACCOUNTS + WORKER_ACCOUNTS


def email_of(employee_no: str) -> str:
    return f"{employee_no.lower()}@{EMAIL_DOMAIN}"


def password_problem(pw: str) -> str | None:
    """설계서 7.2: 8자 이상, 영문·숫자 포함."""
    if len(pw) < 8:
        return "비밀번호는 8자 이상이어야 합니다"
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "비밀번호에 영문과 숫자를 모두 넣으세요"
    return None


def _env(name: str, required: bool = True) -> str | None:
    value = (os.getenv(name) or "").strip()
    if required and not value:
        sys.exit(f"환경변수 {name} 가 필요합니다")
    return value or None


def _password() -> str:
    pw = os.getenv("DEMO_ACCOUNT_PASSWORD") or getpass.getpass("시연 계정 공통 비밀번호(화면에 표시되지 않음): ")
    problem = password_problem(pw)
    if problem:
        sys.exit(problem)
    return pw


def _existing_users(admin) -> dict[str, str]:
    """이메일(소문자) → 사용자 id."""
    found, page = {}, 1
    while True:
        users = admin.list_users(page=page, per_page=200)
        if not users:
            return found
        found |= {(u.email or "").lower(): u.id for u in users}
        if len(users) < 200:
            return found
        page += 1


def _admin_client():
    from supabase import create_client

    if _env("HANMAUM_ENV", required=False) != "demo":
        sys.exit("HANMAUM_ENV=demo 로 설정한 개발·시연 환경에서만 계정을 만들거나 바꿀 수 있습니다")
    return create_client(_env("SUPABASE_URL"), _env("SUPABASE_SERVICE_ROLE_KEY"))


def reset_password(workers_only: bool) -> int:
    """이미 있는 시연 계정의 비밀번호를 공통 비밀번호로 다시 설정 (없는 계정은 건너뜀)."""
    client = _admin_client()
    existing = _existing_users(client.auth.admin)
    pw = _password()
    failed = 0
    for a in accounts(workers_only):
        uid = existing.get(email_of(a))
        if not uid:
            print(f"{a:15s} 계정 없음 (--create 로 먼저 생성)")
            failed += 1
            continue
        try:
            client.auth.admin.update_user_by_id(uid, {"password": pw, "email_confirm": True})
            print(f"{a:15s} 비밀번호 재설정")
        except Exception as e:
            failed += 1
            print(f"{a:15s} 실패 ({type(e).__name__})")
    print(f"\n재설정 {len(accounts(workers_only)) - failed}개, 실패 {failed}개. 이제 --verify 로 확인하세요.")
    return 1 if failed else 0


def create(workers_only: bool, dry_run: bool) -> int:
    client = _admin_client()
    existing = _existing_users(client.auth.admin)
    todo = [a for a in accounts(workers_only) if email_of(a) not in existing]
    for a in accounts(workers_only):
        print(f"{a:15s} {'이미 있음' if email_of(a) in existing else ('생성 예정' if dry_run else '생성')}")
    if dry_run or not todo:
        print(f"\n생성 대상 {len(todo)}개" + (" (dry-run: 실제로 만들지 않음)" if dry_run else ""))
        return 0
    pw = _password()
    failed = 0
    for a in todo:
        try:
            client.auth.admin.create_user({"email": email_of(a), "password": pw, "email_confirm": True})
        except Exception as e:  # 메시지에 비밀번호는 없지만 내용은 줄여서 출력
            failed += 1
            print(f"{a:15s} 실패 ({type(e).__name__})")
    print(f"\n생성 {len(todo) - failed}개, 실패 {failed}개. 이제 04_seed.sql, 05_seed_demo_workers.sql 을 다시 실행하세요.")
    return 1 if failed else 0


def verify(workers_only: bool) -> int:
    """anon 키로 실제 로그인 → my_profile() 의 사번이 계정과 같은지 확인."""
    from supabase import create_client

    url, anon = _env("SUPABASE_URL"), _env("SUPABASE_KEY")
    pw = _password()
    failed = 0
    for a in accounts(workers_only):
        client = create_client(url, anon)
        try:
            client.auth.sign_in_with_password({"email": email_of(a), "password": pw})
            profile = client.rpc("my_profile").execute().data
            kind = "official" if a in ADMIN_ACCOUNTS else "worker"   # 관리자·근로자 계정 분리 (설계서 4.1)
            ok = (isinstance(profile, dict) and profile.get("employee_no") == a
                  and profile.get("account_type") == kind)
            retired_expected = a == "demo-worker20"            # 퇴직자는 프로필이 비어야 정상
            ok = (profile is None) if retired_expected else ok
            got = profile.get("account_type") if isinstance(profile, dict) else None
            print(f"{a:15s} {'PASS' if ok else 'FAIL'}"
                  + (" (퇴직자: 프로필 없음)" if retired_expected and ok else f" ({'관리자' if kind == 'official' else '근로자'})")
                  + ("" if ok or retired_expected else f" — 계정 유형 {got}, 04·05 시드를 다시 실행하세요"))
            failed += 0 if ok else 1
        except Exception as e:  # Supabase 오류 이유(예: Invalid login credentials)만. 비밀번호·토큰은 들어 있지 않다
            failed += 1
            reason = str(getattr(e, "message", "") or e).splitlines()[0][:80]
            print(f"{a:15s} FAIL 로그인 실패 ({type(e).__name__}: {reason})")
        finally:
            try:
                client.auth.sign_out()
            except Exception:
                pass
    print(f"\n확인 {len(accounts(workers_only))}개 중 실패 {failed}개")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="한마음ON 시연 계정 생성·확인 (개발·시연 전용)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="만들 계정만 보여 줌 (기본값)")
    mode.add_argument("--create", action="store_true", help="없는 계정만 생성")
    mode.add_argument("--verify", action="store_true", help="로그인과 직원 연결 확인")
    mode.add_argument("--reset-password", action="store_true", help="이미 있는 시연 계정 비밀번호를 공통 비밀번호로 재설정")
    p.add_argument("--workers-only", action="store_true", help="demo-worker 계열 21개만")
    args = p.parse_args(argv)
    if args.verify:
        return verify(args.workers_only)
    if args.reset_password:
        return reset_password(args.workers_only)
    return create(args.workers_only, dry_run=not args.create)


if __name__ == "__main__":
    sys.exit(main())
