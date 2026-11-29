"""Supabase 연결 뼈대.

설정 우선순위: .streamlit/secrets.toml → 환경변수(.env)
- SUPABASE_URL
- SUPABASE_KEY  (anon 공개 키만 사용. service_role 키는 앱에 넣지 않는다)

설정이 없으면 get_client()가 None을 돌려주고, 앱은 시연용 세션 로그인으로 동작한다.
"""

from __future__ import annotations

import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _read_setting(name: str) -> str | None:
    """secrets.toml을 먼저 보고, 없으면 환경변수를 본다."""
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        # secrets.toml이 없거나 Streamlit 밖(pytest 등)에서 실행된 경우
        pass
    return os.getenv(name)


def is_configured() -> bool:
    return bool(_read_setting("SUPABASE_URL") and _read_setting("SUPABASE_KEY"))


@lru_cache(maxsize=1)
def get_client():
    """Supabase 클라이언트를 돌려준다. 설정이 없거나 연결에 실패하면 None."""
    if not is_configured():
        return None
    try:
        from supabase import create_client

        return create_client(_read_setting("SUPABASE_URL"), _read_setting("SUPABASE_KEY"))
    except Exception:
        return None


def connection_status() -> str:
    if not is_configured():
        return "시연 모드 (Supabase 미연결)"
    return "Supabase 연결됨" if get_client() is not None else "Supabase 연결 실패"
