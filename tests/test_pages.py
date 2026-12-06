"""역할별 화면 분리 시험 (설계서 4.1, 9장).

- 근로자·관리자·시스템 관리자로 각자의 모든 페이지가 오류 없이 열리는지 (가짜 데이터)
- 다른 역할의 페이지를 직접 실행하면 core.ui.guard 가 막는지 (URL 직접 접근 대비)
데이터의 최종 차단(RLS)은 sql/tests/test_demo_workers.sql 이 검증한다.
"""

from dataclasses import asdict, replace
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, db

ROOT = Path(__file__).resolve().parent.parent

TYPES = [
    {"code": "연차", "category": "연가", "unit": "일", "allow_full_day": True, "allow_hours": True,
     "time_kinds": ["조퇴", "외출", "지각"], "allow_half_day": True, "deducts_annual": True, "paid": True,
     "evidence": "없음", "evidence_hint": None, "needs_place": False, "eligibility": "전체", "yearly_limit": None,
     "sort_order": 10, "description": "연차유급휴가"},
    {"code": "병가(유급)", "category": "병가", "unit": "일", "allow_full_day": True, "allow_hours": False,
     "time_kinds": None, "allow_half_day": True, "deducts_annual": False,
     "paid": True, "evidence": "선택", "evidence_hint": "진단서", "needs_place": False, "eligibility": "전체",
     "yearly_limit": 30, "sort_order": 40, "description": ""},
    {"code": "조합활동", "category": "공가", "unit": "시간", "allow_full_day": True, "allow_hours": True,
     "time_kinds": None, "allow_half_day": False, "deducts_annual": False,
     "paid": True, "evidence": "선택", "evidence_hint": None, "needs_place": True, "eligibility": "근로시간면제자",
     "yearly_limit": None, "sort_order": 90, "description": ""},
    {"code": "교육", "category": "교육", "unit": "일", "allow_full_day": True, "allow_hours": True,
     "time_kinds": None, "allow_half_day": True, "deducts_annual": False, "paid": True,
     "evidence": "선택", "evidence_hint": None, "needs_place": True, "eligibility": "전체", "yearly_limit": None,
     "sort_order": 80, "description": ""},
]
EMP = {"employee_no": "demo-worker6", "name": "시연근로자06", "job_type": "조리원",
       "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}}


def req(i, rtype, status, start="2026-12-09", days=1, hours=None, **kw):
    return {"id": i, "employee_id": 6, "request_type": rtype, "timing": kw.get("timing", "사전"),
            "start_date": start, "end_date": start, "start_time": kw.get("start_time"), "end_time": kw.get("end_time"),
            "time_kind": kw.get("time_kind"),
            "half_day": None, "days": days, "hours": hours, "memo": None, "place": kw.get("place"),
            "purpose": kw.get("purpose"), "late_reason": kw.get("late_reason"), "status": status,
            "decision_reason": kw.get("decision_reason"), "cancel_reason": kw.get("cancel_reason"),
            "cancel_requested_at": None, "decided_at": None, "created_at": "2026-11-29T01:00:00+00:00",
            "employees": EMP}


REQS = [
    req(1, "연차", "신청"),
    req(2, "연차", "승인", "2026-10-12"),
    req(3, "병가(유급)", "취소요청", "2026-09-21", 2, cancel_reason="일정 변경"),
    req(4, "조합활동", "반려", "2026-11-20", 0, 2, start_time="14:00:00", end_time="16:00:00",
        place="회의실", purpose="회의", decision_reason="일정 재조정", timing="사후", late_reason="긴급"),
    req(5, "교육", "승인", "2026-11-10", place="본부", purpose="위생 교육"),
    req(6, "연차", "승인", "2026-11-25", 0.25, 2, start_time="16:00:00", end_time="18:00:00", time_kind="조퇴"),
]
CERT = {"id": 1, "employee_id": 6, "cert_type": "재직증명서", "purpose": "금융기관 제출", "submit_to": "시연은행",
        "copies": 1, "status": "발급", "decision_reason": None, "issue_no": "HM-2026-000001",
        "issued_at": "2026-11-29T01:00:00+00:00", "created_at": "2026-11-28T01:00:00+00:00",
        "employees": {**EMP, "hire_date": "2025-03-01", "retire_date": None, "status": "재직"}}
STATS = [
    {"org_path": "HQ.B.B1", "org_name": "B-1기관", "category": "연가", "request_type": "연차", "unit": "일",
     "sort_order": 10, "status": "승인", "cnt": 3, "people": 2, "days": 4, "hours": 0, "late_cnt": 0},
    {"org_path": "HQ.B.B1", "org_name": "B-1기관", "category": "연가", "request_type": "연차", "unit": "일",
     "sort_order": 10, "status": "신청", "cnt": 1, "people": 1, "days": 1, "hours": 0, "late_cnt": 1},
]
FAKE = {
    "request_types": lambda: TYPES,
    "requests_of": lambda *a, **k: [dict(r) for r in REQS],
    "scope_requests": lambda year=None, statuses=None: [r for r in REQS if not statuses or r["status"] in statuses],
    "request_history": lambda ids: [{"request_id": 1, "from_status": None, "to_status": "신청", "actor_kind": "근로자",
                                     "reason": None, "at": "2026-11-29T01:00:00+00:00"}],
    "my_leave_balance": lambda year: {"year": year, "remaining": 15, "pending": 1},
    "holidays": lambda year: ["2026-12-25"],
    "union_time_off_of": lambda eid: [],
    "leave_transactions_of": lambda *a: [{"id": 1, "transaction_type": "발생", "days": 15, "transaction_date": "2026-03-01",
                                          "source_id": None, "reason_code": None}],
    "training_completions_of": lambda eid: [{"completed_at": "2026-11-20T05:00:00+00:00", "confirmed_by": None,
                                             "safety_trainings": {"title": "정기 안전보건교육", "start_date": "2026-10-01",
                                                                  "due_date": "2026-12-31"}}],
    "my_employee": lambda eid: {**EMP, "hire_date": "2025-03-01", "status": "재직"},
    "my_entitlements": lambda eid: [{"leave_year": 2026, "leave_type": "연차", "granted_days": 15, "grant_date": "2026-03-01",
                                     "effective_from": "2026-03-01", "effective_to": "2027-02-28"}],
    "notices": lambda: [],
    "organizations": lambda: [{"id": 1, "name": "B-1기관", "path": "HQ.B.B1", "level": 2, "has_safety_committee": False}],
    "my_read_notice_ids": lambda uid: set(),
    "notice_read_counts": lambda ids: {},
    "current_user_id": lambda: "00000000-0000-0000-0000-000000000001",
    "pending_counts": lambda: {"신청": 1, "취소요청": 1, "증명서": 1},
    "certificates_of": lambda eid: [CERT, {**CERT, "id": 2, "status": "신청", "issue_no": None,
                                           "cert_type": "경력증명서"}],
    "scope_certificates": lambda statuses=None: [{**CERT, "id": 2, "status": "신청", "issue_no": None}],
    "request_stats": lambda year: STATS,
    "leave_usage_stats": lambda year: [{"org_path": "HQ.B.B1", "org_name": "B-1기관", "people": 6, "granted": 90,
                                        "used": 10, "remaining": 80}],
    "scope_employees": lambda: [{"id": 6, "employee_no": "demo-worker6", "name": "시연근로자06", "job_type": "조리원",
                                 "status": "재직", "hire_date": "2025-03-01", "org_id": 1,
                                 "organizations": {"name": "B-1기관", "path": "HQ.B.B1", "level": 2}}],
    "scope_quotas": lambda year: [{"org_id": 1, "job_type": "조리원", "year": year, "quota": 1,
                                   "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}}],
    "scope_leave_transactions": lambda year: [{"employee_id": 6, "transaction_type": "발생", "days": 15},
                                              {"employee_id": 6, "transaction_type": "사용", "days": -1}],
    "scope_union_time_off": lambda: [],
    "org_weather_points": lambda: [{"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "weather_nx": 61,
                                    "weather_ny": 125, "air_station": "송파구"}],
    "job_grades": lambda: [{"name": "사원", "sort_order": 1, "max_step": 10, "step_interval_years": 3, "hold_review_years": 1},
                           {"name": "대리", "sort_order": 2, "max_step": 10, "step_interval_years": 3, "hold_review_years": 1}],
    "grade_history": lambda eid: [],
    "scope_holds": lambda: {},
    "certificate_file_history": lambda ids: [],
    "role_grants_list": lambda: [{"id": 1, "user_id": "00000000-0000-0000-0000-000000000001", "area": "인사복무",
                                  "scope_path": "HQ.B.B1", "scope_mode": "self", "granted_at": "2026-11-26T00:00:00+00:00",
                                  "expires_at": None, "memo": None}],
    "officials_list": lambda: [],
    "trainings": lambda: [{"id": 1, "org_id": None, "title": "정기 안전보건교육", "description": "가상", "link_url": None,
                           "start_date": "2026-10-01", "due_date": "2026-12-31", "created_at": "2026-10-01T00:00:00+00:00"}],
    "my_training_completions": lambda eid: [],
    "training_completions": lambda ids: [],
    "evaluations_of": lambda eid: [{"id": 1, "eval_year": 2025, "rating": "C", "entered_by": None,
                                    "entered_at": "2026-01-10T01:00:00+00:00"}],
    "save_evaluation": lambda *a: None,
    "audit_logs": lambda *a, **k: [],
    "employee_no_by_user": lambda: {},
    "session_client": lambda: object(),
    "write_audit": lambda *a, **k: None,
}

WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase",
                   employee_id=6, hire_date="2025-03-01", job_type="조리원")
ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")


@pytest.fixture
def fake_db(monkeypatch):
    for name, fn in FAKE.items():
        monkeypatch.setattr(db, name, fn)
    # 공공 API: 키 없는 클라이언트 (네트워크 호출 없이 샘플 데이터)
    from core import apis
    monkeypatch.setattr(apis, "_default_client", apis.PublicApiClient(settings=lambda name: None, use_cache=False))


def run_page(path: str, user: auth.User) -> AppTest:
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def _pages(user):
    return [auth.MENUS[k][0] for k in auth.menus_for(user.role, user.areas)]


@pytest.mark.parametrize("user", [WORKER, ORG2, ADMIN], ids=["worker", "org2_admin", "system_admin"])
def test_every_page_of_role_opens_without_error(fake_db, user):
    for path in _pages(user):
        at = run_page(path, user)
        assert not at.exception, (path, [e.value for e in at.exception])
        assert not [e for e in at.error if "권한" in e.value], path


@pytest.mark.parametrize("user, foreign", [
    (WORKER, "pages/admin/approvals.py"), (WORKER, "pages/admin/home.py"), (WORKER, "pages/admin/workers.py"),
    (ORG2, "pages/worker/apply.py"), (ORG2, "pages/worker/home.py"), (ORG2, "pages/admin/audit.py"),
    (ADMIN, "pages/worker/apply.py"), (ADMIN, "pages/admin/approvals.py"), (ADMIN, "pages/admin/workers.py"),
])
def test_other_role_page_is_blocked_on_direct_access(fake_db, user, foreign):
    at = run_page(foreign, user)
    assert any("권한" in e.value for e in at.error), foreign


def test_approval_page_shows_decision_buttons_and_requires_reason(fake_db):
    at = run_page("pages/admin/approvals.py", ORG2)
    labels = {b.label: b for b in at.button}
    assert {"승인", "반려", "취소 승인", "취소요청 반려"} <= set(labels)
    assert labels["반려"].disabled and labels["취소요청 반려"].disabled   # 사유 없으면 비활성


def test_worker_apply_blocks_union_activity_without_designation(fake_db):
    at = run_page("pages/worker/apply.py", WORKER)
    at.selectbox[0].set_value("조합활동").run()
    assert any("근로시간면제자" in w.value for w in at.warning)
    assert [b for b in at.button if b.label == "신청하기"][0].disabled


def test_worker_apply_annual_hourly_needs_time_kind_and_converts_to_days(fake_db):
    at = run_page("pages/worker/apply.py", WORKER)
    unit = [r for r in at.radio if r.label == "사용 단위"][0]
    assert unit.options == ["종일", "오전 반가", "오후 반가", "시간 단위"]
    unit.set_value("시간 단위").run()
    kinds = [r for r in at.radio if r.label == "구분"][0]
    assert kinds.options == ["조퇴", "외출", "지각"]
    assert any("0.25일" in i.value and "차감" in i.value for i in at.info)   # 기본 16~18시 2시간 → 0.25일


def test_certificate_tab_offers_download_for_issued_only(fake_db):
    at = run_page("pages/worker/requests.py", WORKER)
    assert not at.exception
    assert any(t.label.startswith("증명서") for t in at.tabs)
    assert [b for b in at.button if b.label == "신청 취소"]          # 발급 대기 건은 취소 가능


def test_admin_approvals_has_certificate_issue_buttons(fake_db):
    at = run_page("pages/admin/approvals.py", ORG2)
    issue = [b for b in at.button if b.label == "③ 발급"]
    assert issue and issue[0].disabled                                  # PDF 가 없으면 발급 불가
    assert any("실제 직인 스캔본을 시연 환경에 올리지 마세요" in w.value for w in at.warning)


def test_system_admin_pages_never_load_individual_ratings(fake_db, monkeypatch):
    """시스템 관리자 화면 어디에서도 개인별 평가 등급을 불러오거나 보여 주지 않는다 (설계서 5.5·6.3)."""
    calls = []
    monkeypatch.setattr(db, "evaluations_of", lambda eid: calls.append(eid) or [{"id": 1, "eval_year": 2025,
                        "rating": "C", "entered_by": None, "entered_at": "2026-01-10T01:00:00+00:00"}])
    for path in _pages(ADMIN):
        at = run_page(path, ADMIN)
        assert not at.exception, (path, [e.value for e in at.exception])
        assert not [d for d in at.dataframe if {"평가 연도", "등급", "평가 등급"} & set(d.value.columns)], path
    assert calls == []
    src = "".join((ROOT / p).read_text(encoding="utf-8") for p in _pages(ADMIN))
    assert src.count("evaluations_of") == 1 and "if can_rate:" in src           # 직원관리의 권한 확인 뒤에서만
