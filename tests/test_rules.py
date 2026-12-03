"""core/rules.py 시험 (설계서 5.2 ~ 5.2.6)."""

from datetime import date
from decimal import Decimal

import pytest

from core import rules as r
from core.rules import (
    Absence,
    CompensationRule,
    EmployeeProfile,
    InsufficientLeave,
    InvalidInput,
    InvalidTransaction,
    InvalidTransition,
    LeaveRules,
    LeaveTransaction,
    WorkPattern,
)

D = Decimal
HOLIDAYS_2026 = {date(2026, 12, 25), date(2026, 10, 9), date(2026, 10, 3), date(2026, 8, 15)}


def emp(hire, **kw):
    return EmployeeProfile(hire_date=date.fromisoformat(hire), **kw)


# =============================================================================
# 1. 연가 발생 — 설계서 5.2 계산 예시 (시험 기준)
# =============================================================================


@pytest.mark.parametrize(
    "hire, base, expected, why",
    [
        ("2026-06-01", "2026-11-26", 5, "1년 미만, 개근 5개월"),
        ("2025-03-01", "2026-03-01", 15, "1년 이상"),
        ("2023-03-01", "2026-03-01", 16, "3년, 1일 가산"),
        ("2021-03-01", "2026-03-01", 17, "5년, 2일 가산"),
        ("2000-03-01", "2026-03-01", 25, "25일 한도"),
    ],
)
def test_design_doc_examples(hire, base, expected, why):
    assert r.annual_leave_days(emp(hire), date.fromisoformat(base)) == expected, why


@pytest.mark.parametrize(
    "base, expected",
    [
        ("2026-06-01", 0),    # 입사 당일
        ("2026-06-30", 0),    # 1개월 미완료
        ("2026-07-01", 1),    # 1개월 개근
        ("2027-04-30", 10),
        ("2027-05-01", 11),   # 11개월, 한도
        ("2027-05-31", 11),   # 한도 유지
        ("2027-06-01", 15),   # 1년 도달
    ],
)
def test_first_year_monthly_accrual_boundaries(base, expected):
    assert r.annual_leave_days(emp("2026-06-01"), date.fromisoformat(base)) == expected


@pytest.mark.parametrize(
    "years, expected",
    [(1, 15), (2, 15), (3, 16), (4, 16), (5, 17), (21, 25), (22, 25), (30, 25)],
)
def test_seniority_bonus_every_two_years_capped_at_25(years, expected):
    hire = date(2000, 3, 1)
    assert r.annual_leave_days(EmployeeProfile(hire), date(2000 + years, 3, 1)) == expected


def test_day_before_anniversary_uses_previous_years():
    # 2023-03-01 입사: 2026-02-28 은 아직 2년차 → 15일, 2026-03-01 부터 16일
    assert r.annual_leave_days(emp("2023-03-01"), date(2026, 2, 28)) == 15
    assert r.annual_leave_days(emp("2023-03-01"), date(2026, 3, 1)) == 16


def test_month_end_hire_date_is_clamped():
    # 1/31 입사 → 2/28 에 1개월 완료로 본다
    assert r.annual_leave_days(emp("2026-01-31"), date(2026, 2, 27)) == 0
    assert r.annual_leave_days(emp("2026-01-31"), date(2026, 2, 28)) == 1


def test_base_date_before_hire_is_rejected():
    with pytest.raises(InvalidInput):
        r.annual_leave_days(emp("2026-06-01"), date(2026, 5, 31))


def test_no_accrual_after_retirement():
    e = emp("2020-03-01", retire_date=date(2026, 6, 30))
    assert r.annual_leave_days(e, date(2026, 3, 1)) == 17
    with pytest.raises(InvalidInput, match="퇴직일"):
        r.annual_leave_days(e, date(2026, 7, 1))


def test_retire_before_hire_is_rejected():
    with pytest.raises(InvalidInput):
        emp("2026-06-01", retire_date=date(2026, 5, 1))


# --- 휴직·복직 ---------------------------------------------------------------


def test_leave_of_absence_breaks_perfect_month_in_first_year():
    # 8월 중 휴직 → 8/1~8/31 달은 개근이 아님 → 5개월 중 4개월
    e = emp("2026-06-01", absences=(Absence(date(2026, 8, 10), date(2026, 8, 20)),))
    assert r.annual_leave_days(e, date(2026, 11, 26)) == 4


def test_absence_counted_as_attendance_does_not_reduce():
    e = emp("2026-06-01", absences=(Absence(date(2026, 8, 10), date(2026, 8, 20), "출산휴가", True),))
    assert r.annual_leave_days(e, date(2026, 11, 26)) == 5


def test_long_absence_below_80_percent_falls_back_to_perfect_months():
    # 직전 1년(2025-03-01~2026-02-28) 중 4개월 휴직 → 출근율 80% 미만 → 개근 월수(8)
    e = emp("2021-03-01", absences=(Absence(date(2025, 5, 1), date(2025, 8, 31)),))
    assert r.attendance_rate(e, date(2025, 3, 1), date(2026, 2, 28)) < D("0.8")
    assert r.annual_leave_days(e, date(2026, 3, 1)) == 8


def test_short_absence_above_80_percent_keeps_full_days():
    e = emp("2021-03-01", absences=(Absence(date(2025, 5, 1), date(2025, 5, 31)),))
    assert r.annual_leave_days(e, date(2026, 3, 1)) == 17


def test_absence_period_reversed_is_rejected():
    with pytest.raises(InvalidInput):
        Absence(date(2026, 5, 2), date(2026, 5, 1))


# --- 기준일 방식 ---------------------------------------------------------------


def test_grant_date_hire_based_and_fiscal_based():
    e = emp("2023-03-01")
    assert r.grant_date_for_year(e, 2026) == date(2026, 3, 1)
    assert r.grant_date_for_year(e, 2026, LeaveRules(base="회계연도")) == date(2026, 1, 1)
    assert r.usage_period(e, 2026) == (date(2026, 3, 1), date(2027, 2, 28))


def test_unknown_base_rule_is_rejected():
    with pytest.raises(InvalidInput):
        LeaveRules(base="분기")


# =============================================================================
# 2. 사용일수 — 직원별 소정근로일 기준 (설계서 5.2, 5.2.1)
# =============================================================================


def test_design_doc_usage_example_two_days():
    # 2026-12-24(목)~12-28(월): 25일 성탄절, 26·27일 주말 제외 → 2일
    days = r.count_leave_days(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 28), HOLIDAYS_2026)
    assert days == D(2)


def test_saturday_worker_counts_saturday():
    # 화~토 근무자: 26일(토)은 근무일이므로 차감, 28일(월)은 휴무일
    e = emp("2023-03-01", work_patterns=(WorkPattern(date(2020, 1, 1), frozenset({1, 2, 3, 4, 5})),))
    assert r.count_leave_days(e, date(2026, 12, 24), date(2026, 12, 28), HOLIDAYS_2026) == D(2)  # 24, 26


def test_holiday_workers_when_holidays_are_not_off():
    rules = LeaveRules(public_holiday_off=False)
    days = r.count_leave_days(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 28), HOLIDAYS_2026, rules)
    assert days == D(3)  # 24, 25, 28


def test_work_pattern_change_applies_from_effective_date():
    # 12/26 부터 토요일 근무로 변경 → 26일(토) 포함
    e = emp("2023-03-01", work_patterns=(
        WorkPattern(date(2020, 1, 1), r.MON_FRI),
        WorkPattern(date(2026, 12, 26), frozenset({0, 1, 2, 3, 4, 5})),
    ))
    assert r.count_leave_days(e, date(2026, 12, 24), date(2026, 12, 28), HOLIDAYS_2026) == D(3)


def test_half_day_counts_half():
    assert r.count_leave_days(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 24), half_day="오전") == D("0.5")


@pytest.mark.parametrize(
    "start, end, kw, msg",
    [
        ("2026-12-28", "2026-12-24", {}, "종료일"),
        ("2026-12-24", "2026-12-28", {"half_day": "오전"}, "반차는 하루"),
        ("2026-12-24", "2026-12-24", {"half_day": "저녁"}, "오전"),
        ("2026-12-26", "2026-12-27", {}, "근무일이 없습니다"),  # 주말만
        ("2026-12-25", "2026-12-25", {}, "근무일이 없습니다"),  # 공휴일만
    ],
)
def test_invalid_leave_periods(start, end, kw, msg):
    with pytest.raises(InvalidInput, match=msg):
        r.count_leave_days(emp("2023-03-01"), date.fromisoformat(start), date.fromisoformat(end), HOLIDAYS_2026, **kw)


def test_cannot_request_outside_employment_or_during_absence():
    e = emp("2026-06-01", retire_date=date(2026, 12, 31),
            absences=(Absence(date(2026, 9, 1), date(2026, 9, 30)),))
    with pytest.raises(InvalidInput, match="재직 기간"):
        r.count_leave_days(e, date(2026, 5, 29), date(2026, 6, 2))
    with pytest.raises(InvalidInput, match="재직 기간"):
        r.count_leave_days(e, date(2026, 12, 31), date(2027, 1, 4))
    with pytest.raises(InvalidInput, match="휴직"):
        r.count_leave_days(e, date(2026, 9, 29), date(2026, 10, 2))


# =============================================================================
# 3. 거래 이력 — 부호·사유 규칙 (sql/01_tables.sql 의 CHECK 제약과 동일)
# =============================================================================


@pytest.mark.parametrize(
    "tx_type, days, reason",
    [
        ("발생", 16, None), ("이월", 3, "이월"), ("취소", 1, None),
        ("사용", -1, None), ("소멸", "-2.5", "소멸"),
        ("정정", "0.5", "오기 정정"), ("정정", -1, "중복 등록 정정"),
    ],
)
def test_valid_transactions(tx_type, days, reason):
    tx = r.make_transaction(tx_type, days, 2026, reason)
    assert r.transaction_problems(tx) == []


@pytest.mark.parametrize(
    "tx_type, days, reason, msg",
    [
        ("발생", -1, None, "양수"),
        ("이월", 0, "x", "양수"),
        ("취소", -1, None, "양수"),
        ("사용", 1, None, "음수"),
        ("소멸", 2, "x", "음수"),
        ("정정", 0, "x", "0일 수 없습니다"),
        ("정정", 1, None, "사유"),
        ("이월", 1, "  ", "사유"),
        ("소멸", -1, None, "사유"),
        ("지급", 1, None, "알 수 없는"),
        ("사용", "-0.3", None, "0.125일"),
    ],
)
def test_invalid_transactions_are_rejected(tx_type, days, reason, msg):
    tx = LeaveTransaction(tx_type, days, 2026, reason)
    assert any(msg in p for p in r.transaction_problems(tx))
    with pytest.raises((InvalidTransaction, InvalidInput), match=msg):
        r.make_transaction(tx_type, days, 2026, reason)


def test_remaining_is_sum_of_transactions_by_year():
    txs = [
        r.make_transaction("발생", 16, 2026),
        r.make_transaction("사용", -1, 2026, source_id=1),
        r.make_transaction("사용", "-0.5", 2026, source_id=2),
        r.make_transaction("취소", "0.5", 2026, source_id=2),
        r.correction(-1, 2026, "중복 발생 정정"),
        r.make_transaction("발생", 17, 2027),
    ]
    assert r.remaining_days(txs, 2026) == D(14)
    assert r.remaining_days(txs, 2027) == D(17)
    assert r.available_days(txs, 2026, pending_days=2) == D(12)


def test_remaining_refuses_invalid_ledger():
    txs = [r.make_transaction("발생", 15, 2026), LeaveTransaction("사용", D(1), 2026)]  # 부호 오류
    with pytest.raises(InvalidTransaction):
        r.remaining_days(txs, 2026)


# =============================================================================
# 4. 연차 신청·잔여일수 초과 차단·상태 전이
# =============================================================================


def _ledger(granted=16, used=1):
    return [r.make_transaction("발생", granted, 2026), r.make_transaction("사용", -used, 2026, source_id=1)]


def test_request_within_balance_returns_days():
    days = r.validate_leave_request(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 28),
                                    _ledger(), pending_days=0, holidays=HOLIDAYS_2026)
    assert days == D(2)


def test_request_exactly_equal_to_available_is_allowed():
    # 잔여 15 − 대기 13 = 2, 신청 2일 → 허용
    days = r.validate_leave_request(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 28),
                                    _ledger(), pending_days=13, holidays=HOLIDAYS_2026)
    assert days == D(2)


def test_request_over_available_is_blocked():
    with pytest.raises(InsufficientLeave, match="신청 가능 1.5"):
        r.validate_leave_request(emp("2023-03-01"), date(2026, 12, 24), date(2026, 12, 28),
                                 _ledger(), pending_days="13.5", holidays=HOLIDAYS_2026)


def test_request_with_no_entitlement_is_blocked():
    with pytest.raises(InsufficientLeave):
        r.validate_leave_request(emp("2026-06-01"), date(2026, 7, 6), date(2026, 7, 6), [], 0)


@pytest.mark.parametrize(
    "current, new, owner, approver",
    [
        ("신청", "취소", True, False),
        ("신청", "승인", False, True),
        ("신청", "반려", False, True),
        ("승인", "취소요청", True, False),
        ("취소요청", "승인취소", False, True),
        ("취소요청", "승인", False, True),
        ("승인", "승인취소", False, True),
    ],
)
def test_allowed_status_transitions(current, new, owner, approver):
    assert r.next_request_status(current, new, is_owner=owner, is_approver=approver, reason="사유") == new


@pytest.mark.parametrize(
    "current, new, owner, approver",
    [
        ("신청", "승인", True, True),      # 본인 신청 셀프 승인
        ("신청", "승인", True, False),
        ("승인", "취소", True, False),     # 승인 후에는 바로 취소 못 함 (취소요청)
        ("승인", "승인취소", True, False),  # 근로자가 직접 승인취소 못 함
        ("취소요청", "승인취소", True, True),
        ("반려", "승인", False, True),
        ("취소", "신청", True, False),
        ("승인", "반려", False, True),
        ("승인", "취소요청", False, True),  # 관리자가 근로자 대신 취소요청 못 함
    ],
)
def test_forbidden_status_transitions(current, new, owner, approver):
    with pytest.raises(InvalidTransition):
        r.next_request_status(current, new, is_owner=owner, is_approver=approver, reason="사유")


@pytest.mark.parametrize("current, new, owner", [("신청", "반려", False), ("승인", "취소요청", True),
                                                 ("취소요청", "승인", False), ("승인", "승인취소", False)])
def test_reason_required_transitions(current, new, owner):
    with pytest.raises(r.InvalidInput, match="사유"):
        r.next_request_status(current, new, is_owner=owner, is_approver=not owner, reason=" ")


def test_hours_between():
    from datetime import time
    assert r.hours_between(time(14, 0), time(16, 0)) == D(2)
    assert r.hours_between(time(9, 0), time(13, 45)) == D("4.5")
    with pytest.raises(r.InvalidInput):
        r.hours_between(time(10, 0), time(9, 0))


def test_status_change_creates_matching_transactions():
    use = r.transaction_for_status_change(7, date(2026, 12, 24), 2, "신청", "승인")
    assert (use.transaction_type, use.days, use.leave_year, use.source_id) == ("사용", D(-2), 2026, 7)
    back = r.transaction_for_status_change(7, date(2026, 12, 24), 2, "취소요청", "승인취소")
    assert (back.transaction_type, back.days) == ("취소", D(2))
    assert r.transaction_for_status_change(7, date(2026, 12, 24), 2, "승인", "취소요청") is None
    assert r.transaction_for_status_change(7, date(2026, 12, 24), 2, "취소요청", "승인") is None
    assert r.transaction_for_status_change(7, date(2026, 12, 24), 2, "신청", "반려") is None
    assert r.transaction_for_status_change(7, date(2026, 12, 24), 2, "신청", "취소") is None


# =============================================================================
# 5. 연도 마감 — 이월·소멸
# =============================================================================


def test_year_end_with_partial_carryover():
    txs = r.year_end_transactions(8, 2026, max_carryover=3)
    ledger = _ledger(granted=9, used=1) + txs
    assert r.remaining_days(ledger, 2026) == 0          # 마감 연도는 0
    assert r.remaining_days(ledger, 2027) == D(3)       # 다음 연도 이월분
    assert {t.transaction_type for t in txs} == {"소멸", "이월"}
    assert all(t.reason_code for t in txs)              # 이월·소멸 사유 필수


def test_year_end_without_carryover_expires_all():
    txs = r.year_end_transactions(5, 2026)
    assert [(t.transaction_type, t.days) for t in txs] == [("소멸", D(-5))]


def test_year_end_with_zero_remaining_creates_nothing():
    assert r.year_end_transactions(0, 2026, max_carryover=5) == []


def test_year_end_rejects_negative_inputs():
    with pytest.raises(InvalidInput):
        r.year_end_transactions(-1, 2026)
    with pytest.raises(InvalidInput):
        r.year_end_transactions(3, 2026, max_carryover=-1)


# =============================================================================
# 6. 연가보상비 — 설계서 5.2.6 예시: 잔여 8일 중 5일 인정 × 100,000원 = 500,000원
# =============================================================================


def test_design_doc_compensation_example_by_limit():
    est = r.estimate_compensation(8, 100_000, CompensationRule(max_days=D(5)))
    assert (est.remaining_days, est.eligible_days, est.estimated_amount, est.status) == (D(8), D(5), D(500000), "예상")


def test_design_doc_compensation_example_by_exclusion():
    est = r.estimate_compensation(8, 100_000, excluded_days=3)
    assert est.eligible_days == D(5) and est.estimated_amount == D(500000)


def test_compensation_is_separate_from_remaining_and_floors_won():
    est = r.estimate_compensation("2.5", "33333.7")
    assert est.remaining_days == D("2.5") and est.eligible_days == D("2.5")
    assert est.estimated_amount == D(83334)  # 83334.25 → 원 미만 절사


def test_compensation_exclusion_larger_than_remaining_gives_zero():
    est = r.estimate_compensation(2, 100_000, excluded_days=5)
    assert est.eligible_days == 0 and est.estimated_amount == 0


@pytest.mark.parametrize("remaining, rate, excluded", [(-1, 100, 0), (1, -100, 0), (1, 100, -1), (1, "abc", 0)])
def test_compensation_rejects_invalid_inputs(remaining, rate, excluded):
    with pytest.raises(InvalidInput):
        r.estimate_compensation(remaining, rate, excluded_days=excluded)


def test_compensation_status_moves_one_step_at_a_time():
    assert r.next_compensation_status("예상", "검토") == "검토"
    assert r.next_compensation_status("확정", "지급자료전달") == "지급자료전달"
    with pytest.raises(InvalidTransition):
        r.next_compensation_status("예상", "확정")      # 검토 건너뛰기
    with pytest.raises(InvalidTransition):
        r.next_compensation_status("확정", "검토")      # 되돌리기


@pytest.mark.parametrize("status", ["확정", "지급자료전달", "지급완료"])
def test_confirmed_compensation_cannot_be_overwritten(status):
    with pytest.raises(InvalidTransition, match="정정"):
        r.ensure_recalculable(status)


@pytest.mark.parametrize("status", ["예상", "검토"])
def test_unconfirmed_compensation_can_be_recalculated(status):
    r.ensure_recalculable(status)


# =============================================================================
# 7. 사용촉진 — 기한은 규칙값으로 산정
# =============================================================================


def test_promotion_deadlines_from_usage_period_end():
    _, usage_end = r.usage_period(emp("2023-03-01"), 2026)      # 2026-03-01 ~ 2027-02-28
    dl = r.promotion_deadlines(usage_end)
    assert dl.first_notice_from == date(2026, 9, 1)               # 끝나기 6개월 전
    assert dl.first_notice_until == date(2026, 9, 10)             # 10일 이내
    assert dl.second_notice_until == date(2026, 12, 31)           # 끝나기 2개월 전까지
    assert r.response_due_date(date(2026, 9, 3)) == date(2026, 9, 13)


def test_promotion_schedule_is_configurable():
    dl = r.promotion_deadlines(date(2026, 12, 31), r.PromotionSchedule(first_notice_months_before_end=4))
    assert dl.first_notice_from == date(2026, 9, 1)


def test_promotion_status_flow():
    assert r.next_promotion_status("대상", "통보") == "통보"
    assert r.next_promotion_status("통보", "지정통보") == "지정통보"   # 미회신 시 2차 지정통보
    assert r.next_promotion_status("회신", "완료") == "완료"
    with pytest.raises(InvalidTransition):
        r.next_promotion_status("대상", "완료")
    with pytest.raises(InvalidTransition):
        r.next_promotion_status("완료", "통보")


# =============================================================================
# 8. 입력 형식
# =============================================================================


@pytest.mark.parametrize("value", ["0.3", "abc", "NaN", 1.2, "0.0625"])
def test_to_days_rejects_non_hour_units(value):
    with pytest.raises(InvalidInput):
        r.to_days(value)


def test_to_days_accepts_hour_units():
    # 시간 단위 연차: 1시간 = 0.125일, 2시간 = 0.25일, 6시간 = 0.75일
    assert r.to_days("0.125") == D("0.125") and r.to_days(0.25) == D("0.25") and r.to_days("14.75") == D("14.75")


def test_work_pattern_must_have_valid_days():
    with pytest.raises(InvalidInput):
        WorkPattern(date(2026, 1, 1), frozenset())
    with pytest.raises(InvalidInput):
        WorkPattern(date(2026, 1, 1), frozenset({7}))
