"""Supabase 연결.

설정 우선순위: .streamlit/secrets.toml → 환경변수(.env)
- SUPABASE_URL
- SUPABASE_KEY  (anon/publishable 공개 키만 사용. service_role 키는 앱에 넣지 않는다)

설정이 없으면 앱은 시연용 세션 로그인으로 동작한다 (core/auth.py).

주의 (설계서 7.3): 로그인한 클라이언트에는 그 사용자의 토큰이 들어 있다.
모든 사용자가 공유하는 캐시(lru_cache, st.cache_resource)에 두면 다른 사람 세션이 섞이므로
로그인 클라이언트는 사용자별 st.session_state 에만 보관한다.
"""

from __future__ import annotations

import logging

from core.config import read_setting as _read_setting

log = logging.getLogger("hanmaum.db")

_SESSION_KEY = "_sb_client"


def is_configured() -> bool:
    return bool(_read_setting("SUPABASE_URL") and _read_setting("SUPABASE_KEY"))


def new_client():
    """로그인 전 새 클라이언트. 설정이 없거나 만들 수 없으면 None. (공유하지 말 것)"""
    if not is_configured():
        return None
    try:
        from supabase import ClientOptions, create_client

        return create_client(
            _read_setting("SUPABASE_URL"),
            _read_setting("SUPABASE_KEY"),
            options=ClientOptions(auto_refresh_token=True, persist_session=True),
        )
    except Exception:
        return None


def _state():
    import streamlit as st

    return st.session_state


def session_client():
    """현재 사용자 세션에 로그인된 클라이언트. 없으면 None."""
    return _state().get(_SESSION_KEY)


def set_session_client(client) -> None:
    _state()[_SESSION_KEY] = client


def clear_session_client() -> None:
    client = _state().pop(_SESSION_KEY, None)
    if client is not None:
        try:
            client.auth.sign_out()
        except Exception:
            pass


def connection_status() -> str:
    if not is_configured():
        return "시연 모드 (Supabase 미연결)"
    return "Supabase 연결됨" if session_client() is not None else "Supabase 설정됨"


# =============================================================================
# 데이터 접근 (로그인한 사용자 권한으로만. 어떤 행이 보이는지는 RLS 가 정한다)
# 개인정보가 들어 있으므로 st.cache_* 로 캐시하지 않는다 (설계서 7.3).
# =============================================================================
class NotConnected(Exception):
    """Supabase 로그인 상태가 아님."""


class DataError(Exception):
    """화면에 보여 줄 수 있는 짧은 오류 이유만 담는다 (DB 내용·키·내부 경로 없음, 설계서 7.3)."""


def _client():
    client = session_client()
    if client is None:
        raise NotConnected("Supabase 로그인 상태에서만 사용할 수 있습니다")
    return client


def friendly_error(e: Exception) -> str:
    """DB 오류 → 화면용 문구. 우리 트리거가 낸 업무 규칙 메시지(P0001)만 그대로 보여 준다."""
    code = str(getattr(e, "code", "") or "")
    message = str(getattr(e, "message", "") or "")
    if code == "P0001" and message:
        return message
    if code == "42501":
        return "권한이 없습니다."
    if code == "23505":
        return "이미 같은 내용이 저장되어 있습니다."
    if code.startswith("23"):
        return f"입력값이 규칙에 맞지 않습니다. (오류 코드 {code})"
    if code.isalnum() and len(code) <= 10:
        suffix = f" (오류 코드 {code})"
    else:                                   # 코드가 없는 오류(연결 끊김 등)는 종류 이름만 (내용 없음)
        suffix = f" (오류 종류 {type(e).__name__})"
    return "처리하지 못했습니다. 잠시 후 다시 시도하세요." + suffix


def log_error(e: Exception, where: str = "") -> None:
    """실제 오류를 서버 로그에만 남긴다 (화면에는 내보내지 않음, 설계서 7.3).

    남기는 것: 위치, 오류 종류, 코드, 메시지·힌트 앞부분. 남기지 않는 것: details(행 값이 들어갈 수 있음),
    업무 규칙 메시지(P0001, 날짜 등 개인 정보가 들어갈 수 있음), 키·토큰.
    """
    code = str(getattr(e, "code", "") or "")
    message = "" if code == "P0001" else str(getattr(e, "message", "") or e)[:200]
    hint = str(getattr(e, "hint", "") or "")[:200]
    log.warning("DB 오류 where=%s type=%s code=%s message=%s hint=%s", where, type(e).__name__, code or "-",
                message or "-", hint or "-")


def _run(query):
    try:
        return query.execute().data
    except Exception as e:
        path = getattr(getattr(query, "request", None), "path", "")
        log_error(e, str(path).rsplit("/", 1)[-1])          # 테이블·함수 이름만 (주소·조건 값 없음)
        raise DataError(friendly_error(e)) from e


def write_audit(action: str, target_type: str | None = None, target_id: str | None = None,
                detail: dict | None = None) -> None:
    """앱이 직접 남기는 로그기록 (CSV 내려받기 등). 실패해도 화면 흐름은 막지 않는다."""
    client = session_client()
    if client is None:
        return
    try:
        client.rpc("write_audit_log", {"p_action": action, "p_target_type": target_type,
                                       "p_target_id": target_id, "p_detail": detail or {}}).execute()
    except Exception:
        pass


# --- 공휴일 (공개 데이터) ---------------------------------------------------
def holidays(year: int) -> list[str]:
    rows = _run(_client().table("holidays").select("date")
                .gte("date", f"{year}-01-01").lte("date", f"{year + 1}-12-31"))
    return [r["date"] for r in rows or []]


# --- 휴가·복무 신청 (설계서 5.2.7) ----------------------------------------------
#   근로자: 본인 신청·취소·취소요청. 관리자: 관할 '인사복무' 범위의 승인·반려·취소 처리.
#   상태 전이·사유 필수·자격·한도·잔여 검사는 DB 트리거가, 범위는 RLS 가 판단한다.
_REQ_COLS = ("id, employee_id, request_type, timing, start_date, end_date, start_time, end_time, time_kind, half_day, "
             "days, hours, memo, place, purpose, late_reason, status, decision_reason, cancel_reason, "
             "cancel_requested_at, decided_at, created_at")
_REQ_WITH_EMP = _REQ_COLS + ", employees!inner(employee_no, name, job_type, organizations!inner(name, path))"


def request_types() -> list[dict]:
    return _run(_client().table("request_types")
                .select("code, category, unit, allow_full_day, allow_half_day, allow_hours, time_kinds, "
                        "deducts_annual, paid, evidence, evidence_hint, needs_place, eligibility, yearly_limit, "
                        "sort_order, description")
                .eq("is_active", True).order("sort_order")) or []


def my_leave_balance(year: int) -> dict | None:
    """{'year', 'remaining', 'pending'} 또는 None(재직 근로자가 아님 — 관리자 계정 포함)."""
    return _run(_client().rpc("my_leave_balance", {"p_year": year}))


def my_employee(employee_id: int) -> dict | None:
    rows = _run(_client().table("employees")
                .select("employee_no, name, job_type, hire_date, status, grade, step, grade_since, step_since, "
                        "organizations!inner(name, path)")
                .eq("id", employee_id)) or []
    return rows[0] if rows else None


def my_entitlements(employee_id: int) -> list[dict]:
    return _run(_client().table("leave_entitlements")
                .select("leave_year, leave_type, granted_days, grant_date, effective_from, effective_to")
                .eq("employee_id", employee_id).order("leave_year", desc=True)) or []


def requests_of(employee_id: int, year: int | None = None) -> list[dict]:
    q = _client().table("leave_requests").select(_REQ_COLS).eq("employee_id", employee_id) \
        .order("start_date", desc=True)
    if year is not None:
        q = q.gte("start_date", f"{year}-01-01").lte("start_date", f"{year}-12-31")
    return _run(q) or []


def leave_transactions_of(employee_id: int, year: int) -> list[dict]:
    return _run(_client().table("leave_transactions")
                .select("id, transaction_type, days, transaction_date, source_id, reason_code")
                .eq("employee_id", employee_id).eq("leave_year", year)
                .order("transaction_date").order("id")) or []


def union_time_off_of(employee_id: int) -> list[dict]:
    return _run(_client().table("union_time_off").select("valid_from, valid_to, yearly_hours")
                .eq("employee_id", employee_id).order("valid_from", desc=True)) or []


def training_completions_of(employee_id: int) -> list[dict]:
    return _run(_client().table("safety_training_completions")
                .select("completed_at, confirmed_by, safety_trainings!inner(title, start_date, due_date)")
                .eq("employee_id", employee_id).order("completed_at", desc=True)) or []


# --- 안전교육 (설계서 9장, 02_rls.sql 13번). 대상·권한은 RLS 가 거른다 --------------------------
def trainings() -> list[dict]:
    """보이는 안전교육: 직원은 전체 대상 또는 내 기관이 대상 기관 하위인 교육, '안전' 관리자는 관리 범위, 시스템 관리자는 전체."""
    return _run(_client().table("safety_trainings")
                .select("id, org_id, title, description, link_url, start_date, due_date, created_at")
                .order("due_date", desc=True)) or []


def my_training_completions(employee_id: int) -> list[dict]:
    return _run(_client().table("safety_training_completions")
                .select("training_id, completed_at, confirmed_by").eq("employee_id", employee_id)) or []


def complete_training(training_id: int, employee_id: int) -> None:
    """본인 이수 등록 (confirmed_by 비움, RLS). 로그기록은 행위와 교육 번호만."""
    _run(_client().table("safety_training_completions")
         .insert({"training_id": training_id, "employee_id": employee_id}))
    write_audit("안전교육 이수", "safety_trainings", str(training_id), {})


def create_training(org_id: int | None, title: str, description: str, link_url: str | None,
                    start_date: str, due_date: str) -> None:
    """교육 등록 (대상 기관 '안전' 관리자, 전체 대상은 시스템 관리자. RLS). 로그기록은 DB 트리거가 남긴다."""
    data = _run(_client().table("safety_trainings").insert({
        "org_id": org_id, "title": title.strip(), "description": (description or "").strip(),
        "link_url": (link_url or "").strip() or None, "start_date": start_date, "due_date": due_date}))
    if not data:
        raise DataError("교육을 등록하지 못했습니다. 대상 기관에 대한 '안전' 권한을 확인하세요.")


def training_completions(training_ids: list[int]) -> list[dict]:
    """교육별 이수 기록 (관리 범위 '안전' 관리자·시스템 관리자, RLS).
    직원 정보는 employees RLS 를 따로 따르므로 inner 조인하지 않는다(볼 수 없으면 비어 옴)."""
    if not training_ids:
        return []
    return _run(_client().table("safety_training_completions")
                .select("training_id, employee_id, completed_at, confirmed_by, "
                        "employees(employee_no, name, organizations(name, path))")
                .in_("training_id", training_ids).order("completed_at")) or []


def confirm_training(training_id: int, employee_id: int, confirmer: str) -> None:
    """이수 확인 (confirmed_by = 내 계정). 아직 확인되지 않은 건만."""
    data = _run(_client().table("safety_training_completions").update({"confirmed_by": confirmer})
                .eq("training_id", training_id).eq("employee_id", employee_id).is_("confirmed_by", "null"))
    if not data:
        raise DataError("확인할 수 없는 이수 기록입니다. 이미 확인됐거나 권한이 없습니다.")
    write_audit("안전교육 이수 확인", "safety_trainings", str(training_id), {"employee_id": employee_id})


def create_request(row: dict) -> dict:
    """신청 저장. 상태('신청')·사전/사후 구분은 DB 트리거가 정한다."""
    data = _run(_client().table("leave_requests").insert({**row, "status": "신청"}))
    return (data or [{}])[0]


def _set_status(request_id: int, values: dict) -> None:
    data = _run(_client().table("leave_requests").update(values).eq("id", request_id))
    if not data:
        raise DataError("처리할 수 없는 신청입니다. 상태가 바뀌었거나 권한이 없습니다.")


def cancel_request(request_id: int, reason: str | None = None) -> None:
    """근로자 본인: 승인 전 취소."""
    _set_status(request_id, {"status": "취소", "cancel_reason": (reason or "").strip() or None})


def request_cancellation(request_id: int, reason: str) -> None:
    """근로자 본인: 승인 후 취소 요청 (사유 필수, 관리자가 처리할 때까지 차감 유지)."""
    _set_status(request_id, {"status": "취소요청", "cancel_reason": (reason or "").strip() or None})


def decide_request(request_id: int, status: str, reason: str | None = None) -> None:
    """관리자: 승인·반려·취소요청 처리·승인 후 취소. 반려·취소요청 반려·직접 승인취소는 사유 필수(DB 검사)."""
    _set_status(request_id, {"status": status, "decision_reason": (reason or "").strip() or None})


def request_history(request_ids: list[int]) -> list[dict]:
    if not request_ids:
        return []
    return _run(_client().table("request_history")
                .select("request_id, from_status, to_status, actor_kind, reason, at")
                .in_("request_id", [int(i) for i in request_ids]).order("at").order("id")) or []


def scope_requests(year: int | None = None, statuses: tuple[str, ...] | None = None) -> list[dict]:
    """관할 근로자 신청 (RLS 가 '인사복무' 범위 안만 돌려준다. 시스템 관리자는 0건)."""
    q = _client().table("leave_requests").select(_REQ_WITH_EMP).order("start_date")
    if year is not None:
        q = q.gte("start_date", f"{year}-01-01").lte("start_date", f"{year}-12-31")
    if statuses:
        q = q.in_("status", list(statuses))
    return _run(q) or []


def pending_counts() -> dict[str, int]:
    """관할 범위의 처리 대기 건수 {'신청': n, '취소요청': m, '증명서': k}."""
    out = {}
    for key, table, status in (("신청", "leave_requests", "신청"), ("취소요청", "leave_requests", "취소요청"),
                               ("증명서", "certificate_requests", "신청")):
        try:
            res = (_client().table(table).select("id", count="exact", head=True)
                   .eq("status", status).execute())
        except Exception as e:
            raise DataError(friendly_error(e)) from e
        out[key] = int(res.count or 0)
    return out


# --- 증명서 발급 신청 (재직·경력증명서, 설계서 5.2.8) ------------------------------
_CERT_COLS = ("id, employee_id, cert_type, purpose, submit_to, copies, status, decision_reason, issue_no, "
              "issued_at, created_at, file_path, file_uploaded_at, file_sha256, receive_method, signer_name, "
              "issue_org_id, received_at, first_downloaded_at, file_voided_at, file_void_reason")
_CERT_WITH_EMP = _CERT_COLS + (", employees!inner(employee_no, name, job_type, hire_date, retire_date, status, "
                               "organizations!inner(name, path))")


def certificates_of(employee_id: int) -> list[dict]:
    return _run(_client().table("certificate_requests").select(_CERT_WITH_EMP)
                .eq("employee_id", employee_id).order("created_at", desc=True)) or []


def create_certificate(employee_id: int, cert_type: str, purpose: str, submit_to: str | None, copies: int,
                       receive_method: str = "PDF 내려받기") -> None:
    _run(_client().table("certificate_requests").insert({
        "employee_id": employee_id, "cert_type": cert_type, "purpose": purpose.strip(),
        "submit_to": (submit_to or "").strip() or None, "copies": int(copies), "status": "신청",
        "receive_method": receive_method}))


def _set_cert(cert_id: int, values: dict) -> None:
    data = _run(_client().table("certificate_requests").update(values).eq("id", cert_id))
    if not data:
        raise DataError("처리할 수 없는 신청입니다. 상태가 바뀌었거나 권한이 없습니다.")


def cancel_certificate(cert_id: int) -> None:
    _set_cert(cert_id, {"status": "취소"})


def decide_certificate(cert_id: int, status: str, reason: str | None = None) -> None:
    """관리자: 발급(발급번호 자동) 또는 반려(사유 필수, DB 검사)."""
    _set_cert(cert_id, {"status": status, "decision_reason": (reason or "").strip() or None})


def scope_certificates(statuses: tuple[str, ...] | None = None) -> list[dict]:
    q = _client().table("certificate_requests").select(_CERT_WITH_EMP).order("created_at")
    if statuses:
        q = q.in_("status", list(statuses))
    return _run(q) or []


# --- 증명서 직인 스캔 PDF (설계서 5.2.8, sql/08_certificate_files.sql) ---------------------------
# 비공개 버킷 'certificates'. 올리기·내려받기 권한은 storage.objects 정책(관할 '인사복무' 관리자 / 신청 직원 본인)이
# 정한다. 파일 내용은 캐시하지 않고, 내려받기는 60초 signed URL 로만 한다 (공개 URL 은 쓰지 않는다).
CERT_BUCKET = "certificates"
SIGNED_URL_SECONDS = 60


def upload_certificate_pdf(path: str, data: bytes) -> None:
    """Storage 에 PDF 를 올린다 (덮어쓰기 없음). 실패하면 이유만 담은 DataError."""
    try:
        _client().storage.from_(CERT_BUCKET).upload(
            path, data, {"content-type": "application/pdf", "upsert": "false"})
    except NotConnected:
        raise
    except Exception as e:
        log_error(e, "storage.upload")
        raise DataError("파일을 올리지 못했습니다. 권한(관할 담당자)과 파일(PDF, 5MB 이하)을 확인하세요.") from e


def attach_certificate_file(cert_id: int, path: str, sha256: str) -> None:
    """올린 파일을 신청에 연결 (발급 전, 다시 올리면 바뀜). 로그기록은 DB 함수가 남긴다."""
    _run(_client().rpc("attach_certificate_file", {"p_request_id": cert_id, "p_path": path, "p_sha256": sha256}))


def reissue_certificate(cert_id: int, path: str, sha256: str) -> str:
    """재발급: 이전 파일은 이력으로, 새 파일·새 발급번호. 새 발급번호를 돌려준다."""
    return _run(_client().rpc("reissue_certificate", {"p_request_id": cert_id, "p_path": path, "p_sha256": sha256}))


def certificate_signed_url(cert_id: int, path: str) -> str:
    """60초 동안만 쓸 수 있는 내려받기 주소. 만들 때 로그기록(신청 번호와 행위만)을 남긴다."""
    try:
        res = _client().storage.from_(CERT_BUCKET).create_signed_url(path, SIGNED_URL_SECONDS)
    except NotConnected:
        raise
    except Exception as e:
        log_error(e, "storage.sign")
        raise DataError("내려받을 수 없습니다. 권한이 없거나 파일이 없습니다.") from e
    url = (res or {}).get("signedURL") or (res or {}).get("signedUrl")
    if not url:
        raise DataError("내려받을 수 없습니다. 권한이 없거나 파일이 없습니다.")
    write_audit("증명서 내려받기", "certificate_requests", str(cert_id), {})
    return url


def mark_certificate_received(cert_id: int) -> None:
    """방문 수령 완료 (담당자, 한 번만). 로그기록은 DB 함수가 남긴다."""
    _run(_client().rpc("mark_certificate_received", {"p_request_id": cert_id}))


def mark_certificate_downloaded(cert_id: int) -> None:
    """본인 첫 PDF 내려받기 기록 (홈 알림용). 실패해도 내려받기는 막지 않는다."""
    try:
        _client().rpc("mark_certificate_downloaded", {"p_request_id": cert_id}).execute()
    except Exception as e:
        log_error(e, "mark_certificate_downloaded")


def certificate_file_history(cert_ids: list[int]) -> list[dict]:
    """재발급으로 바뀐 이전 파일 이력 (신청을 볼 수 있는 사람만, RLS)."""
    if not cert_ids:
        return []
    return _run(_client().table("certificate_file_history")
                .select("id, request_id, issue_no, file_path, file_uploaded_at, issued_at, replaced_at")
                .in_("request_id", cert_ids).order("replaced_at", desc=True)) or []


def scope_union_time_off() -> list[dict]:
    return _run(_client().table("union_time_off").select("employee_id, valid_from, valid_to, yearly_hours")) or []


def request_stats(year: int) -> list[dict]:
    """기관·유형·상태별 집계 (이름 없음). 시스템 관리자는 전체, '인사복무' 관리자는 관할 기관."""
    return _run(_client().rpc("request_stats", {"p_year": year})) or []


def leave_usage_stats(year: int) -> list[dict]:
    """기관별 연차 발생·사용·잔여 집계 (이름 없음)."""
    return _run(_client().rpc("leave_usage_stats", {"p_year": year})) or []


# --- 인력현황 ---------------------------------------------------------------
def scope_employees() -> list[dict]:
    return _run(_client().table("employees")
                .select("id, employee_no, name, job_type, status, hire_date, retire_date, org_id, "
                        "grade, step, grade_since, step_since, organizations!inner(name, path, level)")
                .order("employee_no")) or []


# --- 직원관리 (설계서 4.3·4.4). 범위는 RLS has_scope(인사복무) 또는 시스템 관리자 -------------
def employee_detail(employee_id: int) -> dict | None:
    """상세 (권한자만. 로그인 계정 연결 여부만 보이고 계정 id 는 화면에 내보내지 않는다)."""
    rows = _run(_client().table("employees")
                .select("id, employee_no, name, job_type, hire_date, status, retire_date, org_id, user_id, "
                        "grade, step, grade_since, step_since, organizations!inner(name, path)")
                .eq("id", employee_id)) or []
    if not rows:
        return None
    row = dict(rows[0])
    row["has_account"] = row.pop("user_id", None) is not None
    return row


def update_employee(employee_id: int, values: dict) -> None:
    """이름·직종 수정, 퇴직 처리 (status·retire_date). 변경은 DB 트리거가 로그기록에 남긴다."""
    data = _run(_client().table("employees").update(values).eq("id", employee_id))
    if not data:
        raise DataError("처리할 수 없는 직원입니다. 관리 범위 밖이거나 정보가 바뀌었습니다.")


# --- 직무급·단계 (설계서 5.5, sql/06_grades.sql) ------------------------------------------
def job_grades() -> list[dict]:
    """직무급 기준표 (사원·대리·팀장·부장, 정렬 순서, 최대 단계)."""
    return _run(_client().table("job_grades")
                .select("name, sort_order, max_step, step_interval_years, hold_review_years")
                .eq("is_active", True).order("sort_order")) or []


def grade_history(employee_id: int) -> list[dict]:
    """직무급·단계 변경 이력 (적용일 최신순). 본인 또는 관리 범위 관리자만 (RLS)."""
    return _run(_client().table("employee_grade_history")
                .select("id, change_type, from_grade, to_grade, from_step, to_step, effective_date, reason_code, "
                        "processed_by, processed_at, cancelled_at, cancel_reason")
                .eq("employee_id", employee_id)
                .order("effective_date", desc=True).order("id", desc=True)) or []


def scope_holds() -> dict[int, list[str]]:
    """관리 범위 직원의 승급보류 적용일 {직원 id: [적용일, …]} (보류 후 재검토 판단용)."""
    rows = _run(_client().table("employee_grade_history").select("employee_id, effective_date")
                .eq("change_type", "승급보류").is_("cancelled_at", "null")) or []
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["employee_id"], []).append(r["effective_date"])
    return out


def evaluations_of(employee_id: int) -> list[dict]:
    """평가 등급 (민감). 본인 또는 관리 범위의 '인사복무' 관리자만 (RLS, 시스템 관리자 예외 없음)."""
    return _run(_client().table("employee_evaluations")
                .select("id, eval_year, rating, entered_by, entered_at")
                .eq("employee_id", employee_id).order("eval_year", desc=True)) or []


def save_evaluation(employee_id: int, eval_year: int, rating: str, evaluation_id: int | None = None) -> None:
    """평가 등급 입력(없으면)·수정(있으면). 로그기록은 DB 트리거가 등급 값 없이 남긴다."""
    if evaluation_id is None:
        data = _run(_client().table("employee_evaluations")
                    .insert({"employee_id": employee_id, "eval_year": eval_year, "rating": rating}))
    else:
        data = _run(_client().table("employee_evaluations").update({"rating": rating})
                    .eq("id", evaluation_id).eq("employee_id", employee_id))
    if not data:
        raise DataError("처리할 수 없습니다. 관리 범위 밖이거나 권한이 없습니다.")


def change_employee_grade(employee_id: int, change_type: str, to_grade: str | None, to_step: int | None,
                          effective_date: str, reason_code: str, grade_since: str | None = None) -> int:
    """직무급·단계 변경 (직원 행 수정 + 이력 1건 + 로그기록을 DB 함수 하나에서 함께 처리)."""
    return _run(_client().rpc("change_employee_grade", {
        "p_employee_id": employee_id, "p_change_type": change_type, "p_to_grade": to_grade,
        "p_to_step": to_step, "p_effective_date": effective_date, "p_reason_code": reason_code,
        "p_grade_since": grade_since}))


# --- 권한관리 (설계서 4.2·4.3). RLS: 조회는 본인 권한 또는 시스템 관리자, 부여·수정은 시스템 관리자(본인 제외) --
def officials_list() -> list[dict]:
    """관리자(공무원) 계정. 시스템 관리자는 전체, 그 밖에는 본인 행만 (RLS). 근로자 계정은 이 표에 없다."""
    return _run(_client().table("officials")
                .select("user_id, official_no, name, status, organizations!inner(name, path)")
                .order("official_no")) or []


def role_grants_list() -> list[dict]:
    """관리자 권한. 시스템 관리자는 전체, 그 밖에는 본인 권한만 (RLS)."""
    return _run(_client().table("role_grants")
                .select("id, user_id, area, scope_path, scope_mode, granted_at, expires_at, memo")
                .order("granted_at", desc=True)) or []


def grant_role(user_id: str, area: str, scope_path: str, scope_mode: str, expires_at: str | None,
               memo: str | None) -> None:
    """권한 부여. 부여자·부여일은 DB 트리거가 정하고, 로그기록도 트리거가 남긴다."""
    data = _run(_client().table("role_grants").insert({
        "user_id": user_id, "area": area, "scope_path": scope_path, "scope_mode": scope_mode,
        "expires_at": expires_at, "memo": memo or None}))
    if not data:
        raise DataError("권한을 부여하지 못했습니다. 권한이 없거나 이미 있는 권한입니다.")


def update_role_grant(grant_id: int, values: dict) -> None:
    """만료일·메모 변경 (회수 = 만료일을 지금으로, 연장, 회수된 권한 다시 부여)."""
    data = _run(_client().table("role_grants").update(values).eq("id", grant_id))
    if not data:
        raise DataError("처리할 수 없는 권한입니다. 본인 권한이거나 권한이 없습니다.")


# --- 정정 (시스템 관리자, sql/10_corrections.sql). 사번·발급번호로 찾은 그 1건만, 찾은 것도 로그기록 -------
def correction_lookup_grade(employee_no: str) -> list[dict]:
    """사번으로 그 직원의 직무급·단계 이력만 (이름 없음). 조회는 DB 가 로그기록에 남긴다."""
    return _run(_client().rpc("correction_lookup_grade", {"p_employee_no": employee_no.strip()})) or []


def cancel_grade_history(history_id: int, reason: str) -> None:
    """직무급·단계 이력 정정 취소 (가장 최근 이력부터, 사유 필수). 직원 값은 직전 상태로 되돌아간다."""
    _run(_client().rpc("cancel_grade_history", {"p_history_id": history_id, "p_reason": reason.strip()}))


def correction_lookup_certificate(issue_no: str) -> dict | None:
    """발급번호로 그 증명서 1건만 (이름·파일 경로 없음). 조회는 DB 가 로그기록에 남긴다."""
    rows = _run(_client().rpc("correction_lookup_certificate", {"p_issue_no": issue_no.strip()})) or []
    return rows[0] if rows else None


def void_certificate_file(cert_id: int, reason: str) -> None:
    """증명서 파일 무효 처리 (파일은 지우지 않음, 사유 필수)."""
    _run(_client().rpc("void_certificate_file", {"p_request_id": cert_id, "p_reason": reason.strip()}))


def scope_quotas(year: int) -> list[dict]:
    return _run(_client().table("headcount_quotas")
                .select("org_id, job_type, year, quota, organizations!inner(name, path)")
                .eq("year", year)) or []


def scope_leave_transactions(year: int) -> list[dict]:
    return _run(_client().table("leave_transactions")
                .select("employee_id, transaction_type, days").eq("leave_year", year)) or []


# --- 기관 (로그인 사용자 누구나 조회 가능한 공개 정보) ---------------------------
def organizations() -> list[dict]:
    return _run(_client().table("organizations")
                .select("id, name, path, level, has_safety_committee, code, signer_name").eq("is_active", True)
                .order("path")) or []


def org_weather_points() -> list[dict]:
    """기관별 기상 격자·대기 측정소 (안전보건 화면용 공개 기관 정보, 개인 위치 아님)."""
    return _run(_client().table("organizations")
                .select("id, name, path, weather_nx, weather_ny, air_station").eq("is_active", True)
                .order("path")) or []


# --- 공개 커뮤니티 (설계서 5.3, 6.2). 어떤 커뮤니티·글이 보이는지는 RLS 가 정한다 -----------
#   회원 명단·회원 수는 조회하지 않는다 (직원 화면 비노출, 설계서 7.4). 내 가입 상태만 본다.
_POST_COLS = "id, community_id, author_id, title, body, link_url, pinned, hidden, report_count, created_at, updated_at"


def communities() -> list[dict]:
    """볼 수 있는 커뮤니티 (RLS): 공개는 공개 범위 안, 비공개는 공개 범위 안 직원에게 목록만(글은 승인 회원만)."""
    return _run(_client().table("communities")
                .select("id, name, description, is_private, scope_org_id, owner_id, created_at")
                .order("name")) or []


def create_community(name: str, description: str | None, scope_org_id: int | None, is_private: bool = False) -> dict:
    """개설 (직원만, 개설자 = 운영자. 운영자 회원 등록은 DB 트리거)."""
    data = _run(_client().table("communities").insert({
        "name": name.strip(), "description": (description or "").strip() or None,
        "is_private": bool(is_private), "scope_org_id": scope_org_id}))
    return (data or [{}])[0]


def update_community(community_id: int, values: dict) -> None:
    """운영자: 이름·설명·공개 여부 수정 (RLS: 운영자만)."""
    data = _run(_client().table("communities").update(values).eq("id", community_id))
    if not data:
        raise DataError("수정할 수 없습니다. 운영자만 수정할 수 있습니다.")


def delete_community(community_id: int) -> None:
    """운영자 또는 시스템 관리자: 커뮤니티 삭제 (글·회원도 함께 삭제). 로그기록은 DB 트리거."""
    data = _run(_client().table("communities").delete().eq("id", community_id))
    if not data:
        raise DataError("삭제할 수 없습니다. 운영자만 삭제할 수 있습니다.")


def community_member_list(community_id: int) -> list[dict]:
    """운영자: 회원·가입 신청 목록 (이름은 DB 에서 가려서 옴, 소속 기관 이름 포함 — 12)."""
    return _run(_client().rpc("community_member_list", {"p_community_id": community_id})) or []


def approve_member(community_id: int, user_id: str) -> None:
    """운영자: 가입 승인 (로그기록은 DB 트리거, 회원이 누구인지는 남기지 않음)."""
    data = _run(_client().table("community_members").update({"status": "승인"})
                .eq("community_id", community_id).eq("user_id", user_id).eq("status", "신청"))
    if not data:
        raise DataError("승인할 수 없는 신청입니다.")


def remove_member(community_id: int, user_id: str) -> None:
    """운영자: 가입 거절(신청 행 삭제) 또는 회원 내보내기."""
    _run(_client().table("community_members").delete().eq("community_id", community_id).eq("user_id", user_id))


def my_memberships(user_id: str) -> dict[int, dict]:
    rows = _run(_client().table("community_members").select("community_id, role, status")
                .eq("user_id", user_id)) or []
    return {r["community_id"]: r for r in rows}


def join_community(community_id: int, user_id: str, private: bool = False) -> None:
    """가입: 공개(공개 범위 안)는 바로 승인, 비공개는 '신청'(운영자 승인 대기). 허용 여부는 RLS."""
    _run(_client().table("community_members").insert(
        {"community_id": community_id, "user_id": user_id, "role": "회원", "status": "신청" if private else "승인"}))


def leave_community(community_id: int, user_id: str) -> None:
    _run(_client().table("community_members").delete()
         .eq("community_id", community_id).eq("user_id", user_id))


def community_posts(community_id: int) -> list[dict]:
    return _run(_client().table("community_posts").select(_POST_COLS)
                .eq("community_id", community_id).order("created_at", desc=True).limit(200)) or []


def create_post(community_id: int, title: str, body: str, link_url: str | None) -> None:
    _run(_client().table("community_posts").insert({
        "community_id": community_id, "title": title.strip(), "body": body or "",
        "link_url": (link_url or "").strip() or None}))


def update_post(post_id: int, values: dict) -> None:
    """작성자: 제목·본문·링크 / 운영자: 상단 고정·숨김 / 시스템 관리자: 숨김 (DB 트리거가 검사)."""
    data = _run(_client().table("community_posts").update(values).eq("id", post_id))
    if not data:
        raise DataError("처리할 수 없는 글입니다. 권한이 없거나 글이 바뀌었습니다.")


def report_post(post_id: int, user_id: str) -> None:
    """신고 (1인 1회. 신고 수는 DB 트리거가 올린다)."""
    _run(_client().table("community_post_reports").insert({"post_id": post_id, "user_id": user_id}))


def my_reported_post_ids(user_id: str) -> set[int]:
    rows = _run(_client().table("community_post_reports").select("post_id").eq("user_id", user_id)) or []
    return {r["post_id"] for r in rows}


def reported_posts() -> list[dict]:
    """신고된 공개 커뮤니티 글 (시스템 관리자 화면. 다른 사용자는 RLS 범위 안만)."""
    return _run(_client().table("community_posts")
                .select(_POST_COLS + ", communities!inner(name, is_private)")
                .gt("report_count", 0).eq("communities.is_private", False)
                .order("report_count", desc=True).limit(200)) or []


# --- 공고 (설계서 5.3). 어떤 공고가 보이는지는 RLS 가 정한다 ------------------------
def notices() -> list[dict]:
    return _run(_client().table("notices")
                .select("id, type, title, body, link_url, is_global, pinned, start_at, end_at, "
                        "display_name, result_text, author_id, notice_targets(org_id)")
                .order("pinned", desc=True).order("start_at", desc=True)) or []


def create_notice(type_: str, title: str, body: str, link_url: str | None, start_at: str | None,
                  end_at: str | None, display_name: str, org_ids: list[int]) -> int:
    """공고 + 대상 기관을 한 번에 저장 (sql/03_functions.sql create_notice, 호출자 권한·RLS 적용)."""
    return _run(_client().rpc("create_notice", {
        "p_type": type_, "p_title": title, "p_body": body, "p_link_url": link_url or None,
        "p_start_at": start_at, "p_end_at": end_at, "p_display_name": display_name,
        "p_org_ids": [int(i) for i in org_ids],
    }))


def update_notice(notice_id: int, values: dict) -> None:
    """작성자 본인 수정 (결과 이어쓰기·마감일·링크). 링크 변경은 트리거가 로그기록에 남긴다."""
    data = _run(_client().table("notices").update(values).eq("id", notice_id))
    if not data:
        raise DataError("수정할 수 없는 공고입니다. 작성자만 수정할 수 있습니다.")


def my_read_notice_ids(user_id: str) -> set[int]:
    rows = _run(_client().table("notice_reads").select("notice_id").eq("user_id", user_id)) or []
    return {r["notice_id"] for r in rows}


def mark_notice_read(notice_id: int, user_id: str) -> None:
    _run(_client().table("notice_reads").upsert({"notice_id": notice_id, "user_id": user_id},
                                                on_conflict="notice_id,user_id", ignore_duplicates=True))


def notice_read_counts(notice_ids: list[int]) -> dict[int, int]:
    """확인 인원 (관리자용). RLS 상 '소통' 범위 관리자·시스템 관리자만 다른 사람 기록이 보인다."""
    if not notice_ids:
        return {}
    rows = _run(_client().table("notice_reads").select("notice_id").in_("notice_id", notice_ids)) or []
    counts: dict[int, int] = {}
    for r in rows:
        counts[r["notice_id"]] = counts.get(r["notice_id"], 0) + 1
    return counts


def current_user_id() -> str | None:
    client = session_client()
    if client is None:
        return None
    try:
        session = client.auth.get_session()
        return session.user.id if session and session.user else None
    except Exception:
        return None


# --- 로그기록 (시스템 관리자만 조회 가능, RLS) -----------------------------------
def audit_logs(since: str, until: str, action_like: str | None = None, limit: int = 500) -> list[dict]:
    q = (_client().table("audit_log").select("id, at, actor_id, action, target_type, target_id, detail")
         .gte("at", since).lt("at", until).order("at", desc=True).limit(limit))
    if action_like:
        q = q.ilike("action", f"%{action_like}%")
    return _run(q) or []


def employee_no_by_user() -> dict[str, str]:
    """user_id → 사번·관리자 계정번호 (로그기록 행위자 표시용, 볼 수 있는 계정만)."""
    rows = _run(_client().table("employees").select("user_id, employee_no").not_.is_("user_id", "null")) or []
    out = {r["user_id"]: r["employee_no"] for r in rows}
    officials = _run(_client().table("officials").select("user_id, official_no")
                     .not_.is_("user_id", "null")) or []
    out.update({r["user_id"]: f"{r['official_no']} (관리자)" for r in officials})
    return out
