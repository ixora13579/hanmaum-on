"""정정 (시스템 관리자 전용, 설계서 5.5·5.2.8·7.5, sql/10_corrections.sql)

사람은 실수를 한다. 지우지는 않고, 시스템 관리자가 정정 표시를 남긴다(누가·언제·사유).
- 직무급·단계 이력: 사번으로 찾은 그 직원의 이력만 보이고, 가장 최근 이력부터 "정정 취소"한다.
  취소하면 직원 값은 그 이력 직전 상태로 돌아가고, 취소된 이력은 줄을 그어 계속 보인다.
- 증명서 파일: 발급번호로 찾은 그 1건만 보이고, 잘못 올라간 파일을 "무효" 처리한다(파일은 지우지 않음).
  직원은 무효 파일을 내려받을 수 없고, 담당자가 다시 올리거나 재발급한다.

시스템 관리자는 개인 상세를 보지 않는다: 이름은 보여 주지 않고, 찾을 때마다 DB 가 "정정 대상 조회"를
로그기록에 남긴다. 찾은 결과는 [찾기]를 누른 화면에서만 쓰고 캐시하지 않는다.
"""

import pandas as pd
import streamlit as st

from core import certificates, db
from core import employees as em
from core.ui import fmt_kst, guard, hero, need_supabase, show_error

user = guard("corrections")
hero("정정", "잘못 저장된 직무급·단계 이력과 증명서 파일을 바로잡습니다. 지우지 않고 정정 기록을 남깁니다.")
if need_supabase():
    st.stop()

st.info("정정할 1건만 사번 또는 발급번호로 찾습니다. 찾은 것도 로그기록에 남고, 이름은 보여 주지 않습니다. "
        "정정·무효 처리는 되돌릴 수 없으니 사유를 정확히 적으세요.")
tab_grade, tab_cert = st.tabs(["직무급·단계 이력", "증명서 파일"])

with tab_grade:
    with st.form("corr_grade_find"):
        emp_no = st.text_input("사번", max_chars=20, placeholder="예: demo-worker5")
        found = st.form_submit_button("찾기")
    if found:
        try:
            st.session_state["corr_grade"] = {"no": emp_no.strip(), "rows": db.correction_lookup_grade(emp_no)}
        except Exception as e:
            st.session_state.pop("corr_grade", None)
            show_error(e)
    state = st.session_state.get("corr_grade")
    if state:
        rows = state["rows"]
        st.markdown(f"**{state['no']}** 의 직무급·단계 이력 {len(rows)}건 (최근 처리 순)")
        if not rows:
            st.caption("시스템 도입 이후 변경 이력이 없습니다.")
        else:
            table = em.history_rows([{**r, "id": r["history_id"]} for r in rows], for_admin=False)
            st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
            target = next((r for r in rows if r["can_cancel"]), None)
            if target is None:
                st.caption("정정 취소할 수 있는 이력이 없습니다 (모두 취소됨).")
            else:
                st.caption("가장 최근 이력부터 차례로 정정 취소할 수 있습니다. 취소하면 직원의 직무급·단계·적용일이 "
                           "그 이력 직전 상태로 돌아갑니다(시스템 도입 전 이력은 바뀐 적용일이 비워집니다).")
                st.markdown(f"정정 취소 대상: **{target['effective_date']} · {target['change_type']}** "
                            f"({target['from_grade'] or '-'} {target['from_step'] or '-'}단계 → "
                            f"{target['to_grade'] or '-'} {target['to_step'] or '-'}단계)")
                reason = st.text_input("정정 사유 (필수)", max_chars=200, placeholder="정정 사유를 입력하고 Enter",
                                       key="corr_grade_reason")
                if st.button("정정 취소", type="primary", disabled=not reason.strip(), key="corr_grade_go"):
                    try:
                        db.cancel_grade_history(target["history_id"], reason)
                    except Exception as e:
                        show_error(e)
                    else:
                        st.session_state.pop("corr_grade", None)
                        st.success("정정 취소했습니다. 로그기록에 남습니다. 다시 찾으면 줄 그은 이력으로 보입니다.")

with tab_cert:
    with st.form("corr_cert_find"):
        issue_no = st.text_input("발급번호", max_chars=40, placeholder="예: B1-2026-0001")
        found = st.form_submit_button("찾기")
    if found:
        try:
            st.session_state["corr_cert"] = db.correction_lookup_certificate(issue_no)
        except Exception as e:
            st.session_state.pop("corr_cert", None)
            show_error(e)
    c = st.session_state.get("corr_cert")
    if c:
        voided = bool(c.get("file_voided_at"))
        st.markdown(f"**{certificates.issue_no_text(c['issue_no'])}** · {c['cert_type']} · 사번 {c['employee_no']} · "
                    f"상태 {c['status']} · 수령 방법 {c['receive_method']} · 발급기관 {c.get('issue_org_name') or '-'}")
        if not c.get("has_file"):
            st.caption("올라간 파일이 없습니다.")
        elif voided:
            st.warning(f"이미 무효 처리된 파일입니다 ({fmt_kst(c['file_voided_at'], with_time=False)}, {c.get('file_void_reason')}). "
                       "담당자가 재발급하면 새 파일이 유효해집니다.")
        else:
            st.caption(f"파일 올린 시각 {fmt_kst(c.get('file_uploaded_at'))}. "
                       "무효 처리하면 직원은 이 파일을 내려받을 수 없고, 담당자가 새 파일을 올려야 합니다.")
            reason = st.text_input("무효 사유 (필수)", max_chars=200, placeholder="무효 사유를 입력하고 Enter",
                                   key="corr_cert_reason")
            if st.button("파일 무효 처리", type="primary", disabled=not reason.strip(), key="corr_cert_go"):
                try:
                    db.void_certificate_file(c["request_id"], reason)
                except Exception as e:
                    show_error(e)
                else:
                    st.session_state.pop("corr_cert", None)
                    st.success("파일을 무효 처리했습니다. 로그기록에 남습니다. 관할 담당자에게 재발급을 요청하세요.")
