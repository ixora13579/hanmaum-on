"""로그인 · 세션 · 권한 확인 (설계서 4장).

개인정보 원칙(설계서 2장): 사번·이름·기관·직종만 다룬다.
주민등록번호, 집 주소, 계좌번호, 건강 정보, 위치정보, 생체정보는 저장하거나 입력받지 않는다.

로그인 방식(4.4): 사번 + 비밀번호 → 내부에서 `사번@hanmaum.local`로 변환해 Supabase Auth 로그인.
1단계에서는 Supabase 로그인이 아직 없으므로 시연 계정 5종으로 세션 기반 임시 로그인을 한다.
세션 정보는 st.session_state에만 둔다(7.3). 메뉴 숨김은 편의일 뿐이고 실제 차단은 RLS가 한다(9장).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from core import audit

AUTH_EMAIL_DOMAIN = "hanmaum.local"

# ---------------------------------------------------------------------------
# 역할 (설계서 4.1)
# ---------------------------------------------------------------------------
ROLES: dict[str, str] = {
    "system_admin": "시스템 관리자",
    "hq_admin": "본부 관리자",
    "org1_admin": "1차 기관 관리자",
    "org2_admin": "2차 기관 관리자",
    "worker": "직원",
}

# 메뉴 키(= pages/<키>.py) → (표시 이름, 아이콘)
MENUS: dict[str, tuple[str, str]] = {
    "home": ("홈", ":material/home:"),
    "notices": ("공고", ":material/campaign:"),
    "community": ("커뮤니티", ":material/forum:"),
    "leave": ("연가·복무", ":material/event_available:"),
    "safety": ("안전", ":material/health_and_safety:"),
    "employees": ("직원관리", ":material/badge:"),
    "headcount": ("인력현황", ":material/groups:"),
    "roles": ("권한관리", ":material/admin_panel_settings:"),
    "settings": ("설정", ":material/settings:"),
    "audit": ("로그기록", ":material/fact_check:"),
}

# 설계서 9장 화면 구성 기준
_WORKER = ["home", "notices", "community", "leave", "safety", "settings"]
_ORG_ADMIN = _WORKER + ["employees", "headcount", "roles"]

ROLE_MENUS: dict[str, list[str]] = {
    "worker": _WORKER,
    "org2_admin": _ORG_ADMIN,
    "org1_admin": _ORG_ADMIN,
    "hq_admin": _ORG_ADMIN,
    "system_admin": list(MENUS),
}


def menus_for(role: str) -> list[str]:
    """역할이 볼 수 있는 메뉴 키 목록 (MENUS 정의 순서 유지)."""
    allowed = set(ROLE_MENUS.get(role, []))
    return [key for key in MENUS if key in allowed]


def can_access(role: str, menu_key: str) -> bool:
    return menu_key in ROLE_MENUS.get(role, [])


# ---------------------------------------------------------------------------
# 사용자 · 시연 계정 (설계서 12.1, 모두 가상 데이터)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class User:
    employee_no: str
    name: str
    org_name: str
    org_path: str
    role: str
    scope_path: str | None = None  # 관리 범위 기준 기관 경로 (4.2)
    scope_mode: str | None = None  # "self" | "subtree"

    @property
    def role_label(self) -> str:
        return ROLES.get(self.role, self.role)

    @property
    def scope_label(self) -> str:
        if not self.scope_path:
            return "본인 정보만"
        mode = "하위 기관 포함" if self.scope_mode == "subtree" else "해당 기관만"
        return f"{self.scope_path} ({mode})"


DEMO_PASSWORD = "demo1234"
DEMO_USERS: dict[str, User] = {
    u.employee_no: u
    for u in [
        User("demo-admin", "정관리", "A기관", "HQ.A", "system_admin", "HQ", "subtree"),
        User("demo-hq", "한본부", "본부", "HQ", "hq_admin", "HQ", "self"),
        User("demo-org1", "박일차", "B기관", "HQ.B", "org1_admin", "HQ.B", "subtree"),
        User("demo-org2", "최이차", "B-1기관", "HQ.B.B1", "org2_admin", "HQ.B.B1", "self"),
        User("demo-worker", "김현장", "B-1기관", "HQ.B.B1", "worker"),
    ]
}


def to_auth_email(employee_no: str) -> str:
    """사번을 Supabase Auth용 이메일로 변환 (4.4)."""
    return f"{employee_no.strip().lower()}@{AUTH_EMAIL_DOMAIN}"


def authenticate(employee_no: str, password: str) -> User | None:
    """사번·비밀번호를 확인해 사용자를 돌려준다. 실패하면 None."""
    employee_no = (employee_no or "").strip()
    if not employee_no or not password:
        return None

    user = _authenticate_supabase(employee_no, password)
    if user is not None:
        return user

    # 임시 폴백: 시연 계정 (세션 기반)
    demo = DEMO_USERS.get(employee_no)
    if demo is not None and password == DEMO_PASSWORD:
        return demo
    return None


def _authenticate_supabase(employee_no: str, password: str) -> User | None:
    """TODO(3단계): to_auth_email()로 Supabase Auth 로그인 후 employees·role_grants 조회.

    지금은 항상 None을 돌려주어 시연 계정 폴백을 사용한다.
    """
    return None


# ---------------------------------------------------------------------------
# 세션 헬퍼 (st.session_state에만 보관)
# ---------------------------------------------------------------------------
def _state():
    import streamlit as st

    return st.session_state


def current_user() -> User | None:
    data = _state().get("user")
    return User(**data) if data else None


def login(user: User) -> None:
    _state()["user"] = asdict(user)
    audit.record("로그인", actor=user.employee_no)


def login_failed(employee_no: str) -> None:
    audit.record("로그인 실패", actor=(employee_no or "").strip() or "(빈 사번)")


def logout() -> None:
    user = current_user()
    if user is not None:
        audit.record("로그아웃", actor=user.employee_no)
    _state().pop("user", None)
