"""서울 열린데이터광장 Open API.

1. 실시간 도시데이터 - 실시간 인구(citydata_ppltn): 혼잡도 (API 15)
   GET http://openapi.seoul.go.kr:8088/{KEY}/json/citydata_ppltn/1/5/{장소명}
   - 장소명은 서울시 주요 121장소 목록의 이름 (예: "광화문·덕수궁"). 우리 장소는 places.json의 congestion_area.
   - AREA_CONGEST_LVL: 여유 / 보통 / 약간 붐빔 / 붐빔, PPLTN_TIME: 기준 시각 (5분마다 갱신)
2. 문화행사 정보(culturalEventInfo): 서울 행사 소식 (API 34)
   GET http://openapi.seoul.go.kr:8088/{KEY}/json/culturalEventInfo/1/1000/
   - 최근 등록한 순. 한 번에 1000줄까지.

키 "sample"로는 광화문·덕수궁과 앞의 몇 줄만 볼 수 있다 (형식 확인용).
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from urllib.parse import quote

import httpx

from app.external.base import TTLCache, get_json

BASE = "http://openapi.seoul.go.kr:8088"
LEVELS = ("여유", "보통", "약간 붐빔", "붐빔")


@dataclass(frozen=True)
class CongestionReading:
    area_name: str
    level: str  # 여유 / 보통 / 약간 붐빔 / 붐빔
    message: str | None
    measured_at: datetime | None  # 서울시 기준 시각 (한국 시간, 시간대 없음)


@dataclass(frozen=True)
class CulturalEvent:
    title: str
    category: str | None  # 전시/미술, 축제 등
    district: str | None  # 종로구 등
    place_name: str | None
    start_date: date
    end_date: date
    image_url: str | None
    link_url: str | None  # 서울문화포털 행사 페이지
    is_free: bool | None
    lat: float | None
    lng: float | None


class SeoulOpenApi:
    def __init__(self, key: str, http: httpx.Client | None = None) -> None:
        self.key = key.strip()
        self.http = http or httpx.Client()
        self._congestion = TTLCache(ttl_seconds=5 * 60)  # 서울시가 5분마다 갱신
        self._events = TTLCache(ttl_seconds=6 * 60 * 60)
        self.events_fetched_at: datetime | None = None  # 문화행사를 마지막으로 받아 온 시각

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    # ------------------------------------------------------------------ 혼잡도
    def congestion(self, area_name: str) -> CongestionReading | None:
        if not self.enabled or not area_name:
            return None
        return self._congestion.get_or_load(area_name, lambda: self._load_congestion(area_name))

    def _load_congestion(self, area_name: str) -> CongestionReading | None:
        url = f"{BASE}/{self.key}/json/citydata_ppltn/1/5/{quote(area_name)}"
        data = get_json(self.http, url, name="서울 실시간 인구")
        rows = (data or {}).get("SeoulRtd.citydata_ppltn") or []
        if not rows:
            return None
        row = rows[0]
        level = row.get("AREA_CONGEST_LVL")
        if level not in LEVELS:
            return None
        return CongestionReading(
            area_name=row.get("AREA_NM") or area_name,
            level=level,
            message=row.get("AREA_CONGEST_MSG") or None,
            measured_at=_parse_datetime(row.get("PPLTN_TIME")),
        )

    # ------------------------------------------------------------------ 문화행사
    def cultural_events(self) -> list[CulturalEvent]:
        if not self.enabled:
            return []
        return self._events.get_or_load("all", self._load_events)

    def _load_events(self) -> list[CulturalEvent]:
        last = 5 if self.key == "sample" else 1000  # 샘플 키는 5줄까지만
        data = get_json(self.http, f"{BASE}/{self.key}/json/culturalEventInfo/1/{last}/", name="서울 문화행사")
        rows = ((data or {}).get("culturalEventInfo") or {}).get("row") or []
        events = []
        for row in rows:
            start, end = _parse_date(row.get("STRTDATE")), _parse_date(row.get("END_DATE"))
            if not row.get("TITLE") or start is None or end is None:
                continue
            events.append(
                CulturalEvent(
                    title=row["TITLE"].strip(),
                    category=row.get("CODENAME") or None,
                    district=row.get("GUNAME") or None,
                    place_name=row.get("PLACE") or None,
                    start_date=start,
                    end_date=end,
                    image_url=row.get("MAIN_IMG") or None,
                    link_url=row.get("HMPG_ADDR") or row.get("ORG_LINK") or None,
                    is_free={"무료": True, "유료": False}.get(row.get("IS_FREE")),
                    lat=_parse_float(row.get("LAT")),
                    lng=_parse_float(row.get("LOT")),
                )
            )
        if events:
            self.events_fetched_at = datetime.now(UTC)
        return events


def _parse_datetime(value: str | None) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M") if value else None
    except ValueError:
        return None


def _parse_date(value: str | None) -> date | None:
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def _parse_float(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None
