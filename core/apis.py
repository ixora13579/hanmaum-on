"""공공 API 연동과 샘플 데이터 폴백 (설계서 8장, 7.3).

원칙
- 개인정보를 보내지도, 받아 저장하지도 않는다. 요청에는 날짜·기관 격자·측정소명·지역명·검색어 같은
  공개 값만 쓰고, 보내기 직전에 assert_public_params() 로 한 번 더 검사한다.
- 인증키는 코드에 넣지 않고 secrets.toml / 환경변수에서 읽는다 (core.config.read_setting).
  키 값은 결과·오류 메시지·로그에 절대 넣지 않는다.
- 키가 없거나, 네트워크 오류·시간 초과·점검 중·응답 형식 불일치면 예외로 멈추지 않고
  core/sample_data.json 의 샘플로 바꿔 ApiResult(source="sample", reason=...) 를 돌려준다.
- 결과는 공개 데이터라 프로세스 메모리에 짧게 캐시한다 (실데이터 1시간~1일, 샘플 5분).
- 연가 차감·보상 계산은 core/rules.py 가 한다. 여기서 받은 공휴일은 그 계산의 참고 입력일 뿐이다.

설정 이름 (.streamlit/secrets.toml 또는 환경변수)
- DATA_GO_KR_KEY : 공공데이터포털 인증키 (Decoding 키). 특일·기상청·에어코리아·KOSHA 공통
- SAFETYDATA_KEY : 재난안전데이터공유플랫폼 인증키 (긴급재난문자)
- LAW_OC         : 국가법령정보 공동활용 OC 값
- API_URL_<이름>  : 요청 주소 바꾸기 (예: API_URL_KOSHA_SEARCH). 요청 주소는 각 API 활용가이드로 확인한다.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.config import read_setting

KST = timezone(timedelta(hours=9))
SAMPLE_FILE = Path(__file__).with_name("sample_data.json")
DEFAULT_TIMEOUT = 5            # 초
SAMPLE_CACHE_TTL = 300         # 실패 시 같은 API를 계속 두드리지 않도록 샘플도 5분 캐시

KEY_DATA_GO_KR = "DATA_GO_KR_KEY"
KEY_SAFETYDATA = "SAFETYDATA_KEY"
KEY_LAW_OC = "LAW_OC"

# 요청 주소. None 은 공식 주소를 확인하지 못해 설정(API_URL_<이름>)이 필요한 항목.
ENDPOINTS: dict[str, str | None] = {
    "holidays":         "https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo",
    "forecast":         "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst",
    "weather_warnings": "https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList",
    "air_quality":      "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getMsrstnAcctoRltmMesureDnsty",
    "disaster_messages": "https://www.safetydata.go.kr/V2/api/DSSP-IF-00247",
    "law_search":       "https://www.law.go.kr/DRF/lawSearch.do",
    "law_service":      "https://www.law.go.kr/DRF/lawService.do",
    "disaster_cases":   "https://apis.data.go.kr/B552468/disaster_api02/getdisaster_api02",
    "kosha_search":     None,   # 안전보건법령 스마트검색: 공공데이터포털 상세 페이지의 요청주소를 설정
    "safety_materials": None,   # 안전보건자료 링크 서비스: 요청주소 설정 필요 (callApiId=1030 고정)
}

PROVIDERS = {
    "holidays": "한국천문연구원",
    "forecast": "기상청",
    "weather_warnings": "기상청",
    "air_quality": "한국환경공단 에어코리아",
    "disaster_messages": "행정안전부",
    "laws": "법제처",
    "law_article": "법제처",
    "kosha_search": "한국산업안전보건공단",
    "safety_materials": "한국산업안전보건공단",
    "disaster_cases": "한국산업안전보건공단",
}

TTL = {
    "holidays": 86400, "forecast": 3600, "weather_warnings": 1800, "air_quality": 3600,
    "disaster_messages": 600, "laws": 86400, "law_article": 86400,
    "kosha_search": 86400, "safety_materials": 86400, "disaster_cases": 86400,
}


# =============================================================================
# 결과·예외
# =============================================================================


class ApiError(Exception):
    """호출 실패. 메시지에는 키·요청 주소를 넣지 않는다."""


class MissingKey(ApiError):
    pass


class PrivacyGuardError(ValueError):
    """개인정보로 보이는 값을 외부로 보내려 할 때. 폴백하지 않고 바로 막는다 (코드 오류)."""


@dataclass(frozen=True)
class ApiResult:
    name: str
    provider: str
    source: str                # "live" | "sample"
    data: Any
    fetched_at: datetime
    reason: str | None = None  # 샘플로 바뀐 이유

    @property
    def is_live(self) -> bool:
        return self.source == "live"

    @property
    def label(self) -> str:
        """화면 출처 표시 (설계서 8장)."""
        if self.is_live:
            return f"자료: {self.provider}"
        return f"자료: {self.provider} · 샘플 데이터 ({self.reason})"


# =============================================================================
# 개인정보 가드
# =============================================================================

_AUTH_PARAMS = {"servicekey", "oc"}
_FORBIDDEN_PARAM_NAMES = {
    "name", "username", "empno", "employeeno", "employee_no", "사번", "성명", "이름",
    "phone", "tel", "mobile", "email", "rrn", "jumin", "juminno", "birth", "birthday",
    "address", "addr", "account", "accountno", "lat", "lon", "lng", "latitude", "longitude", "gps",
}
_PERSONAL_VALUE_PATTERNS = (
    re.compile(r"\d{6}-?[1-8]\d{6}"),                              # 주민등록번호
    re.compile(r"01[016789]-?\d{3,4}-?\d{4}"),                     # 휴대전화
    re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}"),                  # 이메일
)


def assert_public_params(params: dict) -> None:
    """요청 파라미터에 개인정보로 보이는 이름·값이 있으면 PrivacyGuardError."""
    for key, value in params.items():
        k = str(key).lower()
        if k in _AUTH_PARAMS:
            continue
        if k in _FORBIDDEN_PARAM_NAMES:
            raise PrivacyGuardError(f"개인정보로 보이는 파라미터는 보낼 수 없습니다: {key}")
        text = str(value)
        if any(p.search(text) for p in _PERSONAL_VALUE_PATTERNS):
            raise PrivacyGuardError(f"개인정보로 보이는 값은 보낼 수 없습니다: {key}")


# =============================================================================
# HTTP
# =============================================================================

HttpGet = Callable[[str, dict, float], Any]


def requests_get_json(url: str, params: dict, timeout: float) -> Any:
    """기본 HTTP GET. 실패는 키·주소가 드러나지 않는 ApiError 로 바꾼다."""
    import requests

    try:
        resp = requests.get(url, params=params, timeout=timeout, headers={"Accept": "application/json"})
    except requests.Timeout:
        raise ApiError("시간 초과") from None
    except requests.RequestException as e:
        raise ApiError(f"네트워크 오류({type(e).__name__})") from None
    if resp.status_code >= 500:
        raise ApiError(f"서버 오류(HTTP {resp.status_code}), 점검 중일 수 있음")
    if resp.status_code != 200:
        raise ApiError(f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        # 공공데이터포털은 키 오류 등을 JSON 요청에도 XML로 돌려준다
        m = re.search(r"<returnReasonCode>(\d+)</returnReasonCode>", resp.text[:2000])
        raise ApiError("JSON이 아닌 응답" + (f"(오류코드 {m.group(1)})" if m else "")) from None


# =============================================================================
# 샘플 데이터
# =============================================================================


@lru_cache(maxsize=1)
def _samples() -> dict:
    return json.loads(SAMPLE_FILE.read_text(encoding="utf-8"))


def sample_holidays(year: int) -> list[dict]:
    data = _samples()["holidays"]
    if str(year) in data:
        return [dict(h) for h in data[str(year)]]
    # 준비되지 않은 연도는 양력 고정 공휴일만 (설·추석·대체공휴일 없음)
    return [{"date": f"{year}-{md}", "name": name, "is_holiday": True, "substitute": False}
            for md, name in data["_fixed"]]


# =============================================================================
# 응답 파싱 도우미
# =============================================================================


def _data_go_kr_items(payload: Any) -> list[dict]:
    """공공데이터포털 표준 응답(response.header/body.items.item)에서 항목 목록."""
    resp = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(resp, dict):
        raise ApiError("응답 형식 불일치")
    header = resp.get("header") or {}
    code = str(header.get("resultCode", "00"))
    if code == "03":                      # NODATA_ERROR: 정상, 데이터 없음
        return []
    if code not in ("00", "0", "0000"):
        raise ApiError(f"API 오류 {code} {str(header.get('resultMsg', ''))[:40]}".strip())
    items = (resp.get("body") or {}).get("items")
    if not items:
        return []
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    return [i for i in items if isinstance(i, dict)]


def _find_records(obj: Any) -> list[dict]:
    """형식이 확실하지 않은 응답에서 첫 번째 dict 목록을 찾는다."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            return obj
        for x in obj:
            found = _find_records(x)
            if found:
                return found
    if isinstance(obj, dict):
        for v in obj.values():
            found = _find_records(v)
            if found:
                return found
    return []


def _find_key(obj: Any, key: str) -> Any:
    """중첩 응답에서 key 의 첫 값을 찾는다."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    if isinstance(obj, list):
        for x in obj:
            found = _find_key(x, key)
            if found is not None:
                return found
    return None


def _records(payload: Any) -> list[dict]:
    if isinstance(payload, dict) and "response" in payload:
        return _data_go_kr_items(payload)
    return _find_records(payload)


def _pick(d: dict, *keys: str) -> str | None:
    for k in keys:
        v = d.get(k)
        if v not in (None, "", "-"):
            return str(v).strip()
    return None


def _strip_html(text: str | None) -> str | None:
    if text is None:
        return None
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def _safe_link(url: str | None) -> str | None:
    """https 링크만 허용 (설계서 5.3, 7.4). http 는 https 로 올리고 그 외는 버린다."""
    if not url:
        return None
    url = url.strip()
    if url.startswith("https://"):
        return url
    if url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return None


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt_dt(compact: str | None) -> str | None:
    """'202611290500' / '20261129' → '2026-11-29 05:00' / '2026-11-29'."""
    if not compact:
        return None
    s = re.sub(r"\D", "", str(compact))
    if len(s) >= 12:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"
    if len(s) == 8:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return str(compact)


# =============================================================================
# 날씨 계산 (안전 정보용)
# =============================================================================

SKY = {"1": "맑음", "3": "구름많음", "4": "흐림"}
PTY = {"0": "없음", "1": "비", "2": "비/눈", "3": "눈", "4": "소나기"}
AIR_GRADE = {"1": "좋음", "2": "보통", "3": "나쁨", "4": "매우나쁨"}

# 체감온도 위험 단계 기준 (기관 기준으로 바꿀 수 있게 상수로 둔다)
HEAT_LEVELS = ((38, "위험"), (35, "경고"), (33, "주의"), (31, "관심"))
COLD_LEVELS = ((-20, "위험"), (-15, "경고"), (-10, "주의"), (-5, "관심"))
ADVICE = {
    "heat": "물·그늘·휴식을 지키고 가장 더운 시간대 옥외작업을 줄이세요.",
    "cold": "방한 장비를 착용하고 옥외작업 시간을 줄이며 따뜻한 쉼터에서 쉬세요.",
    "normal": "특이 위험 없음.",
}


def apparent_temperature(temp: float, humidity: float | None = None, wind_ms: float | None = None,
                         month: int | None = None) -> float:
    """체감온도(℃). 여름(5~9월)은 기상청 여름철 산식, 겨울은 풍속 냉각 산식."""
    if month is not None and 5 <= month <= 9 and humidity is not None:
        rh = humidity
        tw = (temp * math.atan(0.151977 * math.sqrt(rh + 8.313659)) + math.atan(temp + rh)
              - math.atan(rh - 1.67633) + 0.00391838 * rh ** 1.5 * math.atan(0.023101 * rh) - 4.686035)
        return round(-0.2442 + 0.55399 * tw + 0.45535 * temp - 0.0022 * tw ** 2
                     + 0.00278 * tw * temp + 3.0, 1)
    if wind_ms is not None and temp <= 10:
        v = wind_ms * 3.6
        if v >= 4.8:
            return round(13.12 + 0.6215 * temp - 11.37 * v ** 0.16 + 0.3965 * v ** 0.16 * temp, 1)
    return round(temp, 1)


def work_risk(apparent: float) -> dict:
    """체감온도로 옥외작업 위험 단계."""
    for limit, level in HEAT_LEVELS:
        if apparent >= limit:
            return {"kind": "폭염", "level": level, "advice": ADVICE["heat"]}
    for limit, level in COLD_LEVELS:
        if apparent <= limit:
            return {"kind": "한파", "level": level, "advice": ADVICE["cold"]}
    return {"kind": None, "level": "정상", "advice": ADVICE["normal"]}


def forecast_base(now: datetime) -> tuple[str, str]:
    """단기예보 발표시각(02·05·08·11·14·17·20·23시, 발표 후 약 10분 뒤 제공)."""
    t = now.astimezone(KST) - timedelta(minutes=10)
    hours = [h for h in (2, 5, 8, 11, 14, 17, 20, 23) if h <= t.hour]
    if not hours:
        t = t - timedelta(days=1)
        hour = 23
    else:
        hour = hours[-1]
    return t.strftime("%Y%m%d"), f"{hour:02d}00"


def _with_risk(fc: dict, month: int) -> dict:
    fc = dict(fc)
    if fc.get("temp") is not None:
        fc["apparent_temp"] = apparent_temperature(fc["temp"], fc.get("humidity"), fc.get("wind_ms"), month)
        fc["risk"] = work_risk(fc["apparent_temp"])
    return fc


_PERSONAL_MESSAGE = re.compile(r"실종|찾습니다|배회|목격|연락바랍니다")


def _drop_personal_messages(messages: list[dict]) -> list[dict]:
    """실종자 수배처럼 특정인을 묘사하는 재난문자는 받지도 보여 주지도 않는다."""
    return [m for m in messages
            if not _PERSONAL_MESSAGE.search(m.get("message") or "")
            and not any(p.search(m.get("message") or "") for p in _PERSONAL_VALUE_PATTERNS)]


# =============================================================================
# 클라이언트
# =============================================================================


class PublicApiClient:
    """공공 API 묶음. 시험에서는 settings·http_get·clock 을 바꿔 끼운다."""

    def __init__(self, settings: Callable[[str], str | None] = read_setting,
                 http_get: HttpGet = requests_get_json,
                 clock: Callable[[], datetime] | None = None,
                 use_cache: bool = True):
        self._settings = settings
        self._http_get = http_get
        self._clock = clock or (lambda: datetime.now(KST))
        self._use_cache = use_cache
        self._cache: dict[tuple, tuple[float, ApiResult]] = {}

    # --- 공통 ---------------------------------------------------------------

    def clear_cache(self) -> None:
        self._cache.clear()

    def _setting(self, name: str) -> str | None:
        try:
            value = self._settings(name)
        except Exception:
            return None
        return (value or "").strip() or None

    def _key(self, name: str) -> str:
        value = self._setting(name)
        if not value:
            raise MissingKey(f"인증키 미설정({name})")
        return value

    def _endpoint(self, name: str) -> str:
        url = self._setting(f"API_URL_{name.upper()}") or ENDPOINTS.get(name)
        if not url:
            raise ApiError(f"요청 주소 미설정(API_URL_{name.upper()})")
        if not url.startswith("https://"):
            raise ApiError("https 요청 주소만 사용할 수 있습니다")
        return url

    def _get(self, url: str, params: dict) -> Any:
        assert_public_params(params)
        return self._http_get(url, params, DEFAULT_TIMEOUT)

    def _run(self, name: str, provider_key: str, args: tuple, live: Callable[[], Any],
             sample: Callable[[], Any]) -> ApiResult:
        cache_key = (name, args)
        now_mono = time.monotonic()
        if self._use_cache and cache_key in self._cache:
            expires, cached = self._cache[cache_key]
            if now_mono < expires:
                return cached
        provider = PROVIDERS[provider_key]
        try:
            result = ApiResult(name, provider, "live", live(), self._clock())
            ttl = TTL[provider_key]
        except PrivacyGuardError:
            raise
        except ApiError as e:
            result = ApiResult(name, provider, "sample", sample(), self._clock(), str(e))
            ttl = SAMPLE_CACHE_TTL
        except Exception as e:  # 응답 구조가 예상과 다를 때 등: 화면이 멈추지 않게 샘플로
            result = ApiResult(name, provider, "sample", sample(), self._clock(),
                               f"응답 처리 실패({type(e).__name__})")
            ttl = SAMPLE_CACHE_TTL
        if self._use_cache:
            self._cache[cache_key] = (now_mono + ttl, result)
        return result

    # --- 1. 특일 정보 (한국천문연구원) ----------------------------------------

    def holidays(self, year: int) -> ApiResult:
        """공휴일·대체공휴일·국경일 휴일. 연차 차감 계산의 참고 입력."""
        def live():
            items = _data_go_kr_items(self._get(self._endpoint("holidays"), {
                "ServiceKey": self._key(KEY_DATA_GO_KR), "solYear": year,
                "numOfRows": 100, "_type": "json",
            }))
            out = []
            for i in items:
                d = re.sub(r"\D", "", str(i.get("locdate", "")))
                if len(d) != 8:
                    continue
                name = str(i.get("dateName", "")).strip()
                out.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "name": name,
                            "is_holiday": str(i.get("isHoliday", "Y")).upper() == "Y",
                            "substitute": "대체" in name})
            if not out:
                raise ApiError("빈 응답")
            return sorted(out, key=lambda h: h["date"])

        return self._run("holidays", "holidays", (year,), live, lambda: sample_holidays(year))

    # --- 2. 단기예보 (기상청) -------------------------------------------------

    def forecast(self, nx: int, ny: int) -> ApiResult:
        """기관 격자 좌표의 가장 가까운 예보 + 체감온도 위험 단계."""
        now = self._clock()

        def live():
            base_date, base_time = forecast_base(now)
            items = _data_go_kr_items(self._get(self._endpoint("forecast"), {
                "serviceKey": self._key(KEY_DATA_GO_KR), "dataType": "JSON", "pageNo": 1,
                "numOfRows": 1000, "base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny,
            }))
            if not items:
                raise ApiError("빈 응답")
            slots: dict[str, dict] = {}
            daily: dict[str, str] = {}
            for i in items:
                key = f"{i.get('fcstDate')}{i.get('fcstTime')}"
                slots.setdefault(key, {})[str(i.get("category"))] = str(i.get("fcstValue"))
                if i.get("category") in ("TMN", "TMX") and i.get("fcstDate") == now.strftime("%Y%m%d"):
                    daily[i["category"]] = str(i.get("fcstValue"))
            target = min((k for k in slots if k >= now.strftime("%Y%m%d%H00")), default=min(slots))
            s = slots[target]
            return _with_risk({
                "forecast_time": _fmt_dt(target),
                "temp": _num(s.get("TMP")),
                "min_temp": _num(daily.get("TMN")),
                "max_temp": _num(daily.get("TMX")),
                "sky": SKY.get(s.get("SKY", ""), None),
                "precipitation": PTY.get(s.get("PTY", ""), None),
                "pop": _num(s.get("POP")),
                "humidity": _num(s.get("REH")),
                "wind_ms": _num(s.get("WSD")),
            }, now.month)

        return self._run("forecast", "forecast", (nx, ny), live,
                         lambda: _with_risk(_samples()["forecast"], now.month))

    # --- 3. 기상특보 (기상청) -------------------------------------------------

    def weather_warnings(self, stn_id: str = "108", days: int = 3) -> ApiResult:
        """최근 기상특보 목록 (stn_id 108 = 전국)."""
        now = self._clock()

        def live():
            items = _data_go_kr_items(self._get(self._endpoint("weather_warnings"), {
                "serviceKey": self._key(KEY_DATA_GO_KR), "dataType": "JSON", "pageNo": 1,
                "numOfRows": 20, "stnId": stn_id,
                "fromTmFc": (now - timedelta(days=days)).strftime("%Y%m%d"),
                "toTmFc": now.strftime("%Y%m%d"),
            }))
            return [{"issued_at": _fmt_dt(_pick(i, "tmFc")), "title": _pick(i, "title") or ""}
                    for i in items if _pick(i, "title")]

        return self._run("weather_warnings", "weather_warnings", (stn_id, days), live,
                         lambda: [dict(w) for w in _samples()["weather_warnings"]])

    # --- 4. 긴급재난문자 (행정안전부) -------------------------------------------

    def disaster_messages(self, region: str | None = None, days: int = 1) -> ApiResult:
        """기관 소재 지역 재난문자. 특정인을 묘사하는 문자(실종 등)는 제외한다."""
        now = self._clock()

        def live():
            params = {"serviceKey": self._key(KEY_SAFETYDATA), "returnType": "json",
                      "pageNo": 1, "numOfRows": 30,
                      "crtDt": (now - timedelta(days=days - 1)).strftime("%Y%m%d")}
            if region:
                params["rgnNm"] = region
            payload = self._get(self._endpoint("disaster_messages"), params)
            records = payload.get("body") if isinstance(payload, dict) and isinstance(payload.get("body"), list) \
                else _records(payload)
            msgs = [{
                "sent_at": _fmt_dt(_pick(r, "CRT_DT", "crtDt", "create_date")),
                "region": _pick(r, "RCPTN_RGN_NM", "rcptnRgnNm", "location_name"),
                "category": _pick(r, "DST_SE_NM", "dstSeNm", "disaster_type"),
                "step": _pick(r, "EMRG_STEP_NM", "emrgStepNm"),
                "message": _pick(r, "MSG_CN", "msgCn", "msg"),
            } for r in records]
            if records and not any(m["message"] for m in msgs):
                raise ApiError("응답 형식 불일치")
            return _drop_personal_messages([m for m in msgs if m["message"]])

        return self._run("disaster_messages", "disaster_messages", (region, days), live,
                         lambda: _drop_personal_messages([dict(m) for m in _samples()["disaster_messages"]]))

    # --- 5. 대기오염 (에어코리아) ---------------------------------------------

    def air_quality(self, station: str) -> ApiResult:
        """기관 측정소의 실시간 미세먼지·초미세먼지·오존."""
        def live():
            items = _data_go_kr_items(self._get(self._endpoint("air_quality"), {
                "serviceKey": self._key(KEY_DATA_GO_KR), "returnType": "json", "numOfRows": 1,
                "pageNo": 1, "stationName": station, "dataTerm": "DAILY", "ver": "1.0",
            }))
            if not items:
                raise ApiError("측정값 없음")
            i = items[0]
            return {
                "station": station,
                "data_time": _pick(i, "dataTime"),
                "pm10": _num(i.get("pm10Value")),
                "pm25": _num(i.get("pm25Value")),
                "o3": _num(i.get("o3Value")),
                "pm10_grade": AIR_GRADE.get(str(i.get("pm10Grade"))),
                "pm25_grade": AIR_GRADE.get(str(i.get("pm25Grade"))),
                "o3_grade": AIR_GRADE.get(str(i.get("o3Grade"))),
                "khai_grade": AIR_GRADE.get(str(i.get("khaiGrade"))),
            }

        return self._run("air_quality", "air_quality", (station,), live,
                         lambda: dict(_samples()["air_quality"]))

    # --- 6. 국가법령정보 (법제처) ---------------------------------------------

    def _law_search_live(self, query: str, display: int) -> list[dict]:
        payload = self._get(self._endpoint("law_search"), {
            "OC": self._key(KEY_LAW_OC), "target": "law", "type": "JSON",
            "query": query, "display": display,
        })
        laws = (payload.get("LawSearch") or {}).get("law") if isinstance(payload, dict) else None
        if laws is None:
            raise ApiError("응답 형식 불일치")
        if isinstance(laws, dict):
            laws = [laws]
        out = []
        for l in laws:
            name = _pick(l, "법령명한글")
            if not name:
                continue
            out.append({
                "name": name,
                "ministry": _pick(l, "소관부처명"),
                "effective_date": _fmt_dt(_pick(l, "시행일자")),
                "law_id": _pick(l, "법령ID"),
                "mst": _pick(l, "법령일련번호"),
                # 응답의 상세링크에는 OC 값이 들어 있어 쓰지 않고 공개 주소를 만든다
                "link": "https://www.law.go.kr/법령/" + name.replace(" ", ""),
            })
        return out

    def search_laws(self, query: str, display: int = 10) -> ApiResult:
        """법령 검색 (근로기준법·산업안전보건법 등 참고)."""
        def sample():
            laws = [dict(l) for l in _samples()["laws"]]
            hit = [l for l in laws if query.replace(" ", "") in l["name"].replace(" ", "")]
            return hit or laws

        return self._run("laws", "laws", (query, display), lambda: self._law_search_live(query, display), sample)

    def law_article(self, law_name: str, article_no: int) -> ApiResult:
        """법령 조문 (예: 근로기준법 제60조). 샘플은 요약문."""
        def live():
            laws = [l for l in self._law_search_live(law_name, 20) if l["name"] == law_name and l["mst"]]
            if not laws:
                raise ApiError("법령을 찾지 못함")
            payload = self._get(self._endpoint("law_service"), {
                "OC": self._key(KEY_LAW_OC), "target": "law", "type": "JSON",
                "MST": laws[0]["mst"], "JO": f"{article_no:04d}00",
            })
            units = _find_key(payload, "조문단위")
            if isinstance(units, dict):
                units = [units]
            if not isinstance(units, list):
                raise ApiError("응답 형식 불일치")
            unit = next((u for u in units if str(u.get("조문번호")) == str(article_no)
                         and u.get("조문여부", "조문") == "조문"), None)
            if unit is None:
                raise ApiError("조문을 찾지 못함")
            parts = [str(unit.get("조문내용", ""))]
            hang = unit.get("항") or []
            for h in hang if isinstance(hang, list) else [hang]:
                if isinstance(h, dict) and h.get("항내용"):
                    parts.append(str(h["항내용"]))
            return {"law": law_name, "article": article_no,
                    "title": _pick(unit, "조문제목"),
                    "text": _strip_html("\n".join(p for p in parts if p)),
                    "link": f"https://www.law.go.kr/법령/{law_name.replace(' ', '')}/제{article_no}조"}

        def sample():
            s = _samples()["law_articles"].get(f"{law_name}:{article_no}")
            if s is None:
                return {"law": law_name, "article": article_no, "title": None,
                        "text": "샘플 요약이 없습니다. 법령 원문 링크를 확인하세요.",
                        "link": f"https://www.law.go.kr/법령/{law_name.replace(' ', '')}/제{article_no}조"}
            return {"law": law_name, "article": article_no, **s}

        return self._run("law_article", "law_article", (law_name, article_no), live, sample)

    # --- 7. 한국산업안전보건공단 ----------------------------------------------

    def _kosha_list(self, endpoint: str, params: dict, limit: int) -> list[dict]:
        payload = self._get(self._endpoint(endpoint), {
            "serviceKey": self._key(KEY_DATA_GO_KR), "pageNo": 1, "numOfRows": limit, **params,
        })
        records = _records(payload)
        out = []
        for r in records:
            title = _strip_html(_pick(r, "title", "TITLE", "ttl", "subject", "doc_title", "keyword", "name"))
            if not title:
                continue
            out.append({
                "title": title,
                "category": _pick(r, "category", "CATEGORY", "doc_type", "type", "kind"),
                "link": _safe_link(_pick(r, "url", "URL", "link", "LINK", "doc_url", "filepath")),
                "industry": _pick(r, "business", "industry", "upjong"),
                "summary": _strip_html(_pick(r, "contents", "content", "summary", "dsstr_cn", "description")),
            })
        if records and not out:
            raise ApiError("응답 형식 불일치")
        return out[:limit]

    def search_kosha(self, keyword: str, limit: int = 10) -> ApiResult:
        """안전보건법령 스마트검색 (법령·KOSHA GUIDE·자료). 요청주소 설정 필요."""
        def sample():
            items = [dict(x) for x in _samples()["kosha_search"]]
            hit = [x for x in items if keyword and keyword in x["title"]]
            return (hit or items)[:limit]

        return self._run("kosha_search", "kosha_search", (keyword, limit),
                         lambda: self._kosha_list("kosha_search", {"searchValue": keyword}, limit), sample)

    def safety_materials(self, limit: int = 10) -> ApiResult:
        """안전보건자료 링크 (교안·OPS·영상 등). 요청주소 설정 필요."""
        return self._run("safety_materials", "safety_materials", (limit,),
                         lambda: self._kosha_list("safety_materials", {"callApiId": "1030", "returnType": "json"}, limit),
                         lambda: [dict(x) for x in _samples()["safety_materials"]][:limit])

    def disaster_cases(self, limit: int = 20) -> ApiResult:
        """국내 재해사례 목록."""
        return self._run("disaster_cases", "disaster_cases", (limit,),
                         lambda: self._kosha_list("disaster_cases", {}, limit),
                         lambda: [dict(x) for x in _samples()["disaster_cases"]][:limit])

    def today_disaster_case(self, today: date | None = None) -> ApiResult:
        """오늘의 재해사례 1건 (TBM용). 날짜로 고르므로 하루 동안 같은 사례가 나온다."""
        res = self.disaster_cases()
        if not res.data:                       # 실제 응답이 비었으면 샘플 사례를 쓰고 출처도 샘플로 표시
            res = ApiResult(res.name, res.provider, "sample", [dict(x) for x in _samples()["disaster_cases"]],
                            res.fetched_at, res.reason or "응답에 재해사례 없음")
        cases = res.data
        day = today or self._clock().date()
        pick = cases[day.toordinal() % len(cases)]
        return ApiResult("today_disaster_case", res.provider, res.source, pick, res.fetched_at, res.reason)


# =============================================================================
# 편의 함수
# =============================================================================


def holiday_dates(result: ApiResult) -> set[date]:
    """공휴일 결과 → core.rules 계산에 넘길 날짜 집합."""
    return {date.fromisoformat(h["date"]) for h in result.data if h.get("is_holiday", True)}


_default_client: PublicApiClient | None = None


def client() -> PublicApiClient:
    """앱 전체에서 공유하는 기본 클라이언트 (공개 데이터만 캐시)."""
    global _default_client
    if _default_client is None:
        _default_client = PublicApiClient()
    return _default_client
