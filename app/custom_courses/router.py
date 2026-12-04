"""맞춤코스 API 주소 (router 층).

GET /api/v1/custom-courses   내 찜으로 만든 맞춤코스 (로그인 필요: 비로그인은 401 → 화면은 로그인 안내)
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.core.deps import CurrentUser
from app.core.errors import get_language
from app.custom_courses import schemas
from app.custom_courses.service import CustomCourseService
from app.directions.legs import LegFinder, get_leg_finder
from app.places.repository import PlaceRepository, get_place_repository

router = APIRouter(prefix="/api/v1/custom-courses", tags=["맞춤코스"])


def get_custom_course_service(
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    bookmarks: Annotated[BookmarkRepository, Depends(get_bookmark_repository)],
    legs: Annotated[LegFinder, Depends(get_leg_finder)],
) -> CustomCourseService:
    return CustomCourseService(places, bookmarks, legs)


@router.get("", response_model=schemas.CustomCourseResponse)
def get_custom_courses(
    user: CurrentUser,
    service: Annotated[CustomCourseService, Depends(get_custom_course_service)],
    lang: Annotated[str, Depends(get_language)],
):
    """찜한 장소가 없으면 status=need_bookmarks. 있으면 찜한 장소 + 근처 장소 1~2곳으로 만든 코스 (지금은 임시 규칙)."""
    return service.get(user.id, lang=lang)
