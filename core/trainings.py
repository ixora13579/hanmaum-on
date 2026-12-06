"""안전교육 화면 도우미 (설계서 9장, 02_rls.sql 13번). 화면 코드와 분리한 순수 함수.

- 교육 대상: org_id 가 비면 전체, 아니면 그 기관과 하위 기관 직원.
- 직원: 기간 안에서 본인이 이수 등록(confirmed_by 비움). 시작 전이거나 이미 이수했으면 등록하지 않는다.
- 관리자('안전' 권한): 관리 범위 기관 대상으로 교육 등록, 이수 확인. 시스템 관리자는 전체 대상 교육도 등록.
- 최종 판단은 DB(RLS)가 한다. 대상자 수는 관리자가 볼 수 있는 직원(employees RLS) 기준이다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from core.ui import fmt_kst, mask_name

NOT_DONE = "미이수"
PENDING = "이수 · 확인대기"
CONFIRMED = "이수 · 확인완료"


def to_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def in_scope(target: str | None, scope: str, mode: str) -> bool:
    """sql app.path_in_scope 와 같은 규칙 (subtree: 같거나 하위, self: 같을 때만)."""
    return bool(target) and (target == scope or (mode == "subtree" and target.startswith(scope + ".")))


def done_text(completion: dict) -> str:
    return f"이수 완료({fmt_kst(completion['completed_at'])} 한국 시간)"


def status_of(completion: dict | None) -> str:
    if not completion:
        return NOT_DONE
    return CONFIRMED if completion.get("confirmed_by") else PENDING


def phase(t: dict, today: date) -> str:
    if today < to_date(t["start_date"]):
        return "시작 전"
    if today > to_date(t["due_date"]):
        return "마감 지남"
    return "진행 중"


def complete_block_reason(t: dict, completion: dict | None, today: date) -> str | None:
    """이수 등록을 막는 이유 (없으면 None): 이미 이수했거나 기간 전."""
    if completion:
        return "이미 이수 등록한 교육입니다."
    if today < to_date(t["start_date"]):
        return f"교육 기간 전입니다 (시작 {t['start_date']})."
    return None


def target_label(t: dict, orgs_by_id: dict[int, dict]) -> str:
    if t.get("org_id") is None:
        return "전체 기관"
    o = orgs_by_id.get(t["org_id"]) or {}
    return f"{o.get('name', '-')} 및 하위 기관"


def safety_scopes(grants: Iterable) -> list[tuple[str, str]]:
    """사용자 권한 중 '안전' 영역의 (기준 경로, 범위 방식)."""
    return [(g[1], g[2]) for g in grants if g[0] == "안전"]


def org_choices(orgs: Iterable[dict], scopes: list[tuple[str, str]], system_admin: bool) -> list[dict]:
    """교육 대상으로 고를 수 있는 기관: 내 '안전' 관리 범위 안 기관 (시스템 관리자는 전체 기관)."""
    out = []
    for o in sorted(orgs, key=lambda o: (o["path"].count("."), o["path"])):
        if system_admin or any(in_scope(o["path"], p, m) for p, m in scopes):
            out.append(o)
    return out


def targets(t: dict, employees: Iterable[dict], orgs_by_id: dict[int, dict], scopes: list[tuple[str, str]],
            system_admin: bool) -> list[dict]:
    """대상자 (재직, 교육 대상 기관 하위, 그리고 내 '안전' 관리 범위 안 — 이수 기록을 볼 수 있는 사람만)."""
    base = None if t.get("org_id") is None else (orgs_by_id.get(t["org_id"]) or {}).get("path")
    out = []
    for e in employees:
        if e.get("status") != "재직":
            continue
        path = e["organizations"]["path"]
        if base is not None and not in_scope(path, base, "subtree"):
            continue
        if not system_admin and not any(in_scope(path, p, m) for p, m in scopes):
            continue
        out.append(e)
    return out


def stats(target_rows: list[dict], completions: Iterable[dict]) -> dict:
    """대상자 수, 이수자 수, 이수율(%), 확인 대기 이수 기록."""
    ids = {e["id"] for e in target_rows}
    done = [c for c in completions if c["employee_id"] in ids]
    rate = round(len(done) * 100 / len(ids), 1) if ids else 0.0
    return {"targets": len(ids), "done": len(done), "rate": rate,
            "pending": [c for c in completions if not c.get("confirmed_by")]}


def pending_label(c: dict) -> str:
    emp = c.get("employees") or {}
    who = f"{emp.get('employee_no', '사번 비공개')} · {mask_name(emp.get('name'))}" if emp else f"직원 #{c['employee_id']}"
    org = ((emp.get("organizations") or {}).get("name")) if emp else None
    return f"{who}" + (f" · {org}" if org else "") + f" · 이수 {fmt_kst(c['completed_at'])}"


def form_problems(title: str, link: str, start: date | None, due: date | None, org_choice_ok: bool) -> list[str]:
    problems = []
    if not (title or "").strip():
        problems.append("제목을 입력하세요.")
    elif len(title.strip()) > 200:
        problems.append("제목은 200자 이하로 입력하세요.")
    if (link or "").strip() and not link.strip().startswith("https://"):
        problems.append("링크는 https:// 로 시작해야 합니다.")
    if start is None or due is None:
        problems.append("시작일과 마감일을 선택하세요.")
    elif due < start:
        problems.append("마감일은 시작일 이후여야 합니다.")
    if not org_choice_ok:
        problems.append("대상 기관을 선택하세요.")
    return problems
