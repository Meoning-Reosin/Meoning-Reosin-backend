"""일정 대화 메시지 저장 (repository 층).

DB 테이블: itinerary_messages (message_id, itinerary_id, sender_id, content, created_at).
- MessageRepository: 메모리 (기본, 테스트)
- PostgresMessageRepository: DB. STORAGE=db일 때. 일정을 지우면 메시지도 같이 지워진다.
탈퇴한 회원의 메시지는 지우지 않고 남긴다 (Q-33: '탈퇴한 사용자'로 보여 줌).
메모리 버전은 sender_id를 그대로 두고 회원만 사라지고, DB 버전은 sender_id가 NULL이 된다(ON DELETE SET NULL).
어느 쪽이든 service가 회원을 찾지 못하면 '탈퇴한 사용자'로 보여 준다.
"""

import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import Engine, text

from app.core.storage import db_engine


@dataclass(frozen=True)
class Message:
    id: int  # 일정과 상관없이 1부터 늘어나는 번호. after(이 번호 다음부터)로 새 메시지만 받는 데 쓴다
    itinerary_id: int
    sender_id: int | None  # DB에서 보낸 사람이 탈퇴하면 None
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


_MESSAGE_COLUMNS = "message_id AS id, itinerary_id, sender_id, content, created_at"


class PostgresMessageRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def add(self, itinerary_id: int, sender_id: int, content: str) -> Message:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO itinerary_messages (itinerary_id, sender_id, content) VALUES (:i, :s, :c)
                    RETURNING {_MESSAGE_COLUMNS}
                    """
                ),
                {"i": itinerary_id, "s": sender_id, "c": content},
            ).mappings().one()
            return Message(**row)

    def list(self, itinerary_id: int, *, after: int | None = None, limit: int = 50) -> list[Message]:
        """오래된 것부터. after가 없으면 마지막 limit개, 있으면 그 번호 다음 것부터 limit개."""
        with self.engine.connect() as conn:
            if after is None:
                sql = f"""
                    SELECT * FROM (
                        SELECT {_MESSAGE_COLUMNS} FROM itinerary_messages
                        WHERE itinerary_id = :i ORDER BY message_id DESC LIMIT :limit
                    ) recent ORDER BY id
                """
            else:
                sql = f"""
                    SELECT {_MESSAGE_COLUMNS} FROM itinerary_messages
                    WHERE itinerary_id = :i AND message_id > :after ORDER BY message_id LIMIT :limit
                """
            rows = conn.execute(text(sql), {"i": itinerary_id, "after": after, "limit": limit}).mappings()
            return [Message(**row) for row in rows]

    def last(self, itinerary_id: int) -> Message | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(f"SELECT {_MESSAGE_COLUMNS} FROM itinerary_messages WHERE itinerary_id = :i ORDER BY message_id DESC LIMIT 1"),
                {"i": itinerary_id},
            ).mappings().first()
            return Message(**row) if row else None


_repository = MessageRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresMessageRepository:
    return PostgresMessageRepository(engine)


def get_message_repository() -> MessageRepository | PostgresMessageRepository:
    """STORAGE=db면 DB, 아니면 메모리."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
