"""로그기록 (시스템 관리자 전용)"""

import streamlit as st

from core import audit
from core.ui import hero

hero("로그기록", "로그인·로그아웃·로그인 실패 등 주요 행위 기록입니다. (1단계: 현재 세션 기록만 표시)")

logs = audit.entries()
if logs:
    st.dataframe(logs, width="stretch", hide_index=True)
else:
    st.info("기록이 없습니다.")
