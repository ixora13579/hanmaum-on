"""정정 기능·버그 수정 시험 (sql/10_corrections.sql, 설계서 5.5·5.2.8·5.3·7.5).

- 정정 화면: 시스템 관리자만, [찾기]로 그 1건만, 사유를 넣어야 버튼이 켜짐, 정정 취소·파일 무효 호출
- 취소된 이력은 줄 그어 보이고 다음 승급 가능일에서 빠짐
- 무효 파일: 직원은 내려받기 버튼이 없고, 'PDF 내려받기'는 무효 파일로 발급 불가
- 공고 '지난 공고' 탭, 로그기록 대상 한글, 커뮤니티 문구, 시연 계정(첫 로그인 비밀번호 변경 건너뛰기·안내),
  README 에 비밀번호 없음, 업로드 안내 문구
"""

from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import audit, auth, certificates as cf, db, employees as em

ROOT = Path(__file__).resolve().parent.parent
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")
ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase",
                   employee_id=6, hire_date="2025-03-01", job_type="조리원")
HIST = [
    {"history_id": 12, "employee_no": "demo-worker5", "change_type": "승급보류", "from_grade": "사원", "to_grade": "사원",
     "from_step": 2, "to_step": 2, "effective_date": "2026-06-01", "reason_code": "평가결과",
     "processed_at": "2026-12-06T01:00:00+00:00", "cancelled_at": None, "cancel_reason": None, "can_cancel": True},
    {"history_id": 11, "employee_no": "demo-worker5", "change_type": "정기승급", "from_grade": "사원", "to_grade": "사원",
     "from_step": 1, "to_step": 2, "effective_date": "2026-03-01", "reason_code": "근속 3년 충족",
     "processed_at": "2026-12-05T01:00:00+00:00", "cancelled_at": "2026-12-06T02:00:00+00:00",
     "cancel_reason": "승급일 착오", "can_cancel": False},
]
CERT = {"request_id": 7, "issue_no": "B1-2026-0001", "employee_no": "demo-worker6", "cert_type": "재직증명서",
        "status": "발급", "receive_method": "PDF 내려받기", "issued_at": "2026-12-06T01:00:00+00:00",
        "issue_org_name": "B-1기관", "has_file": True, "file_uploaded_at": "2026-12-06T00:50:00+00:00",
        "file_voided_at": None, "file_void_reason": None}


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_cancelled_history_is_struck_through_and_marked():
    rows = em.history_rows([{**h, "id": h["history_id"], "processed_by": None} for h in HIST], for_admin=False)
    assert rows[0]["상태"] == "유효" and rows[0]["변경 유형"] == "승급보류"
    assert rows[1]["상태"] == "정정 취소 (2026-12-06, 승급일 착오)"
    assert rows[1]["변경 유형"] == em.strike("정기승급") and "̶" in rows[1]["적용일"]


def test_cancelled_hold_is_not_counted_for_next_step_date():
    row = {"grade": "사원", "step": 2, "step_since": "2023-03-01"}
    holds = [{"change_type": "승급보류", "effective_date": "2026-06-01", "cancelled_at": "2026-12-06"}]
    assert em.next_step_date(row, holds) == date(2026, 3, 1)
    assert em.next_step_date(row, [{**holds[0], "cancelled_at": None}]) == date(2027, 6, 1)


def test_voided_file_status():
    c = {"status": "발급", "receive_method": "PDF 내려받기", "file_path": "7/x.pdf",
         "file_voided_at": "2026-12-06T03:00:00+00:00", "file_void_reason": "착오"}
    assert cf.receive_status(c) == "파일 무효 · 재발급 대기" and not cf.has_valid_file(c)
    assert "무효 처리됨" in cf.file_caption(c) and "착오" in cf.file_caption(c)
    assert cf.unseen_count([c]) == 0


def test_audit_target_labels_are_korean():
    assert audit.target_label("leave_requests", "21") == "휴가 신청 #21"
    assert audit.target_label("certificate_requests", "7") == "증명서 신청 #7"
    assert audit.target_label("employee_grade_history", "3") == "직무급·단계 이력 #3"
    assert audit.target_label(None, None) == "" and audit.target_label("unknown_x", "1") == "unknown_x #1"
    sql = (ROOT / "sql" / "03_functions.sql").read_text(encoding="utf-8")
    block = sql[sql.index("-- 자동 기록 대상 테이블"):sql.index("end loop", sql.index("-- 자동 기록 대상 테이블"))]
    import re
    assert set(re.findall(r"'([a-z_]+)'", block)) <= set(audit.TARGET_LABELS)      # 자동 기록 테이블 모두 한글


# ---------------------------------------------------------------------------
# 정정 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.lookups, self.cancels, self.voids = [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "correction_lookup_grade", lambda no: calls.lookups.append(("grade", no)) or [dict(h) for h in HIST])
    monkeypatch.setattr(db, "correction_lookup_certificate", lambda no: calls.lookups.append(("cert", no)) or dict(CERT))
    monkeypatch.setattr(db, "cancel_grade_history", lambda i, r: calls.cancels.append((i, r)))
    monkeypatch.setattr(db, "void_certificate_file", lambda i, r: calls.voids.append((i, r)))
    return calls


def run(user, path="pages/admin/corrections.py"):
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def test_corrections_menu_only_for_system_admin(fake):
    assert "corrections" in auth.menus_for("system_admin", ("시스템",))
    assert "corrections" not in auth.menus_for("org2_admin", ("인사복무",))
    assert "corrections" not in auth.menus_for("worker", ())
    for user in (ORG2, WORKER):
        at = run(user)
        assert any("권한" in e.value for e in at.error) and fake.lookups == []


def test_grade_cancel_needs_lookup_and_reason(fake):
    at = run(ADMIN)
    assert not at.exception, [e.value for e in at.exception]
    assert fake.lookups == [] and not at.dataframe                          # 찾기 전에는 아무것도 불러오지 않음
    at.text_input[0].set_value("demo-worker5")
    at.button[0].click().run()                                               # 직무급·단계 [찾기]
    assert fake.lookups == [("grade", "demo-worker5")]
    table = at.dataframe[0].value
    assert "이름" not in table.columns and list(table["상태"])[1].startswith("정정 취소")
    go = [b for b in at.button if b.label == "정정 취소"][0]
    assert go.disabled
    [t for t in at.text_input if t.label == "정정 사유 (필수)"][0].set_value("평가결과 입력 착오").run()
    [b for b in at.button if b.label == "정정 취소"][0].click().run()
    assert fake.cancels == [(12, "평가결과 입력 착오")]
    assert len(fake.lookups) == 1                                            # 다시 그려도 조회를 반복하지 않음


def test_certificate_void_needs_lookup_and_reason(fake):
    at = run(ADMIN)
    issue = [t for t in at.text_input if t.label == "발급번호"][0]
    issue.set_value("B1-2026-0001")
    [b for b in at.button if b.label == "찾기"][1].click().run()
    assert fake.lookups == [("cert", "B1-2026-0001")]
    assert any("B1-2026-0001" in m.value and "사번 demo-worker6" in m.value for m in at.markdown)
    assert [b for b in at.button if b.label == "파일 무효 처리"][0].disabled
    [t for t in at.text_input if t.label == "무효 사유 (필수)"][0].set_value("다른 직원 파일").run()
    [b for b in at.button if b.label == "파일 무효 처리"][0].click().run()
    assert fake.voids == [(7, "다른 직원 파일")]


def test_page_has_no_cache_and_no_names():
    src = (ROOT / "pages" / "admin" / "corrections.py").read_text(encoding="utf-8")
    assert "st.cache" not in src and "service_role" not in src and "['name']" not in src


# ---------------------------------------------------------------------------
# 버그 수정
# ---------------------------------------------------------------------------
def test_community_has_no_worker_side_wording():
    assert "근로자 측" not in (ROOT / "pages" / "community.py").read_text(encoding="utf-8")


def test_demo_accounts_skip_first_password_change_and_cannot_change():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "elif user.must_change_password and not user.is_demo_account:" in src
    assert "모든 데이터는 가상입니다. 실제 개인정보를 입력하지 마세요." in src
    assert auth.User("demo-worker6", "x", "x", "HQ", "worker").is_demo_account
    assert not auth.User("E2026001", "x", "x", "HQ", "worker").is_demo_account


def test_login_demo_list_matches_db_accounts_without_password():
    names = [a[0] for a in auth.DB_DEMO_ACCOUNTS]
    assert {"demo-admin", "demo-hq", "demo-org1", "demo-org2", "demo-worker6"} <= set(names)
    assert auth.DEMO_PASSWORD_GUIDE == "비밀번호는 제출 설명서의 시연 안내를 확인하세요."
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "DEMO_PASSWORD}" not in src and "auth.DEMO_PASSWORD)" not in src
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert auth.DEMO_PASSWORD not in readme and "demo1234" not in readme


def test_upload_caption_matches_current_widget():
    src = (ROOT / "pages" / "admin" / "approvals.py").read_text(encoding="utf-8")
    assert "Drag and drop" not in src and "[Upload]" in src


def test_notices_closed_go_to_past_tab(monkeypatch):
    now_open = {"id": 1, "type": "안전", "title": "[안전] 겨울철 한파 대비 옥외작업 안전수칙 안내", "body": "가상",
                "link_url": None, "is_global": True, "pinned": False, "start_at": "2026-12-01T00:00:00+00:00",
                "end_at": None, "author_id": None, "display_name": "전체 공지", "result_text": None,
                "notice_targets": []}
    closed = {**now_open, "id": 2, "title": "지난 안내", "end_at": "2026-12-04T14:59:00+00:00"}
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "notices", lambda: [dict(now_open), dict(closed)])
    monkeypatch.setattr(db, "organizations", lambda: [{"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2}])
    monkeypatch.setattr(db, "my_read_notice_ids", lambda uid: set())
    monkeypatch.setattr(db, "notice_read_counts", lambda ids: {})
    monkeypatch.setattr(db, "current_user_id", lambda: "u")
    monkeypatch.setattr(db, "mark_notice_read", lambda *a: None)
    at = run(WORKER, "pages/notices.py")
    assert not at.exception, [e.value for e in at.exception]
    labels = [t.label for t in at.tabs]
    assert labels[:3] == ["전체 공고", "우리 기관", "지난 공고 (1)"]
    first = at.tabs[0]
    assert any("겨울철 한파" in str(e.value) for e in first.markdown) or any("겨울철 한파" in e.label for e in first.expander)
