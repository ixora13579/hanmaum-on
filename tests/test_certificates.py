"""증명서 직인 스캔 PDF 시험 (설계서 5.2.8, sql/08_certificate_files.sql).

- 파일 검사(.pdf·%PDF·5MB), 저장 경로({신청 번호}/{uuid}.pdf, 원래 이름 없음), 확인값, 90일 경과 표시
- 초안 HTML ("초안 · 직인 날인 전", 발급번호 비움)
- 관리자: 초안 내려받기, PDF 없으면 발급 버튼 꺼짐, 발급, 재발급·보관 기간 경과 표시, 시연 안내
- 직원: HTML 다운로드 없음, 올라온 PDF 를 60초 signed URL 로만, 예전 방식 발급 건 안내
- 시연용 가상 PDF 파일
- 09: 명의(1차 기관·본부)·발급기관·번호 표시, 구 번호 체계, 수령 방법(방문 수령은 PDF 없이 발급·수령 완료),
  발급대장(연도·정렬·이름 가림·CSV 로그), 직원 홈 알림, 첫 내려받기 기록
"""

import re
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import auth, certificates as cf, db

ROOT = Path(__file__).resolve().parent.parent
SQL = (ROOT / "sql" / "08_certificate_files.sql").read_text(encoding="utf-8")
EMP = {"employee_no": "demo-worker6", "name": "시연근로자06", "job_type": "조리원", "hire_date": "2025-03-01",
       "retire_date": None, "status": "재직", "organizations": {"name": "B-1기관", "path": "HQ.B.B1"}}
PDF = b"%PDF-1.4\n%test\n" + b"0" * 100


def cert(i, status="신청", file_path=None, issue_no=None, issued_at=None, method="PDF 내려받기", org=None,
         signer=None, received=None, downloaded=None):
    return {"id": i, "employee_id": 6, "cert_type": "재직증명서", "purpose": "금융기관 제출", "submit_to": None,
            "copies": 1, "status": status, "decision_reason": None, "issue_no": issue_no, "issued_at": issued_at,
            "created_at": "2026-12-01T01:00:00+00:00", "file_path": file_path,
            "file_uploaded_at": "2026-12-02T01:00:00+00:00" if file_path else None,
            "file_sha256": "ab" * 32 if file_path else None, "employees": EMP, "receive_method": method,
            "issue_org_id": org, "signer_name": signer, "received_at": received, "first_downloaded_at": downloaded}


ORGS = [{"id": 1, "name": "본부", "path": "HQ", "level": 0, "code": "HQ", "signer_name": "본부장(가상)"},
        {"id": 3, "name": "B기관", "path": "HQ.B", "level": 1, "code": "B", "signer_name": "B기관장(가상)"},
        {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "level": 2, "code": "B1", "signer_name": None},
        {"id": 30, "name": "B-1 가상사무소", "path": "HQ.B.B1.O1", "level": 3, "code": "B1O1", "signer_name": None}]


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_pdf_checks_extension_magic_and_size():
    assert cf.pdf_problems("직인본.PDF", PDF) == []
    assert cf.pdf_problems("a.png", PDF) == ["PDF(.pdf) 파일만 올릴 수 있습니다."]
    assert cf.pdf_problems("a.pdf", b"\x89PNG....") == ["PDF 형식이 아닌 파일입니다 (내용 확인)."]
    assert cf.pdf_problems("a.pdf", b"%PDF" + b"0" * cf.MAX_PDF_BYTES) == ["5MB 이하 파일만 올릴 수 있습니다."]
    assert cf.pdf_problems("a.pdf", b"") == ["빈 파일입니다."]
    assert cf.pdf_problems(None, None) == ["PDF 파일을 선택하세요."]
    assert cf.MAX_PDF_BYTES == 5 * 1024 * 1024 and "5242880" in SQL


def test_storage_path_has_no_original_name_and_matches_sql_rule():
    path = cf.new_storage_path(123)
    rule = re.search(r"when p_name ~ '(\^[^']+)'", SQL).group(1)
    assert re.fullmatch(rule, path) and path.startswith("123/") and path.endswith(".pdf")
    assert cf.new_storage_path(123) != path                                   # 매번 무작위
    assert cf.sha256_hex(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_retention_90_days_is_display_only():
    assert cf.retention_passed("2026-09-06T01:00:00+00:00", date(2026, 12, 6)) is True
    assert cf.retention_passed("2026-09-08T01:00:00+00:00", date(2026, 12, 6)) is False
    assert cf.retention_passed(None) is False
    assert "delete" not in SQL.lower().split("-- 수정(update)")[0].split("create policy")[-1]


def test_draft_html_marks_draft_and_leaves_issue_no_blank():
    html = cf.render(cert(1), draft=True)
    assert "초안 · 직인 날인 전" in html and "(발급 시 부여)" in html and "직인" in html
    with pytest.raises(ValueError):
        cf.render(cert(1, status="발급", issue_no="HM-2026-000001"), draft=True)


def test_store_pdf_uploads_then_attaches_or_reissues(monkeypatch):
    calls = []
    monkeypatch.setattr(db, "upload_certificate_pdf", lambda p, d: calls.append(("up", p, len(d))))
    monkeypatch.setattr(db, "attach_certificate_file", lambda i, p, h: calls.append(("attach", i, p, h)))
    monkeypatch.setattr(db, "reissue_certificate", lambda i, p, h: calls.append(("reissue", i, p, h)) or "HM-2026-000007-R1")
    assert cf.store_pdf(7, PDF) is None
    assert [c[0] for c in calls] == ["up", "attach"] and calls[0][1] == calls[1][2] and calls[1][3] == cf.sha256_hex(PDF)
    assert cf.store_pdf(7, PDF, reissue=True) == "HM-2026-000007-R1"
    with pytest.raises(ValueError):
        cf.store_pdf(7, b"not a pdf")
    assert len(calls) == 4                                                      # 잘못된 파일은 올리지도 않음


def test_no_public_url_no_cache_no_service_key():
    src = "".join((ROOT / f).read_text(encoding="utf-8") for f in
                  ("core/db.py", "core/certificates.py", "pages/admin/approvals.py", "pages/worker/requests.py"))
    assert ".get_public_url(" not in src and "@st.cache" not in src and "st.cache_data(" not in src
    assert "st.cache_resource(" not in src and "SERVICE_ROLE" not in src.upper().replace("SERVICE_ROLE 키", "")
    assert db.SIGNED_URL_SECONDS == 60 and "create_signed_url(path, SIGNED_URL_SECONDS)" in src


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------
class Calls:
    def __init__(self):
        self.decide, self.signed, self.audits = [], [], []


@pytest.fixture
def fake(monkeypatch):
    calls = Calls()
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "scope_requests", lambda *a, **k: [])
    monkeypatch.setattr(db, "request_types", lambda: [])
    monkeypatch.setattr(db, "scope_leave_transactions", lambda y: [])
    monkeypatch.setattr(db, "scope_certificates", lambda statuses=None: [
        c for c in [cert(1), cert(2, file_path="2/00000000-0000-4000-8000-000000000000.pdf"),
                    cert(3, "발급", "3/00000000-0000-4000-8000-000000000001.pdf", "HM-2026-000003", "2026-08-01T01:00:00+00:00"),
                    cert(4, "발급", None, "HM-2026-S00001", "2026-11-20T01:00:00+00:00")]
        if not statuses or c["status"] in statuses])
    monkeypatch.setattr(db, "certificate_file_history", lambda ids: [
        {"id": 1, "request_id": 3, "issue_no": "HM-2026-000003", "file_path": "x", "file_uploaded_at": None,
         "issued_at": None, "replaced_at": "2026-12-03T01:00:00+00:00"}])
    monkeypatch.setattr(db, "decide_certificate", lambda i, s, r=None: calls.decide.append((i, s)))
    monkeypatch.setattr(db, "certificate_signed_url", lambda i, p: calls.signed.append((i, p)) or "https://signed.example/x?token=t")
    monkeypatch.setattr(db, "write_audit", lambda *a, **k: calls.audits.append(a))
    monkeypatch.setattr(db, "certificates_of", lambda eid: [
        cert(3, "발급", "3/00000000-0000-4000-8000-000000000001.pdf", "HM-2026-000003", "2026-08-01T01:00:00+00:00"),
        cert(4, "발급", None, "HM-2026-S00001", "2026-11-20T01:00:00+00:00"), cert(1)])
    monkeypatch.setattr(db, "requests_of", lambda *a, **k: [])
    monkeypatch.setattr(db, "organizations", lambda: ORGS)
    monkeypatch.setattr(db, "mark_certificate_received", lambda i: calls.decide.append((i, "수령 완료")))
    monkeypatch.setattr(db, "mark_certificate_downloaded", lambda i: calls.audits.append(("첫 내려받기", i)))
    monkeypatch.setattr(db, "request_history", lambda ids: [])
    return calls


ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase",
                   employee_id=6, hire_date="2025-03-01", job_type="조리원")


def run(path, user):
    at = AppTest.from_file(str(ROOT / path), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def test_admin_flow_draft_upload_issue(fake):
    at = run("pages/admin/approvals.py", ORG2)
    assert not at.exception, [e.value for e in at.exception]
    issue = [b for b in at.button if b.label == "③ 발급"]
    assert [b.disabled for b in issue] == [True, False]                          # 1: 파일 없음, 2: 파일 있음
    assert [b.label for b in at.get("download_button")].count("① 초안 내려받기 (인쇄·직인용 HTML)") == 2   # 발급 대기 2건
    assert any("실제 직인 스캔본을 시연 환경에 올리지 마세요" in w.value for w in at.warning)
    issue[1].click().run()
    assert fake.decide == [(2, "발급")]


def test_admin_issued_list_shows_retention_reissue_and_history(fake):
    at = run("pages/admin/approvals.py", ORG2)
    titles = [e.label for e in at.expander]
    assert any("HM-2026-000003" in t and "보관 기간 경과" in t for t in titles)     # 2026-08-01 발급 → 90일 지남
    assert any("HM-2026-S00001 (구 번호 체계)" in t and "예전 방식 발급 (PDF 없음)" in t and "보관 기간 경과" not in t
               for t in titles)
    assert [b.label for b in at.button].count("재발급") == 2
    assert any("이전 파일 · 발급번호 HM-2026-000003" in c.value for c in at.caption)
    view = [b for b in at.button if b.label == "PDF 확인 (60초 주소 만들기)"]
    view[-1].click().run()
    assert fake.signed[-1][0] == 3


def test_worker_downloads_only_uploaded_pdf_by_signed_url(fake):
    at = run("pages/worker/requests.py", WORKER)
    assert not at.exception, [e.value for e in at.exception]
    assert not at.get("download_button")                                         # HTML 생성 다운로드 없음
    assert any("예전 방식으로 발급되어 내려받을 PDF 가 없습니다" in i.value for i in at.info)
    [b for b in at.button if b.label == "증명서 PDF 내려받기"][0].click().run()
    assert fake.signed == [(3, "3/00000000-0000-4000-8000-000000000001.pdf")]
    assert ("첫 내려받기", 3) in fake.audits                                        # 홈 알림용 첫 내려받기 기록
    assert any("60초" in c.value for c in at.caption)


def test_signed_url_logs_request_number_and_action_only(monkeypatch):
    logged = []

    class Bucket:
        def create_signed_url(self, path, seconds):
            assert seconds == 60
            return {"signedURL": "https://signed.example/x"}

    class Client:
        class storage:
            @staticmethod
            def from_(name):
                assert name == "certificates"
                return Bucket()

    monkeypatch.setattr(db, "session_client", lambda: Client())
    monkeypatch.setattr(db, "write_audit", lambda *a, **k: logged.append(a))
    assert db.certificate_signed_url(3, "3/x.pdf") == "https://signed.example/x"
    assert logged == [("증명서 내려받기", "certificate_requests", "3", {})]


# ---------------------------------------------------------------------------
# 시연용 가상 PDF
# ---------------------------------------------------------------------------
def test_sample_pdf_is_valid_and_virtual():
    pdf = ROOT / "data" / "samples" / "가상증명서_시연용.pdf"
    data = pdf.read_bytes()
    assert cf.pdf_problems(pdf.name, data) == []
    script = (ROOT / "scripts" / "make_sample_certificate_pdf.py").read_text(encoding="utf-8")
    assert "가상 직인" in script and "시연용 · 효력 없음" in script


# ---------------------------------------------------------------------------
# 09: 명의·발급기관·번호·수령 방법·발급대장·알림
# ---------------------------------------------------------------------------
def test_signer_rule_first_level_or_hq():
    by_path = {o["path"]: o for o in ORGS}
    assert cf.signer_path("HQ.B.B1.O1") == "HQ.B" and cf.signer_path("HQ") == "HQ" and cf.signer_path("HQ.A") == "HQ.A"
    assert cf.signer_for(by_path, "HQ.B.B1.O1") == "B기관장(가상)" == cf.signer_for(by_path, "HQ.B.B1")
    assert cf.signer_for(by_path, "HQ") == "본부장(가상)"
    sql = (ROOT / "sql" / "09_certificate_issuing.sql").read_text(encoding="utf-8")
    assert "else 'HQ.' || split_part(p_path, '.', 2) end" in sql                       # SQL 과 같은 규칙


def test_issue_number_labels():
    assert cf.issue_no_text("HM-2026-S00001") == "HM-2026-S00001 (구 번호 체계)"
    assert cf.issue_no_text("B1-2026-0001") == "B1-2026-0001"
    assert cf.is_reissued("B1-2026-0001-R2") and not cf.is_reissued("B1-2026-0001")


def test_draft_and_issued_show_issuer_and_signer():
    html = cf.render(cert(1), draft=True, issuer_name="B-1기관", signer="B기관장(가상)")
    assert "발급기관: B-1기관" in html and "B기관장(가상)" in html and "B-1기관장" not in html
    issued = cf.render(cert(5, "발급", "5/x.pdf", "B1-2026-0001", "2026-12-06T01:00:00+00:00", signer="B기관장(가상)"),
                       issuer_name="B-1기관")
    assert "B1-2026-0001" in issued and "B기관장(가상)" in issued


def test_receive_status_and_home_count():
    pdf_new = cert(1, "발급", "1/x.pdf", "B1-2026-0001", "2026-12-06T01:00:00+00:00")
    pdf_seen = {**pdf_new, "id": 2, "first_downloaded_at": "2026-12-06T02:00:00+00:00"}
    visit = cert(3, "발급", None, "B1-2026-0002", "2026-12-06T01:00:00+00:00", method="방문 수령(원본)")
    visit_done = {**visit, "id": 4, "received_at": "2026-12-06T03:00:00+00:00"}
    assert [cf.receive_status(c) for c in (pdf_new, pdf_seen, visit, visit_done)] == \
        ["발급 완료 · 내려받기 전", "내려받음", "발급 완료 · 방문 수령 대기", "수령 완료"]
    assert cf.unseen_count([pdf_new, pdf_seen, visit, visit_done, cert(9)]) == 2


def test_ledger_sorted_masked_and_year_filtered():
    by_id = {o["id"]: o for o in ORGS}
    rows = cf.ledger_rows([
        cert(1, "발급", "1/x.pdf", "B1-2026-0002", "2026-12-06T01:00:00+00:00", org=12, signer="B기관장(가상)"),
        cert(2, "발급", None, "B-2026-0001", "2026-12-05T01:00:00+00:00", method="방문 수령(원본)", org=3, signer="B기관장(가상)"),
        cert(3, "발급", "3/x.pdf", "B1-2026-0001-R1", "2026-12-04T01:00:00+00:00", org=12, signer="B기관장(가상)"),
        cert(4, "발급", None, "HM-2026-S00001", "2026-11-20T01:00:00+00:00"),
        cert(5, "발급", "5/x.pdf", "B1-2025-0001", "2025-12-01T01:00:00+00:00", org=12),
        cert(6)], by_id, 2026)
    assert [r["발급번호"] for r in rows] == ["B-2026-0001", "B1-2026-0001-R1", "B1-2026-0002", "HM-2026-S00001 (구 번호 체계)"]
    assert list(rows[0]) == ["발급번호", "발급기관", "명의", "종류", "사번", "이름", "발급일", "수령 방법", "수령 여부", "재발급"]
    assert rows[1]["재발급"] == "예" and rows[0]["수령 여부"] == "발급 완료 · 방문 수령 대기"
    assert rows[0]["이름"] == "시****06" and "시연근로자06" not in str(rows)


@pytest.fixture
def fake09(fake, monkeypatch):
    certs = [cert(7, method="방문 수령(원본)"),
             cert(8, "발급", None, "B1-2026-0001", "2026-12-06T01:00:00+00:00", method="방문 수령(원본)", org=12,
                  signer="B기관장(가상)"),
             cert(9, "발급", "9/00000000-0000-4000-8000-000000000009.pdf", "B1-2026-0002", "2026-12-06T01:00:00+00:00",
                  org=12, signer="B기관장(가상)")]
    monkeypatch.setattr(db, "scope_certificates", lambda statuses=None: [c for c in certs if not statuses or c["status"] in statuses])
    monkeypatch.setattr(db, "certificates_of", lambda eid: certs)
    return fake


def test_visit_request_can_issue_without_pdf_and_mark_received(fake09):
    at = run("pages/admin/approvals.py", ORG2)
    assert not at.exception, [e.value for e in at.exception]
    issue = [b for b in at.button if b.label == "③ 발급"]
    assert [b.disabled for b in issue] == [False]                                 # 방문 수령은 PDF 없이 발급 가능
    assert any("발급기관: B-1기관" in c.value and "명의: B기관장(가상)" in c.value for c in at.caption)
    received = [b for b in at.button if b.label == "수령 완료"]
    assert len(received) == 1                                                      # 방문 수령·미수령 건만
    received[0].click().run()
    assert (8, "수령 완료") in fake09.decide


def test_ledger_tab_and_csv_logged(fake09):
    at = run("pages/admin/approvals.py", ORG2)
    tables = [d.value for d in at.dataframe if "발급번호" in d.value.columns]
    assert tables and list(tables[0]["발급번호"]) == ["B1-2026-0001", "B1-2026-0002"]
    assert list(tables[0]["명의"]) == ["B기관장(가상)"] * 2 and "시연근로자06" not in tables[0].to_string()
    csv = [b for b in at.get("download_button") if b.label == "CSV 내려받기"]
    assert csv                                                                     # on_click 으로 CSV 로그기록


def test_worker_sees_visit_status_and_home_card(fake09):
    at = run("pages/worker/requests.py", WORKER)
    assert any("발급 완료 · 방문 수령 대기" in i.value for i in at.info)
    assert [r for r in at.radio if r.label == "수령 방법"][0].options == ["PDF 내려받기", "방문 수령(원본)"]
    home = run("pages/worker/home.py", WORKER)
    assert any("새로 발급된 증명서" in m.value and "2건" in m.value for m in home.markdown)
