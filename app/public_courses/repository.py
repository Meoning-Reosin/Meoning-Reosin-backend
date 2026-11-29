"""공개 코스 찜 읽기·쓰기 (repository 층, 임시: 메모리).

DB 테이블: course_bookmarks (user_id, itinerary_id, created_at). (user_id, itinerary_id)는 겹칠 수 없다(UNIQUE).
공개 코스 자체는 따로 저장하지 않는다. 여행 일정(itineraries)의 is_public 표시가 곧 공개 코스다 (Q-39).

DB에서는 일정이 지워지면 이 표의 줄도 함께 지워진다(ON DELETE CASCADE).
메모리 버전은 일정 번호를 다시 쓰지 않으므로, 지워진 일정의 찜이 남아 있어도 service가 걸러서 보이지 않는다.
"""

import threading
from datetime import UTC, datetime


class CourseBookmarkRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (회원 번호, 일정 번호) → 찜한 시각. dict는 넣은 순서를 기억한다.
        self._items: dict[tuple[int, int], datetime] = {}

    def add(self, user_id: int, itinerary_id: int) -> None:
        """찜한다. 이미 찜했으면 그대로 둔다."""
        with self._lock:
            self._items.setdefault((user_id, itinerary_id), datetime.now(UTC))

    def remove(self, user_id: int, itinerary_id: int) -> None:
        with self._lock:
            self._items.pop((user_id, itinerary_id), None)

    def count(self, itinerary_id: int) -> int:
        return sum(1 for (_, iid) in self._items if iid == itinerary_id)

    def is_bookmarked(self, user_id: int, itinerary_id: int) -> bool:
        return (user_id, itinerary_id) in self._items

    def list_itinerary_ids(self, user_id: int) -> list[int]:
        """이 회원이 찜한 코스(일정 번호). 최근에 찜한 것부터."""
        return [iid for (uid, iid) in reversed(self._items) if uid == user_id]

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때 그 회원이 한 찜을 모두 지운다."""
        with self._lock:
            for key in [k for k in self._items if k[0] == user_id]:
                del self._items[key]


_repository = CourseBookmarkRepository()


def get_course_bookmark_repository() -> CourseBookmarkRepository:
    """서버 전체가 함께 쓰는 공개 코스 찜 저장소. 테스트에서는 dependency_overrides로 새것을 끼운다."""
    return _repository
