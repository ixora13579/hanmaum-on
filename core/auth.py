"""로그인 · 세션 · 권한 확인 (설계서 4장, 7.2, 7.3).

개인정보 원칙(설계서 2장): 사번·이름·기관·직종만 다룬다.
주민등록번호, 집 주소, 계좌번호, 건강 정보, 위치정보, 생체정보는 저장하거나 입력받지 않는다.

로그인 방식(4.4): 사번 + 비밀번호 → 내부에서 `사번@hanmaum.local`로 변환해 Supabase Auth 로그인.
  로그인 뒤 public.my_profile() 로 내 정보와 권한(role_grants)을 받아 역할을 정한다.
  재직자가 아니거나 직원과 연결되지 않은 계정은 로그인할 수 없다.
Supabase 설정이 없을 때만 시연 계정 5종으로 세션 기반 임시 로그인을 한다.
  (설정이 있으면 임시 비밀번호로는 절대 로그인되지 않는다)

세션 정보는 st.session_state에만 둔다(7.3). 메뉴 숨김은 편의일 뿐이고 실제 차단은 RLS가 한다(9장).
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, replace
from typing import Any

from core import audit, db

AUTH_EMAIL_DOMAIN = "hanmaum.local"
IDLE_TIMEOUT_SEC = 30 * 60          # 미사용 자동 로그아웃 (7.2, 현장 공용 단말 대비)
MAX_FAILURES = 5                     # 로그인 실패 반복 시 일시 제한 (7.2)
LOCK_SEC = 5 * 60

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
# 사용자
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
    must_change_password: bool = False
    privacy_ack: bool = True
    source: str = "demo"           # "supabase" | "demo"

    @property
    def role_label(self) -> str:
        return ROLES.get(self.role, self.role)

    @property
    def scope_label(self) -> str:
        if not self.scope_path:
            return "본인 정보만"
        mode = "하위 기관 포함" if self.scope_mode == "subtree" else "해당 기관만"
        return f"{self.scope_path} ({mode})"

    @property
    def is_demo_account(self) -> bool:
        """시연 계정은 비밀번호 변경을 막는다 (설계서 12.1)."""
        return self.employee_no.lower().startswith("demo-")


@dataclass
class Login:
    user: User
    client: Any = None  # 로그인된 Supabase 클라이언트 (시연 모드는 None)


class LoginUnavailable(Exception):
    """로그인 서버 연결 문제 (사번·비밀번호 오류와 구분)."""


# 시연 모드(Supabase 미설정) 전용. Supabase 가 설정되면 쓰이지 않는다.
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


def password_problem(pw: str) -> str | None:
    """설계서 7.2: 8자 이상, 영문·숫자 포함. 문제가 없으면 None."""
    if len(pw or "") < 8:
        return "비밀번호는 8자 이상이어야 합니다."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "비밀번호에 영문과 숫자를 모두 넣으세요."
    return None


# ---------------------------------------------------------------------------
# 권한 → 역할 (설계서 4.1, 4.2)
# ---------------------------------------------------------------------------
_ADMIN_BY_DEPTH = {0: "hq_admin", 1: "org1_admin", 2: "org2_admin"}


def role_from_grants(grants: list[dict]) -> tuple[str, str | None, str | None]:
    """유효 권한 목록 → (역할, 관리 범위 경로, 범위 방식).

    - '시스템' 권한이 HQ subtree 면 시스템 관리자
    - 그 외 업무 권한은 가장 넓은 범위(얕은 경로, subtree 우선)를 기준으로
      경로 깊이에 따라 본부(HQ)·1차(HQ.X)·2차(HQ.X.X1) 관리자
    - 권한이 없으면 직원
    메뉴 표시용일 뿐이며, 실제 데이터 범위는 DB(RLS)가 권한별로 따로 판단한다.
    """
    grants = [g for g in (grants or []) if g.get("scope_path")]
    for g in grants:
        if g.get("area") == "시스템" and g["scope_path"] == "HQ" and g.get("scope_mode") == "subtree":
            return "system_admin", "HQ", "subtree"
    work = [g for g in grants if g.get("area") != "시스템"]
    if not work:
        return "worker", None, None
    best = min(work, key=lambda g: (g["scope_path"].count("."), g.get("scope_mode") != "subtree"))
    role = _ADMIN_BY_DEPTH.get(best["scope_path"].count("."), "org2_admin")
    return role, best["scope_path"], best.get("scope_mode")


def user_from_profile(profile: dict) -> User:
    role, scope_path, scope_mode = role_from_grants(profile.get("grants") or [])
    return User(
        employee_no=profile["employee_no"],
        name=profile["name"],
        org_name=profile["org_name"],
        org_path=profile["org_path"],
        role=role,
        scope_path=scope_path,
        scope_mode=scope_mode,
        must_change_password=bool(profile.get("must_change_password")),
        privacy_ack=bool(profile.get("privacy_notice_ack")),
        source="supabase",
    )


# ---------------------------------------------------------------------------
# 로그인
# ---------------------------------------------------------------------------
def authenticate(employee_no: str, password: str) -> Login | None:
    """사번·비밀번호를 확인한다. 실패하면 None, 서버 문제면 LoginUnavailable."""
    employee_no = (employee_no or "").strip()
    if not employee_no or not password:
        return None
    if db.is_configured():
        return _authenticate_supabase(employee_no, password)

    demo = DEMO_USERS.get(employee_no)
    if demo is not None and password == DEMO_PASSWORD:
        return Login(demo)
    return None


def _authenticate_supabase(employee_no: str, password: str) -> Login | None:
    client = db.new_client()
    if client is None:
        raise LoginUnavailable("Supabase 클라이언트를 만들 수 없습니다")
    try:
        client.auth.sign_in_with_password({"email": to_auth_email(employee_no), "password": password})
    except Exception as e:
        if type(e).__name__.startswith("Auth") and getattr(e, "status", None) in (400, 401, 422):
            return None                                     # 사번·비밀번호 불일치
        raise LoginUnavailable(type(e).__name__) from e
    try:
        profile = client.rpc("my_profile").execute().data
    except Exception as e:
        _sign_out_quietly(client)
        raise LoginUnavailable(type(e).__name__) from e
    if not isinstance(profile, dict):                       # 퇴직자 또는 직원 미연결 계정
        _sign_out_quietly(client)
        return None
    return Login(user_from_profile(profile), client)


def _sign_out_quietly(client) -> None:
    try:
        client.auth.sign_out()
    except Exception:
        pass


def _server_audit(action: str) -> None:
    """로그인한 사용자 명의로 DB 로그기록에 남긴다. 실패해도 화면 흐름은 막지 않는다."""
    client = db.session_client()
    if client is None:
        return
    try:
        client.rpc("write_audit_log", {"p_action": action, "p_target_type": "auth"}).execute()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 로그인 실패 제한 (세션 단위. Supabase Auth 자체 요청 제한과 함께 쓴다)
# ---------------------------------------------------------------------------
def locked_seconds(now: float | None = None) -> int:
    until = _state().get("_login_locked_until", 0)
    left = int(until - (now or time.time()))
    return left if left > 0 else 0


def _note_failure(now: float | None = None) -> None:
    s = _state()
    s["_login_failures"] = s.get("_login_failures", 0) + 1
    if s["_login_failures"] >= MAX_FAILURES:
        s["_login_locked_until"] = (now or time.time()) + LOCK_SEC
        s["_login_failures"] = 0


# ---------------------------------------------------------------------------
# 세션 헬퍼 (st.session_state에만 보관)
# ---------------------------------------------------------------------------
def _state():
    import streamlit as st

    return st.session_state


def current_user() -> User | None:
    data = _state().get("user")
    return User(**data) if data else None


def _save_user(user: User) -> None:
    _state()["user"] = asdict(user)


def login(result: Login) -> None:
    s = _state()
    s.pop("_login_failures", None)
    if result.client is not None:
        db.set_session_client(result.client)
    _save_user(result.user)
    s["_last_seen"] = time.time()
    audit.record("로그인", actor=result.user.employee_no)
    _server_audit("로그인")


def login_failed(employee_no: str) -> None:
    _note_failure()
    audit.record("로그인 실패", actor=(employee_no or "").strip() or "(빈 사번)")


def logout(reason: str = "로그아웃") -> None:
    user = current_user()
    if user is not None:
        audit.record(reason, actor=user.employee_no)
        _server_audit(reason)
    db.clear_session_client()
    for key in ("user", "_last_seen"):
        _state().pop(key, None)


def touch(now: float | None = None) -> bool:
    """활동 시각 갱신. 미사용 시간이 기준을 넘었으면 로그아웃하고 False."""
    now = now or time.time()
    s = _state()
    last = s.get("_last_seen")
    if last is not None and now - last > IDLE_TIMEOUT_SEC:
        logout("자동 로그아웃")
        return False
    s["_last_seen"] = now
    return True


# ---------------------------------------------------------------------------
# 첫 로그인 절차: 비밀번호 변경 → 개인정보 처리 안내 확인 (설계서 4.4)
# ---------------------------------------------------------------------------
def change_password(new_password: str, confirm: str, current_password: str | None = None) -> str | None:
    """비밀번호를 바꾼다. 성공하면 None, 실패하면 화면에 보여 줄 이유."""
    user = current_user()
    client = db.session_client()
    if user is None or client is None:
        return "Supabase 로그인 상태에서만 비밀번호를 바꿀 수 있습니다."
    if user.is_demo_account:
        return "시연 계정은 비밀번호를 바꿀 수 없습니다."
    if new_password != confirm:
        return "새 비밀번호와 확인 값이 다릅니다."
    problem = password_problem(new_password)
    if problem:
        return problem
    try:
        if current_password is not None:   # 설정 화면: 현재 비밀번호 재확인
            client.auth.sign_in_with_password({"email": to_auth_email(user.employee_no), "password": current_password})
    except Exception:
        return "현재 비밀번호가 올바르지 않습니다."
    try:
        client.auth.update_user({"password": new_password})
    except Exception as e:
        if "different" in str(getattr(e, "message", "") or e).lower():
            return "기존 비밀번호와 다른 비밀번호를 입력하세요."
        return "비밀번호를 바꾸지 못했습니다. 잠시 후 다시 시도하세요."
    try:
        client.rpc("complete_password_change").execute()
    except Exception:
        return "비밀번호는 바뀌었지만 상태 저장에 실패했습니다. 다시 로그인해 주세요."
    _save_user(replace(user, must_change_password=False))
    audit.record("비밀번호 변경", actor=user.employee_no)
    return None


def acknowledge_privacy() -> str | None:
    user = current_user()
    client = db.session_client()
    if user is None:
        return "로그인이 필요합니다."
    if client is not None:
        try:
            client.rpc("ack_privacy_notice").execute()
        except Exception:
            return "확인 내용을 저장하지 못했습니다. 잠시 후 다시 시도하세요."
    _save_user(replace(user, privacy_ack=True))
    audit.record("개인정보 처리 안내 확인", actor=user.employee_no)
    return None
