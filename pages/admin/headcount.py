"""인력·통계 (관리자 전용, 설계서 5.2.4, 9장, 10.3-8)

정원 대비 현원, 직종별 현황, 기관별 연차 사용률, 유형별 복무 신청 통계.
- '인사복무' 관리자: 관할 기관 / 시스템 관리자: 전체 기관 (개인 행이 아닌 DB 집계 함수만 사용)
개인 이름은 표시하지 않고 집계만 보여 준다 (설계서 7.4). 현원은 근로자(공무직)만 센다.
"""

from datetime import date

import pandas as pd
import streamlit as st

from core import db
from core.ui import guard, hero, need_supabase, show_error

user = guard("headcount")
hero("인력·통계", f"정원 대비 현원과 연차 사용률, 복무 신청 통계입니다. · {user.scope_label}")
if need_supabase():
    st.stop()

year = st.selectbox("연도", [date.today().year, date.today().year - 1], key="hc_year")

try:
    employees = db.scope_employees()
    quotas = db.scope_quotas(year)
    usage = db.leave_usage_stats(year)
    stats = db.request_stats(year)
except Exception as e:
    show_error(e)
    st.stop()

emp = pd.DataFrame([{
    "id": e["id"], "기관": e["organizations"]["name"], "경로": e["organizations"]["path"],
    "직종": e["job_type"], "상태": e["status"],
} for e in employees], columns=["id", "기관", "경로", "직종", "상태"])
active = emp[emp["상태"] == "재직"]
pending = sum(int(s["cnt"]) for s in stats if s["status"] in ("신청", "취소요청"))

# -----------------------------------------------------------------------------
# 요약
# -----------------------------------------------------------------------------
quota_total = sum(q["quota"] for q in quotas)
k1, k2, k3, k4 = st.columns(4)
k1.metric("현원 (재직 근로자)", f"{len(active)}명")
k2.metric(f"{year} 정원", f"{quota_total}명" if quotas else "-")
k3.metric("정원 대비", f"{len(active) - quota_total:+d}명" if quotas else "-")
k4.metric("처리 대기 (승인대기·취소요청)", f"{pending}건")

# -----------------------------------------------------------------------------
# 기관·직종별 정원 대비 현원
# -----------------------------------------------------------------------------
st.subheader("기관·직종별 정원 대비 현원")
cur = active.groupby(["경로", "기관", "직종"]).size().rename("현원").reset_index()
q = pd.DataFrame([{"경로": x["organizations"]["path"], "기관": x["organizations"]["name"], "직종": x["job_type"],
                   "정원": x["quota"]} for x in quotas], columns=["경로", "기관", "직종", "정원"])
table = pd.merge(q, cur, on=["경로", "기관", "직종"], how="outer").fillna({"정원": 0, "현원": 0})
if table.empty:
    st.info("관리 범위 안의 직원·정원 정보가 없습니다.")
else:
    table[["정원", "현원"]] = table[["정원", "현원"]].astype(int)
    table["차이"] = table["현원"] - table["정원"]
    table["충원율"] = table.apply(lambda r: r["현원"] / r["정원"] if r["정원"] else None, axis=1)
    st.dataframe(
        table.sort_values(["경로", "직종"]).drop(columns=["경로"]), hide_index=True, width="stretch",
        column_config={"충원율": st.column_config.ProgressColumn("충원율", format="percent", min_value=0, max_value=1.5)},
    )
    st.caption("차이가 음수면 결원, 양수면 정원 초과입니다. 정원이 없는 직종은 충원율을 표시하지 않습니다.")

# -----------------------------------------------------------------------------
# 직종별 현황
# -----------------------------------------------------------------------------
st.subheader("직종별 현황")
if active.empty:
    st.info("재직 근로자가 없습니다.")
else:
    by_job = active.groupby("직종").size().rename("현원").reset_index().sort_values("현원", ascending=False)
    st.dataframe(by_job, hide_index=True, width="stretch")

# -----------------------------------------------------------------------------
# 기관별 연차 사용률 (DB 집계, 설계서 5.2.4)
# -----------------------------------------------------------------------------
st.subheader(f"{year}년 기관별 연차 사용률")
if not usage:
    st.info("연가 이력이 없습니다.")
else:
    u = pd.DataFrame([{
        "기관": x["org_name"], "인원": int(x["people"]), "발생": float(x["granted"]),
        "사용": float(x["used"]), "잔여": float(x["remaining"]),
        "사용률": float(x["used"]) / float(x["granted"]) if float(x["granted"]) else 0.0,
    } for x in usage])
    granted, used = u["발생"].sum(), u["사용"].sum()
    st.metric("전체 사용률", f"{(used / granted if granted else 0):.1%}", help=f"발생 {granted:g}일 중 사용 {used:g}일")
    st.dataframe(u, hide_index=True, width="stretch",
                 column_config={"사용률": st.column_config.ProgressColumn("사용률", format="percent", min_value=0, max_value=1)})
    st.caption("사용 = 승인된 사용일수 − 승인 후 취소로 되돌린 일수. 잔여 = 거래 이력 합계.")

# -----------------------------------------------------------------------------
# 유형별 복무 신청 통계 (DB 집계)
# -----------------------------------------------------------------------------
st.subheader(f"{year}년 유형별 휴가·복무 신청")
if not stats:
    st.info("신청이 없습니다.")
else:
    df = pd.DataFrame(stats)
    used = df[df["status"].isin(["승인", "취소요청"])]
    summary = (used.groupby(["category", "request_type", "unit"])
               .agg(건수=("cnt", "sum"), 인원=("people", "sum"), 일수=("days", "sum"), 시간=("hours", "sum"))
               .reset_index().rename(columns={"category": "분류", "request_type": "유형", "unit": "단위"}))
    st.markdown("**승인된 사용** (기관 합계)")
    st.dataframe(summary, hide_index=True, width="stretch")
    by_status = df.pivot_table(index="org_name", columns="status", values="cnt", aggfunc="sum", fill_value=0)
    st.markdown("**기관별 상태별 건수**")
    st.dataframe(by_status.rename(columns={"신청": "승인대기"}), width="stretch")
    late = int(df["late_cnt"].sum())
    st.caption(f"사후 신청 {late}건 포함. '인원'은 유형·기관별 인원의 합으로, 같은 사람이 여러 번 셀 수 있습니다.")
