"""공고 (설계서 5.3, 9장)

직원: 전체 공고 + 대상 기관에 내 기관이 들어간 공고 (RLS 가 그 밖의 공고는 돌려주지 않음), 확인 표시
'소통' 권한자: 관리 범위 안 기관 대상 공고 작성(일반·안전·산안위), 확인 현황, 결과 이어쓰기
시스템 관리자: 전체 공고 작성 (게시 전 미리보기·확인)
외부 링크는 https 만, 누르기 전에 "외부 사이트로 이동합니다" 안내. 링크 등록·수정은 DB 트리거가 로그기록에 남김.
공고 확인 인원은 관리자 화면에만 표시한다 (설계서 7.4).
"""

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from core import auth, db
from core.ui import fmt_kst, guard, hero, need_supabase

KST = ZoneInfo("Asia/Seoul")
user = guard("notices")
hero("공고", "전체 공고와 우리 기관 공고를 확인합니다.")
if need_supabase():
    st.stop()

is_sysadmin = user.role == "system_admin"
comm_scopes = user.scopes_for("소통")
can_write = is_sysadmin or bool(comm_scopes)
can_see_counts = is_sysadmin or bool(comm_scopes)
now = datetime.now(timezone.utc)
my_uid = db.current_user_id()


def _ts(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def _kst(v: str | None) -> str:
    return fmt_kst(v)                                  # 공용 한국 시간 표시 (core.ui.fmt_kst)


def _err(e: Exception) -> None:
    st.error(str(e) if isinstance(e, db.DataError) else "처리하지 못했습니다. 잠시 후 다시 시도하세요.")


try:
    orgs = db.organizations()
    rows = db.notices()
    read_ids = db.my_read_notice_ids(my_uid) if my_uid else set()
except Exception as e:
    _err(e)
    st.stop()

org_by_id = {o["id"]: o for o in orgs}
my_org_id = next((o["id"] for o in orgs if o["path"] == user.org_path), None)

# 게시 시작 전 공고는 작성자에게만 보인다
visible = [n for n in rows if _ts(n["start_at"]) <= now or n["author_id"] == my_uid]
for n in visible:
    n["_targets"] = [t["org_id"] for t in (n.get("notice_targets") or [])]
    n["_closed"] = bool(n["end_at"]) and _ts(n["end_at"]) < now
counts = db.notice_read_counts([n["id"] for n in visible]) if can_see_counts else {}


def render(n: dict) -> None:
    flags = (" · 📌" if n["pinned"] else "") + (" · 마감" if n["_closed"] else "") \
        + (" · 게시 예정" if _ts(n["start_at"]) > now else "")
    label = f"[{n['type']}] {n['title']} — {n['display_name']} · {fmt_kst(n['start_at'], with_time=False)}{flags}"
    with st.expander(label):
        st.markdown(n["body"] or "")
        if n.get("link_url"):
            st.warning("외부 사이트로 이동합니다. 주소를 확인한 뒤 이동하세요.")
            st.link_button("링크 열기", n["link_url"])
        if n.get("result_text"):
            st.markdown("**결과**")
            st.markdown(n["result_text"])
        meta = f"게시 {_kst(n['start_at'])}" + (f" · 종료 {_kst(n['end_at'])}" if n["end_at"] else "")
        if not n["is_global"]:
            meta += " · 대상: " + ", ".join(org_by_id[i]["name"] for i in n["_targets"] if i in org_by_id)
        if can_see_counts:
            meta += f" · 확인 {counts.get(n['id'], 0)}명"
        st.caption(meta)

        if n["id"] in read_ids:
            st.caption("✔ 확인함")
        elif my_uid and st.button("확인했습니다", key=f"read_{n['id']}"):
            try:
                db.mark_notice_read(n["id"], my_uid)
            except Exception as e:
                _err(e)
            else:
                st.rerun()

        if n["author_id"] == my_uid:
            with st.form(f"edit_{n['id']}"):
                st.markdown("**작성자 수정** (결과 이어쓰기·마감)")
                result = st.text_area("결과", value=n.get("result_text") or "")
                end_d = st.date_input("게시 종료일", value=_ts(n["end_at"]).astimezone(KST).date() if n["end_at"] else None)
                if st.form_submit_button("저장"):
                    end_at = datetime.combine(end_d, time(23, 59), KST).isoformat() if end_d else None
                    try:
                        db.update_notice(n["id"], {"result_text": result or None, "end_at": end_at})
                    except Exception as e:
                        _err(e)
                    else:
                        st.rerun()


def show(items: list[dict], empty: str) -> None:
    if not items:
        st.info(empty)
    for n in items:
        render(n)


# 게시가 끝난(마감된) 공고는 기본 목록에서 빼고 '지난 공고' 탭에 모은다
current = [n for n in visible if not n["_closed"]]
closed = [n for n in visible if n["_closed"]]
tab_names = ["전체 공고", "우리 기관"] + (["관리 범위 공고"] if can_write else []) + [f"지난 공고 ({len(closed)})"]     + (["공고 작성"] if can_write else [])
tabs = st.tabs(tab_names)
with tabs[0]:
    show([n for n in current if n["is_global"]], "전체 공고가 없습니다.")
with tabs[1]:
    show([n for n in current if not n["is_global"] and my_org_id in n["_targets"]], "우리 기관 공고가 없습니다.")
if can_write:
    with tabs[2]:
        others = [n for n in current if not n["is_global"] and my_org_id not in n["_targets"]]
        show(others, "관리 범위 안의 다른 기관 공고가 없습니다.")
with tabs[3 if can_write else 2]:
    st.caption("게시 기간이 끝난 공고입니다.")
    show(closed, "지난 공고가 없습니다.")

if can_write:

    # -------------------------------------------------------------------------
    # 공고 작성
    # -------------------------------------------------------------------------
    with tabs[4]:
        types = (["일반", "안전", "산안위"] if comm_scopes else []) + (["전체"] if is_sysadmin else [])
        type_ = st.radio("유형", types, horizontal=True)
        is_global = type_ == "전체"

        org_ids: list[int] = []
        if not is_global:
            choices = [o for o in orgs if any(auth.path_in_scope(o["path"], p, m) for p, m in comm_scopes)]
            if type_ == "산안위":
                choices = [o for o in choices if o["has_safety_committee"]]
                st.caption("산안위 공고는 산업안전보건위원회가 설치된 기관만 대상으로 할 수 있습니다.")
            if not choices:
                st.warning("이 유형으로 공고할 수 있는 관리 범위 안 기관이 없습니다.")
            names = {f"{o['name']} ({o['path']})": o["id"] for o in choices}
            picked = st.multiselect("대상 기관", list(names), placeholder="대상 기관을 선택하세요")
            org_ids = [names[p] for p in picked]

        title = st.text_input("제목", max_chars=200)
        body = st.text_area("본문")
        link = st.text_input("외부 링크 (선택, https:// 만)")
        c1, c2 = st.columns(2)
        start_d = c1.date_input("게시 시작일", value=datetime.now(KST).date())
        end_d = c2.date_input("게시 종료일 (선택)", value=None)
        display_name = "전체 공지" if is_global else user.org_name
        st.caption(f"게시 명의: {display_name}")

        problems = []
        if not title.strip():
            problems.append("제목을 입력하세요.")
        if link and not link.startswith("https://"):
            problems.append("외부 링크는 https:// 로 시작해야 합니다.")
        if not is_global and not org_ids:
            problems.append("대상 기관을 하나 이상 선택하세요.")
        if end_d and end_d < start_d:
            problems.append("게시 종료일이 시작일보다 빠릅니다.")

        confirmed = True
        if is_global:
            with st.container(border=True):
                st.markdown("**미리보기**")
                st.markdown(f"### {title or '(제목)'}\n{body}")
                if link:
                    st.caption(f"링크: {link}")
            confirmed = st.checkbox("전체 직원에게 게시되는 내용을 확인했습니다.")

        for p in problems:
            st.caption(f"· {p}")
        if st.button("게시", type="primary", disabled=bool(problems) or not confirmed):
            start_at = (datetime.now(KST) if start_d == datetime.now(KST).date()
                        else datetime.combine(start_d, time(0, 0), KST)).isoformat()
            end_at = datetime.combine(end_d, time(23, 59), KST).isoformat() if end_d else None
            try:
                db.create_notice(type_, title.strip(), body, link.strip() or None, start_at, end_at,
                                 display_name, org_ids)
            except Exception as e:
                _err(e)
            else:
                st.success("게시했습니다.")
                st.rerun()
