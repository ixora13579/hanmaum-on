"""안전교육 화면 시험 (설계서 9장, 02_rls.sql 13번).

- 직원: 보이는 교육·상태(미이수/이수·확인대기/이수·확인완료), 링크 버튼, 수강 확인 후 이수 등록,
  기간 전·이미 이수면 버튼 꺼짐, 이수 로그기록(교육 번호만)
- 관리자: '안전' 권한자·시스템 관리자만 메뉴, 대상자 수·이수자 수·이수율·확인 대기, [확인] → 내 계정,
  교육 등록(https 링크, 마감 ≥ 시작, 대상 기관은 내 '안전' 범위 안, 전체 기관은 시스템 관리자만),
  '인사복무' 권한이 없으면 대상자 수 대신 안내
"""

from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, db
from core import trainings as tr

ROOT = Path(__file__).resolve().parent.parent
TODAY = date.today()
ORGS = [{"id": 1, "name": "본부", "path": "HQ", "level": 0}, {"id": 2, "name": "A기관", "path": "HQ.A", "level": 1},
        {"id": 3, "name": "B기관", "path": "HQ.B", "level": 1}, {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2},
        {"id": 13, "name": "B-2기관", "path": "HQ.B.B2", "level": 2}]
T_ALL = {"id": 1, "org_id": None, "title": "정기 안전보건교육", "description": "전 직원 (가상)",
         "link_url": "https://www.kosha.or.kr", "start_date": str(TODAY - timedelta(days=30)),
         "due_date": str(TODAY + timedelta(days=30)), "created_at": "2026-10-01T00:00:00+00:00"}
T_B = {**T_ALL, "id": 2, "org_id": 3, "title": "B기관 동절기 안전교육", "link_url": None}
T_FUTURE = {**T_ALL, "id": 3, "title": "다음 달 교육", "start_date": str(TODAY + timedelta(days=10)),
            "due_date": str(TODAY + timedelta(days=40))}


def emp(i, path, org="B-1기관", status="재직"):
    return {"id": i, "employee_no": f"demo-worker{i}", "name": f"시연근로자{i:02d}", "status": status,
            "organizations": {"name": org, "path": path, "level": path.count(".")}}


EMPS = [emp(5, "HQ.B.B1"), emp(6, "HQ.B.B1"), emp(8, "HQ.B.B2", "B-2기관"), emp(10, "HQ.A", "A기관"),
        emp(20, "HQ.B.B1", status="퇴직")]
COMPS = [{"training_id": 1, "employee_id": 5, "completed_at": "2026-12-01T01:00:00+00:00", "confirmed_by": None,
          "employees": {"employee_no": "demo-worker5", "name": "시연근로자05", "organizations": {"name": "B-1기관"}}},
         {"training_id": 1, "employee_id": 6, "completed_at": "2026-12-02T01:00:00+00:00", "confirmed_by": "u-org2",
          "employees": {"employee_no": "demo-worker6", "name": "시연근로자06", "organizations": {"name": "B-1기관"}}}]


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_status_and_block_reasons():
    assert tr.status_of(None) == "미이수"
    assert tr.status_of({"confirmed_by": None}) == "이수 · 확인대기"
    assert tr.status_of({"confirmed_by": "u"}) == "이수 · 확인완료"
    assert tr.complete_block_reason(T_ALL, None, TODAY) is None
    assert "기간 전" in tr.complete_block_reason(T_FUTURE, None, TODAY)
    assert "이미" in tr.complete_block_reason(T_ALL, {"confirmed_by": None}, TODAY)


def test_targets_and_stats_follow_training_org_and_my_scope():
    by_id = {o["id"]: o for o in ORGS}
    scopes_org2 = [("HQ.B.B1", "self")]
    assert [e["id"] for e in tr.targets(T_ALL, EMPS, by_id, scopes_org2, False)] == [5, 6]       # 퇴직자·범위 밖 제외
    assert [e["id"] for e in tr.targets(T_B, EMPS, by_id, [("HQ.B", "subtree")], False)] == [5, 6, 8]
    assert [e["id"] for e in tr.targets(T_ALL, EMPS, by_id, [], True)] == [5, 6, 8, 10]          # 시스템 관리자: 전체
    s = tr.stats(tr.targets(T_ALL, EMPS, by_id, scopes_org2, False), COMPS)
    assert (s["targets"], s["done"], s["rate"]) == (2, 2, 100.0) and [c["employee_id"] for c in s["pending"]] == [5]
    assert tr.stats([], COMPS)["rate"] == 0.0


def test_org_choices_within_safety_scope():
    assert [o["path"] for o in tr.org_choices(ORGS, [("HQ.B", "subtree")], False)] == ["HQ.B", "HQ.B.B1", "HQ.B.B2"]
    assert [o["path"] for o in tr.org_choices(ORGS, [("HQ.B.B1", "self")], False)] == ["HQ.B.B1"]
    assert len(tr.org_choices(ORGS, [], True)) == len(ORGS)
    assert tr.safety_scopes((("인사복무", "HQ.B", "subtree"), ("안전", "HQ.B.B1", "self"))) == [("HQ.B.B1", "self")]


def test_form_problems():
    d = TODAY
    assert tr.form_problems("교육", "https://x.example", d, d, True) == []
    assert "https://" in tr.form_problems("교육", "http://x", d, d, True)[0]
    assert "마감일은 시작일 이후" in tr.form_problems("교육", "", d, d - timedelta(days=1), True)[0]
    assert set(tr.form_problems("", "", None, None, False)) == {"제목을 입력하세요.", "시작일과 마감일을 선택하세요.",
                                                               "대상 기관을 선택하세요."}


def test_menus():
    assert "my_trainings" in auth.menus_for("worker", ())
    assert "trainings" not in auth.menus_for("worker", ())
    assert "trainings" in auth.menus_for("org2_admin", ("소통", "안전", "인사복무"))
    assert "trainings" not in auth.menus_for("org2_admin", ("인사복무", "소통"))          # '안전' 권한 없으면 없음
    assert "trainings" in auth.menus_for("system_admin", ("시스템",))


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.completes, self.confirms, self.creates = [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "trainings", lambda: [dict(T_ALL), dict(T_B), dict(T_FUTURE)])
    monkeypatch.setattr(db, "organizations", lambda: ORGS)
    monkeypatch.setattr(db, "my_training_completions",
                        lambda eid: [{"training_id": 2, "completed_at": "2026-12-03T01:00:00+00:00", "confirmed_by": None}])
    monkeypatch.setattr(db, "complete_training", lambda t, e: calls.completes.append((t, e)))
    monkeypatch.setattr(db, "training_completions", lambda ids: [dict(c) for c in COMPS])
    monkeypatch.setattr(db, "scope_employees", lambda: [dict(e) for e in EMPS])
    monkeypatch.setattr(db, "current_user_id", lambda: "u-org2")
    monkeypatch.setattr(db, "confirm_training", lambda t, e, me: calls.confirms.append((t, e, me)))
    monkeypatch.setattr(db, "create_training", lambda *a: calls.creates.append(a))
    return calls


WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase", employee_id=6)
ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")
SAFETY_ONLY = auth.User("demo-x", "안전담당", "B-1기관", "HQ.B.B1", "org2_admin", "HQ.B.B1", "self", source="supabase",
                        areas=("안전",), grants=(("안전", "HQ.B.B1", "self"),), account_type="official")


def run(user, path):
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def test_worker_sees_status_link_and_completes_after_check(fake):
    at = run(WORKER, "pages/worker/trainings.py")
    assert not at.exception, [e.value for e in at.exception]
    titles = [m.value for m in at.markdown if m.value.startswith("**")]
    assert titles == ["**정기 안전보건교육** · 미이수", "**B기관 동절기 안전교육** · 이수 · 확인대기", "**다음 달 교육** · 미이수"]
    done = [b for b in at.button if b.label == "이수 완료"]
    assert [b.disabled for b in done] == [True, True]                           # 이수한 교육은 버튼 자체가 없음
    assert [c.disabled for c in at.checkbox] == [False, True]                   # 확인 전 / 기간 전
    assert [x.value for x in at.success] == ["이수 완료(2026-12-03 10:00 한국 시간)"]   # 01:00 UTC → 10:00 KST
    at.checkbox[0].check().run()
    [b for b in at.button if b.label == "이수 완료"][0].click().run()
    assert fake.completes == [(1, 6)]
    assert any("기간 전" in c.value for c in at.caption)


def test_admin_stats_and_confirm(fake):
    at = run(ORG2, "pages/admin/trainings.py")
    assert not at.exception, [e.value for e in at.exception]
    first = [m.value for m in at.metric][:3]                                    # 첫 교육(전체 대상)의 지표
    assert first == ["2명", "2명", "100.0%"]
    assert [m.value for m in at.metric][3:6] == ["2명", "0명", "0.0%"]            # B기관 교육: B-1 대상 2명, 이수 0
    assert any("확인 대기 1건" in e.label for e in at.expander)
    assert any("시****05" in m.value for m in at.markdown)
    [b for b in at.button if b.label == "확인"][0].click().run()
    assert fake.confirms == [(1, 5, "u-org2")]


def test_admin_register_validates_and_limits_targets(fake):
    at = run(ORG2, "pages/admin/trainings.py")
    sel = [s for s in at.selectbox if s.label == "대상 기관"][0]
    assert sel.options == ["B-1기관 (HQ.B.B1) 및 하위 기관"]                    # demo-org2: B-1 self 만, 전체 기관 없음
    [t for t in at.text_input if t.label == "제목"][0].set_value("동절기 교육")
    [t for t in at.text_input if t.label.startswith("교육 링크")][0].set_value("http://bad")
    at.button[-1].click().run()
    assert any("https://" in e.value for e in at.error) and fake.creates == []


def test_system_admin_can_target_all_orgs(fake):
    at = run(ADMIN, "pages/admin/trainings.py")
    assert not at.exception, [e.value for e in at.exception]
    sel = [s for s in at.selectbox if s.label == "대상 기관"][0]
    assert sel.options[0] == "전체 기관 (시스템 관리자만)" and len(sel.options) == len(ORGS) + 1
    [t for t in at.text_input if t.label == "제목"][0].set_value("전 직원 교육")
    [d for d in at.date_input if d.label == "마감일"][0].set_value(TODAY + timedelta(days=10))
    sel.set_value("ALL")
    [b for b in at.button if b.label == "교육 등록"][0].click().run()
    assert fake.creates and fake.creates[0][0] is None and fake.creates[0][1] == "전 직원 교육"


def test_safety_only_admin_is_told_targets_cannot_be_counted(fake):
    at = run(SAFETY_ONLY, "pages/admin/trainings.py")
    assert not at.exception, [e.value for e in at.exception]
    assert any("'인사복무' 권한이 없어 직원 명단을 볼 수 없습니다" in w.value for w in at.warning)
    assert not at.metric and [b for b in at.button if b.label == "확인"]          # 확인은 가능


def test_worker_and_non_safety_admin_blocked_from_admin_page(fake):
    for user in (WORKER, replace(ORG2, areas=("인사복무", "소통"))):
        at = run(user, "pages/admin/trainings.py")
        assert any("권한" in e.value for e in at.error)


def test_no_cache_no_service_key():
    for path in ("pages/worker/trainings.py", "pages/admin/trainings.py", "core/trainings.py"):
        src = (ROOT / path).read_text(encoding="utf-8")
        assert "st.cache" not in src and "service_role" not in src


def test_done_text_is_korean_time():
    assert tr.done_text({"completed_at": "2026-12-05T15:30:00+00:00"}) == "이수 완료(2026-12-06 00:30 한국 시간)"
    from core.ui import fmt_kst
    assert fmt_kst("2026-12-03T01:00:00Z") == "2026-12-03 10:00"              # 공용 함수 사용
