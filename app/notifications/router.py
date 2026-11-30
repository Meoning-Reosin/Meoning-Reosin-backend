"""알림 API 주소 (router 층). 모두 로그인 필수. API 번호는 명세서의 API 목록 탭 번호다.

64. GET   /api/v1/notifications                         알림 목록 (최근 것부터, ?unread_only=true)
65. GET   /api/v1/notifications/unread-count            안 읽은 알림 수 (위쪽 종 모양 숫자)
66. POST  /api/v1/notifications/{notification_id}/read  알림 하나 읽음
67. POST  /api/v1/notifications/read-all                모두 읽음
68. GET   /api/v1/users/me/notification-settings        알림 설정 보기
69. PATCH /api/v1/users/me/notification-settings        알림 설정 바꾸기 (보낸 값만)

알림 만들기는 다른 기능(초대 참여·나가기·메시지·일정 삭제)의 router가 NotificationService를 불러서 한다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.repository import UserRepository, get_user_repository
from app.core.deps import CurrentUser
from app.core.errors import get_language
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.notifications import errors as _errors  # noqa: F401  오류 코드 등록
from app.notifications import schemas
from app.notifications.repository import NotificationRepository, get_notification_repository
from app.notifications.service import NotificationService

router = APIRouter(prefix="/api/v1/notifications", tags=["알림"])
settings_router = APIRouter(prefix="/api/v1/users/me", tags=["알림"])


def get_notification_service(
    repo: Annotated[NotificationRepository, Depends(get_notification_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    members: Annotated[MemberRepository, Depends(get_member_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
) -> NotificationService:
    return NotificationService(repo, itineraries, members, users)


Notifications = Annotated[NotificationService, Depends(get_notification_service)]


@router.get("", response_model=schemas.NotificationListResponse)
def list_notifications(
    user: CurrentUser,
    service: Notifications,
    lang: Annotated[str, Depends(get_language)],
    unread_only: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 20,
):
    return service.list(user.id, unread_only=unread_only, page=page, size=size, lang=lang)


@router.get("/unread-count", response_model=schemas.UnreadCountResponse)
def unread_count(user: CurrentUser, service: Notifications):
    return service.unread_count(user.id)


@router.post("/read-all", response_model=schemas.ReadResponse)
def read_all(user: CurrentUser, service: Notifications):
    return service.read(user.id, None)


@router.post("/{notification_id}/read", response_model=schemas.ReadResponse)
def read_one(notification_id: int, user: CurrentUser, service: Notifications):
    """남의 알림이거나 없는 알림은 404 NOTIFICATION_NOT_FOUND. 이미 읽은 알림이면 updated=0."""
    return service.read(user.id, notification_id)


@settings_router.get("/notification-settings", response_model=schemas.NotificationSettingsResponse)
def get_settings(user: CurrentUser, service: Notifications):
    return service.get_settings(user.id)


@settings_router.patch("/notification-settings", response_model=schemas.NotificationSettingsResponse)
def update_settings(body: schemas.NotificationSettingsUpdate, user: CurrentUser, service: Notifications):
    return service.update_settings(user.id, body)
