"""가상 직원 샘플·인사정보 업로드 양식 생성 (설계서 5.5, 10.2.1). 100% 가상 데이터.

만드는 파일 (data/samples/)
- 가상직원_40명.xlsx, 가상직원_40명.csv : 일괄 업로드 시험용 가상 직원 40명
- 인사정보_업로드양식.xlsx              : 빈 양식 + 작성 안내 + 코드표

원칙
- 열은 설계서 5.5 양식과 같다: 사번, 성명, 기관경로, 직종, 직무급, 현직무급적용일, 단계, 현단계적용일, 입사일,
  재직상태, 퇴직일. 두 적용일 열은 빈칸을 허용한다 (화면에 '적용일 미입력'으로 표시되고 관리자가 '최초등록'으로 채움)
  (주민등록번호·주소·연락처·계좌·건강 정보·평가 점수 열은 없다)
- 기관경로는 sql/04_seed.sql 의 organizations.path 와 같다
- 사번은 HM26-001 ~ HM26-040 으로 기존 시드(demo-*, E20xxxxx)와 겹치지 않는다
- 이름은 '가상직원NN' 으로 실제 인명이 아니다
- 무작위 값 없이 규칙으로 만들어 언제 실행해도 같은 파일이 나온다
- 단계는 승급 주기(기준표 step_interval_years, 가상 3년)마다 1단계 (sql/07_step_rules.sql 과 같은 규칙)

실행 (openpyxl 은 이 스크립트 실행에만 필요):
  uv run --with openpyxl python scripts/make_sample_employees.py
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "samples"
BASE_DATE = date(2026, 12, 1)       # 현 단계 적용일 계산 기준일 (가상)

COLUMNS = ["사번", "성명", "기관경로", "직종", "직무급", "현직무급적용일", "단계", "현단계적용일", "입사일", "재직상태", "퇴직일"]

# sql/04_seed.sql 과 같은 기관 트리 (본부 1 + 1차 10 + 2차 6)
ORGS = [
    ("HQ", "본부"),
    ("HQ.A", "A기관"), ("HQ.B", "B기관"), ("HQ.C", "C기관"), ("HQ.D", "D기관"), ("HQ.E", "E기관"),
    ("HQ.F", "F기관"), ("HQ.G", "G기관"), ("HQ.H", "H기관"), ("HQ.I", "I기관"), ("HQ.J", "J기관"),
    ("HQ.A.A1", "A-1기관"), ("HQ.B.B1", "B-1기관"), ("HQ.B.B2", "B-2기관"),
    ("HQ.C.C1", "C-1기관"), ("HQ.D.D1", "D-1기관"), ("HQ.E.E1", "E-1기관"),
]
JOB_TYPES = ["행정실무원", "시설관리원", "조리원", "환경미화원", "경비원"]
# 직무급 기준표 (가상): (이름, 최대 단계, 이 직무급이 되는 근속 연수, 승급 주기(년), 보류 후 재검토(년))
GRADES = [("사원", 10, 0, 3, 1), ("대리", 10, 5, 3, 1), ("팀장", 10, 12, 3, 1), ("부장", 10, 20, 3, 1)]
RETIRED = {13: date(2026, 6, 30), 27: date(2026, 9, 30), 38: date(2026, 3, 31)}   # 퇴직자 3명
BLANK_BOTH = {5, 10, 20, 30, 40}      # 두 적용일 모두 빈칸
BLANK_STEP = {7, 14, 21, 28, 35}      # 현 단계 적용일만 빈칸


def _years(start: date, end: date) -> int:
    return end.year - start.year - ((end.month, end.day) < (start.month, start.day))


def _plus_years(d: date, years: int) -> date:
    return date(d.year + years, d.month, 28 if (d.month, d.day) == (2, 29) else d.day)


def employees() -> list[dict]:
    rows = []
    for n in range(1, 41):
        org_path, _ = ORGS[(n * 7) % len(ORGS)]
        job = JOB_TYPES[(n * 3) % len(JOB_TYPES)]
        hire = date(2000 + (n * 11) % 27, 1 + (n * 5) % 12, 1 + (n * 13) % 28)
        hire = min(hire, date(2026, 11, 2))
        retire = RETIRED.get(n)
        ref = retire or BASE_DATE
        years = max(0, _years(hire, ref))
        grade_name, max_step, from_years, interval, _ = max((g for g in GRADES if years >= g[2]), key=lambda g: g[2])
        step = min(max_step, (years - from_years) // interval + 1)       # 승급 주기마다 1단계
        grade_since = _plus_years(hire, from_years)                       # 그 직무급이 된 날 (가상)
        step_since = _plus_years(grade_since, (step - 1) * interval)      # 마지막 승급일
        rows.append({
            "사번": f"HM26-{n:03d}",
            "성명": f"가상직원{n:02d}",
            "기관경로": org_path,
            "직종": job,
            "직무급": grade_name,
            "현직무급적용일": "" if n in BLANK_BOTH else grade_since.isoformat(),
            "단계": step,
            "현단계적용일": "" if n in BLANK_BOTH | BLANK_STEP else step_since.isoformat(),
            "입사일": hire.isoformat(),
            "재직상태": "퇴직" if retire else "재직",
            "퇴직일": retire.isoformat() if retire else "",
        })
    return rows


GUIDE = [
    ("사번", "필수. 영문·숫자·하이픈 3~20자. 파일 안과 DB에서 중복되면 거부", "HM26-001"),
    ("성명", "필수. 1~50자", "가상직원01"),
    ("기관경로", "필수. 코드표의 기관경로만. 업로더의 관리 범위 안이어야 함", "HQ.B.B1"),
    ("직종", "필수. 코드표의 직종만", "조리원"),
    ("직무급", "필수. 사원·대리·팀장·부장", "사원"),
    ("현직무급적용일", "선택(빈칸 허용). 현 직무급이 된 날(최근 승진일). YYYY-MM-DD, 입사일 이후", "2020-03-01"),
    ("단계", "필수. 1 ~ 직무급별 최대 단계(가상 기준 10). 현 단계 적용일로부터 만 3년마다 1단계(기준표 승급 주기)", "2"),
    ("현단계적용일", "선택(빈칸 허용). 최근 승급일. YYYY-MM-DD, 현직무급적용일 이후", "2023-03-01"),
    ("입사일", "필수. YYYY-MM-DD", "2020-03-01"),
    ("재직상태", "필수. 재직 또는 퇴직", "재직"),
    ("퇴직일", "재직상태가 퇴직이면 필수(YYYY-MM-DD, 입사일 이후), 재직이면 비움", ""),
]
RULES = [
    "이 양식의 열만 사용하세요. 양식에 없는 열이 하나라도 있으면 파일 전체를 거부합니다.",
    "주민등록번호·주소·연락처·계좌번호·건강 정보·평가 점수는 어떤 열에도 넣지 마세요.",
    "한 건이라도 오류가 있으면 아무것도 저장하지 않습니다(전부 성공 또는 전부 취소).",
    "과제 범위는 신규 등록만입니다. 이미 있는 사번의 수정과 로그인 계정 생성은 하지 않습니다.",
    "엑셀(.xlsx)과 CSV(UTF-8) 모두 받습니다. 날짜는 YYYY-MM-DD 형식으로 쓰세요.",
    "적용일을 모르면 비워 두세요. 화면에 '적용일 미입력'으로 표시되며 관리자가 확인해 '최초등록'으로 채웁니다.",
    "직무급·단계의 과거 변경 이력은 올리지 않습니다. 이력은 시스템 도입 이후 변경분부터 쌓입니다.",
    "승급 규칙(가상 기준표): 현 단계 적용일로부터 만 3년이 지나야 한 단계 승급할 수 있고, 평가 결과에 따라 "
    "보류될 수 있습니다. 보류되면 보류 적용일로부터 1년 뒤 다시 검토합니다. 단계는 자동으로 올라가지 않습니다.",
    "평가 등급·평가 점수·평가 내용은 이 양식에 넣지 마세요. 평가 등급은 직원관리 화면에서 따로 입력합니다.",
    "모든 기관명·인명은 시연용 가상 데이터입니다.",
]


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:     # BOM: 엑셀에서 한글이 깨지지 않게
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


def _sheet(wb, title: str, header: list[str], rows: list[list]):
    from openpyxl.styles import Font, PatternFill

    ws = wb.create_sheet(title)
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B365D")
    for r in rows:
        ws.append(r)
    for i, col in enumerate(header, start=1):
        width = max([len(str(col))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r)]) + 4
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(width * 1.6, 70)
    ws.freeze_panes = "A2"
    return ws


def _code_sheet(wb) -> None:
    rows = []
    longest = max(len(ORGS), len(JOB_TYPES), len(GRADES))
    for i in range(longest):
        org = ORGS[i] if i < len(ORGS) else ("", "")
        job = JOB_TYPES[i] if i < len(JOB_TYPES) else ""
        grade = GRADES[i] if i < len(GRADES) else ("", "", "", "", "")
        rows.append([org[0], org[1], job, grade[0], grade[1], grade[3], grade[4]])
    _sheet(wb, "코드표", ["기관경로", "기관명", "직종", "직무급", "최대 단계", "승급 주기(년)", "보류 후 재검토(년)"], rows)


def write_xlsx(path: Path, rows: list[dict], with_guide: bool) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    ws = _sheet(wb, "인사정보", COLUMNS, [[r[c] for c in COLUMNS] for r in rows])
    for row in ws.iter_rows(min_row=2):                 # 사번·날짜는 글자로 (엑셀 자동 변환 방지)
        for cell in row:
            if cell.column_letter != "G":                  # G = 단계 (숫자)
                cell.number_format = "@"
    if with_guide:
        _sheet(wb, "작성안내", ["열", "규칙", "예시"], [list(g) for g in GUIDE])
        guide = wb["작성안내"]
        guide.append([])
        for rule in RULES:
            guide.append(["※", rule])
    _code_sheet(wb)
    wb.save(path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = employees()
    write_csv(OUT / "가상직원_40명.csv", rows)
    write_xlsx(OUT / "가상직원_40명.xlsx", rows, with_guide=False)
    write_xlsx(OUT / "인사정보_업로드양식.xlsx", [], with_guide=True)
    print(f"가상 직원 {len(rows)}명, 퇴직 {sum(r['재직상태'] == '퇴직' for r in rows)}명 → {OUT}")


if __name__ == "__main__":
    main()
