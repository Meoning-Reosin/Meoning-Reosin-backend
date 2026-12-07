"""SK TMAP 보행자 경로 = 실제 걷는 길 (API 14, 일정·코스 동선).

POST https://apis.openapi.sk.com/tmap/routes/pedestrian?version=1
- 헤더 appKey: TMAP_KEY
- 본문: startX·startY(출발 경도·위도), endX·endY, startName·endName, reqCoordType·resCoordType=WGS84GEO
- 응답: GeoJSON FeatureCollection
  - 첫 Point의 properties.totalDistance(미터)·totalTime(초)
  - LineString들의 coordinates([경도, 위도])를 이어 붙이면 전체 길

무료 한도가 하루 1,000건이라 TMAP을 아껴 부른다 (12/7: 서버 메모리에만 기억해서 배포·재시작마다 다시 물어 매일 넘었다).
- 같은 두 좌표(소수 넷째 자리 ≈ 10m로 반올림)는 서버 메모리에 하루, DB(walk_paths)에 계속 기억한다.
  DB에 있으면 TMAP을 부르지 않는다. 사용자 현재 위치처럼 매번 다른 좌표는 DB에 넣지 않는다 (persist=False).
- 실패는 1시간 기억한다 (같은 실패를 계속 부르지 않게).
- 하루 한도를 넘었다는 응답(429)을 받으면 한국 시간 자정까지 TMAP을 부르지 않는다.
  초당 호출 제한 같은 다른 429는 1분만 쉰다.
키가 없거나, 한도를 넘었거나, 오류면 None → 부르는 쪽(directions/service.py, legs.py)이 직선거리 어림값을 쓴다.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.external.base import TIMEOUT_SECONDS, TTLCache, _mask
from app.external.walk_store import WalkStore

log = logging.getLogger("app.external")

URL = "https://apis.openapi.sk.com/tmap/routes/pedestrian?version=1"
MAX_STRAIGHT_M = 20_000  # 이보다 먼 두 곳은 걷는 길을 묻지 않는다 (TMAP 보행자 경로 한계, 한도 아끼기)
FAILURE_TTL_SECONDS = 60 * 60  # 실패한 두 좌표는 1시간 동안 다시 묻지 않는다
RATE_LIMIT_PAUSE_SECONDS = 60  # 하루 한도가 아닌 429(초당 제한 등)는 1분만 쉰다
KST = timezone(timedelta(hours=9))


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


def seconds_until_kst_midnight(now: datetime | None = None) -> float:
    """지금부터 한국 시간 다음 자정까지 몇 초 (TMAP 하루 한도는 자정에 다시 채워진다)"""
    now = (now or datetime.now(KST)).astimezone(KST)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return (midnight - now).total_seconds()


def is_daily_quota(body: str) -> bool:
    """429 응답 본문이 하루 한도 초과인지 (SK OpenAPI는 code에 QUOTA를 담는다). 아니면 초당 제한 등으로 본다."""
    return "quota" in body.lower()


class TmapApi:
    def __init__(
        self,
        key: str,
        http: httpx.Client | None = None,
        store: WalkStore | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.key = key.strip()
        self.http = http or httpx.Client()
        self.store = store
        self.clock = clock
        self._cache = TTLCache(ttl_seconds=24 * 60 * 60, failure_ttl_seconds=FAILURE_TTL_SECONDS, clock=clock)
        self._paused_until = 0.0  # clock 기준. 이 시각 전에는 TMAP을 부르지 않는다
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    @property
    def paused(self) -> bool:
        return self.clock() < self._paused_until

    def walk(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        start_name: str = "출발",
        end_name: str = "도착",
        *,
        persist: bool = True,
    ) -> WalkPath | None:
        """(위도, 경도) → (위도, 경도) 걷는 길. 못 받으면 None.
        persist: 받은 길을 DB에도 둘지 (장소 사이 길 True, 현재 위치 → 장소 False)
        """
        if not self.enabled:
            return None
        key = ((round(start[0], 4), round(start[1], 4)), (round(end[0], 4), round(end[1], 4)))

        def load():
            if persist and self.store is not None:
                saved = self.store.get(key)
                if saved is not None:
                    return WalkPath(distance_m=saved[0], seconds=saved[1], path=saved[2])
            if self.paused:  # 한도를 넘었으면 묻지 않고 어림값으로 (실패로 1시간 기억)
                return None
            body = {
                "startX": str(start[1]), "startY": str(start[0]), "endX": str(end[1]), "endY": str(end[0]),
                "startName": start_name, "endName": end_name, "reqCoordType": "WGS84GEO", "resCoordType": "WGS84GEO",
            }
            found = parse_route(self._post(body))
            if found is not None and persist and self.store is not None:
                self.store.put(key, found.distance_m, found.seconds, found.path)
            return found

        return self._cache.get_or_load(key, load)

    def _post(self, body: dict) -> Any | None:
        try:
            response = self.http.post(URL, json=body, headers={"appKey": self.key}, timeout=TIMEOUT_SECONDS)
        except httpx.HTTPError as exc:
            log.warning("TMAP 보행자 경로 호출 실패: %s", type(exc).__name__)
            return None
        if response.status_code == 429:
            text = response.text[:300]
            daily = is_daily_quota(text)
            pause = seconds_until_kst_midnight() if daily else RATE_LIMIT_PAUSE_SECONDS
            with self._lock:
                self._paused_until = max(self._paused_until, self.clock() + pause)
            log.warning(
                "TMAP %s → %d초 동안 부르지 않고 어림값을 씁니다: %s",
                "하루 한도 초과" if daily else "호출 제한",
                int(pause),
                _mask(text),
            )
            return None
        if response.status_code != 200:
            log.warning("TMAP 보행자 경로 응답 %s: %s", response.status_code, _mask(response.text[:200]))
            return None
        try:
            return response.json()
        except ValueError:
            log.warning("TMAP 보행자 경로 JSON이 아닌 응답: %s", _mask(response.text[:200]))
            return None
