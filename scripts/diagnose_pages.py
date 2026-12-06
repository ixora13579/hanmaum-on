"""시연 계정으로 로그인해 화면이 부르는 DB 호출을 하나씩 실행하고 결과를 보여 준다 (로컬 전용 진단).

- 앱과 같은 공개 키(SUPABASE_URL·SUPABASE_KEY)와 로그인 세션만 쓴다. service_role 키는 쓰지 않는다.
- 비밀번호는 환경변수 DEMO_ACCOUNT_PASSWORD 또는 입력(화면에 표시되지 않음)으로 받고, 어디에도 저장하지 않는다.
- 출력: 호출 이름, 성공 시 행 수, 실패 시 오류 종류·코드·메시지 앞부분. 이름·등급 같은 행 값은 출력하지 않는다.

실행:
  uv run python scripts/diagnose_pages.py demo-worker1            # 근로자: 내 인사정보 화면 호출
  uv run python scripts/diagnose_pages.py demo-org1 demo-worker9  # 관리자: 직원관리 상세·평가 등급 탭 호출
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402
from core.auth import to_auth_email  # noqa: E402


def _count(v) -> str:
    if v is None:
        return "없음"
    if isinstance(v, (list, dict)):
        return f"{len(v)}건"
    return "값 있음"


def check(name: str, fn) -> bool:
    try:
        v = fn()
    except Exception as e:                                       # noqa: BLE001
        cause = e.__cause__ or e
        code = getattr(cause, "code", None) or "-"
        msg = str(getattr(cause, "message", "") or cause)[:200]
        print(f"FAIL {name:<22} {type(cause).__name__} code={code} {msg}")
        return False
    print(f"OK   {name:<22} {_count(v)}")
    return True


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    account = sys.argv[1]
    target_no = sys.argv[2] if len(sys.argv) > 2 else None
    if not db.is_configured():
        print("SUPABASE_URL·SUPABASE_KEY 설정이 없습니다 (.streamlit/secrets.toml)")
        return 2
    pw = os.getenv("DEMO_ACCOUNT_PASSWORD") or getpass.getpass(f"{account} 비밀번호(화면에 표시되지 않음): ")
    client = db.new_client()
    client.auth.sign_in_with_password({"email": to_auth_email(account), "password": pw})
    del pw
    profile = client.rpc("my_profile").execute().data or {}
    db.session_client = lambda: client                              # 앱과 같은 호출 함수를 그대로 사용
    ok = True
    emp_id = profile.get("employee_id")
    if emp_id:                                                       # 근로자: 내 인사정보
        print(f"[근로자 {account}] 내 인사정보 화면 호출")
        for name, fn in [("my_employee", lambda: db.my_employee(emp_id)),
                         ("my_entitlements", lambda: db.my_entitlements(emp_id)),
                         ("union_time_off_of", lambda: db.union_time_off_of(emp_id)),
                         ("grade_history", lambda: db.grade_history(emp_id)),
                         ("job_grades", db.job_grades),
                         ("evaluations_of", lambda: db.evaluations_of(emp_id))]:
            ok &= check(name, fn)
    else:                                                            # 관리자: 직원관리
        print(f"[관리자 {account}] 직원관리 화면 호출")
        rows = []
        ok &= check("scope_employees", lambda: rows.extend(db.scope_employees()) or rows)
        for name, fn in [("job_grades", db.job_grades), ("scope_holds", db.scope_holds)]:
            ok &= check(name, fn)
        target = next((r for r in rows if r["employee_no"] == target_no), rows[0] if rows else None)
        if target:
            print(f"  상세 대상: {target['employee_no']}")
            for name, fn in [("employee_detail", lambda: db.employee_detail(target["id"])),
                             ("grade_history", lambda: db.grade_history(target["id"])),
                             ("evaluations_of", lambda: db.evaluations_of(target["id"]))]:
                ok &= check(name, fn)
    client.auth.sign_out()
    print("모두 정상" if ok else "실패한 호출이 있습니다 (위 FAIL 줄)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
