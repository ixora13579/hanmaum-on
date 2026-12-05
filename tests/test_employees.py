"""직원관리 시험 (설계서 4.3, 4.4, 6.3, 7.4, 7.5).

- 목록은 이름 마스킹, 사번으로만 검색
- 상세는 고른 직원만 전체 표시하고 조회를 로그기록에 남김 (같은 직원 재표시 때는 중복 기록 안 함)
- 수정은 이름·직종 중 바뀐 항목만, 퇴직은 확인란과 퇴직일 검사 후 status·retire_date
- 근로자 계정은 직접 접근해도 막힘
"""

from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, db, employees as em

ROOT = Path(__file__).resolve().parent.parent


def emp(i, name, org="B-1기관", job="조리원", status="재직", retire=None, hire="2025-03-01"):
    return {"id": i, "employee_no": f"demo-worker{i}", "name": name, "job_type": job, "status": status,
            "hire_date": hire, "retire_date": retire, "org_id": 12,
            "organizations": {"name": org, "path": "HQ.B.B1", "level": 2}}


ROWS = [emp(5, "시연근로자05", job="시설관리원"), emp(6, "시연근로자06"),
        emp(20, "시연근로자20", org="B-2기관", status="퇴직", retire="2026-09-30", hire="2015-03-02")]


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_edit_changes_only_changed_fields():
    cur = ROWS[1]
    assert em.edit_changes(cur, " 시연근로자06 ", "조리원") == {}
    assert em.edit_changes(cur, "새이름", "조리원") == {"name": "새이름"}
    assert em.edit_changes(cur, "시연근로자06", "시설관리원") == {"job_type": "시설관리원"}


def test_edit_and_retire_problems():
    assert em.edit_problems("", "조리원") == ["이름을 입력하세요."]
    assert em.edit_problems("가" * 51, "") == ["이름은 50자 이하로 입력하세요.", "직종을 선택하세요."]
    hire = date(2025, 3, 1)
    assert em.retire_problems(date(2026, 12, 4), hire, "재직") == []
    assert "입사일" in em.retire_problems(date(2025, 2, 1), hire, "재직")[0]
    assert em.retire_problems(None, hire, "재직") == ["퇴직일을 선택하세요."]
    assert em.retire_problems(date(2026, 12, 4), hire, "퇴직") == ["이미 퇴직 처리된 직원입니다."]


def test_filter_rows_searches_employee_no_only():
    assert [r["id"] for r in em.filter_rows(ROWS, status="재직")] == [5, 6]
    assert [r["id"] for r in em.filter_rows(ROWS, keyword="WORKER6")] == [6]
    assert em.filter_rows(ROWS, keyword="시연근로자06") == []          # 이름으로는 찾지 않음
    assert [r["id"] for r in em.filter_rows(ROWS, org="B-2기관")] == [20]


def test_list_row_masks_name():
    row = em.list_row(ROWS[1])
    assert row["이름"] == "시****06" and "시연근로자06" not in str(row)
    assert "시연근로자06" not in em.pick_label(ROWS[1])


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.updates, self.audits = [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    details = {r["id"]: {**r, "has_account": True} for r in ROWS}
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "scope_employees", lambda: [dict(r) for r in ROWS])
    monkeypatch.setattr(db, "employee_detail", lambda i: dict(details[i]))
    monkeypatch.setattr(db, "update_employee", lambda i, v: calls.updates.append((i, v)))
    monkeypatch.setattr(db, "write_audit", lambda *a, **k: calls.audits.append(a))
    return calls


ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")
WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase", employee_id=6)


def run(user, pick=None):
    at = AppTest.from_file(str(ROOT / "pages" / "admin" / "employees.py"), default_timeout=30)
    at.session_state["user"] = asdict(user)
    if pick is not None:
        at.session_state["emp_pick"] = pick
    return at.run()


@pytest.mark.parametrize("user", [ORG2, ADMIN], ids=["org2_admin", "system_admin"])
def test_list_is_masked_and_no_detail_until_picked(fake, user):
    at = run(user)
    assert not at.exception, [e.value for e in at.exception]
    table = at.dataframe[0].value
    assert list(table["이름"]) == ["시****05", "시****06"]          # 기본 '재직'만, 이름 마스킹
    assert "시연근로자06" not in table.to_string()
    assert fake.audits == []                                      # 고르기 전에는 조회 기록 없음
    assert not [t for t in at.tabs]


def test_detail_shows_full_name_and_logs_view_once(fake):
    at = run(ORG2, pick=6)
    assert not at.exception
    assert any("시연근로자06" in m.value for m in at.markdown)
    assert fake.audits == [("직원 정보 조회", "employees", "6", {"screen": "직원관리"})]
    at.run()                                                      # 다시 그려도 중복 기록하지 않음
    assert len(fake.audits) == 1


def test_edit_saves_only_changed_fields(fake):
    at = run(ORG2, pick=6)
    [t for t in at.text_input if t.label == "이름"][0].set_value("시연근로자육")
    [b for b in at.button if b.label == "저장"][0].click().run()
    assert fake.updates == [(6, {"name": "시연근로자육"})]


def test_retire_requires_confirmation(fake):
    at = run(ORG2, pick=6)
    [b for b in at.button if b.label == "퇴직 처리"][0].click().run()
    assert fake.updates == [] and any("확인란" in e.value for e in at.error)
    at.checkbox[0].check()
    [b for b in at.button if b.label == "퇴직 처리"][0].click().run()
    assert fake.updates[-1][0] == 6
    assert fake.updates[-1][1]["status"] == "퇴직" and fake.updates[-1][1]["retire_date"] == date.today().isoformat()


def test_retired_employee_can_be_restored(fake):
    at = run(ADMIN)
    at.selectbox[2].set_value("퇴직").run()                     # 상태 필터
    at.selectbox(key="emp_pick").set_value(20).run()
    assert not at.exception
    assert "퇴직 취소" in [b.label for b in at.button]
    at.checkbox[0].check()
    [b for b in at.button if b.label == "퇴직 취소"][0].click().run()
    assert fake.updates[-1] == (20, {"status": "재직", "retire_date": None})


def test_worker_cannot_open_employee_management(fake):
    at = run(WORKER)
    assert any("권한" in e.value for e in at.error) and not at.dataframe


def test_org_admin_without_hr_area_has_no_menu():
    assert "employees" not in auth.menus_for("org2_admin", ("소통",))


def test_page_has_no_cache_or_service_key():
    src = (ROOT / "pages" / "admin" / "employees.py").read_text(encoding="utf-8")
    assert "st.cache_data" not in src and "st.cache_resource" not in src and "service_role" not in src
