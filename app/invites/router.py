"""초대·함께하는 사람 API 주소 (router 층). API 번호는 명세서의 API 목록 탭 번호다.

46. POST   /api/v1/itineraries/{itinerary_id}/invites     초대 링크 만들기 (만든 사람만)
47. GET    /api/v1/invites/{token}                        초대 미리보기 (로그인 선택)
48. POST   /api/v1/invites/{token}/join                   초대받은 일정에 참여
49. GET    /api/v1/itineraries/{itinerary_id}/members     함께하는 사람
--  DELETE /api/v1/itineraries/{itinerary_id}/members/me  일정에서 나가기 (Q-36, 명세서에 아직 번호 없음)
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.deps import CurrentUser, OptionalUser
from app.core.errors import get_language
from app.invites import schemas
from app.invites.repository import InviteRepository, get_invite_repository
from app.invites.service import InviteService
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.notifications.router import Notifications
from app.notifications.service import safe
from app.places.repository import PlaceRepository, get_place_repository

router = APIRouter(prefix="/api/v1/invites", tags=["함께하기"])
itinerary_router = APIRouter(prefix="/api/v1/itineraries", tags=["함께하기"])


def get_invite_service(
    invites: Annotated[InviteRepository, Depends(get_invite_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    members: Annotated[MemberRepository, Depends(get_member_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> InviteService:
    return InviteService(invites, itineraries, members, users, places, frontend_url=settings.frontend_url)


Service = Annotated[InviteService, Depends(get_invite_service)]


@itinerary_router.post("/{itinerary_id}/invites", response_model=schemas.InviteResponse, status_code=status.HTTP_201_CREATED)
def create_invite(itinerary_id: int, user: CurrentUser, service: Service):
    """초대 링크 (7일). 아직 쓸 수 있는 링크가 있으면 같은 링크를 돌려준다."""
    return service.create_invite(user.id, itinerary_id)


@router.get("/{token}", response_model=schemas.InvitePreview)
def preview_invite(token: str, service: Service, user: OptionalUser, lang: Annotated[str, Depends(get_language)]):
    """끝났거나 없는 링크는 404 INVITE_NOT_FOUND."""
    return service.preview(token, user.id if user else None, lang=lang)


@router.post("/{token}/join", response_model=schemas.JoinResponse)
def join_invite(token: str, user: CurrentUser, service: Service, notifications: Notifications):
    """이미 함께하는 중이면 그대로 200 (joined=false). 인원이 다 찼으면 409 ITINERARY_FULL.
    새로 참여하면 만든 사람과 다른 참여자에게 알림."""
    result = service.join(token, user.id)
    if result.joined:
        safe(lambda: notifications.member_joined(result.itinerary_id, user.id))
    return result


@itinerary_router.get("/{itinerary_id}/members", response_model=schemas.MemberListResponse)
def list_members(itinerary_id: int, user: CurrentUser, service: Service):
    """만든 사람이 맨 앞, 그다음 먼저 참여한 순."""
    return service.list_members(user.id, itinerary_id)


@itinerary_router.delete("/{itinerary_id}/members/me", status_code=status.HTTP_204_NO_CONTENT)
def leave_itinerary(itinerary_id: int, user: CurrentUser, service: Service, notifications: Notifications):
    """참여자가 스스로 나간다. 만든 사람은 422 OWNER_CANNOT_LEAVE. 남은 사람에게 알림."""
    service.leave(user.id, itinerary_id)
    safe(lambda: notifications.member_left(itinerary_id, user.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
