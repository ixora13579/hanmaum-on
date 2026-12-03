"""연가·복무 업무 규칙 (설계서 5.2 ~ 5.2.6).

화면·DB·네트워크와 분리된 순수 계산 모듈이다 (설계서 11.2 이식성 지침 2).
입사일·퇴직일·휴직·근무형태·거래 이력·기준일·규칙값만으로 결정론적으로 계산한다.

- 공휴일은 호출자가 넘겨준 날짜 집합으로만 판단한다 (DB holidays 테이블·특일 API 값을 앱이 전달).
- 일수는 Decimal 로 다루며 0.5일(반차) 단위만 허용한다.
- 코드 값은 sql/01_tables.sql 의 CHECK 제약과 같다 (거래 유형·상태값 등).
- 법정 요건 충족이나 지급의무 면제는 자동 확정하지 않는다. 담당자가 판단한 값을 입력으로 받는다 (5.2.2).
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import ROUND_DOWN, Decimal, InvalidOperation

# =============================================================================
# 예외
# =============================================================================


class LeaveRuleError(ValueError):
    """연가 규칙 위반의 공통 부모."""


class InvalidInput(LeaveRuleError):
    """입력값 자체가 잘못됨 (기간 역전, 0.5일 단위 아님, 재직 기간 밖 등)."""


class InvalidTransaction(LeaveRuleError):
    """거래 부호 불일치, 필수 사유 누락 등."""


class InsufficientLeave(LeaveRuleError):
    """잔여(신청 가능) 일수 초과."""


class InvalidTransition(LeaveRuleError):
    """허용되지 않는 상태 변경."""


# =============================================================================
# 규칙값·입력 모델
# =============================================================================

MON_FRI = frozenset({0, 1, 2, 3, 4})  # date.weekday(): 월=0 … 일=6
HALF = Decimal("0.5")
# 일수 최소 단위: 1시간 = 1/8일 (시간 단위 연차, 근로조건 기준표 hours_per_day = 8)
HOURS_PER_DAY = 8
DAY_UNIT = Decimal(1) / HOURS_PER_DAY


@dataclass(frozen=True)
class LeaveRules:
    """근로조건 기준표(work_rules)에 해당하는 설정값. 기본값은 근로기준법 제60조 기준."""

    base: str = "입사일"                       # '입사일' | '회계연도' (5.2 기준일)
    fiscal_year_start: tuple[int, int] = (1, 1)  # 회계연도 시작 (월, 일)
    public_holiday_off: bool = True             # 공휴일을 휴무일로 보고 차감에서 제외할지
    attendance_threshold: Decimal = Decimal("0.8")
    first_year_max: int = 11                    # 1년 미만 월 단위 발생 한도
    base_days: int = 15                         # 1년 이상 기본 일수
    max_days: int = 25                          # 가산 포함 한도

    def __post_init__(self):
        if self.base not in ("입사일", "회계연도"):
            raise InvalidInput(f"연차 기준일 방식은 '입사일' 또는 '회계연도'여야 합니다: {self.base}")


@dataclass(frozen=True)
class Absence:
    """휴직 등 근무하지 않은 기간. 출근 간주 여부는 기관 규칙에 따라 담당자가 지정한다."""

    start: date
    end: date
    reason: str = "휴직"
    counts_as_attendance: bool = False   # 예: 법령상 출근으로 보는 휴가·휴직

    def __post_init__(self):
        if self.end < self.start:
            raise InvalidInput(f"휴직 종료일({self.end})이 시작일({self.start})보다 빠릅니다")

    def covers(self, d: date) -> bool:
        return self.start <= d <= self.end


@dataclass(frozen=True)
class WorkPattern:
    """근무형태(소정근로일). effective_from 부터 다음 패턴 전까지 적용 (5.2.5)."""

    effective_from: date
    workdays: frozenset[int] = MON_FRI

    def __post_init__(self):
        if not self.workdays or not self.workdays <= set(range(7)):
            raise InvalidInput("소정근로일은 0(월)~6(일) 중 하루 이상이어야 합니다")


@dataclass(frozen=True)
class EmployeeProfile:
    """연가 계산에 필요한 직원 정보 (민감정보 없음)."""

    hire_date: date
    retire_date: date | None = None
    absences: tuple[Absence, ...] = ()
    work_patterns: tuple[WorkPattern, ...] = ()

    def __post_init__(self):
        if self.retire_date is not None and self.retire_date < self.hire_date:
            raise InvalidInput("퇴직일이 입사일보다 빠릅니다")
        # 패턴은 시작일 순으로 정렬해 보관
        object.__setattr__(
            self, "work_patterns", tuple(sorted(self.work_patterns, key=lambda p: p.effective_from))
        )

    def is_employed(self, d: date) -> bool:
        return self.hire_date <= d and (self.retire_date is None or d <= self.retire_date)

    def absence_on(self, d: date) -> Absence | None:
        return next((a for a in self.absences if a.covers(d)), None)

    def workdays_on(self, d: date) -> frozenset[int]:
        current = MON_FRI
        for p in self.work_patterns:
            if p.effective_from <= d:
                current = p.workdays
            else:
                break
        return current


# =============================================================================
# 날짜 도우미
# =============================================================================


def add_months(d: date, months: int) -> date:
    """월 더하기. 말일을 넘으면 그 달 말일로 맞춘다 (1/31 + 1개월 = 2/28)."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def completed_months(start: date, base: date) -> int:
    """start 부터 base 까지 채운 개월 수."""
    if base < start:
        return 0
    n = 0
    while add_months(start, n + 1) <= base:
        n += 1
    return n


def service_years(hire_date: date, base: date) -> int:
    """기준일 현재 계속근로 연수 (만 연수)."""
    if base < hire_date:
        return 0
    return completed_months(hire_date, base) // 12


def _days(start: date, end: date) -> Iterable[date]:
    for i in range((end - start).days + 1):
        yield start + timedelta(days=i)


def to_days(value) -> Decimal:
    """일수를 Decimal 로 바꾸고 1시간(0.125일) 단위인지 검사한다. 반차는 0.5, 시간 단위 연차는 0.125 배수."""
    try:
        d = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise InvalidInput(f"일수 형식이 올바르지 않습니다: {value!r}") from e
    if not d.is_finite() or (d / DAY_UNIT) != (d / DAY_UNIT).to_integral_value():
        raise InvalidInput(f"일수는 1시간(0.125일) 단위여야 합니다: {value!r}")
    return d


# =============================================================================
# 1. 연가 발생 (설계서 5.2, 근로기준법 제60조)
# =============================================================================


def is_scheduled_workday(profile: EmployeeProfile, d: date, holidays: frozenset[date] | set[date],
                         rules: LeaveRules = LeaveRules()) -> bool:
    """그 직원의 소정근로일인지 (재직·근무형태·공휴일 처리 반영, 휴직 여부는 보지 않음)."""
    if not profile.is_employed(d):
        return False
    if d.weekday() not in profile.workdays_on(d):
        return False
    if rules.public_holiday_off and d in holidays:
        return False
    return True


def attendance_rate(profile: EmployeeProfile, start: date, end: date,
                    holidays: Iterable[date] = (), rules: LeaveRules = LeaveRules()) -> Decimal:
    """기간 중 출근율 = (소정근로일 − 결근 간주 휴직일) / 소정근로일."""
    hol = frozenset(holidays)
    scheduled = absent = 0
    for d in _days(start, end):
        if not is_scheduled_workday(profile, d, hol, rules):
            continue
        scheduled += 1
        a = profile.absence_on(d)
        if a is not None and not a.counts_as_attendance:
            absent += 1
    if scheduled == 0:
        return Decimal(0)
    return Decimal(scheduled - absent) / Decimal(scheduled)


def _perfect_months(profile: EmployeeProfile, start: date, base: date) -> int:
    """start 부터 base 까지 채운 달 중 결근 간주 휴직이 없는(개근) 달 수."""
    n = 0
    for i in range(completed_months(start, base)):
        m_start, m_end = add_months(start, i), add_months(start, i + 1) - timedelta(days=1)
        if not any(
            not a.counts_as_attendance and a.start <= m_end and a.end >= m_start
            for a in profile.absences
        ):
            n += 1
    return n


def annual_leave_days(profile: EmployeeProfile, base_date: date,
                      holidays: Iterable[date] = (), rules: LeaveRules = LeaveRules()) -> int:
    """기준일 현재 발생 연차 일수.

    - 1년 미만: 1개월 개근 시 1일, 최대 11일
    - 1년 이상: 직전 1년 출근율 80% 이상이면 15일 (미만이면 그 1년의 개근 월수만큼)
    - 3년 이상: 최초 1년을 초과하는 계속근로 2년마다 1일 가산, 총 25일 한도
    """
    if base_date < profile.hire_date:
        raise InvalidInput(f"기준일({base_date})이 입사일({profile.hire_date})보다 빠릅니다")
    if profile.retire_date is not None and base_date > profile.retire_date:
        raise InvalidInput(f"퇴직일({profile.retire_date}) 이후에는 연차가 발생하지 않습니다")

    years = service_years(profile.hire_date, base_date)
    if years < 1:
        return min(_perfect_months(profile, profile.hire_date, base_date), rules.first_year_max)

    year_start = add_months(profile.hire_date, 12 * (years - 1))
    year_end = add_months(profile.hire_date, 12 * years) - timedelta(days=1)
    if attendance_rate(profile, year_start, year_end, holidays, rules) < rules.attendance_threshold:
        return min(_perfect_months(profile, year_start, year_end + timedelta(days=1)), rules.first_year_max)

    return min(rules.base_days + (years - 1) // 2, rules.max_days)


def grant_date_for_year(profile: EmployeeProfile, year: int, rules: LeaveRules = LeaveRules()) -> date:
    """그 해 연차 발생 기준일 (입사일 기준: 입사기념일 / 회계연도 기준: 회계연도 시작일)."""
    if rules.base == "회계연도":
        month, day = rules.fiscal_year_start
        return date(year, month, day)
    return add_months(profile.hire_date, 12 * (year - profile.hire_date.year))


def usage_period(profile: EmployeeProfile, year: int, rules: LeaveRules = LeaveRules()) -> tuple[date, date]:
    """그 해 발생 연차의 사용 기간 (발생일부터 1년)."""
    start = grant_date_for_year(profile, year, rules)
    return start, add_months(start, 12) - timedelta(days=1)


# =============================================================================
# 2. 사용일수 계산 (설계서 5.2 "사용일수", 5.2.1)
#    토·일·공휴일을 일괄 제외하지 않고 직원별 소정근로일과 공휴일 처리 규칙을 따른다.
# =============================================================================


def leave_year_of(start: date) -> int:
    """연차 연도 = 시작일의 연도 (sql/03_functions.sql 과 같은 규칙)."""
    return start.year


def count_leave_days(profile: EmployeeProfile, start: date, end: date,
                     holidays: Iterable[date] = (), rules: LeaveRules = LeaveRules(),
                     half_day: str | None = None) -> Decimal:
    """신청 기간의 차감 일수."""
    if end < start:
        raise InvalidInput(f"종료일({end})이 시작일({start})보다 빠릅니다")
    if half_day is not None and half_day not in ("오전", "오후"):
        raise InvalidInput("반차는 '오전' 또는 '오후'여야 합니다")
    if half_day is not None and start != end:
        raise InvalidInput("반차는 하루만 신청할 수 있습니다")
    for d in (start, end):
        if not profile.is_employed(d):
            raise InvalidInput(f"{d}은(는) 재직 기간이 아닙니다")
    for d in _days(start, end):
        a = profile.absence_on(d)
        if a is not None:
            raise InvalidInput(f"{d}은(는) {a.reason} 기간이라 연차를 신청할 수 없습니다")

    hol = frozenset(holidays)
    workdays = sum(1 for d in _days(start, end) if is_scheduled_workday(profile, d, hol, rules))
    if workdays == 0:
        raise InvalidInput("신청 기간에 차감할 근무일이 없습니다")
    return HALF if half_day else Decimal(workdays)


# =============================================================================
# 3. 연가 거래 이력 (설계서 5.2.1) — leave_transactions 와 같은 규칙
#    부호: 발생·이월·취소(+), 사용·소멸(−), 정정(±, 0 불가)
#    사유 필수: 정정·이월·소멸
# =============================================================================

TX_TYPES = ("발생", "사용", "취소", "이월", "소멸", "정정")
TX_POSITIVE = frozenset({"발생", "이월", "취소"})
TX_NEGATIVE = frozenset({"사용", "소멸"})
TX_REASON_REQUIRED = frozenset({"정정", "이월", "소멸"})


@dataclass(frozen=True)
class LeaveTransaction:
    transaction_type: str
    days: Decimal
    leave_year: int
    reason_code: str | None = None
    source_id: int | None = None
    transaction_date: date | None = None


def transaction_problems(tx: LeaveTransaction) -> list[str]:
    """거래의 규칙 위반 목록 (없으면 빈 목록). 화면에서 검증 결과로 보여 줄 때 사용."""
    problems = []
    if tx.transaction_type not in TX_TYPES:
        return [f"알 수 없는 거래 유형입니다: {tx.transaction_type}"]
    try:
        days = to_days(tx.days)
    except InvalidInput as e:
        return [str(e)]
    if tx.transaction_type in TX_POSITIVE and days <= 0:
        problems.append(f"'{tx.transaction_type}' 거래는 양수여야 합니다")
    if tx.transaction_type in TX_NEGATIVE and days >= 0:
        problems.append(f"'{tx.transaction_type}' 거래는 음수여야 합니다")
    if tx.transaction_type == "정정" and days == 0:
        problems.append("'정정' 거래는 0일 수 없습니다")
    if tx.transaction_type in TX_REASON_REQUIRED and not (tx.reason_code or "").strip():
        problems.append(f"'{tx.transaction_type}' 거래는 사유가 필요합니다")
    if not 2000 <= tx.leave_year <= 2100:
        problems.append(f"연차 연도가 올바르지 않습니다: {tx.leave_year}")
    return problems


def validate_transaction(tx: LeaveTransaction) -> LeaveTransaction:
    problems = transaction_problems(tx)
    if problems:
        raise InvalidTransaction("; ".join(problems))
    return tx


def make_transaction(transaction_type: str, days, leave_year: int, reason_code: str | None = None,
                     source_id: int | None = None, transaction_date: date | None = None) -> LeaveTransaction:
    """검증된 거래를 만든다."""
    return validate_transaction(
        LeaveTransaction(transaction_type, to_days(days), leave_year, reason_code, source_id, transaction_date)
    )


def remaining_days(transactions: Iterable[LeaveTransaction], leave_year: int) -> Decimal:
    """잔여일수 = 그 연도 거래 합계 (담당자가 덮어쓰지 않는다). 잘못된 거래가 있으면 예외."""
    total = Decimal(0)
    for tx in transactions:
        validate_transaction(tx)
        if tx.leave_year == leave_year:
            total += to_days(tx.days)
    return total


def available_days(transactions: Iterable[LeaveTransaction], leave_year: int, pending_days=0) -> Decimal:
    """신청 가능 일수 = 잔여일수 − 처리 대기('신청') 일수."""
    return remaining_days(transactions, leave_year) - to_days(pending_days)


def correction(days, leave_year: int, reason_code: str) -> LeaveTransaction:
    """정정 거래 (사유 필수). 과거 잔여일수를 덮어쓰지 않고 조정 거래로 남긴다."""
    return make_transaction("정정", days, leave_year, reason_code)


# =============================================================================
# 4. 연차 신청·상태 전이 (설계서 5.2 "상태") — sql/03_functions.sql 과 같은 규칙
# =============================================================================

REQUEST_STATUSES = ("신청", "승인", "반려", "취소", "취소요청", "승인취소")

# (현재, 다음) → (처리 주체, 사유 필수). sql/03_functions.sql guard_leave_request 와 같은 규칙 (설계서 5.2.7)
#   신청 → 취소     : 근로자 본인 (승인 전 취소)
#   승인 → 취소요청 : 근로자 본인 (승인 후 취소 요청, 사유 필수)
#   신청 → 승인/반려, 취소요청 → 승인취소/승인(취소요청 반려), 승인 → 승인취소 : 관할 관리자
TRANSITIONS: dict[tuple[str, str], tuple[str, bool]] = {
    ("신청", "취소"): ("owner", False),
    ("승인", "취소요청"): ("owner", True),
    ("신청", "승인"): ("approver", False),
    ("신청", "반려"): ("approver", True),
    ("취소요청", "승인취소"): ("approver", False),
    ("취소요청", "승인"): ("approver", True),
    ("승인", "승인취소"): ("approver", True),
}
# 연차 차감이 유지되는 상태 (취소요청은 아직 승인 상태)
ACTIVE_USE_STATUSES = ("승인", "취소요청")


def validate_leave_request(profile: EmployeeProfile, start: date, end: date,
                           transactions: Iterable[LeaveTransaction], pending_days=0,
                           holidays: Iterable[date] = (), rules: LeaveRules = LeaveRules(),
                           half_day: str | None = None) -> Decimal:
    """신청을 검증하고 차감 일수를 돌려준다. 잔여일수보다 많으면 InsufficientLeave."""
    days = count_leave_days(profile, start, end, holidays, rules, half_day)
    avail = available_days(transactions, leave_year_of(start), pending_days)
    if days > avail:
        raise InsufficientLeave(f"잔여 연차(신청 가능 {avail}일)보다 많이 신청할 수 없습니다 (신청 {days}일)")
    return days


def next_request_status(current: str, new: str, *, is_owner: bool, is_approver: bool,
                        reason: str | None = None) -> str:
    """허용되는 상태 전이인지 검사한다 (TRANSITIONS). 본인 신청은 본인이 처리(승인 등)할 수 없다."""
    if current not in REQUEST_STATUSES or new not in REQUEST_STATUSES:
        raise InvalidInput(f"알 수 없는 상태입니다: {current} → {new}")
    rule = TRANSITIONS.get((current, new))
    if rule is None:
        raise InvalidTransition(f"허용되지 않는 상태 변경입니다 ({current} → {new})")
    actor, needs_reason = rule
    if actor == "owner" and not is_owner:
        raise InvalidTransition(f"본인만 할 수 있습니다 ({current} → {new})")
    if actor == "approver" and (is_owner or not is_approver):
        raise InvalidTransition(f"관할 관리자만 할 수 있습니다 ({current} → {new})")
    if needs_reason and not (reason or "").strip():
        raise InvalidInput(f"사유를 입력하세요 ({current} → {new})")
    return new


def transaction_for_status_change(request_id: int, start: date, days, old: str | None, new: str,
                                  on: date | None = None) -> LeaveTransaction | None:
    """연차 상태 변경에 따라 생길 거래. 승인 → '사용'(−), 승인 후 취소(승인취소) → '취소'(+)."""
    d = to_days(days)
    if new == "승인" and old not in ACTIVE_USE_STATUSES:
        return make_transaction("사용", -d, leave_year_of(start), source_id=request_id, transaction_date=on)
    if old in ACTIVE_USE_STATUSES and new in ("승인취소", "취소"):
        return make_transaction("취소", d, leave_year_of(start), source_id=request_id, transaction_date=on)
    return None


def hours_between(start: time, end: time) -> Decimal:
    """시간 단위 신청의 사용 시간 (0.5시간 단위로 내림). 종료가 시작보다 늦어야 한다."""
    minutes = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
    if minutes <= 0:
        raise InvalidInput("종료 시각이 시작 시각보다 늦어야 합니다")
    return Decimal(minutes // 30) / 2


# =============================================================================
# 5. 연도 마감: 이월·소멸 (설계서 5.2.1)
# =============================================================================


def year_end_transactions(remaining, leave_year: int, max_carryover=0,
                          carryover_reason: str = "연도 마감 이월",
                          expiry_reason: str = "미사용 연차 소멸") -> list[LeaveTransaction]:
    """연도 마감 거래 목록.

    마감 연도: 이월분과 나머지를 각각 '소멸'(−)로 닫아 잔여 0으로 만든다.
    다음 연도: 이월분을 '이월'(+)로 연다. 한도는 근로조건 기준표 값.
    연가보상 대상 일수는 마감 전 잔여일수로 따로 산정한다 (estimate_compensation).
    """
    rem, cap = to_days(remaining), to_days(max_carryover)
    if rem < 0:
        raise InvalidInput(f"잔여일수가 음수입니다: {rem}")
    if cap < 0:
        raise InvalidInput("이월 한도는 0 이상이어야 합니다")
    carry = min(rem, cap)
    expire = rem - carry
    txs = []
    if carry > 0:
        txs.append(make_transaction("소멸", -carry, leave_year, carryover_reason))
        txs.append(make_transaction("이월", carry, leave_year + 1, carryover_reason))
    if expire > 0:
        txs.append(make_transaction("소멸", -expire, leave_year, expiry_reason))
    return txs


# =============================================================================
# 6. 연가보상비 (설계서 5.2.3, 5.2.6) — 잔여 연가와 별도 산정, "예상"으로만 표시
# =============================================================================

COMPENSATION_FLOW = ("예상", "검토", "확정", "지급자료전달", "지급완료")
COMPENSATION_LOCKED = frozenset({"확정", "지급자료전달", "지급완료"})


@dataclass(frozen=True)
class CompensationRule:
    """leave_compensation_rules 한 행에 해당. max_days 가 None 이면 한도 없음."""

    max_days: Decimal | None = None
    eligible_leave_type: str = "연차"


@dataclass(frozen=True)
class CompensationEstimate:
    remaining_days: Decimal
    excluded_days: Decimal
    eligible_days: Decimal
    daily_rate: Decimal
    estimated_amount: Decimal
    status: str = "예상"
    notes: tuple[str, ...] = field(default_factory=tuple)


def estimate_compensation(remaining, daily_rate, rule: CompensationRule = CompensationRule(),
                          excluded_days=0) -> CompensationEstimate:
    """보상대상 일수와 예상액.

    eligible = min(잔여 − 제외일수, 보상 한도), 0 미만이면 0
    예상액   = eligible × 1일 보상단가 (원 미만 절사)
    excluded_days: 사용촉진 적정 완료분·지급 제외 기준 등 담당자가 확인한 제외 일수
    """
    rem, excl = to_days(remaining), to_days(excluded_days)
    if rem < 0 or excl < 0:
        raise InvalidInput("잔여일수와 제외일수는 0 이상이어야 합니다")
    try:
        rate = Decimal(str(daily_rate))
    except InvalidOperation as e:
        raise InvalidInput(f"1일 보상단가 형식이 올바르지 않습니다: {daily_rate!r}") from e
    if rate < 0:
        raise InvalidInput("1일 보상단가는 0 이상이어야 합니다")

    eligible = max(rem - excl, Decimal(0))
    notes = []
    if rule.max_days is not None and eligible > to_days(rule.max_days):
        eligible = to_days(rule.max_days)
        notes.append(f"보상 한도 {rule.max_days}일 적용")
    if excl:
        notes.append(f"제외 {excl}일")
    amount = (eligible * rate).quantize(Decimal("1"), rounding=ROUND_DOWN)
    return CompensationEstimate(rem, excl, eligible, rate, amount, "예상", tuple(notes))


def next_compensation_status(current: str, new: str) -> str:
    """보상 상태는 예상 → 검토 → 확정 → 지급자료전달 → 지급완료 순서로만 진행한다."""
    if current not in COMPENSATION_FLOW or new not in COMPENSATION_FLOW:
        raise InvalidInput(f"알 수 없는 보상 상태입니다: {current} → {new}")
    if COMPENSATION_FLOW.index(new) != COMPENSATION_FLOW.index(current) + 1:
        raise InvalidTransition(f"보상 상태는 한 단계씩만 진행합니다 ({current} → {new})")
    return new


def ensure_recalculable(status: str) -> None:
    """확정·지급된 보상액은 자동 덮어쓰기 금지 (5.2.5). 별도 정정·환수·추가지급 절차로 처리."""
    if status in COMPENSATION_LOCKED:
        raise InvalidTransition(
            f"'{status}' 상태의 보상액은 다시 계산해 덮어쓸 수 없습니다. 정정·환수·추가지급으로 처리하세요"
        )


# =============================================================================
# 7. 사용촉진 (설계서 5.2.2, 근로기준법 제61조)
#    기한은 코드에 날짜로 고정하지 않고 사용기간 말일 기준 규칙값으로 산정한다.
#    산정 결과는 안내용이며 법정 요건 충족 여부는 담당자가 확인한다.
# =============================================================================

PROMOTION_FLOW = {
    "대상": {"통보"},
    "통보": {"회신", "지정통보"},
    "회신": {"완료", "지정통보"},
    "지정통보": {"완료"},
    "완료": set(),
}


@dataclass(frozen=True)
class PromotionSchedule:
    """사용촉진 기한 규칙값 (근로조건 기준표에서 기관별로 바꿀 수 있음)."""

    first_notice_months_before_end: int = 6   # 사용기간 끝나기 6개월 전부터
    first_notice_window_days: int = 10        # 10일 이내 1차 촉구
    response_days: int = 10                   # 촉구 받은 날부터 10일 이내 사용계획 회신
    second_notice_months_before_end: int = 2  # 사용기간 끝나기 2개월 전까지 2차 지정통보


@dataclass(frozen=True)
class PromotionDeadlines:
    first_notice_from: date
    first_notice_until: date
    second_notice_until: date


def promotion_deadlines(usage_end: date, schedule: PromotionSchedule = PromotionSchedule()) -> PromotionDeadlines:
    """사용기간 말일 기준 촉구·지정통보 기한."""
    period_end_next = usage_end + timedelta(days=1)
    first_from = add_months(period_end_next, -schedule.first_notice_months_before_end)
    first_until = first_from + timedelta(days=schedule.first_notice_window_days - 1)
    second_until = add_months(period_end_next, -schedule.second_notice_months_before_end) - timedelta(days=1)
    return PromotionDeadlines(first_from, first_until, second_until)


def response_due_date(notice_date: date, schedule: PromotionSchedule = PromotionSchedule()) -> date:
    """1차 촉구 통보일부터 회신 기한."""
    return notice_date + timedelta(days=schedule.response_days)


def next_promotion_status(current: str, new: str) -> str:
    if current not in PROMOTION_FLOW or new not in PROMOTION_FLOW:
        raise InvalidInput(f"알 수 없는 사용촉진 상태입니다: {current} → {new}")
    if new not in PROMOTION_FLOW[current]:
        raise InvalidTransition(f"허용되지 않는 사용촉진 상태 변경입니다 ({current} → {new})")
    return new


# =============================================================================
# 7. 연차 사용률 (관리자 통계, 설계서 5.2.4) — 거래 이력 합계로만 계산
# =============================================================================
def usage_summary(transactions: Iterable[dict]) -> dict[str, Decimal]:
    """거래 행(dict: transaction_type, days) → 발생·사용·잔여·사용률.

    발생 = 발생 + 이월, 사용 = −(사용) − 취소(승인 후 취소로 되돌린 일수),
    잔여 = 전체 합계, 사용률 = 사용 / 발생 (발생이 0이면 0).
    """
    granted = used = total = Decimal(0)
    for t in transactions:
        d = to_days(t["days"])
        kind = t["transaction_type"]
        total += d
        if kind in ("발생", "이월"):
            granted += d
        elif kind == "사용":
            used -= d
        elif kind == "취소":
            used -= d
    rate = (used / granted) if granted > 0 else Decimal(0)
    return {"granted": granted, "used": used, "remaining": total, "rate": rate}
