"""직원관리 화면 도우미 (설계서 4.3, 4.4, 6.3, 7.4). 화면 코드와 분리한 순수 함수.

- 조회·수정·퇴직의 최종 판단은 DB(RLS has_scope(인사복무)·트리거·제약조건)가 한다.
- 화면에서 바꾸는 항목은 이름·직종·퇴직(퇴직일)뿐이다. 전보·사번·계정 연결은 시스템 관리자 전용이며
  (DB 트리거 guard_employee_change) 이 화면에서 다루지 않는다. 입사일은 연가 발생 근거라 바꾸지 않는다.
- 목록은 이름을 가리고(홍*동), 상세는 권한자만 전체 표시하며 조회를 로그기록에 남긴다 (설계서 7.4·7.5).
- 직무급·단계·적용일은 DB 함수 change_employee_grade 로만 바뀌고 이력이 1건 추가된다 (설계서 5.5, sql/06_grades.sql).
  단계는 자동으로 올리지 않는다. '승급 검토 대상'은 표시만 한다. 아래 검사는 화면 안내용이고 최종 판단은 DB 가 한다.
- 승급 주기 (sql/07_step_rules.sql): 다음 승급 가능일 = max(현 단계 적용일 + 승급 주기,
  마지막 승급보류 적용일 + 보류 후 재검토 주기). 보류는 현 단계 적용일 이후 것만 센다. 주기는 job_grades 기준표 값.
- 평가 등급(S·A·B·C·D)은 민감 인사정보다. 본인과 관리 범위의 '인사복무' 관리자만 보며, 시스템 관리자도 개인별
  등급은 보지 않는다. 점수·평가 내용은 다루지 않는다.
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
    "정기승급": ("근속 3년 충족",),
    "승급보류": ("평가결과", "징계", "휴직", "기타 보류 사유"),
    "승진": ("승진 결정",),
    "조정": ("입력 오류 정정", "규정 변경", "기타"),
}
CHANGE_HELP = {
    "최초등록": "비어 있는 적용일을 처음 채웁니다. 직무급·단계도 함께 확인해 입력합니다.",
    "정기승급": "같은 직무급에서 한 단계 올립니다. 다음 승급 가능일 이후만 가능하며, 그 전에 바꿔야 하는 예외는 "
                "'조정'으로 처리합니다. 현 단계 적용일이 적용일로 바뀝니다.",
    "승급보류": "단계를 그대로 두고 보류 이력만 남깁니다. 적용일도 바뀌지 않습니다.",
    "승진": "더 높은 직무급으로 바꿉니다. 현 직무급·현 단계 적용일이 모두 적용일로 바뀝니다.",
    "조정": "잘못 입력된 직무급·단계를 바로잡습니다. 바뀐 항목의 적용일이 적용일로 바뀝니다.",
}
DEFAULT_GRADES = [{"name": n, "sort_order": i, "max_step": 10, "step_interval_years": 3, "hold_review_years": 1}
                  for i, n in enumerate(("사원", "대리", "팀장", "부장"), start=1)]
RATINGS = ("S", "A", "B", "C", "D")
MISSING = "미입력"
# 규정 변경 전 이력의 사유 (DB 제약에는 남아 기존 이력을 보존하지만 새로 저장할 때는 쓸 수 없다)
LEGACY_REASONS = {"근속 1년 충족": "근속 1년 충족(구 규정)"}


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


def _years_of(g: dict | None, key: str, default: int) -> int:
    return int((g or {}).get(key) or default)


def rule_text(grades: Iterable[dict] = DEFAULT_GRADES) -> str:
    """안내 문구용 승급 주기 (기준표 값). 모든 직무급이 같으면 '3년·1년', 다르면 직무급별."""
    grades = list(grades)
    pairs = {(_years_of(g, "step_interval_years", 3), _years_of(g, "hold_review_years", 1)) for g in grades}
    if len(pairs) == 1:
        step_y, hold_y = pairs.pop()
        return f"현 단계 적용일로부터 만 {step_y}년, 승급보류 후에는 보류 적용일로부터 {hold_y}년"
    each = ", ".join(f"{g['name']} {_years_of(g, 'step_interval_years', 3)}년" for g in grades)
    holds = ", ".join(f"{g['name']} {_years_of(g, 'hold_review_years', 1)}년" for g in grades)
    return f"현 단계 적용일로부터 만 ({each}), 승급보류 후에는 보류 적용일로부터 ({holds})"


def last_hold(row: dict, holds: Iterable) -> date | None:
    """현 단계 적용일 이후(같은 날 포함)의 마지막 승급보류 적용일. holds 는 이력 행 또는 날짜."""
    since = to_date(row.get("step_since"))
    if since is None:
        return None
    days = []
    for h in holds or []:
        if isinstance(h, dict):
            if h.get("change_type", "승급보류") != "승급보류" or h.get("cancelled_at"):
                continue                                   # 정정 취소된 보류는 세지 않는다
            h = h.get("effective_date")
        d = to_date(h)
        if d and d >= since:
            days.append(d)
    return max(days) if days else None


def next_step_date(row: dict, holds: Iterable = (), grades: Iterable[dict] = DEFAULT_GRADES) -> date | None:
    """다음 승급 가능일 (sql app.next_step_date 와 같은 계산). 현 단계 적용일이 비면 None."""
    since = to_date(row.get("step_since"))
    if since is None:
        return None
    g = grade_map(grades).get(row.get("grade") or "")
    base = add_years(since, _years_of(g, "step_interval_years", 3))
    hold = last_hold(row, holds)
    if hold:
        base = max(base, add_years(hold, _years_of(g, "hold_review_years", 1)))
    return base


def next_step_text(row: dict, holds: Iterable = (), grades: Iterable[dict] = DEFAULT_GRADES) -> str:
    d = next_step_date(row, holds, grades)
    return d.isoformat() if d else "적용일 미입력"


def review_lists(rows: Iterable[dict], today: date, grades: Iterable[dict] = DEFAULT_GRADES,
                 holds: dict | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """(승급 검토 대상, 보류 후 재검토, 적용일 미입력). 재직자만, 표시만 하고 바꾸지 않는다.

    검토 대상 = 다음 승급 가능일이 지난(오늘 포함) 직원. 그중 승급보류 이력이 있어 보류 후 재검토 주기로
    가능일이 정해진 직원은 '보류 후 재검토'로 따로 보여 준다. holds = {직원 id: [보류 적용일, …]}.
    """
    grades = list(grades)
    gm = grade_map(grades)
    holds = holds or {}
    due, rereview, missing = [], [], []
    for r in rows:
        if r.get("status") != "재직":
            continue
        if dates_missing(r) or not r.get("grade"):
            empty = [n for n, k in (("현 직무급 적용일", "grade_since"), ("현 단계 적용일", "step_since")) if not r.get(k)]
            missing.append({"사번": r["employee_no"], "이름": mask_name(r["name"]), "기관": r["organizations"]["name"],
                            "직무급·단계": grade_text(r), "빈 항목": ", ".join(empty) or "직무급·단계"})
            continue
        nxt = next_step_date(r, holds.get(r["id"], ()), grades)
        if nxt is None or nxt > today:
            continue
        top = gm.get(r["grade"], {}).get("max_step")
        row = {"사번": r["employee_no"], "이름": mask_name(r["name"]), "기관": r["organizations"]["name"],
               "직무급·단계": grade_text(r), "현 단계 적용일": str(r["step_since"])[:10],
               "다음 승급 가능일": nxt.isoformat(),
               "비고": "최고 단계 (승진 검토)" if top and r["step"] >= top else ""}
        hold = last_hold(r, holds.get(r["id"], ()))
        if hold:
            rereview.append({**row, "마지막 보류": hold.isoformat()})
        else:
            due.append(row)
    return due, rereview, missing


def grade_problems(current: dict, change_type: str | None, to_grade: str | None, to_step: int | None,
                   effective: date | None, reason: str | None, grade_since: date | None,
                   grades: Iterable[dict] = DEFAULT_GRADES, today: date | None = None,
                   next_date: date | None = None) -> list[str]:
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
        elif int(to_step) != (cur_step or 0) + 1:
            problems.append(f"정기승급은 한 단계({cur_step} → {(cur_step or 0) + 1})씩만 올릴 수 있습니다. "
                            "그 밖의 변경은 '조정'으로 처리하세요.")
        if effective and next_date and effective < next_date:
            problems.append(f"다음 승급 가능일({next_date.isoformat()}) 이후에 정기승급할 수 있습니다.")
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


def strike(text: str) -> str:
    """표 안에서 줄 긋기 (정정 취소된 이력). 글자마다 취소선 결합 문자를 붙인다."""
    return "".join(ch + "̶" for ch in str(text)) if text else text


def reason_label(code: str) -> str:
    """이력 표의 사유 표시. 구 규정 사유는 '(구 규정)'을 붙인다."""
    return LEGACY_REASONS.get(code, code)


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
               "사유": reason_label(h["reason_code"])}
        if for_admin:
            row["처리자"] = "나" if me and h.get("processed_by") == me else "관리자"
            row["처리 일시"] = str(h.get("processed_at") or "")[:16].replace("T", " ")
        if h.get("cancelled_at"):                            # 정정 취소: 지우지 않고 줄 그어 보여 준다
            row = {k: strike(v) for k, v in row.items()}
            row["상태"] = f"정정 취소 ({str(h['cancelled_at'])[:10]}" + (f", {h['cancel_reason']})" if h.get("cancel_reason") else ")")
        else:
            row["상태"] = "유효"
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# 평가 등급 (S·A·B·C·D만, 점수·내용 없음)
# ---------------------------------------------------------------------------
def rating_problems(year: int | None, rating: str | None, today: date | None = None) -> list[str]:
    today = today or date.today()
    problems = []
    if not year or not 2000 <= int(year) <= today.year:
        problems.append("평가 연도를 선택하세요.")
    if rating not in RATINGS:
        problems.append("등급을 선택하세요 (S·A·B·C·D).")
    return problems


def rating_for(evaluations: Iterable[dict], year: int) -> str | None:
    for e in evaluations:
        if int(e["eval_year"]) == int(year):
            return e["rating"]
    return None


def hold_eval_year(effective: date | None, today: date | None = None) -> int:
    """승급보류(평가결과)의 근거가 되는 평가 연도 = 적용일 전년도."""
    return (effective or today or date.today()).year - 1


def rating_rows(evaluations: Iterable[dict], me: str | None = None, for_admin: bool = True) -> list[dict]:
    out = []
    for e in sorted(evaluations, key=lambda e: int(e["eval_year"]), reverse=True):
        row = {"평가 연도": f"{e['eval_year']}년", "등급": e["rating"]}
        if for_admin:
            row["입력자"] = "나" if me and e.get("entered_by") == me else "관리자"
            row["입력 일시"] = str(e.get("entered_at") or "")[:16].replace("T", " ")
        out.append(row)
    return out
