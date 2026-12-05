"""직원관리 (관리자 전용, 설계서 4.3, 4.4, 5.1 인사관리, 6.3, 7.4, 7.5)

권한 (화면은 안내용, 최종 판단은 DB)
- 기관 관리자('인사복무' 권한): 관리 범위 안 근로자 조회·이름/직종 수정·직무급·단계 변경·퇴직 처리
- 시스템 관리자: 전체 근로자 조회·수정·퇴직 (조회는 로그기록)
- 근로자 계정에는 이 메뉴가 없고(app.py·guard), DB 도 본인 행만 돌려준다
범위 밖 직원은 RLS(has_scope) 가 돌려주지 않고 수정도 거부한다.

노출 제한: 목록은 이름을 가리고(홍*동) 사번으로만 검색한다. 상세(전체 이름)는 고른 직원만 보여 주고
조회를 로그기록에 남긴다. 수정·퇴직은 DB 트리거가 바뀐 항목과 상태 전후를 로그기록에 남긴다.

직무급·단계 (설계서 5.5): DB 함수 change_employee_grade 로만 바뀌고, 저장할 때마다 이력 1건과 로그기록(바뀐 항목
이름만, 값 없음)이 남는다. 단계는 자동으로 올리지 않는다. '승급 검토 대상'은 현 단계 적용일로부터 1년이 지난
재직자를 표시만 하고, 적용일이 빈 직원은 따로 보여 준다(처음 채우면 '최초등록').
승급 주기 (sql/07_step_rules.sql): 다음 승급 가능일 = max(현 단계 적용일 + 승급 주기, 마지막 보류 + 재검토 주기),
주기는 job_grades 기준표 값. 정기승급은 한 단계씩, 다음 승급 가능일 이후만 (예외는 '조정').
평가 등급(S·A·B·C·D)은 '인사복무' 관리자에게만 보인다. 시스템 관리자는 개인별 등급을 조회하지 않으며(RLS),
이 화면도 시스템 관리자에게는 평가 등급을 불러오지 않는다. 목록에는 등급을 보여 주지 않는다.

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
hero("직원관리", f"관리 범위 안 근로자의 정보·직무급·단계를 조회·수정하고 퇴직을 처리합니다. · {user.scope_label}")
if need_supabase():
    st.stop()

try:
    rows = db.scope_employees()
    grades = db.job_grades() or em.DEFAULT_GRADES
    holds = db.scope_holds()
except Exception as e:
    show_error(e)
    st.stop()

if not rows:
    st.info("관리 범위 안의 근로자가 없습니다.")
    st.stop()

# -----------------------------------------------------------------------------
# 목록 (이름 마스킹, 사번 검색)
# -----------------------------------------------------------------------------
c1, c2, c3, c4, c5 = st.columns([1.2, 1, 0.8, 0.8, 1.2])
orgs = sorted({r["organizations"]["name"] for r in rows})
jobs = sorted({r["job_type"] for r in rows})
grade_names = [g["name"] for g in grades]
org = c1.selectbox("기관", ["전체"] + orgs)
job = c2.selectbox("직종", ["전체"] + jobs)
status = c3.selectbox("상태", ["재직", "퇴직", "전체"])
grade = c4.selectbox("직무급", ["전체"] + grade_names)
keyword = c5.text_input("사번 검색")

pick_org, pick_job, pick_grade = (None if v == "전체" else v for v in (org, job, grade))
view = em.filter_rows(rows, pick_org, pick_job, None if status == "전체" else status, keyword, pick_grade)
k1, k2 = st.columns(2)
k1.metric("조회 결과", f"{len(view)}명")
k2.metric("관리 범위 재직", f"{sum(1 for r in rows if r['status'] == '재직')}명")
if view:
    st.dataframe(pd.DataFrame([em.list_row(r) for r in view]), hide_index=True, width="stretch")
st.caption("목록의 이름은 일부를 가립니다. 상세 정보는 아래에서 직원을 고르면 표시되며, 조회 기록이 남습니다.")

# -----------------------------------------------------------------------------
# 승급 검토 대상 (표시만, 자동 변경 없음)
# -----------------------------------------------------------------------------
due, rereview, missing = em.review_lists(em.filter_rows(rows, pick_org, pick_job, "재직", keyword, pick_grade),
                                         date.today(), grades, holds)
with st.expander(f"승급 검토 대상 {len(due)}명 · 보류 후 재검토 {len(rereview)}명 · 적용일 미입력 {len(missing)}명",
                 expanded=bool(due or rereview or missing)):
    st.caption(f"승급 기준(기준표): {em.rule_text(grades)}. 다음 승급 가능일이 지난 재직 직원을 표시만 합니다. "
               "단계는 자동으로 바뀌지 않으며, 평가 결과 등을 확인한 뒤 아래 직원 상세의 [직무급·단계]에서 "
               "정기승급 또는 승급보류로 처리합니다.")
    st.markdown("**승급 검토 대상 (다음 승급 가능일 지남)**")
    if due:
        st.dataframe(pd.DataFrame(due), hide_index=True, width="stretch")
    else:
        st.caption("해당 직원이 없습니다.")
    st.markdown("**보류 후 재검토** — 승급보류 뒤 재검토 주기가 지난 직원")
    if rereview:
        st.dataframe(pd.DataFrame(rereview), hide_index=True, width="stretch")
    else:
        st.caption("해당 직원이 없습니다.")
    st.markdown("**적용일 미입력** — 직원 상세의 [직무급·단계]에서 '최초등록'으로 채웁니다.")
    if missing:
        st.dataframe(pd.DataFrame(missing), hide_index=True, width="stretch")
    else:
        st.caption("해당 직원이 없습니다.")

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
    st.markdown(f"직무급·단계 **{em.grade_text(emp)}**  \n"
                f"현 직무급 적용일 {emp.get('grade_since') or em.MISSING} · "
                f"현 단계 적용일 {emp.get('step_since') or em.MISSING}  \n"
                f"다음 승급 가능일 **{em.next_step_text(emp, holds.get(emp['id'], ()), grades)}**")

try:
    history = db.grade_history(emp["id"])
except Exception as e:
    show_error(e)
    history = []
next_date = em.next_step_date(emp, history, grades)

st.markdown("**직무급·단계 이력**")
if history:
    st.dataframe(pd.DataFrame(em.history_rows(history, me=db.current_user_id())), hide_index=True, width="stretch")
else:
    st.caption("시스템 도입 이후 변경 이력이 없습니다.")

hire = date.fromisoformat(emp["hire_date"])
can_rate = user.has_area("인사복무")       # 시스템 관리자는 개인별 평가 등급을 보지 않는다
evaluations: list[dict] = []
if can_rate:
    try:
        evaluations = db.evaluations_of(emp["id"])
    except Exception as e:
        show_error(e)
tab_edit, tab_grade, tab_rating, tab_retire = st.tabs(["정보 수정", "직무급·단계", "평가 등급", "퇴직 처리"])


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

with tab_grade:
    if emp["status"] != "재직":
        st.info("재직 중인 직원만 바꿀 수 있습니다.")
    else:
        eid = emp["id"]
        types = em.change_types_for(emp)
        if em.dates_missing(emp):
            st.warning("적용일이 비어 있습니다. 처음 채우는 변경은 '최초등록'으로 기록됩니다.")
        change_type = st.selectbox("변경 유형", types, key=f"grade_type_{eid}_{int(em.dates_missing(emp))}")
        st.caption(em.CHANGE_HELP[change_type] + " 단계는 자동으로 올리지 않습니다.")
        gmap = em.grade_map(grades)
        if change_type == "정기승급":
            st.info(f"다음 승급 가능일 **{next_date.isoformat() if next_date else em.MISSING}** "
                    f"({em.rule_text(grades)} 기준)")
        if change_type == "승급보류":
            st.markdown(f"직무급·단계 **{em.grade_text(emp)}** (그대로 유지)")
            to_grade, to_step = emp.get("grade"), emp.get("step")
        else:
            g1, g2 = st.columns(2)
            cur = emp.get("grade") if emp.get("grade") in gmap else grade_names[0]
            to_grade = g1.selectbox("직무급", grade_names, index=grade_names.index(cur),
                                    disabled=change_type == "정기승급", key=f"grade_to_{eid}_{change_type}")
            to_step = g2.number_input("단계", min_value=1, max_value=99, step=1, key=f"grade_step_{eid}_{change_type}",
                                      value=em.default_step(emp, change_type, gmap[cur]["max_step"]))
        grade_since = None
        if change_type == "최초등록":
            grade_since = st.date_input("현 직무급 적용일 (최근 승진일)", value=em.to_date(emp.get("grade_since")),
                                        min_value=hire, format="YYYY-MM-DD", key=f"grade_gsince_{eid}")
        effective = st.date_input("현 단계 적용일 (최근 승급일)" if change_type == "최초등록" else "적용일",
                                  value=next_date if change_type == "정기승급" else None,
                                  min_value=hire, format="YYYY-MM-DD", key=f"grade_eff_{eid}_{change_type}")
        reason = st.selectbox("사유", em.REASONS[change_type], index=None, placeholder="사유를 선택하세요",
                              key=f"grade_reason_{eid}_{change_type}")
        if change_type == "승급보류" and reason == "평가결과":
            year = em.hold_eval_year(effective)
            if not can_rate:
                st.caption("시스템 관리자는 개인별 평가 등급을 볼 수 없습니다.")
            elif (rating := em.rating_for(evaluations, year)) is not None:
                st.info(f"{year}년 평가 등급: **{rating}**")
            else:
                st.warning(f"{year}년 평가 등급이 없습니다. [평가 등급] 탭에서 평가 등급을 먼저 입력하세요.")
        st.caption("평가 점수·평가 내용은 입력하지 않습니다. 사유는 코드로만 남습니다.")
        if st.button("직무급·단계 저장", type="primary", key=f"grade_save_{eid}"):
            problems = em.grade_problems(emp, change_type, to_grade, to_step, effective, reason, grade_since,
                                         grades, next_date=next_date)
            if problems:
                for p in problems:
                    st.error(p)
            else:
                try:
                    db.change_employee_grade(eid, change_type, to_grade, int(to_step), effective.isoformat(), reason,
                                             grade_since.isoformat() if grade_since else None)
                except Exception as e:
                    show_error(e)
                else:
                    st.success(f"{change_type} 처리했습니다. 이력 1건이 추가되고 로그기록에 남습니다.")
                    st.rerun()

with tab_rating:
    if not can_rate:
        st.info("평가 등급은 민감 인사정보라 관리 범위의 '인사복무' 담당 관리자만 볼 수 있습니다. "
                "시스템 관리자는 개인별 평가 등급을 조회하지 않습니다.")
    else:
        st.caption("등급(S·A·B·C·D)만 저장합니다. 점수·평가 내용·코멘트는 입력하지 않습니다. "
                   "입력·수정은 로그기록에 남지만 등급 값은 남기지 않습니다.")
        if evaluations:
            st.dataframe(pd.DataFrame(em.rating_rows(evaluations, me=db.current_user_id())),
                         hide_index=True, width="stretch")
        else:
            st.caption("입력된 평가 등급이 없습니다.")
        this_year = date.today().year
        years = list(range(this_year, this_year - 6, -1))
        r1, r2 = st.columns(2)
        year = r1.selectbox("평가 연도", years, index=1, format_func=lambda y: f"{y}년", key=f"rating_year_{emp['id']}")
        current = em.rating_for(evaluations, year)
        rating = r2.selectbox("등급", em.RATINGS, index=None, placeholder="등급을 선택하세요",
                              key=f"rating_value_{emp['id']}")
        if current:
            st.caption(f"{year}년에 입력된 등급이 있습니다(현재 {current}). 저장하면 수정됩니다.")
        if st.button("평가 등급 저장", type="primary", key=f"rating_save_{emp['id']}"):
            problems = em.rating_problems(year, rating)
            if not problems and rating == current:
                problems = ["입력된 등급과 같습니다."]
            if problems:
                for p in problems:
                    st.error(p)
            else:
                existing = next((e["id"] for e in evaluations if int(e["eval_year"]) == int(year)), None)
                try:
                    db.save_evaluation(emp["id"], int(year), rating, existing)
                except Exception as e:
                    show_error(e)
                else:
                    st.success(f"{year}년 평가 등급을 {'수정' if existing else '입력'}했습니다.")
                    st.rerun()

with tab_retire:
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
