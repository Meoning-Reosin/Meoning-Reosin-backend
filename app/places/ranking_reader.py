"""관광지 인기 순위(관광지 탭 '많이 찾는 장소')에 필요한 집계를 읽는 창구.

관광지 기능은 찜·일정이 어떻게 저장되는지 모르고, 이 창구로 두 가지만 묻는다.
- recent_bookmark_counts(since): since 이후에 받은 찜 수 (장소별) → '지금 인기'
- itinerary_counts(): 그 장소를 담은 일정 수 (장소별) → '코스 저장 수 많은'

실제로는 찜 저장소와 일정 저장소를 묶어서 쓴다. 메모리·DB 어느 쪽이든 같은 값이 나온다.
찜 수 창구(BookmarkReader)와 따로 둔 까닭: 기존 가짜 찜 창구(테스트)를 그대로 쓰게 하려고.
"""

from datetime import datetime
from typing import Annotated, Protocol

from fastapi import Depends

from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository


class PlaceRankingReader(Protocol):
    def recent_bookmark_counts(self, since: datetime) -> dict[int, int]:
        """since 이후에 받은 찜 수. 없는 장소는 빠져도 된다 (0으로 본다)."""
        ...

    def itinerary_counts(self) -> dict[int, int]:
        """그 장소를 담은 일정 수. 없는 장소는 빠져도 된다 (0으로 본다)."""
        ...


class EmptyRankingReader:
    """집계가 모두 0인 창구. 테스트처럼 순위와 상관없이 관광지만 볼 때 쓴다."""

    def recent_bookmark_counts(self, since: datetime) -> dict[int, int]:
        return {}

    def itinerary_counts(self) -> dict[int, int]:
        return {}


class RepositoryRankingReader:
    def __init__(self, bookmarks: BookmarkRepository, itineraries: ItineraryRepository) -> None:
        self.bookmarks = bookmarks
        self.itineraries = itineraries

    def recent_bookmark_counts(self, since: datetime) -> dict[int, int]:
        return self.bookmarks.counts_since(since)

    def itinerary_counts(self) -> dict[int, int]:
        return self.itineraries.count_itineraries_by_place()


def get_place_ranking_reader(
    bookmarks: Annotated[BookmarkRepository, Depends(get_bookmark_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
) -> PlaceRankingReader:
    return RepositoryRankingReader(bookmarks, itineraries)
