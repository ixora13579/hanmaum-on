"""내 신청 현황 (근로자 전용, 설계서 5.2.7, 5.2.8)

본인 신청만 보인다 (RLS).
[휴가·복무] 상태별 처리
- 승인대기: 신청 취소 (승인 전 취소, 사유 선택)
- 승인: 취소 요청 (승인 후 취소 요청, 사유 필수 → 관리자가 처리할 때까지 차감 유지)
- 반려·취소: 처리 사유 확인. 처리 이력(누가·언제·사유)은 DB 트리거가 남긴다
[증명서] 재직증명서·경력증명서 신청 → 관할 담당자가 직인을 찍어 스캔한 PDF 를 올려 발급 → 그 PDF 를 내려받음
          (60초 동안만 쓸 수 있는 주소, 설계서 5.2.8). 시스템이 만든 HTML 증명서는 직원에게 주지 않는다.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from core import certificates, db, service
from core.ui import guard, hero, need_supabase, show_error

KST = ZoneInfo("Asia/Seoul")
user = guard("my_requests")
hero("내 신청 현황", "휴가·복무 신청 상태를 확인하고 취소하거나, 재직·경력증명서를 신청합니다.")
if need_supabase():
    st.stop()


def _kst(v: str | None) -> str:
    return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(KST).strftime("%Y-%m-%d %H:%M") if v else ""


tab_leave, tab_cert = st.tabs(["휴가·복무", "증명서 (재직·경력)"])

# =============================================================================
# 휴가·복무
# =============================================================================
with tab_leave:
    today = date.today()
    c1, c2 = st.columns([1, 3])
    year = c1.selectbox("연도", [today.year, today.year + 1, today.year - 1], key="my_req_year")
    picked = c2.multiselect("상태", list(service.STATUS_LABEL), format_func=service.status_text,
                            placeholder="전체 (선택하면 거름)")
    try:
        rows = db.requests_of(user.employee_id, year)
        history = db.request_history([r["id"] for r in rows])
    except Exception as e:
        show_error(e)
        rows, history = [], []
    if picked:
        rows = [r for r in rows if r["status"] in picked]
    if not rows:
        st.info("신청 내역이 없습니다.")

    hist_by: dict[int, list[dict]] = {}
    for h in history:
        hist_by.setdefault(h["request_id"], []).append(h)

    for r in rows:
        with st.container(border=True):
            st.markdown(f"**{r['request_type']}** · {service.period(r)} · {service.amount(r)} · "
                        f"{service.status_text(r['status'])}" + (" · 사후 신청" if r["timing"] == "사후" else ""))
            lines = [f"신청일 {_kst(r['created_at'])}"]
            if r.get("place") or r.get("purpose"):
                lines.append(f"장소 {r.get('place') or '-'} · 목적 {r.get('purpose') or '-'}")
            if r.get("late_reason"):
                lines.append(f"사후 신청 사유: {r['late_reason']}")
            if r.get("memo"):
                lines.append(f"메모: {r['memo']}")
            if r.get("cancel_reason"):
                lines.append(f"취소 사유: {r['cancel_reason']}")
            if r.get("decision_reason"):
                lines.append(f"처리 사유: {r['decision_reason']}")
            st.caption("  \n".join(lines))

            if r["status"] == "신청":
                with st.expander("신청 취소 (승인 전)"):
                    reason = st.text_input("취소 사유 (선택)", key=f"c_reason_{r['id']}", max_chars=200)
                    if st.button("신청 취소", key=f"cancel_{r['id']}"):
                        try:
                            db.cancel_request(r["id"], reason)
                        except Exception as e:
                            show_error(e)
                        else:
                            st.rerun()
            elif r["status"] == "승인":
                with st.expander("취소 요청 (승인 후)"):
                    st.caption("관리자가 취소를 승인하면 사용량이 복구됩니다. 그전까지는 승인 상태가 유지됩니다.")
                    reason = st.text_input("취소 요청 사유 (필수)", key=f"r_reason_{r['id']}", max_chars=200)
                    if st.button("취소 요청", key=f"req_cancel_{r['id']}", disabled=not reason.strip()):
                        try:
                            db.request_cancellation(r["id"], reason)
                        except Exception as e:
                            show_error(e)
                        else:
                            st.rerun()
            elif r["status"] == "취소요청":
                st.info("취소 요청을 관리자가 확인하고 있습니다.")

            hs = hist_by.get(r["id"], [])
            if hs:
                with st.expander("처리 이력"):
                    for h in hs:
                        move = (f"{service.STATUS_LABEL.get(h['from_status'], h['from_status'])} → "
                                if h["from_status"] else "")
                        st.caption(f"{_kst(h['at'])} · {h['actor_kind']} · {move}"
                                   f"{service.STATUS_LABEL.get(h['to_status'], h['to_status'])}"
                                   + (f" · {h['reason']}" if h.get("reason") else ""))

# =============================================================================
# 증명서 (재직·경력)
# =============================================================================
with tab_cert:
    with st.form("cert_form", clear_on_submit=True):
        st.markdown("**증명서 신청**")
        c1, c2 = st.columns(2)
        cert_type = c1.radio("종류", service.CERT_TYPES, horizontal=True)
        copies = c2.number_input("매수", min_value=1, max_value=5, value=1)
        receive = st.radio("수령 방법", certificates.RECEIVE_METHODS, horizontal=True,
                           help="PDF 내려받기: 담당자가 직인을 찍은 PDF 를 올리면 여기서 내려받습니다. "
                                "방문 수령(원본): 담당 부서에서 직인을 찍은 원본을 받습니다.")
        purpose = st.text_input("용도 (필수, 예: 금융기관 제출)", max_chars=100)
        submit_to = st.text_input("제출처 (선택)", max_chars=100)
        st.caption("증명서에는 주민등록번호를 적지 않습니다. 관할 담당자가 직인을 찍은 증명서(PDF)를 올리면 "
                   "여기서 내려받을 수 있습니다.")
        sent = st.form_submit_button("신청하기", type="primary")
    if sent:
        if not purpose.strip():
            st.error("용도를 입력하세요.")
        else:
            try:
                db.create_certificate(user.employee_id, cert_type, purpose, submit_to, copies, receive)
            except Exception as e:
                show_error(e)
            else:
                st.success("증명서를 신청했습니다.")
                st.rerun()

    try:
        certs = db.certificates_of(user.employee_id)
    except Exception as e:
        show_error(e)
        certs = []
    if not certs:
        st.info("증명서 신청 내역이 없습니다.")
    for c in certs:
        with st.container(border=True):
            st.markdown(f"**{c['cert_type']}** · {c['copies']}부 · {service.CERT_STATUS_LABEL.get(c['status'], c['status'])}"
                        + (f" · 발급번호 {certificates.issue_no_text(c['issue_no'])}" if c.get("issue_no") else "")
                        + f" · {c.get('receive_method') or certificates.RECEIVE_PDF}")
            st.caption(f"신청일 {_kst(c['created_at'])} · 용도 {c['purpose']}"
                       + (f" · 제출처 {c['submit_to']}" if c.get("submit_to") else "")
                       + (f"  \n처리 사유: {c['decision_reason']}" if c.get("decision_reason") else ""))
            if c["status"] == "발급" and c.get("receive_method") == certificates.RECEIVE_VISIT:
                done = bool(c.get("received_at"))
                (st.success if done else st.info)(certificates.receive_status(c)
                                                  + ("" if done else " — 담당 부서에서 직인을 찍은 원본을 받으세요."))
            if c["status"] == "발급" and c.get("file_voided_at"):
                st.warning("올라온 파일이 무효 처리되어 내려받을 수 없습니다. 관할 담당자가 재발급하면 다시 받을 수 있습니다.")
            elif c["status"] == "발급" and c.get("file_path"):
                if st.button("증명서 PDF 내려받기", key=f"dl_{c['id']}", type="primary"):
                    try:
                        url = db.certificate_signed_url(c["id"], c["file_path"])
                    except Exception as e:
                        show_error(e)
                    else:
                        db.mark_certificate_downloaded(c["id"])
                        st.link_button("PDF 열기 · 60초 안에 여세요", url)
                        st.caption("보안을 위해 이 주소는 60초 뒤 만료됩니다. 다시 받으려면 버튼을 다시 누르세요.")
            elif c["status"] == "발급" and c.get("receive_method") != certificates.RECEIVE_VISIT:
                st.info("예전 방식으로 발급되어 내려받을 PDF 가 없습니다. 관할 담당자에게 재발급을 요청하세요.")
            elif c["status"] == "신청":
                if st.button("신청 취소", key=f"cert_cancel_{c['id']}"):
                    try:
                        db.cancel_certificate(c["id"])
                    except Exception as e:
                        show_error(e)
                    else:
                        st.rerun()
