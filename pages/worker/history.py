"""내 이력 (근로자 전용): 연가 원장, 유형별 사용 이력, 교육 이력 (설계서 5.2.1, 5.2.7)

- 연가 원장: 발생·사용·취소·이월·소멸·정정 거래. 잔여 = 거래 합계 (덮어쓰기 없음)
- 유형별 사용: 승인된 신청(취소요청 포함)의 유형별 사용량과 연 한도
- 교육 이력: 승인된 '교육' 신청 + 안전보건교육 이수 기록
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db, service
from core.ui import fmt_kst, guard, hero, need_supabase, show_error

user = guard("my_history")
hero("내 이력", "연가 원장, 실제 사용 이력, 교육 이력을 확인합니다.")
if need_supabase():
    st.stop()

year = st.selectbox("연도", [date.today().year, date.today().year - 1], key="my_hist_year")
try:
    txs = db.leave_transactions_of(user.employee_id, year)
    reqs = db.requests_of(user.employee_id, year)
    types = db.request_types()
    trainings = db.training_completions_of(user.employee_id)
except Exception as e:
    show_error(e)
    st.stop()

tab1, tab2, tab3 = st.tabs(["연가 원장", "사용 이력", "교육 이력"])

with tab1:
    if not txs:
        st.info("연가 이력이 없습니다.")
    else:
        df = pd.DataFrame(txs)
        df["누계"] = df["days"].astype(float).cumsum()
        st.dataframe(df.rename(columns={"transaction_date": "일자", "transaction_type": "구분", "days": "일수",
                                        "reason_code": "사유"})[["일자", "구분", "일수", "누계", "사유"]],
                     hide_index=True, width="stretch")
        st.caption("잔여일수는 이 이력의 합계로 계산됩니다. 담당자도 잔여일수를 직접 덮어쓸 수 없습니다.")

with tab2:
    usage = service.usage_by_type(reqs, types)
    if usage:
        st.markdown("**유형별 사용량** (승인 기준, 취소요청 중인 건 포함)")
        st.dataframe(pd.DataFrame(usage), hide_index=True, width="stretch")
    by_code = {t["code"]: t for t in types}
    used = [r for r in reqs if r["status"] in service.USED]
    if not used:
        st.info("승인된 사용 이력이 없습니다.")
    else:
        st.markdown("**실제 사용 이력**")
        st.dataframe(pd.DataFrame([{
            "유형": r["request_type"], "사용일": service.period(r),
            "사용량": service.amount(r, by_code.get(r["request_type"], {}).get("unit")),
            "구분": r["timing"], "상태": service.STATUS_LABEL.get(r["status"], r["status"]),
            "신청일": fmt_kst(r["created_at"], with_time=False),
        } for r in sorted(used, key=lambda x: x["start_date"])]), hide_index=True, width="stretch")

with tab3:
    edu = [r for r in reqs if r["request_type"] == "교육" and r["status"] in service.USED]
    rows = [{"구분": "교육 신청(승인)", "교육": r.get("purpose") or "-", "장소": r.get("place") or "-",
             "일자": service.period(r)} for r in edu]
    rows += [{"구분": "안전보건교육 이수", "교육": c["safety_trainings"]["title"], "장소": "-",
              "일자": fmt_kst(c["completed_at"], with_time=False)} for c in trainings]
    if not rows:
        st.info("교육 이력이 없습니다.")
    else:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
