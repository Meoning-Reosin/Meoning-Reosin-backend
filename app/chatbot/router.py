"""해치 챗봇 API 주소 (router 층). 로그인 없이 쓸 수 있다.

39. POST /api/v1/chat             질문하기 (질문 버튼 또는 글자)
59. GET  /api/v1/chat/questions   질문 버튼 목록
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.chatbot import schemas
from app.chatbot.rag import ChatRag, get_chat_rag
from app.chatbot.service import ChatbotService
from app.core.errors import get_language
from app.moderation.client import TextModerator, get_moderator
from app.places.repository import PlaceRepository, get_place_repository

router = APIRouter(prefix="/api/v1/chat", tags=["해치 챗봇"])


def get_chatbot_service(
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    rag: Annotated[ChatRag | None, Depends(get_chat_rag)],
    moderator: Annotated[TextModerator, Depends(get_moderator)],
) -> ChatbotService:
    return ChatbotService(places, rag=rag, moderator=moderator)


Service = Annotated[ChatbotService, Depends(get_chatbot_service)]
Lang = Annotated[str, Depends(get_language)]


@router.get("/questions", response_model=schemas.QuestionListResponse)
def list_questions(service: Service, lang: Lang):
    """첫 인사와 질문 버튼 (고른 언어)."""
    return service.questions(lang=lang)


@router.post("", response_model=schemas.ChatResponse)
def ask(body: schemas.ChatRequest, service: Service, lang: Lang):
    """질문 버튼은 정해 둔 답, 직접 쓴 글은 AI 답(설정이 있을 때) 또는 정해 둔 답.
    장소 카드와 바로 가기를 붙인다. 알맞은 답이 없으면 기본 안내와 is_fallback=true,
    직접 쓴 글이 비속어 검사나 콘텐츠 필터에 걸리면 정해 둔 거절 답과 is_blocked=true."""
    return service.ask(body, lang=lang)
