"""네이비 테마 공통 UI."""

from __future__ import annotations

import streamlit as st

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
