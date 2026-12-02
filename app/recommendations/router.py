"""추천 API 주소 (router 층). API 번호는 명세서의 API 목록 탭 번호다.

주소가 /api/v1/places/{place_id}/... 로 관광지 아래에 있지만, 추천 규칙이 따로 자라므로(AI 점수, RAG)
관광지 패키지와 나눠 이 패키지에 둔다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.deps import OptionalUser
from app.core.errors import get_language
from app.places.repository import PlaceRepository, get_place_repository
from app.places.congestion import CongestionService
from app.places.router import get_congestion_service, get_place_service
from app.places.service import PlaceService
from app.recommendations import schemas
from app.recommendations.explainer import Explainer, get_explainer, make_chip
from app.recommendations.scorer import AxisScorer, get_axis_scorer
from app.recommendations.service import RecommendationService

router = APIRouter(prefix="/api/v1/places", tags=["추천"])


def get_recommendation_service(
    repo: Annotated[PlaceRepository, Depends(get_place_repository)],
    places: Annotated[PlaceService, Depends(get_place_service)],
    scorer: Annotated[AxisScorer, Depends(get_axis_scorer)],
    congestion: Annotated[CongestionService, Depends(get_congestion_service)],
    explainer: Annotated[Explainer | None, Depends(get_explainer)],
) -> RecommendationService:
    return RecommendationService(repo, places, scorer, congestion=congestion, explainer=explainer)


Service = Annotated[RecommendationService, Depends(get_recommendation_service)]
Lang = Annotated[str, Depends(get_language)]


# --- 18. 다음 장소 추천 ---
@router.get("/{place_id}/recommendations", response_model=schemas.RecommendationResponse)
def recommend(
    place_id: int,
    service: Service,
    lang: Lang,
    user: OptionalUser,
    chip_axis: Annotated[str | None, Query(description="누른 칩의 축: era / building / religion / region (filters의 axis). 없으면 전체")] = None,
    chip_tag: Annotated[str | None, Query(max_length=100, description="누른 칩의 태그 (filters의 tag). 지역 칩은 생략")] = None,
    category_id: Annotated[int | None, Query(description="(예전 방식, 호환용) 누른 카테고리 칩. chip_axis가 있으면 무시")] = None,
    remaining_minutes: Annotated[int | None, Query(ge=1, le=1440, description="남은 여행 시간(분)")] = None,
    lat: Annotated[float | None, Query(ge=-90, le=90, description="현재 위치 위도. 없으면 지금 장소 기준")] = None,
    lng: Annotated[float | None, Query(ge=-180, le=180, description="현재 위치 경도")] = None,
    size: Annotated[int, Query(ge=1, le=50)] = 10,
):
    return service.recommend(
        place_id,
        lang=lang,
        user_id=user.id if user else None,
        category_id=category_id,
        chip_axis=chip_axis,
        chip_tag=chip_tag,
        remaining_minutes=remaining_minutes,
        lat=lat,
        lng=lng,
        size=size,
    )


# --- 19. 두 장소의 연결 설명 ---
@router.get("/{place_id}/relations/{target_place_id}", response_model=schemas.RelationResponse)
def relation(
    place_id: int,
    target_place_id: int,
    service: Service,
    lang: Lang,
    chip_axis: Annotated[str | None, Query(description="누른 칩의 축: era / building / religion / region. 없으면 칩 없음(전체)")] = None,
    chip_tag: Annotated[str | None, Query(max_length=100, description="누른 칩의 태그 글자 (지역 칩은 생략 가능)")] = None,
):
    return service.relation(place_id, target_place_id, lang=lang, chip=make_chip(chip_axis, chip_tag))
