"""직원관리 (관리자 전용, 설계서 4.3, 4.4, 5.1 인사관리, 6.3, 7.4, 7.5)

권한 (화면은 안내용, 최종 판단은 DB)
- 기관 관리자('인사복무' 권한): 관리 범위 안 근로자 조회·이름/직종 수정·퇴직 처리
- 시스템 관리자: 전체 근로자 조회·수정·퇴직 (조회는 로그기록)
- 근로자 계정에는 이 메뉴가 없고(app.py·guard), DB 도 본인 행만 돌려준다
범위 밖 직원은 RLS(has_scope) 가 돌려주지 않고 수정도 거부한다.

노출 제한: 목록은 이름을 가리고(홍*동) 사번으로만 검색한다. 상세(전체 이름)는 고른 직원만 보여 주고
조회를 로그기록에 남긴다. 수정·퇴직은 DB 트리거가 바뀐 항목과 상태 전후를 로그기록에 남긴다.

다루지 않는 것: 전보·사번·계정 연결(시스템 관리자 전용, DB 트리거), 입사일(연가 발생 근거),
계정 생성(입사)·비밀번호 초기화(권한을 확인하는 서버 함수가 필요해 이후 단계).
퇴직하면 my_profile() 이 비어 로그인이 막힌다 (계정 비활성화, 삭제하지 않음).
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db
from core import employees as em
from core.ui import guard, hero, need_supabase, show_error

user = guard("employees")
hero("직원관리", f"관리 범위 안 근로자의 정보를 조회·수정하고 퇴직을 처리합니다. · {user.scope_label}")
if need_supabase():
    st.stop()

try:
    rows = db.scope_employees()
except Exception as e:
    show_error(e)
    st.stop()

if not rows:
    st.info("관리 범위 안의 근로자가 없습니다.")
    st.stop()

# -----------------------------------------------------------------------------
# 목록 (이름 마스킹, 사번 검색)
# -----------------------------------------------------------------------------
c1, c2, c3, c4 = st.columns([1.2, 1, 1, 1.2])
orgs = sorted({r["organizations"]["name"] for r in rows})
jobs = sorted({r["job_type"] for r in rows})
org = c1.selectbox("기관", ["전체"] + orgs)
job = c2.selectbox("직종", ["전체"] + jobs)
status = c3.selectbox("상태", ["재직", "퇴직", "전체"])
keyword = c4.text_input("사번 검색")

view = em.filter_rows(rows, None if org == "전체" else org, None if job == "전체" else job,
                      None if status == "전체" else status, keyword)
k1, k2 = st.columns(2)
k1.metric("조회 결과", f"{len(view)}명")
k2.metric("관리 범위 재직", f"{sum(1 for r in rows if r['status'] == '재직')}명")
if view:
    st.dataframe(pd.DataFrame([em.list_row(r) for r in view]), hide_index=True, width="stretch")
st.caption("목록의 이름은 일부를 가립니다. 상세 정보는 아래에서 직원을 고르면 표시되며, 조회 기록이 남습니다.")

st.info("계정 생성(입사)·비밀번호 초기화는 권한을 확인하는 서버 함수가 필요해 다음 단계에서 제공합니다. "
        "전보(기관 변경)는 시스템 관리자 업무입니다.")

# -----------------------------------------------------------------------------
# 상세 (고른 직원만 전체 표시, 조회 로그기록)
# -----------------------------------------------------------------------------
st.subheader("직원 상세")
labels = {r["id"]: em.pick_label(r) for r in view}
pick = st.selectbox("직원", list(labels), format_func=labels.get, index=None, placeholder="직원을 선택하세요",
                    key="emp_pick")
if pick is None:
    st.stop()

try:
    emp = db.employee_detail(pick)
except Exception as e:
    show_error(e)
    st.stop()
if emp is None:
    st.error("조회할 수 없는 직원입니다. 관리 범위 밖이거나 정보가 바뀌었습니다.")
    st.stop()

if st.session_state.get("_emp_logged") != pick:          # 같은 조회를 다시 그릴 때 중복 기록하지 않음
    db.write_audit("직원 정보 조회", "employees", str(pick), {"screen": "직원관리"})
    st.session_state["_emp_logged"] = pick

with st.container(border=True):
    a, b = st.columns(2)
    a.markdown(f"**{emp['name']}** ({emp['employee_no']})  \n{emp['organizations']['name']} · {emp['job_type']}")
    b.markdown(f"입사일 {emp['hire_date']}  \n상태 **{emp['status']}**"
               + (f" · 퇴직일 {emp['retire_date']}" if emp.get("retire_date") else "")
               + f"  \n로그인 계정 {'연결됨' if emp['has_account'] else '없음'}")

tab_edit, tab_retire = st.tabs(["정보 수정", "퇴직 처리"])


def _save(values: dict, done: str) -> None:
    try:
        db.update_employee(emp["id"], values)
    except Exception as e:
        show_error(e)
    else:
        st.success(done)
        st.rerun()


with tab_edit:
    with st.form("emp_edit"):
        name = st.text_input("이름", value=emp["name"], max_chars=50)
        job_options = sorted(set(jobs) | {emp["job_type"]})
        job_type = st.selectbox("직종", job_options, index=job_options.index(emp["job_type"]))
        st.caption("사번·소속 기관(전보)·입사일은 이 화면에서 바꾸지 않습니다.")
        if st.form_submit_button("저장", type="primary"):
            problems = em.edit_problems(name, job_type)
            changes = em.edit_changes(emp, name, job_type)
            if problems:
                for p in problems:
                    st.error(p)
            elif not changes:
                st.info("바뀐 내용이 없습니다.")
            else:
                _save(changes, "저장했습니다. 변경 내역은 로그기록에 남습니다.")

with tab_retire:
    hire = date.fromisoformat(emp["hire_date"])
    if emp["status"] == "재직":
        st.caption("퇴직 처리하면 로그인할 수 없게 됩니다(계정 비활성화). 기록은 삭제되지 않습니다.")
        with st.form("emp_retire"):
            retire_date = st.date_input("퇴직일", value=date.today(), min_value=hire)
            confirm = st.checkbox(f"{emp['employee_no']} 직원을 퇴직 처리합니다.")
            if st.form_submit_button("퇴직 처리", type="primary"):
                problems = em.retire_problems(retire_date, hire, emp["status"])
                if not confirm:
                    problems.append("확인란을 선택하세요.")
                if problems:
                    for p in problems:
                        st.error(p)
                else:
                    _save({"status": "퇴직", "retire_date": retire_date.isoformat()},
                          "퇴직 처리했습니다. 이 직원은 더 이상 로그인할 수 없습니다.")
    else:
        st.caption("잘못 처리한 퇴직을 되돌립니다. 되돌리면 다시 로그인할 수 있습니다.")
        with st.form("emp_restore"):
            confirm = st.checkbox(f"{emp['employee_no']} 직원의 퇴직 처리를 취소합니다.")
            if st.form_submit_button("퇴직 취소"):
                if not confirm:
                    st.error("확인란을 선택하세요.")
                else:
                    _save({"status": "재직", "retire_date": None}, "퇴직 처리를 취소했습니다.")
