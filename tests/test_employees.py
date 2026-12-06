"""직원관리 시험 (설계서 4.3, 4.4, 6.3, 7.4, 7.5).

- 목록은 이름 마스킹, 사번으로만 검색
- 상세는 고른 직원만 전체 표시하고 조회를 로그기록에 남김 (같은 직원 재표시 때는 중복 기록 안 함)
- 수정은 이름·직종 중 바뀐 항목만, 퇴직은 확인란과 퇴직일 검사 후 status·retire_date
- 근로자 계정은 직접 접근해도 막힘
- 직무급·단계 (설계서 5.5): 목록 열·직무급 거르기, 변경 유형·사유·적용일 필수, 승급보류는 단계 유지,
  적용일이 비면 '최초등록'만, 승급 검토 대상은 표시만, 이력 표(최신순)·이력 없음 안내, 내 인사정보는 본인 이력만
- 승급 주기 (sql/07): 다음 승급 가능일 = max(현 단계 적용일 + 3년, 마지막 보류 + 1년), 기준표 값 사용,
  정기승급은 한 단계씩·가능일 이후만, 보류 후 재검토 따로 표시
- 평가 등급: 상세 탭에서만 입력·수정, 목록에는 없음, 시스템 관리자 화면에는 개인별 등급이 나오지 않음
"""

from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, db, employees as em

ROOT = Path(__file__).resolve().parent.parent


def emp(i, name, org="B-1기관", job="조리원", status="재직", retire=None, hire="2025-03-01",
        grade="사원", step=2, grade_since="2025-03-01", step_since="2026-03-01"):
    return {"id": i, "employee_no": f"demo-worker{i}", "name": name, "job_type": job, "status": status,
            "hire_date": hire, "retire_date": retire, "org_id": 12,
            "grade": grade, "step": step, "grade_since": grade_since, "step_since": step_since,
            "organizations": {"name": org, "path": "HQ.B.B1", "level": 2}}


ROWS = [emp(5, "시연근로자05", job="시설관리원", hire="2020-03-01", step=2, grade_since="2020-03-01",
            step_since="2023-03-01"),                                  # 다음 승급 가능일 2026-03-01 (검토 대상)
        emp(6, "시연근로자06", step_since=None),
        emp(20, "시연근로자20", org="B-2기관", status="퇴직", retire="2026-09-30", hire="2015-03-02",
            grade="대리", step=7, grade_since="2020-03-02", step_since=None)]
GRADES = [{"name": n, "sort_order": i, "max_step": 10, "step_interval_years": 3, "hold_review_years": 1}
          for i, n in enumerate(("사원", "대리", "팀장", "부장"), start=1)]
TODAY = date(2026, 12, 5)
ME = "00000000-0000-0000-0000-00000000000a"
HIST = [{"id": 1, "change_type": "최초등록", "from_grade": "사원", "to_grade": "사원", "from_step": 1, "to_step": 1,
         "effective_date": "2020-03-01", "reason_code": "시스템 도입 등록", "processed_by": "other",
         "processed_at": "2026-12-01T01:00:00+00:00"},
        {"id": 2, "change_type": "정기승급", "from_grade": "사원", "to_grade": "사원", "from_step": 1, "to_step": 2,
         "effective_date": "2023-03-01", "reason_code": "근속 3년 충족", "processed_by": ME,
         "processed_at": "2026-12-05T01:00:00+00:00"}]
EVALS = [{"id": 11, "eval_year": 2025, "rating": "C", "entered_by": ME, "entered_at": "2026-01-10T01:00:00+00:00"},
         {"id": 10, "eval_year": 2024, "rating": "B", "entered_by": "other", "entered_at": "2025-01-10T01:00:00+00:00"}]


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


def test_list_row_has_grade_step_and_step_since():
    assert {k: em.list_row(ROWS[0])[k] for k in ("직무급", "단계", "현 단계 적용일")} == \
        {"직무급": "사원", "단계": "2단계", "현 단계 적용일": "2023-03-01"}
    assert em.list_row(ROWS[1])["현 단계 적용일"] == "미입력"


def test_filter_rows_by_grade():
    assert [r["id"] for r in em.filter_rows(ROWS, grade="대리")] == [20]
    assert [r["id"] for r in em.filter_rows(ROWS, status="재직", grade="사원")] == [5, 6]


# ---------------------------------------------------------------------------
# 직무급·단계 도우미
# ---------------------------------------------------------------------------
def test_reason_codes_match_sql():
    sql = (ROOT / "sql" / "07_step_rules.sql").read_text(encoding="utf-8")
    fn = sql[sql.index("function app.grade_reason_ok"):sql.index("function app.next_step_date")]
    check = sql[sql.index("add constraint employee_grade_history_reason_code_check"):sql.index("create or replace function app.grade_reason_ok")]
    assert "근속 1년 충족" not in fn and "'근속 3년 충족'" in fn                    # 새로 저장할 때는 3년만
    assert "'근속 3년 충족'" in check and "'근속 1년 충족'" in check               # 제약은 구 규정 사유도 보존
    assert "이력이 있으면" not in sql and "<> all (v_codes)" in sql                # 멈춤 대신 기존 행 검사
    assert set(em.LEGACY_REASONS) == {"근속 1년 충족"} and not set(em.LEGACY_REASONS) & {r for v in em.REASONS.values() for r in v}
    for change_type, reasons in em.REASONS.items():
        assert f"when '{change_type}'" in sql
        for r in reasons:
            assert f"'{r}'" in fn
    assert set(em.REASONS) == set(em.CHANGE_TYPES)
    assert "근속 1년 충족" not in (ROOT / "sql" / "06_grades.sql").read_text(encoding="utf-8")


def test_next_step_date_three_years_and_hold_plus_one():
    r = ROWS[0]                                                            # 현 단계 적용일 2023-03-01
    assert em.next_step_date(r, (), GRADES) == date(2026, 3, 1)
    assert em.next_step_date(r, ["2025-06-01"], GRADES) == date(2026, 6, 1)        # 보류 + 1년이 더 늦음
    assert em.next_step_date(r, ["2024-01-01"], GRADES) == date(2026, 3, 1)        # 3년이 더 늦음
    assert em.next_step_date(r, ["2022-12-31"], GRADES) == date(2026, 3, 1)        # 적용일 이전 보류는 안 셈
    hist = [{"change_type": "승급보류", "effective_date": "2026-01-10"}, {"change_type": "조정", "effective_date": "2026-11-01"}]
    assert em.next_step_date(r, hist, GRADES) == date(2027, 1, 10)                  # 이력 행도 받음, 보류만 셈
    assert em.next_step_date(ROWS[1], (), GRADES) is None
    assert em.next_step_text(ROWS[1]) == "적용일 미입력"


def test_cycles_come_from_grade_table():
    five = [{**g, "step_interval_years": 5, "hold_review_years": 2} for g in GRADES]
    assert em.next_step_date(ROWS[0], ["2025-06-01"], five) == date(2028, 3, 1)
    assert em.next_step_date(ROWS[0], ["2027-06-01"], five) == date(2029, 6, 1)
    assert em.rule_text(GRADES) == "현 단계 적용일로부터 만 3년, 승급보류 후에는 보류 적용일로부터 1년"
    assert "만 5년" in em.rule_text(five) and "2년" in em.rule_text(five)
    mixed = [{**GRADES[0], "step_interval_years": 2}] + GRADES[1:]
    assert "사원 2년" in em.rule_text(mixed) and "대리 3년" in em.rule_text(mixed)


def test_review_lists_due_rereview_and_missing_only_for_active():
    due, rereview, missing = em.review_lists(ROWS, TODAY, GRADES)
    assert [d["사번"] for d in due] == ["demo-worker5"] and rereview == []
    assert due[0]["이름"] == "시****05" and due[0]["다음 승급 가능일"] == "2026-03-01" and due[0]["비고"] == ""
    assert [m["사번"] for m in missing] == ["demo-worker6"]              # 퇴직자(20)는 제외
    assert missing[0]["빈 항목"] == "현 단계 적용일"
    due, rereview, _ = em.review_lists(ROWS, TODAY, GRADES, {5: ["2025-06-01"]})
    assert due == [] and [r["사번"] for r in rereview] == ["demo-worker5"] and rereview[0]["마지막 보류"] == "2025-06-01"
    assert em.review_lists(ROWS[:1], TODAY, GRADES, {5: ["2026-01-10"]})[:2] == ([], [])   # 보류 후 1년 안 됨
    not_yet = emp(7, "시연근로자07", step_since="2024-03-01")             # 3년 안 됨 (1년 규칙이면 대상이었음)
    assert em.review_lists([not_yet], TODAY, GRADES) == ([], [], [])
    top = emp(8, "시연근로자08", step=10, step_since="2022-03-01")
    assert em.review_lists([top], TODAY, GRADES)[0][0]["비고"] == "최고 단계 (승진 검토)"


def test_change_types_first_registration_when_dates_missing():
    assert em.change_types_for(ROWS[1]) == ["최초등록"]
    assert em.change_types_for(ROWS[0]) == ["정기승급", "승급보류", "승진", "조정"]


NEXT = date(2026, 3, 1)


def test_grade_problems_require_type_reason_and_date():
    cur = ROWS[0]
    ok = em.grade_problems(cur, "정기승급", "사원", 3, date(2026, 3, 1), "근속 3년 충족", None, GRADES, TODAY, NEXT)
    assert ok == []
    p = em.grade_problems(cur, "정기승급", "사원", 3, None, None, None, GRADES, TODAY, NEXT)
    assert "사유를 선택하세요." in p and "적용일을 입력하세요." in p
    assert em.grade_problems(cur, None, "사원", 3, date(2026, 3, 1), "근속 3년 충족", None, GRADES, TODAY) \
        == ["변경 유형을 선택하세요."]
    assert "맞는 사유" in em.grade_problems(cur, "정기승급", "사원", 3, date(2026, 3, 1), "휴직", None, GRADES, TODAY)[0]
    assert "맞는 사유" in em.grade_problems(cur, "정기승급", "사원", 3, date(2026, 3, 1), "근속 1년 충족",
                                         None, GRADES, TODAY)[0]


def test_grade_problems_rules():
    cur = ROWS[0]                                                          # 사원 2단계, 단계 적용일 2023-03-01
    chk = lambda *a: em.grade_problems(cur, *a, None, GRADES, TODAY, NEXT)      # noqa: E731
    assert "한 단계" in chk("정기승급", "사원", 2, date(2026, 3, 1), "근속 3년 충족")[0]
    assert "한 단계" in chk("정기승급", "사원", 4, date(2026, 3, 1), "근속 3년 충족")[0]
    assert "직무급을 바꾸지" in chk("정기승급", "대리", 3, date(2026, 3, 1), "근속 3년 충족")[0]
    assert "단계는 1~10" in chk("정기승급", "사원", 11, date(2026, 3, 1), "근속 3년 충족")[0]
    assert chk("정기승급", "사원", 3, date(2026, 2, 28), "근속 3년 충족") == \
        ["다음 승급 가능일(2026-03-01) 이후에 정기승급할 수 있습니다."]
    assert chk("조정", "사원", 3, date(2026, 2, 28), "입력 오류 정정") == []           # 예외는 조정
    assert "높은 직무급" in chk("승진", "사원", 1, date(2026, 3, 1), "승진 결정")[0]
    assert chk("승진", "대리", 1, date(2026, 3, 1), "승진 결정") == []
    assert "현재와 같습니다" in chk("조정", "사원", 2, date(2026, 3, 1), "입력 오류 정정")[0]
    assert "입사일" in chk("조정", "사원", 3, date(2019, 1, 1), "입력 오류 정정")[0]
    assert chk("승급보류", None, None, date(2026, 3, 1), "평가결과") == []
    assert "승급보류 적용일" in chk("승급보류", None, None, date(2022, 3, 1), "휴직")[0]


def test_first_registration_needs_grade_since():
    cur = ROWS[1]
    assert em.grade_problems(cur, "정기승급", "사원", 3, date(2026, 3, 1), "근속 3년 충족", None, GRADES, TODAY)
    assert "현 직무급 적용일" in em.grade_problems(cur, "최초등록", "사원", 2, date(2026, 3, 1), "시스템 도입 등록",
                                                 None, GRADES, TODAY)[0]
    assert em.grade_problems(cur, "최초등록", "사원", 2, date(2026, 3, 1), "시스템 도입 등록",
                             date(2025, 3, 1), GRADES, TODAY) == []


def test_rating_helpers():
    assert em.RATINGS == ("S", "A", "B", "C", "D")
    assert em.rating_problems(2025, "C", TODAY) == []
    assert em.rating_problems(2025, None, TODAY) == ["등급을 선택하세요 (S·A·B·C·D)."]
    assert em.rating_problems(2025, "E", TODAY) and em.rating_problems(2027, "A", TODAY)
    assert em.rating_for(EVALS, 2025) == "C" and em.rating_for(EVALS, 2023) is None
    assert em.hold_eval_year(date(2026, 3, 1)) == 2025
    rows = em.rating_rows(EVALS, me=ME)
    assert rows[0] == {"평가 연도": "2025년", "등급": "C", "입력자": "나", "입력 일시": "2026-01-10 10:00"}  # 한국 시간
    assert ME not in str(rows) and list(em.rating_rows(EVALS, for_admin=False)[0]) == ["평가 연도", "등급"]


def test_legacy_reason_shown_as_old_rule():
    old = [{"id": 1, "change_type": "정기승급", "from_grade": "사원", "to_grade": "사원", "from_step": 4, "to_step": 5,
            "effective_date": "2026-03-01", "reason_code": "근속 1년 충족", "processed_by": "x",
            "processed_at": "2026-12-05T01:00:00+00:00"}]
    assert em.history_rows(old)[0]["사유"] == "근속 1년 충족(구 규정)"
    assert em.history_rows(old, for_admin=False)[0]["사유"] == "근속 1년 충족(구 규정)"
    assert em.history_rows(HIST)[0]["사유"] == "근속 3년 충족"
    assert "근속 1년 충족" not in em.REASONS["정기승급"]


def test_history_rows_latest_first_and_no_account_ids():
    rows = em.history_rows(list(reversed(HIST)), me=ME)
    assert [r["적용일"] for r in rows] == ["2023-03-01", "2020-03-01"]
    assert rows[0]["단계"] == "1단계 → 2단계" and rows[0]["처리자"] == "나" and rows[1]["처리자"] == "관리자"
    assert ME not in str(rows)
    mine = em.history_rows(HIST, for_admin=False)
    assert "처리자" not in mine[0] and "처리 일시" not in mine[0]


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.updates, self.audits, self.grade_changes, self.ratings, self.eval_reads = [], [], [], [], []
        self.holds: dict = {}


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    details = {r["id"]: {**r, "has_account": True} for r in ROWS}
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "scope_employees", lambda: [dict(r) for r in ROWS])
    monkeypatch.setattr(db, "employee_detail", lambda i: dict(details[i]))
    monkeypatch.setattr(db, "update_employee", lambda i, v: calls.updates.append((i, v)))
    monkeypatch.setattr(db, "write_audit", lambda *a, **k: calls.audits.append(a))
    monkeypatch.setattr(db, "job_grades", lambda: GRADES)
    monkeypatch.setattr(db, "grade_history", lambda i: [dict(h) for h in HIST] if i == 5 else [])
    monkeypatch.setattr(db, "change_employee_grade", lambda *a: calls.grade_changes.append(a) or 1)
    monkeypatch.setattr(db, "current_user_id", lambda: ME)
    monkeypatch.setattr(db, "scope_holds", lambda: calls.holds)
    monkeypatch.setattr(db, "evaluations_of",
                        lambda i: calls.eval_reads.append(i) or ([dict(e) for e in EVALS] if i == 5 else []))
    monkeypatch.setattr(db, "save_evaluation", lambda *a: calls.ratings.append(a))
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


# ---------------------------------------------------------------------------
# 직무급·단계 화면
# ---------------------------------------------------------------------------
def _grade_form(at):
    return {"effective": [d for d in at.date_input if d.label == "적용일"],
            "reason": [s for s in at.selectbox if s.label == "사유"][0],
            "save": [b for b in at.button if b.label == "직무급·단계 저장"][0]}


def test_list_has_grade_columns_filter_and_review_section(fake):
    at = run(ORG2)
    assert not at.exception, [e.value for e in at.exception]
    table = at.dataframe[0].value
    assert {"직무급", "단계", "현 단계 적용일"} <= set(table.columns)
    assert not {"등급", "평가 등급"} & set(table.columns)                          # 목록에는 평가 등급 없음
    assert "직무급" in [s.label for s in at.selectbox]
    labels = [e.label for e in at.expander]
    assert any("승급 검토 대상 1명" in x and "보류 후 재검토 0명" in x and "적용일 미입력 1명" in x for x in labels), labels
    assert any("만 3년" in c.value and "1년" in c.value for c in at.caption)       # 안내 연수는 기준표 값
    assert "시연근로자05" not in str([d.value.to_string() for d in at.dataframe])   # 검토 표도 이름 가림
    assert fake.grade_changes == [] and fake.updates == [] and fake.eval_reads == []   # 표시만, 등급 조회 없음


def test_rereview_listed_separately(fake):
    fake.holds = {5: ["2025-06-01"]}
    at = run(ORG2)
    labels = [e.label for e in at.expander]
    assert any("승급 검토 대상 0명" in x and "보류 후 재검토 1명" in x for x in labels), labels
    tables = [d.value for d in at.dataframe if "마지막 보류" in d.value.columns]
    assert list(tables[0]["다음 승급 가능일"]) == ["2026-06-01"]


def test_regular_step_shows_next_date_and_prefills_it(fake):
    at = run(ORG2, pick=5)
    assert not at.exception, [e.value for e in at.exception]
    assert [s for s in at.selectbox if s.label == "변경 유형"][0].options == ["정기승급", "승급보류", "승진", "조정"]
    assert any("다음 승급 가능일 **2026-03-01**" in i.value for i in at.info)
    assert any("다음 승급 가능일 **2026-03-01**" in m.value for m in at.markdown)      # 상세에도 표시
    f = _grade_form(at)
    assert f["effective"][0].value == date(2026, 3, 1)                           # 기본값 = 다음 승급 가능일
    f["save"].click().run()
    assert [e.value for e in at.error] == ["사유를 선택하세요."] and fake.grade_changes == []
    f = _grade_form(at)
    f["reason"].set_value("근속 3년 충족")
    f["save"].click().run()
    assert fake.grade_changes == [(5, "정기승급", "사원", 3, "2026-03-01", "근속 3년 충족", None)]


def test_regular_step_before_next_date_is_blocked(fake):
    at = run(ORG2, pick=5)
    f = _grade_form(at)
    f["effective"][0].set_value(date(2026, 2, 1))
    f["reason"].set_value("근속 3년 충족")
    f["save"].click().run()
    assert "다음 승급 가능일(2026-03-01) 이후에 정기승급할 수 있습니다." in [e.value for e in at.error]
    assert fake.grade_changes == []


def test_hold_keeps_grade_and_step_and_shows_rating(fake):
    at = run(ORG2, pick=5)
    [s for s in at.selectbox if s.label == "변경 유형"][0].set_value("승급보류").run()
    f = _grade_form(at)
    assert not [n for n in at.number_input if n.label == "단계"]                  # 단계 입력 칸 없음
    f["effective"][0].set_value(date(2026, 3, 1))
    f["reason"].set_value("평가결과").run()
    assert any("2025년 평가 등급: **C**" in i.value for i in at.info)
    f = _grade_form(at)
    f["effective"][0].set_value(date(2024, 3, 1)).run()                         # 2023년 등급 없음 → 안내만
    assert any("평가 등급을 먼저 입력하세요" in w.value for w in at.warning)
    f = _grade_form(at)
    f["save"].click().run()                                                      # 저장은 막지 않음
    assert fake.grade_changes == [(5, "승급보류", "사원", 2, "2024-03-01", "평가결과", None)]


def test_missing_dates_allow_only_first_registration(fake):
    at = run(ORG2, pick=6)
    assert [s for s in at.selectbox if s.label == "변경 유형"][0].options == ["최초등록"]
    assert any("최초등록" in w.value for w in at.warning)
    assert any("다음 승급 가능일 **적용일 미입력**" in m.value for m in at.markdown)
    [d for d in at.date_input if d.label.startswith("현 단계 적용일")][0].set_value(date(2026, 3, 1))
    [s for s in at.selectbox if s.label == "사유"][0].set_value("시스템 도입 등록")
    [b for b in at.button if b.label == "직무급·단계 저장"][0].click().run()
    assert fake.grade_changes == [(6, "최초등록", "사원", 2, "2026-03-01", "시스템 도입 등록", "2025-03-01")]


def test_detail_shows_history_or_empty_notice(fake):
    at = run(ORG2, pick=5)
    hist = [d.value for d in at.dataframe if "변경 유형" in d.value.columns][0]
    assert list(hist["적용일"]) == ["2023-03-01", "2020-03-01"] and ME not in hist.to_string()
    at = run(ORG2, pick=6)
    assert any("시스템 도입 이후 변경 이력이 없습니다" in c.value for c in at.caption)


def test_rating_tab_enter_and_update(fake):
    at = run(ORG2, pick=5)
    table = [d.value for d in at.dataframe if "평가 연도" in d.value.columns][0]
    assert list(table["등급"]) == ["C", "B"] and ME not in table.to_string()
    save = lambda: [b for b in at.button if b.label == "평가 등급 저장"][0].click().run()   # noqa: E731
    save()
    assert "등급을 선택하세요 (S·A·B·C·D)." in [e.value for e in at.error] and fake.ratings == []
    year = [s for s in at.selectbox if s.label == "평가 연도"][0]
    assert year.value == date.today().year - 1
    [s for s in at.selectbox if s.label == "등급"][0].set_value("B")
    save()
    assert fake.ratings == [(5, date.today().year - 1, "B", 11 if date.today().year - 1 == 2025 else None)]
    year = [s for s in at.selectbox if s.label == "평가 연도"][0]
    year.set_value(date.today().year).run()
    [s for s in at.selectbox if s.label == "등급"][0].set_value("A")
    save()
    assert fake.ratings[-1] == (5, date.today().year, "A", None)                  # 없는 연도는 새로 입력


def test_system_admin_never_sees_individual_ratings(fake):
    at = run(ADMIN, pick=5)
    assert not at.exception, [e.value for e in at.exception]
    assert fake.eval_reads == []                                                 # 등급을 불러오지도 않음
    assert not [d for d in at.dataframe if "평가 연도" in d.value.columns or "등급" in d.value.columns]
    assert not [b for b in at.button if b.label == "평가 등급 저장"]
    assert any("시스템 관리자는 개인별 평가 등급을 조회하지 않습니다" in i.value for i in at.info)
    [s for s in at.selectbox if s.label == "변경 유형"][0].set_value("승급보류").run()
    [s for s in at.selectbox if s.label == "사유"][0].set_value("평가결과").run()
    assert fake.eval_reads == []
    assert not any("평가 등급:" in i.value for i in at.info)
    assert any("시스템 관리자는 개인별 평가 등급을 볼 수 없습니다" in c.value for c in at.caption)


def test_worker_profile_shows_own_grade_history_next_date_and_ratings(monkeypatch):
    seen = []
    me = {**ROWS[0], "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}}
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "my_employee", lambda i: seen.append(("emp", i)) or dict(me))
    monkeypatch.setattr(db, "my_entitlements", lambda i: [])
    monkeypatch.setattr(db, "union_time_off_of", lambda i: [])
    monkeypatch.setattr(db, "grade_history", lambda i: seen.append(("hist", i)) or [dict(h) for h in HIST])
    monkeypatch.setattr(db, "job_grades", lambda: GRADES)
    monkeypatch.setattr(db, "evaluations_of", lambda i: seen.append(("eval", i)) or [dict(e) for e in EVALS])
    at = AppTest.from_file(str(ROOT / "pages" / "worker" / "profile.py"), default_timeout=30)
    at.session_state["user"] = asdict(WORKER)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert seen == [("emp", 6), ("hist", 6), ("eval", 6)]                         # 본인 id 로만 조회
    assert any("직무급 사원" in m.value and "다음 승급 가능일 2026-03-01" in m.value for m in at.markdown)
    hist = [d.value for d in at.dataframe if "변경 유형" in d.value.columns][0]
    assert "처리자" not in hist.columns and len(hist) == 2
    ratings = [d.value for d in at.dataframe if "평가 연도" in d.value.columns][0]
    assert list(ratings.columns) == ["평가 연도", "등급"] and list(ratings["등급"]) == ["C", "B"]


def test_grade_code_has_no_cache_or_service_key():
    for path in ("pages/admin/employees.py", "pages/worker/profile.py", "core/employees.py"):
        src = (ROOT / path).read_text(encoding="utf-8")
        assert "st.cache_data" not in src and "st.cache_resource" not in src and "service_role" not in src
