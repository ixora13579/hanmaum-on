"""내 인사정보 (근로자 전용): 본인 행만 조회 (RLS). 수정은 관할 담당자가 한다.

직무급·단계·적용일·다음 승급 가능일과 변경 이력, 연도별 평가 등급도 본인 것만 보인다
(employee_grade_history·employee_evaluations RLS, 설계서 5.5).
"""

import pandas as pd
import streamlit as st

from core import db, service
from core import employees as em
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
    history = db.grade_history(user.employee_id)
    grades = db.job_grades() or em.DEFAULT_GRADES
    evaluations = db.evaluations_of(user.employee_id)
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

st.subheader("직무급·단계")
card("현재", f"직무급 {me.get('grade') or em.MISSING} · 단계 {em.step_text(me.get('step'))}<br>"
             f"현 직무급 적용일 {me.get('grade_since') or em.MISSING}<br>"
             f"현 단계 적용일 {me.get('step_since') or em.MISSING}<br>"
             f"다음 승급 가능일 {em.next_step_text(me, history, grades)}")
st.caption(f"승급 기준: {em.rule_text(grades)}. 기간이 지나도 평가 결과 등에 따라 승급이 보류될 수 있으며, "
           "단계는 담당자가 확인해 바꿉니다.")
if not me.get("grade_since") or not me.get("step_since"):
    st.caption("'미입력' 적용일은 관할 담당자가 확인해 입력합니다.")
st.markdown("**내 변경 이력**")
if history:
    st.dataframe(pd.DataFrame(em.history_rows(history, for_admin=False)), hide_index=True, width="stretch")
else:
    st.caption("시스템 도입 이후 변경 이력이 없습니다.")
st.markdown("**내 평가 등급**")
if evaluations:
    st.dataframe(pd.DataFrame(em.rating_rows(evaluations, for_admin=False)), hide_index=True, width="stretch")
else:
    st.caption("입력된 평가 등급이 없습니다.")

st.subheader("연가 발생")
if not ents:
    st.info("연가 발생 내역이 없습니다.")
else:
    st.dataframe(pd.DataFrame([{
        "연도": e["leave_year"], "종류": e["leave_type"], "발생일수": service.num(e["granted_days"]),
        "발생일": e["grant_date"], "사용 기간": f"{e['effective_from']} ~ {e['effective_to'] or ''}",
    } for e in ents]), hide_index=True, width="stretch")

st.caption("수집하지 않는 정보: 주민등록번호, 주소, 계좌번호, 건강정보, 위치정보, 생체정보")
