"""휴가·복무 신청 표시·집계 도우미 (설계서 5.2.7, 5.2.8). 화면 코드와 분리한 순수 함수.

모든 신청 유형(연가·법정/약정휴가·특별휴가·병가·공가·육아시간·출장·교육·기타)은
같은 신청 테이블(leave_requests)을 쓰고, 유형별 규칙은 request_types 기준표에서 온다.
사용 단위: 종일·반가(오전/오후)·시간 단위. 신청 한 건은 일(days) 또는 시간(hours) 중 하나로 기록되며,
시간 단위 연차는 hours 와 함께 일 환산값(days = 시간 / 8)도 저장된다.
허용 여부의 최종 판단은 DB 트리거·RLS 가 한다.
"""

from __future__ import annotations

from decimal import Decimal

from core import rules

HOURS_PER_DAY = rules.HOURS_PER_DAY

STATUS_LABEL = {
    "신청": "승인대기",
    "승인": "승인",
    "반려": "반려",
    "취소": "취소(승인 전)",
    "취소요청": "취소요청",
    "승인취소": "승인취소",
}
STATUS_ICON = {
    "신청": "🕓", "승인": "✅", "반려": "⛔", "취소": "↩️", "취소요청": "⏳", "승인취소": "↩️",
}
CERT_TYPES = ("재직증명서", "경력증명서")
CERT_STATUS_LABEL = {"신청": "발급 대기", "발급": "발급 완료", "반려": "반려", "취소": "취소"}
# 사용량에 넣는 상태: 승인(취소요청은 아직 승인 유지) / 대기
USED = rules.ACTIVE_USE_STATUSES
PENDING = ("신청",)
CATEGORIES = ("연가", "법정·약정휴가", "특별휴가", "병가", "공가", "육아시간", "출장", "교육", "기타")


def status_text(status: str) -> str:
    return f"{STATUS_ICON.get(status, '')} {STATUS_LABEL.get(status, status)}".strip()


def num(v) -> str:
    d = v if isinstance(v, Decimal) else Decimal(str(v or 0))
    text = f"{d.normalize():f}"
    return "0" if text in ("-0", "") else text


def days_text(v) -> str:
    """일수를 '14일 6시간' 처럼 (1일 = 8시간). 시간 단위 연차 잔여 표시용."""
    d = v if isinstance(v, Decimal) else Decimal(str(v or 0))
    sign = "-" if d < 0 else ""
    d = abs(d)
    whole = int(d)
    hours = (d - whole) * HOURS_PER_DAY
    if hours == 0:
        return f"{sign}{whole}일"
    return f"{sign}{whole}일 {num(hours)}시간" if whole else f"{sign}{num(hours)}시간"


def is_hourly(r: dict) -> bool:
    return bool(r.get("hours")) and Decimal(str(r["hours"])) > 0


def amount(r: dict, unit: str | None = None) -> str:
    """신청 한 건의 사용량: '2시간 (조퇴)', '0.5일 (오전 반가)', '3일'. unit 인자는 이전 호출 호환용."""
    if is_hourly(r):
        text = f"{num(r['hours'])}시간"
        if r.get("time_kind"):
            text += f" ({r['time_kind']})"
        if r.get("days") and Decimal(str(r["days"])) > 0:
            text += f" · {num(r['days'])}일 차감"
        return text
    text = f"{num(r.get('days'))}일"
    if r.get("half_day"):
        text += f" ({r['half_day']} 반가)"
    return text


def period(r: dict) -> str:
    s, e = r["start_date"], r["end_date"]
    text = s if s == e else f"{s} ~ {e}"
    if r.get("start_time") and r.get("end_time"):
        text += f" {str(r['start_time'])[:5]}~{str(r['end_time'])[:5]}"
    return text


def as_days(r: dict) -> Decimal:
    """일 환산 사용량 (시간 단위는 8시간 = 1일). 연 한도 비교용."""
    if is_hourly(r):
        return Decimal(str(r["hours"])) / HOURS_PER_DAY
    return Decimal(str(r.get("days") or 0))


def split_amount(r: dict) -> tuple[Decimal, Decimal]:
    """(일, 시간) — 일 단위 신청은 일에, 시간 단위 신청은 시간에 더한다."""
    if is_hourly(r):
        return Decimal(0), Decimal(str(r["hours"]))
    return Decimal(str(r.get("days") or 0)), Decimal(0)


def amount_value(r: dict, unit: str | None = None) -> Decimal:
    """일 환산 사용량 (연 한도·잔여 비교용). unit 인자는 이전 호출 호환용."""
    return as_days(r)


def usage_by_type(requests: list[dict], types: list[dict]) -> list[dict]:
    """유형별 사용(승인·취소요청)·대기(신청)를 일·시간으로 나눠 보이고, 연 한도(일)와 남은 한도를 계산한다."""
    out = []
    for t in types:
        mine = [r for r in requests if r.get("request_type") == t["code"]]
        used = [r for r in mine if r["status"] in USED]
        pend = [r for r in mine if r["status"] in PENDING]
        limit = Decimal(str(t["yearly_limit"])) if t.get("yearly_limit") is not None else None
        if not mine and limit is None:
            continue
        used_d = sum((split_amount(r)[0] for r in used), Decimal(0))
        used_h = sum((split_amount(r)[1] for r in used), Decimal(0))
        conv = sum((as_days(r) for r in used + pend), Decimal(0))
        out.append({
            "분류": t["category"], "유형": t["code"],
            "사용(일)": float(used_d), "사용(시간)": float(used_h),
            "대기": len(pend), "건수": len(used),
            "연 한도(일)": float(limit) if limit is not None else None,
            "남은 한도(일)": float(limit - conv) if limit is not None else None,
        })
    return out


def category_totals(requests: list[dict], types_by_code: dict[str, dict]) -> dict[str, tuple[Decimal, Decimal]]:
    """분류별 (일, 시간) 사용량 합계 (승인·취소요청만)."""
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    for r in requests:
        t = types_by_code.get(r.get("request_type"))
        if not t or r["status"] not in USED:
            continue
        d, h = split_amount(r)
        od, oh = totals.get(t["category"], (Decimal(0), Decimal(0)))
        totals[t["category"]] = (od + d, oh + h)
    return totals


def type_totals(requests: list[dict], code: str) -> tuple[Decimal, Decimal]:
    """유형 한 가지의 (일, 시간) 사용량 (승인·취소요청)."""
    d = h = Decimal(0)
    for r in requests:
        if r.get("request_type") == code and r["status"] in USED:
            a, b = split_amount(r)
            d, h = d + a, h + b
    return d, h


def modes_for(t: dict) -> list[str]:
    """유형이 허용하는 사용 단위 선택지."""
    half = "반가" if t["category"] not in ("출장", "교육") else "반일"
    modes = []
    if t.get("allow_full_day", True):
        modes.append("종일")
    if t.get("allow_half_day"):
        modes += [f"오전 {half}", f"오후 {half}"]
    if t.get("allow_hours"):
        modes.append("시간 단위")
    return modes
