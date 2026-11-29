from pathlib import Path

from core import auth

ROOT = Path(__file__).resolve().parent.parent


def test_demo_accounts_match_design_and_cover_all_roles():
    assert set(auth.DEMO_USERS) == {"demo-admin", "demo-hq", "demo-org1", "demo-org2", "demo-worker"}
    assert {u.role for u in auth.DEMO_USERS.values()} == set(auth.ROLES)


def test_demo_login_success():
    user = auth.authenticate("demo-worker", auth.DEMO_PASSWORD)
    assert user is not None and user.role == "worker"


def test_login_fails_with_wrong_password_or_unknown_id():
    assert auth.authenticate("demo-worker", "wrong") is None
    assert auth.authenticate("nobody", auth.DEMO_PASSWORD) is None
    assert auth.authenticate("", "") is None


def test_worker_cannot_see_admin_menus():
    menus = auth.menus_for("worker")
    for key in ("employees", "headcount", "roles", "audit"):
        assert key not in menus


def test_org_admins_see_management_but_not_audit():
    for role in ("hq_admin", "org1_admin", "org2_admin"):
        menus = auth.menus_for(role)
        assert {"employees", "headcount", "roles"} <= set(menus)
        assert "audit" not in menus


def test_system_admin_sees_every_menu():
    assert auth.menus_for("system_admin") == list(auth.MENUS)


def test_every_menu_has_a_page_file():
    for key in auth.MENUS:
        assert (ROOT / "pages" / f"{key}.py").exists(), key


def test_auth_email_conversion():
    assert auth.to_auth_email(" demo-worker ") == "demo-worker@hanmaum.local"


def test_hq_admin_scope_is_self():
    # 설계서 4.2: 본부 관리자는 반드시 self (subtree면 전 기관이 됨)
    assert auth.DEMO_USERS["demo-hq"].scope_mode == "self"


def test_user_model_has_no_sensitive_fields():
    banned = {"rrn", "resident_no", "address", "account", "bank", "health", "location", "gps", "biometric"}
    assert not banned & set(auth.User.__dataclass_fields__)
