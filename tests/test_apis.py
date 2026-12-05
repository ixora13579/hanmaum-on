"""core/apis.py 시험: 키 미설정·호출 실패 시 샘플 폴백, 정상 응답 파싱, 개인정보 가드."""

import re
from datetime import date, datetime
from pathlib import Path

import pytest
import requests

from core import apis
from core.apis import ApiError, KST, PrivacyGuardError, PublicApiClient

FAKE_KEY = "TEST-KEY-should-never-leak-1234567890"
NOW = datetime(2026, 11, 29, 14, 30, tzinfo=KST)
ALL_KEYS = {"DATA_GO_KR_KEY": FAKE_KEY, "SAFETYDATA_KEY": FAKE_KEY, "LAW_OC": "testoc"}


def settings(values=None):
    values = values or {}
    return lambda name: values.get(name)


class FakeHttp:
    """URL 조각별로 응답(또는 예외)을 돌려주고 호출 기록을 남긴다."""

    def __init__(self, routes=None, default=None):
        self.routes = routes or {}
        self.default = default
        self.calls = []

    def __call__(self, url, params, timeout):
        self.calls.append((url, dict(params)))
        for part, resp in self.routes.items():
            if part in url:
                return self._answer(resp)
        return self._answer(self.default)

    @staticmethod
    def _answer(resp):
        if isinstance(resp, Exception):
            raise resp
        if callable(resp):
            return resp()
        return resp


def make(http=None, keys=None, **kw):
    return PublicApiClient(settings=settings(keys), http_get=http or FakeHttp(), clock=lambda: NOW, **kw)


def all_calls(c):
    return [
        c.holidays(2026), c.forecast(60, 127), c.weather_warnings(), c.disaster_messages("서울특별시"),
        c.air_quality("중구"), c.search_laws("근로기준법"), c.law_article("근로기준법", 60),
        c.search_kosha("한랭"), c.safety_materials(), c.disaster_cases(), c.today_disaster_case(),
    ]


def dg(items, code="00"):
    """공공데이터포털 표준 응답."""
    return {"response": {"header": {"resultCode": code, "resultMsg": "OK"},
                         "body": {"items": {"item": items} if items is not None else "", "totalCount": 1}}}


# =============================================================================
# 1. 키 미설정 → 네트워크 호출 없이 샘플
# =============================================================================


def test_no_keys_all_apis_fall_back_to_sample_without_network():
    http = FakeHttp(default=AssertionError("호출되면 안 됨"))
    results = all_calls(make(http))
    assert http.calls == []
    for r in results:
        assert r.source == "sample" and not r.is_live, r.name
        assert "미설정" in r.reason, (r.name, r.reason)
        assert r.data, r.name
        assert "샘플 데이터" in r.label and r.provider in r.label


def test_missing_key_reason_names_the_setting_not_the_value():
    r = make().holidays(2026)
    assert r.reason == "인증키 미설정(DATA_GO_KR_KEY)"


def test_blank_key_counts_as_missing():
    r = make(keys={"DATA_GO_KR_KEY": "   "}).air_quality("중구")
    assert r.source == "sample" and "미설정" in r.reason


def test_settings_reader_errors_do_not_crash():
    def broken(_):
        raise RuntimeError("secrets 파일 손상")
    c = PublicApiClient(settings=broken, http_get=FakeHttp(), clock=lambda: NOW)
    assert c.holidays(2026).source == "sample"


# =============================================================================
# 2. 호출 실패 → 샘플 (네트워크 오류·시간 초과·점검·형식 불일치)
# =============================================================================


@pytest.mark.parametrize(
    "failure, reason_part",
    [
        (ApiError("네트워크 오류(ConnectionError)"), "네트워크 오류"),
        (ApiError("시간 초과"), "시간 초과"),
        (ApiError("서버 오류(HTTP 503), 점검 중일 수 있음"), "점검"),
        (ValueError("이상한 응답"), "응답 처리 실패"),
        (KeyError("x"), "응답 처리 실패"),
    ],
)
def test_call_failures_fall_back_to_sample(failure, reason_part):
    http = FakeHttp(default=failure)
    results = all_calls(make(http, ALL_KEYS))
    for r in results:
        assert r.source == "sample", r.name
        assert r.data, r.name
        if r.reason != "요청 주소 미설정(API_URL_KOSHA_SEARCH)" and "API_URL_" not in r.reason:
            assert reason_part in r.reason, (r.name, r.reason)


@pytest.mark.parametrize("payload", [{}, [], "점검 중입니다", {"unexpected": 1}, None])
def test_unexpected_payload_shapes_fall_back(payload):
    c = make(FakeHttp(default=payload), ALL_KEYS)
    for r in (c.holidays(2026), c.forecast(60, 127), c.air_quality("중구"), c.search_laws("근로기준법")):
        assert r.source == "sample", (r.name, payload)


def test_data_go_kr_error_code_falls_back():
    r = make(FakeHttp(default=dg(None, code="30")), ALL_KEYS).holidays(2026)
    assert r.source == "sample" and "API 오류 30" in r.reason


def test_endpoint_not_configured_uses_sample():
    r = make(keys=ALL_KEYS).search_kosha("한랭")
    assert r.source == "sample" and r.reason == "요청 주소 미설정(API_URL_KOSHA_SEARCH)"


def test_non_https_endpoint_override_is_refused():
    keys = {**ALL_KEYS, "API_URL_HOLIDAYS": "http://example.invalid/holidays"}
    http = FakeHttp(default=AssertionError("호출되면 안 됨"))
    r = make(http, keys).holidays(2026)
    assert r.source == "sample" and "https" in r.reason and http.calls == []


# --- 실제 HTTP 함수(requests) 오류 변환: 키·주소가 메시지에 드러나지 않아야 함 ----


class _Resp:
    def __init__(self, status=200, json_data=None, text=""):
        self.status_code, self._json, self.text = status, json_data, text

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


@pytest.mark.parametrize(
    "behaviour, expected",
    [
        (requests.Timeout(f"https://x?serviceKey={FAKE_KEY}"), "시간 초과"),
        (requests.ConnectionError(f"https://x?serviceKey={FAKE_KEY}"), "네트워크 오류(ConnectionError)"),
        (_Resp(503), "서버 오류(HTTP 503), 점검 중일 수 있음"),
        (_Resp(404), "HTTP 404"),
        (_Resp(200, None, "<OpenAPI_ServiceResponse><returnReasonCode>30</returnReasonCode>"), "JSON이 아닌 응답(오류코드 30)"),
    ],
)
def test_requests_errors_become_safe_api_errors(monkeypatch, behaviour, expected):
    def fake_get(url, params=None, timeout=None, headers=None):
        if isinstance(behaviour, Exception):
            raise behaviour
        return behaviour

    monkeypatch.setattr(requests, "get", fake_get)
    with pytest.raises(ApiError) as e:
        apis.requests_get_json("https://x", {"serviceKey": FAKE_KEY}, 1)
    assert str(e.value) == expected
    assert FAKE_KEY not in str(e.value)


def test_real_client_with_timeout_falls_back(monkeypatch):
    def fake_get(*a, **k):
        raise requests.Timeout("slow")

    monkeypatch.setattr(requests, "get", fake_get)
    c = PublicApiClient(settings=settings(ALL_KEYS), clock=lambda: NOW)   # 기본 HTTP 함수 사용
    r = c.weather_warnings()
    assert r.source == "sample" and r.reason == "시간 초과"


def test_reason_and_label_never_contain_key():
    http = FakeHttp(default=ApiError("네트워크 오류(ConnectionError)"))
    for r in all_calls(make(http, ALL_KEYS)):
        assert FAKE_KEY not in (r.reason or "") and FAKE_KEY not in r.label
        assert FAKE_KEY not in repr(r.data)


# =============================================================================
# 3. 정상 응답 → live, 샘플과 같은 모양으로 정리
# =============================================================================


def test_holidays_live_parsing():
    http = FakeHttp(default=dg([
        {"dateKind": "01", "dateName": "기독탄신일", "isHoliday": "Y", "locdate": 20261225, "seq": 1},
        {"dateKind": "01", "dateName": "대체공휴일", "isHoliday": "Y", "locdate": 20261005, "seq": 1},
    ]))
    r = make(http, ALL_KEYS).holidays(2026)
    assert r.source == "live" and r.reason is None and r.label == "자료: 한국천문연구원"
    assert r.data[0] == {"date": "2026-10-05", "name": "대체공휴일", "is_holiday": True, "substitute": True}
    assert set(r.data[0]) == set(apis.sample_holidays(2026)[0])
    url, params = http.calls[0]
    assert "SpcdeInfoService" in url and params["solYear"] == 2026


def test_single_item_dict_is_handled():
    r = make(FakeHttp(default=dg({"dateName": "한글날", "isHoliday": "Y", "locdate": "20261009"})), ALL_KEYS).holidays(2026)
    assert r.source == "live" and r.data[0]["date"] == "2026-10-09"


def test_forecast_live_parsing_and_risk():
    items = [{"fcstDate": "20261129", "fcstTime": "1500", "category": c, "fcstValue": v}
             for c, v in [("TMP", "-3"), ("SKY", "1"), ("PTY", "0"), ("POP", "0"), ("REH", "40"), ("WSD", "6")]]
    items += [{"fcstDate": "20261129", "fcstTime": "0600", "category": "TMN", "fcstValue": "-8.0"},
              {"fcstDate": "20261129", "fcstTime": "1500", "category": "TMX", "fcstValue": "0.0"}]
    http = FakeHttp(default=dg(items))
    r = make(http, ALL_KEYS).forecast(60, 127)
    assert r.source == "live"
    d = r.data
    assert (d["temp"], d["sky"], d["precipitation"], d["min_temp"]) == (-3.0, "맑음", "없음", -8.0)
    assert d["apparent_temp"] < d["temp"] and d["risk"]["kind"] == "한파"
    params = http.calls[0][1]
    assert (params["base_date"], params["base_time"], params["nx"], params["ny"]) == ("20261129", "1400", 60, 127)


def test_weather_warnings_live_and_nodata():
    r = make(FakeHttp(default=dg([{"title": "[특보] 한파주의보 발표", "tmFc": 202611290500, "stnId": "108"}])), ALL_KEYS).weather_warnings()
    assert r.source == "live" and r.data == [{"issued_at": "2026-11-29 05:00", "title": "[특보] 한파주의보 발표"}]
    empty = make(FakeHttp(default=dg(None, code="03")), ALL_KEYS).weather_warnings()
    assert empty.source == "live" and empty.data == []    # 특보 없음은 정상


def test_disaster_messages_live_drops_personal_messages():
    payload = {"header": {"resultCode": "00"}, "body": [
        {"SN": 1, "CRT_DT": "2026/11/29 07:10:00", "MSG_CN": "한파특보 발효 중. 동파 주의", "RCPTN_RGN_NM": "서울특별시 전체",
         "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "한파"},
        {"SN": 2, "CRT_DT": "2026/11/29 08:00:00", "MSG_CN": "실종된 OOO씨(80세)를 찾습니다 010-1234-5678", "RCPTN_RGN_NM": "서울특별시",
         "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "실종"},
    ]}
    http = FakeHttp(default=payload)
    r = make(http, ALL_KEYS).disaster_messages("서울특별시")
    assert r.source == "live" and len(r.data) == 1
    assert r.data[0]["category"] == "한파" and r.data[0]["sent_at"] == "2026-11-29 07:10"
    assert http.calls[0][1]["rgnNm"] == "서울특별시"


def test_air_quality_live_parsing_with_missing_values():
    r = make(FakeHttp(default=dg([{"dataTime": "2026-11-29 14:00", "pm10Value": "38", "pm25Value": "-",
                                    "o3Value": "0.025", "pm10Grade": "2", "pm25Grade": None, "khaiGrade": "2"}])),
             ALL_KEYS).air_quality("중구")
    assert r.source == "live"
    assert (r.data["pm10"], r.data["pm25"], r.data["pm10_grade"], r.data["pm25_grade"]) == (38.0, None, "보통", None)
    assert set(r.data) == set(apis._samples()["air_quality"])


def test_law_search_live_link_hides_oc():
    payload = {"LawSearch": {"totalCnt": "1", "law": {
        "법령명한글": "근로기준법", "법령ID": "001872", "법령일련번호": "265959", "시행일자": "20251023",
        "소관부처명": "고용노동부", "법령상세링크": "/DRF/lawService.do?OC=testoc&target=law&MST=265959"}}}
    r = make(FakeHttp(default=payload), ALL_KEYS).search_laws("근로기준법")
    assert r.source == "live" and r.data[0]["name"] == "근로기준법"
    assert r.data[0]["effective_date"] == "2025-10-23"
    assert "testoc" not in r.data[0]["link"] and r.data[0]["link"].startswith("https://www.law.go.kr/")


def test_law_article_live_parsing():
    search = {"LawSearch": {"law": [{"법령명한글": "근로기준법", "법령일련번호": "265959"}]}}
    service = {"법령": {"조문": {"조문단위": [
        {"조문번호": "60", "조문여부": "전문", "조문내용": "제4장"},
        {"조문번호": "60", "조문여부": "조문", "조문제목": "연차 유급휴가", "조문내용": "제60조(연차 유급휴가)",
         "항": [{"항내용": "① 사용자는 ..."}, {"항내용": "② 사용자는 ..."}]},
    ]}}}
    http = FakeHttp({"lawSearch": search, "lawService": service})
    r = make(http, ALL_KEYS).law_article("근로기준법", 60)
    assert r.source == "live" and r.data["title"] == "연차 유급휴가"
    assert "①" in r.data["text"] and "②" in r.data["text"]
    assert http.calls[1][1]["JO"] == "006000"


def test_kosha_endpoints_live_when_configured():
    keys = {**ALL_KEYS, "API_URL_KOSHA_SEARCH": "https://apis.example/kosha/search",
            "API_URL_SAFETY_MATERIALS": "https://apis.example/kosha/materials"}
    http = FakeHttp({
        "kosha/search": dg([{"title": "<b>한랭</b>질환 예방", "category": "KOSHA GUIDE", "url": "http://www.kosha.or.kr/x"}]),
        "kosha/materials": {"items": [{"title": "추락 예방 교안", "url": "javascript:alert(1)"}]},
        "disaster_api02": dg([{"keyword": "추락", "business": "건설", "contents": "<p>사다리 추락</p>"}]),
    })
    c = make(http, keys)
    s = c.search_kosha("한랭")
    assert s.source == "live" and s.data[0]["title"] == "한랭 질환 예방"
    assert s.data[0]["link"] == "https://www.kosha.or.kr/x"          # http → https
    m = c.safety_materials()
    assert m.source == "live" and m.data[0]["link"] is None           # 위험한 링크 제거
    assert http.calls[1][1]["callApiId"] == "1030"
    cases = c.disaster_cases()
    assert cases.source == "live" and cases.data[0]["summary"] == "사다리 추락"


def test_today_disaster_case_is_stable_for_a_day():
    c = make()
    a = c.today_disaster_case(date(2026, 11, 29))
    b = c.today_disaster_case(date(2026, 11, 29))
    assert a.data == b.data and a.source == "sample"


# =============================================================================
# 4. 개인정보 가드
# =============================================================================


@pytest.mark.parametrize(
    "params",
    [
        {"name": "홍길동"},
        {"employee_no": "demo-worker"},
        {"query": "900101-1234567"},
        {"query": "010-1234-5678"},
        {"query": "someone@example.com"},
        {"lat": 37.5},
    ],
)
def test_privacy_guard_blocks_personal_params(params):
    with pytest.raises(PrivacyGuardError):
        apis.assert_public_params(params)


def test_privacy_guard_allows_public_and_auth_params():
    apis.assert_public_params({"serviceKey": FAKE_KEY, "OC": "me@example.com", "stationName": "중구",
                               "base_date": "20261129", "nx": 60, "ny": 127, "query": "근로기준법"})


def test_privacy_violation_is_not_silently_swallowed():
    http = FakeHttp(default=AssertionError("호출되면 안 됨"))
    with pytest.raises(PrivacyGuardError):
        make(http, ALL_KEYS).search_laws("900101-1234567")
    assert http.calls == []


def test_every_real_request_passes_privacy_guard():
    http = FakeHttp(default=ApiError("x"))
    keys = {**ALL_KEYS, "API_URL_KOSHA_SEARCH": "https://a/b", "API_URL_SAFETY_MATERIALS": "https://a/c"}
    all_calls(make(http, keys, use_cache=False))
    assert len(http.calls) >= 10
    for _, params in http.calls:
        apis.assert_public_params(params)


# =============================================================================
# 5. 캐시·설정·연가 규칙 연계
# =============================================================================


def test_live_results_are_cached():
    http = FakeHttp(default=dg([{"dateName": "한글날", "isHoliday": "Y", "locdate": "20261009"}]))
    c = make(http, ALL_KEYS)
    c.holidays(2026)
    c.holidays(2026)
    assert len(http.calls) == 1
    c.clear_cache()
    c.holidays(2026)
    assert len(http.calls) == 2


def test_failed_calls_are_cached_briefly_too():
    http = FakeHttp(default=ApiError("시간 초과"))
    c = make(http, ALL_KEYS)
    c.air_quality("중구")
    c.air_quality("중구")
    assert len(http.calls) == 1


def test_keys_are_read_from_environment(monkeypatch):
    import streamlit

    from core import config

    # 로컬 .streamlit/secrets.toml 에 실제 키가 있어도 영향받지 않게 (실패 메시지에 키가 찍히지 않게)
    monkeypatch.setattr(streamlit, "secrets", {})
    monkeypatch.setenv("DATA_GO_KR_KEY", "  env-key  ")
    assert config.read_setting("DATA_GO_KR_KEY") == "env-key"
    monkeypatch.delenv("DATA_GO_KR_KEY")
    assert config.read_setting("DATA_GO_KR_KEY") is None


def test_no_hardcoded_keys_in_source():
    src = Path(apis.__file__).read_text(encoding="utf-8")
    assert not re.search(r"(serviceKey|ServiceKey|OC)\"?\s*[:=]\s*\"[A-Za-z0-9%+/=]{16,}\"", src)
    assert not re.search(r"[A-Za-z0-9%+]{60,}={0,2}", src)   # 공공데이터포털 키 형태의 긴 문자열


def test_sample_holidays_feed_leave_rules():
    from core import rules

    hol = apis.holiday_dates(make().holidays(2026))
    assert date(2026, 12, 25) in hol and date(2026, 10, 5) in hol
    e = rules.EmployeeProfile(date(2023, 3, 1))
    assert rules.count_leave_days(e, date(2026, 12, 24), date(2026, 12, 28), hol) == 2   # 설계서 5.2 예시
    assert rules.count_leave_days(e, date(2026, 9, 21), date(2026, 9, 25), hol) == 3    # 추석 연휴 제외


def test_sample_for_unprepared_year_has_fixed_holidays_only():
    names = {h["name"] for h in apis.sample_holidays(2030)}
    assert "기독탄신일" in names and "설날" not in names


# =============================================================================
# 6. 체감온도·위험 단계
# =============================================================================


def test_wind_chill_and_cold_risk():
    t = apis.apparent_temperature(-5, wind_ms=5, month=12)
    assert -12 < t < -10
    assert apis.work_risk(t)["level"] == "주의"


def test_summer_apparent_temperature_rises_with_humidity():
    dry = apis.apparent_temperature(33, humidity=30, month=7)
    humid = apis.apparent_temperature(33, humidity=80, month=7)
    assert humid > dry
    assert apis.work_risk(38.5)["level"] == "위험"
    assert apis.work_risk(20)["level"] == "정상"


@pytest.mark.parametrize(
    "now, expected",
    [
        (datetime(2026, 11, 29, 14, 30, tzinfo=KST), ("20261129", "1400")),
        (datetime(2026, 11, 29, 14, 5, tzinfo=KST), ("20261129", "1100")),   # 발표 직후 10분은 이전 회차
        (datetime(2026, 11, 29, 1, 0, tzinfo=KST), ("20261128", "2300")),
    ],
)
def test_forecast_base_time(now, expected):
    assert apis.forecast_base(now) == expected
