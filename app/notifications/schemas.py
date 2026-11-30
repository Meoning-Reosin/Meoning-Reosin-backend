"""알림 요청·응답 모양."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.notifications.repository import NotificationType


class Actor(BaseModel):
    user_id: int | None = Field(description="탈퇴한 회원이면 null")
    nickname: str = Field(description="탈퇴한 회원이면 '탈퇴한 사용자' / 'Former member'")
    profile_image_url: str | None


class NotificationItem(BaseModel):
    notification_id: int
    type: NotificationType = Field(
        description="member_joined 함께하기 시작 / member_left 나감 / message 새 메시지 / itinerary_deleted 일정 삭제"
    )
    itinerary_id: int
    itinerary_title: str = Field(description="알림을 만든 때의 일정 이름")
    actor: Actor = Field(description="한 사람 (탈퇴했으면 user_id null)")
    preview: str | None = Field(description="message: 마지막 메시지 앞부분 (80자)")
    count: int = Field(description="message: 안 읽은 새 메시지 수. 같은 일정 메시지 알림은 하나로 합친다")
    link: str | None = Field(description="누르면 갈 앱 주소. 일정이 지워졌으면 null")
    created_at: datetime
    is_read: bool


class NotificationListResponse(BaseModel):
    items: list[NotificationItem]
    unread_count: int
    page: int
    size: int
    total: int


class UnreadCountResponse(BaseModel):
    unread_count: int


class ReadResponse(BaseModel):
    updated: int = Field(description="이번에 읽음으로 바뀐 알림 수")
    unread_count: int


class NotificationSettingsResponse(BaseModel):
    walk_chat: bool = Field(description="일정 대화 새 메시지 알림")
    events: bool = Field(description="서울 행사 소식 (지금은 저장만, 행사 알림은 확장안)")


class NotificationSettingsUpdate(BaseModel):
    walk_chat: bool | None = None
    events: bool | None = None
