"""홈 (설계서 9장: 내 연차 잔여, 새 공고, 오늘의 안전 정보 / 관리자: 승인 대기 / 시스템: 권한 요청)"""

import streamlit as st

from core import auth
from core.ui import card, hero

user = auth.current_user()

hero(f"{user.name}님, 안녕하세요", f"{user.org_name} · {user.role_label}")

col1, col2, col3 = st.columns(3)
with col1:
    card("내 연차 잔여", "복무관리 단계에서 연동됩니다.")
with col2:
    card("새 공고", "공고 단계에서 연동됩니다.")
with col3:
    card("오늘의 안전 정보", "안전 대시보드 단계에서 연동됩니다.")

if user.role != "worker":
    col4, col5 = st.columns(2)
    with col4:
        card("승인 대기", "연차 승인 대기 건수가 표시됩니다.")
    if user.role == "system_admin":
        with col5:
            card("권한 요청", "관리자 권한 요청 건수가 표시됩니다.")

st.subheader("내 권한")
card(user.role_label, f"관리 범위: {user.scope_label}")
labels = [auth.MENUS[key][0] for key in auth.menus_for(user.role)]
st.markdown(" ".join(f'<span class="hm-badge">{label}</span>' for label in labels), unsafe_allow_html=True)
