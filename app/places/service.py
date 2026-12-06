"""관광지·카테고리·코스의 업무 규칙 (service 층).

여기서 하는 일: 검색어·카테고리로 거르기, 정렬, 페이지 나누기, 거리·도보 시간 계산,
지금 열었는지 판단, 코스 총 소요 시간 계산, 고른 언어로 응답 채우기.

이 층의 규칙:
- 데이터가 어디에 있는지(JSON인지 DB인지) 모른다. repository에게 달라고만 한다.
- HTTP를 모른다. 문제가 생기면 AppError(code)를 던진다. 응답으로 바꾸는 일은 app/core/errors.py가 한다.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.errors import AppError
from app.core.geo import distance_m, walk_minutes
from app.directions.legs import LegFinder
from app.directions.map_links import transit_links
from app.external.odii import OdiiApi
from app.external.tour import TourApi
from app.places import errors as _errors  # noqa: F401  오류 코드 등록
from app.places import schemas
from app.places.bookmark_reader import BookmarkReader
from app.places.ranking_reader import EmptyRankingReader, PlaceRankingReader
from app.places.repository import Course, Place, PlaceRepository, pick

KST = ZoneInfo("Asia/Seoul")
TOUR_SOURCE = {"ko": "한국관광공사 TourAPI", "en": "Korea Tourism Organization TourAPI"}


RECENT_BOOKMARK_DAYS = 7  # 관광지 탭 '지금 인기' = 최근 며칠 동안 받은 찜 수


def _now_kst() -> datetime:
    return datetime.now(KST)


class PlaceService:
    def __init__(
        self,
        repo: PlaceRepository,
        bookmarks: BookmarkReader,
        clock: Callable[[], datetime] = _now_kst,  # 테스트에서 "지금"을 정해 넣을 수 있게
        tour: TourApi | None = None,  # 운영 정보 (없으면 임시 데이터)
        odii: OdiiApi | None = None,  # 해설 대본·음원 (없으면 임시 대본)
        ranking: PlaceRankingReader | None = None,  # 인기 순위 집계 (없으면 모두 0)
        legs: LegFinder | None = None,  # 코스 장소 사이 도보 (TMAP, 없으면 어림값)
    ) -> None:
        self.legs = legs or LegFinder()
        self.repo = repo
        self.bookmarks = bookmarks
        self.clock = clock
        self.tour = tour
        self.odii = odii
        self.ranking = ranking or EmptyRankingReader()

    # ------------------------------------------------------------------
    # 11. 관광지 목록·검색
    # ------------------------------------------------------------------
    def search_places(
        self,
        *,
        lang: str,
        user_id: int | None,
        q: str | None = None,
        category_id: int | None = None,
        group: str | None = None,
        sort: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        page: int = 1,
        size: int = 20,
    ) -> schemas.PlaceListResponse:
        has_location = _check_location(lat, lng)
        # 정렬 기본값: 위치가 있으면 가까운 순, 없으면 찜이 많은 순 (명세서 11번)
        sort = sort or ("distance" if has_location else "bookmarks")
        if sort == "distance" and not has_location:
            raise AppError("LOCATION_REQUIRED")

        places = [p for p in self.repo.list_places() if self._matches(p, q, category_id, group)]
        now = self.clock()
        stats = self._ranking_stats(now)
        # 찜 수는 장소마다 묻지 않고 한 번에 받는다 (장소가 많아지면 목록이 장소 수만큼 느려지지 않게)
        counts = self.bookmarks.counts()

        # 정렬과 자르기는 장소로 먼저 하고, 카드는 응답에 나가는 장소만 만든다
        if sort == "distance":
            places.sort(key=lambda p: (distance_m(lat, lng, p.lat, p.lng), p.id))
        elif sort == "bookmarks":
            places.sort(key=lambda p: (-counts.get(p.id, 0), p.id))
        else:  # name
            places.sort(key=lambda p: (pick(p.name, lang), p.id))

        start = (page - 1) * size
        shown = places[start : start + size]
        mine = self._my_place_ids(user_id) if shown else set()
        return schemas.PlaceListResponse(
            items=[self._card(p, lang, lat, lng, stats, counts, mine) for p in shown],
            sort=sort, page=page, size=size, total=len(places), ranking_updated_at=now,
        )

    def _ranking_stats(self, now: datetime) -> tuple[dict[int, int], dict[int, int]]:
        """(최근 찜 수, 담긴 일정 수). 목록 한 번에 한 번만 센다 (장소마다 따로 세지 않게)."""
        since = now - timedelta(days=RECENT_BOOKMARK_DAYS)
        return self.ranking.recent_bookmark_counts(since), self.ranking.itinerary_counts()

    def _matches(self, place: Place, q: str | None, category_id: int | None, group: str | None) -> bool:
        if q:
            # 한국어·영어 이름 어디에든 검색어가 들어 있으면 찾음. 띄어쓰기와 대소문자는 무시
            needle = q.replace(" ", "").lower()
            names = [n.replace(" ", "").lower() for n in place.name.values()]
            if not any(needle in n for n in names):
                return False
        if category_id is not None and category_id not in place.category_ids:
            return False
        if group is not None:
            groups = {c.group for c in self._categories_of(place)}
            if group not in groups:
                return False
        return True

    def _card(
        self,
        place: Place,
        lang: str,
        lat: float | None,
        lng: float | None,
        stats: tuple[dict[int, int], dict[int, int]],
        counts: dict[int, int],
        mine: set[int],
    ) -> schemas.PlaceCard:
        """카드 한 장. 찜 수(counts)와 내가 찜한 장소(mine)는 부르는 쪽이 한 번에 받아 넘긴다."""
        recent, in_itineraries = stats
        dist = distance_m(lat, lng, place.lat, place.lng) if lat is not None and lng is not None else None
        return schemas.PlaceCard(
            place_id=place.id,
            name=pick(place.name, lang),
            name_en=pick(place.name, "en"),
            area=pick(place.area, lang),
            thumbnail_url=place.thumbnail_url,
            address=place.address,
            lat=place.lat,
            lng=place.lng,
            distance_m=dist,
            walk_minutes=walk_minutes(dist) if dist is not None else None,
            bookmark_count=counts.get(place.id, 0),
            recent_bookmark_count=recent.get(place.id, 0),
            saved_course_count=in_itineraries.get(place.id, 0),
            is_bookmarked=place.id in mine,
            expected_visit_minutes=place.expected_visit_minutes,
            categories=self._category_briefs(place, lang),
        )

    def place_cards(self, place_ids: list[int], *, lang: str, user_id: int | None) -> list[schemas.PlaceCard]:
        """장소 번호 순서 그대로 장소 카드를 만든다. 다른 기능(찜 목록 등)이 같은 카드 모양을 쓸 때 부른다.

        없는 장소 번호는 건너뛴다 (예: 찜한 뒤 장소 데이터에서 빠진 경우).
        """
        places = [p for pid in place_ids if (p := self.repo.get_place(pid)) is not None]
        if not places:
            return []
        stats = self._ranking_stats(self.clock())
        counts = self.bookmarks.counts()
        mine = self._my_place_ids(user_id)
        return [self._card(p, lang, None, None, stats, counts, mine) for p in places]

    def ensure_place_exists(self, place_id: int) -> None:
        """없는 장소면 PLACE_NOT_FOUND."""
        self._get_place(place_id)

    # ------------------------------------------------------------------
    # 12. 장소 상세
    # ------------------------------------------------------------------
    def get_place_detail(self, place_id: int, *, lang: str, user_id: int | None) -> schemas.PlaceDetail:
        place = self._get_place(place_id)
        return schemas.PlaceDetail(
            place_id=place.id,
            name=pick(place.name, lang),
            name_en=pick(place.name, "en"),
            area=pick(place.area, lang),
            address=place.address,
            lat=place.lat,
            lng=place.lng,
            images=[schemas.PlaceImage(**img) for img in place.images],
            categories=self._category_briefs(place, lang),
            introduction=schemas.Introduction(
                summary=pick(place.summary, lang),
                summary_en=pick(place.summary, "en"),
                highlights=place.highlights.get(lang) or place.highlights.get("ko", []),
            ),
            audio=schemas.Audio(**place.audio) if place.audio else None,
            is_bookmarked=self._is_bookmarked(user_id, place.id),
            bookmark_count=self.bookmarks.count(place.id),
        )

    # ------------------------------------------------------------------
    # 13. 운영 정보
    # ------------------------------------------------------------------
    def get_operating_info(self, place_id: int, *, lang: str) -> schemas.OperatingInfoResponse:
        """TourAPI에서 받은 값(이용 시간, 쉬는 날, 이용 요금)이 있으면 그 값을, 없으면 임시 데이터를 쓴다.

        TourAPI 글은 사람이 읽는 문장이라 "지금 열었는지"는 계산할 수 없어서, is_open_now는 임시 데이터의 시각으로 계산한다.
        """
        place = self._get_place(place_id)
        op = place.operating
        tour = self.tour.operating_info(pick(place.name, lang), lang, place.tour_ids.get(lang)) if self.tour else None
        return schemas.OperatingInfoResponse(
            opening_hours=(tour and tour.opening_hours) or pick(op.opening_hours, lang),
            last_admission=op.last_admission,
            closed_days=(tour and tour.closed_days) or pick(op.closed_days, lang),
            admission_fee=(tour and tour.admission_fee) or pick(op.admission_fee, lang),
            reservation=pick(op.reservation, lang),
            expected_visit_minutes=place.expected_visit_minutes,
            is_open_now=self.is_open_now(place),
            source=TOUR_SOURCE.get(lang, TOUR_SOURCE["ko"]) if tour else None,
            source_url=op.source_url,
            updated_at=tour.fetched_at if tour else None,
        )

    def is_open_now(self, place: Place) -> bool:
        """지금(한국 시간) 들어갈 수 있는지. 입장 마감 시각이 있으면 그 시각까지만 열린 것으로 본다."""
        op = place.operating
        if op.always_open:
            return True
        now = self.clock().astimezone(KST)
        if now.weekday() in op.closed_weekdays:
            return False
        current = now.strftime("%H:%M")  # "09:30"처럼 같은 모양이면 글자 비교로 시각을 비교할 수 있다
        last_entry = op.last_admission or op.close
        if op.open is None or last_entry is None:  # 영업 시각을 아직 모름 (DB에 영업 정보가 없는 장소)
            return False
        return op.open <= current < last_entry

    # ------------------------------------------------------------------
    # 16. 해설 대본
    # ------------------------------------------------------------------
    def get_script(self, place_id: int, *, lang: str) -> schemas.ScriptResponse:
        """오디에서 이야기를 받으면 그 대본·음원을, 못 받으면 임시 대본(source="sample")을 준다."""
        place = self._get_place(place_id)
        script = place.scripts.get(lang)
        story = self.odii.story(place.odii_keywords.get(lang) or pick(place.name, lang), lang) if self.odii else None
        if story:
            return schemas.ScriptResponse(
                script_id=script.script_id if script else 0,
                language=lang,
                content=story.script,
                source="odii",
                audio_url=story.audio_url,
                duration_seconds=story.duration_seconds,
                title=story.title,
            )
        if script is None:
            raise AppError("SCRIPT_NOT_FOUND")
        return schemas.ScriptResponse(
            script_id=script.script_id,
            language=lang,
            content=script.content,
            source="sample",
            audio_url=script.audio_url,
            duration_seconds=script.duration_seconds,
        )

    # ------------------------------------------------------------------
    # 17. 카테고리 목록
    # ------------------------------------------------------------------
    def list_categories(self, *, lang: str, group: str | None = None) -> schemas.CategoryListResponse:
        items = [
            schemas.CategoryItem(
                category_id=c.id,
                name=pick(c.name, lang),
                name_en=pick(c.name, "en"),
                description=pick(c.description, lang),
                group=c.group,
            )
            for c in self.repo.list_categories()
            if group is None or c.group == group
        ]
        return schemas.CategoryListResponse(items=items)

    # ------------------------------------------------------------------
    # 32. 추천 코스 목록 / 33. 코스 상세
    # ------------------------------------------------------------------
    def list_courses(
        self,
        *,
        lang: str,
        category_id: int | None = None,
        group: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> schemas.CourseListResponse:
        courses = [
            c
            for c in self.repo.list_courses()
            if (category_id is None or category_id in c.category_ids) and (group is None or c.group == group)
        ]
        cards = [
            schemas.CourseCard(
                course_id=c.id,
                title=pick(c.title, lang),
                title_en=pick(c.title, "en"),
                subtitle=pick(c.subtitle, lang),
                group=c.group,
                thumbnail_url=c.thumbnail_url,
                place_count=len(c.place_ids),
                total_minutes=self._course_places(c, lang, wait=False)[1],  # 목록은 모르는 구간을 어림값으로
            )
            for c in courses
        ]
        start = (page - 1) * size
        return schemas.CourseListResponse(items=cards[start : start + size], page=page, size=size, total=len(cards))

    def get_course_detail(self, course_id: int, *, lang: str) -> schemas.CourseDetail:
        course = self.repo.get_course(course_id)
        if course is None:
            raise AppError("COURSE_NOT_FOUND")
        places, total = self._course_places(course, lang)
        legs = [p for p in places if p.walk_source_from_previous is not None]
        return schemas.CourseDetail(
            course_id=course.id,
            title=pick(course.title, lang),
            title_en=pick(course.title, "en"),
            subtitle=pick(course.subtitle, lang),
            description=pick(course.description, lang),
            places=places,
            total_minutes=total,
            total_distance_m=sum(p.distance_m_from_previous for p in legs),
            route_source="tmap" if all(p.walk_source_from_previous == "tmap" for p in legs) else "estimate",
        )

    def _course_places(
        self, course: Course, lang: str, *, wait: bool = True
    ) -> tuple[list[schemas.CoursePlace], int]:
        """코스 장소를 순서대로 만들고, 총 소요 시간(관람 + 장소 사이 도보)을 함께 돌려준다.
        도보는 TMAP 값 (app/directions/legs.py). wait=False(목록)면 아직 모르는 구간은 어림값."""
        items: list[schemas.CoursePlace] = []
        total = 0
        # 데이터 실수로 없는 장소가 들어 있으면 건너뜀 (테스트로 막아 둠). 순서 번호는 원래 자리 그대로
        stops = [(order, p) for order, pid in enumerate(course.place_ids, start=1) if (p := self.repo.get_place(pid))]
        legs = self.legs.route([p for _, p in stops], wait=wait)
        for index, (order, place) in enumerate(stops):
            leg = legs[index - 1] if index > 0 else None
            if leg is not None:
                total += leg.walk_minutes
            total += place.expected_visit_minutes
            items.append(
                schemas.CoursePlace(
                    order=order,
                    place_id=place.id,
                    name=pick(place.name, lang),
                    name_en=pick(place.name, "en"),
                    thumbnail_url=place.thumbnail_url,
                    expected_visit_minutes=place.expected_visit_minutes,
                    distance_m_from_previous=leg.distance_m if leg else None,
                    walk_minutes_from_previous=leg.walk_minutes if leg else None,
                    walk_source_from_previous=leg.source if leg else None,
                    transit_recommended=bool(leg and leg.transit_recommended),
                    transit_links=transit_links(stops[index - 1][1], place) if leg and leg.transit_recommended else None,
                )
            )
        return items, total

    # ------------------------------------------------------------------
    # 공통 도우미
    # ------------------------------------------------------------------
    def _get_place(self, place_id: int) -> Place:
        place = self.repo.get_place(place_id)
        if place is None:
            raise AppError("PLACE_NOT_FOUND")
        return place

    def _categories_of(self, place: Place):
        return [c for cid in place.category_ids if (c := self.repo.get_category(cid)) is not None]

    def _category_briefs(self, place: Place, lang: str) -> list[schemas.CategoryBrief]:
        return [schemas.CategoryBrief(category_id=c.id, name=pick(c.name, lang)) for c in self._categories_of(place)]

    def _my_place_ids(self, user_id: int | None) -> set[int]:
        """이 회원이 찜한 장소 번호 (로그인하지 않았으면 빈 집합). 목록 한 번에 한 번만 묻는다."""
        return set(self.bookmarks.list_place_ids(user_id)) if user_id is not None else set()

    def _is_bookmarked(self, user_id: int | None, place_id: int) -> bool:
        return user_id is not None and self.bookmarks.is_bookmarked(user_id, place_id)


def _check_location(lat: float | None, lng: float | None) -> bool:
    """위치를 보냈는지. 둘 중 하나만 보냈으면 오류."""
    if (lat is None) != (lng is None):
        raise AppError("INVALID_LOCATION")
    return lat is not None
