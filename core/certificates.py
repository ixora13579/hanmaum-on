"""재직증명서·경력증명서 (설계서 5.2.8).

발급 흐름 (08_certificate_files.sql)
- 담당자가 render(..., draft=True) 로 만든 초안 HTML 을 내려받아 인쇄하고 기관장 직인을 찍는다.
  초안에는 "초안 · 직인 날인 전" 표시가 있고 발급번호 자리는 비어 있다.
- 직인을 찍어 스캔한 PDF 를 올려야 발급된다. 직원은 그 PDF 만 내려받는다 (60초 signed URL).
- 올리는 파일 검사: 확장자 .pdf, 내용 첫 바이트 %PDF, 5MB 이하 (pdf_problems). 저장 경로는
  {신청 번호}/{무작위 uuid}.pdf 이고 원래 파일 이름은 저장하지 않는다.
- 주민등록번호·주소 등은 수집하지 않으므로 적지 않는다 (설계서 2장).
- 시제품의 모든 증명서는 가상 데이터이며 '시연용 · 효력 없음' 표시를 넣는다.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timedelta, timezone
from html import escape

from core import rules

MAX_PDF_BYTES = 5 * 1024 * 1024
RETENTION_DAYS = 90
BUCKET = "certificates"


def service_length(start: date, end: date) -> str:
    months = rules.completed_months(start, end) if end >= start else 0
    years, rest = divmod(months, 12)
    return (f"{years}년 " if years else "") + f"{rest}개월"


def render(cert: dict, today: date | None = None, draft: bool = False) -> str:
    """증명서 신청 행(employees·organizations 포함) → 인쇄용 HTML.

    draft=True: 발급 전 초안 (담당자가 인쇄해 직인을 찍는 용도). '신청' 상태만, 발급번호는 비워 둔다.
    draft=False: 발급된 건 (참고용). 직원에게는 HTML 이 아니라 올라온 PDF 만 내려준다.
    """
    if draft:
        if cert.get("status") != "신청":
            raise ValueError("초안은 발급 전(신청 상태) 증명서만 만들 수 있습니다")
        cert = {**cert, "issue_no": "(발급 시 부여)"}
    elif cert.get("status") != "발급" or not cert.get("issue_no"):
        raise ValueError("발급 완료된 증명서만 출력할 수 있습니다")
    today = today or date.today()
    emp = cert["employees"]
    hire = date.fromisoformat(emp["hire_date"])
    retired = emp.get("status") == "퇴직" and emp.get("retire_date")
    end = date.fromisoformat(emp["retire_date"]) if retired else today
    kind = cert["cert_type"]
    period = f"{hire.isoformat()} ~ {end.isoformat() if retired else '현재'} ({service_length(hire, end)})"
    issued = "____년 __월 __일" if draft else (cert.get("issued_at") or today.isoformat())[:10]
    statement = ("위 사람은 위와 같이 재직하고 있음을 증명합니다." if kind == "재직증명서"
                 else "위 사람은 위와 같이 근무하였음(근무하고 있음)을 증명합니다.")
    rows = [
        ("발급번호", cert["issue_no"]),
        ("성명", emp["name"]),
        ("사번", emp["employee_no"]),
        ("소속", emp["organizations"]["name"]),
        ("직종", emp["job_type"]),
        ("근무기간" if kind == "경력증명서" else "입사일", period if kind == "경력증명서" else hire.isoformat()),
        ("용도", cert["purpose"]),
        ("제출처", cert.get("submit_to") or "-"),
    ]
    if kind == "재직증명서":
        rows.insert(6, ("재직기간", period))
    body = "\n".join(f"<tr><th>{escape(k)}</th><td>{escape(str(v))}</td></tr>" for k, v in rows)
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>{escape(kind)} {escape(cert['issue_no'])}</title>
<style>
body {{ font-family: 'Malgun Gothic', sans-serif; max-width: 720px; margin: 40px auto; color: #10243E; }}
h1 {{ text-align: center; letter-spacing: 0.6em; margin-bottom: 32px; }}
table {{ width: 100%; border-collapse: collapse; }}
th, td {{ border: 1px solid #10243E; padding: 10px 14px; text-align: left; }}
th {{ width: 28%; background: #F4F6F9; }}
.statement {{ margin: 40px 0 24px; text-align: center; font-size: 1.1rem; }}
.issuer {{ text-align: center; font-size: 1.2rem; font-weight: 700; margin-top: 24px; }}
.demo {{ border: 2px dashed #B3261E; color: #B3261E; padding: 8px; text-align: center; margin-bottom: 24px; }}
.note {{ color: #4A5A70; font-size: 0.85rem; margin-top: 32px; }}
.draft {{ border: 3px solid #B3261E; color: #B3261E; font-weight: 700; padding: 10px; text-align: center;
          font-size: 1.2rem; margin-bottom: 16px; }}
.seal {{ display: inline-block; width: 90px; height: 90px; border: 2px dashed #8A96A8; border-radius: 50%;
         line-height: 90px; color: #8A96A8; font-size: 0.85rem; margin-left: 12px; vertical-align: middle; }}
@media print {{ .noprint {{ display: none; }} }}
</style></head><body>
{'<div class="draft">초안 · 직인 날인 전 (이 문서는 발급본이 아닙니다)</div>' if draft else ''}
<div class="demo">시연용 가상 증명서 · 실제 효력 없음 (한마음ON 시제품)</div>
<h1>{escape(kind)}</h1>
<table>{body}</table>
<p class="statement">{escape(statement)}</p>
<p style="text-align:center">{escape(issued)}</p>
<p class="issuer">{escape(emp['organizations']['name'])}장 (가상){'<span class="seal">직인</span>' if draft else ''}</p>
<p class="note">주민등록번호 등 민감한 개인정보는 기재하지 않습니다. 발급번호로 발급 기록을 확인할 수 있습니다.
요청 매수: {int(cert.get('copies') or 1)}부 (인쇄 시 매수를 지정하세요)</p>
<p class="noprint note">{'인쇄(Ctrl+P)해 직인을 찍은 뒤 스캔한 PDF 를 [승인 대기 &gt; 증명서]에서 올리면 발급됩니다.'
    if draft else "브라우저 메뉴의 인쇄(Ctrl+P)에서 'PDF로 저장'을 고르면 PDF 파일로 저장됩니다."}</p>
</body></html>"""


# ---------------------------------------------------------------------------
# 직인 스캔 PDF
# ---------------------------------------------------------------------------
def pdf_problems(file_name: str | None, data: bytes | None) -> list[str]:
    """올리는 파일 검사: .pdf 확장자, 첫 바이트 %PDF, 5MB 이하. 문제가 있으면 이유 목록."""
    if not file_name or data is None:
        return ["PDF 파일을 선택하세요."]
    problems = []
    if not file_name.lower().endswith(".pdf"):
        problems.append("PDF(.pdf) 파일만 올릴 수 있습니다.")
    if len(data) == 0:
        problems.append("빈 파일입니다.")
    elif not data.startswith(b"%PDF"):
        problems.append("PDF 형식이 아닌 파일입니다 (내용 확인).")
    if len(data) > MAX_PDF_BYTES:
        problems.append("5MB 이하 파일만 올릴 수 있습니다.")
    return problems


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def new_storage_path(request_id: int) -> str:
    """{신청 번호}/{무작위 uuid}.pdf — 원래 파일 이름은 쓰지 않는다."""
    return f"{int(request_id)}/{uuid.uuid4()}.pdf"


def retention_passed(issued_at, today: date | None = None) -> bool:
    """발급 후 90일이 지났는지 (표시만, 자동 삭제는 하지 않는다)."""
    if not issued_at:
        return False
    d = datetime.fromisoformat(str(issued_at).replace("Z", "+00:00"))
    d = d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    today = today or datetime.now(timezone(timedelta(hours=9))).date()
    return d.astimezone(timezone(timedelta(hours=9))).date() + timedelta(days=RETENTION_DAYS) < today


def file_caption(cert: dict) -> str:
    """올린 파일 요약 (파일 이름·경로는 보이지 않고 올린 시각과 확인값 앞자리만)."""
    if not cert.get("file_path"):
        return "올린 파일 없음"
    at = str(cert.get("file_uploaded_at") or "")[:16].replace("T", " ")
    return f"올린 파일 있음 · {at} · 확인값 {str(cert.get('file_sha256') or '')[:8]}"


def store_pdf(cert_id: int, data: bytes, reissue: bool = False) -> str | None:
    """검사를 통과한 PDF 를 비공개 버킷에 올리고 신청에 연결(발급 전) 또는 재발급(발급 후)한다.

    파일은 {신청 번호}/{무작위 uuid}.pdf 로 저장하고 확인값(sha256)을 함께 남긴다. 재발급이면 새 발급번호를 돌려준다.
    """
    from core import db

    problems = pdf_problems("x.pdf", data)
    if problems:
        raise ValueError(problems[0])
    path = new_storage_path(cert_id)
    db.upload_certificate_pdf(path, data)
    if reissue:
        return db.reissue_certificate(cert_id, path, sha256_hex(data))
    db.attach_certificate_file(cert_id, path, sha256_hex(data))
    return None
