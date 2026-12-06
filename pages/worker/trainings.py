"""내 안전교육 (근로자 전용, 설계서 9장, 02_rls.sql 13번)

- 나에게 보이는 교육(전체 대상 또는 내 기관이 대상 기관 하위인 교육, RLS)과 내 이수 상태
- [교육 링크 열기], "교육을 끝까지 수강했습니다" 확인 후 [이수 완료] → 본인 이수 등록(확인자 비움)
- 기간 전이면 버튼을 끈다. 이미 이수한 교육은 체크박스·버튼 대신 "이수 완료(…한국 시간)"만 보여 준다.
  관할 '안전' 관리자가 확인하면 '이수 · 확인완료'
"""

from datetime import date

import streamlit as st

from core import db
from core import trainings as tr
from core.ui import guard, hero, need_supabase, show_error

user = guard("my_trainings")
hero("내 안전교육", "나에게 배정된 안전보건교육을 수강하고 이수를 등록합니다.")
if need_supabase() or user.employee_id is None:
    st.stop()

try:
    items = db.trainings()
    mine = {c["training_id"]: c for c in db.my_training_completions(user.employee_id)}
    orgs_by_id = {o["id"]: o for o in db.organizations()}
except Exception as e:
    show_error(e)
    st.stop()

today = date.today()
if not items:
    st.info("배정된 안전교육이 없습니다.")
for t in items:
    done = mine.get(t["id"])
    status = tr.status_of(done)
    with st.container(border=True):
        st.markdown(f"**{t['title']}** · {status}")
        st.caption(f"기간 {t['start_date']} ~ {t['due_date']} ({tr.phase(t, today)}) · 대상 {tr.target_label(t, orgs_by_id)}")
        if t.get("description"):
            st.write(t["description"])
        if t.get("link_url"):
            st.link_button("교육 링크 열기", t["link_url"])
        if done:                                   # 이미 이수: 체크박스·버튼 없이 완료 시각만
            st.success(tr.done_text(done))
            continue
        block = tr.complete_block_reason(t, done, today)
        agreed = st.checkbox("교육을 끝까지 수강했습니다", key=f"tr_ok_{t['id']}", disabled=block is not None)
        if st.button("이수 완료", key=f"tr_done_{t['id']}", type="primary", disabled=block is not None or not agreed):
            try:
                db.complete_training(t["id"], user.employee_id)
            except Exception as e:
                show_error(e)
            else:
                st.success("이수를 등록했습니다. 관할 담당자가 확인하면 '이수 · 확인완료'로 바뀝니다.")
                st.rerun()
        if block:
            st.caption(block)
