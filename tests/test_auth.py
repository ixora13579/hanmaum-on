from pathlib import Path

import pytest

from core import auth, db

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def state(monkeypatch):
    """st.session_state 대신 쓰는 dict (Streamlit 없이 세션 로직 시험)."""
    s: dict = {}
    monkeypatch.setattr(auth, "_state", lambda: s)
    monkeypatch.setattr(db, "_state", lambda: s)
    return s


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setattr(db, "is_configured", lambda: False)


@pytest.fixture
def supabase_mode(monkeypatch):
    monkeypatch.setattr(db, "is_configured", lambda: True)


# ---------------------------------------------------------------------------
# 가짜 Supabase 클라이언트
# ---------------------------------------------------------------------------
class AuthApiError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.message, self.status = message, status


class _Exec:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self


class FakeAuth:
    def __init__(self, password, fail_exc=None):
        self.password, self.fail_exc = password, fail_exc
        self.signed_out = False
        self.updated = None

    def sign_in_with_password(self, cred):
        if self.fail_exc:
            raise self.fail_exc
        if cred["password"] != self.password:
            raise AuthApiError("Invalid login credentials", 400)

    def update_user(self, attrs):
        self.updated = attrs["password"]

    def sign_out(self):
        self.signed_out = True


class FakeClient:
    def __init__(self, profile, password="Passw0rd!", fail_exc=None):
        self.auth = FakeAuth(password, fail_exc)
        self.profile = profile
        self.rpcs: list[str] = []

    def rpc(self, name, params=None):
        self.rpcs.append(name)
        return _Exec(self.profile if name == "my_profile" else None)


def profile(employee_no="demo-worker6", grants=(), must_change=False, ack=True):
    return {
        "employee_no": employee_no, "name": "시연근로자06", "org_name": "B-1기관", "org_path": "HQ.B.B1",
        "must_change_password": must_change, "privacy_notice_ack": ack, "grants": list(grants),
    }


def use_client(monkeypatch, client):
    monkeypatch.setattr(db, "new_client", lambda: client)
    return client


# ---------------------------------------------------------------------------
# 시연 모드 (Supabase 미설정)
# ---------------------------------------------------------------------------
def test_demo_accounts_match_design_and_cover_all_roles():
    assert set(auth.DEMO_USERS) == {"demo-admin", "demo-hq", "demo-org1", "demo-org2", "demo-worker"}
    assert {u.role for u in auth.DEMO_USERS.values()} == set(auth.ROLES) - {"official"}
    assert {k for k, u in auth.DEMO_USERS.items() if u.is_official} == {"demo-admin", "demo-hq", "demo-org1", "demo-org2"}


def test_demo_login_success(demo_mode):
    result = auth.authenticate("demo-worker", auth.DEMO_PASSWORD)
    assert result is not None and result.user.role == "worker" and result.client is None


def test_login_fails_with_wrong_password_or_unknown_id(demo_mode):
    assert auth.authenticate("demo-worker", "wrong") is None
    assert auth.authenticate("nobody", auth.DEMO_PASSWORD) is None
    assert auth.authenticate("", "") is None


# ---------------------------------------------------------------------------
# Supabase 로그인
# ---------------------------------------------------------------------------
def test_supabase_login_builds_user_from_profile(supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(profile()))
    result = auth.authenticate(" demo-worker6 ", "Passw0rd!")
    assert result.client is client and "my_profile" in client.rpcs
    u = result.user
    assert (u.employee_no, u.role, u.org_path, u.source) == ("demo-worker6", "worker", "HQ.B.B1", "supabase")


def test_demo_password_does_not_work_when_supabase_configured(supabase_mode, monkeypatch):
    use_client(monkeypatch, FakeClient(profile("demo-worker")))
    assert auth.authenticate("demo-worker", auth.DEMO_PASSWORD) is None


def test_retired_or_unlinked_account_cannot_log_in(supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(None))   # my_profile() 이 null (퇴직자·미연결)
    assert auth.authenticate("demo-worker20", "Passw0rd!") is None
    assert client.auth.signed_out


def test_server_problem_is_not_reported_as_wrong_password(supabase_mode, monkeypatch):
    use_client(monkeypatch, FakeClient(profile(), fail_exc=ConnectionError("down")))
    with pytest.raises(auth.LoginUnavailable):
        auth.authenticate("demo-worker6", "Passw0rd!")


def test_first_login_flags_come_from_profile(supabase_mode, monkeypatch):
    use_client(monkeypatch, FakeClient(profile(must_change=True, ack=False)))
    u = auth.authenticate("demo-worker6", "Passw0rd!").user
    assert u.must_change_password and not u.privacy_ack


# ---------------------------------------------------------------------------
# 권한 → 역할 (04_seed 의 시연 관리자 권한과 같은 구성)
# ---------------------------------------------------------------------------
def g(area, path, mode):
    return {"area": area, "scope_path": path, "scope_mode": mode}


@pytest.mark.parametrize(
    "grants, expected",
    [
        ([g("시스템", "HQ", "subtree")], ("system_admin", "HQ", "subtree")),
        ([g("소통", "HQ", "self"), g("안전", "HQ", "self"), g("인사복무", "HQ", "self")], ("hq_admin", "HQ", "self")),
        ([g("급여", "HQ.B", "subtree"), g("인사복무", "HQ.B", "subtree")], ("org1_admin", "HQ.B", "subtree")),
        ([g("인사복무", "HQ.B.B1", "self"), g("소통", "HQ.B.B1", "self")], ("org2_admin", "HQ.B.B1", "self")),
        ([], ("worker", None, None)),
        ([g("인사복무", "HQ.B.B1", "self"), g("인사복무", "HQ.C", "subtree")], ("org1_admin", "HQ.C", "subtree")),
    ],
)
def test_role_from_grants(grants, expected):
    assert auth.role_from_grants(grants) == expected


def test_system_grant_with_narrow_scope_is_not_system_admin():
    assert auth.role_from_grants([g("시스템", "HQ.B", "subtree")])[0] == "worker"


# ---------------------------------------------------------------------------
# 세션: 로그인·로그아웃·실패 제한·자동 로그아웃
# ---------------------------------------------------------------------------
def test_login_keeps_client_in_session_and_logout_signs_out(state, supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(profile()))
    auth.login(auth.authenticate("demo-worker6", "Passw0rd!"))
    assert db.session_client() is client and auth.current_user().employee_no == "demo-worker6"
    assert "write_audit_log" in client.rpcs
    auth.logout()
    assert auth.current_user() is None and db.session_client() is None and client.auth.signed_out


def test_repeated_failures_lock_login(state):
    for _ in range(auth.MAX_FAILURES):
        auth.login_failed("demo-worker")
    assert auth.locked_seconds() > 0
    assert auth.locked_seconds(now=state["_login_locked_until"] + 1) == 0


def test_idle_timeout_logs_out(state, demo_mode):
    auth.login(auth.authenticate("demo-worker", auth.DEMO_PASSWORD))
    t0 = state["_last_seen"]
    assert auth.touch(now=t0 + 60)
    assert not auth.touch(now=t0 + 60 + auth.IDLE_TIMEOUT_SEC + 1)
    assert auth.current_user() is None


# ---------------------------------------------------------------------------
# 비밀번호 변경·개인정보 안내 확인
# ---------------------------------------------------------------------------
def test_password_rule():
    assert auth.password_problem("short1")
    assert auth.password_problem("onlyletters")
    assert auth.password_problem("12345678")
    assert auth.password_problem("abcd1234") is None


def test_first_login_password_change(state, supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(profile("E2026001", must_change=True)))
    auth.login(auth.authenticate("E2026001", "Passw0rd!"))
    assert auth.change_password("newpass12", "different1") == "새 비밀번호와 확인 값이 다릅니다."
    assert auth.change_password("newpass12", "newpass12") is None
    assert client.auth.updated == "newpass12" and "complete_password_change" in client.rpcs
    assert not auth.current_user().must_change_password


def test_settings_password_change_checks_current_password(state, supabase_mode, monkeypatch):
    use_client(monkeypatch, FakeClient(profile("E2026001")))
    auth.login(auth.authenticate("E2026001", "Passw0rd!"))
    assert auth.change_password("newpass12", "newpass12", current_password="wrong") == "현재 비밀번호가 올바르지 않습니다."


def test_demo_accounts_cannot_change_password(state, supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(profile("demo-worker6")))
    auth.login(auth.authenticate("demo-worker6", "Passw0rd!"))
    assert auth.change_password("newpass12", "newpass12") == "시연 계정은 비밀번호를 바꿀 수 없습니다."
    assert client.auth.updated is None


def test_privacy_ack(state, supabase_mode, monkeypatch):
    client = use_client(monkeypatch, FakeClient(profile(ack=False)))
    auth.login(auth.authenticate("demo-worker6", "Passw0rd!"))
    assert auth.acknowledge_privacy() is None
    assert "ack_privacy_notice" in client.rpcs and auth.current_user().privacy_ack


# ---------------------------------------------------------------------------
# 메뉴·기타
# ---------------------------------------------------------------------------
COMMON = {"notices", "community", "safety", "settings"}


def test_worker_cannot_see_admin_menus():
    menus = auth.menus_for("worker")
    assert all(auth.MENUS[k][0].startswith("pages/worker/") or k in COMMON for k in menus)
    for key in ("admin_home", "approvals", "requests", "workers", "employees", "headcount", "roles", "audit"):
        assert key not in menus


def test_admin_menus_have_no_personal_leave_pages():
    # 관리자(공무원)는 개인 연가를 별도 시스템에서 관리 → 내 연가·신청·이력 화면 완전 제외
    for role in ("system_admin", "hq_admin", "org1_admin", "org2_admin", "official"):
        menus = auth.menus_for(role)
        assert not [k for k in menus if auth.MENUS[k][0].startswith("pages/worker/")], role
        assert menus[0] == "admin_home"


def test_org_admins_see_management_but_not_audit():
    for role in ("hq_admin", "org1_admin", "org2_admin"):
        menus = auth.menus_for(role, ("인사복무", "소통"))
        assert {"approvals", "requests", "workers", "employees", "headcount", "roles"} <= set(menus)
        assert "audit" not in menus


def test_org_admin_without_hr_area_has_no_approval_menus():
    menus = auth.menus_for("org2_admin", ("소통",))
    assert not set(auth.HR_MENUS) & set(menus) and "notices" in menus


def test_system_admin_sees_stats_logs_roles_but_not_approval_or_personal_detail():
    menus = set(auth.menus_for("system_admin", ("시스템",)))
    assert {"headcount", "audit", "roles", "notices", "employees"} <= menus
    assert not {"approvals", "requests", "workers"} & menus


def test_every_menu_has_a_page_file_and_unique_url():
    for key, (path, _, _) in auth.MENUS.items():
        assert (ROOT / path).exists(), key
    assert len({v[0] for v in auth.MENUS.values()}) == len(auth.MENUS)


def test_worker_account_grants_are_ignored():
    u = auth.user_from_profile({**profile(grants=[g("인사복무", "HQ.B.B1", "self")]), "account_type": "worker"})
    assert u.role == "worker" and u.areas == () and not u.is_official


def test_official_without_grants_is_not_worker():
    u = auth.user_from_profile({**profile("demo-x"), "account_type": "official"})
    assert u.role == "official" and auth.menus_for(u.role, u.areas)[0] == "admin_home"


def test_auth_email_conversion():
    assert auth.to_auth_email(" demo-worker ") == "demo-worker@hanmaum.local"


def test_hq_admin_scope_is_self():
    # 설계서 4.2: 본부 관리자는 반드시 self (subtree면 전 기관이 됨)
    assert auth.DEMO_USERS["demo-hq"].scope_mode == "self"


def test_user_model_has_no_sensitive_fields():
    banned = {"rrn", "resident_no", "address", "account", "bank", "health", "location", "gps", "biometric"}
    assert not banned & set(auth.User.__dataclass_fields__)


def test_login_client_is_not_shared_cache():
    # 설계서 7.3: 로그인 클라이언트를 사용자 공용 캐시에 두지 않는다
    assert not hasattr(db.new_client, "cache_info")
