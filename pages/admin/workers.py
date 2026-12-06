"""근로자 현황 (관리자 전용, '인사복무' 권한, 설계서 5.2.4, 5.2.7)

- 기관별: 관할 기관의 인원, 연차 사용률, 병가·공가·특별휴가, 출장·교육, 조합활동·육아시간 사용 합계
- 개인별: 근로자 한 명의 연차 잔여·사용 이력, 유형별 사용량, 신청 내역 (조회는 로그기록에 남김)
시스템 관리자는 권한 매트릭스상 이 화면이 없다 (개인별 상세 ✕). 범위는 RLS 가 정한다.
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db, rules, service
from core.ui import fmt_kst, guard, hero, mask_name, need_supabase, show_error

user = guard("workers")
hero("근로자 현황", f"관할 기관·근로자별 휴가·복무 사용 현황입니다. · {user.scope_label}")
if need_supabase():
    st.stop()

year = st.selectbox("연도", [date.today().year, date.today().year - 1], key="wk_year")
try:
    emps = [e for e in db.scope_employees() if e["status"] == "재직"]
    reqs = db.scope_requests(year)
    txs = db.scope_leave_transactions(year)
    types = db.request_types()
    union = db.scope_union_time_off()
except Exception as e:
    show_error(e)
    st.stop()

by_code = {t["code"]: t for t in types}
req_by_emp: dict[int, list[dict]] = {}
for r in reqs:
    req_by_emp.setdefault(r["employee_id"], []).append(r)
tx_by_emp: dict[int, list[dict]] = {}
for t in txs:
    tx_by_emp.setdefault(t["employee_id"], []).append(t)

# 기관별 표에 보일 분류 (조합활동은 공가 안의 유형이지만 따로 관리하므로 별도 열)
COLS = ["병가", "공가", "특별휴가", "법정·약정휴가", "출장", "교육", "육아시간"]

tab1, tab2 = st.tabs(["기관별", "개인별"])

with tab1:
    rows = []
    for org in sorted({e["organizations"]["path"] for e in emps}):
        members = [e for e in emps if e["organizations"]["path"] == org]
        ids = {e["id"] for e in members}
        s = rules.usage_summary([t for t in txs if t["employee_id"] in ids])
        org_reqs = [r for r in reqs if r["employee_id"] in ids]
        totals = service.category_totals(org_reqs, by_code)
        row = {"기관": members[0]["organizations"]["name"], "인원": len(members),
               "연차 사용률": float(s["rate"]), "연차 사용": service.days_text(s["used"])}
        for cat in COLS:
            d, h = totals.get(cat, (0, 0))
            row[cat] = " ".join(x for x in [f"{service.num(d)}일" if d else "", f"{service.num(h)}시간" if h else ""] if x) or "-"
        d, h = service.type_totals(org_reqs, "조합활동")
        row["조합활동"] = " ".join(x for x in [f"{service.num(d)}일" if d else "", f"{service.num(h)}시간" if h else ""] if x) or "-"
        rows.append(row)
    if not rows:
        st.info("관할 근로자가 없습니다.")
    else:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"연차 사용률": st.column_config.ProgressColumn(
                         "연차 사용률", format="percent", min_value=0, max_value=1)})
        st.caption("승인된 신청 기준 합계 (취소요청 중인 건 포함). 이름 없이 기관 단위로 집계합니다.")

with tab2:
    if not emps:
        st.info("관할 근로자가 없습니다.")
        st.stop()
    labels = {e["id"]: f"{e['employee_no']} · {mask_name(e['name'])} · {e['organizations']['name']}" for e in emps}
    pick = st.selectbox("근로자", list(labels), format_func=labels.get, index=None, placeholder="근로자를 선택하세요")
    if pick is None:
        st.stop()
    emp = next(e for e in emps if e["id"] == pick)
    if st.session_state.get("_wk_logged") != (pick, year):        # 같은 조회를 다시 그릴 때 중복 기록하지 않음
        db.write_audit("직원 정보 조회", "employees", str(pick), {"screen": "근로자 현황", "year": year})
        st.session_state["_wk_logged"] = (pick, year)

    mine = req_by_emp.get(pick, [])
    s = rules.usage_summary(tx_by_emp.get(pick, []))
    st.markdown(f"**{emp['name']}** ({emp['employee_no']}) · {emp['organizations']['name']} · {emp['job_type']} · "
                f"입사 {emp['hire_date']}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("연차 발생", service.days_text(s["granted"]))
    k2.metric("연차 사용", service.days_text(s["used"]))
    k3.metric("연차 잔여", service.days_text(s["remaining"]))
    k4.metric("승인대기", f"{sum(1 for r in mine if r['status'] == '신청')}건")
    ut = [u for u in union if u["employee_id"] == pick]
    if ut:
        st.caption("근로시간면제자 지정: " + ", ".join(f"{u['valid_from']}~{u['valid_to']}" for u in ut))

    usage = service.usage_by_type(mine, types)
    if usage:
        st.markdown("**유형별 사용량**")
        st.dataframe(pd.DataFrame(usage), hide_index=True, width="stretch")
    if mine:
        st.markdown("**신청 내역**")
        st.dataframe(pd.DataFrame([{
            "유형": r["request_type"], "사용일": service.period(r),
            "사용량": service.amount(r, by_code.get(r["request_type"], {}).get("unit")),
            "구분": r["timing"], "상태": service.STATUS_LABEL.get(r["status"], r["status"]),
            "신청일": fmt_kst(r["created_at"], with_time=False), "처리 사유": r.get("decision_reason") or "",
        } for r in sorted(mine, key=lambda x: x["start_date"], reverse=True)]), hide_index=True, width="stretch")
    else:
        st.info(f"{year}년 신청이 없습니다.")
