"""전체 신청 현황 (관리자 전용, '인사복무' 권한, 설계서 5.2.7, 7.4)

관할 범위(RLS) 안 모든 신청을 연도·분류·유형·상태·기관·사전/사후로 조회한다.
목록 이름은 마스킹, CSV 내려받기는 로그기록에 남긴다.
승인 후 취소(관리자 직접)는 사유 필수 — 연차는 사용일수가 복구된다.
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db, service
from core.ui import fmt_kst, guard, hero, mask_name, need_supabase, show_error

user = guard("requests")
hero("전체 신청 현황", f"관할 근로자의 휴가·복무 신청 전체입니다. · {user.scope_label}")
if need_supabase():
    st.stop()

today = date.today()
c1, c2, c3 = st.columns(3)
year = c1.selectbox("연도", [today.year, today.year + 1, today.year - 1], key="adm_req_year")
try:
    rows = db.scope_requests(year)
    types = {t["code"]: t for t in db.request_types()}
except Exception as e:
    show_error(e)
    st.stop()

cats = c2.multiselect("분류", service.CATEGORIES, placeholder="전체 (선택하면 거름)")
statuses = c3.multiselect("상태", list(service.STATUS_LABEL), format_func=service.status_text,
                          placeholder="전체 (선택하면 거름)")
c4, c5 = st.columns(2)
orgs = sorted({r["employees"]["organizations"]["name"] for r in rows})
org = c4.selectbox("기관", ["전체"] + orgs)
timing = c5.radio("구분", ["전체", "사전", "사후"], horizontal=True)

view = [r for r in rows
        if (not cats or types.get(r["request_type"], {}).get("category") in cats)
        and (not statuses or r["status"] in statuses)
        and (org == "전체" or r["employees"]["organizations"]["name"] == org)
        and (timing == "전체" or r["timing"] == timing)]

if not view:
    st.info("조건에 맞는 신청이 없습니다.")
    st.stop()

table = pd.DataFrame([{
    "기관": r["employees"]["organizations"]["name"],
    "사번": r["employees"]["employee_no"],
    "이름": mask_name(r["employees"]["name"]),
    "분류": types.get(r["request_type"], {}).get("category", ""),
    "유형": r["request_type"],
    "사용일": service.period(r),
    "사용량": service.amount(r, types.get(r["request_type"], {}).get("unit")),
    "구분": r["timing"],
    "상태": service.STATUS_LABEL.get(r["status"], r["status"]),
    "신청일": fmt_kst(r["created_at"], with_time=False),
    "처리 사유": r.get("decision_reason") or "",
} for r in view])
st.dataframe(table, hide_index=True, width="stretch")
st.caption(f"{len(table)}건 · 목록의 이름은 일부를 가립니다. 개인별 상세는 '근로자 현황'에서 확인하세요.")

st.download_button(
    "CSV 내려받기", table.to_csv(index=False).encode("utf-8-sig"), file_name=f"requests_{year}.csv",
    mime="text/csv", on_click=db.write_audit,
    args=("CSV 내려받기", "leave_requests", None, {"year": year, "rows": int(len(table))}),
)

approved = [r for r in view if r["status"] == "승인"]
if approved:
    with st.expander("승인 후 취소 (관리자 직접, 사유 필수)"):
        st.caption("근로자가 취소를 요청한 건은 '승인 대기' 화면에서 처리하세요.")
        labels = {f"{r['employees']['employee_no']} · {r['request_type']} · {service.period(r)}": r["id"]
                  for r in approved}
        choice = st.selectbox("취소할 승인 건", list(labels))
        reason = st.text_input("승인 후 취소 사유 (필수)", max_chars=200, key="revoke_reason")
        if st.button("승인 취소", key="revoke", disabled=not reason.strip()):
            try:
                db.decide_request(labels[choice], "승인취소", reason)
            except Exception as e:
                show_error(e)
            else:
                st.toast("승인을 취소했습니다. 연차는 사용일수가 복구됩니다.")
                st.rerun()
