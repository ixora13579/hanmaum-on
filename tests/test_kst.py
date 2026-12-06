"""한국 시간 표시 시험: DB 시각(timestamptz, UTC)은 화면에서 core.ui.fmt_kst 로만 바꿔 보여 준다.

- 공용 함수: UTC → KST, 날짜만·초까지, 빈 값, 날짜가 넘어가는 경우
- 저장소 전체(app.py, core, pages)에 시각 문자열을 잘라 쓰는 코드(created_at[:10] 등)가 남지 않았는지
- 화면 예: 증명서 발급대장 발급일, 이수 일자, 이력 처리 일시가 한국 날짜로 나오는지
"""

import re
from datetime import date, datetime, timezone
from pathlib import Path

from core import certificates as cf, employees as em, trainings as tr
from core.ui import fmt_kst, to_kst

ROOT = Path(__file__).resolve().parent.parent
# 화면에 보이는 timestamptz 열 이름 (date 열인 start_date·due_date·*_since·hire_date 등은 제외)
TS_FIELDS = ("created_at", "completed_at", "issued_at", "replaced_at", "processed_at", "cancelled_at", "entered_at",
             "file_uploaded_at", "file_voided_at", "received_at", "first_downloaded_at", "cancel_requested_at",
             "decided_at", "start_at", "end_at", "granted_at", "expires_at", "read_at", "at")


def test_fmt_kst_basics():
    assert fmt_kst("2026-12-05T15:30:00+00:00") == "2026-12-06 00:30"             # 날짜가 넘어감
    assert fmt_kst("2026-12-05T15:30:00.12345+00:00", with_time=False) == "2026-12-06"
    assert fmt_kst("2026-12-06T01:02:03Z", seconds=True) == "2026-12-06 10:02:03"
    assert fmt_kst(datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc)) == "2026-12-06 10:00"
    assert fmt_kst("2026-12-06T01:00:00") == "2026-12-06 10:00"                     # 시간대 없으면 UTC 로 봄
    assert fmt_kst(None) == "" and fmt_kst("") == "" and to_kst(None) is None


def test_no_timestamp_slicing_left_in_app_code():
    pattern = re.compile(r"(?:%s)[\"']\]?\)?\s*(?:or [^\]]*?)?\)?\s*\[:\d+\]" % "|".join(TS_FIELDS))
    raw = re.compile(r"\[[\"'](?:%s)[\"']\]\)?\[:\d+\]|get\([\"'](?:%s)[\"']\)[^\n]*?\)\[:\d+\]"
                     % ("|".join(TS_FIELDS), "|".join(TS_FIELDS)))
    offenders = []
    for path in [ROOT / "app.py", *(ROOT / "core").glob("*.py"), *(ROOT / "pages").rglob("*.py")]:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if raw.search(line) or (pattern.search(line) and "fmt_kst" not in line):
                offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
            if re.search(r"replace\([\"']T[\"'], [\"'] [\"']\)", line):
                offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert offenders == []


def test_screens_show_korean_dates():
    late = "2026-12-05T16:00:00+00:00"                                              # 한국 2026-12-06 01:00
    c = {"status": "발급", "issue_no": "B1-2026-0001", "issued_at": late, "issue_org_id": None, "signer_name": None,
         "cert_type": "재직증명서", "receive_method": "PDF 내려받기", "file_path": "1/x.pdf",
         "file_uploaded_at": late, "employees": {"employee_no": "demo-worker6", "name": "시연근로자06"}}
    assert cf.ledger_rows([c], {}, 2026)[0]["발급일"] == "2026-12-06"
    assert cf.file_caption(c).startswith("올린 파일 있음 · 2026-12-06 01:00")
    assert tr.done_text({"completed_at": late}) == "이수 완료(2026-12-06 01:00 한국 시간)"
    h = {"id": 1, "change_type": "정기승급", "from_grade": "사원", "to_grade": "사원", "from_step": 1, "to_step": 2,
         "effective_date": "2026-03-01", "reason_code": "근속 3년 충족", "processed_by": None, "processed_at": late,
         "cancelled_at": late, "cancel_reason": "착오"}
    row = em.history_rows([h])[0]
    assert row["상태"] == "정정 취소 (2026-12-06, 착오)" and "2026-03-01" in em.history_rows([{**h, "cancelled_at": None}])[0]["적용일"]
    assert em.history_rows([{**h, "cancelled_at": None}])[0]["처리 일시"] == "2026-12-06 01:00"
    assert cf.retention_passed("2026-09-07T16:00:00+00:00", date(2026, 12, 7)) is False    # 한국 9/8 발급 + 90일
