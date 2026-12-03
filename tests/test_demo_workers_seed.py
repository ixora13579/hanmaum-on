"""sql/05_seed_demo_workers.sql 정합성 시험 (DB 없이).

- 발생 일수·차감 일수가 core/rules.py 계산과 같은지
- 20명이 서로 다른 프로필이고 기존 demo-worker 를 건드리지 않는지
- 개인정보·인증정보가 없는지
"""

import importlib.util
import re
from datetime import date
from pathlib import Path

import pytest

from core import apis, rules

ROOT = Path(__file__).resolve().parent.parent
SQL = (ROOT / "sql" / "05_seed_demo_workers.sql").read_text(encoding="utf-8")
SQL_NO_COMMENTS = re.sub(r"--[^\n]*", "", SQL)

EMP = re.findall(r"\('(demo-worker\d+)',\s*'([^']+)',\s*'([^']+)',\s*'([^']+)',\s*'(\d{4}-\d{2}-\d{2})',\s*'(재직|퇴직)',\s*(null|'[\d-]+')\)", SQL)
ENT = re.findall(r"\('(demo-worker\d+)',\s*([\d.]+),\s*'(\d{4}-\d{2}-\d{2})'\)", SQL)
REQ = re.findall(r"\((\d+),\s*'(demo-worker\d+)',\s*'([\d-]+)',\s*'([\d-]+)',\s*(null|'오전'|'오후'),\s*([\d.]+),\s*'[^']*',\s*'(승인|반려|취소|신청)'\)", SQL)
HOLIDAYS = apis.holiday_dates(apis.PublicApiClient(settings=lambda _: None).holidays(2026))
EXPECTED_NOS = [f"demo-worker{i}" for i in range(1, 21)]


def profile(emp_no):
    row = next(r for r in EMP if r[0] == emp_no)
    retire = None if row[6] == "null" else date.fromisoformat(row[6].strip("'"))
    return rules.EmployeeProfile(date.fromisoformat(row[4]), retire_date=retire)


def test_twenty_distinct_workers_parsed():
    assert [r[0] for r in EMP] == EXPECTED_NOS
    assert len({r[1] for r in EMP}) == 20                 # 이름 모두 다름
    assert len({r[4] for r in EMP}) == 20                 # 입사일 모두 다름
    assert len({r[2] for r in EMP}) >= 10                 # 기관 10곳 이상에 분산
    assert len({r[3] for r in EMP}) >= 4                  # 직종 4종 이상


def test_existing_demo_worker_is_not_touched():
    # 'demo-worker' (번호 없음) 은 안전장치 검사에서만 읽고, 넣거나 바꾸지 않는다
    assert not re.search(r"'demo-worker'\s*,", SQL_NO_COMMENTS)
    for stmt in re.findall(r"(update|delete)[^;]+;", SQL_NO_COMMENTS, flags=re.I | re.S):
        assert "'demo-worker'" not in stmt


def test_employee_no_fits_schema_check():
    for r in EMP:
        assert re.fullmatch(r"[A-Za-z0-9-]{3,20}", r[0])   # employees.employee_no CHECK


@pytest.mark.parametrize("emp_no, days, grant", ENT)
def test_entitlement_matches_rules(emp_no, days, grant):
    p, g = profile(emp_no), date.fromisoformat(grant)
    if p.hire_date.year == 2026:                           # 1년 미만: 발생 기준일까지 개근 월수
        assert g == rules.add_months(p.hire_date, rules.completed_months(p.hire_date, g))
    else:
        assert g == rules.grant_date_for_year(p, 2026)
    assert rules.annual_leave_days(p, g) == int(float(days))


def test_every_worker_has_entitlement():
    assert sorted(e[0] for e in ENT) == sorted(EXPECTED_NOS)


@pytest.mark.parametrize("seq, emp_no, start, end, half, days, status", REQ)
def test_request_days_match_rules(seq, emp_no, start, end, half, days, status):
    p = profile(emp_no)
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    hd = None if half == "null" else half.strip("'")
    assert rules.count_leave_days(p, s, e, HOLIDAYS, half_day=hd) == rules.to_days(days)


def test_requests_fit_balance_in_insert_order():
    """신청 순서대로 넣을 때 DB 트리거(잔여 − 대기 ≥ 신청)를 통과하는지 core/rules 로 재현."""
    granted = {e[0]: rules.to_days(e[1]) for e in ENT}
    used, pending = {k: rules.to_days(0) for k in granted}, {k: rules.to_days(0) for k in granted}
    for seq, emp_no, start, end, half, days, status in sorted(REQ, key=lambda r: int(r[0])):
        d = rules.to_days(days)
        if status in ("승인", "신청"):
            assert d <= granted[emp_no] - used[emp_no] - pending[emp_no], (seq, emp_no)
        if status == "승인":
            used[emp_no] += d
        elif status == "신청":
            pending[emp_no] += d
    assert all(granted[k] - used[k] >= 0 for k in granted)


def test_requests_are_after_grant_and_within_employment():
    grant = {e[0]: date.fromisoformat(e[2]) for e in ENT}
    for seq, emp_no, start, end, *_ in REQ:
        p = profile(emp_no)
        assert date.fromisoformat(start) >= grant[emp_no], seq
        assert p.is_employed(date.fromisoformat(end)), seq


def test_history_covers_each_status():
    statuses = {r[6] for r in REQ}
    assert statuses == {"승인", "반려", "취소", "신청"}
    assert any(r[4] != "null" for r in REQ)                 # 반차 포함
    assert "status = '승인취소'" in SQL_NO_COMMENTS           # 승인 후 취소 시나리오 (설계서 5.2.7)


def test_no_personal_or_credential_data_in_seed():
    for pattern in (r"\d{6}-?[1-8]\d{6}", r"01[016789]-?\d{3,4}-?\d{4}", r"encrypted_password|crypt\(|gen_salt|\bpassword\s*[=:]|service_role\s*=",
                    r"eyJ[A-Za-z0-9_-]{10,}"):
        assert not re.search(pattern, SQL_NO_COMMENTS, flags=re.I), pattern
    assert all(r[1].startswith("시연근로자") for r in EMP)   # 가상 이름 규칙
    emails = re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", SQL_NO_COMMENTS)
    assert set(emails) <= {"@hanmaum.local"} or not emails


def test_seed_has_environment_guard():
    assert "운영 DB일 수 있어 실행을 중단합니다" in SQL


def test_seed_inserts_are_idempotent():
    inserts = re.findall(r"insert into public\.(\w+)", SQL_NO_COMMENTS)
    assert set(inserts) == {"employees", "leave_entitlements", "leave_requests", "shifts", "union_time_off",
                            "certificate_requests"}
    for table, guard in [("employees", "on conflict (employee_no)"),
                         ("leave_entitlements", "on conflict (employee_id, leave_year, leave_type) do nothing"),
                         ("leave_requests", "where not exists"),
                         ("shifts", "on conflict (employee_id, date) do nothing"),
                         ("union_time_off", "on conflict (employee_id, valid_from) do nothing"),
                         ("certificate_requests", "where not exists")]:
        block = SQL_NO_COMMENTS.split(f"insert into public.{table}", 1)[1].split(";", 1)[0]
        assert guard in block, table


# --- 계정 생성 스크립트 ----------------------------------------------------------

def _script():
    spec = importlib.util.spec_from_file_location("create_demo_auth_users", ROOT / "scripts" / "create_demo_auth_users.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_script_account_list_and_emails():
    s = _script()
    assert len(s.accounts()) == 25 and len(s.accounts(workers_only=True)) == 21
    assert len(set(s.accounts())) == 25
    assert s.email_of("demo-worker7") == "demo-worker7@hanmaum.local"


@pytest.mark.parametrize("pw, ok", [("short1", False), ("onlyletters", False), ("12345678", False), ("demo2026x", True)])
def test_script_password_policy(pw, ok):
    assert (_script().password_problem(pw) is None) is ok


def test_script_refuses_without_demo_env(monkeypatch):
    s = _script()
    monkeypatch.delenv("HANMAUM_ENV", raising=False)
    with pytest.raises(SystemExit, match="HANMAUM_ENV=demo"):
        s.main(["--create"])


def test_script_has_no_hardcoded_secrets():
    src = (ROOT / "scripts" / "create_demo_auth_users.py").read_text(encoding="utf-8")
    assert not re.search(r"eyJ[A-Za-z0-9_-]{10,}", src)                    # JWT 형태 키
    assert not re.search(r"password\"\s*:\s*\"[^\"]+\"", src)              # 비밀번호 리터럴
    assert not re.search(r"https://[a-z0-9]{10,}\.supabase\.co", src)      # 실제 프로젝트 주소
