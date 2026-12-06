"""공개 커뮤니티 시험 (설계서 2장 노사관계, 4.3, 5.3, 6.2, 7.4).

- 직원: 목록·개설·가입·글쓰기·신고 / 운영자: 상단 고정·숨김
- 기관 관리자: 열람만 (개설·글쓰기·신고·숨김 없음)
- 시스템 관리자: 열람 + 신고된 글 숨김
- 외부 링크는 https 만, 본문은 평문 (마크다운 링크로 우회 불가)
- 다른 직원 이름·회원 수 비노출
"""

import re
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, community as cm, db

ROOT = Path(__file__).resolve().parent.parent
ME = "00000000-0000-0000-0000-00000000aaaa"
OTHER = "00000000-0000-0000-0000-00000000bbbb"


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("url, ok", [
    ("", True), (None, True), ("https://vote.example", True),
    ("http://vote.example", False), ("javascript:alert(1)", False), ("https://", False),
    ("https://a b", False), ("https://" + "a" * 600, False),
])
def test_link_problem(url, ok):
    assert (cm.link_problem(url) is None) is ok


def test_plain_escapes_markdown_and_html():
    out = cm.plain("[투표](http://evil.example) ![x](http://img) <b>굵게</b>\n둘째 줄")
    assert "\\[투표\\]\\(http\\:" in out and "\\!\\[x\\]" in out and "\\<b\\>" in out
    assert out.endswith("  \n둘째 줄")


def test_post_and_community_problems():
    assert cm.post_problems("", "", None) == ["제목을 입력하세요."]
    assert cm.post_problems("제목", "본문", "http://x") == ["외부 링크는 https:// 로 시작해야 합니다."]
    assert cm.post_problems("제목", "본문", "https://x.example") == []
    assert cm.community_problems(" ") and not cm.community_problems("산안위 근로자대표 선출")


def test_scope_choices_are_all_or_my_org_and_ancestors():
    orgs = [{"id": 1, "name": "본부", "path": "HQ"}, {"id": 3, "name": "B기관", "path": "HQ.B"},
            {"id": 12, "name": "B-1기관", "path": "HQ.B.B1"}, {"id": 13, "name": "B-2기관", "path": "HQ.B.B2"},
            {"id": 4, "name": "C기관", "path": "HQ.C"}]
    choices = cm.scope_choices(orgs, "HQ.B.B1")
    assert [c[0] for c in choices] == [None, 12, 3, 1]       # 형제(B-2)·다른 기관(C)은 고를 수 없음


def test_author_label_hides_names():
    assert cm.author_label(ME, ME) == "나" and cm.author_label(OTHER, ME) == "직원"


def test_sort_posts_pinned_first_then_newest():
    posts = [{"id": 1, "pinned": False, "created_at": "2026-12-01"}, {"id": 2, "pinned": True, "created_at": "2026-11-01"},
             {"id": 3, "pinned": False, "created_at": "2026-12-03"}]
    assert [p["id"] for p in cm.sort_posts(posts)] == [2, 3, 1]


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
ORGS = [{"id": 3, "name": "B기관", "path": "HQ.B", "level": 1, "has_safety_committee": True},
        {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2, "has_safety_committee": False}]


def post(i, author, **kw):
    return {"id": i, "community_id": kw.get("cid", 1), "author_id": author, "title": kw.get("title", f"글{i}"),
            "body": kw.get("body", "본문"), "link_url": kw.get("link"), "pinned": kw.get("pinned", False),
            "hidden": kw.get("hidden", False), "report_count": kw.get("reports", 0),
            "created_at": f"2026-12-0{i}T01:00:00+00:00", "updated_at": None}


POSTS = [
    post(1, OTHER, title="근로자대표 선출 공고", body="[투표하기](http://evil.example) 외부 투표 안내",
         link="https://vote.example", pinned=True),
    post(2, ME, title="내 글"),
    post(3, OTHER, title="신고된 글", reports=2),
]


class Calls:
    def __init__(self):
        self.created_posts, self.reports, self.updates, self.joined = [], [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    comms = [{"id": 1, "name": "B-1 근로자 모임", "description": "근로자 측 공고", "scope_org_id": 12,
              "owner_id": OTHER, "created_at": "2026-11-30T00:00:00+00:00"},
             {"id": 2, "name": "내가 만든 모임", "description": None, "scope_org_id": None,
              "owner_id": ME, "created_at": "2026-11-30T00:00:00+00:00"}]
    fakes = {
        "session_client": lambda: object(),
        "current_user_id": lambda: ME,
        "organizations": lambda: ORGS,
        "communities": lambda: comms,
        "my_memberships": lambda uid: {2: {"community_id": 2, "role": "운영자", "status": "승인"}},
        "my_reported_post_ids": lambda uid: {3},
        "community_posts": lambda cid: [dict(p, community_id=cid) for p in POSTS],
        "reported_posts": lambda: [dict(POSTS[2], communities={"name": "B-1 근로자 모임", "is_private": False})],
        "create_post": lambda *a: calls.created_posts.append(a),
        "report_post": lambda *a: calls.reports.append(a),
        "update_post": lambda *a: calls.updates.append(a),
        "join_community": lambda *a: calls.joined.append(a),
        "leave_community": lambda *a: None,
        "create_community": lambda *a: {},
    }
    for name, fn in fakes.items():
        monkeypatch.setattr(db, name, fn)
    return calls


WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase",
                   employee_id=6, hire_date="2025-03-01", job_type="조리원")
ORG1 = replace(auth.DEMO_USERS["demo-org1"], source="supabase")
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")


def run(user, pick=None):
    at = AppTest.from_file(str(ROOT / "pages" / "community.py"), default_timeout=30)
    at.session_state["user"] = asdict(user)
    if pick is not None:
        at.session_state["community_pick"] = pick
    return at.run()


def labels(at):
    return [b.label for b in at.button]


def body_text(at):
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption] + [e.label for e in at.expander])


def test_worker_can_post_report_and_join_but_sees_no_names_or_counts(fake):
    at = run(WORKER)
    assert not at.exception, [e.value for e in at.exception]
    assert [t.label for t in at.tabs] == ["커뮤니티", "커뮤니티 개설"]
    assert "글쓰기" in [e.label for e in at.expander]
    assert labels(at).count("신고") == 1                          # 남의 글 1건(글1)만. 내 글·이미 신고한 글3 제외
    assert "가입" in labels(at)                                   # 운영자가 아닌 커뮤니티
    assert "숨김" not in labels(at) and "상단 고정" not in labels(at)   # 운영자가 아니면 관리 버튼 없음
    text = body_text(at)
    assert "작성 직원" in text and "작성 나" in text
    assert not re.search(r"회원\s*\d|회원 수|\d+\s*명", text) and "신고 2건" not in text   # 회원 수·신고 수 비노출


def test_owner_can_pin_and_hide(fake):
    at = run(WORKER, pick=2)
    assert not at.exception
    assert "상단 고정" in labels(at) and "숨김" in labels(at) and "고정 해제" in labels(at)
    assert "탈퇴" not in labels(at) and "가입" not in labels(at)         # 운영자는 가입·탈퇴 없음


def test_body_is_plain_text_and_only_https_link_gets_button(fake):
    at = run(WORKER)
    text = body_text(at)
    assert "\\[투표하기\\]\\(http\\:" in text                     # 마크다운 링크가 링크로 해석되지 않음
    assert any("외부 사이트로 이동합니다" in w.value for w in at.warning)


def test_http_link_is_rejected_before_saving(fake):
    at = run(WORKER)
    title = [t for t in at.text_input if t.label == "제목"][0]
    link = [t for t in at.text_input if t.label.startswith("외부 링크 (선택, https:// 만 —")][0]
    title.set_value("선거 공고")
    link.set_value("http://vote.example")
    [b for b in at.button if b.label == "게시"][0].click().run()
    assert fake.created_posts == []
    assert any("https://" in e.value for e in at.error)


def test_org_admin_reads_only(fake):
    at = run(ORG1)
    assert not at.exception
    assert [t.label for t in at.tabs] == ["커뮤니티"]
    assert "글쓰기" not in [e.label for e in at.expander]
    assert not {"신고", "숨김", "상단 고정", "가입", "게시"} & set(labels(at))
    assert any("열람만" in i.value for i in at.info)


def test_system_admin_reads_and_hides_reported_posts(fake):
    at = run(ADMIN)
    assert not at.exception
    assert [t.label for t in at.tabs] == ["커뮤니티", "신고된 글"]
    assert "숨김" in labels(at) and "신고" not in labels(at) and "글쓰기" not in [e.label for e in at.expander]
    assert "신고 2건" in body_text(at)                           # 운영 판단용 신고 수는 시스템 관리자에게만
    hide = [b for b in at.button if b.label == "숨김" and b.key.startswith("r_")][0]
    hide.click().run()
    assert fake.updates and fake.updates[-1][1] == {"hidden": True}


def test_demo_mode_needs_supabase(monkeypatch):
    monkeypatch.setattr(db, "session_client", lambda: None)
    at = run(auth.DEMO_USERS["demo-worker"])
    assert not at.exception and any("Supabase" in i.value for i in at.info)


def test_page_has_no_cache_or_service_key():
    src = (ROOT / "pages" / "community.py").read_text(encoding="utf-8")
    assert "st.cache_data" not in src and "st.cache_resource" not in src and "service_role" not in src
    assert "unsafe_allow_html" not in src
