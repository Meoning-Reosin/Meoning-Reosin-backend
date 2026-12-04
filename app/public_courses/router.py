"""공개 코스 API 주소 (router 층). API 번호는 명세서의 API 목록 탭 번호다.

44. PUT    /api/v1/itineraries/{itinerary_id}/publication   일정 공개하기 (만든 사람만)
45. DELETE /api/v1/itineraries/{itinerary_id}/publication   비공개로 바꾸기
53. GET    /api/v1/public-courses                           전체 공개 코스 (로그인 선택)
54. GET    /api/v1/public-courses/{course_id}               공개 코스 상세 (로그인 선택)
55. PUT    /api/v1/public-courses/{course_id}/bookmark      공개 코스 찜하기
56. DELETE /api/v1/public-courses/{course_id}/bookmark      공개 코스 찜 해제
57. GET    /api/v1/bookmarks/courses                        찜한 공개 코스
58. POST   /api/v1/public-courses/{course_id}/copy          따라 걷기 (내 새 일정으로 복사)

주소가 여행 일정·찜 아래에도 있지만, 규칙이 공개 코스 하나로 모여 있어서 이 패키지에 둔다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.auth.repository import UserRepository, get_user_repository
from app.core.deps import CurrentUser, OptionalUser
from app.core.errors import get_language
from app.directions.legs import LegFinder, get_leg_finder
from app.itineraries.course_adds import CourseAddRepository, get_course_add_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.places.repository import PlaceRepository, get_place_repository
from app.public_courses import schemas
from app.public_courses.repository import CourseBookmarkRepository, get_course_bookmark_repository
from app.public_courses.service import PublicCourseService

router = APIRouter(prefix="/api/v1/public-courses", tags=["공개 코스"])
publication_router = APIRouter(prefix="/api/v1/itineraries", tags=["공개 코스"])
bookmarked_router = APIRouter(prefix="/api/v1/bookmarks", tags=["공개 코스"])


def get_public_course_service(
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    bookmarks: Annotated[CourseBookmarkRepository, Depends(get_course_bookmark_repository)],
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    legs: Annotated[LegFinder, Depends(get_leg_finder)],
    course_adds: Annotated[CourseAddRepository, Depends(get_course_add_repository)],
) -> PublicCourseService:
    return PublicCourseService(itineraries, bookmarks, places, users, legs=legs, course_adds=course_adds)


Service = Annotated[PublicCourseService, Depends(get_public_course_service)]
Lang = Annotated[str, Depends(get_language)]
Page = Annotated[int, Query(ge=1)]
Size = Annotated[int, Query(ge=1, le=100)]


# --- 44·45. 공개 / 비공개 ---
@publication_router.put("/{itinerary_id}/publication", response_model=schemas.PublicCourseDetail)
def publish(itinerary_id: int, user: CurrentUser, service: Service, lang: Lang):
    """일정을 전체 공개 코스에 올린다. 이미 공개했으면 그대로 200."""
    return service.publish(user.id, itinerary_id, lang=lang)


@publication_router.delete("/{itinerary_id}/publication", status_code=status.HTTP_204_NO_CONTENT)
def unpublish(itinerary_id: int, user: CurrentUser, service: Service):
    """공개 목록에서 내린다. 일정은 그대로."""
    service.unpublish(user.id, itinerary_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 53·54. 목록 / 상세 ---
@router.get("", response_model=schemas.PublicCourseListResponse)
def list_public_courses(
    service: Service,
    lang: Lang,
    user: OptionalUser,
    page: Page = 1,
    size: Size = 20,
    period: Annotated[
        schemas.RankingPeriod | None,
        Query(description="daily / weekly / monthly: 최근 1·7·30일 동안 받은 찜 수가 많은 순 (홈 TOP 10). 안 보내면 전체 찜 순"),
    ] = None,
):
    """찜 수가 많은 순, 같으면 최근에 공개한 순. period를 보내면 그 기간의 찜 수 순."""
    return service.list_courses(user.id if user else None, lang=lang, page=page, size=size, period=period)


@router.get("/{course_id}", response_model=schemas.PublicCourseDetail)
def get_public_course(course_id: int, service: Service, lang: Lang, user: OptionalUser):
    return service.get_course(user.id if user else None, course_id, lang=lang)


# --- 55·56. 찜 ---
@router.put("/{course_id}/bookmark", response_model=schemas.BookmarkResponse)
def bookmark_course(course_id: int, user: CurrentUser, service: Service):
    """이미 찜했어도 200. 바뀐 찜 수를 돌려준다."""
    return service.bookmark(user.id, course_id)


@router.delete("/{course_id}/bookmark", status_code=status.HTTP_204_NO_CONTENT)
def unbookmark_course(course_id: int, user: CurrentUser, service: Service):
    """찜하지 않았던 코스여도 204."""
    service.unbookmark(user.id, course_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 57. 찜한 공개 코스 ---
@bookmarked_router.get("/courses", response_model=schemas.PublicCourseListResponse)
def list_bookmarked_courses(user: CurrentUser, service: Service, lang: Lang, page: Page = 1, size: Size = 20):
    """최근에 찜한 것부터. 비공개로 바뀐 코스는 빠진다."""
    return service.list_bookmarked(user.id, lang=lang, page=page, size=size)


# --- 58. 따라 걷기 ---
@router.post("/{course_id}/copy", response_model=schemas.CopyResponse, status_code=status.HTTP_201_CREATED)
def copy_course(course_id: int, user: CurrentUser, service: Service):
    """코스를 내 새 일정으로 복사한다. 복사본이라 원래 코스가 바뀌어도 내 일정은 그대로."""
    return service.copy(user.id, course_id)
