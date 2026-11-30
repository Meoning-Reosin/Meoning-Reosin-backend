"""알림 저장 (repository 층, 임시: 메모리).

DB 테이블(안): notifications (notification_id, user_id, type, itinerary_id, itinerary_title, actor_id, actor_nickname,
               preview, count, created_at, read_at)
               notification_settings (user_id, walk_chat, events)

- 알림 문장은 저장하지 않고 재료(누가, 어느 일정, 메시지 앞부분)만 저장한다. 문장은 앱이 고른 언어로 만든다 (zh 추가가 쉬움).
- 일정 이름·닉네임은 알림을 만든 때의 값을 그대로 둔다 (일정이 지워져도 "○○ 일정이 삭제됐어요"를 보여 주려고).
- 한 사람당 최근 MAX_PER_USER개만 남긴다.
"""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal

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


_repository = NotificationRepository()


def get_notification_repository() -> NotificationRepository:
    return _repository
