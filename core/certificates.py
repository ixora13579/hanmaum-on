"""재직증명서·경력증명서 문서 생성 (설계서 5.2.8). 발급 완료된 신청만 출력한다.

- 화면에서 내려받은 HTML 파일을 브라우저로 열어 인쇄(PDF 저장)한다.
- 주민등록번호·주소 등은 수집하지 않으므로 적지 않는다 (설계서 2장).
- 시제품의 모든 증명서는 가상 데이터이며 '시연용 · 효력 없음' 표시를 넣는다.
"""

from __future__ import annotations

from datetime import date
from html import escape

from core import rules


def service_length(start: date, end: date) -> str:
    months = rules.completed_months(start, end) if end >= start else 0
    years, rest = divmod(months, 12)
    return (f"{years}년 " if years else "") + f"{rest}개월"


def render(cert: dict, today: date | None = None) -> str:
    """발급된 증명서 신청 행(employees·organizations 포함) → 인쇄용 HTML."""
    if cert.get("status") != "발급" or not cert.get("issue_no"):
        raise ValueError("발급 완료된 증명서만 출력할 수 있습니다")
    today = today or date.today()
    emp = cert["employees"]
    hire = date.fromisoformat(emp["hire_date"])
    retired = emp.get("status") == "퇴직" and emp.get("retire_date")
    end = date.fromisoformat(emp["retire_date"]) if retired else today
    kind = cert["cert_type"]
    period = f"{hire.isoformat()} ~ {end.isoformat() if retired else '현재'} ({service_length(hire, end)})"
    issued = (cert.get("issued_at") or today.isoformat())[:10]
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
@media print {{ .noprint {{ display: none; }} }}
</style></head><body>
<div class="demo">시연용 가상 증명서 · 실제 효력 없음 (한마음ON 시제품)</div>
<h1>{escape(kind)}</h1>
<table>{body}</table>
<p class="statement">{escape(statement)}</p>
<p style="text-align:center">{escape(issued)}</p>
<p class="issuer">{escape(emp['organizations']['name'])}장 (가상)</p>
<p class="note">주민등록번호 등 민감한 개인정보는 기재하지 않습니다. 발급번호로 발급 기록을 확인할 수 있습니다.
요청 매수: {int(cert.get('copies') or 1)}부 (인쇄 시 매수를 지정하세요)</p>
<p class="noprint note">브라우저 메뉴의 인쇄(Ctrl+P)에서 'PDF로 저장'을 고르면 PDF 파일로 저장됩니다.</p>
</body></html>"""
