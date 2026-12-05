"""승인 대기 (관리자 전용, '인사복무' 권한, 설계서 5.2.7, 5.2.8)

관할 범위(RLS) 안 근로자의 처리 대기 신청:
[휴가·복무]
- 승인대기: 승인 / 반려(사유 필수)
- 취소요청: 취소 승인(사용량 복구) / 취소요청 반려(사유 필수, 승인 유지)
[증명서] 재직·경력증명서 발급(발급번호 자동) / 반려(사유 필수)
처리자·처리일시·사유는 DB 가 자동 기록한다. 관리자가 근로자 신청을 대신 등록하는 기능은 없다.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

import streamlit as st

from core import db, service
from core.ui import guard, hero, need_supabase, show_error

user = guard("approvals")
hero("승인 대기", f"관할 근로자의 신청을 승인·반려하고 증명서를 발급합니다. · {user.scope_label}")
if need_supabase():
    st.stop()

try:
    rows = db.scope_requests(None, ("신청", "취소요청"))
    certs = db.scope_certificates(("신청",))
    types = {t["code"]: t for t in db.request_types()}
    years = sorted({int(r["start_date"][:4]) for r in rows} | {date.today().year})
    balance: dict[tuple[int, int], Decimal] = defaultdict(lambda: Decimal(0))
    for y in years:
        for tx in db.scope_leave_transactions(y):
            balance[(tx["employee_id"], y)] += Decimal(str(tx["days"]))
except Exception as e:
    show_error(e)
    st.stop()

tab_leave, tab_cert = st.tabs([f"휴가·복무 ({len(rows)})", f"증명서 발급 ({len(certs)})"])


def _do(fn, item_id: int, status: str, reason: str | None, done: str) -> None:
    try:
        fn(item_id, status, reason)
    except Exception as e:
        show_error(e)
    else:
        st.toast(done)
        st.rerun()


with tab_leave:
    c1, c2, c3 = st.columns(3)
    kind = c1.radio("구분", ["전체", "승인대기", "취소요청"], horizontal=True)
    cats = c2.multiselect("분류", service.CATEGORIES, placeholder="전체 (선택하면 거름)")
    orgs = sorted({r["employees"]["organizations"]["name"] for r in rows})
    org = c3.selectbox("기관", ["전체"] + orgs)

    view = rows
    if kind == "승인대기":
        view = [r for r in view if r["status"] == "신청"]
    elif kind == "취소요청":
        view = [r for r in view if r["status"] == "취소요청"]
    if cats:
        view = [r for r in view if types.get(r["request_type"], {}).get("category") in cats]
    if org != "전체":
        view = [r for r in view if r["employees"]["organizations"]["name"] == org]

    st.caption(f"{len(view)}건")
    if not view:
        st.info("처리할 신청이 없습니다.")

    for r in view:
        emp = r["employees"]
        t = types.get(r["request_type"], {"evidence": "없음", "deducts_annual": False})
        with st.container(border=True):
            st.markdown(f"**{emp['name']}** ({emp['employee_no']}) · {emp['organizations']['name']} · {emp['job_type']}  \n"
                        f"**{r['request_type']}** · {service.period(r)} · **{service.amount(r)}** · "
                        f"{service.status_text(r['status'])}" + (" · ⚠️ 사후 신청" if r["timing"] == "사후" else ""))
            lines = [f"신청일 {r['created_at'][:10]}"]
            if t.get("deducts_annual"):
                y = int(r["start_date"][:4])
                lines.append(f"{y}년 연차 잔여 {service.days_text(balance[(r['employee_id'], y)])}")
            if r.get("late_reason"):
                lines.append(f"사후 신청 사유: {r['late_reason']}")
            if r.get("place") or r.get("purpose"):
                lines.append(f"장소 {r.get('place') or '-'} · 목적 {r.get('purpose') or '-'}")
            if r.get("memo"):
                lines.append(f"메모: {r['memo']}")
            if t.get("evidence") and t["evidence"] != "없음":
                lines.append(f"증빙 {t['evidence']}: {t.get('evidence_hint') or ''}")
            if r["status"] == "취소요청":
                lines.append(f"취소 요청 사유: {r.get('cancel_reason') or '-'} ({(r.get('cancel_requested_at') or '')[:10]})")
            st.caption("  \n".join(lines))

            reason = st.text_input("처리 사유 (반려·취소요청 반려 시 필수)", key=f"reason_{r['id']}", max_chars=200)
            b1, b2, _ = st.columns([1, 1, 3])
            if r["status"] == "신청":
                if b1.button("승인", key=f"ok_{r['id']}", type="primary"):
                    _do(db.decide_request, r["id"], "승인", reason, "승인했습니다.")
                if b2.button("반려", key=f"no_{r['id']}", disabled=not reason.strip()):
                    _do(db.decide_request, r["id"], "반려", reason, "반려했습니다.")
            else:
                if b1.button("취소 승인", key=f"ok_{r['id']}", type="primary"):
                    _do(db.decide_request, r["id"], "승인취소", reason, "취소를 승인하고 사용량을 복구했습니다.")
                if b2.button("취소요청 반려", key=f"no_{r['id']}", disabled=not reason.strip()):
                    _do(db.decide_request, r["id"], "승인", reason, "취소 요청을 반려했습니다. 승인이 유지됩니다.")

with tab_cert:
    if not certs:
        st.info("발급 대기 중인 증명서 신청이 없습니다.")
    for c in certs:
        emp = c["employees"]
        with st.container(border=True):
            st.markdown(f"**{emp['name']}** ({emp['employee_no']}) · {emp['organizations']['name']} · {emp['job_type']}  \n"
                        f"**{c['cert_type']}** · {c['copies']}부 · 용도 {c['purpose']}"
                        + (f" · 제출처 {c['submit_to']}" if c.get("submit_to") else ""))
            st.caption(f"신청일 {c['created_at'][:10]} · 입사일 {emp['hire_date']} · 재직 상태 {emp['status']}")
            reason = st.text_input("반려 사유 (반려 시 필수)", key=f"cert_reason_{c['id']}", max_chars=200)
            b1, b2, _ = st.columns([1, 1, 3])
            if b1.button("발급", key=f"cert_ok_{c['id']}", type="primary"):
                _do(db.decide_certificate, c["id"], "발급", None, "발급했습니다. 근로자가 내려받을 수 있습니다.")
            if b2.button("반려", key=f"cert_no_{c['id']}", disabled=not reason.strip()):
                _do(db.decide_certificate, c["id"], "반려", reason, "반려했습니다.")
