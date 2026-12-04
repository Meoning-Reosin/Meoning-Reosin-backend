"""전체 코스 목록 API 주소 (router 층). 로그인 없이 쓸 수 있다 (로그인하면 내 찜 여부가 채워짐).

GET /api/v1/course-feed   추천 코스 + 공개 코스 (홈 인기 여행 코스 TOP 10: size=10, 전체보기: 탭·정렬·거르기)
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.repository import UserRepository, get_user_repository
from app.core.deps import OptionalUser
from app.core.errors import get_language
from app.course_feed import schemas
from app.course_feed.service import CourseFeedService
from app.directions.legs import LegFinder, get_leg_finder
from app.itineraries.course_adds import CourseAddRepository, get_course_add_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.places.repository import PlaceRepository, get_place_repository
from app.places.schemas import Group
from app.public_courses.repository import CourseBookmarkRepository, get_course_bookmark_repository

router = APIRouter(prefix="/api/v1/course-feed", tags=["전체 코스"])


def get_course_feed_service(
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    bookmarks: Annotated[CourseBookmarkRepository, Depends(get_course_bookmark_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    legs: Annotated[LegFinder, Depends(get_leg_finder)],
    course_adds: Annotated[CourseAddRepository, Depends(get_course_add_repository)],
) -> CourseFeedService:
    return CourseFeedService(places, itineraries, bookmarks, users, legs, course_adds)


@router.get("", response_model=schemas.FeedCourseListResponse)
def list_course_feed(
    service: Annotated[CourseFeedService, Depends(get_course_feed_service)],
    lang: Annotated[str, Depends(get_language)],
    user: OptionalUser,
    type: Annotated[schemas.FeedType, Query(description="all(전체) / curated(추천 코스) / public(공개 코스)")] = "all",
    sort: Annotated[
        schemas.FeedSort,
        Query(description="popular(인기, 기본) / walk_time(이동 시간 짧은 순) / distance(거리 짧은 순) / latest(최신 공개 순)"),
    ] = "popular",
    category_id: Annotated[int | None, Query(description="카테고리로 거르기")] = None,
    group: Annotated[Group | None, Query(description="큰 묶음으로 거르기")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """추천 코스와 공개 코스를 한 목록으로. 카드의 type을 보고 상세 화면을 고른다."""
    return service.list_courses(
        user.id if user else None,
        lang=lang,
        type=type,
        sort=sort,
        category_id=category_id,
        group=group,
        page=page,
        size=size,
    )
