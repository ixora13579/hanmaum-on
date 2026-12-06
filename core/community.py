"""공개 커뮤니티 화면 도우미 (설계서 2장 노사관계, 4.3, 5.3, 6.2, 7.4). 화면 코드와 분리한 순수 함수.

- 누가 무엇을 할 수 있는지의 최종 판단은 DB(RLS·트리거)가 한다. 여기 함수는 화면 안내용이다.
- 직원 화면에는 다른 직원의 이름·회원 명단·회원 수를 보이지 않는다 (작성자는 '나' / '직원'으로만 표시).
- 글 본문은 누구나 쓸 수 있으므로 마크다운으로 해석하지 않는다. 본문 속 http 링크나 외부 이미지로
  https 제한·이동 안내를 우회하지 못하게 평문으로 바꿔 보여 준다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

MAX_NAME = 50
MAX_TITLE = 200
MAX_BODY = 5000
MAX_LINK = 500

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~=$:])")


def plain(text: str | None) -> str:
    """마크다운·HTML 로 해석되지 않는 평문 (줄바꿈은 유지)."""
    escaped = _MD_SPECIAL.sub(r"\\\1", text or "")
    return "  \n".join(escaped.splitlines())


def link_problem(url: str | None) -> str | None:
    """외부 링크 검사 (설계서 5.3·7.4: https 만). 문제가 없으면 None."""
    url = (url or "").strip()
    if not url:
        return None
    if len(url) > MAX_LINK:
        return f"링크는 {MAX_LINK}자 이하로 입력하세요."
    if not url.startswith("https://") or len(url) <= len("https://"):
        return "외부 링크는 https:// 로 시작해야 합니다."
    if re.search(r"\s", url):
        return "링크에 공백이 있으면 안 됩니다."
    return None


def post_problems(title: str, body: str, link: str | None) -> list[str]:
    problems = []
    if not (title or "").strip():
        problems.append("제목을 입력하세요.")
    elif len(title.strip()) > MAX_TITLE:
        problems.append(f"제목은 {MAX_TITLE}자 이하로 입력하세요.")
    if len(body or "") > MAX_BODY:
        problems.append(f"본문은 {MAX_BODY}자 이하로 입력하세요.")
    lp = link_problem(link)
    if lp:
        problems.append(lp)
    return problems


def community_problems(name: str) -> list[str]:
    name = (name or "").strip()
    if not name:
        return ["커뮤니티 이름을 입력하세요."]
    if len(name) > MAX_NAME:
        return [f"이름은 {MAX_NAME}자 이하로 입력하세요."]
    return []


def scope_choices(orgs: Iterable[dict], my_org_path: str | None) -> list[tuple[int | None, str]]:
    """개설 시 공개 범위 선택지: 전체 + 내 소속 기관과 그 상위 기관(하위 기관 포함 공개).

    DB 는 공개 범위 기관의 하위 기관 직원에게 보여 준다(app.community_in_my_scope).
    """
    choices: list[tuple[int | None, str]] = [(None, "전체 기관")]
    if not my_org_path:
        return choices
    mine = [o for o in orgs if my_org_path == o["path"] or my_org_path.startswith(o["path"] + ".")]
    for o in sorted(mine, key=lambda o: o["path"].count("."), reverse=True):
        choices.append((o["id"], f"{o['name']} (하위 기관 포함)"))
    return choices


def scope_label(scope_org_id: int | None, org_names: dict[int, str]) -> str:
    if scope_org_id is None:
        return "전체 기관"
    return f"{org_names.get(scope_org_id, '기관')} (하위 기관 포함)"


def author_label(author_id: str | None, my_uid: str | None) -> str:
    """작성자 표시: 본인이면 '나', 아니면 '직원' (동료 이름 비노출, 설계서 7.4)."""
    return "나" if author_id and author_id == my_uid else "직원"


def can_moderate(is_owner: bool, is_system_admin: bool) -> bool:
    """숨김 처리 권한 (설계서 6.3: 공개 커뮤니티는 운영자·시스템 관리자)."""
    return is_owner or is_system_admin


def sort_posts(posts: list[dict]) -> list[dict]:
    """상단 고정 먼저, 그다음 최신 글."""
    newest_first = sorted(posts, key=lambda p: p.get("created_at") or "", reverse=True)
    return sorted(newest_first, key=lambda p: not p.get("pinned"))     # 안정 정렬: 고정 글이 위로


# ---------------------------------------------------------------------------
# 비공개 커뮤니티 가입 절차·운영자 관리 (sql/11_community_admin.sql)
# ---------------------------------------------------------------------------
def membership(c: dict, members: dict, my_uid: str | None) -> str | None:
    """내 상태: '운영' / '가입'(승인 회원) / '신청'(승인 대기) / None."""
    if my_uid and c.get("owner_id") == my_uid:
        return "운영"
    m = members.get(c["id"])
    if not m:
        return None
    return "가입" if m.get("status") == "승인" else "신청"


def can_view_posts(c: dict, state: str | None) -> bool:
    """글을 보여 줄지: 공개는 그대로(공개 범위는 RLS), 비공개는 운영자·승인 회원만."""
    return not c.get("is_private") or state in ("운영", "가입")


def list_label(c: dict, state: str | None) -> str:
    tags = (["비공개"] if c.get("is_private") else []) + ([{"운영": "운영", "가입": "가입", "신청": "가입 신청 중"}[state]]
                                                         if state else [])
    return c["name"] + (f" · {', '.join(tags)}" if tags else "")


def edit_values(c: dict, name: str, description: str, is_private: bool) -> dict:
    """운영자 수정: 바뀐 항목만 (이름·설명·공개 여부)."""
    new = {"name": (name or "").strip(), "description": (description or "").strip() or None, "is_private": bool(is_private)}
    return {k: v for k, v in new.items() if v != c.get(k)}


# ---------------------------------------------------------------------------
# 운영자 메뉴: 가입자 현황 (운영자에게만. sql/12_community_member_org.sql)
# ---------------------------------------------------------------------------
def member_summary(people: Iterable[dict]) -> dict:
    """승인 회원 수(운영자 포함), 가입 신청 수, 기관별 승인 회원 수."""
    people = list(people)
    approved = [m for m in people if m.get("status") == "승인"]
    by_org: dict[str, int] = {}
    for m in approved:
        name = m.get("org_name") or "소속 정보 없음"
        by_org[name] = by_org.get(name, 0) + 1
    return {"approved": len(approved), "pending": sum(1 for m in people if m.get("status") == "신청"),
            "by_org": dict(sorted(by_org.items(), key=lambda kv: (-kv[1], kv[0])))}


def member_rows(people: Iterable[dict]) -> list[dict]:
    """가입자 현황 표: 가린 이름·소속 기관·역할·상태·가입일(한국 시간)."""
    from core.ui import fmt_kst

    return [{"이름": m.get("masked_name") or "이름 비공개", "소속 기관": m.get("org_name") or "-",
             "역할": m.get("role"), "상태": m.get("status"), "가입일": fmt_kst(m.get("joined_at"))}
            for m in people]
