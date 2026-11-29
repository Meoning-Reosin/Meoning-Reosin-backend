"""초대 링크 저장 (repository 층, 임시: 메모리).

DB 테이블: itinerary_invites (token, itinerary_id, created_by, expires_at, created_at). token은 겹칠 수 없다.
"""

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime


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


_repository = InviteRepository()


def get_invite_repository() -> InviteRepository:
    return _repository
