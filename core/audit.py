"""로그기록 (설계서 7.5).

1단계: 현재 브라우저 세션(st.session_state)에만 기록한다.
TODO(5단계): Supabase audit_log 테이블에 서버 함수로 추가만 하도록 이전 (수정·삭제 불가).
"""

from __future__ import annotations

from datetime import datetime


def _logs() -> list[dict]:
    import streamlit as st

    return st.session_state.setdefault("audit_logs", [])


def record(action: str, actor: str, target: str = "", detail: str = "") -> None:
    _logs().append(
        {
            "시각": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "행위자": actor,
            "행위": action,
            "대상": target,
            "내용": detail,
        }
    )


def entries() -> list[dict]:
    """최신순 기록."""
    return list(reversed(_logs()))


# 로그기록 '대상' 칸 한글 이름 (DB 테이블 이름 → 화면 이름). 표에 없는 이름은 그대로 둔다.
TARGET_LABELS = {
    "leave_requests": "휴가 신청", "request_history": "신청 처리 이력", "certificate_requests": "증명서 신청",
    "certificate_file_history": "증명서 파일 이력", "employees": "직원", "officials": "관리자 계정",
    "employee_grade_history": "직무급·단계 이력", "employee_evaluations": "평가 등급", "job_grades": "직무급 기준표",
    "role_grants": "권한", "organizations": "기관", "headcount_quotas": "정원", "union_time_off": "근로시간면제",
    "leave_entitlements": "연가 발생", "leave_transactions": "연가 거래", "leave_promotion": "연가 사용촉진",
    "leave_promotion_history": "사용촉진 이력", "leave_compensation_rules": "연가보상 기준",
    "leave_compensation": "연가보상", "leave_compensation_payments": "연가보상 지급", "work_rules": "근로조건 기준표",
    "request_types": "신청 유형", "notices": "공고", "notice_targets": "공고 대상", "communities": "커뮤니티",
    "community_posts": "게시글", "safety_trainings": "안전교육",
    "safety_training_completions": "안전교육 이수", "account": "계정",
}


def target_label(target_type: str | None, target_id: str | None) -> str:
    """예: ('leave_requests', '21') → '휴가 신청 #21'."""
    name = TARGET_LABELS.get(target_type or "", target_type or "")
    if target_id:
        return f"{name} #{target_id}" if name else f"#{target_id}"
    return name
