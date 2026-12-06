"""안전보건 화면 도우미 (설계서 5.1 안전보건, 8장 공공 API). 화면 코드와 분리한 순수 함수.

- 공공 API 호출·샘플 폴백은 core/apis.py 가 한다. 여기서는 결과를 화면 문구로 바꾼다.
- 기관 위치는 기관 테이블의 기상 격자(weather_nx·ny)와 대기 측정소(air_station)만 쓴다.
  개인 위치정보는 쓰지 않는다 (설계서 2장 위치정보 미수집).
- 안내 문구에는 인증키 값·요청 주소를 넣지 않는다 (설계서 7.3). ApiResult.reason 에는 설정 이름만 들어 있다.
"""

from __future__ import annotations

from collections.abc import Iterable

from core.apis import ApiResult

# 기관 위치 정보를 읽을 수 없을 때(시연 모드 등) 쓰는 기본 위치 (본부 시드 값과 같음)
DEFAULT_POINT = {"name": "기본 위치(본부)", "path": "HQ", "weather_nx": 60, "weather_ny": 127, "air_station": "중구"}

# 체감온도 위험 단계 → (아이콘, 화면 강조 종류)
LEVEL_STYLE = {
    "정상": ("🟢", "success"),
    "관심": ("🟡", "info"),
    "주의": ("🟠", "warning"),
    "경고": ("🔴", "error"),
    "위험": ("🔴", "error"),
}

AIR_ORDER = {"좋음": 1, "보통": 2, "나쁨": 3, "매우나쁨": 4}
AIR_ICON = {"좋음": "🔵", "보통": "🟢", "나쁨": "🟠", "매우나쁨": "🔴"}
AIR_ADVICE = {
    "좋음": "특이 위험 없음.",
    "보통": "특이 위험 없음.",
    "나쁨": "옥외작업 시 보건용 마스크(KF80 이상)를 착용하고, 옥외작업 시간을 줄이세요.",
    "매우나쁨": "보건용 마스크를 착용하고, 가능하면 옥외작업을 미루거나 실내 작업으로 바꾸세요.",
}

# 설정이 아직 없는 경우 (core/apis.py 의 MissingKey·요청 주소 미설정). 응답 실패와 구분해 안내한다.
NOT_CONFIGURED_PREFIXES = ("인증키 미설정", "요청 주소 미설정")


def point_usable(p: dict | None) -> bool:
    return bool(p) and p.get("weather_nx") is not None and p.get("weather_ny") is not None \
        and bool((p.get("air_station") or "").strip())


def pick_point(points: Iterable[dict], org_path: str | None) -> tuple[dict, bool]:
    """내 기관 위치. 없거나 좌표가 비어 있으면 (기본 위치, False)."""
    for p in points:
        if p.get("path") == org_path and point_usable(p):
            return p, True
    return DEFAULT_POINT, False


def worst_air_grade(air: dict | None) -> str | None:
    """미세먼지·초미세먼지 중 더 나쁜 등급."""
    if not air:
        return None
    grades = [g for g in (air.get("pm10_grade"), air.get("pm25_grade")) if g in AIR_ORDER]
    return max(grades, key=AIR_ORDER.get) if grades else None


def level_style(level: str | None) -> tuple[str, str]:
    return LEVEL_STYLE.get(level or "", ("⚪", "info"))


def risk_text(fc: dict | None) -> str:
    """'🟠 한파 주의 (체감 -11.2℃)' 같은 한 줄 요약."""
    if not fc or fc.get("apparent_temp") is None:
        return "체감온도 정보 없음"
    risk = fc.get("risk") or {}
    icon, _ = level_style(risk.get("level"))
    kind = f"{risk['kind']} " if risk.get("kind") else ""
    return f"{icon} {kind}{risk.get('level', '정상')} (체감 {fc['apparent_temp']:g}℃)"


def air_text(air: dict | None) -> str:
    grade = worst_air_grade(air)
    if not grade:
        return "미세먼지 정보 없음"
    return f"{AIR_ICON.get(grade, '')} 미세먼지 {grade}"


def summary_line(fc: dict | None, air: dict | None) -> str:
    """홈 카드용 한 줄: 체감온도 위험 단계 · 미세먼지 등급."""
    return f"{risk_text(fc)} · {air_text(air)}"


def data_notice(results: Iterable[ApiResult]) -> tuple[str, str] | None:
    """샘플 데이터가 섞였을 때 화면 상단 안내 (종류, 문구). 모두 실데이터면 None.

    - 인증키·요청 주소 미설정: 항목별로 어떤 설정이 없는지 보여 주고, 설정하면 실데이터로 바뀐다는 안내
    - 그 밖(응답 실패·시간 초과·주소 미설정 등): '정보를 불러올 수 없습니다' (설계서 8장)
    """
    samples = [r for r in results if r is not None and not r.is_live]
    if not samples:
        return None
    missing = [r for r in samples if (r.reason or "").startswith(NOT_CONFIGURED_PREFIXES)]
    failed = [r for r in samples if r not in missing]
    parts = []
    if missing:                                        # 항목별 실제 이유 (설정 이름만, 키 값은 없음)
        items = "; ".join(sorted({f"{r.provider} — {r.reason}" for r in missing}))
        parts.append(f"다음 자료는 설정이 없어 **샘플(가상) 데이터**로 표시합니다: {items}. "
                     "해당 설정을 넣으면 실제 자료로 바뀝니다.")
    if failed:
        items = "; ".join(sorted({f"{r.provider} — {r.reason or '응답 없음'}" for r in failed}))
        parts.append(f"일부 정보를 불러올 수 없습니다({items}). 잠시 후 다시 확인하세요. "
                     "그동안 샘플(가상) 데이터를 표시합니다.")
    return ("warning" if failed else "info"), "  \n".join(parts)


def source_caption(r: ApiResult, extra: str | None = None) -> str:
    """각 영역 아래 출처 표시 (설계서 8장: '자료: 기상청')."""
    text = f"자료: {r.provider}" + ("" if r.is_live else " · 샘플(가상) 데이터")
    return text + (f" · {extra}" if extra else "")
