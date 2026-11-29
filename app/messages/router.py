"""일정 대화 API 주소 (router 층). 모두 로그인 필수.

50. GET  /api/v1/conversations                          대화 목록
51. GET  /api/v1/itineraries/{itinerary_id}/messages    일정 대화 보기 (?after=마지막 번호 → 그 뒤 메시지만)
52. POST /api/v1/itineraries/{itinerary_id}/messages    메시지 보내기
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.repository import UserRepository, get_user_repository
from app.core.deps import CurrentUser
from app.core.errors import get_language
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.messages import schemas
from app.messages.repository import MessageRepository, get_message_repository
from app.messages.service import MessageService

conversations_router = APIRouter(prefix="/api/v1/conversations", tags=["함께하기"])
router = APIRouter(prefix="/api/v1/itineraries", tags=["함께하기"])


def get_message_service(
    messages: Annotated[MessageRepository, Depends(get_message_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    members: Annotated[MemberRepository, Depends(get_member_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
) -> MessageService:
    return MessageService(messages, itineraries, members, users)


Service = Annotated[MessageService, Depends(get_message_service)]
Lang = Annotated[str, Depends(get_language)]


@conversations_router.get("", response_model=schemas.ConversationListResponse)
def list_conversations(user: CurrentUser, service: Service, lang: Lang):
    """내가 만들었거나 참여한 일정마다 마지막 메시지. 최근에 대화가 있었던 일정부터."""
    return service.conversations(user.id, lang=lang)


@router.get("/{itinerary_id}/messages", response_model=schemas.MessageListResponse)
def list_messages(
    itinerary_id: int,
    user: CurrentUser,
    service: Service,
    lang: Lang,
    after: Annotated[int | None, Query(ge=0, description="이 번호 다음 메시지만 (새 메시지 확인용)")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return service.list_messages(user.id, itinerary_id, after=after, limit=limit, lang=lang)


@router.post("/{itinerary_id}/messages", response_model=schemas.MessageItem, status_code=status.HTTP_201_CREATED)
def send_message(itinerary_id: int, body: schemas.MessageCreateRequest, user: CurrentUser, service: Service, lang: Lang):
    return service.send(user.id, itinerary_id, body.content, lang=lang)
