"""설정"""

import streamlit as st

from core import auth, db
from core.ui import card, hero

user = auth.current_user()

hero("설정", "내 계정 정보와 시스템 연결 상태를 확인합니다.")

card("내 정보", f"사번 {user.employee_no} · {user.name} · {user.org_name}")
card("역할 · 관리 범위", f"{user.role_label} · {user.scope_label}")
card("비밀번호 변경", "로그인 단계에서 구현됩니다. (시연 계정은 변경 불가)")
card("데이터 연결", db.connection_status())

st.caption("개인정보 보호: 이 시스템은 주민등록번호·주소·계좌·건강·위치·생체 정보를 수집하지 않습니다.")
