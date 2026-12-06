"""공개 코스 업무 규칙 (service 층).

규칙 (미결 사항 탭의 1차 안)
- Q-39: 공개 코스는 따로 복사해 두지 않고 여행 일정에 '공개' 표시만 한다.
        그래서 만든 사람이 일정을 고치면 공개 코스도 바로 바뀐다. 따라 걷기는 내 일정으로 복사한다.
- Q-40: 목록은 찜 수가 많은 순, 같으면 최근에 공개한 순.
- 홈 '인기 여행 코스 TOP 10': period(daily/weekly/monthly)를 보내면 최근 1·7·30일 동안 받은 찜 수가 많은 순.
  같으면 전체 찜 수, 그다음 최근에 공개한 순. 기간은 지금 시각에서 거꾸로 센다 (한국 날짜 0시 기준이 아님).
- 공개·비공개는 만든 사람만 (Q-36). 장소가 하나도 없으면 공개할 수 없다.
- 비공개로 바꾸면 목록·상세에서 사라진다(404). 찜 기록은 남겨 두고, 다시 공개하면 찜 수도 돌아온다.
- 탈퇴하면 그 사람의 일정(=공개 코스)과 그 사람이 한 찜이 지워진다 (Q-33).
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.auth.repository import UserRepository
from app.core.errors import AppError
from app.directions.legs import LegFinder
from app.directions.map_links import transit_links
from app.itineraries import errors as _itinerary_errors  # noqa: F401  ITINERARY_NOT_FOUND, FORBIDDEN 등록
from app.itineraries.repository import Itinerary, ItineraryRepository
from app.places.repository import PlaceRepository, pick
from app.public_courses import errors as _errors  # noqa: F401  오류 코드 등록
from app.itineraries.course_adds import CourseAddRepository
from app.itineraries.cover import chosen_place_id, cover_url
from app.public_courses import schemas
from app.public_courses.repository import CourseBookmarkRepository

PREVIEW_PLACE_NAMES = 3  # 카드에 보여 줄 장소 이름 수
PERIOD_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}  # 기간별 인기 순위에서 거꾸로 셀 날 수


def _now() -> datetime:
    return datetime.now(UTC)


class PublicCourseService:
    def __init__(
        self,
        itineraries: ItineraryRepository,
        bookmarks: CourseBookmarkRepository,
        places: PlaceRepository,
        users: UserRepository,
        clock: Callable[[], datetime] = _now,  # 테스트에서 "지금"을 정해 넣을 수 있게
        legs: LegFinder | None = None,  # 장소 사이 도보 (TMAP, 없으면 어림값)
        course_adds: CourseAddRepository | None = None,  # 코스 담긴 수 (#44)
    ) -> None:
        self.course_adds = course_adds or CourseAddRepository()
        self.clock = clock
        self.legs = legs or LegFinder()
        self.itineraries = itineraries
        self.bookmarks = bookmarks
        self.places = places
        self.users = users

    # ------------------------------------------------------------------ 44. 공개하기 / 45. 비공개
    def publish(self, user_id: int, itinerary_id: int, *, lang: str) -> schemas.PublicCourseDetail:
        itinerary = self._get_own(user_id, itinerary_id)
        if not self._place_ids(itinerary):
            raise AppError("EMPTY_ITINERARY")
        if not itinerary.is_public:  # 이미 공개했으면 공개 시각을 그대로 둔다
            itinerary = self.itineraries.update(itinerary.id, is_public=True, published_at=datetime.now(UTC))
        return self._detail(itinerary, user_id, lang)

    def unpublish(self, user_id: int, itinerary_id: int) -> None:
        itinerary = self._get_own(user_id, itinerary_id)
        if itinerary.is_public:
            self.itineraries.update(itinerary.id, is_public=False)

    # ------------------------------------------------------------------ 53. 목록 / 54. 상세
    def list_courses(
        self, user_id: int | None, *, lang: str, page: int, size: int, period: str | None = None
    ) -> schemas.PublicCourseListResponse:
        courses = [c for c in self.itineraries.list_public() if self._place_ids(c)]
        totals = self.bookmarks.counts()  # 코스마다 묻지 않고 한 번에
        recent = self.bookmarks.counts_since(self.clock() - timedelta(days=PERIOD_DAYS[period])) if period else {}
        courses.sort(
            key=lambda c: (-recent.get(c.id, 0), -totals.get(c.id, 0), -c.published_at.timestamp(), -c.id)
        )
        start = (page - 1) * size
        shown = courses[start : start + size]  # 카드는 응답에 나가는 코스만 만든다
        mine = self._my_course_ids(user_id)
        authors = self.users.profiles(c.owner_id for c in shown)
        cards = [
            self._card(c, user_id, lang, totals, mine, authors, recent.get(c.id, 0) if period else None) for c in shown
        ]
        return schemas.PublicCourseListResponse(
            items=cards, page=page, size=size, total=len(courses), ranking_period=period
        )

    def get_course(self, user_id: int | None, course_id: int, *, lang: str) -> schemas.PublicCourseDetail:
        return self._detail(self._get_public(course_id), user_id, lang)

    # ------------------------------------------------------------------ 55·56. 찜 / 57. 찜한 공개 코스
    def bookmark(self, user_id: int, course_id: int) -> schemas.BookmarkResponse:
        course = self._get_public(course_id)
        self.bookmarks.add(user_id, course.id)
        return schemas.BookmarkResponse(course_id=course.id, bookmark_count=self.bookmarks.count(course.id), is_bookmarked=True)

    def unbookmark(self, user_id: int, course_id: int) -> None:
        # 비공개로 바뀐 코스도 찜을 풀 수 있게 공개 여부는 따지지 않는다
        self.bookmarks.remove(user_id, course_id)

    def list_bookmarked(self, user_id: int, *, lang: str, page: int, size: int) -> schemas.PublicCourseListResponse:
        courses = [
            c
            for cid in self.bookmarks.list_itinerary_ids(user_id)
            if (c := self.itineraries.get(cid)) is not None and c.is_public and self._place_ids(c)
        ]
        start = (page - 1) * size
        totals = self.bookmarks.counts()
        mine = {c.id for c in courses}  # 찜한 코스 목록이라 모두 내가 찜한 것
        shown = courses[start : start + size]
        authors = self.users.profiles(c.owner_id for c in shown)
        cards = [self._card(c, user_id, lang, totals, mine, authors) for c in shown]
        return schemas.PublicCourseListResponse(
            items=cards, page=page, size=size, total=len(courses), ranking_period=None
        )

    # ------------------------------------------------------------------ 58. 따라 걷기
    def copy(self, user_id: int, course_id: int) -> schemas.CopyResponse:
        course = self._get_public(course_id)
        place_ids = self._place_ids(course)
        mine = self.itineraries.create(user_id, course.title, None)
        for place_id in place_ids:
            self.itineraries.add_item(mine.id, place_id, None)
        if chosen_place_id(course) in place_ids:  # 대표 사진도 그대로 (복사본이라 나중에 바꿔도 원래 코스는 그대로)
            self.itineraries.update(mine.id, thumbnail_place_id=chosen_place_id(course))
        if user_id != course.owner_id:  # 내 코스를 내가 복사한 것은 담긴 수에 넣지 않는다
            self.course_adds.record("public", course.id, user_id, mine.id)
        return schemas.CopyResponse(itinerary_id=mine.id, added_count=len(place_ids))

    # ------------------------------------------------------------------ 공통
    def _get_own(self, user_id: int, itinerary_id: int) -> Itinerary:
        itinerary = self.itineraries.get(itinerary_id)
        if itinerary is None:
            raise AppError("ITINERARY_NOT_FOUND")
        if itinerary.owner_id != user_id:
            raise AppError("FORBIDDEN")
        return itinerary

    def _get_public(self, course_id: int) -> Itinerary:
        course = self.itineraries.get(course_id)
        if course is None or not course.is_public or not self._place_ids(course):
            raise AppError("PUBLIC_COURSE_NOT_FOUND")
        return course

    def _place_ids(self, itinerary: Itinerary) -> list[int]:
        """방문 순서대로, 장소 데이터에 있는 장소만."""
        return [item.place_id for item in itinerary.items if self.places.get_place(item.place_id) is not None]

    def _author(self, itinerary: Itinerary, authors: dict | None = None) -> schemas.Author:
        """작성자. 목록은 미리 한 번에 받은 authors를 쓰고, 상세는 한 명만 가볍게 읽는다."""
        if authors is None:
            authors = self.users.profiles([itinerary.owner_id])
        user = authors.get(itinerary.owner_id)
        return schemas.Author(
            user_id=itinerary.owner_id,
            nickname=user.nickname if user else "",
            profile_image_url=user.profile_image_url if user else None,
        )

    def _route(
        self, itinerary: Itinerary, lang: str, *, wait: bool = True
    ) -> tuple[list[schemas.CoursePlace], int, int, int]:
        """장소 순서와 (관람 합계, 도보 합계, 거리 합계). 도보는 TMAP 값, wait=False(목록)면 모르는 구간은 어림값."""
        stops: list[schemas.CoursePlace] = []
        total_visit = total_walk = total_distance = 0
        places = [self.places.get_place(pid) for pid in self._place_ids(itinerary)]
        legs = self.legs.route(places, wait=wait)
        for order, place in enumerate(places, start=1):
            leg = legs[order - 2] if order > 1 else None
            if leg is not None:
                total_walk += leg.walk_minutes
                total_distance += leg.distance_m
            total_visit += place.expected_visit_minutes
            stops.append(
                schemas.CoursePlace(
                    order=order,
                    place_id=place.id,
                    name=pick(place.name, lang),
                    name_en=pick(place.name, "en"),
                    thumbnail_url=place.thumbnail_url,
                    lat=place.lat,
                    lng=place.lng,
                    expected_visit_minutes=place.expected_visit_minutes,
                    distance_m_from_previous=leg.distance_m if leg else None,
                    walk_minutes_from_previous=leg.walk_minutes if leg else None,
                    walk_source_from_previous=leg.source if leg else None,
                    transit_recommended=bool(leg and leg.transit_recommended),
                    transit_links=transit_links(places[order - 2], place) if leg and leg.transit_recommended else None,
                )
            )
        return stops, total_visit, total_walk, total_distance

    def _card(
        self,
        course: Itinerary,
        user_id: int | None,
        lang: str,
        totals: dict[int, int],
        mine: set[int],
        authors: dict,
        period_count: int | None = None,
    ) -> schemas.PublicCourseCard:
        """목록 카드 한 장. 찜 수(totals), 내가 찜한 코스(mine), 작성자(authors)는 부르는 쪽이 한 번에 받아 넘긴다."""
        stops, visit, walk, _ = self._route(course, lang, wait=False)  # 목록 카드
        return schemas.PublicCourseCard(
            course_id=course.id,
            title=course.title,
            author=self._author(course, authors),
            thumbnail_url=cover_url(course, self.places),
            place_count=len(stops),
            place_names=[s.name for s in stops[:PREVIEW_PLACE_NAMES]],
            total_minutes=visit + walk,
            bookmark_count=totals.get(course.id, 0),
            period_bookmark_count=period_count,
            is_bookmarked=course.id in mine,
            is_mine=user_id == course.owner_id,
            published_at=course.published_at,
        )

    def _my_course_ids(self, user_id: int | None) -> set[int]:
        """이 회원이 찜한 코스 번호 (로그인하지 않았으면 빈 집합)."""
        return set(self.bookmarks.list_itinerary_ids(user_id)) if user_id is not None else set()

    def _detail(self, course: Itinerary, user_id: int | None, lang: str) -> schemas.PublicCourseDetail:
        stops, visit, walk, distance = self._route(course, lang)
        return schemas.PublicCourseDetail(
            course_id=course.id,
            title=course.title,
            author=self._author(course),
            thumbnail_url=cover_url(course, self.places),
            place_count=len(stops),
            total_visit_minutes=visit,
            total_walk_minutes=walk,
            total_minutes=visit + walk,
            total_distance_m=distance,
            route_source="tmap" if all(s.walk_source_from_previous in (None, "tmap") for s in stops) else "estimate",
            bookmark_count=self.bookmarks.count(course.id),
            is_bookmarked=user_id is not None and self.bookmarks.is_bookmarked(user_id, course.id),
            is_mine=user_id == course.owner_id,
            published_at=course.published_at,
            updated_at=course.updated_at,
            places=stops,
        )
