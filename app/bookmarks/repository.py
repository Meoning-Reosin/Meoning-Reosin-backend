"""찜 데이터 읽기·쓰기 (repository 층).

- BookmarkRepository: 메모리. 서버를 다시 켜면 사라진다 (기본, 테스트).
- PostgresBookmarkRepository: DB 테이블 bookmarks (user_id, place_id, created_at). STORAGE=db일 때.
  (user_id, place_id)가 기본키라 겹칠 수 없다. places에 없는 장소 번호는 넣을 수 없다(FK).
두 클래스는 함수 이름과 결과가 같아서 service와 router는 어느 쪽인지 모른다.

이 클래스는 관광지 기능이 쓰는 찜 창구(app/places/bookmark_reader.py의 BookmarkReader)도 겸한다.
count(), counts(), is_bookmarked(), list_place_ids()가 그 역할이다.
"""

import threading
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import Engine, text

from app.core.storage import db_engine


class BookmarkRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (회원 번호, 장소 번호) → 찜한 시각
        self._items: dict[tuple[int, int], datetime] = {}

    def add(self, user_id: int, place_id: int) -> tuple[datetime, bool]:
        """찜을 추가한다. (찜한 시각, 새로 추가했는지)를 돌려준다. 이미 있으면 그대로 둔다."""
        with self._lock:
            key = (user_id, place_id)
            if key in self._items:
                return self._items[key], False
            now = datetime.now(UTC)
            self._items[key] = now
            return now, True

    def remove(self, user_id: int, place_id: int) -> None:
        """찜을 지운다. 없으면 아무 일도 하지 않는다."""
        with self._lock:
            self._items.pop((user_id, place_id), None)

    def list_place_ids(self, user_id: int) -> list[int]:
        """이 회원이 찜한 장소 번호. 최근에 찜한 것부터."""
        # 파이썬 dict는 넣은 순서를 기억하므로, 거꾸로 읽으면 최근 것부터 나온다.
        # (시각으로 정렬하면 아주 빠르게 두 번 찜했을 때 시각이 같아 순서가 흔들릴 수 있다.)
        # DB 버전에서는 ORDER BY created_at DESC, id DESC 로 같은 결과를 낸다.
        return [pid for (uid, pid) in reversed(self._items) if uid == user_id]

    def count(self, place_id: int) -> int:
        """이 장소를 찜한 사람 수 (전체 회원 기준)."""
        return sum(1 for (_, pid) in self._items if pid == place_id)

    def counts(self) -> dict[int, int]:
        """장소별 찜 수를 한 번에. 찜이 없는 장소는 빠진다 (목록에서 장소마다 따로 세지 않게)."""
        counts: dict[int, int] = {}
        for _, pid in list(self._items):
            counts[pid] = counts.get(pid, 0) + 1
        return counts

    def is_bookmarked(self, user_id: int, place_id: int) -> bool:
        return (user_id, place_id) in self._items

    def counts_since(self, since: datetime) -> dict[int, int]:
        """since 이후에 받은 찜 수를 장소별로. 찜이 없는 장소는 빠진다 (인기 순위용)."""
        counts: dict[int, int] = {}
        for (_, pid), created in list(self._items.items()):
            if created >= since:
                counts[pid] = counts.get(pid, 0) + 1
        return counts

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때 그 회원의 찜을 모두 지운다."""
        with self._lock:
            for key in [k for k in self._items if k[0] == user_id]:
                del self._items[key]


class PostgresBookmarkRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def add(self, user_id: int, place_id: int) -> tuple[datetime, bool]:
        with self.engine.begin() as conn:
            created = conn.execute(
                text(
                    """
                    INSERT INTO bookmarks (user_id, place_id) VALUES (:u, :p)
                    ON CONFLICT (user_id, place_id) DO NOTHING
                    RETURNING created_at
                    """
                ),
                {"u": user_id, "p": place_id},
            ).scalar()
            if created is not None:
                return created, True
            existing = conn.execute(
                text("SELECT created_at FROM bookmarks WHERE user_id = :u AND place_id = :p"), {"u": user_id, "p": place_id}
            ).scalar_one()
            return existing, False

    def remove(self, user_id: int, place_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM bookmarks WHERE user_id = :u AND place_id = :p"), {"u": user_id, "p": place_id})

    def list_place_ids(self, user_id: int) -> list[int]:
        """최근에 찜한 것부터. 요청마다 시각이 달라서 created_at만으로 순서가 정해진다."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT place_id FROM bookmarks WHERE user_id = :u ORDER BY created_at DESC, place_id DESC"),
                {"u": user_id},
            )
            return [place_id for (place_id,) in rows]

    def count(self, place_id: int) -> int:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT count(*) FROM bookmarks WHERE place_id = :p"), {"p": place_id}).scalar_one()

    def counts(self) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT place_id, count(*) FROM bookmarks GROUP BY place_id"))
            return {key: count for key, count in rows}

    def counts_since(self, since: datetime) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT place_id, count(*) FROM bookmarks WHERE created_at >= :since GROUP BY place_id"),
                {"since": since},
            )
            return {key: count for key, count in rows}

    def is_bookmarked(self, user_id: int, place_id: int) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT 1 FROM bookmarks WHERE user_id = :u AND place_id = :p"), {"u": user_id, "p": place_id}
            ).first()
            return row is not None

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때. users를 지우면 DB 규칙으로도 지워지지만, 탈퇴 순서와 상관없게 직접 지운다."""
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM bookmarks WHERE user_id = :u"), {"u": user_id})


_repository = BookmarkRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresBookmarkRepository:
    return PostgresBookmarkRepository(engine)


def get_bookmark_repository() -> BookmarkRepository | PostgresBookmarkRepository:
    """서버 전체가 함께 쓰는 찜 저장소 하나. STORAGE=db면 DB, 아니면 메모리.

    테스트에서는 dependency_overrides로 새것을 끼운다.
    """
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
