"""일정 대화 API 주소 (router 층). 모두 로그인 필수.

50. GET  /api/v1/conversations                          대화 목록
51. GET  /api/v1/itineraries/{itinerary_id}/messages    일정 대화 보기 (?after=마지막 번호 → 그 뒤 메시지만)
52. POST /api/v1/itineraries/{itinerary_id}/messages    메시지 보내기 (보내면 연결된 사람에게 바로 알림)
60. WS   /api/v1/itineraries/{itinerary_id}/messages/ws 새 메시지 실시간 알림 (realtime.py)
"""

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from fastapi.concurrency import run_in_threadpool

from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.deps import CurrentUser, user_from_access_token
from app.core.errors import get_language, resolve_language
from app.core.security import ACCESS_COOKIE
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.messages import schemas
from app.messages.realtime import (
    CLOSE_BAD_ORIGIN,
    CLOSE_FORBIDDEN,
    CLOSE_NOT_FOUND,
    CLOSE_UNAUTHENTICATED,
    MessageHub,
    get_message_hub,
)
from app.messages.repository import MessageRepository, get_message_repository
from app.messages.service import MessageService
from app.moderation.client import TextModerator, get_moderator
from app.notifications.router import Notifications
from app.notifications.service import safe

conversations_router = APIRouter(prefix="/api/v1/conversations", tags=["함께하기"])
router = APIRouter(prefix="/api/v1/itineraries", tags=["함께하기"])


def get_message_service(
    messages: Annotated[MessageRepository, Depends(get_message_repository)],
    itineraries: Annotated[ItineraryRepository, Depends(get_itinerary_repository)],
    members: Annotated[MemberRepository, Depends(get_member_repository)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
    moderator: Annotated[TextModerator, Depends(get_moderator)],
) -> MessageService:
    return MessageService(messages, itineraries, members, users, moderator)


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
async def send_message(
    itinerary_id: int,
    body: schemas.MessageCreateRequest,
    user: CurrentUser,
    service: Service,
    lang: Lang,
    hub: Annotated[MessageHub, Depends(get_message_hub)],
    notifications: Notifications,
):
    """저장한 뒤(나중에 DB라 스레드에서) 같은 일정에 연결된 사람 모두에게 바로 알린다.
    대화 화면을 열어 두지 않은 사람에게는 알림(64번 목록)을 남긴다."""
    message = await run_in_threadpool(service.send_message, user.id, itinerary_id, body.content)
    await hub.broadcast(itinerary_id, lambda receiver_id, receiver_lang: service.realtime_payload(message, receiver_id, receiver_lang))
    watching = hub.user_ids(itinerary_id)
    await run_in_threadpool(safe, lambda: notifications.message_sent(itinerary_id, user.id, message.content, watching))
    return service.to_item(message, user.id, lang)


def _origin_allowed(websocket: WebSocket, settings: Settings) -> bool:
    """브라우저가 보낸 Origin이 우리 프론트인지. 다른 사이트가 로그인 쿠키로 몰래 연결하는 것(CSWSH)을 막는다.

    허용: 같은 주소(Host), .env의 CORS_ORIGINS, FRONTEND_URL의 앞부분. Origin이 없으면(브라우저가 아님) 허용.
    """
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    allowed = set(settings.cors_origin_list)
    front = urlsplit(settings.frontend_url or "")
    if front.scheme and front.netloc:
        allowed.add(f"{front.scheme}://{front.netloc}")
    host = websocket.headers.get("host")
    if host:
        allowed.update({f"http://{host}", f"https://{host}"})
    return origin.rstrip("/") in allowed


@router.websocket("/{itinerary_id}/messages/ws")
async def message_socket(
    websocket: WebSocket,
    itinerary_id: int,
    service: Service,
    hub: Annotated[MessageHub, Depends(get_message_hub)],
    settings: Annotated[Settings, Depends(get_settings)],
    users: Annotated[UserRepository, Depends(get_user_repository)],
):
    """일정 대화 화면이 열려 있는 동안 연결한다 (API 60).

    - 로그인 쿠키(wcc_access)로 회원을 확인하고, 만든 사람·참여자만 받는다.
    - 서버 → 앱: {"type": "ready"} 연결됨, {"type": "message", "message": {...}} 새 메시지, {"type": "pong"}
    - 앱 → 서버: {"type": "ping"} (30초마다, 연결이 살아 있는지 확인)
    - 닫기 코드: 4401 로그인 필요, 4403 볼 수 없음, 4404 없는 일정, 1008 허용하지 않은 사이트
    """
    await websocket.accept()
    if not _origin_allowed(websocket, settings):
        await websocket.close(code=CLOSE_BAD_ORIGIN)
        return
    user = user_from_access_token(settings, users, websocket.cookies.get(ACCESS_COOKIE))
    if user is None:
        await websocket.close(code=CLOSE_UNAUTHENTICATED)
        return
    problem = service.can_connect(user.id, itinerary_id)
    if problem:
        await websocket.close(code=CLOSE_NOT_FOUND if problem == "not_found" else CLOSE_FORBIDDEN)
        return

    lang = resolve_language(websocket.query_params.get("lang") or websocket.headers.get("accept-language"))
    await hub.join(itinerary_id, websocket, user.id, lang)
    try:
        await websocket.send_json({"type": "ready"})
        while True:
            data = await websocket.receive_json()
            if isinstance(data, dict) and data.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        await hub.leave(itinerary_id, websocket)
