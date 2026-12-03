"""화면 공통 도우미·DB 오류 문구·연차 사용률 (Supabase 없이 시험)."""

from datetime import date
from decimal import Decimal

import pytest

from core import auth, db, rules
from core.ui import mask_name


def test_mask_name():
    assert mask_name("홍길동") == "홍*동"
    assert mask_name("홍길") == "홍*"
    assert mask_name("남궁민수") == "남**수"
    assert mask_name("시연근로자06") == "시****06"
    assert mask_name("") == "" and mask_name(None) == ""


class _Err(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def test_friendly_error_shows_only_business_rule_messages():
    msg = "잔여 연차(신청 가능 13.0일)보다 많이 신청할 수 없습니다"
    assert db.friendly_error(_Err("P0001", msg)) == msg
    assert db.friendly_error(_Err("42501", "permission denied for table employees")) == "권한이 없습니다."
    leaked = db.friendly_error(_Err("XX000", "internal path /var/lib/postgres ..."))
    assert "postgres" not in leaked


def test_usage_summary():
    txs = [
        {"transaction_type": "발생", "days": 15.0},
        {"transaction_type": "사용", "days": -2.0},
        {"transaction_type": "사용", "days": -1.0},
        {"transaction_type": "취소", "days": 1.0},     # 승인 후 취소로 되돌림
    ]
    s = rules.usage_summary(txs)
    assert s["granted"] == 15 and s["used"] == 2 and s["remaining"] == 13
    assert s["rate"] == Decimal(2) / Decimal(15)
    assert rules.usage_summary([])["rate"] == 0


def test_profile_carries_employee_id_hire_date_and_areas():
    u = auth.user_from_profile({
        "account_type": "worker", "employee_id": 7, "employee_no": "demo-worker6", "name": "시연근로자06",
        "org_name": "B-1기관", "org_path": "HQ.B.B1", "job_type": "조리원", "hire_date": "2025-03-01",
        "must_change_password": False, "privacy_notice_ack": True, "grants": [],
    })
    assert (u.employee_id, u.hire_date, u.job_type, u.account_type) == (7, "2025-03-01", "조리원", "worker")
    o = auth.user_from_profile({
        "account_type": "official", "employee_id": None, "employee_no": "demo-org2", "name": "최이차",
        "org_name": "B-1기관", "org_path": "HQ.B.B1",
        "grants": [{"area": "소통", "scope_path": "HQ.B.B1", "scope_mode": "self"},
                   {"area": "인사복무", "scope_path": "HQ.B.B1", "scope_mode": "self"}],
    })
    assert o.is_official and o.employee_id is None and o.role == "org2_admin"
    assert o.has_area("인사복무") and not o.has_area("시스템")


def test_system_admin_without_hr_area_cannot_approve():
    # 매트릭스 4.3: 시스템 관리자는 연차 승인 ✕ → '인사복무' 영역 없음
    u = auth.user_from_profile({
        "account_type": "official", "employee_no": "demo-admin", "name": "정관리", "org_name": "A기관",
        "org_path": "HQ.A",
        "grants": [{"area": "시스템", "scope_path": "HQ", "scope_mode": "subtree"}],
    })
    assert u.role == "system_admin" and not u.has_area("인사복무")


def test_path_in_scope_matches_sql_rule():
    # sql/02_rls.sql app.path_in_scope 와 같은 규칙
    assert auth.path_in_scope("HQ.B.B1", "HQ.B", "subtree")
    assert auth.path_in_scope("HQ.B", "HQ.B", "self")
    assert not auth.path_in_scope("HQ.B.B1", "HQ.B", "self")
    assert not auth.path_in_scope("HQ.BX", "HQ.B", "subtree")       # 접두어만 같은 형제 기관 제외
    assert not auth.path_in_scope("HQ.A", "HQ", "self")


def test_scopes_for_lists_only_that_area():
    u = auth.User("demo-org1", "박일차", "B기관", "HQ.B", "org1_admin",
                  grants=(("소통", "HQ.B", "subtree"), ("인사복무", "HQ.B", "subtree")))
    assert u.scopes_for("소통") == [("HQ.B", "subtree")]
    assert u.scopes_for("안전") == []


def test_days_text_shows_hours_for_fractional_days():
    from core import service
    assert service.days_text("14.75") == "14일 6시간"
    assert service.days_text("15") == "15일"
    assert service.days_text("0.25") == "2시간"


def test_amount_text_for_hourly_annual_leave():
    from core import service
    r = {"hours": 2, "days": 0.25, "time_kind": "조퇴", "half_day": None}
    assert service.amount(r) == "2시간 (조퇴) · 0.25일 차감"
    assert service.amount({"days": 0.5, "half_day": "오전", "hours": None}) == "0.5일 (오전 반가)"


def test_modes_follow_type_flags():
    from core import service
    assert service.modes_for({"category": "공가", "allow_full_day": True, "allow_half_day": True,
                              "allow_hours": True}) == ["종일", "오전 반가", "오후 반가", "시간 단위"]
    assert service.modes_for({"category": "교육", "allow_full_day": True, "allow_half_day": True,
                              "allow_hours": True})[1] == "오전 반일"
    assert service.modes_for({"category": "육아시간", "allow_full_day": False, "allow_half_day": False,
                              "allow_hours": True}) == ["시간 단위"]


def test_certificate_render_has_no_resident_number_and_marks_demo():
    from core import certificates
    cert = {"cert_type": "경력증명서", "status": "발급", "issue_no": "HM-2026-000003", "purpose": "이직 <b>",
            "submit_to": None, "copies": 2, "issued_at": "2026-11-29T01:00:00+00:00",
            "employees": {"name": "시연근로자06", "employee_no": "demo-worker6", "job_type": "조리원",
                          "hire_date": "2025-03-01", "retire_date": None, "status": "재직",
                          "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}}}
    html = certificates.render(cert, today=date(2026, 11, 29))
    assert "HM-2026-000003" in html and "1년 8개월" in html and "시연용 가상 증명서" in html
    assert "주민등록번호" in html and "&lt;b&gt;" in html            # 미기재 안내, 입력값 이스케이프
    with pytest.raises(ValueError):
        certificates.render({**cert, "status": "신청"})
