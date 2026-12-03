"""설정값·인증키 읽기 (설계서 7.1, 11.2-5).

우선순위: .streamlit/secrets.toml → 환경변수(.env 포함).
키는 코드에 넣지 않는다. 값은 로그·화면·오류 메시지에 출력하지 않는다.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()


def read_setting(name: str) -> str | None:
    """설정값을 돌려준다. 없으면 None. 앞뒤 공백은 제거한다."""
    value = None
    try:
        import streamlit as st

        if name in st.secrets:
            value = str(st.secrets[name]).strip() or None   # 빈 값은 설정 없음으로 보고 환경변수 확인
    except Exception:
        # secrets.toml 이 없거나 Streamlit 밖(pytest 등)에서 실행된 경우
        pass
    if value is None:
        value = os.getenv(name)
    value = (value or "").strip()
    return value or None
