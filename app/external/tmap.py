"""SK TMAP 보행자 경로 = 실제 걷는 길 (API 14, 일정·코스 동선).

POST https://apis.openapi.sk.com/tmap/routes/pedestrian?version=1
- 헤더 appKey: TMAP_KEY
- 본문: startX·startY(출발 경도·위도), endX·endY, startName·endName, reqCoordType·resCoordType=WGS84GEO
- 응답: GeoJSON FeatureCollection
  - 첫 Point의 properties.totalDistance(미터)·totalTime(초)
  - LineString들의 coordinates([경도, 위도])를 이어 붙이면 전체 길

무료 한도가 하루 1,000건 안팎이라, 같은 두 좌표는 하루 동안 기억한다 (좌표는 소수 넷째 자리 ≈ 10m로 반올림).
키가 없거나, 한도를 넘었거나, 오류면 None → 부르는 쪽(directions/service.py)이 직선거리 어림값을 쓴다.
"""

from dataclasses import dataclass
from typing import Any

import httpx

from app.external.base import TTLCache, post_json

URL = "https://apis.openapi.sk.com/tmap/routes/pedestrian?version=1"
MAX_STRAIGHT_M = 20_000  # 이보다 먼 두 곳은 걷는 길을 묻지 않는다 (TMAP 보행자 경로 한계, 한도 아끼기)


@dataclass(frozen=True)
class WalkPath:
    distance_m: int
    seconds: int
    path: tuple[tuple[float, float], ...]  # (위도, 경도) 순서. 지도(Leaflet)에 바로 그릴 수 있게


def parse_route(data: Any) -> WalkPath | None:
    """TMAP 응답에서 거리·시간·길 좌표를 꺼낸다. 모양이 다르면 None."""
    features = (data or {}).get("features") if isinstance(data, dict) else None
    if not features:
        return None
    distance = seconds = None
    path: list[tuple[float, float]] = []
    for feature in features:
        geometry = feature.get("geometry") or {}
        props = feature.get("properties") or {}
        if distance is None and "totalDistance" in props:
            distance, seconds = props.get("totalDistance"), props.get("totalTime")
        if geometry.get("type") == "LineString":
            for lng, lat, *_ in geometry.get("coordinates") or []:
                point = (round(float(lat), 6), round(float(lng), 6))
                if not path or path[-1] != point:  # 구간이 이어지는 점은 한 번만
                    path.append(point)
    if distance is None or seconds is None or len(path) < 2:
        return None
    return WalkPath(distance_m=int(distance), seconds=int(seconds), path=tuple(path))


class TmapApi:
    def __init__(self, key: str, http: httpx.Client | None = None) -> None:
        self.key = key.strip()
        self.http = http or httpx.Client()
        self._cache = TTLCache(ttl_seconds=24 * 60 * 60, failure_ttl_seconds=10 * 60)

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def walk(self, start: tuple[float, float], end: tuple[float, float], start_name: str = "출발", end_name: str = "도착") -> WalkPath | None:
        """(위도, 경도) → (위도, 경도) 걷는 길. 못 받으면 None."""
        if not self.enabled:
            return None
        s = (round(start[0], 4), round(start[1], 4))
        e = (round(end[0], 4), round(end[1], 4))

        def load():
            body = {
                "startX": str(start[1]), "startY": str(start[0]), "endX": str(end[1]), "endY": str(end[0]),
                "startName": start_name, "endName": end_name, "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO",
            }
            return parse_route(post_json(self.http, URL, body, headers={"appKey": self.key}, name="TMAP 보행자 경로"))

        return self._cache.get_or_load((s, e), load)
