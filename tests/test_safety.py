"""안전보건 화면 시험 (설계서 5.1 안전보건, 8장, 7.3).

- 인증키가 없으면 샘플 데이터로 정상 표시되고, 키를 넣으라는 안내와 출처가 보인다
- 응답이 실패하면 '정보를 불러올 수 없습니다' 안내와 함께 샘플로 표시된다
- 화면 어디에도 인증키 값·요청 주소가 나오지 않는다
- 직원·기관 관리자·시스템 관리자·시연 모드 모두 열린다
"""

from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import apis, auth, db, safety
from core.apis import ApiError, ApiResult, KST, PublicApiClient

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "TEST-KEY-should-never-leak-1234567890"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=KST)

POINTS = [
    {"id": 1, "name": "본부", "path": "HQ", "weather_nx": 60, "weather_ny": 127, "air_station": "중구"},
    {"id": 3, "name": "B기관", "path": "HQ.B", "weather_nx": 61, "weather_ny": 125, "air_station": "송파구"},
    {"id": 12, "name": "B-1기관", "path": "HQ.B.B1", "weather_nx": 61, "weather_ny": 125, "air_station": "송파구"},
]


def result(source="sample", reason="인증키 미설정(DATA_GO_KR_KEY)", provider="기상청", data=None):
    return ApiResult("x", provider, source, data if data is not None else {}, NOW, reason if source == "sample" else None)


# ---------------------------------------------------------------------------
# 도우미
# ---------------------------------------------------------------------------
def test_pick_point_uses_my_org_or_default():
    p, mine = safety.pick_point(POINTS, "HQ.B.B1")
    assert (p["air_station"], mine) == ("송파구", True)
    p, mine = safety.pick_point(POINTS, "HQ.C")
    assert p == safety.DEFAULT_POINT and mine is False
    p, mine = safety.pick_point([{**POINTS[0], "air_station": None}], "HQ")
    assert mine is False                                   # 측정소가 비어 있으면 기본 위치


def test_worst_air_grade_and_advice():
    assert safety.worst_air_grade({"pm10_grade": "보통", "pm25_grade": "나쁨"}) == "나쁨"
    assert safety.worst_air_grade({"pm10_grade": None, "pm25_grade": None}) is None
    assert "마스크" in safety.AIR_ADVICE["나쁨"] and "미루" in safety.AIR_ADVICE["매우나쁨"]


def test_risk_and_summary_text():
    fc = {"apparent_temp": -11.2, "risk": {"kind": "한파", "level": "주의", "advice": "…"}}
    assert safety.risk_text(fc) == "🟠 한파 주의 (체감 -11.2℃)"
    assert safety.risk_text({"apparent_temp": 12.0, "risk": {"kind": None, "level": "정상"}}) == "🟢 정상 (체감 12℃)"
    assert safety.summary_line(fc, {"pm10_grade": "좋음", "pm25_grade": "보통"}) == "🟠 한파 주의 (체감 -11.2℃) · 🟢 미세먼지 보통"
    assert safety.risk_text(None) == "체감온도 정보 없음"


def test_data_notice_distinguishes_missing_key_and_failure():
    assert safety.data_notice([result("live"), result("live")]) is None
    kind, text = safety.data_notice([result(), result("live")])
    assert kind == "info" and "인증키 미설정" in text and "실제 자료로 바뀝니다" in text
    assert "아직 설정되지 않아" not in text                            # 뭉뚱그린 안내가 아니라 항목별 이유
    kind, text = safety.data_notice([result(reason="시간 초과", provider="한국환경공단 에어코리아")])
    assert kind == "warning" and "정보를 불러올 수 없습니다" in text and "에어코리아" in text
    assert safety.data_notice([None, result("live")]) is None
    # 요청 주소가 아직 설정되지 않은 자료(KOSHA 안전보건자료 등)는 '응답 실패'가 아니라 '설정 필요'로 안내
    kind, text = safety.data_notice([result(reason="요청 주소 미설정(API_URL_SAFETY_MATERIALS)")])
    assert kind == "info" and "불러올 수 없습니다" not in text


def test_source_caption():
    assert safety.source_caption(result("live")) == "자료: 기상청"
    assert safety.source_caption(result(), "예보 시각 -") == "자료: 기상청 · 샘플(가상) 데이터 · 예보 시각 -"


# ---------------------------------------------------------------------------
# 화면 (공공 API 는 가짜 클라이언트, DB 는 가짜 함수)
# ---------------------------------------------------------------------------
WORKER = auth.User("demo-worker6", "시연근로자06", "B-1기관", "HQ.B.B1", "worker", source="supabase",
                   employee_id=6, hire_date="2025-03-01", job_type="조리원")
ORG2 = replace(auth.DEMO_USERS["demo-org2"], source="supabase")
ADMIN = replace(auth.DEMO_USERS["demo-admin"], source="supabase")
NOTICES = [
    {"id": 1, "type": "안전", "title": "동절기 한파 대비 안전수칙", "display_name": "B기관",
     "start_at": "2026-11-28T00:00:00+00:00", "end_at": None},
    {"id": 2, "type": "일반", "title": "일반 공고", "display_name": "B기관",
     "start_at": "2026-11-28T00:00:00+00:00", "end_at": None},
]


def use_client(monkeypatch, settings=None, http_get=None):
    c = PublicApiClient(settings=settings or (lambda name: None),
                        http_get=http_get or (lambda url, params, timeout: (_ for _ in ()).throw(ApiError("시간 초과"))),
                        clock=lambda: NOW, use_cache=False)
    monkeypatch.setattr(apis, "_default_client", c)
    return c


@pytest.fixture
def connected(monkeypatch):
    monkeypatch.setattr(db, "session_client", lambda: object())
    monkeypatch.setattr(db, "org_weather_points", lambda: POINTS)
    monkeypatch.setattr(db, "notices", lambda: NOTICES)


def run(user):
    at = AppTest.from_file(str(ROOT / "pages" / "safety.py"), default_timeout=30)
    at.session_state["user"] = asdict(user)
    return at.run()


def texts(at):
    out = [m.value for m in at.markdown] + [c.value for c in at.caption] + [i.value for i in at.info] \
        + [w.value for w in at.warning] + [e.value for e in at.error] + [s.value for s in at.success]
    return "\n".join(str(x) for x in out)


@pytest.mark.parametrize("user", [WORKER, ORG2, ADMIN], ids=["worker", "org2_admin", "system_admin"])
def test_safety_page_without_key_shows_samples_notice_and_sources(monkeypatch, connected, user):
    use_client(monkeypatch)
    at = run(user)
    assert not at.exception, [e.value for e in at.exception]
    body = texts(at)
    assert "설정이 없어 **샘플(가상) 데이터**" in body or "설정이 없어 샘플(가상) 데이터" in body
    assert "인증키 미설정" in body and "아직 설정되지 않아" not in body
    assert "불러올 수 없습니다" not in body and not at.warning      # 키가 없을 뿐이면 경고가 아니라 안내
    for src in ("자료: 기상청 · 샘플(가상) 데이터", "자료: 한국환경공단 에어코리아 · 샘플(가상) 데이터",
                "자료: 한국산업안전보건공단 · 샘플(가상) 데이터", "자료: 행정안전부 · 샘플(가상) 데이터"):
        assert src in body, src
    assert "체감" in body and "미세먼지" in body and "동절기 한파 대비 안전수칙" in body
    assert "일반 공고" not in body                              # 안전·산안위 공고만 모아 봄
    assert not at.error                                        # 키가 없어도 오류 화면 없음


def test_worker_sees_own_org_only_and_officials_can_choose(monkeypatch, connected):
    use_client(monkeypatch)
    at = run(WORKER)
    assert not at.selectbox and at.subheader[0].value == "B-1기관 오늘의 작업 안전"
    at = run(ORG2)
    assert at.selectbox[0].label == "기관" and at.selectbox[0].value == "HQ.B.B1"


def test_failed_responses_show_unavailable_notice_without_key_or_url(monkeypatch, connected):
    keys = {"DATA_GO_KR_KEY": FAKE_KEY, "SAFETYDATA_KEY": FAKE_KEY}
    use_client(monkeypatch, settings=keys.get)                 # 키는 있지만 모든 호출이 시간 초과
    at = run(WORKER)
    assert not at.exception
    body = texts(at)
    assert "정보를 불러올 수 없습니다" in body
    assert FAKE_KEY not in body and "apis.data.go.kr" not in body and "safetydata.go.kr" not in body


def test_demo_mode_uses_default_point(monkeypatch):
    use_client(monkeypatch)
    monkeypatch.setattr(db, "session_client", lambda: None)
    at = run(auth.DEMO_USERS["demo-worker"])
    assert not at.exception
    body = texts(at)
    assert "기본 위치(본부)" in body and "자료: 기상청" in body


def test_page_does_not_use_streamlit_cache():
    src = (ROOT / "pages" / "safety.py").read_text(encoding="utf-8")
    assert "st.cache_data" not in src and "st.cache_resource" not in src and "service_role" not in src


def test_empty_live_disaster_cases_are_labelled_as_sample():
    """실제 응답이 비어 샘플 사례를 보여 주면 출처에도 샘플 표시 (가상 사례가 실제 자료처럼 보이지 않게)."""
    from core import apis

    client = apis.PublicApiClient(settings=lambda name: None, use_cache=False)
    live_empty = apis.ApiResult("disaster_cases", "한국산업안전보건공단", "live", [], client.disaster_cases().fetched_at)
    client.disaster_cases = lambda limit=20: live_empty
    r = client.today_disaster_case()
    assert not r.is_live and r.data and safety.source_caption(r).endswith("샘플(가상) 데이터")
