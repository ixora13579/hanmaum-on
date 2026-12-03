"""설정"""

import streamlit as st

from core import auth, db
from core.ui import card, guard, hero

user = guard("settings")

hero("설정", "내 계정 정보와 시스템 연결 상태를 확인합니다.")

card("내 정보", f"{'관리자 계정' if user.is_official else '사번'} {user.employee_no} · {user.name} · {user.org_name}")
card("역할 · 관리 범위", f"{user.role_label} · {user.scope_label}")

st.subheader("비밀번호 변경")
if user.is_demo_account:
    st.info("시연 계정은 비밀번호를 바꿀 수 없습니다.")
elif user.source != "supabase":
    st.info("Supabase 로그인 상태에서만 비밀번호를 바꿀 수 있습니다.")
else:
    with st.form("password_form", clear_on_submit=True):
        current = st.text_input("현재 비밀번호", type="password")
        new = st.text_input("새 비밀번호 (8자 이상, 영문·숫자 포함)", type="password")
        confirm = st.text_input("새 비밀번호 확인", type="password")
        submitted = st.form_submit_button("변경", type="primary")
    if submitted:
        problem = auth.change_password(new, confirm, current_password=current)
        if problem:
            st.error(problem)
        else:
            st.success("비밀번호를 바꿨습니다.")

card("데이터 연결", db.connection_status())

st.caption("개인정보 보호: 이 시스템은 주민등록번호·주소·계좌·건강·위치·생체 정보를 수집하지 않습니다.")
