"""화면 공통 도우미·DB 오류 문구·연차 사용률 (Supabase 없이 시험)."""

from datetime import date
from decimal import Decimal

from pathlib import Path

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


# ---------------------------------------------------------------------------
# 배포 뒤 옛 core 모듈이 남는 문제 (2026-12-06: 새 페이지 + 옛 core.db → "처리하지 못했습니다")
# ---------------------------------------------------------------------------
def test_reload_if_changed_reloads_all_core_modules_in_order_when_a_file_changed():
    import sys
    import core

    reloaded = []
    newer = lambda path: 4_000_000_000.0 if path.endswith("db.py") else 0.0      # noqa: E731
    changed = core.reload_if_changed(reload=lambda m: reloaded.append(m.__name__), getmtime=newer)
    assert changed == ["core.db"]
    loaded = [n for n in core.RELOAD_ORDER if n in sys.modules]
    assert reloaded == loaded                                       # 하나만 바뀌어도 전체를 의존 순서대로
    order = core.RELOAD_ORDER
    assert order.index("core.config") < order.index("core.db") < order.index("core.ui") < order.index("core.employees")
    assert order.index("core.db") < order.index("core.auth") and order.index("core.rules") < order.index("core.service")
    assert core.reload_if_changed(reload=lambda m: reloaded.append("again"), getmtime=lambda p: 0.0) == []
    assert "again" not in reloaded                                  # 바뀐 것이 없으면 다시 불러오지 않음


def test_reload_order_covers_every_core_module():
    from pathlib import Path
    import core

    files = {f"core.{p.stem}" for p in (Path(core.__file__).parent).glob("*.py") if p.stem != "__init__"}
    assert files == set(core.RELOAD_ORDER)


def test_app_calls_reload_before_pages_run():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert src.index("getattr(core, \"reload_if_changed\", None)") < src.index("_reload()") < src.index("st.set_page_config")


def test_codeless_error_shows_only_its_kind_and_logs_safely(caplog):
    from core import db

    class FakeAPIError(Exception):
        def __init__(self, code, message, details=None, hint=None):
            super().__init__(message)
            self.code, self.message, self.details, self.hint = code, message, details, hint

    assert db.friendly_error(ConnectionError("x")) == "처리하지 못했습니다. 잠시 후 다시 시도하세요. (오류 종류 ConnectionError)"
    assert db.friendly_error(FakeAPIError("42703", "column x does not exist")).endswith("(오류 코드 42703)")
    with caplog.at_level("WARNING", logger="hanmaum.db"):
        db.log_error(FakeAPIError("23505", "duplicate key", details="Key (employee_no)=(demo-worker6) already exists"), "employees")
        db.log_error(FakeAPIError("P0001", "적용일은 입사일(2025-03-01) 이후여야 합니다"), "rpc")
    text = caplog.text
    assert "where=employees" in text and "code=23505" in text and "duplicate key" in text
    assert "demo-worker6" not in text                                   # details(행 값)는 남기지 않음
    assert "2025-03-01" not in text and "code=P0001" in text            # 업무 규칙 메시지는 코드만
