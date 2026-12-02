"""초대 링크 저장 (repository 층).

DB 테이블: itinerary_invites (token, itinerary_id, created_by, expires_at, created_at). token은 겹칠 수 없다.
- InviteRepository: 메모리 (기본, 테스트)
- PostgresInviteRepository: DB. STORAGE=db일 때. 일정이나 만든 회원을 지우면 DB 규칙으로 같이 지워진다.
"""

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from sqlalchemy import Engine, text

from app.core.storage import db_engine


@dataclass(frozen=True)
class Invite:
    token: str  # 링크에 들어가는 추측하기 어려운 글자 (22자 정도)
    itinerary_id: int
    created_by: int
    created_at: datetime
    expires_at: datetime


class InviteRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, Invite] = {}

    def create(self, itinerary_id: int, created_by: int, now: datetime, expires_at: datetime) -> Invite:
        with self._lock:
            invite = Invite(
                token=secrets.token_urlsafe(16),
                itinerary_id=itinerary_id,
                created_by=created_by,
                created_at=now,
                expires_at=expires_at,
            )
            self._items[invite.token] = invite
            return invite

    def get(self, token: str) -> Invite | None:
        return self._items.get(token)

    def latest_valid(self, itinerary_id: int, now: datetime) -> Invite | None:
        """이 일정의 아직 안 끝난 초대 링크 중 가장 최근 것."""
        valid = [i for i in self._items.values() if i.itinerary_id == itinerary_id and i.expires_at > now]
        return max(valid, key=lambda i: i.created_at, default=None)


class PostgresInviteRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def create(self, itinerary_id: int, created_by: int, now: datetime, expires_at: datetime) -> Invite:
        invite = Invite(
            token=secrets.token_urlsafe(16),
            itinerary_id=itinerary_id,
            created_by=created_by,
            created_at=now,
            expires_at=expires_at,
        )
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO itinerary_invites (token, itinerary_id, created_by, created_at, expires_at)
                    VALUES (:token, :itinerary_id, :created_by, :created_at, :expires_at)
                    """
                ),
                vars(invite),
            )
        return invite

    _COLUMNS = "token, itinerary_id, created_by, created_at, expires_at"

    def get(self, token: str) -> Invite | None:
        with self.engine.connect() as conn:
            row = conn.execute(text(f"SELECT {self._COLUMNS} FROM itinerary_invites WHERE token = :t"), {"t": token}).mappings().first()
            return Invite(**row) if row else None

    def latest_valid(self, itinerary_id: int, now: datetime) -> Invite | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    f"""
                    SELECT {self._COLUMNS} FROM itinerary_invites
                    WHERE itinerary_id = :i AND expires_at > :now
                    ORDER BY created_at DESC LIMIT 1
                    """
                ),
                {"i": itinerary_id, "now": now},
            ).mappings().first()
            return Invite(**row) if row else None


_repository = InviteRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresInviteRepository:
    return PostgresInviteRepository(engine)


def get_invite_repository() -> InviteRepository | PostgresInviteRepository:
    """STORAGE=db면 DB, 아니면 메모리."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
