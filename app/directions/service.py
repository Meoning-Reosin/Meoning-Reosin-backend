"""길 찾기 규칙 (service 층).

- 걷는 길은 TMAP 보행자 경로에서 받는다. 못 받으면 직선거리 × 1.3 어림값과 직선 하나로 답한다 (화면이 깨지지 않게).
- 장소 여러 곳 동선은 장소 번호로만 받는다. 아무 좌표나 받지 않아서 TMAP 한도를 함부로 쓰지 못하고,
  장소 사이 길은 정해진 몇십 가지라 캐시가 잘 맞는다.
"""

import math
from urllib.parse import quote

from app.core.errors import AppError
from app.core.geo import DETOUR_FACTOR, distance_m, walk_minutes
from app.directions import schemas
from app.directions.map_links import naver_app_route, naver_web_search
from app.external.tmap import MAX_STRAIGHT_M, TmapApi
from app.places.repository import PlaceRepository, pick

MAX_ROUTE_PLACES = 15


class DirectionsService:
    def __init__(self, places: PlaceRepository, tmap: TmapApi) -> None:
        self.places = places
        self.tmap = tmap

    def _walk(
        self, start: tuple[float, float], end: tuple[float, float], start_name: str, end_name: str, *, persist: bool = True
    ) -> dict:
        """persist: 받은 길을 DB에도 기억할지 (장소 사이 True, 사용자 현재 위치 → 장소 False)"""
        straight = distance_m(*start, *end)
        found = self.tmap.walk(start, end, start_name, end_name, persist=persist) if 0 < straight <= MAX_STRAIGHT_M else None
        if found:
            return {
                "distance_m": found.distance_m,
                "walk_minutes": max(1, math.ceil(found.seconds / 60)),
                "path": list(found.path),
                "source": "tmap",
            }
        return {
            "distance_m": round(straight * DETOUR_FACTOR),
            "walk_minutes": walk_minutes(straight),
            "path": [start, end],
            "source": "estimate",
        }

    def _place(self, place_id: int):
        place = self.places.get_place(place_id)
        if place is None:
            raise AppError("PLACE_NOT_FOUND")
        return place

    def directions(self, place_id: int, lat: float, lng: float, *, lang: str) -> schemas.DirectionsResponse:
        place = self._place(place_id)
        name = pick(place.name, lang) or place.name["ko"]
        walk = self._walk((lat, lng), (place.lat, place.lng), "현재 위치", place.name["ko"], persist=False)
        return schemas.DirectionsResponse(
            place_id=place.id,
            mode="walk",
            **walk,
            map_links=schemas.MapLinks(
                naver_app=naver_app_route((lat, lng), "현재 위치", (place.lat, place.lng), place.name["ko"], "walk"),
                naver_transit_app=naver_app_route((lat, lng), "현재 위치", (place.lat, place.lng), place.name["ko"], "public"),
                naver=naver_web_search(place.name["ko"]),
                google=f"https://www.google.com/maps/dir/?api=1&destination={place.lat},{place.lng}&travelmode=walking"
                + f"&destination_name={quote(name)}",
            ),
        )

    def walk_route(self, place_ids: list[int]) -> schemas.WalkRouteResponse:
        if not 2 <= len(place_ids) <= MAX_ROUTE_PLACES:
            raise AppError("ROUTE_PLACES_INVALID")
        stops = [self._place(pid) for pid in place_ids]
        legs = []
        for a, b in zip(stops, stops[1:]):
            walk = self._walk((a.lat, a.lng), (b.lat, b.lng), a.name["ko"], b.name["ko"])
            legs.append(schemas.Leg(from_place_id=a.id, to_place_id=b.id, **walk))
        return schemas.WalkRouteResponse(
            place_ids=place_ids,
            legs=legs,
            total_distance_m=sum(leg.distance_m for leg in legs),
            total_walk_minutes=sum(leg.walk_minutes for leg in legs),
            source="tmap" if all(leg.source == "tmap" for leg in legs) else "estimate",
        )


def parse_place_ids(raw: str) -> list[int]:
    try:
        ids = [int(part) for part in raw.split(",") if part.strip()]
    except ValueError:
        raise AppError("ROUTE_PLACES_INVALID") from None
    if any(i < 1 for i in ids):
        raise AppError("ROUTE_PLACES_INVALID")
    return ids
