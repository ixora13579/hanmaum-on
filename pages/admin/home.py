"""관리자 홈 (관리자 전용, 설계서 9장)

공무원 관리자 계정 전용 대시보드. 개인 연가(내 연가 잔여·신청·이력)는 별도 시스템에서 관리하므로 없다.
- '인사복무' 관리자: 관할 승인 대기·취소요청 건수, 올해 유형별 신청 현황
- 시스템 관리자: 전체 기관 집계 (개인별 상세·승인은 하지 않음, 권한 매트릭스)
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import auth, db
from core.ui import card, guard, hero, page_link

user = guard("admin_home")
hero(f"{user.name}님, 안녕하세요", f"{user.org_name} · {user.role_label} · 관리자 계정")

connected = db.session_client() is not None
year = date.today().year

if user.has_area("인사복무"):
    c1, c2, c3 = st.columns(3)
    if connected:
        try:
            n = db.pending_counts()
            c1.metric("승인 대기", f"{n['신청']}건")
            c2.metric("취소 요청", f"{n['취소요청']}건")
            c3.metric("증명서 발급 대기", f"{n['증명서']}건")
        except Exception:
            card("처리 대기", "불러오지 못했습니다.")
    else:
        card("처리 대기", "Supabase 연결 후 표시됩니다.")
    page_link("pages/admin/approvals.py", "승인 대기 처리하기", ":material/task_alt:")

if connected and (user.has_area("인사복무") or user.role == "system_admin"):
    st.subheader(f"{year}년 유형별 신청 현황" + (" (전체 기관)" if user.role == "system_admin" else " (관할)"))
    try:
        stats = db.request_stats(year)
    except Exception:
        stats = None
        st.info("통계를 불러오지 못했습니다.")
    if stats:
        df = pd.DataFrame(stats)
        pivot = df.pivot_table(index=["category", "request_type"], columns="status", values="cnt",
                               aggfunc="sum", fill_value=0).reset_index()
        pivot = pivot.rename(columns={"category": "분류", "request_type": "유형", "신청": "승인대기"})
        st.dataframe(pivot, hide_index=True, width="stretch")
        st.caption("건수 집계입니다. 이름·사번은 포함하지 않습니다.")
    elif stats is not None:
        st.info("올해 신청이 없습니다.")

if user.role == "system_admin":
    c1, c2 = st.columns(2)
    with c1:
        page_link("pages/admin/headcount.py", "인력·통계 보기", ":material/monitoring:")
    with c2:
        page_link("pages/admin/audit.py", "로그기록 보기", ":material/fact_check:")
    st.caption("시스템 관리자는 권한 매트릭스에 따라 신청 승인과 근로자 개인별 상세 조회를 하지 않습니다.")

st.subheader("내 권한")
if user.grants:
    st.dataframe(pd.DataFrame([{"업무 영역": a, "기준 기관": p, "범위": "하위 기관 포함" if m == "subtree" else "해당 기관만"}
                               for a, p, m in user.grants]), hide_index=True, width="stretch")
else:
    st.info("부여된 관리자 권한이 없습니다. 권한은 시스템 관리자가 부여합니다.")
labels = [auth.MENUS[key][1] for key in auth.menus_for(user.role, user.areas)]
st.markdown(" ".join(f'<span class="hm-badge">{label}</span>' for label in labels), unsafe_allow_html=True)
