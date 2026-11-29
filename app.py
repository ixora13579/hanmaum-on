"""한마음ON - 진입점 (로그인, 첫 로그인 절차, 역할별 메뉴).

실행: uv run streamlit run app.py
로그인 전에는 로그인 화면만, 첫 로그인 절차(비밀번호 변경 → 개인정보 처리 안내 확인)가 남아 있으면
그 화면만, 모두 끝나면 역할별로 허용된 메뉴만 보인다.
st.navigation에 등록되지 않은 페이지는 URL로도 열 수 없다.
단, 메뉴 숨김은 편의이고 실제 데이터 차단은 Supabase RLS가 담당한다(설계서 9장).
"""

import streamlit as st

from core import auth, db
from core.ui import apply_theme, hero

st.set_page_config(page_title="한마음ON", page_icon=":material/handshake:", layout="wide")
apply_theme()

PRIVACY_NOTICE = (
    "- **수집 항목**: 사번, 이름, 소속 기관, 직종, 입사일\n"
    "- **목적**: 인사·복무 관리와 업무 소통\n"
    "- **보관 기간**: 재직 기간 및 관계 법령이 정한 기간\n"
    "- **수집하지 않는 정보**: 주민등록번호, 집 주소, 계좌번호, 건강 정보, 위치정보, 생체정보\n"
    "- **접속기록**: 로그인·조회·변경 등 주요 행위는 로그기록에 남습니다.\n"
    "- 현재 화면의 모든 기관명·인명은 시연용 가상 데이터입니다."
)


def login_page() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        st.markdown(
            '<div class="hm-hero"><h2>한마음ON</h2><p>공무직 통합 업무포털 · 사번으로 로그인하세요</p></div>',
            unsafe_allow_html=True,
        )
        if st.session_state.pop("_logout_notice", None):
            st.info("오랫동안 사용하지 않아 자동으로 로그아웃되었습니다.")

        locked = auth.locked_seconds()
        with st.form("login_form"):
            employee_no = st.text_input("사번", placeholder="예: demo-worker")
            password = st.text_input("비밀번호", type="password")
            submitted = st.form_submit_button("로그인", type="primary", width="stretch", disabled=locked > 0)

        if locked:
            st.warning(f"로그인 실패가 반복되어 잠시 제한되었습니다. 약 {locked // 60 + 1}분 뒤에 다시 시도하세요.")
        elif submitted:
            try:
                result = auth.authenticate(employee_no, password)
            except auth.LoginUnavailable:
                st.error("로그인 서버에 연결할 수 없습니다. 잠시 후 다시 시도하세요.")
            else:
                if result is None:
                    auth.login_failed(employee_no)
                    st.error("사번 또는 비밀번호가 올바르지 않습니다.")
                else:
                    auth.login(result)
                    st.rerun()

        with st.expander("개인정보 처리 안내"):
            st.markdown(PRIVACY_NOTICE)
        if db.is_configured():
            with st.expander("시연 계정"):
                st.table([{"사번": u.employee_no, "역할": u.role_label} for u in auth.DEMO_USERS.values()])
                st.caption("비밀번호는 제출 자료(README)의 시연 안내를 확인하세요.")
        else:
            with st.expander(f"시연 계정 5종 (비밀번호 공통: {auth.DEMO_PASSWORD})"):
                st.table(
                    [
                        {"사번": u.employee_no, "역할": u.role_label, "기관": u.org_name}
                        for u in auth.DEMO_USERS.values()
                    ]
                )
        st.caption(f"연결 상태: {db.connection_status()}")


def password_change_page() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        hero("비밀번호 변경", "첫 로그인입니다. 계속하려면 비밀번호를 바꾸세요.")
        with st.form("first_password_form"):
            new = st.text_input("새 비밀번호 (8자 이상, 영문·숫자 포함)", type="password")
            confirm = st.text_input("새 비밀번호 확인", type="password")
            submitted = st.form_submit_button("변경", type="primary", width="stretch")
        if submitted:
            problem = auth.change_password(new, confirm)
            if problem:
                st.error(problem)
            else:
                st.rerun()
        if st.button("로그아웃", width="stretch"):
            auth.logout()
            st.rerun()


def privacy_ack_page() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        hero("개인정보 처리 안내", "처음 한 번만 확인하면 됩니다.")
        st.markdown(PRIVACY_NOTICE)
        if st.button("확인했습니다", type="primary", width="stretch"):
            problem = auth.acknowledge_privacy()
            if problem:
                st.error(problem)
            else:
                st.rerun()
        if st.button("로그아웃", width="stretch"):
            auth.logout()
            st.rerun()


def build_pages(role: str) -> list:
    pages = []
    for key in auth.menus_for(role):
        title, icon = auth.MENUS[key]
        pages.append(st.Page(f"pages/{key}.py", title=title, icon=icon, default=(key == "home")))
    return pages


user = auth.current_user()
if user is not None and not auth.touch():
    st.session_state["_logout_notice"] = True
    user = None

if user is None:
    nav = st.navigation([st.Page(login_page, title="로그인", icon=":material/login:")], position="hidden")
elif user.must_change_password:
    nav = st.navigation([st.Page(password_change_page, title="비밀번호 변경", icon=":material/key:")], position="hidden")
elif not user.privacy_ack:
    nav = st.navigation([st.Page(privacy_ack_page, title="개인정보 처리 안내", icon=":material/privacy_tip:")],
                        position="hidden")
else:
    with st.sidebar:
        st.markdown(f"### 한마음ON\n**{user.name}** · {user.role_label}  \n{user.org_name} · {user.employee_no}")
        if st.button("로그아웃", icon=":material/logout:", width="stretch"):
            auth.logout()
            st.rerun()
        st.divider()
    nav = st.navigation(build_pages(user.role))

nav.run()
