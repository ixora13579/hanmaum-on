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

from core.config import read_setting as _read_setting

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
