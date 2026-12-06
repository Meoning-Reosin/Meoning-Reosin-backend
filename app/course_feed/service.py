"""전체 코스 목록 규칙 (service 층).

- 추천 코스(places 데이터)와 공개 코스(공개한 여행 일정)를 같은 카드 모양으로 합친다.
- 등록인: 추천 코스는 "WALK CREATOR CREW", 공개 코스는 만든 회원의 닉네임 (12/4 회의).
- 정렬 (sort)
  - popular (기본, 홈 TOP 10): 담긴 수 → 찜 수 → 추천 코스 먼저 → 최근 공개 순.
    담긴 수(itinerary_count)는 그 코스를 일정에 담은 회원 수 (app/itineraries/course_adds.py, 이슈 #44).
  - walk_time: 장소 사이 도보 시간이 짧은 순 (관람 시간은 빼고 '이동'만 비교)
  - distance: 장소 사이 거리 합계가 짧은 순
  - latest: 최근에 공개한 순. 공개 시각이 없는 추천 코스는 뒤에 번호 순으로
  같은 값이면 늘 같은 순서가 되도록 마지막에 (종류, 번호)로 정한다.
- 거르기: category_id·group. 추천 코스는 코스에 붙은 카테고리·그룹으로,
  공개 코스는 코스에 든 장소 중 하나라도 그 카테고리·그룹이면 남긴다.
- 거리·도보 시간은 다른 화면과 같은 TMAP 값이다 (app/directions/legs.py).
  목록이라 아직 받지 않은 구간은 어림값(route_source=estimate)으로 답하고, 다음 요청부터 TMAP 값이 나온다.
"""

from dataclasses import dataclass
from datetime import datetime

from app.auth.repository import UserRepository
from app.directions.legs import LegFinder, route_source
from app.course_feed import schemas
from app.itineraries.course_adds import CourseAddRepository
from app.itineraries.cover import cover_url
from app.itineraries.repository import Itinerary, ItineraryRepository
from app.places.repository import Course, Place, PlaceRepository, pick
from app.public_courses.repository import CourseBookmarkRepository

OFFICIAL_AUTHOR = "WALK CREATOR CREW"
PREVIEW_PLACE_NAMES = 3


@dataclass(frozen=True)
class _Entry:
    """정렬·거르기에 쓰는 값과 카드."""

    card: schemas.FeedCourseCard
    category_ids: frozenset[int]
    groups: frozenset[str]


class CourseFeedService:
    def __init__(
        self,
        places: PlaceRepository,
        itineraries: ItineraryRepository,
        bookmarks: CourseBookmarkRepository,
        users: UserRepository,
        legs: LegFinder | None = None,
        course_adds: CourseAddRepository | None = None,
    ) -> None:
        self.course_adds = course_adds or CourseAddRepository()
        self._add_counts: dict[str, dict[int, int]] = {}  # 요청마다 list_courses가 채운다 (서비스는 요청마다 새로 만듦)
        self._bookmark_counts: dict[int, int] = {}  # 공개 코스 찜 수. 위와 같이 요청마다 한 번에 받는다
        self._my_bookmarks: set[int] = set()  # 이 회원이 찜한 공개 코스 번호
        self._authors: dict = {}  # 공개 코스 작성자 (회원 번호 → 닉네임·사진). 요청마다 한 번에 받는다
        self.legs = legs or LegFinder()
        self.places = places
        self.itineraries = itineraries
        self.bookmarks = bookmarks
        self.users = users

    def list_courses(
        self,
        user_id: int | None,
        *,
        lang: str,
        type: str = "all",
        sort: str = "popular",
        category_id: int | None = None,
        group: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> schemas.FeedCourseListResponse:
        entries: list[_Entry] = []
        self._add_counts = {kind: self.course_adds.counts(kind) for kind in ("curated", "public")}
        if type in ("all", "public"):  # 코스마다 묻지 않게 찜 수와 내 찜을 한 번에 받는다
            self._bookmark_counts = self.bookmarks.counts()
            self._my_bookmarks = set(self.bookmarks.list_itinerary_ids(user_id)) if user_id is not None else set()
        if type in ("all", "curated"):
            entries += [e for c in self.places.list_courses() if (e := self._curated(c, lang)) is not None]
        if type in ("all", "public"):
            publics = self.itineraries.list_public()
            self._authors = self.users.profiles(c.owner_id for c in publics)  # 작성자를 코스마다 묻지 않게
            entries += [e for c in publics if (e := self._public(c, user_id, lang)) is not None]

        entries = [
            e
            for e in entries
            if (category_id is None or category_id in e.category_ids) and (group is None or group in e.groups)
        ]
        entries.sort(key=_SORT_KEYS[sort])
        start = (page - 1) * size
        return schemas.FeedCourseListResponse(
            items=[e.card for e in entries[start : start + size]], page=page, size=size, total=len(entries), sort=sort
        )

    # ------------------------------------------------------------------ 카드 만들기
    def _places(self, place_ids) -> list[Place]:
        return [p for pid in place_ids if (p := self.places.get_place(pid)) is not None]

    def _groups(self, places: list[Place]) -> frozenset[str]:
        return frozenset(
            c.group for p in places for cid in p.category_ids if (c := self.places.get_category(cid)) is not None
        )

    def _card(self, *, type, course_id, title, subtitle, author, thumbnail_url, places, lang, **extra):
        # 목록이라 아직 모르는 구간은 어림값으로 답하고 TMAP은 뒤에서 불러 둔다 (app/directions/legs.py)
        legs = self.legs.route(places, wait=False)
        visit = sum(p.expected_visit_minutes for p in places)
        walk = sum(leg.walk_minutes for leg in legs)
        distance = sum(leg.distance_m for leg in legs)
        return schemas.FeedCourseCard(
            type=type,
            course_id=course_id,
            title=title,
            subtitle=subtitle,
            author=author,
            thumbnail_url=thumbnail_url or (places[0].thumbnail_url if places else None),
            place_count=len(places),
            place_names=[pick(p.name, lang) or "" for p in places[:PREVIEW_PLACE_NAMES]],
            total_visit_minutes=visit,
            total_walk_minutes=walk,
            total_minutes=visit + walk,
            total_distance_m=distance,
            route_source=route_source(legs),
            itinerary_count=self._add_counts.get(type, {}).get(course_id, 0),
            **extra,
        )

    def _curated(self, course: Course, lang: str) -> _Entry | None:
        places = self._places(course.place_ids)
        if not places:
            return None
        card = self._card(
            type="curated",
            course_id=course.id,
            title=pick(course.title, lang) or "",
            subtitle=pick(course.subtitle, lang),
            author=schemas.FeedAuthor(name=OFFICIAL_AUTHOR, is_official=True, user_id=None, profile_image_url=None),
            thumbnail_url=course.thumbnail_url,
            places=places,
            lang=lang,
            bookmark_count=None,
            is_bookmarked=False,
            published_at=None,
        )
        return _Entry(card, frozenset(course.category_ids), frozenset({course.group}))

    def _public(self, course: Itinerary, user_id: int | None, lang: str) -> _Entry | None:
        places = self._places(item.place_id for item in course.items)
        if not places:
            return None  # 장소가 모두 빠진 공개 코스는 목록에 내지 않는다 (공개 코스 목록과 같은 규칙)
        user = self._authors.get(course.owner_id)
        card = self._card(
            type="public",
            course_id=course.id,
            title=course.title,
            subtitle=None,
            author=schemas.FeedAuthor(
                name=user.nickname if user else "",
                is_official=False,
                user_id=course.owner_id,
                profile_image_url=user.profile_image_url if user else None,
            ),
            thumbnail_url=cover_url(course, self.places),
            places=places,
            lang=lang,
            bookmark_count=self._bookmark_counts.get(course.id, 0),
            is_bookmarked=course.id in self._my_bookmarks,
            published_at=course.published_at,
        )
        return _Entry(card, frozenset(cid for p in places for cid in p.category_ids), self._groups(places))


def _type_rank(card: schemas.FeedCourseCard) -> int:
    return 0 if card.type == "curated" else 1


def _tie(card: schemas.FeedCourseCard) -> tuple:
    return (_type_rank(card), card.course_id)


def _published(card: schemas.FeedCourseCard) -> float:
    return card.published_at.timestamp() if isinstance(card.published_at, datetime) else 0.0


_SORT_KEYS = {
    "popular": lambda e: (
        -(e.card.itinerary_count or 0),
        -(e.card.bookmark_count or 0),
        _type_rank(e.card),
        -_published(e.card),
        e.card.course_id,
    ),
    "walk_time": lambda e: (e.card.total_walk_minutes, e.card.total_distance_m, *_tie(e.card)),
    "distance": lambda e: (e.card.total_distance_m, e.card.total_walk_minutes, *_tie(e.card)),
    "latest": lambda e: (e.card.published_at is None, -_published(e.card), *_tie(e.card)),
}
