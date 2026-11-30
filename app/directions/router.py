"""길 찾기 API 주소 (router 층). API 번호는 명세서의 API 목록 탭 번호다.

14. GET /api/v1/places/{place_id}/directions?lat&lng   현재 위치 → 장소 걷는 길
63. GET /api/v1/routes/walk?place_ids=1,3,5           장소 여러 곳을 순서대로 걷는 길 (일정·공개 코스·추천 코스 지도)

로그인이 필요 없다. 장소 번호만 받으므로 일정 내용(권한)이 드러나지 않는다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.errors import get_language
from app.directions import errors as _errors  # noqa: F401  오류 코드 등록
from app.directions import schemas
from app.directions.service import DirectionsService, parse_place_ids
from app.external.deps import get_tmap_api
from app.external.tmap import TmapApi
from app.places.repository import PlaceRepository, get_place_repository

places_router = APIRouter(prefix="/api/v1/places", tags=["길 찾기"])
routes_router = APIRouter(prefix="/api/v1/routes", tags=["길 찾기"])


def get_directions_service(
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    tmap: Annotated[TmapApi, Depends(get_tmap_api)],
) -> DirectionsService:
    return DirectionsService(places, tmap)


Service = Annotated[DirectionsService, Depends(get_directions_service)]


# --- 14. 현재 위치 → 장소 ---
@places_router.get("/{place_id}/directions", response_model=schemas.DirectionsResponse)
def directions(
    place_id: int,
    service: Service,
    lang: Annotated[str, Depends(get_language)],
    lat: Annotated[float, Query(ge=-90, le=90, description="현재 위치 위도")],
    lng: Annotated[float, Query(ge=-180, le=180, description="현재 위치 경도")],
):
    return service.directions(place_id, lat, lng, lang=lang)


# --- 63. 장소 여러 곳 동선 ---
@routes_router.get("/walk", response_model=schemas.WalkRouteResponse)
def walk_route(
    service: Service,
    place_ids: Annotated[str, Query(max_length=200, description="방문 순서대로 장소 번호, 쉼표로 (2~15곳)")],
):
    return service.walk_route(parse_place_ids(place_ids))
