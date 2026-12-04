"""맞춤코스 규칙 (service 층).

- 로그인한 회원만 (router에서 막음, 비로그인 401).
- 찜한 장소가 없으면 status=need_bookmarks, courses=[] (화면은 '장소를 찜해 주세요' 안내).
- 있으면 builder.py 임시 규칙으로 코스 하나 (engine=rule). AI 추천은 명세를 받은 뒤 연결한다.
- 도보 시간·거리는 다른 화면과 같은 TMAP 값 (app/directions/legs.py). 홈에서 바로 부르므로
  모르는 구간은 어림값으로 먼저 답하고 뒤에서 TMAP을 받아 둔다 (route_source로 구분).
"""

from app.bookmarks.repository import BookmarkRepository
from app.custom_courses import schemas
from app.custom_courses.builder import pick_places, walking_order
from app.directions.legs import LegFinder, route_source
from app.directions.map_links import transit_links
from app.places.repository import PlaceRepository, pick

TITLE = {"ko": "내 찜으로 만든 코스", "en": "A course from your saved places"}


class CustomCourseService:
    def __init__(self, places: PlaceRepository, bookmarks: BookmarkRepository, legs: LegFinder | None = None) -> None:
        self.places = places
        self.bookmarks = bookmarks
        self.legs = legs or LegFinder()

    def get(self, user_id: int, *, lang: str) -> schemas.CustomCourseResponse:
        bookmarked = [p for pid in self.bookmarks.list_place_ids(user_id) if (p := self.places.get_place(pid))]
        if not bookmarked:
            return schemas.CustomCourseResponse(status="need_bookmarks", bookmark_count=0, engine="rule", courses=[])
        chosen, added = pick_places(bookmarked, self.places.list_places())
        return schemas.CustomCourseResponse(
            status="ok",
            bookmark_count=len(bookmarked),
            engine="rule",
            courses=[self._course(walking_order(chosen), added, lang)],
        )

    def _course(self, places, added: set[int], lang: str) -> schemas.CustomCourse:
        legs = self.legs.route(places, wait=False)
        stops = []
        for i, place in enumerate(places):
            leg = legs[i - 1] if i > 0 else None
            stops.append(
                schemas.CustomCoursePlace(
                    order=i + 1,
                    place_id=place.id,
                    name=pick(place.name, lang),
                    name_en=pick(place.name, "en"),
                    thumbnail_url=place.thumbnail_url,
                    expected_visit_minutes=place.expected_visit_minutes,
                    distance_m_from_previous=leg.distance_m if leg else None,
                    walk_minutes_from_previous=leg.walk_minutes if leg else None,
                    walk_source_from_previous=leg.source if leg else None,
                    transit_recommended=bool(leg and leg.transit_recommended),
                    transit_links=transit_links(places[i - 1], place) if leg and leg.transit_recommended else None,
                    from_bookmarks=place.id not in added,
                )
            )
        visit = sum(p.expected_visit_minutes for p in places)
        walk = sum(leg.walk_minutes for leg in legs)
        return schemas.CustomCourse(
            title=pick(TITLE, lang),
            places=stops,
            place_count=len(places),
            added_place_count=len(added),
            thumbnail_url=next((p.thumbnail_url for p in places if p.thumbnail_url), None),
            total_visit_minutes=visit,
            total_walk_minutes=walk,
            total_minutes=visit + walk,
            total_distance_m=sum(leg.distance_m for leg in legs),
            route_source=route_source(legs),
        )
