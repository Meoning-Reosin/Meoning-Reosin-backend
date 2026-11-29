"""함께하는 사람(참여자) 저장과 일정 권한 검사.

DB 테이블: itinerary_members (itinerary_id, user_id, joined_at). (itinerary_id, user_id)는 겹칠 수 없다.
만든 사람은 이 표에 넣지 않는다. itineraries.owner_id가 만든 사람이다.
지금은 메모리에 둔다 (DB가 오면 MemberRepository만 바꾼다).

권한 (미결 사항 Q-36 1차 안)
- 만든 사람(owner): 모든 것
- 참여자(member): 일정 보기, 장소 담기·순서 바꾸기·빼기, 방문 체크, 대화, 스스로 나가기
- 만든 사람만: 일정 삭제, 이름·날짜 바꾸기, 공개·비공개, 초대 링크 만들기

일정이 지워져도 메모리 버전은 참여 기록이 남지만, 일정 번호를 다시 쓰지 않고 읽을 때 일정이 있는지 확인하므로 보이지 않는다.
DB에서는 ON DELETE CASCADE로 함께 지운다.
"""

import threading
from datetime import UTC, datetime
from typing import Literal

from app.core.errors import AppError, register_errors
from app.itineraries import errors as _errors  # noqa: F401  ITINERARY_NOT_FOUND, FORBIDDEN 등록
from app.itineraries.repository import Itinerary, ItineraryRepository

Role = Literal["owner", "member"]

register_errors(
    {
        "OWNER_ONLY": (
            403,
            {"ko": "일정을 만든 사람만 할 수 있어요.", "en": "Only the person who created this walk can do this."},
        ),
    }
)


class MemberRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (일정 번호, 회원 번호) → 참여한 시각. dict는 넣은 순서를 기억한다 (먼저 참여한 순)
        self._items: dict[tuple[int, int], datetime] = {}

    def add(self, itinerary_id: int, user_id: int) -> bool:
        """참여시킨다. 새로 참여했으면 True, 이미 참여 중이면 False."""
        with self._lock:
            key = (itinerary_id, user_id)
            if key in self._items:
                return False
            self._items[key] = datetime.now(UTC)
            return True

    def remove(self, itinerary_id: int, user_id: int) -> None:
        with self._lock:
            self._items.pop((itinerary_id, user_id), None)

    def is_member(self, itinerary_id: int, user_id: int) -> bool:
        return (itinerary_id, user_id) in self._items

    def list_members(self, itinerary_id: int) -> list[tuple[int, datetime]]:
        """[(회원 번호, 참여 시각)] 먼저 참여한 순."""
        return [(uid, at) for (iid, uid), at in self._items.items() if iid == itinerary_id]

    def count(self, itinerary_id: int) -> int:
        return sum(1 for (iid, _) in self._items if iid == itinerary_id)

    def itinerary_ids_of(self, user_id: int) -> list[int]:
        """이 회원이 참여자로 들어간 일정 번호."""
        return [iid for (iid, uid) in self._items if uid == user_id]

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때 그 회원의 참여 기록을 모두 지운다."""
        with self._lock:
            for key in [k for k in self._items if k[1] == user_id]:
                del self._items[key]


_repository = MemberRepository()


def get_member_repository() -> MemberRepository:
    """서버 전체가 함께 쓰는 참여자 저장소. 테스트에서는 dependency_overrides로 새것을 끼운다."""
    return _repository


def role_of(itinerary: Itinerary, user_id: int, members: MemberRepository) -> Role | None:
    if itinerary.owner_id == user_id:
        return "owner"
    if members.is_member(itinerary.id, user_id):
        return "member"
    return None


def get_accessible(
    itineraries: ItineraryRepository,
    members: MemberRepository,
    user_id: int,
    itinerary_id: int,
    *,
    owner_only: bool = False,
) -> tuple[Itinerary, Role]:
    """일정을 꺼내고 권한을 확인한다.

    없는 일정 404 ITINERARY_NOT_FOUND, 만든 사람도 참여자도 아니면 403 FORBIDDEN,
    owner_only인데 참여자면 403 OWNER_ONLY.
    """
    itinerary = itineraries.get(itinerary_id)
    if itinerary is None:
        raise AppError("ITINERARY_NOT_FOUND")
    role = role_of(itinerary, user_id, members)
    if role is None:
        raise AppError("FORBIDDEN")
    if owner_only and role != "owner":
        raise AppError("OWNER_ONLY")
    return itinerary, role
