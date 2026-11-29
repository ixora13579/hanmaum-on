"""한마음ON - 진입점 (로그인, 역할별 메뉴).

실행: uv run streamlit run app.py
로그인 전에는 로그인 화면만, 로그인 후에는 역할별로 허용된 메뉴만 보인다.
st.navigation에 등록되지 않은 페이지는 URL로도 열 수 없다.
단, 메뉴 숨김은 편의이고 실제 데이터 차단은 Supabase RLS가 담당한다(설계서 9장).
"""

import streamlit as st

from core import auth, db
from core.ui import apply_theme

st.set_page_config(page_title="한마음ON", page_icon=":material/handshake:", layout="wide")
apply_theme()


def login_page() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        st.markdown(
            '<div class="hm-hero"><h2>한마음ON</h2><p>공무직 통합 업무포털 · 사번으로 로그인하세요</p></div>',
            unsafe_allow_html=True,
        )
        with st.form("login_form"):
            employee_no = st.text_input("사번", placeholder="예: demo-worker")
            password = st.text_input("비밀번호", type="password")
            submitted = st.form_submit_button("로그인", type="primary", width="stretch")

        if submitted:
            user = auth.authenticate(employee_no, password)
            if user is None:
                auth.login_failed(employee_no)
                st.error("사번 또는 비밀번호가 올바르지 않습니다.")
            else:
                auth.login(user)
                st.rerun()

        with st.expander("개인정보 처리 안내"):
            st.markdown(
                "- **수집 항목**: 사번, 이름, 소속 기관, 직종, 입사일\n"
                "- **목적**: 인사·복무 관리와 업무 소통\n"
                "- **수집하지 않는 정보**: 주민등록번호, 집 주소, 계좌번호, 건강 정보, 위치정보, 생체정보\n"
                "- 현재 화면의 모든 기관명·인명은 시연용 가상 데이터입니다."
            )
        with st.expander(f"시연 계정 5종 (비밀번호 공통: {auth.DEMO_PASSWORD})"):
            st.table(
                [
                    {"사번": u.employee_no, "역할": u.role_label, "기관": u.org_name}
                    for u in auth.DEMO_USERS.values()
                ]
            )
        st.caption(f"연결 상태: {db.connection_status()}")


def build_pages(role: str) -> list:
    pages = []
    for key in auth.menus_for(role):
        title, icon = auth.MENUS[key]
        pages.append(st.Page(f"pages/{key}.py", title=title, icon=icon, default=(key == "home")))
    return pages


user = auth.current_user()

if user is None:
    nav = st.navigation([st.Page(login_page, title="로그인", icon=":material/login:")], position="hidden")
else:
    with st.sidebar:
        st.markdown(f"### 한마음ON\n**{user.name}** · {user.role_label}  \n{user.org_name} · {user.employee_no}")
        if st.button("로그아웃", icon=":material/logout:", width="stretch"):
            auth.logout()
            st.rerun()
        st.divider()
    nav = st.navigation(build_pages(user.role))

nav.run()
