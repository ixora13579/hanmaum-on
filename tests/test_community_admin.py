"""커뮤니티 보완 시험 (sql/11_community_admin.sql, 설계서 5.6, 6.3).

- 상단 문구, 개설 화면(공개/비공개, 공개 범위 기본 전체, 비공개 안내)
- 비공개: 목록에는 이름·설명·'비공개'만, 승인 전 글·글쓰기 숨김, [가입 신청] → status '신청', 신청 취소
- 운영자: 가입 신청 목록(이름 가림) 승인·거절, 회원 내보내기, 정보 수정(바뀐 항목만), 삭제(확인 체크 후)
"""

from dataclasses import asdict
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, community as cm, db

ROOT = Path(__file__).resolve().parent.parent
ME = "00000000-0000-0000-0000-00000000aaaa"
OTHER = "00000000-0000-0000-0000-00000000bbbb"
ORGS = [{"id": 1, "name": "본부", "path": "HQ", "level": 0}, {"id": 3, "name": "B기관", "path": "HQ.B", "level": 1},
        {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2}]
PRIV = {"id": 7, "name": "가상 노조", "description": "조합원 소식 (가상)", "is_private": True, "scope_org_id": 3,
        "owner_id": OTHER, "created_at": "2026-12-01T00:00:00+00:00"}
MINE = {**PRIV, "id": 8, "name": "내 비공개 모임", "owner_id": ME}
POSTS = [{"id": 1, "community_id": 7, "author_id": OTHER, "title": "회원 공지", "body": "x", "link_url": None,
          "pinned": False, "hidden": False, "report_count": 0, "created_at": "2026-12-02T00:00:00+00:00"}]
PEOPLE = [{"user_id": ME, "masked_name": "시****06", "org_name": "B-1기관", "role": "운영자", "status": "승인",
           "joined_at": "2026-12-01T00:00:00+00:00"},
          {"user_id": "u5", "masked_name": "시****05", "org_name": "B-1기관", "role": "회원", "status": "신청",
           "joined_at": "2026-12-02T01:00:00+00:00"},
          {"user_id": "u9", "masked_name": "시****09", "org_name": "B-2기관", "role": "회원", "status": "승인",
           "joined_at": "2026-12-02T16:30:00+00:00"}]


def test_helpers():
    assert cm.membership(PRIV, {}, ME) is None
    assert cm.membership(PRIV, {7: {"status": "신청"}}, ME) == "신청"
    assert cm.membership(PRIV, {7: {"status": "승인"}}, ME) == "가입"
    assert cm.membership(MINE, {}, ME) == "운영"
    assert not cm.can_view_posts(PRIV, None) and not cm.can_view_posts(PRIV, "신청")
    assert cm.can_view_posts(PRIV, "가입") and cm.can_view_posts({**PRIV, "is_private": False}, None)
    assert cm.list_label(PRIV, "신청") == "가상 노조 · 비공개, 가입 신청 중"
    assert cm.edit_values(MINE, " 내 비공개 모임 ", "조합원 소식 (가상)", False) == {"is_private": False}


class Calls:
    def __init__(self):
        self.joins, self.leaves, self.posts_read, self.approves, self.removes, self.updates, self.deletes, self.creates = \
            [], [], [], [], [], [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    state = {"members": {}}
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "current_user_id", lambda: ME)
    monkeypatch.setattr(db, "organizations", lambda: ORGS)
    monkeypatch.setattr(db, "communities", lambda: [dict(PRIV), dict(MINE)])
    monkeypatch.setattr(db, "my_memberships", lambda uid: dict(state["members"]))
    monkeypatch.setattr(db, "my_reported_post_ids", lambda uid: set())
    monkeypatch.setattr(db, "community_posts", lambda cid: calls.posts_read.append(cid) or [dict(p) for p in POSTS])
    monkeypatch.setattr(db, "join_community", lambda cid, uid, private=False: calls.joins.append((cid, private)))
    monkeypatch.setattr(db, "leave_community", lambda cid, uid: calls.leaves.append(cid))
    monkeypatch.setattr(db, "community_member_list", lambda cid: [dict(p) for p in PEOPLE])
    monkeypatch.setattr(db, "approve_member", lambda cid, uid: calls.approves.append((cid, uid)))
    monkeypatch.setattr(db, "remove_member", lambda cid, uid: calls.removes.append((cid, uid)))
    monkeypatch.setattr(db, "update_community", lambda cid, v: calls.updates.append((cid, v)))
    monkeypatch.setattr(db, "delete_community", lambda cid: calls.deletes.append(cid))
    monkeypatch.setattr(db, "create_community", lambda *a, **k: calls.creates.append((a, k)) or {})
    calls.state = state
    return calls


WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase", employee_id=6)


def run(pick=None):
    at = AppTest.from_file(str(ROOT / "pages" / "community.py"), default_timeout=30)
    at.session_state["user"] = asdict(WORKER)
    if pick is not None:
        at.session_state["community_pick"] = pick
    return at.run()


def test_hero_wording():
    src = (ROOT / "pages" / "community.py").read_text(encoding="utf-8")
    assert "노조에서도 커뮤니티를 만들어 게시할 수 있습니다." in src
    assert "선거·노조 소식 등 직원 공고도 여기에 올립니다." not in src


def test_private_community_hides_posts_until_approved(fake):
    at = run(pick=7)
    assert not at.exception, [e.value for e in at.exception]
    assert any("가상 노조" in m.value for m in at.markdown) and any("🔒 비공개" in c.value for c in at.caption)
    assert fake.posts_read == [] and not [e for e in at.expander if e.label == "글쓰기"]
    assert any("운영자가 가입을 승인하면" in i.value for i in at.info)
    [b for b in at.button if b.label == "가입 신청"][0].click().run()
    assert fake.joins == [(7, True)]                                             # 비공개 → status '신청'
    assert [t.label for t in at.tabs][:2] == ["커뮤니티", "커뮤니티 개설"]          # 다른 탭은 그대로 보임


def test_pending_then_approved_member(fake):
    fake.state["members"] = {7: {"community_id": 7, "role": "회원", "status": "신청"}}
    at = run(pick=7)
    assert any("가입 신청 중입니다" in i.value for i in at.info) and fake.posts_read == []
    assert not any("비공개 커뮤니티입니다" in i.value for i in at.info)            # 안내가 겹치지 않음
    [b for b in at.button if b.label == "신청 취소"][0].click().run()
    assert fake.leaves == [7]
    fake.state["members"] = {7: {"community_id": 7, "role": "회원", "status": "승인"}}
    at = run(pick=7)
    assert fake.posts_read == [7] and [e for e in at.expander if e.label == "글쓰기"]


def test_owner_panel_approve_reject_kick_edit_delete(fake):
    at = run(pick=8)
    assert not at.exception, [e.value for e in at.exception]
    text = " ".join(m.value for m in at.markdown)
    assert "가입 신청** 1건" in text and "시****05" in " ".join(str(x.value) for x in at.markdown)
    [b for b in at.button if b.label == "승인"][0].click().run()
    assert fake.approves == [(8, "u5")]
    [b for b in at.button if b.label == "거절"][0].click().run()
    assert fake.removes == [(8, "u5")]
    [b for b in at.button if b.label == "내보내기"][0].click().run()
    assert fake.removes[-1] == (8, "u9")
    assert [b for b in at.button if b.label == "커뮤니티 삭제"][0].disabled
    assert any("글·회원 정보도 모두 함께 삭제" in w.value for w in at.warning)
    [c for c in at.checkbox if c.label.startswith("글도 함께 삭제")][0].check().run()
    [b for b in at.button if b.label == "커뮤니티 삭제"][0].click().run()
    assert fake.deletes == [8]


def test_owner_edit_saves_changed_fields(fake):
    at = run(pick=8)
    [t for t in at.text_input if t.label == "커뮤니티 이름"][0].set_value("새 이름")
    [r for r in at.radio if r.label == "공개 여부"][0].set_value("공개")
    [b for b in at.button if b.label == "저장"][0].click().run()
    assert fake.updates == [(8, {"name": "새 이름", "is_private": False})]


def test_create_private_community(fake):
    at = run()
    scope = [s for s in at.selectbox if s.label.startswith("공개 범위")][0]
    assert scope.value == 0 and scope.options[0] == "전체 기관"                    # 기본 전체
    assert any("비공개를 고르면 가입은 운영자 승인 후 가능합니다" in c.value for c in at.caption)
    [t for t in at.text_input if t.label == "커뮤니티 이름"][-1].set_value("새 비공개 모임")
    [r for r in at.radio if r.label == "공개 여부"][-1].set_value("비공개")
    [b for b in at.button if b.label == "개설"][0].click().run()
    assert fake.creates and fake.creates[0][1] == {"is_private": True}


def test_admin_account_sees_no_owner_tools(fake, monkeypatch):
    from dataclasses import replace
    admin = replace(auth.DEMO_USERS["demo-org1"], source="supabase")
    monkeypatch.setattr(db, "communities", lambda: [{**PRIV, "is_private": False}])
    at = AppTest.from_file(str(ROOT / "pages" / "community.py"), default_timeout=30)
    at.session_state["user"] = asdict(admin)
    at.run()
    assert not at.exception and not [e for e in at.expander if e.label == "운영자 메뉴"]
    assert not [b for b in at.button if b.label in ("가입", "가입 신청", "커뮤니티 삭제")]


# ---------------------------------------------------------------------------
# 운영자 메뉴: 가입자 현황 (sql/12_community_member_org.sql)
# ---------------------------------------------------------------------------
def test_member_summary_and_rows():
    sm = cm.member_summary(PEOPLE)
    assert sm == {"approved": 2, "pending": 1, "by_org": {"B-1기관": 1, "B-2기관": 1}}
    rows = cm.member_rows(PEOPLE)
    assert list(rows[0]) == ["이름", "소속 기관", "역할", "상태", "가입일"]
    assert rows[2] == {"이름": "시****09", "소속 기관": "B-2기관", "역할": "회원", "상태": "승인",
                       "가입일": "2026-12-03 01:30"}                                 # 한국 시간 (날짜 넘어감)
    assert cm.member_summary([])["by_org"] == {}


def test_owner_menu_shows_member_status_table(fake):
    at = run(pick=8)
    assert not at.exception, [e.value for e in at.exception]
    assert [e.label for e in at.expander if e.label == "운영자 메뉴"] == ["운영자 메뉴"]
    assert any("가입자 현황** · 승인 회원 2명 · 가입 신청 1건" in m.value for m in at.markdown)
    assert any("기관별 회원 수: B-1기관 1명 · B-2기관 1명" in c.value for c in at.caption)
    table = [d.value for d in at.dataframe if "소속 기관" in d.value.columns][0]
    assert list(table.columns) == ["이름", "소속 기관", "역할", "상태", "가입일"]
    assert "시연근로자" not in table.to_string()


def test_member_counts_hidden_from_non_owners(fake):
    fake.state["members"] = {7: {"community_id": 7, "role": "회원", "status": "승인"}}
    at = run(pick=7)                                                              # 승인 회원(운영자 아님)
    text = " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.caption)
    assert not [e for e in at.expander if e.label == "운영자 메뉴"]
    assert "가입자 현황" not in text and "승인 회원" not in text and "기관별 회원 수" not in text
    assert not [d for d in at.dataframe if "소속 기관" in d.value.columns]


def test_admin_notice_wording():
    src = (ROOT / "pages" / "community.py").read_text(encoding="utf-8")
    assert "노조 등 직원이 만든 커뮤니티 글은 직원이 직접 게시합니다." in src
    assert "직원 공고(선거·노조 소식 등)는 직원이 직접 게시합니다." not in src and "운영자 관리\"" not in src
