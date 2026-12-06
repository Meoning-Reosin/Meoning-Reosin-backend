"""공개 코스 찜 읽기·쓰기 (repository 층).

- CourseBookmarkRepository: 메모리. 서버를 다시 켜면 사라진다 (기본, 테스트).
- PostgresCourseBookmarkRepository: DB. STORAGE=db일 때. 두 클래스는 함수 이름과 결과가 같다.

DB 테이블: course_bookmarks (user_id, itinerary_id, created_at). (user_id, itinerary_id)는 겹칠 수 없다(UNIQUE).
공개 코스 자체는 따로 저장하지 않는다. 여행 일정(itineraries)의 is_public 표시가 곧 공개 코스다 (Q-39).

DB에서는 일정이 지워지면 이 표의 줄도 함께 지워진다(ON DELETE CASCADE).
메모리 버전은 일정 번호를 다시 쓰지 않으므로, 지워진 일정의 찜이 남아 있어도 service가 걸러서 보이지 않는다.
"""

import threading
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import Engine, text

from app.core.storage import db_engine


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

    def counts(self) -> dict[int, int]:
        """코스(일정 번호)별 찜 수를 한 번에. 찜이 없는 코스는 빠진다 (목록에서 코스마다 따로 세지 않게)."""
        counts: dict[int, int] = {}
        for _, iid in list(self._items):
            counts[iid] = counts.get(iid, 0) + 1
        return counts

    def is_bookmarked(self, user_id: int, itinerary_id: int) -> bool:
        return (user_id, itinerary_id) in self._items

    def counts_since(self, since: datetime) -> dict[int, int]:
        """since 이후에 받은 찜 수를 코스(일정 번호)별로. 찜이 없는 코스는 빠진다 (기간별 순위용)."""
        counts: dict[int, int] = {}
        for (_, iid), created in list(self._items.items()):
            if created >= since:
                counts[iid] = counts.get(iid, 0) + 1
        return counts

    def list_itinerary_ids(self, user_id: int) -> list[int]:
        """이 회원이 찜한 코스(일정 번호). 최근에 찜한 것부터."""
        return [iid for (uid, iid) in reversed(self._items) if uid == user_id]

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때 그 회원이 한 찜을 모두 지운다."""
        with self._lock:
            for key in [k for k in self._items if k[0] == user_id]:
                del self._items[key]


class PostgresCourseBookmarkRepository:
    """DB 테이블 course_bookmarks. (user_id, itinerary_id)가 기본키라 겹칠 수 없다."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def add(self, user_id: int, itinerary_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO course_bookmarks (user_id, itinerary_id) VALUES (:user_id, :itinerary_id) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"user_id": user_id, "itinerary_id": itinerary_id},
            )

    def remove(self, user_id: int, itinerary_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM course_bookmarks WHERE user_id = :user_id AND itinerary_id = :itinerary_id"),
                {"user_id": user_id, "itinerary_id": itinerary_id},
            )

    def count(self, itinerary_id: int) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                text("SELECT count(*) FROM course_bookmarks WHERE itinerary_id = :itinerary_id"),
                {"itinerary_id": itinerary_id},
            ).scalar_one()

    def counts(self) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT itinerary_id, count(*) FROM course_bookmarks GROUP BY itinerary_id"))
            return {key: count for key, count in rows}

    def counts_since(self, since: datetime) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT itinerary_id, count(*) FROM course_bookmarks WHERE created_at >= :since GROUP BY itinerary_id"
                ),
                {"since": since},
            )
            return {key: count for key, count in rows}

    def is_bookmarked(self, user_id: int, itinerary_id: int) -> bool:
        with self.engine.connect() as conn:
            return (
                conn.execute(
                    text("SELECT 1 FROM course_bookmarks WHERE user_id = :user_id AND itinerary_id = :itinerary_id"),
                    {"user_id": user_id, "itinerary_id": itinerary_id},
                ).first()
                is not None
            )

    def list_itinerary_ids(self, user_id: int) -> list[int]:
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    text(
                        "SELECT itinerary_id FROM course_bookmarks WHERE user_id = :user_id "
                        "ORDER BY created_at DESC, itinerary_id DESC"
                    ),
                    {"user_id": user_id},
                ).scalars()
            )

    def delete_user(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM course_bookmarks WHERE user_id = :user_id"), {"user_id": user_id})


_repository = CourseBookmarkRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresCourseBookmarkRepository:
    return PostgresCourseBookmarkRepository(engine)


def get_course_bookmark_repository() -> CourseBookmarkRepository | PostgresCourseBookmarkRepository:
    """서버 전체가 함께 쓰는 공개 코스 찜 저장소. STORAGE=db면 DB, 아니면 메모리.
    테스트에서는 dependency_overrides로 새것을 끼운다."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
