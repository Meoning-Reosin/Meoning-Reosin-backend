"""장소 좌표 → 혼잡도 지역(congestion_area) 이름.

서울시 실시간 도시데이터는 '주요 121장소' 단위로만 혼잡도를 준다. 장소마다 어느 지역의 혼잡도를 보여 줄지
사람이 적지 않아도 되도록, 서울시가 공개한 121장소 경계(data/seoul_congestion_areas.json)로 계산한다.

1. 장소가 들어 있는 지역이 있으면 그 지역. 여러 지역이 겹치면 가장 작은(가장 구체적인) 지역.
   예: 광화문·덕수궁 안이면서 종로·청계 관광특구 안이면 → 광화문·덕수궁
2. 어느 지역에도 들어 있지 않으면, 경계까지 MAX_DISTANCE_M 안의 가장 가까운 지역.
3. 그보다 멀면 None (혼잡도 화면에 "받아 오지 못했어요"로 보인다. 엉뚱한 지역 혼잡도보다 낫다).

거리는 서울 범위라 평면 근사(위도에 따라 경도 축소)로 충분하다 (오차 1% 미만).
"""

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "seoul_congestion_areas.json"
MAX_DISTANCE_M = 700  # 지역 밖 장소를 가장 가까운 지역에 붙여 줄 최대 거리 (도보 10분 정도)

_M_PER_DEG_LAT = 111_320.0

Ring = list[tuple[float, float]]  # [(경도, 위도), ...]


@dataclass(frozen=True)
class CongestionArea:
    code: str  # POI001
    name: str  # 서울시 API에 넣는 장소명 (예: 광화문·덕수궁)
    category: str  # 관광특구 / 고궁·문화유산 / 인구밀집지역 / 발달상권 / 공원
    rings: tuple[Ring, ...]  # 바깥 경계와 구멍. 짝홀 규칙으로 판단한다
    area_m2: float


@dataclass(frozen=True)
class AreaMatch:
    name: str
    inside: bool  # True: 지역 안, False: 지역 밖이지만 가까움
    distance_m: float  # 지역 안이면 0


def _to_xy(lng: float, lat: float, lat0: float) -> tuple[float, float]:
    """위경도 → 기준 위도 lat0 근처의 미터 평면 좌표."""
    return lng * _M_PER_DEG_LAT * math.cos(math.radians(lat0)), lat * _M_PER_DEG_LAT


def _ring_area_m2(ring: Ring) -> float:
    lat0 = ring[0][1]
    pts = [_to_xy(lng, lat, lat0) for lng, lat in ring]
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def _contains(rings: tuple[Ring, ...], lng: float, lat: float) -> bool:
    """짝홀 규칙: 점에서 오른쪽으로 그은 선이 경계를 홀수 번 지나면 안. 구멍(안쪽 고리)도 저절로 처리된다."""
    inside = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > lat) != (y2 > lat) and lng < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
    return inside


def _distance_m(rings: tuple[Ring, ...], lng: float, lat: float) -> float:
    """점에서 경계선까지 가장 짧은 거리(미터)."""
    px, py = _to_xy(lng, lat, lat)
    best = math.inf
    for ring in rings:
        pts = [_to_xy(x, y, lat) for x, y in ring]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
            dx, dy = x2 - x1, y2 - y1
            t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
            best = min(best, math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)))
    return best


@lru_cache(maxsize=1)
def load_areas() -> tuple[CongestionArea, ...]:
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    areas = []
    for a in data["areas"]:
        rings = tuple([(float(lng), float(lat)) for lng, lat in ring] for ring in a["rings"])
        outer = max(_ring_area_m2(r) for r in rings)
        holes = sum(_ring_area_m2(r) for r in rings) - outer
        areas.append(CongestionArea(a["code"], a["name"], a["category"], rings, outer - holes))
    return tuple(areas)


def find_area(lat: float, lng: float, *, max_distance_m: float = MAX_DISTANCE_M) -> AreaMatch | None:
    """장소 좌표에 맞는 혼잡도 지역. 위 1~3 규칙."""
    areas = load_areas()
    containing = [a for a in areas if _contains(a.rings, lng, lat)]
    if containing:
        return AreaMatch(min(containing, key=lambda a: a.area_m2).name, inside=True, distance_m=0.0)
    nearest = min(((_distance_m(a.rings, lng, lat), a) for a in areas), key=lambda pair: pair[0])
    if nearest[0] <= max_distance_m:
        return AreaMatch(nearest[1].name, inside=False, distance_m=round(nearest[0]))
    return None
