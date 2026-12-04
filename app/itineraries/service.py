"""여행 일정 업무 규칙 (service 층).

규칙
- 만든 사람과 참여자(초대로 들어온 사람)가 일정을 본다. 둘 다 아니면 403 FORBIDDEN, 없는 일정이면 404.
- 참여자도 장소 담기·순서 바꾸기·빼기·방문 체크를 할 수 있다. 이름·날짜 바꾸기, 삭제는 만든 사람만 (403 OWNER_ONLY).
  권한 규칙은 app/itineraries/members.py (Q-36).
- 같은 일정에 같은 장소를 두 번 담을 수 없다 (409). 코스를 담을 때는 이미 있는 장소를 건너뛴다.
- 새 장소는 맨 뒤에 담는다. 순서를 바꾸면 나머지는 저절로 밀리고, 빼면 뒤 항목이 당겨진다.
- 장소 사이 도보 시간은 직선거리로 어림한다 (app/core/geo.py). 정확한 길은 확장안(TMAP).

이 층은 HTTP를 모른다. 문제가 생기면 AppError(code)를 던진다.
"""

import calendar
from datetime import UTC, date, datetime

from app.core.errors import AppError
from app.core.geo import distance_m
from app.directions.legs import LegFinder, route_source
from app.directions.map_links import transit_links
from app.itineraries import errors as _errors  # noqa: F401  오류 코드 등록
from app.itineraries import schemas
from app.itineraries.course_adds import CourseAddRepository
from app.itineraries.cover import chosen_place_id, cover_url
from app.itineraries.members import MemberRepository, Role, get_accessible, role_of
from app.itineraries.repository import Itinerary, ItineraryRepository
from app.moderation.client import TextModerator, WordListModerator, check_text
from app.places import errors as _place_errors  # noqa: F401  PLACE_NOT_FOUND, COURSE_NOT_FOUND 등록
from app.places.repository import PlaceRepository, pick


class ItineraryService:
    def __init__(
        self,
        repo: ItineraryRepository,
        places: PlaceRepository,
        members: MemberRepository | None = None,
        moderator: TextModerator | None = None,
        legs: LegFinder | None = None,
        course_adds: CourseAddRepository | None = None,
    ) -> None:
        self.repo = repo
        self.course_adds = course_adds or CourseAddRepository()  # 코스 담긴 수 (#44)
        self.legs = legs or LegFinder()  # 장소 사이 도보 (TMAP, 없으면 어림값)
        self.places = places
        self.members = members or MemberRepository()
        self.moderator = moderator or WordListModerator()  # 일정 이름·메모 비속어 검사

    # ------------------------------------------------------------------ 23. 목록
    def list_itineraries(
        self, user_id: int, *, place_id: int | None, page: int, size: int, month: str | None = None
    ) -> schemas.ItineraryListResponse:
        # 내가 만든 일정 + 참여한 일정. 최근에 바뀐 것부터
        joined = [it for iid in self.members.itinerary_ids_of(user_id) if (it := self.repo.get(iid)) is not None]
        itineraries = sorted(
            {it.id: it for it in [*self.repo.list_owned(user_id), *joined]}.values(),
            key=lambda it: (it.updated_at, it.id),
            reverse=True,
        )
        if month is not None:
            # 달력: 그 달에 하루라도 걸친 일정만, 여행 날짜가 빠른 순 (날짜 없는 일정은 빠짐)
            first, last = month_range(month)
            itineraries = sorted(
                (it for it in itineraries if it.travel_date and it.travel_date <= last and _last_day(it) >= first),
                key=lambda it: (it.travel_date, _last_day(it), it.id),
            )
        summaries = [
            schemas.ItinerarySummary(
                itinerary_id=it.id,
                title=it.title,
                travel_date=it.travel_date,
                end_date=it.end_date,
                thumbnail_url=cover_url(it, self.places),
                item_count=len(it.items),
                my_role=role_of(it, user_id, self.members),
                member_count=1 + self.members.count(it.id),
                is_public=it.is_public,
                updated_at=it.updated_at,
                # "일정에 추가" 창: 이 장소가 이미 담긴 일정에 표시하려고 쓴다
                contains_place=None if place_id is None else any(i.place_id == place_id for i in it.items),
            )
            for it in itineraries
        ]
        start = (page - 1) * size
        return schemas.ItineraryListResponse(
            items=summaries[start : start + size], page=page, size=size, total=len(summaries)
        )

    # ------------------------------------------------------------------ 24~27. 만들기·보기·고치기·지우기
    def create(
        self, user_id: int, title: str, travel_date: date | None, *, lang: str, end_date: date | None = None
    ) -> schemas.ItineraryDetail:
        check_text(self.moderator, title, "title")
        _check_dates(travel_date, end_date)
        itinerary = self.repo.create(user_id, title, travel_date, end_date)
        return self.detail(itinerary, lang=lang, role="owner")

    def get_detail(
        self, user_id: int, itinerary_id: int, *, lang: str, lat: float | None = None, lng: float | None = None
    ) -> schemas.ItineraryDetail:
        if (lat is None) != (lng is None):
            raise AppError("INVALID_LOCATION")
        itinerary, role = self._get(user_id, itinerary_id)
        return self.detail(itinerary, lang=lang, lat=lat, lng=lng, role=role)

    def update(
        self, user_id: int, itinerary_id: int, body: schemas.ItineraryUpdateRequest, *, lang: str
    ) -> schemas.ItineraryDetail:
        itinerary, role = self._get(user_id, itinerary_id, owner_only=True)
        # 보낸 칸만 바꾼다. title에 null을 보내면 무시(이름은 비울 수 없음), travel_date에 null이면 날짜 지우기.
        changes = {}
        if "title" in body.model_fields_set and body.title is not None:
            check_text(self.moderator, body.title, "title")
            changes["title"] = body.title
        # 날짜: travel_date를 지우면 종료일도 지운다. 바꾼 뒤의 두 날짜로 앞뒤를 확인한다.
        travel, end = itinerary.travel_date, itinerary.end_date
        if "travel_date" in body.model_fields_set:
            travel = body.travel_date
            if travel is None:
                end = None
        if "end_date" in body.model_fields_set:
            end = body.end_date
        if (travel, end) != (itinerary.travel_date, itinerary.end_date):
            _check_dates(travel, end)
            changes |= {"travel_date": travel, "end_date": end}
        if "thumbnail_place_id" in body.model_fields_set:
            pid = body.thumbnail_place_id
            if pid is not None and not any(item.place_id == pid for item in itinerary.items):
                raise AppError("THUMBNAIL_PLACE_NOT_IN_ITINERARY")
            changes["thumbnail_place_id"] = pid
        if changes:
            itinerary = self.repo.update(itinerary.id, **changes)
        return self.detail(itinerary, lang=lang, role=role)

    def delete(self, user_id: int, itinerary_id: int) -> None:
        self._get(user_id, itinerary_id, owner_only=True)
        self.repo.delete(itinerary_id)

    # ------------------------------------------------------------------ 28. 장소 담기
    def add_place(self, user_id: int, body: schemas.AddPlaceRequest) -> schemas.AddPlaceResponse:
        itinerary, _ = self._get(user_id, body.itinerary_id)
        if self.places.get_place(body.place_id) is None:
            raise AppError("PLACE_NOT_FOUND")
        if any(item.place_id == body.place_id for item in itinerary.items):
            raise AppError("PLACE_ALREADY_IN_ITINERARY")
        check_text(self.moderator, body.memo, "memo")
        visit_order = len(itinerary.items) + 1  # 맨 뒤 (담기 전에 센다: DB 저장소가 돌려준 일정은 담은 뒤 바뀌지 않음)
        item = self.repo.add_item(itinerary.id, body.place_id, body.memo)
        return schemas.AddPlaceResponse(itinerary_id=itinerary.id, item_id=item.id, visit_order=visit_order)

    # ------------------------------------------------------------------ 29. 항목 고치기 (순서, 메모, 방문 체크)
    def update_item(
        self, user_id: int, itinerary_id: int, item_id: int, body: schemas.ItemUpdateRequest, *, lang: str
    ) -> schemas.ItineraryDetail:
        itinerary, role = self._get(user_id, itinerary_id)
        item = self.repo.get_item(itinerary.id, item_id)
        if item is None:
            raise AppError("ITEM_NOT_FOUND")

        sent = body.model_fields_set
        changes = {}
        if "memo" in sent:
            check_text(self.moderator, body.memo, "memo")
            changes["memo"] = body.memo  # null이면 메모 지우기
        if "visited" in sent and body.visited is not None:
            # 이미 방문 체크한 항목을 다시 true로 보내도 처음 체크한 시각을 그대로 둔다
            if body.visited and item.visited_at is None:
                changes["visited_at"] = datetime.now(UTC)
            elif not body.visited:
                changes["visited_at"] = None
        if changes:
            self.repo.update_item(itinerary.id, item.id, **changes)

        if "visit_order" in sent and body.visit_order is not None:
            # 1부터 세는 순서를 0부터 세는 자리로 바꾸고, 마지막보다 크면 맨 뒤로
            new_index = min(body.visit_order, len(itinerary.items)) - 1
            self.repo.move_item(itinerary.id, item.id, new_index)

        return self.detail(self.repo.get(itinerary.id), lang=lang, role=role)

    # ------------------------------------------------------------------ 30. 장소 빼기
    def remove_item(self, user_id: int, itinerary_id: int, item_id: int) -> None:
        itinerary, _ = self._get(user_id, itinerary_id)
        if self.repo.get_item(itinerary.id, item_id) is None:
            raise AppError("ITEM_NOT_FOUND")
        self.repo.remove_item(itinerary.id, item_id)

    # ------------------------------------------------------------------ 31. 코스 담기
    def add_course(self, user_id: int, body: schemas.AddCourseRequest, *, lang: str) -> schemas.AddCourseResponse:
        course = self.places.get_course(body.course_id)
        if course is None:
            raise AppError("COURSE_NOT_FOUND")
        if body.itinerary_id is None:
            # 일정을 고르지 않았으면 코스 이름으로 새 일정을 만든다 (제목 50자 제한에 맞춰 자름)
            itinerary = self.repo.create(user_id, (pick(course.title, lang) or "")[:50], None)
        else:
            itinerary, _ = self._get(user_id, body.itinerary_id)

        already = {item.place_id for item in itinerary.items}
        added = skipped = 0
        for place_id in course.place_ids:
            if place_id in already or self.places.get_place(place_id) is None:
                skipped += 1
                continue
            self.repo.add_item(itinerary.id, place_id, None)
            already.add(place_id)
            added += 1
        self.course_adds.record("curated", course.id, user_id, itinerary.id)  # 같은 회원은 한 번만 셈
        return schemas.AddCourseResponse(itinerary_id=itinerary.id, added_count=added, skipped_count=skipped)

    # ------------------------------------------------------------------ 탈퇴
    def delete_user_data(self, user_id: int) -> None:
        self.repo.delete_owned_by(user_id)

    # ------------------------------------------------------------------ 공통
    def _get(self, user_id: int, itinerary_id: int, *, owner_only: bool = False) -> tuple[Itinerary, Role]:
        """일정을 꺼내고 볼 수 있는 사람인지(owner_only면 만든 사람인지) 확인한다."""
        return get_accessible(self.repo, self.members, user_id, itinerary_id, owner_only=owner_only)

    def detail(
        self,
        itinerary: Itinerary,
        *,
        lang: str,
        lat: float | None = None,
        lng: float | None = None,
        role: Role = "owner",
    ) -> schemas.ItineraryDetail:
        """일정 상세 응답을 만든다. 장소 사이 걷는 거리·시간(TMAP)과 합계를 여기서 계산한다 (ITN-04, ITN-08)."""
        items: list[schemas.ItineraryItemResponse] = []
        total_visit = total_walk = visited = 0
        stops = [(item, place) for item in itinerary.items if (place := self.places.get_place(item.place_id)) is not None]
        legs = self.legs.route([place for _, place in stops])  # 장소 데이터에서 빠진 장소는 건너뜀
        for order, (item, place) in enumerate(stops, start=1):
            leg = legs[order - 2] if order > 1 else None
            if leg is not None:
                total_walk += leg.walk_minutes
            total_visit += place.expected_visit_minutes
            visited += item.visited_at is not None
            items.append(
                schemas.ItineraryItemResponse(
                    item_id=item.id,
                    visit_order=order,
                    memo=item.memo,
                    visited=item.visited_at is not None,
                    visited_at=item.visited_at,
                    distance_m_from_previous=leg.distance_m if leg else None,
                    walk_minutes_from_previous=leg.walk_minutes if leg else None,
                    walk_source_from_previous=leg.source if leg else None,
                    transit_recommended=bool(leg and leg.transit_recommended),
                    transit_links=transit_links(stops[order - 2][1], place) if leg and leg.transit_recommended else None,
                    place=schemas.ItemPlace(
                        place_id=place.id,
                        name=pick(place.name, lang),
                        name_en=pick(place.name, "en"),
                        thumbnail_url=place.thumbnail_url,
                        lat=place.lat,
                        lng=place.lng,
                        distance_m=distance_m(lat, lng, place.lat, place.lng) if lat is not None else None,
                        expected_visit_minutes=place.expected_visit_minutes,
                    ),
                )
            )
        return schemas.ItineraryDetail(
            itinerary_id=itinerary.id,
            title=itinerary.title,
            travel_date=itinerary.travel_date,
            end_date=itinerary.end_date,
            thumbnail_place_id=chosen_place_id(itinerary),
            thumbnail_url=cover_url(itinerary, self.places),
            my_role=role,
            is_public=itinerary.is_public,
            member_count=1 + self.members.count(itinerary.id),  # 만든 사람 + 참여자
            item_count=len(items),
            visited_count=visited,
            total_visit_minutes=total_visit,
            total_walk_minutes=total_walk,
            total_minutes=total_visit + total_walk,
            total_distance_m=sum(leg.distance_m for leg in legs),
            route_source=route_source(legs),
            created_at=itinerary.created_at,
            updated_at=itinerary.updated_at,
            items=items,
        )


# ---------------------------------------------------------------- 날짜 도우미
def _check_dates(travel_date: date | None, end_date: date | None) -> None:
    """종료일은 여행 날짜가 있어야 하고, 그날과 같거나 뒤여야 한다."""
    if end_date is not None and (travel_date is None or end_date < travel_date):
        raise AppError("INVALID_DATE_RANGE")


def _last_day(itinerary: Itinerary) -> date:
    return itinerary.end_date or itinerary.travel_date


def month_range(month: str) -> tuple[date, date]:
    """"2026-12" → (12월 1일, 12월 31일)."""
    year, mon = (int(part) for part in month.split("-"))
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])
