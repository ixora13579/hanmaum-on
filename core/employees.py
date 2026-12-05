"""직원관리 화면 도우미 (설계서 4.3, 4.4, 6.3, 7.4). 화면 코드와 분리한 순수 함수.

- 조회·수정·퇴직의 최종 판단은 DB(RLS has_scope(인사복무)·트리거·제약조건)가 한다.
- 화면에서 바꾸는 항목은 이름·직종·퇴직(퇴직일)뿐이다. 전보·사번·계정 연결은 시스템 관리자 전용이며
  (DB 트리거 guard_employee_change) 이 화면에서 다루지 않는다. 입사일은 연가 발생 근거라 바꾸지 않는다.
- 목록은 이름을 가리고(홍*동), 상세는 권한자만 전체 표시하며 조회를 로그기록에 남긴다 (설계서 7.4·7.5).
- 직무급·단계·적용일은 DB 함수 change_employee_grade 로만 바뀌고 이력이 1건 추가된다 (설계서 5.5, sql/06_grades.sql).
  단계는 자동으로 올리지 않는다. '승급 검토 대상'은 표시만 한다. 아래 검사는 화면 안내용이고 최종 판단은 DB 가 한다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from core.ui import mask_name

STATUSES = ("재직", "퇴직")
EDITABLE = ("name", "job_type")

# 직무급·단계 변경 유형과 유형별 사유 코드 (sql/06_grades.sql 의 app.grade_reason_ok 와 같다)
CHANGE_TYPES = ("최초등록", "정기승급", "승급보류", "승진", "조정")
REASONS = {
    "최초등록": ("시스템 도입 등록",),
    "정기승급": ("근속 1년 충족",),
    "승급보류": ("평가결과", "징계", "휴직", "기타 보류 사유"),
    "승진": ("승진 결정",),
    "조정": ("입력 오류 정정", "규정 변경", "기타"),
}
CHANGE_HELP = {
    "최초등록": "비어 있는 적용일을 처음 채웁니다. 직무급·단계도 함께 확인해 입력합니다.",
    "정기승급": "같은 직무급에서 단계를 올립니다. 현 단계 적용일이 적용일로 바뀝니다.",
    "승급보류": "단계를 그대로 두고 보류 이력만 남깁니다. 적용일도 바뀌지 않습니다.",
    "승진": "더 높은 직무급으로 바꿉니다. 현 직무급·현 단계 적용일이 모두 적용일로 바뀝니다.",
    "조정": "잘못 입력된 직무급·단계를 바로잡습니다. 바뀐 항목의 적용일이 적용일로 바뀝니다.",
}
DEFAULT_GRADES = [{"name": "사원", "sort_order": 1, "max_step": 10}, {"name": "대리", "sort_order": 2, "max_step": 10},
                  {"name": "팀장", "sort_order": 3, "max_step": 10}, {"name": "부장", "sort_order": 4, "max_step": 10}]
MISSING = "미입력"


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
                status: str | None = None, keyword: str | None = None, grade: str | None = None) -> list[dict]:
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
        if grade and r.get("grade") != grade:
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
        "직무급": r.get("grade") or MISSING,
        "단계": step_text(r.get("step")),
        "현 단계 적용일": r.get("step_since") or MISSING,
        "입사일": r["hire_date"],
        "상태": r["status"],
        "퇴직일": r.get("retire_date") or "",
    }


def pick_label(r: dict) -> str:
    return f"{r['employee_no']} · {mask_name(r['name'])} · {r['organizations']['name']} · {r['status']}"


# ---------------------------------------------------------------------------
# 직무급·단계 (설계서 5.5)
# ---------------------------------------------------------------------------
def step_text(step) -> str:
    return f"{step}단계" if step else MISSING


def grade_text(r: dict) -> str:
    return f"{r.get('grade') or MISSING} · {step_text(r.get('step'))}"


def to_date(v) -> date | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:                       # 2월 29일
        return d.replace(year=d.year + years, day=28)


def dates_missing(r: dict) -> bool:
    """현 직무급·현 단계 적용일 중 하나라도 비었는지 (처음 채우면 '최초등록')."""
    return not r.get("grade_since") or not r.get("step_since")


def change_types_for(r: dict) -> list[str]:
    return ["최초등록"] if dates_missing(r) else [t for t in CHANGE_TYPES if t != "최초등록"]


def grade_map(grades: Iterable[dict]) -> dict[str, dict]:
    return {g["name"]: g for g in grades}


def review_lists(rows: Iterable[dict], today: date, grades: Iterable[dict] = DEFAULT_GRADES
                 ) -> tuple[list[dict], list[dict]]:
    """승급 검토 대상(현 단계 적용일 + 1년 ≤ 오늘)과 적용일 미입력 (재직자만). 표시만 하고 바꾸지 않는다."""
    gm = grade_map(grades)
    due, missing = [], []
    for r in rows:
        if r.get("status") != "재직":
            continue
        if dates_missing(r) or not r.get("grade"):
            empty = [n for n, k in (("현 직무급 적용일", "grade_since"), ("현 단계 적용일", "step_since")) if not r.get(k)]
            missing.append({"사번": r["employee_no"], "이름": mask_name(r["name"]), "기관": r["organizations"]["name"],
                            "직무급·단계": grade_text(r), "빈 항목": ", ".join(empty) or "직무급·단계"})
            continue
        since = to_date(r["step_since"])
        if add_years(since, 1) <= today:
            top = gm.get(r["grade"], {}).get("max_step")
            note = "최고 단계 (승진 검토)" if top and r["step"] >= top else ""
            due.append({"사번": r["employee_no"], "이름": mask_name(r["name"]), "기관": r["organizations"]["name"],
                        "직무급·단계": grade_text(r), "현 단계 적용일": since.isoformat(),
                        "경과": f"{(today - since).days // 365}년 {((today - since).days % 365) // 30}개월",
                        "비고": note})
    return due, missing


def grade_problems(current: dict, change_type: str | None, to_grade: str | None, to_step: int | None,
                   effective: date | None, reason: str | None, grade_since: date | None,
                   grades: Iterable[dict] = DEFAULT_GRADES, today: date | None = None) -> list[str]:
    """직무급·단계 변경 입력 검사 (DB 함수 change_employee_grade 와 같은 규칙)."""
    today = today or date.today()
    gm = grade_map(grades)
    problems: list[str] = []
    if current.get("status") != "재직":
        return ["재직 중인 직원만 바꿀 수 있습니다."]
    if change_type not in change_types_for(current):
        return ["적용일이 비어 있으면 '최초등록'만 할 수 있습니다." if dates_missing(current)
                else "변경 유형을 선택하세요."]
    if not reason:
        problems.append("사유를 선택하세요.")
    elif reason not in REASONS[change_type]:
        problems.append(f"{change_type}에 맞는 사유를 선택하세요.")
    hire = to_date(current["hire_date"])
    if effective is None:
        problems.append("적용일을 입력하세요.")
    elif effective < hire:
        problems.append(f"적용일은 입사일({hire.isoformat()}) 이후여야 합니다.")
    elif effective > today + timedelta(days=366):
        problems.append("적용일은 오늘부터 1년 안이어야 합니다.")
    if change_type == "승급보류":
        step_since = to_date(current.get("step_since"))
        if effective and step_since and effective < step_since:
            problems.append(f"승급보류 적용일은 현 단계 적용일({step_since.isoformat()}) 이후여야 합니다.")
        return problems

    g = gm.get(to_grade or "")
    if g is None:
        problems.append("직무급을 선택하세요.")
        return problems
    if not to_step or not 1 <= int(to_step) <= g["max_step"]:
        problems.append(f"{to_grade} 직무급의 단계는 1~{g['max_step']}입니다.")
        return problems
    cur_grade, cur_step = current.get("grade"), current.get("step")
    if change_type == "최초등록":
        if grade_since is None:
            problems.append("현 직무급 적용일을 입력하세요.")
        elif grade_since < hire or (effective and grade_since > effective):
            problems.append("현 직무급 적용일은 입사일 이후, 현 단계 적용일 이전이어야 합니다.")
    elif change_type == "정기승급":
        if to_grade != cur_grade:
            problems.append("정기승급은 직무급을 바꾸지 않습니다. 직무급을 바꾸려면 '승진' 또는 '조정'을 고르세요.")
        elif int(to_step) <= (cur_step or 0):
            problems.append(f"정기승급은 현재 단계({cur_step})보다 높은 단계로만 바꿀 수 있습니다.")
        step_since = to_date(current.get("step_since"))
        if effective and step_since and effective <= step_since:
            problems.append(f"적용일은 현 단계 적용일({step_since.isoformat()}) 이후여야 합니다.")
    elif change_type == "승진":
        cur = gm.get(cur_grade or "")
        if cur and g["sort_order"] <= cur["sort_order"]:
            problems.append(f"승진은 현재({cur_grade})보다 높은 직무급으로만 할 수 있습니다.")
        grade_since_cur = to_date(current.get("grade_since"))
        if effective and grade_since_cur and effective <= grade_since_cur:
            problems.append(f"적용일은 현 직무급 적용일({grade_since_cur.isoformat()}) 이후여야 합니다.")
    elif change_type == "조정":
        if to_grade == cur_grade and int(to_step) == cur_step:
            problems.append("조정할 직무급이나 단계가 현재와 같습니다.")
    return problems


def default_step(current: dict, change_type: str, max_step: int = 10) -> int:
    """입력 칸 기본값: 정기승급은 현재 + 1, 승진은 1, 그 외는 현재 단계."""
    cur = int(current.get("step") or 1)
    if change_type == "정기승급":
        return min(cur + 1, max_step)
    if change_type == "승진":
        return 1
    return cur


def history_rows(history: Iterable[dict], me: str | None = None, for_admin: bool = True) -> list[dict]:
    """이력 표 (적용일 최신순). 처리자는 관리자 화면에만, 계정 id 대신 '나'/'관리자'로 표시."""
    rows = sorted(history, key=lambda h: (str(h["effective_date"]), h.get("id") or 0), reverse=True)
    out = []
    for h in rows:
        grade = h.get("to_grade") or MISSING
        if h.get("from_grade") and h.get("from_grade") != h.get("to_grade"):
            grade = f"{h['from_grade']} → {grade}"
        step = step_text(h.get("to_step"))
        if h.get("from_step") and h.get("from_step") != h.get("to_step"):
            step = f"{step_text(h['from_step'])} → {step}"
        row = {"적용일": str(h["effective_date"]), "변경 유형": h["change_type"], "직무급": grade, "단계": step,
               "사유": h["reason_code"]}
        if for_admin:
            row["처리자"] = "나" if me and h.get("processed_by") == me else "관리자"
            row["처리 일시"] = str(h.get("processed_at") or "")[:16].replace("T", " ")
        out.append(row)
    return out
