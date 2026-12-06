"""안전교육 관리 (관리자 전용, '안전' 권한자·시스템 관리자, 설계서 9장, 02_rls.sql 13번)

- 교육 등록: 제목·설명·링크(https 만)·시작일·마감일·대상 기관(내 '안전' 관리 범위 안. 시스템 관리자는 전체 기관도)
- 교육별 이수 현황: 대상자 수·이수자 수·이수율·확인 대기 목록, [확인] → confirmed_by 에 내 계정
- 등록·수정 로그기록은 DB 트리거, 이수 확인은 앱이 로그기록(교육 번호·직원 번호만)

대상자 수는 이 계정이 볼 수 있는 직원 명단(employees RLS: 본인·'인사복무' 관리 범위·시스템 관리자)으로 센다.
'인사복무' 권한 없이 '안전' 권한만 있는 관리자는 명단을 볼 수 없어 대상자 수·이수율을 계산할 수 없다
(이수 기록 자체는 '안전' 권한으로 보인다). 이 경우 화면에 그 사실을 표시한다. SQL 은 바꾸지 않았다.
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db
from core import trainings as tr
from core.ui import guard, hero, need_supabase, show_error

user = guard("trainings")
is_sysadmin = user.has_area("시스템")
hero("안전교육", "안전보건교육을 등록하고 이수 현황을 확인합니다.")
if need_supabase():
    st.stop()

scopes = tr.safety_scopes(user.grants)
can_see_people = is_sysadmin or user.has_area("인사복무")
try:
    items = db.trainings()
    org_rows = db.organizations()
    completions = db.training_completions([t["id"] for t in items])
    employees = db.scope_employees() if can_see_people else []
    me = db.current_user_id()
except Exception as e:
    show_error(e)
    st.stop()
orgs_by_id = {o["id"]: o for o in org_rows}

tab_status, tab_new = st.tabs(["이수 현황", "교육 등록"])

with tab_status:
    if not can_see_people:
        st.warning("이 계정에는 '인사복무' 권한이 없어 직원 명단을 볼 수 없습니다. 그래서 대상자 수·이수율은 계산하지 "
                   "않고, '안전' 권한으로 보이는 이수 기록(확인 대기)만 보여 줍니다. (DB 권한 규칙상 제한)")
    if not items:
        st.info("등록된 안전교육이 없습니다.")
    by_training: dict[int, list] = {}
    for c in completions:
        by_training.setdefault(c["training_id"], []).append(c)
    for t in items:
        rows = by_training.get(t["id"], [])
        target_rows = tr.targets(t, employees, orgs_by_id, scopes, is_sysadmin) if can_see_people else []
        s = tr.stats(target_rows, rows)
        with st.expander(f"{t['title']} · {t['start_date']} ~ {t['due_date']} · {tr.target_label(t, orgs_by_id)}"
                         + (f" · 확인 대기 {len(s['pending'])}건" if s["pending"] else "")):
            if can_see_people:
                k1, k2, k3 = st.columns(3)
                k1.metric("대상자 (내 관리 범위)", f"{s['targets']}명")
                k2.metric("이수자", f"{s['done']}명")
                k3.metric("이수율", f"{s['rate']}%")
            st.markdown("**확인 대기**")
            if not s["pending"]:
                st.caption("확인 대기 중인 이수 기록이 없습니다.")
            for c in s["pending"]:
                a, b = st.columns([4, 1])
                a.write(tr.pending_label(c))
                if b.button("확인", key=f"tr_confirm_{t['id']}_{c['employee_id']}"):
                    try:
                        db.confirm_training(t["id"], c["employee_id"], me)
                    except Exception as e:
                        show_error(e)
                    else:
                        st.toast("이수를 확인했습니다. 로그기록에 남습니다.")
                        st.rerun()
            confirmed = [c for c in rows if c.get("confirmed_by")]
            if confirmed:
                st.caption(f"확인 완료 {len(confirmed)}건")
    st.caption("이름은 일부를 가립니다. 대상자는 교육 대상 기관과 하위 기관의 재직 직원 중 내 관리 범위 안 직원입니다.")

with tab_new:
    choices = tr.org_choices(org_rows, scopes, is_sysadmin)
    ALL = "ALL"                                      # 전체 기관 (선택 안 함(None)과 구분)
    options = ([ALL] if is_sysadmin else []) + [o["id"] for o in choices]
    with st.form("training_new", clear_on_submit=True):
        title = st.text_input("제목", max_chars=200, placeholder="예: 동절기 한파 대비 안전교육")
        desc = st.text_area("설명", max_chars=1000, placeholder="교육 내용과 수강 방법을 적으세요")
        link = st.text_input("교육 링크 (https 만, 선택)", max_chars=500, placeholder="https://")
        c1, c2 = st.columns(2)
        start = c1.date_input("시작일", value=date.today(), format="YYYY-MM-DD")
        due = c2.date_input("마감일", value=None, format="YYYY-MM-DD")
        org_id = st.selectbox("대상 기관", options, index=None, placeholder="대상 기관을 선택하세요",
                              format_func=lambda i: "전체 기관 (시스템 관리자만)" if i == ALL
                              else f"{orgs_by_id[i]['name']} ({orgs_by_id[i]['path']}) 및 하위 기관")
        st.caption("대상 기관은 내 '안전' 관리 범위 안에서만 고를 수 있습니다.")
        sent = st.form_submit_button("교육 등록", type="primary")
    if sent:
        problems = tr.form_problems(title, link, start, due, org_id is not None)
        if problems:
            for p in problems:
                st.error(p)
        else:
            try:
                db.create_training(None if org_id == ALL else org_id, title, desc, link,
                                   start.isoformat(), due.isoformat())
            except Exception as e:
                show_error(e)
            else:
                st.success("교육을 등록했습니다. 로그기록에 남습니다.")
                st.rerun()
