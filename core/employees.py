"""직원관리 화면 도우미 (설계서 4.3, 4.4, 6.3, 7.4). 화면 코드와 분리한 순수 함수.

- 조회·수정·퇴직의 최종 판단은 DB(RLS has_scope(인사복무)·트리거·제약조건)가 한다.
- 화면에서 바꾸는 항목은 이름·직종·퇴직(퇴직일)뿐이다. 전보·사번·계정 연결은 시스템 관리자 전용이며
  (DB 트리거 guard_employee_change) 이 화면에서 다루지 않는다. 입사일은 연가 발생 근거라 바꾸지 않는다.
- 목록은 이름을 가리고(홍*동), 상세는 권한자만 전체 표시하며 조회를 로그기록에 남긴다 (설계서 7.4·7.5).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from core.ui import mask_name

STATUSES = ("재직", "퇴직")
EDITABLE = ("name", "job_type")


def name_problem(name: str | None) -> str | None:
    name = (name or "").strip()
    if not name:
        return "이름을 입력하세요."
    if len(name) > 50:
        return "이름은 50자 이하로 입력하세요."
    return None


def edit_changes(current: dict, name: str, job_type: str) -> dict:
    """바뀐 항목만 (이름·직종). 바뀐 것이 없으면 빈 dict."""
    new = {"name": (name or "").strip(), "job_type": (job_type or "").strip()}
    return {k: v for k, v in new.items() if v != (current.get(k) or "")}


def edit_problems(name: str, job_type: str) -> list[str]:
    problems = []
    p = name_problem(name)
    if p:
        problems.append(p)
    if not (job_type or "").strip():
        problems.append("직종을 선택하세요.")
    return problems


def retire_problems(retire_date: date | None, hire_date: date, status: str) -> list[str]:
    """퇴직 처리 검사 (DB 제약: 퇴직일 ≥ 입사일)."""
    if status != "재직":
        return ["이미 퇴직 처리된 직원입니다."]
    if retire_date is None:
        return ["퇴직일을 선택하세요."]
    if retire_date < hire_date:
        return [f"퇴직일은 입사일({hire_date.isoformat()}) 이후여야 합니다."]
    return []


def filter_rows(rows: Iterable[dict], org: str | None = None, job: str | None = None,
                status: str | None = None, keyword: str | None = None) -> list[dict]:
    """목록 필터. 검색은 사번만 (이름 검색은 가려진 이름을 추측하는 데 쓰일 수 있어 두지 않는다)."""
    kw = (keyword or "").strip().lower()
    out = []
    for r in rows:
        if org and r["organizations"]["name"] != org:
            continue
        if job and r["job_type"] != job:
            continue
        if status and r["status"] != status:
            continue
        if kw and kw not in (r["employee_no"] or "").lower():
            continue
        out.append(r)
    return out


def list_row(r: dict) -> dict:
    """목록 한 줄 (이름 마스킹)."""
    return {
        "사번": r["employee_no"],
        "이름": mask_name(r["name"]),
        "기관": r["organizations"]["name"],
        "직종": r["job_type"],
        "입사일": r["hire_date"],
        "상태": r["status"],
        "퇴직일": r.get("retire_date") or "",
    }


def pick_label(r: dict) -> str:
    return f"{r['employee_no']} · {mask_name(r['name'])} · {r['organizations']['name']} · {r['status']}"
