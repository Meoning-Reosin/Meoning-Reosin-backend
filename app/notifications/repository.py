"""알림 저장 (repository 층).

- NotificationRepository: 메모리. 서버를 다시 켜면 사라진다 (기본, 테스트).
- PostgresNotificationRepository: DB. STORAGE=db일 때. 두 클래스는 함수 이름과 결과가 같다.

DB 테이블: notifications (notification_id, user_id, type, itinerary_id, itinerary_title, actor_id,
           preview, count, created_at, read_at)
           notification_settings (user_id, walk_chat, events)
  DB에는 actor_nickname 칸이 없다. 한 사람의 지금 닉네임을 users에서 읽는다 (service도 회원이 있으면 지금 닉네임을 쓴다).
  탈퇴하면 actor_id가 NULL이 되어 "탈퇴한 사용자"가 된다 (FK ON DELETE SET NULL).
  itinerary_id는 일정 FK가 아니다. 일정이 지워진 뒤에도 "삭제됐어요" 알림이 남아야 해서.

- 알림 문장은 저장하지 않고 재료(누가, 어느 일정, 메시지 앞부분)만 저장한다. 문장은 앱이 고른 언어로 만든다 (언어를 늘리기 쉬움).
- 일정 이름·닉네임은 알림을 만든 때의 값을 그대로 둔다 (일정이 지워져도 "○○ 일정이 삭제됐어요"를 보여 주려고).
- 한 사람당 최근 MAX_PER_USER개만 남긴다.
"""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from sqlalchemy import Connection, Engine, text

from app.core.storage import db_engine

NotificationType = Literal["member_joined", "member_left", "message", "itinerary_deleted"]
MAX_PER_USER = 100


@dataclass(frozen=True)
class Notification:
    id: int
    user_id: int  # 받는 사람
    type: NotificationType
    itinerary_id: int
    itinerary_title: str
    actor_id: int | None  # 한 사람. 탈퇴하면 None ("탈퇴한 사용자")
    actor_nickname: str | None
    preview: str | None  # message: 마지막 메시지 앞부분
    count: int  # message: 안 읽은 새 메시지 수 (같은 일정 메시지 알림은 하나로 합친다)
    created_at: datetime
    read_at: datetime | None = None


@dataclass
class NotificationSettings:
    walk_chat: bool = True  # 일정 대화 알림
    events: bool = True  # 서울 행사 소식 (지금은 저장만. 행사 알림은 확장안)


@dataclass
class _Store:
    items: list[Notification] = field(default_factory=list)  # 오래된 것부터
    next_id: int = 1


class NotificationRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store = _Store()
        self._settings: dict[int, NotificationSettings] = {}

    # --- 알림 ---
    def add(self, user_id: int, type: NotificationType, itinerary_id: int, itinerary_title: str,
            actor_id: int | None, actor_nickname: str | None, preview: str | None = None) -> Notification:
        with self._lock:
            item = Notification(self._store.next_id, user_id, type, itinerary_id, itinerary_title, actor_id,
                                actor_nickname, preview, 1, datetime.now(UTC))
            self._store.next_id += 1
            self._store.items.append(item)
            mine = [n for n in self._store.items if n.user_id == user_id]
            if len(mine) > MAX_PER_USER:
                drop = {n.id for n in mine[: len(mine) - MAX_PER_USER]}
                self._store.items = [n for n in self._store.items if n.id not in drop]
            return item

    def add_or_merge_message(self, user_id: int, itinerary_id: int, itinerary_title: str,
                             actor_id: int, actor_nickname: str, preview: str) -> Notification:
        """같은 일정의 안 읽은 메시지 알림이 있으면 수를 늘리고 맨 위로 올린다. 없으면 새로 만든다."""
        with self._lock:
            for index, n in enumerate(self._store.items):
                if n.user_id == user_id and n.type == "message" and n.itinerary_id == itinerary_id and n.read_at is None:
                    merged = replace(n, actor_id=actor_id, actor_nickname=actor_nickname, preview=preview,
                                     count=n.count + 1, itinerary_title=itinerary_title, created_at=datetime.now(UTC))
                    del self._store.items[index]
                    self._store.items.append(merged)
                    return merged
        return self.add(user_id, "message", itinerary_id, itinerary_title, actor_id, actor_nickname, preview)

    def list(self, user_id: int, *, unread_only: bool = False) -> list[Notification]:
        """최근 것부터."""
        return [n for n in reversed(self._store.items) if n.user_id == user_id and (not unread_only or n.read_at is None)]

    def get(self, user_id: int, notification_id: int) -> Notification | None:
        return next((n for n in self._store.items if n.id == notification_id and n.user_id == user_id), None)

    def unread_count(self, user_id: int) -> int:
        return sum(1 for n in self._store.items if n.user_id == user_id and n.read_at is None)

    def mark_read(self, user_id: int, notification_id: int | None = None) -> int:
        """notification_id가 없으면 전부 읽음. 바뀐 수를 돌려준다."""
        now, changed = datetime.now(UTC), 0
        with self._lock:
            for index, n in enumerate(self._store.items):
                if n.user_id == user_id and n.read_at is None and notification_id in (None, n.id):
                    self._store.items[index] = replace(n, read_at=now)
                    changed += 1
        return changed

    def delete_for_itinerary(self, itinerary_id: int, *, user_id: int | None = None, keep_type: str | None = None) -> None:
        """일정이 지워지거나(모두) 일정에서 나가면(그 사람) 그 일정 알림을 지운다. keep_type 알림은 남긴다."""
        with self._lock:
            self._store.items = [
                n for n in self._store.items
                if not (n.itinerary_id == itinerary_id and user_id in (None, n.user_id) and n.type != keep_type)
            ]

    # --- 설정 ---
    def get_settings(self, user_id: int) -> NotificationSettings:
        return self._settings.get(user_id) or NotificationSettings()

    def save_settings(self, user_id: int, settings: NotificationSettings) -> NotificationSettings:
        with self._lock:
            self._settings[user_id] = settings
        return settings

    # --- 탈퇴 ---
    def delete_user(self, user_id: int) -> None:
        """받은 알림과 설정은 지우고, 내가 한 일로 남의 알림에 남은 이름은 '탈퇴한 사용자'로 바꾼다."""
        with self._lock:
            self._store.items = [
                replace(n, actor_id=None, actor_nickname=None) if n.actor_id == user_id else n
                for n in self._store.items
                if n.user_id != user_id
            ]
            self._settings.pop(user_id, None)


class PostgresNotificationRepository:
    """DB 테이블 notifications, notification_settings.

    한 사람의 알림을 바꾸는 동안(추가·합치기·100개 넘으면 지우기)은 그 사람 번호로 잠근다
    (pg_advisory_xact_lock). 메시지가 동시에 와도 안 읽은 메시지 알림이 둘로 갈라지지 않게.
    """

    _SELECT = (
        "SELECT n.notification_id AS id, n.user_id, n.type, n.itinerary_id, n.itinerary_title, n.actor_id, "
        "u.nickname AS actor_nickname, n.preview, n.count, n.created_at, n.read_at "
        "FROM notifications n LEFT JOIN users u ON u.user_id = n.actor_id"
    )
    _ORDER = "ORDER BY n.created_at DESC, n.notification_id DESC"

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _lock_user(conn: Connection, user_id: int) -> None:
        conn.execute(text("SELECT pg_advisory_xact_lock(:user_id)"), {"user_id": user_id})

    def _fetch(self, conn: Connection, notification_id: int) -> Notification:
        row = conn.execute(text(f"{self._SELECT} WHERE n.notification_id = :id"), {"id": notification_id}).mappings().one()
        return Notification(**row)

    def _trim(self, conn: Connection, user_id: int) -> None:
        conn.execute(
            text(
                "DELETE FROM notifications WHERE notification_id IN ("
                " SELECT notification_id FROM notifications WHERE user_id = :user_id"
                " ORDER BY created_at DESC, notification_id DESC OFFSET :keep)"
            ),
            {"user_id": user_id, "keep": MAX_PER_USER},
        )

    # --- 알림 ---
    def add(self, user_id: int, type: NotificationType, itinerary_id: int, itinerary_title: str,
            actor_id: int | None, actor_nickname: str | None, preview: str | None = None) -> Notification:
        """actor_nickname은 DB에 저장하지 않는다 (위 설명). 메모리 버전과 모양을 맞추려고 받기만 한다."""
        with self.engine.begin() as conn:
            self._lock_user(conn, user_id)
            new_id = conn.execute(
                text(
                    "INSERT INTO notifications (user_id, type, itinerary_id, itinerary_title, actor_id, preview, created_at) "
                    "VALUES (:user_id, :type, :itinerary_id, :itinerary_title, :actor_id, :preview, :now) "
                    "RETURNING notification_id"
                ),
                {"user_id": user_id, "type": type, "itinerary_id": itinerary_id, "itinerary_title": itinerary_title,
                 "actor_id": actor_id, "preview": preview, "now": datetime.now(UTC)},
            ).scalar_one()
            self._trim(conn, user_id)
            return self._fetch(conn, new_id)

    def add_or_merge_message(self, user_id: int, itinerary_id: int, itinerary_title: str,
                             actor_id: int, actor_nickname: str, preview: str) -> Notification:
        """같은 일정의 안 읽은 메시지 알림이 있으면 수를 늘리고 맨 위로 올린다. 없으면 새로 만든다."""
        with self.engine.begin() as conn:
            self._lock_user(conn, user_id)
            merged_id = conn.execute(
                text(
                    "UPDATE notifications SET actor_id = :actor_id, preview = :preview, count = count + 1, "
                    "itinerary_title = :itinerary_title, created_at = :now "
                    "WHERE user_id = :user_id AND type = 'message' AND itinerary_id = :itinerary_id AND read_at IS NULL "
                    "RETURNING notification_id"
                ),
                {"user_id": user_id, "itinerary_id": itinerary_id, "itinerary_title": itinerary_title,
                 "actor_id": actor_id, "preview": preview, "now": datetime.now(UTC)},
            ).scalar()
            if merged_id is not None:
                return self._fetch(conn, merged_id)
        return self.add(user_id, "message", itinerary_id, itinerary_title, actor_id, actor_nickname, preview)

    def list(self, user_id: int, *, unread_only: bool = False) -> list[Notification]:
        """최근 것부터."""
        unread = " AND n.read_at IS NULL" if unread_only else ""
        with self.engine.connect() as conn:
            rows = conn.execute(text(f"{self._SELECT} WHERE n.user_id = :user_id{unread} {self._ORDER}"), {"user_id": user_id})
            return [Notification(**row) for row in rows.mappings()]

    def get(self, user_id: int, notification_id: int) -> Notification | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(f"{self._SELECT} WHERE n.notification_id = :id AND n.user_id = :user_id"),
                {"id": notification_id, "user_id": user_id},
            ).mappings().first()
        return Notification(**row) if row else None

    def unread_count(self, user_id: int) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                text("SELECT count(*) FROM notifications WHERE user_id = :user_id AND read_at IS NULL"), {"user_id": user_id}
            ).scalar_one()

    def mark_read(self, user_id: int, notification_id: int | None = None) -> int:
        """notification_id가 없으면 전부 읽음. 바뀐 수를 돌려준다."""
        one = "" if notification_id is None else " AND notification_id = :id"
        with self.engine.begin() as conn:
            return conn.execute(
                text(f"UPDATE notifications SET read_at = :now WHERE user_id = :user_id AND read_at IS NULL{one}"),
                {"user_id": user_id, "id": notification_id, "now": datetime.now(UTC)},
            ).rowcount

    def delete_for_itinerary(self, itinerary_id: int, *, user_id: int | None = None, keep_type: str | None = None) -> None:
        """일정이 지워지거나(모두) 일정에서 나가면(그 사람) 그 일정 알림을 지운다. keep_type 알림은 남긴다."""
        sql = "DELETE FROM notifications WHERE itinerary_id = :itinerary_id"
        if user_id is not None:
            sql += " AND user_id = :user_id"
        if keep_type is not None:
            sql += " AND type <> :keep_type"
        with self.engine.begin() as conn:
            conn.execute(text(sql), {"itinerary_id": itinerary_id, "user_id": user_id, "keep_type": keep_type})

    # --- 설정 ---
    def get_settings(self, user_id: int) -> NotificationSettings:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT walk_chat, events FROM notification_settings WHERE user_id = :user_id"), {"user_id": user_id}
            ).mappings().first()
        return NotificationSettings(**row) if row else NotificationSettings()

    def save_settings(self, user_id: int, settings: NotificationSettings) -> NotificationSettings:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO notification_settings (user_id, walk_chat, events) VALUES (:user_id, :walk_chat, :events) "
                    "ON CONFLICT (user_id) DO UPDATE SET walk_chat = EXCLUDED.walk_chat, events = EXCLUDED.events"
                ),
                {"user_id": user_id, "walk_chat": settings.walk_chat, "events": settings.events},
            )
        return settings

    # --- 탈퇴 ---
    def delete_user(self, user_id: int) -> None:
        """받은 알림과 설정은 지우고, 내가 한 일로 남의 알림에 남은 이름은 '탈퇴한 사용자'로 바꾼다.
        회원 줄을 지우면 FK가 같은 일을 하지만, 메모리 버전과 똑같이 이 함수만으로도 되게 한다."""
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM notifications WHERE user_id = :user_id"), {"user_id": user_id})
            conn.execute(text("UPDATE notifications SET actor_id = NULL WHERE actor_id = :user_id"), {"user_id": user_id})
            conn.execute(text("DELETE FROM notification_settings WHERE user_id = :user_id"), {"user_id": user_id})


_repository = NotificationRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresNotificationRepository:
    return PostgresNotificationRepository(engine)


def get_notification_repository() -> NotificationRepository | PostgresNotificationRepository:
    """서버 전체가 함께 쓰는 알림 저장소. STORAGE=db면 DB, 아니면 메모리."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
