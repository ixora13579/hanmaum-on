"""권한관리 화면 도우미 (설계서 4.2, 4.3, 6.3). 화면 코드와 분리한 순수 함수.

- 최종 판단은 DB 가 한다: role_grants RLS(시스템 관리자만 부여·수정, 본인 권한 불가),
  guard_role_grant 트리거(공무원 계정에만 부여, 부여자·부여일 고정), 제약(같은 관리자·영역·범위 하나,
  본부(HQ)는 해당 기관만, 만료일 > 부여일).
- 회수는 행을 지우지 않고 만료일(expires_at)을 지금으로 바꾼다. has_scope 가 expires_at 을 확인하므로
  바로 효력이 없어지고, 누가 언제 어떤 권한을 가졌는지는 행으로 남는다.
- 회수된(만료된) 권한과 같은 관리자·영역·범위를 다시 부여하면 그 행의 만료일을 새로 정한다
  (제약상 같은 조합은 한 행뿐이다).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone

from core.ui import mask_name

AREAS = ("인사복무", "안전", "소통", "급여", "시스템")
MODE_LABEL = {"self": "해당 기관만", "subtree": "하위 포함"}
STATUSES = ("유효", "만료 임박", "만료")
SOON_DAYS = 30
KST = timezone(timedelta(hours=9))
HQ = "HQ"


def to_dt(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def kst_date(v) -> str:
    d = to_dt(v)
    return d.astimezone(KST).date().isoformat() if d else ""


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def status(g: dict, now: datetime | None = None) -> str:
    """유효 / 만료 임박(30일 이내) / 만료. has_scope 와 같은 기준(만료일이 지금보다 뒤여야 유효)."""
    now = now or now_utc()
    exp = to_dt(g.get("expires_at"))
    if exp is None:
        return "유효"
    if exp <= now:
        return "만료"
    return "만료 임박" if exp - now <= timedelta(days=SOON_DAYS) else "유효"


def is_active(g: dict, now: datetime | None = None) -> bool:
    return status(g, now) != "만료"


def effective_mode(scope_path: str | None, mode: str | None) -> str:
    """본부(HQ)는 해당 기관만 (DB 제약 role_grants_hq_self_chk 와 같게)."""
    return "self" if scope_path == HQ else (mode or "self")


def expires_iso(d: date | None) -> str | None:
    """만료일(날짜) → 그날 한국 시각 23:59:59 까지 유효."""
    if d is None:
        return None
    return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=KST).isoformat()


def official_label(o: dict) -> str:
    return f"{o['official_no']} · {mask_name(o['name'])} · {o['organizations']['name']}"


def grant_label(g: dict, officials: dict[str, dict], orgs: dict[str, dict]) -> str:
    o = officials.get(g["user_id"])
    who = f"{o['official_no']} · {mask_name(o['name'])}" if o else "알 수 없는 계정"
    org = orgs.get(g["scope_path"], {}).get("name", g["scope_path"])
    return f"{who} · {g['area']} · {org}({MODE_LABEL.get(g['scope_mode'], g['scope_mode'])}) · {status(g)}"


def grant_rows(grants: Iterable[dict], officials: dict[str, dict], orgs: dict[str, dict],
               now: datetime | None = None) -> list[dict]:
    """목록 표 (이름 가림, 계정 id 는 내보내지 않음)."""
    now = now or now_utc()
    rows = []
    for g in grants:
        o = officials.get(g["user_id"])
        rows.append({
            "관리자 계정번호": o["official_no"] if o else "-",
            "이름": mask_name(o["name"]) if o else "-",
            "소속 기관": o["organizations"]["name"] if o else "-",
            "영역": g["area"],
            "범위 기관": orgs.get(g["scope_path"], {}).get("name", g["scope_path"]),
            "범위 방식": MODE_LABEL.get(g["scope_mode"], g["scope_mode"]),
            "부여일": kst_date(g.get("granted_at")),
            "만료일": kst_date(g.get("expires_at")) or "없음",
            "상태": status(g, now),
        })
    return rows


def my_rows(grants: Iterable[dict], orgs: dict[str, dict], now: datetime | None = None) -> list[dict]:
    """내 권한 표 (본인 것만, RLS)."""
    return [{"영역": g["area"],
             "범위 기관": orgs.get(g["scope_path"], {}).get("name", g["scope_path"]),
             "범위 방식": MODE_LABEL.get(g["scope_mode"], g["scope_mode"]),
             "부여일": kst_date(g.get("granted_at")),
             "만료일": kst_date(g.get("expires_at")) or "없음",
             "상태": status(g, now)} for g in grants]


def filter_grants(grants: Iterable[dict], area: str | None = None, scope_path: str | None = None,
                  state: str | None = None, now: datetime | None = None) -> list[dict]:
    now = now or now_utc()
    out = []
    for g in grants:
        if area and g["area"] != area:
            continue
        if scope_path and g["scope_path"] != scope_path:
            continue
        if state and status(g, now) != state:
            continue
        out.append(g)
    return out


def find_same(grants: Iterable[dict], user_id: str, area: str, scope_path: str) -> dict | None:
    """같은 관리자·영역·범위 기관의 권한 (DB 유일 제약과 같은 기준)."""
    return next((g for g in grants if g["user_id"] == user_id and g["area"] == area
                 and g["scope_path"] == scope_path), None)


def grant_problems(target: dict | None, me: str | None, area: str | None, scope_path: str | None,
                   expires: date | None, grants: Iterable[dict], today: date | None = None) -> list[str]:
    """권한 부여 입력 검사. 같은 권한이 유효하게 있으면 '이미 있는 권한'."""
    today = today or date.today()
    problems = []
    if target is None:
        return ["관리자 계정을 선택하세요."]
    if target.get("user_id") == me:
        return ["자기 자신에게는 권한을 부여할 수 없습니다."]
    if target.get("status") != "재직":
        problems.append("재직 중인 관리자 계정에만 부여할 수 있습니다.")
    if area not in AREAS:
        problems.append("영역을 선택하세요.")
    if not scope_path:
        problems.append("범위 기관을 선택하세요.")
    if area == "시스템" and scope_path and scope_path != HQ:
        problems.append("시스템 권한은 본부(HQ) 범위로만 부여합니다.")
    if expires is not None and expires < today:
        problems.append("만료일은 오늘 이후로 선택하세요.")
    if not problems:
        same = find_same(grants, target["user_id"], area, scope_path)
        if same and is_active(same):
            problems.append("이미 있는 권한입니다. 만료일을 바꾸려면 [만료일 연장]을 사용하세요.")
    return problems


def revoke_problems(grant: dict | None, reason: str | None, me: str | None) -> list[str]:
    if grant is None:
        return ["회수할 권한을 선택하세요."]
    if grant.get("user_id") == me:
        return ["자기 자신의 권한은 회수할 수 없습니다."]
    if not is_active(grant):
        return ["이미 만료된 권한입니다."]
    reason = (reason or "").strip()
    if not reason:
        return ["회수 사유를 입력하세요."]
    if len(reason) > 200:
        return ["회수 사유는 200자 이하로 입력하세요."]
    return []


def extend_problems(grant: dict | None, new_date: date | None, no_expiry: bool, me: str | None,
                    today: date | None = None) -> list[str]:
    today = today or date.today()
    if grant is None:
        return ["만료일을 바꿀 권한을 선택하세요."]
    if grant.get("user_id") == me:
        return ["자기 자신의 권한은 바꿀 수 없습니다."]
    if not no_expiry and new_date is None:
        return ["새 만료일을 선택하거나 '만료일 없음'을 고르세요."]
    if not no_expiry and new_date < today:
        return ["만료일은 오늘 이후로 선택하세요."]
    return []


def append_memo(memo: str | None, text: str, today: date | None = None) -> str:
    """메모에 처리 내용을 덧붙인다 (기존 메모를 지우지 않음)."""
    today = today or date.today()
    line = f"[{today.isoformat()}] {text}"
    return f"{memo}\n{line}" if memo else line
