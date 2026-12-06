"""네이비 테마 공통 UI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import streamlit as st

KST = timezone(timedelta(hours=9))


def to_kst(value) -> datetime | None:
    """DB 시각(timestamptz, UTC 문자열 또는 datetime) → 한국 시간 datetime. 비어 있으면 None.
    날짜만 있는 값(date 열: 시작일·마감일·적용일 등)에는 쓰지 않는다."""
    if value in (None, ""):
        return None
    d = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(KST)


def fmt_kst(value, with_time: bool = True, seconds: bool = False) -> str:
    """DB 시각을 한국 시간 문자열로: '2026-12-06 10:05' (with_time=False 면 '2026-12-06', seconds=True 면 초까지)."""
    d = to_kst(value)
    if d is None:
        return ""
    if not with_time:
        return d.strftime("%Y-%m-%d")
    return d.strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")

NAVY = "#1B365D"
DEEP_NAVY = "#10243E"
BG = "#F4F6F9"
CARD = "#FFFFFF"

_CSS = f"""
<style>
.stApp {{ background: {BG}; }}

/* 사이드바: 딥 네이비 */
section[data-testid="stSidebar"] {{ background: {DEEP_NAVY}; }}
section[data-testid="stSidebar"] * {{ color: #E6ECF4; }}
section[data-testid="stSidebar"] a[aria-current="page"] {{
    background: {NAVY}; border-radius: 8px;
}}
section[data-testid="stSidebar"] button {{
    background: transparent; border: 1px solid #3A5378;
}}

h1, h2, h3 {{ color: {DEEP_NAVY}; }}

/* 카드 */
.hm-card {{
    background: {CARD};
    border: 1px solid #E1E6EE;
    border-radius: 12px;
    padding: 1.1rem 1.3rem;
    box-shadow: 0 1px 3px rgba(16, 36, 62, 0.06);
    margin-bottom: 0.8rem;
}}
.hm-card h4 {{ margin: 0 0 0.3rem 0; color: {NAVY}; }}
.hm-card p {{ margin: 0; color: #4A5A70; }}

/* 상단 배너 */
.hm-hero {{
    background: linear-gradient(135deg, {NAVY}, {DEEP_NAVY});
    color: #FFFFFF;
    border-radius: 14px;
    padding: 1.4rem 1.6rem;
    margin-bottom: 1.2rem;
}}
.hm-hero h2 {{ color: #FFFFFF; margin: 0; }}
.hm-hero p {{ color: #C9D4E3; margin: 0.3rem 0 0 0; }}

.hm-badge {{
    display: inline-block; padding: 0.1rem 0.55rem; border-radius: 999px;
    background: #E3EAF4; color: {NAVY}; font-size: 0.8rem; font-weight: 600;
}}
</style>
"""


def apply_theme() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def hero(title: str, subtitle: str = "") -> None:
    sub = f"<p>{subtitle}</p>" if subtitle else ""
    st.markdown(f'<div class="hm-hero"><h2>{title}</h2>{sub}</div>', unsafe_allow_html=True)


def card(title: str, body: str) -> None:
    st.markdown(f'<div class="hm-card"><h4>{title}</h4><p>{body}</p></div>', unsafe_allow_html=True)


def placeholder_page(title: str, description: str) -> None:
    """1단계 빈 페이지 공통 레이아웃."""
    hero(title, description)
    card("준비 중", "1단계 시연용 뼈대 화면입니다. 기능은 다음 단계에서 구현됩니다.")


def mask_name(name: str | None) -> str:
    """목록 화면용 이름 마스킹 (설계서 7.4): 홍길동 → 홍*동, 홍길 → 홍*, 시연근로자06 → 시*****06."""
    name = (name or "").strip()
    if len(name) <= 1:
        return name
    if len(name) == 2:
        return name[0] + "*"
    tail = 2 if name[-2:].isdigit() else 1
    return name[0] + "*" * (len(name) - 1 - tail) + name[-tail:]


def need_supabase() -> bool:
    """Supabase 로그인 상태가 아니면 안내를 보여 주고 True."""
    from core import db

    if db.session_client() is None:
        st.info("이 화면은 Supabase에 연결해 로그인한 상태에서 동작합니다. (현재 시연 모드)")
        return True
    return False


def guard(menu_key: str):
    """페이지 첫 줄에서 호출: 로그인 사용자가 이 화면을 쓸 수 있는지 다시 확인한다 (설계서 9장).

    app.py 가 역할별 페이지만 등록하므로 다른 역할의 페이지는 URL 로도 열리지 않지만,
    페이지 자체에서도 한 번 더 막는다. 데이터의 최종 차단은 Supabase RLS 가 한다.
    """
    from core import auth

    user = auth.current_user()
    if user is None or not auth.can_access(user.role, menu_key, user.areas):
        st.error("이 화면을 사용할 권한이 없습니다.")
        st.stop()
    return user


def show_error(e: Exception) -> None:
    """DB 오류를 화면용 문구로만 보여 준다 (내용·키·내부 경로 노출 없음, 설계서 7.3)."""
    from core import db

    if isinstance(e, db.DataError):
        st.error(str(e))
        return
    db.log_error(e, "화면")                              # DB 밖 오류도 서버 로그에 남긴다
    st.error(f"처리하지 못했습니다. 잠시 후 다시 시도하세요. (오류 종류 {type(e).__name__})")


def page_link(path: str, label: str, icon: str | None = None) -> None:
    """현재 사용자 메뉴에 등록된 페이지일 때만 바로가기를 보인다 (다른 역할 페이지로 링크하지 않음)."""
    from streamlit.errors import StreamlitPageNotFoundError

    try:
        st.page_link(path, label=label, icon=icon)
    except StreamlitPageNotFoundError:
        pass
