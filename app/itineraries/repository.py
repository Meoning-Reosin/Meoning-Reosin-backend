"""여행 일정 데이터 읽기·쓰기 (repository 층).

- ItineraryRepository: 메모리. 서버를 다시 켜면 사라진다 (기본, 테스트).
- PostgresItineraryRepository: DB 테이블 itineraries, itinerary_items. STORAGE=db일 때.
두 클래스는 함수 이름과 결과가 같아서 service와 router는 어느 쪽인지 모른다.
단, DB 버전이 돌려준 Itinerary는 그 순간의 사본이라 나중에 바뀌지 않는다. 바뀐 뒤 모습이 필요하면 get()을 다시 부른다.

방문 순서(visit_order)
- 메모리: 따로 저장하지 않고 "목록 안의 위치 + 1". 항목을 빼거나 옮겨도 1, 2, 3 …으로 저절로 맞춰진다.
- DB: visit_order 칸에 저장하고, 옮기거나 뺄 때 한 트랜잭션 안에서 1부터 다시 매긴다.
  같은 일정을 동시에 고쳐도 순서가 겹치지 않게 일정 줄을 잠그고(SELECT ... FOR UPDATE) 처리한다.

이 층의 규칙: 저장하고 꺼내기만 한다. "누가 볼 수 있는지", "같은 장소를 두 번 담을 수 있는지" 같은 판단은 service가 한다.
"""

import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import lru_cache

from sqlalchemy import Connection, Engine, text

from app.core.storage import db_engine


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class ItineraryItem:
    id: int
    itinerary_id: int
    place_id: int
    memo: str | None
    visited_at: datetime | None  # 방문 체크한 시각. 아직이면 None
    created_at: datetime


@dataclass
class Itinerary:
    id: int
    owner_id: int  # 만든 회원
    title: str
    travel_date: date | None
    created_at: datetime
    updated_at: datetime  # 제목·날짜·항목이 바뀔 때마다 갱신 (목록 정렬 기준)
    is_public: bool = False  # 전체 공개 코스에 올렸는지 (ITN-09, app/public_courses)
    published_at: datetime | None = None  # 마지막으로 공개한 시각 (공개 코스 정렬: 찜 수가 같으면 최근 공개 순)
    end_date: date | None = None  # 여러 날 일정의 마지막 날 (travel_date가 첫날). 하루짜리·날짜 없음은 None
    thumbnail_place_id: int | None = None  # 대표 사진으로 고른 장소 (app/itineraries/cover.py). 없으면 첫 장소 사진
    items: list[ItineraryItem] = field(default_factory=list)  # 방문 순서대로


class ItineraryRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._itineraries: dict[int, Itinerary] = {}
        self._next_itinerary_id = 1
        self._next_item_id = 1

    # --- 일정 ---
    def create(self, owner_id: int, title: str, travel_date: date | None, end_date: date | None = None) -> Itinerary:
        with self._lock:
            now = _now()
            itinerary = Itinerary(
                id=self._next_itinerary_id,
                owner_id=owner_id,
                title=title,
                travel_date=travel_date,
                end_date=end_date,
                created_at=now,
                updated_at=now,
            )
            self._itineraries[itinerary.id] = itinerary
            self._next_itinerary_id += 1
            return itinerary

    def get(self, itinerary_id: int) -> Itinerary | None:
        return self._itineraries.get(itinerary_id)

    def list_owned(self, owner_id: int) -> list[Itinerary]:
        """이 회원이 만든 일정. 최근에 바뀐 것부터.

        TODO(초대·참여 ITN-11): 참여한 일정도 함께 돌려준다 (itinerary_members).
        """
        mine = [i for i in self._itineraries.values() if i.owner_id == owner_id]
        mine.sort(key=lambda i: (i.updated_at, i.id), reverse=True)
        return mine

    def list_public(self) -> list[Itinerary]:
        """전체 공개된 일정 (공개 코스). 정렬은 service가 한다."""
        return [i for i in self._itineraries.values() if i.is_public]

    def count_itineraries_by_place(self) -> dict[int, int]:
        """장소마다 그 장소를 담은 일정 수 (한 일정에 두 번 담아도 1). 공개 여부와 상관없이 센다 (인기 순위용)."""
        counts: dict[int, int] = {}
        for itinerary in list(self._itineraries.values()):
            for place_id in {item.place_id for item in itinerary.items}:
                counts[place_id] = counts.get(place_id, 0) + 1
        return counts

    def update(self, itinerary_id: int, **changes) -> Itinerary:
        with self._lock:
            itinerary = self._itineraries[itinerary_id]
            for key, value in changes.items():
                setattr(itinerary, key, value)
            itinerary.updated_at = _now()
            return itinerary

    def delete(self, itinerary_id: int) -> None:
        """일정과 담긴 항목을 모두 지운다."""
        with self._lock:
            self._itineraries.pop(itinerary_id, None)

    def delete_owned_by(self, owner_id: int) -> None:
        """회원 탈퇴 때 그 회원이 만든 일정을 모두 지운다."""
        with self._lock:
            for itinerary_id in [i.id for i in self._itineraries.values() if i.owner_id == owner_id]:
                del self._itineraries[itinerary_id]

    # --- 일정 항목 ---
    def add_item(self, itinerary_id: int, place_id: int, memo: str | None) -> ItineraryItem:
        """맨 뒤에 담는다."""
        with self._lock:
            itinerary = self._itineraries[itinerary_id]
            item = ItineraryItem(
                id=self._next_item_id,
                itinerary_id=itinerary_id,
                place_id=place_id,
                memo=memo,
                visited_at=None,
                created_at=_now(),
            )
            itinerary.items.append(item)
            itinerary.updated_at = _now()
            self._next_item_id += 1
            return item

    def get_item(self, itinerary_id: int, item_id: int) -> ItineraryItem | None:
        itinerary = self._itineraries.get(itinerary_id)
        if itinerary is None:
            return None
        return next((item for item in itinerary.items if item.id == item_id), None)

    def update_item(self, itinerary_id: int, item_id: int, **changes) -> None:
        with self._lock:
            itinerary = self._itineraries[itinerary_id]
            item = next(item for item in itinerary.items if item.id == item_id)
            for key, value in changes.items():
                setattr(item, key, value)
            itinerary.updated_at = _now()

    def move_item(self, itinerary_id: int, item_id: int, new_index: int) -> None:
        """항목을 new_index(0부터) 자리로 옮긴다. 나머지는 한 칸씩 밀리거나 당겨진다."""
        with self._lock:
            itinerary = self._itineraries[itinerary_id]
            item = next(item for item in itinerary.items if item.id == item_id)
            itinerary.items.remove(item)
            itinerary.items.insert(new_index, item)
            itinerary.updated_at = _now()

    def remove_item(self, itinerary_id: int, item_id: int) -> None:
        """항목을 뺀다. 뒤 항목들의 순서가 하나씩 당겨진다."""
        with self._lock:
            itinerary = self._itineraries[itinerary_id]
            itinerary.items = [item for item in itinerary.items if item.id != item_id]
            itinerary.updated_at = _now()


# ---------------------------------------------------------------- DB 버전

_ITINERARY_COLUMNS = (
    "itinerary_id, owner_id, title, travel_date, end_date, thumbnail_place_id, created_at, updated_at, "
    "is_public, published_at"
)
_ITEM_COLUMNS = "item_id, itinerary_id, place_id, memo, visited_at, created_at"
_UPDATABLE = {"title", "travel_date", "end_date", "thumbnail_place_id", "is_public", "published_at"}
_ITEM_UPDATABLE = {"memo", "visited_at"}


def _item(row) -> ItineraryItem:
    return ItineraryItem(
        id=row["item_id"],
        itinerary_id=row["itinerary_id"],
        place_id=row["place_id"],
        memo=row["memo"],
        visited_at=row["visited_at"],
        created_at=row["created_at"],
    )


class PostgresItineraryRepository:
    """itineraries + itinerary_items.

    - 일정을 지우면 항목·참여자·대화·초대·공개 코스 찜은 DB 규칙(ON DELETE CASCADE)으로 같이 지워진다.
    - 일정 항목의 place_id는 places에 있는 장소여야 한다 (FK). 장소 시드가 먼저 들어가야 한다.
    - 항목이 바뀔 때마다 일정의 updated_at을 갱신한다 (목록 정렬 기준).
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # --- 읽기 ---
    @staticmethod
    def _load_many(conn: Connection, where: str, params: dict, order: str = "itinerary_id") -> list[Itinerary]:
        rows = conn.execute(
            text(f"SELECT {_ITINERARY_COLUMNS} FROM itineraries WHERE {where} ORDER BY {order}"), params
        ).mappings().all()
        if not rows:
            return []
        items: dict[int, list[ItineraryItem]] = {row["itinerary_id"]: [] for row in rows}
        for item_row in conn.execute(
            text(
                f"""
                SELECT {_ITEM_COLUMNS} FROM itinerary_items
                WHERE itinerary_id = ANY(:ids) ORDER BY itinerary_id, visit_order, item_id
                """
            ),
            {"ids": list(items)},
        ).mappings():
            items[item_row["itinerary_id"]].append(_item(item_row))
        return [
            Itinerary(
                id=row["itinerary_id"],
                owner_id=row["owner_id"],
                title=row["title"],
                travel_date=row["travel_date"],
                end_date=row["end_date"],
                thumbnail_place_id=row["thumbnail_place_id"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                is_public=row["is_public"],
                published_at=row["published_at"],
                items=items[row["itinerary_id"]],
            )
            for row in rows
        ]

    def _load(self, conn: Connection, itinerary_id: int) -> Itinerary | None:
        found = self._load_many(conn, "itinerary_id = :id", {"id": itinerary_id})
        return found[0] if found else None

    def get(self, itinerary_id: int) -> Itinerary | None:
        with self.engine.connect() as conn:
            return self._load(conn, itinerary_id)

    def list_owned(self, owner_id: int) -> list[Itinerary]:
        """이 회원이 만든 일정. 최근에 바뀐 것부터."""
        with self.engine.connect() as conn:
            return self._load_many(conn, "owner_id = :o", {"o": owner_id}, order="updated_at DESC, itinerary_id DESC")

    def list_public(self) -> list[Itinerary]:
        with self.engine.connect() as conn:
            return self._load_many(conn, "is_public", {})

    def count_itineraries_by_place(self) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT place_id, count(DISTINCT itinerary_id) FROM itinerary_items GROUP BY place_id")
            )
            return {key: count for key, count in rows}

    # --- 일정 쓰기 ---
    def create(self, owner_id: int, title: str, travel_date: date | None, end_date: date | None = None) -> Itinerary:
        with self.engine.begin() as conn:
            itinerary_id = conn.execute(
                text(
                    "INSERT INTO itineraries (owner_id, title, travel_date, end_date) "
                    "VALUES (:o, :t, :d, :e) RETURNING itinerary_id"
                ),
                {"o": owner_id, "t": title, "d": travel_date, "e": end_date},
            ).scalar_one()
            return self._load(conn, itinerary_id)

    def update(self, itinerary_id: int, **changes) -> Itinerary:
        unknown = set(changes) - _UPDATABLE
        if unknown:
            raise ValueError(f"바꿀 수 없는 칸: {sorted(unknown)}")
        sets = "".join(f"{key} = :{key}, " for key in changes)
        with self.engine.begin() as conn:
            conn.execute(
                text(f"UPDATE itineraries SET {sets}updated_at = now() WHERE itinerary_id = :id"), dict(changes, id=itinerary_id)
            )
            return self._load(conn, itinerary_id)

    def delete(self, itinerary_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM itineraries WHERE itinerary_id = :id"), {"id": itinerary_id})

    def delete_owned_by(self, owner_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM itineraries WHERE owner_id = :o"), {"o": owner_id})

    # --- 일정 항목 ---
    @staticmethod
    def _lock(conn: Connection, itinerary_id: int) -> None:
        """같은 일정의 항목을 동시에 고칠 때 순서가 어긋나지 않게 일정 줄을 잠근다. 일정이 없으면 KeyError (메모리 버전과 같게)."""
        if conn.execute(
            text("SELECT 1 FROM itineraries WHERE itinerary_id = :id FOR UPDATE"), {"id": itinerary_id}
        ).first() is None:
            raise KeyError(itinerary_id)

    @staticmethod
    def _touch(conn: Connection, itinerary_id: int) -> None:
        conn.execute(text("UPDATE itineraries SET updated_at = now() WHERE itinerary_id = :id"), {"id": itinerary_id})

    @staticmethod
    def _renumber(conn: Connection, itinerary_id: int, ordered_ids: list[int]) -> None:
        for order, item_id in enumerate(ordered_ids, start=1):
            conn.execute(
                text("UPDATE itinerary_items SET visit_order = :o WHERE item_id = :i AND visit_order <> :o"),
                {"o": order, "i": item_id},
            )

    @staticmethod
    def _item_ids(conn: Connection, itinerary_id: int) -> list[int]:
        rows = conn.execute(
            text("SELECT item_id FROM itinerary_items WHERE itinerary_id = :id ORDER BY visit_order, item_id"),
            {"id": itinerary_id},
        )
        return [item_id for (item_id,) in rows]

    def add_item(self, itinerary_id: int, place_id: int, memo: str | None) -> ItineraryItem:
        """맨 뒤에 담는다."""
        with self.engine.begin() as conn:
            self._lock(conn, itinerary_id)
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO itinerary_items (itinerary_id, place_id, memo, visit_order)
                    SELECT :id, :p, :m, COALESCE(MAX(visit_order), 0) + 1 FROM itinerary_items WHERE itinerary_id = :id
                    RETURNING {_ITEM_COLUMNS}
                    """
                ),
                {"id": itinerary_id, "p": place_id, "m": memo},
            ).mappings().one()
            self._touch(conn, itinerary_id)
            return _item(row)

    def get_item(self, itinerary_id: int, item_id: int) -> ItineraryItem | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_ITEM_COLUMNS} FROM itinerary_items WHERE itinerary_id = :id AND item_id = :i"),
                {"id": itinerary_id, "i": item_id},
            ).mappings().first()
            return _item(row) if row else None

    def update_item(self, itinerary_id: int, item_id: int, **changes) -> None:
        unknown = set(changes) - _ITEM_UPDATABLE
        if unknown:
            raise ValueError(f"바꿀 수 없는 칸: {sorted(unknown)}")
        if not changes:
            return
        sets = ", ".join(f"{key} = :{key}" for key in changes)
        with self.engine.begin() as conn:
            conn.execute(
                text(f"UPDATE itinerary_items SET {sets} WHERE itinerary_id = :id AND item_id = :i"),
                dict(changes, id=itinerary_id, i=item_id),
            )
            self._touch(conn, itinerary_id)

    def move_item(self, itinerary_id: int, item_id: int, new_index: int) -> None:
        """항목을 new_index(0부터) 자리로 옮긴다. 나머지는 한 칸씩 밀리거나 당겨진다."""
        with self.engine.begin() as conn:
            self._lock(conn, itinerary_id)
            ids = self._item_ids(conn, itinerary_id)
            ids.remove(item_id)
            ids.insert(new_index, item_id)
            self._renumber(conn, itinerary_id, ids)
            self._touch(conn, itinerary_id)

    def remove_item(self, itinerary_id: int, item_id: int) -> None:
        """항목을 뺀다. 뒤 항목들의 순서가 하나씩 당겨진다."""
        with self.engine.begin() as conn:
            self._lock(conn, itinerary_id)
            conn.execute(
                text("DELETE FROM itinerary_items WHERE itinerary_id = :id AND item_id = :i"), {"id": itinerary_id, "i": item_id}
            )
            self._renumber(conn, itinerary_id, self._item_ids(conn, itinerary_id))
            self._touch(conn, itinerary_id)


_repository = ItineraryRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresItineraryRepository:
    return PostgresItineraryRepository(engine)


def get_itinerary_repository() -> ItineraryRepository | PostgresItineraryRepository:
    """서버 전체가 함께 쓰는 일정 저장소 하나. STORAGE=db면 DB, 아니면 메모리.

    테스트에서는 dependency_overrides로 새것을 끼운다.
    """
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
