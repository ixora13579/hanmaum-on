"""감사 로그 (설계서 7.5).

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
