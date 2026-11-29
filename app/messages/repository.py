"""일정 대화 메시지 저장 (repository 층, 임시: 메모리).

DB 테이블: itinerary_messages (message_id, itinerary_id, sender_id, content, created_at).
탈퇴한 회원의 메시지는 지우지 않고 남긴다 (Q-33: '탈퇴한 사용자'로 보여 줌). sender_id는 그대로 두고 회원만 사라진다.
"""

import threading
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Message:
    id: int  # 일정과 상관없이 1부터 늘어나는 번호. after(이 번호 다음부터)로 새 메시지만 받는 데 쓴다
    itinerary_id: int
    sender_id: int
    content: str
    created_at: datetime


class MessageRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[Message] = []  # 보낸 순서대로
        self._next_id = 1

    def add(self, itinerary_id: int, sender_id: int, content: str) -> Message:
        with self._lock:
            message = Message(self._next_id, itinerary_id, sender_id, content, datetime.now(UTC))
            self._items.append(message)
            self._next_id += 1
            return message

    def list(self, itinerary_id: int, *, after: int | None = None, limit: int = 50) -> list[Message]:
        """오래된 것부터. after가 없으면 마지막 limit개, 있으면 그 번호 다음 것부터 limit개."""
        mine = [m for m in self._items if m.itinerary_id == itinerary_id]
        if after is None:
            return mine[-limit:]
        return [m for m in mine if m.id > after][:limit]

    def last(self, itinerary_id: int) -> Message | None:
        for message in reversed(self._items):
            if message.itinerary_id == itinerary_id:
                return message
        return None


_repository = MessageRepository()


def get_message_repository() -> MessageRepository:
    return _repository
