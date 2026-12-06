"""승인 대기 (관리자 전용, '인사복무' 권한, 설계서 5.2.7, 5.2.8)

관할 범위(RLS) 안 근로자의 처리 대기 신청:
[휴가·복무]
- 승인대기: 승인 / 반려(사유 필수)
- 취소요청: 취소 승인(사용량 복구) / 취소요청 반려(사유 필수, 승인 유지)
[증명서] 재직·경력증명서 (설계서 5.2.8, sql/08_certificate_files.sql)
- 초안 내려받기(HTML, "초안 · 직인 날인 전") → 인쇄·직인 → 스캔 PDF 올리기(발급 전에는 다시 올릴 수 있음)
  → 발급(PDF 가 있어야 됨, 발급번호 자동) / 반려(사유 필수)
- 발급된 증명서: PDF 확인(60초 주소), 재발급(새 PDF·새 발급번호, 이전 파일은 이력), 발급 후 90일 경과 표시
- 파일 검사: .pdf, 첫 바이트 %PDF, 5MB 이하. 원래 파일 이름은 저장하지 않는다. 파일 내용은 캐시하지 않는다.
처리자·처리일시·사유는 DB 가 자동 기록한다. 관리자가 근로자 신청을 대신 등록하는 기능은 없다.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

import streamlit as st

from core import certificates, db, service
from core.ui import guard, hero, need_supabase, show_error

user = guard("approvals")
hero("승인 대기", f"관할 근로자의 신청을 승인·반려하고 증명서를 발급합니다. · {user.scope_label}")
if need_supabase():
    st.stop()

try:
    rows = db.scope_requests(None, ("신청", "취소요청"))
    certs = db.scope_certificates(("신청",))
    issued = db.scope_certificates(("발급",))
    file_history = db.certificate_file_history([c["id"] for c in issued])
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

def _pdf_input(key: str, label: str):
    """PDF 고르기 + 검사. 통과하면 (bytes, None), 아니면 (None, 문제 목록)."""
    f = st.file_uploader(label, type=["pdf"], key=key, max_upload_size=5,
                         help="직인을 찍어 스캔한 PDF (5MB 이하). 원래 파일 이름은 저장하지 않습니다.")
    if f is None:
        return None, ["PDF 파일을 선택하세요."]
    data = f.getvalue()
    problems = certificates.pdf_problems(f.name, data)
    return (None, problems) if problems else (data, None)


def _upload(cert_id: int, data: bytes, reissue: bool) -> None:
    try:
        no = certificates.store_pdf(cert_id, data, reissue)
    except Exception as e:
        show_error(e)
    else:
        st.toast(f"재발급했습니다. 새 발급번호 {no}" if reissue else "파일을 올렸습니다. 확인한 뒤 [발급]을 누르세요.")
        st.rerun()


def _signed_link(cert_id: int, path: str, key: str) -> None:
    if st.button("PDF 확인 (60초 주소 만들기)", key=key):
        try:
            url = db.certificate_signed_url(cert_id, path)
        except Exception as e:
            show_error(e)
        else:
            st.link_button("PDF 열기 · 60초 안에 여세요", url)


with tab_cert:
    st.warning("실제 직인 스캔본을 시연 환경에 올리지 마세요. 시연에는 data/samples/ 의 가상 증명서 PDF 를 쓰세요.")
    st.caption("파일 끌어놓기 칸의 영어 안내(Drag and drop / Browse files)는 Streamlit 기본 문구입니다. "
               "PDF(.pdf), 5MB 이하만 올릴 수 있습니다.")
    st.markdown("#### 발급 대기")
    if not certs:
        st.info("발급 대기 중인 증명서 신청이 없습니다.")
    for c in certs:
        emp = c["employees"]
        with st.container(border=True):
            st.markdown(f"**{emp['name']}** ({emp['employee_no']}) · {emp['organizations']['name']} · {emp['job_type']}  \n"
                        f"**{c['cert_type']}** · {c['copies']}부 · 용도 {c['purpose']}"
                        + (f" · 제출처 {c['submit_to']}" if c.get("submit_to") else ""))
            st.caption(f"신청일 {c['created_at'][:10]} · 입사일 {emp['hire_date']} · 재직 상태 {emp['status']} · "
                       f"{certificates.file_caption(c)}")
            st.download_button(
                "① 초안 내려받기 (인쇄·직인용 HTML)", certificates.render(c, draft=True).encode("utf-8"),
                file_name=f"초안_{c['cert_type']}_{c['id']}.html", mime="text/html", key=f"draft_{c['id']}",
                on_click=db.write_audit, args=("증명서 초안 내려받기", "certificate_requests", str(c["id"]), {}))
            data, problems = _pdf_input(f"cert_file_{c['id']}",
                                        "② 직인 날인 스캔 PDF " + ("다시 올리기" if c.get("file_path") else "올리기"))
            if st.button("파일 올리기", key=f"cert_up_{c['id']}", disabled=data is None):
                _upload(c["id"], data, reissue=False)
            if problems and st.session_state.get(f"cert_file_{c['id']}") is not None:
                for p in problems:
                    st.error(p)
            if c.get("file_path"):
                _signed_link(c["id"], c["file_path"], f"cert_view_{c['id']}")
            reason = st.text_input("반려 사유 (반려 시 필수)", key=f"cert_reason_{c['id']}", max_chars=200,
                                   placeholder="반려할 때만 입력")
            b1, b2, _ = st.columns([1, 1, 3])
            if b1.button("③ 발급", key=f"cert_ok_{c['id']}", type="primary", disabled=not c.get("file_path"),
                         help=None if c.get("file_path") else "직인을 찍은 PDF 를 먼저 올리세요."):
                _do(db.decide_certificate, c["id"], "발급", None, "발급했습니다. 근로자가 PDF 를 내려받을 수 있습니다.")
            if b2.button("반려", key=f"cert_no_{c['id']}", disabled=not reason.strip()):
                _do(db.decide_certificate, c["id"], "반려", reason, "반려했습니다.")

    st.markdown("#### 발급된 증명서")
    st.caption(f"발급 후 {certificates.RETENTION_DAYS}일이 지난 파일은 '보관 기간 경과'로 표시합니다(자동 삭제하지 않음). "
               "발급 뒤 파일 교체는 재발급으로만 합니다: 새 발급번호가 붙고 이전 파일은 이력으로 남습니다.")
    if not issued:
        st.info("발급된 증명서가 없습니다.")
    by_req: dict[int, list] = defaultdict(list)
    for h in file_history:
        by_req[h["request_id"]].append(h)
    for c in issued:
        emp = c["employees"]
        old = certificates.retention_passed(c.get("issued_at"))
        title = (f"{c['issue_no']} · {c['cert_type']} · {emp['employee_no']} · 발급 {str(c.get('issued_at') or '')[:10]}"
                 + (" · 보관 기간 경과" if old else "") + ("" if c.get("file_path") else " · 파일 없음(예전 방식)"))
        with st.expander(title):
            if old:
                st.warning(f"발급 후 {certificates.RETENTION_DAYS}일이 지났습니다. 보관 기간 경과 파일입니다(표시만).")
            st.caption(certificates.file_caption(c))
            if c.get("file_path"):
                _signed_link(c["id"], c["file_path"], f"iss_view_{c['id']}")
            for h in by_req.get(c["id"], []):
                st.caption(f"이전 파일 · 발급번호 {h['issue_no']} · 교체 {str(h['replaced_at'])[:16].replace('T', ' ')}")
            data, _ = _pdf_input(f"reissue_file_{c['id']}", "재발급 PDF 올리기")
            if st.button("재발급", key=f"reissue_{c['id']}", disabled=data is None):
                _upload(c["id"], data, reissue=True)
