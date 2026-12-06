"""시연용 가상 증명서 PDF 생성 (설계서 5.2.8 시연). 100% 가상 데이터, 실제 효력 없음.

만드는 파일: data/samples/가상증명서_시연용.pdf
- 담당자가 [승인 대기 > 증명서]에서 '직인 날인 스캔 PDF'로 올려 보는 시연용 파일이다.
- 직인 자리에 "가상 직인"이라고 적힌 빨간 원, 대각선 "시연용 · 효력 없음" 워터마크.
- 실제 기관명·인물·직인을 쓰지 않는다 (가상기관·가상직원01).
- 무작위 값·생성 시각 없이 만들어 언제 실행해도 같은 파일이 나온다 (invariant).

실행 (reportlab 은 이 스크립트에만 필요해 프로젝트 의존성에 넣지 않는다):
  uv run --with reportlab python scripts/make_sample_certificate_pdf.py
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "samples" / "가상증명서_시연용.pdf"
DOT = "ㆍ"            # 가운뎃점: 내장 한글 글꼴에 '·'(U+00B7) 글자가 없어 'ㆍ'로 그린다
WATERMARK = "시연용 · 효력 없음".replace("·", DOT)

ROWS = [
    ("발급번호", "(발급 시 부여)"),
    ("성명", "가상직원01"),
    ("사번", "HM26-001"),
    ("소속", "가상기관 B-1"),
    ("직종", "행정실무원"),
    ("입사일", "2020-03-01"),
    ("재직기간", "2020-03-01 ~ 현재"),
    ("용도", "시연용 (제출 불가)"),
]


def main() -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))     # 한글 내장 CID 글꼴 (글꼴 파일 포함 없음)
    font = "HYGothic-Medium"
    w, h = A4
    OUT.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(OUT), pagesize=A4, invariant=1)
    c.setTitle("시연용 가상 증명서")
    c.setAuthor("한마음ON 시제품 (가상)")

    # 워터마크
    c.saveState()
    c.setFillColor(colors.Color(0.7, 0.15, 0.12, alpha=0.18))
    c.setFont(font, 54)
    c.translate(w / 2, h / 2)
    c.rotate(35)
    c.drawCentredString(0, 0, WATERMARK)
    c.restoreState()

    # 상단 안내
    c.setStrokeColor(colors.HexColor("#B3261E"))
    c.setFillColor(colors.HexColor("#B3261E"))
    c.setDash(4, 3)
    c.rect(60, h - 95, w - 120, 30, stroke=1, fill=0)
    c.setDash()
    c.setFont(font, 11)
    c.drawCentredString(w / 2, h - 85, f"시연용 가상 증명서 {DOT} 실제 효력 없음 (한마음ON 시제품)")

    # 제목
    c.setFillColor(colors.HexColor("#10243E"))
    c.setFont(font, 26)
    c.drawCentredString(w / 2, h - 150, "재 직 증 명 서")

    # 표
    c.setStrokeColor(colors.HexColor("#10243E"))
    c.setFont(font, 12)
    top, row_h, left, mid, right = h - 190, 30, 70, 210, w - 70
    for i, (k, v) in enumerate(ROWS):
        y = top - i * row_h
        c.setFillColor(colors.HexColor("#F4F6F9"))
        c.rect(left, y - row_h, mid - left, row_h, stroke=1, fill=1)
        c.rect(mid, y - row_h, right - mid, row_h, stroke=1, fill=0)
        c.setFillColor(colors.HexColor("#10243E"))
        c.drawString(left + 10, y - 20, k)
        c.drawString(mid + 10, y - 20, v)

    y = top - len(ROWS) * row_h - 50
    c.setFont(font, 13)
    c.drawCentredString(w / 2, y, "위 사람은 위와 같이 재직하고 있음을 증명합니다.")
    c.drawCentredString(w / 2, y - 40, "2026년 12월 6일")
    c.setFont(font, 16)
    c.drawCentredString(w / 2 - 30, y - 100, "가상기관 B-1장 (가상)")

    # 가상 직인: 빨간 원
    cx, cy, r = w / 2 + 110, y - 95, 34
    c.setStrokeColor(colors.HexColor("#C62828"))
    c.setFillColor(colors.HexColor("#C62828"))
    c.setLineWidth(2.5)
    c.circle(cx, cy, r, stroke=1, fill=0)
    c.setLineWidth(1)
    c.circle(cx, cy, r - 5, stroke=1, fill=0)
    c.setFont(font, 12)
    c.drawCentredString(cx, cy + 2, "가상")
    c.drawCentredString(cx, cy - 13, "직인")

    c.setFillColor(colors.HexColor("#4A5A70"))
    c.setFont(font, 9)
    c.drawString(70, 70, f"이 문서는 시연용 가상 자료입니다. 실제 기관{DOT}인물{DOT}직인과 관계없으며 어떤 효력도 없습니다.")
    c.drawString(70, 56, "주민등록번호 등 민감한 개인정보는 기재하지 않습니다.")
    c.showPage()
    c.save()
    print(f"만듦: {OUT} ({OUT.stat().st_size:,} 바이트)")


if __name__ == "__main__":
    main()
