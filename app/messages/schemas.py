"""일정 대화 API의 요청·응답 모양 (명세서 50~52번)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class MessageCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500, description="메시지 (1~500자, 앞뒤 띄어쓰기 제거)")

    @field_validator("content", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value


class Sender(BaseModel):
    user_id: int | None  # 탈퇴한 사용자면 null
    nickname: str  # 탈퇴한 사용자면 '탈퇴한 사용자' / 'Former member'
    profile_image_url: str | None


class MessageItem(BaseModel):
    message_id: int
    sender: Sender
    content: str
    created_at: datetime
    is_mine: bool


class MessageListResponse(BaseModel):
    """51. 오래된 것부터. 다음에 새 메시지만 받으려면 마지막 message_id를 after로 보낸다."""

    items: list[MessageItem]
    last_message_id: int | None  # 이번 응답의 마지막 번호. 없으면 보낸 after 그대로(없으면 null)


class LastMessage(BaseModel):
    content: str
    sender_nickname: str
    created_at: datetime
    is_mine: bool


class Conversation(BaseModel):
    """50. 대화 목록의 한 줄 (내가 만들었거나 참여한 일정마다)"""

    itinerary_id: int
    title: str
    my_role: Literal["owner", "member"]
    member_count: int
    last_message: LastMessage | None  # 아직 메시지가 없으면 null


class ConversationListResponse(BaseModel):
    items: list[Conversation]
