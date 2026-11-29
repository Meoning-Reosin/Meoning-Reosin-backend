"""초대 링크와 함께하는 사람 (명세서 46~49번 + 스스로 나가기).

규칙 (미결 사항)
- Q-37: 초대 링크는 7일 뒤 끝난다. 일정당 함께하는 사람은 만든 사람 포함 최대 10명.
- 46: 아직 안 끝난 링크가 있으면 새로 만들지 않고 같은 링크를 돌려준다. 만든 사람만 만들 수 있다.
- 47: 끝났거나 없는 링크는 404. 로그인 없이 볼 수 있다 (제목, 초대한 사람, 장소 순서).
- 48: 이미 함께하는 중이면 그대로 200 (joined=false). 10명이 차면 409 ITINERARY_FULL.
- Q-36: 참여자는 스스로 나갈 수 있다. 만든 사람은 나갈 수 없다(일정을 지운다).
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from app.auth.repository import UserRepository
from app.core.errors import AppError, register_errors
from app.invites import schemas
from app.invites.repository import Invite, InviteRepository
from app.itineraries.members import MemberRepository, get_accessible, role_of
from app.itineraries.repository import ItineraryRepository
from app.places.repository import PlaceRepository, pick

INVITE_DAYS = 7
MAX_MEMBERS = 10  # 만든 사람 포함

register_errors(
    {
        "INVITE_NOT_FOUND": (404, {"ko": "끝났거나 없는 초대 링크예요. 보낸 사람에게 새 링크를 요청해 주세요.", "en": "This invite link has expired or does not exist. Ask for a new link."}),
        "ITINERARY_FULL": (409, {"ko": f"함께할 수 있는 인원({MAX_MEMBERS}명)이 다 찼어요.", "en": f"This walk is full ({MAX_MEMBERS} people)."}),
        "OWNER_CANNOT_LEAVE": (422, {"ko": "일정을 만든 사람은 나갈 수 없어요. 일정을 삭제해 주세요.", "en": "The creator cannot leave. Delete the walk instead."}),
    }
)


def _now() -> datetime:
    return datetime.now(UTC)


class InviteService:
    def __init__(
        self,
        invites: InviteRepository,
        itineraries: ItineraryRepository,
        members: MemberRepository,
        users: UserRepository,
        places: PlaceRepository,
        frontend_url: str = "",
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.invites = invites
        self.itineraries = itineraries
        self.members = members
        self.users = users
        self.places = places
        self.frontend_origin = _origin(frontend_url)
        self.clock = clock

    # ------------------------------------------------------------------ 46. 초대 링크 만들기
    def create_invite(self, user_id: int, itinerary_id: int) -> schemas.InviteResponse:
        itinerary, _ = get_accessible(self.itineraries, self.members, user_id, itinerary_id, owner_only=True)
        now = self.clock()
        invite = self.invites.latest_valid(itinerary.id, now) or self.invites.create(
            itinerary.id, user_id, now, now + timedelta(days=INVITE_DAYS)
        )
        path = f"/invites/{invite.token}"
        return schemas.InviteResponse(
            token=invite.token,
            path=path,
            url=f"{self.frontend_origin}{path}" if self.frontend_origin else None,
            expires_at=invite.expires_at,
        )

    # ------------------------------------------------------------------ 47. 미리보기
    def preview(self, token: str, user_id: int | None, *, lang: str) -> schemas.InvitePreview:
        invite, itinerary = self._valid(token)
        host = self.users.get(itinerary.owner_id)
        count = 1 + self.members.count(itinerary.id)
        places = [p for item in itinerary.items if (p := self.places.get_place(item.place_id)) is not None]
        return schemas.InvitePreview(
            itinerary_id=itinerary.id,
            title=itinerary.title,
            host_nickname=host.nickname if host else "",
            member_count=count,
            max_members=MAX_MEMBERS,
            is_full=count >= MAX_MEMBERS,
            expires_at=invite.expires_at,
            places=[
                schemas.PreviewPlace(
                    order=i,
                    place_id=p.id,
                    name=pick(p.name, lang),
                    name_en=pick(p.name, "en"),
                    thumbnail_url=p.thumbnail_url,
                )
                for i, p in enumerate(places, start=1)
            ],
            my_role=role_of(itinerary, user_id, self.members) if user_id is not None else None,
        )

    # ------------------------------------------------------------------ 48. 참여
    def join(self, token: str, user_id: int) -> schemas.JoinResponse:
        _, itinerary = self._valid(token)
        if role_of(itinerary, user_id, self.members) is not None:
            return schemas.JoinResponse(itinerary_id=itinerary.id, joined=False)
        if 1 + self.members.count(itinerary.id) >= MAX_MEMBERS:
            raise AppError("ITINERARY_FULL")
        self.members.add(itinerary.id, user_id)
        return schemas.JoinResponse(itinerary_id=itinerary.id, joined=True)

    # ------------------------------------------------------------------ 49. 함께하는 사람
    def list_members(self, user_id: int, itinerary_id: int) -> schemas.MemberListResponse:
        itinerary, _ = get_accessible(self.itineraries, self.members, user_id, itinerary_id)
        rows = [(itinerary.owner_id, "owner", itinerary.created_at)] + [
            (uid, "member", at) for uid, at in self.members.list_members(itinerary.id)
        ]
        items = []
        for uid, role, at in rows:
            user = self.users.get(uid)
            if user is None:  # 탈퇴한 회원 (참여 기록은 탈퇴 때 지우지만 혹시 남아 있으면 건너뜀)
                continue
            items.append(
                schemas.Member(
                    user_id=uid, nickname=user.nickname, profile_image_url=user.profile_image_url, role=role, joined_at=at
                )
            )
        return schemas.MemberListResponse(items=items, max_members=MAX_MEMBERS)

    # ------------------------------------------------------------------ 스스로 나가기 (Q-36)
    def leave(self, user_id: int, itinerary_id: int) -> None:
        itinerary, role = get_accessible(self.itineraries, self.members, user_id, itinerary_id)
        if role == "owner":
            raise AppError("OWNER_CANNOT_LEAVE")
        self.members.remove(itinerary.id, user_id)

    # ------------------------------------------------------------------ 공통
    def _valid(self, token: str):
        invite: Invite | None = self.invites.get(token)
        itinerary = self.itineraries.get(invite.itinerary_id) if invite else None
        if invite is None or itinerary is None or invite.expires_at <= self.clock():
            raise AppError("INVITE_NOT_FOUND")
        return invite, itinerary


def _origin(url: str) -> str:
    """'http://127.0.0.1:5173/login/done' → 'http://127.0.0.1:5173'"""
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
