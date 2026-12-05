"""공개 커뮤니티 (설계서 2장 노사관계, 4.3, 5.3, 6.2, 6.3, 7.4, 9장) — 직원·관리자 공통 화면

권한 (화면은 안내용, 최종 판단은 DB RLS·트리거)
- 직원(근로자 계정): 공개 커뮤니티 목록·개설(개설자 = 운영자)·가입·글쓰기·외부 링크·신고
  · 노사협의회 근로자위원·산안위 근로자대표 선출 공고, 노조 소식 등 근로자 측 공고를 직원이 직접 게시
- 커뮤니티 운영자(개설한 직원): 자기 커뮤니티 글 상단 고정·숨김
- 기관 관리자: 공개 커뮤니티 열람만 (개설·글쓰기·수정 불가 — 근로자 측 공고에 관리자가 관여하지 않음)
- 시스템 관리자: 열람 + 신고된 공개 게시글 숨김 (로그기록)
노출 제한: 회원 명단·회원 수·다른 직원 이름을 보이지 않는다. 작성자는 '나' / '직원'으로만 표시.
외부 링크는 https 만, 누르기 전에 "외부 사이트로 이동합니다" 안내 (DB 도 https 만 저장).
비공개 커뮤니티는 선택 기능이라 이 화면에서 다루지 않는다.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from core import community as cm
from core import db
from core.ui import guard, hero, need_supabase, show_error

KST = ZoneInfo("Asia/Seoul")
user = guard("community")
hero("커뮤니티", "직원이 직접 개설·운영하는 공개 커뮤니티입니다. 선거·노조 소식 등 근로자 측 공고도 여기에 올립니다.")
if need_supabase():
    st.stop()

is_worker = not user.is_official
is_sysadmin = user.role == "system_admin"
my_uid = db.current_user_id()

try:
    orgs = db.organizations()
    comms = db.communities()
    members = db.my_memberships(my_uid) if (is_worker and my_uid) else {}
    reported = db.my_reported_post_ids(my_uid) if (is_worker and my_uid) else set()
except Exception as e:
    show_error(e)
    st.stop()

org_names = {o["id"]: o["name"] for o in orgs}


def _kst(v: str | None) -> str:
    return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(KST).strftime("%Y-%m-%d %H:%M") if v else ""


def _update(post_id: int, values: dict, done: str) -> None:
    try:
        db.update_post(post_id, values)
    except Exception as e:
        show_error(e)
    else:
        st.toast(done)
        st.rerun()


def render_post(p: dict, is_owner: bool, key: str = "c") -> None:
    """글 한 건. 본문은 평문으로 보여 주고, 링크는 https 만 이동 안내와 함께 버튼으로."""
    mine = p["author_id"] == my_uid
    moderator = cm.can_moderate(is_owner, is_sysadmin)
    flags = ("📌 " if p.get("pinned") else "") + ("[숨김] " if p.get("hidden") else "")
    with st.expander(f"{flags}{cm.plain(p['title'])} — {cm.author_label(p['author_id'], my_uid)} · {_kst(p['created_at'])[:10]}"):
        if p.get("hidden"):
            st.caption("숨김 처리된 글입니다. 작성자·운영자·시스템 관리자에게만 보입니다.")
        st.markdown(cm.plain(p.get("body")) or " ")
        link = p.get("link_url") or ""
        if link.startswith("https://"):
            st.warning("외부 사이트로 이동합니다. 주소를 확인한 뒤 이동하세요.  \n" + cm.plain(link))
            st.link_button("링크 열기", link)
        meta = f"작성 {cm.author_label(p['author_id'], my_uid)} · {_kst(p['created_at'])}"
        if moderator:
            meta += f" · 신고 {p.get('report_count', 0)}건"
        st.caption(meta)

        # 신고 (직원, 본인 글 제외, 1인 1회)
        if is_worker and not mine:
            if p["id"] in reported:
                st.caption("✔ 신고한 글입니다.")
            elif st.button("신고", key=f"{key}_report_{p['id']}", help="부적절한 글을 운영자·시스템 관리자에게 알립니다"):
                try:
                    db.report_post(p["id"], my_uid)
                except Exception as e:
                    show_error(e)
                else:
                    st.toast("신고했습니다.")
                    st.rerun()

        # 운영자: 상단 고정 / 운영자·시스템 관리자: 숨김
        b1, b2, _ = st.columns([1, 1, 3])
        if is_owner and is_worker:
            if b1.button("고정 해제" if p.get("pinned") else "상단 고정", key=f"{key}_pin_{p['id']}"):
                _update(p["id"], {"pinned": not p.get("pinned")}, "변경했습니다.")
        if moderator:
            if b2.button("숨김 해제" if p.get("hidden") else "숨김", key=f"{key}_hide_{p['id']}"):
                _update(p["id"], {"hidden": not p.get("hidden")}, "변경했습니다. 로그기록에 남습니다.")

        # 작성자: 내용 수정
        if mine and is_worker:
            with st.form(f"{key}_edit_{p['id']}"):
                st.markdown("**내 글 수정**")
                title = st.text_input("제목", value=p["title"], max_chars=cm.MAX_TITLE)
                body = st.text_area("본문", value=p.get("body") or "", max_chars=cm.MAX_BODY)
                new_link = st.text_input("외부 링크 (선택, https:// 만)", value=link)
                if st.form_submit_button("저장"):
                    problems = cm.post_problems(title, body, new_link)
                    if problems:
                        for x in problems:
                            st.error(x)
                    else:
                        _update(p["id"], {"title": title.strip(), "body": body,
                                          "link_url": new_link.strip() or None}, "수정했습니다.")


tab_names = ["커뮤니티"] + (["커뮤니티 개설"] if is_worker else []) + (["신고된 글"] if is_sysadmin else [])
tabs = st.tabs(tab_names)

# =============================================================================
# 커뮤니티 목록과 글
# =============================================================================
with tabs[0]:
    if not is_worker:
        st.info("관리자 계정은 공개 커뮤니티를 열람만 합니다. 근로자 측 공고(선거·노조 소식 등)는 직원이 직접 게시합니다."
                + (" 신고된 글은 '신고된 글' 탭에서 숨길 수 있습니다." if is_sysadmin else ""))
    if not comms:
        st.info("볼 수 있는 공개 커뮤니티가 없습니다." + (" '커뮤니티 개설' 탭에서 만들 수 있습니다." if is_worker else ""))
    else:
        def _label(c: dict) -> str:
            tags = []
            if c["owner_id"] == my_uid:
                tags.append("운영")
            elif c["id"] in members:
                tags.append("가입")
            return c["name"] + (f" · {', '.join(tags)}" if tags else "")

        ids = [c["id"] for c in comms]
        by_id = {c["id"]: c for c in comms}
        cid = st.selectbox("커뮤니티", ids, format_func=lambda i: _label(by_id[i]), key="community_pick")
        c = by_id[cid]
        is_owner = c["owner_id"] == my_uid

        with st.container(border=True):
            st.markdown(f"**{cm.plain(c['name'])}**")
            if c.get("description"):
                st.markdown(cm.plain(c["description"]))
            st.caption(f"공개 범위: {cm.scope_label(c.get('scope_org_id'), org_names)}"
                       + (" · 내가 운영하는 커뮤니티" if is_owner else ""))
            if is_worker and not is_owner:
                if cid in members:
                    if st.button("탈퇴", key=f"leave_{cid}"):
                        try:
                            db.leave_community(cid, my_uid)
                        except Exception as e:
                            show_error(e)
                        else:
                            st.rerun()
                elif st.button("가입", key=f"join_{cid}", help="가입하면 목록에 '가입'으로 표시됩니다"):
                    try:
                        db.join_community(cid, my_uid)
                    except Exception as e:
                        show_error(e)
                    else:
                        st.rerun()

        if is_worker:
            with st.expander("글쓰기"):
                st.caption("선거·노조 소식 등 근로자 측 공고를 올릴 수 있습니다. "
                           "연락처·주민등록번호·건강정보 등 개인정보는 쓰지 마세요.")
                with st.form("new_post", clear_on_submit=True):
                    title = st.text_input("제목", max_chars=cm.MAX_TITLE)
                    body = st.text_area("본문", max_chars=cm.MAX_BODY)
                    link = st.text_input("외부 링크 (선택, https:// 만 — 예: 외부 투표 사이트)")
                    if st.form_submit_button("게시", type="primary"):
                        problems = cm.post_problems(title, body, link)
                        if problems:
                            for x in problems:
                                st.error(x)
                        else:
                            try:
                                db.create_post(cid, title, body, link)
                            except Exception as e:
                                show_error(e)
                            else:
                                st.success("게시했습니다.")
                                st.rerun()

        try:
            posts = cm.sort_posts(db.community_posts(cid))
        except Exception as e:
            show_error(e)
            posts = []
        if not posts:
            st.info("아직 글이 없습니다.")
        for p in posts:
            render_post(p, is_owner)

# =============================================================================
# 커뮤니티 개설 (직원만. 관리자 계정은 DB 가 거부)
# =============================================================================
if is_worker:
    with tabs[1]:
        st.caption("개설한 사람이 운영자가 됩니다. 운영자는 글을 상단에 고정하거나 숨길 수 있습니다.")
        choices = cm.scope_choices(orgs, user.org_path)
        with st.form("new_community", clear_on_submit=True):
            name = st.text_input("커뮤니티 이름", max_chars=cm.MAX_NAME)
            description = st.text_area("소개 (선택)", max_chars=500)
            scope_idx = st.selectbox("공개 범위", range(len(choices)), format_func=lambda i: choices[i][1])
            if st.form_submit_button("개설", type="primary"):
                problems = cm.community_problems(name)
                if problems:
                    for x in problems:
                        st.error(x)
                else:
                    try:
                        db.create_community(name, description, choices[scope_idx][0])
                    except db.DataError as e:
                        st.error("같은 이름의 커뮤니티가 이미 있습니다." if "이미 같은" in str(e) else str(e))
                    except Exception as e:
                        show_error(e)
                    else:
                        st.success("커뮤니티를 개설했습니다. '커뮤니티' 탭에서 확인하세요.")

# =============================================================================
# 신고된 글 (시스템 관리자: 공개 커뮤니티 신고 글 숨김, 로그기록)
# =============================================================================
if is_sysadmin:
    with tabs[-1]:
        try:
            rows = db.reported_posts()
        except Exception as e:
            show_error(e)
            rows = []
        if not rows:
            st.info("신고된 글이 없습니다.")
        for p in rows:
            st.caption(f"커뮤니티: {cm.plain(p['communities']['name'])}")
            render_post(p, is_owner=False, key="r")
