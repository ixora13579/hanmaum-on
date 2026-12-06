"""권한관리 시험 (설계서 4.2, 4.3, 6.3).

- 시스템 관리자: 목록(이름 가림·상태·만료 임박)·거르기, 부여(직원 계정 제외·본인 제외·본부는 해당 기관만·
  이미 있는 권한 안내), 회수(사유 필수·만료일을 지금으로, 행 삭제 없음), 만료일 연장(만료일만)
- 다른 관리자: 내 권한만, 부여·회수 버튼 없음
- 근로자: 메뉴 없음, 직접 열어도 막힘
"""

from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, db
from core import roles as rl

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
ME = "u-admin"
ORGS = [{"id": 1, "name": "본부", "path": "HQ", "level": 0}, {"id": 2, "name": "B기관", "path": "HQ.B", "level": 1},
        {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2}]
OFFICIALS = [
    {"user_id": ME, "official_no": "demo-admin", "name": "정관리", "status": "재직", "organizations": {"name": "A기관", "path": "HQ.A"}},
    {"user_id": "u-org2", "official_no": "demo-org2", "name": "최이차", "status": "재직", "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}},
    {"user_id": "u-hq", "official_no": "demo-hq", "name": "한본부", "status": "재직", "organizations": {"name": "본부", "path": "HQ"}},
    {"user_id": "u-old", "official_no": "demo-old", "name": "퇴직자", "status": "퇴직", "organizations": {"name": "본부", "path": "HQ"}},
]


def g(i, uid, area, path, mode="self", expires=None, granted="2026-11-26T00:00:00+00:00", memo=None):
    return {"id": i, "user_id": uid, "area": area, "scope_path": path, "scope_mode": mode,
            "granted_at": granted, "expires_at": expires, "memo": memo}


GRANTS = [g(1, ME, "시스템", "HQ", "subtree"),
          g(2, "u-org2", "인사복무", "HQ.B.B1"),
          g(3, "u-org2", "소통", "HQ.B.B1", expires="2026-12-20T14:59:59+00:00"),       # 만료 임박
          g(4, "u-hq", "안전", "HQ", expires="2026-12-01T00:00:00+00:00")]              # 만료(회수)


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_status_valid_soon_expired_matches_has_scope():
    assert [rl.status(x, NOW) for x in GRANTS] == ["유효", "유효", "만료 임박", "만료"]
    assert rl.status(g(9, "x", "안전", "HQ", expires=NOW.isoformat()), NOW) == "만료"      # 지금 = 만료 (> now 만 유효)
    assert rl.status(g(9, "x", "안전", "HQ", expires=(NOW + timedelta(days=31)).isoformat()), NOW) == "유효"


def test_rows_mask_names_and_hide_account_ids():
    rows = rl.grant_rows(GRANTS, {o["user_id"]: o for o in OFFICIALS}, {o["path"]: o for o in ORGS}, NOW)
    assert rows[1] == {"관리자 계정번호": "demo-org2", "이름": "최*차", "소속 기관": "B-1기관", "영역": "인사복무",
                       "범위 기관": "B-1기관", "범위 방식": "해당 기관만", "부여일": "2026-11-26", "만료일": "없음",
                       "상태": "유효"}
    assert rows[0]["범위 방식"] == "하위 포함" and rows[2]["만료일"] == "2026-12-20"
    assert "u-org2" not in str(rows) and "최이차" not in str(rows)


def test_filters():
    assert [x["id"] for x in rl.filter_grants(GRANTS, area="소통", now=NOW)] == [3]
    assert [x["id"] for x in rl.filter_grants(GRANTS, scope_path="HQ.B.B1", now=NOW)] == [2, 3]
    assert [x["id"] for x in rl.filter_grants(GRANTS, state="만료", now=NOW)] == [4]
    assert [x["id"] for x in rl.filter_grants(GRANTS, state="만료 임박", now=NOW)] == [3]


def test_grant_problems():
    org2, me = OFFICIALS[1], OFFICIALS[0]
    today = date(2026, 12, 6)
    assert rl.grant_problems(org2, ME, "안전", "HQ.B.B1", None, GRANTS, today) == []
    assert rl.grant_problems(None, ME, "안전", "HQ.B.B1", None, GRANTS, today) == ["관리자 계정을 선택하세요."]
    assert rl.grant_problems(me, ME, "안전", "HQ", None, GRANTS, today) == ["자기 자신에게는 권한을 부여할 수 없습니다."]
    assert "재직 중인" in rl.grant_problems(OFFICIALS[3], ME, "안전", "HQ", None, GRANTS, today)[0]
    assert rl.grant_problems(org2, ME, "인사복무", "HQ.B.B1", None, GRANTS, today)[0].startswith("이미 있는 권한입니다")
    assert rl.grant_problems(OFFICIALS[2], ME, "안전", "HQ", None, GRANTS, today) == []          # 만료된 권한은 다시 부여 가능
    assert "본부(HQ) 범위로만" in rl.grant_problems(org2, ME, "시스템", "HQ.B", None, GRANTS, today)[0]
    assert "오늘 이후" in rl.grant_problems(org2, ME, "안전", "HQ.B.B1", date(2026, 12, 1), GRANTS, today)[0]
    assert set(rl.grant_problems(org2, ME, None, None, None, GRANTS, today)) == {"영역을 선택하세요.", "범위 기관을 선택하세요."}


def test_hq_is_always_self_and_expiry_is_end_of_day_kst():
    assert rl.effective_mode("HQ", "subtree") == "self" and rl.effective_mode("HQ.B", "subtree") == "subtree"
    assert rl.expires_iso(date(2026, 12, 31)) == "2026-12-31T23:59:59+09:00" and rl.expires_iso(None) is None


def test_revoke_and_extend_problems():
    assert rl.revoke_problems(GRANTS[1], "  ", ME) == ["회수 사유를 입력하세요."]
    assert rl.revoke_problems(GRANTS[1], "업무 종료", ME) == []
    assert rl.revoke_problems(GRANTS[0], "x", ME) == ["자기 자신의 권한은 회수할 수 없습니다."]
    assert rl.revoke_problems(GRANTS[3], "x", ME) == ["이미 만료된 권한입니다."]
    assert rl.extend_problems(GRANTS[2], None, False, ME)[0].startswith("새 만료일을 선택")
    assert rl.extend_problems(GRANTS[2], None, True, ME) == []
    assert rl.extend_problems(GRANTS[2], date(2027, 6, 30), False, ME, date(2026, 12, 6)) == []
    assert rl.append_memo("부여", "회수: 업무 종료", date(2026, 12, 6)) == "부여\n[2026-12-06] 회수: 업무 종료"


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.inserts, self.updates, self.audits, self.reads = [], [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "role_grants_list", lambda: calls.reads.append("grants") or [dict(x) for x in GRANTS])
    monkeypatch.setattr(db, "organizations", lambda: ORGS)
    monkeypatch.setattr(db, "officials_list", lambda: [dict(o) for o in OFFICIALS])
    monkeypatch.setattr(db, "current_user_id", lambda: ME)
    monkeypatch.setattr(db, "grant_role", lambda *a: calls.inserts.append(a))
    monkeypatch.setattr(db, "update_role_grant", lambda i, v: calls.updates.append((i, v)))
    monkeypatch.setattr(db, "write_audit", lambda *a, **k: calls.audits.append(a))
    return calls


ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")
ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase", employee_id=6)


def run(user):
    at = AppTest.from_file(str(ROOT / "pages" / "admin" / "roles.py"), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def sel(at, label):
    return [s for s in at.selectbox if s.label == label][-1]


def btn(at, label):
    return [b for b in at.button if b.label == label][0]


def test_sysadmin_list_filters_and_tabs(fake):
    at = run(ADMIN)
    assert not at.exception, [e.value for e in at.exception]
    table = at.dataframe[0].value
    assert list(table.columns) == ["관리자 계정번호", "이름", "소속 기관", "영역", "범위 기관", "범위 방식", "부여일", "만료일", "상태"]
    assert "최이차" not in table.to_string()
    assert [t.label for t in at.tabs] == ["권한 부여", "권한 회수", "만료일 연장"]
    at.selectbox[2].set_value("만료").run()                                       # 상태 거르기
    assert list(at.dataframe[0].value["관리자 계정번호"]) == ["demo-hq"]


def test_grant_target_list_excludes_self_and_retired(fake):
    at = run(ADMIN)
    assert sel(at, "관리자 계정").options == [rl.official_label(OFFICIALS[1]), rl.official_label(OFFICIALS[2])]
    assert any("자기 자신에게는 부여할 수 없습니다" in c.value for c in at.caption)


def test_grant_safety_to_org2_b1(fake):
    at = run(ADMIN)
    sel(at, "관리자 계정").set_value("u-org2")
    sel(at, "영역").set_value("안전")
    sel(at, "범위 기관").set_value("HQ.B.B1").run()
    btn(at, "권한 부여").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert fake.inserts == [("u-org2", "안전", "HQ.B.B1", "self", None, None)]


def test_hq_scope_fixes_mode_to_self(fake):
    at = run(ADMIN)
    sel(at, "관리자 계정").set_value("u-org2")
    sel(at, "영역").set_value("안전")
    sel(at, "범위 기관").set_value("HQ").run()
    radio = [r for r in at.radio if r.label == "범위 방식"][0]
    assert radio.disabled and any("해당 기관만'으로 고정" in c.value for c in at.caption)
    btn(at, "권한 부여").click().run()
    assert fake.inserts[-1][3] == "self"


def test_existing_grant_is_announced_and_not_inserted(fake):
    at = run(ADMIN)
    sel(at, "관리자 계정").set_value("u-org2")
    sel(at, "영역").set_value("인사복무")
    sel(at, "범위 기관").set_value("HQ.B.B1").run()
    assert any("이미 있는 권한입니다" in i.value for i in at.info)
    btn(at, "권한 부여").click().run()
    assert fake.inserts == [] and fake.updates == []


def test_regrant_of_revoked_grant_reactivates_same_row(fake):
    at = run(ADMIN)
    sel(at, "관리자 계정").set_value("u-hq")
    sel(at, "영역").set_value("안전")
    sel(at, "범위 기관").set_value("HQ").run()
    btn(at, "권한 부여").click().run()
    assert fake.inserts == []
    gid, values = fake.updates[-1]
    assert gid == 4 and values["expires_at"] is None and "다시 부여" in values["memo"]
    assert fake.audits[-1][:3] == ("권한 다시 부여", "role_grants", "4")


def test_revoke_needs_reason_and_sets_expiry_now(fake):
    at = run(ADMIN)
    assert btn(at, "권한 회수").disabled                                          # 사유 전에는 꺼짐
    picks = sel(at, "회수할 권한")
    assert 1 not in picks.options and 4 not in picks.options                     # 본인·만료 권한 제외
    picks.set_value(3).run()
    assert btn(at, "권한 회수").disabled
    [t for t in at.text_input if t.label == "회수 사유 (필수)"][0].set_value("업무 종료").run()
    assert not btn(at, "권한 회수").disabled
    btn(at, "권한 회수").click().run()
    gid, values = fake.updates[-1]
    assert gid == 3 and set(values) == {"expires_at", "memo"}                    # 삭제가 아니라 만료일 변경
    assert rl.to_dt(values["expires_at"]) <= datetime.now(timezone.utc) and "회수: 업무 종료" in values["memo"]
    assert fake.audits[-1] == ("권한 회수", "role_grants", "3", {"changed": ["expires_at", "memo"]})
    assert "업무 종료" not in str(fake.audits)                                     # 로그에는 항목 이름만


def test_extend_changes_only_expiry(fake):
    at = run(ADMIN)
    assert 4 not in sel(at, "권한").options                                       # 만료 권한은 연장 대상 아님
    sel(at, "권한").set_value(3)
    [d for d in at.date_input if d.label == "새 만료일"][0].set_value(date(2027, 6, 30))
    btn(at, "만료일 저장").click().run()
    assert fake.updates[-1] == (3, {"expires_at": "2027-06-30T23:59:59+09:00"})
    assert fake.audits[-1] == ("권한 만료일 변경", "role_grants", "3", {"changed": ["expires_at"]})


def test_other_admin_sees_only_my_grants_without_buttons(fake, monkeypatch):
    monkeypatch.setattr(db, "current_user_id", lambda: "u-org2")
    monkeypatch.setattr(db, "role_grants_list", lambda: [dict(x) for x in GRANTS if x["user_id"] == "u-org2"])
    at = run(ORG2)
    assert not at.exception, [e.value for e in at.exception]
    assert [s.value for s in at.subheader] == ["내 권한"]
    table = at.dataframe[0].value
    assert list(table["영역"]) == ["인사복무", "소통"] and "관리자 계정번호" not in table.columns
    assert not at.button and not at.tabs and fake.inserts == fake.updates == []


def test_worker_has_no_menu_and_direct_access_blocked(fake):
    assert "roles" not in auth.menus_for("worker", ())
    at = run(WORKER)
    assert any("권한" in e.value for e in at.error) and not at.dataframe


def test_every_selectbox_has_korean_placeholder():
    src = (ROOT / "pages" / "admin" / "roles.py").read_text(encoding="utf-8")
    assert src.count("index=None") == src.count("placeholder=") - 2               # 메모·사유 입력칸 2개 포함
    assert "Choose" not in src and "st.cache" not in src and "service_role" not in src
