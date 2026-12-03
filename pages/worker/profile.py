"""내 인사정보 (근로자 전용): 본인 행만 조회 (RLS). 수정은 관할 담당자가 한다."""

import pandas as pd
import streamlit as st

from core import db, service
from core.ui import card, guard, hero, need_supabase, show_error

user = guard("my_profile")
hero("내 인사정보", "본인 정보만 표시됩니다. 바뀐 내용이 있으면 관할 담당자에게 요청하세요.")
if need_supabase():
    card("내 정보", f"사번 {user.employee_no} · {user.name} · {user.org_name}")
    st.stop()

try:
    me = db.my_employee(user.employee_id)
    ents = db.my_entitlements(user.employee_id)
    union = db.union_time_off_of(user.employee_id)
except Exception as e:
    show_error(e)
    st.stop()

if not me:
    st.error("인사정보를 불러오지 못했습니다.")
    st.stop()

c1, c2 = st.columns(2)
with c1:
    card("기본 정보", f"사번 {me['employee_no']}<br>이름 {me['name']}<br>"
                      f"소속 {me['organizations']['name']}<br>직종 {me['job_type']}")
with c2:
    card("재직", f"입사일 {me['hire_date']}<br>상태 {me['status']}<br>"
                 + ("근로시간면제자 지정 " + ", ".join(f"{u['valid_from']}~{u['valid_to']}" for u in union)
                    if union else "근로시간면제자 지정 없음"))

st.subheader("연가 발생")
if not ents:
    st.info("연가 발생 내역이 없습니다.")
else:
    st.dataframe(pd.DataFrame([{
        "연도": e["leave_year"], "종류": e["leave_type"], "발생일수": service.num(e["granted_days"]),
        "발생일": e["grant_date"], "사용 기간": f"{e['effective_from']} ~ {e['effective_to'] or ''}",
    } for e in ents]), hide_index=True, width="stretch")

st.caption("수집하지 않는 정보: 주민등록번호, 주소, 계좌번호, 건강정보, 위치정보, 생체정보")
