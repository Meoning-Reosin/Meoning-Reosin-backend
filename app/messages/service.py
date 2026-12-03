"""일정 대화 (명세서 50~52번). 일정을 만든 사람과 참여자만 보고 보낸다.

새 메시지 받기: 화면이 열려 있는 동안 WebSocket(API 60, realtime.py)으로 바로 받는다.
끊긴 동안 놓친 메시지는 51번을 after와 함께 불러 채운다 (Q-38). 저장·조회는 언제나 이 REST API.
"""

from app.auth.repository import UserRepository
from app.itineraries.members import MemberRepository, get_accessible, role_of
from app.itineraries.repository import ItineraryRepository
from app.messages import schemas
from app.moderation.client import TextModerator, WordListModerator, check_text
from app.messages.repository import Message, MessageRepository

FORMER_MEMBER = {"ko": "탈퇴한 사용자", "en": "Former member"}


class MessageService:
    def __init__(
        self,
        messages: MessageRepository,
        itineraries: ItineraryRepository,
        members: MemberRepository,
        users: UserRepository,
        moderator: TextModerator | None = None,
    ) -> None:
        self.messages = messages
        self.itineraries = itineraries
        self.members = members
        self.users = users
        self.moderator = moderator or WordListModerator()  # 메시지 비속어 검사

    # ------------------------------------------------------------------ 50. 대화 목록
    def conversations(self, user_id: int, *, lang: str) -> schemas.ConversationListResponse:
        ids = [it.id for it in self.itineraries.list_owned(user_id)] + self.members.itinerary_ids_of(user_id)
        rows = []
        for itinerary_id in dict.fromkeys(ids):  # 순서 유지하며 겹침 제거
            itinerary = self.itineraries.get(itinerary_id)
            if itinerary is None:
                continue
            last = self.messages.last(itinerary.id)
            rows.append(
                (
                    last.created_at if last else itinerary.updated_at,
                    schemas.Conversation(
                        itinerary_id=itinerary.id,
                        title=itinerary.title,
                        my_role=role_of(itinerary, user_id, self.members),
                        member_count=1 + self.members.count(itinerary.id),
                        last_message=(
                            schemas.LastMessage(
                                content=last.content,
                                sender_nickname=self._sender(last, lang).nickname,
                                created_at=last.created_at,
                                is_mine=last.sender_id == user_id,
                            )
                            if last
                            else None
                        ),
                    ),
                )
            )
        rows.sort(key=lambda row: row[0], reverse=True)  # 최근에 대화가 있었던(없으면 최근에 바뀐) 일정부터
        return schemas.ConversationListResponse(items=[row[1] for row in rows])

    # ------------------------------------------------------------------ 51. 대화 보기
    def list_messages(
        self, user_id: int, itinerary_id: int, *, after: int | None, limit: int, lang: str
    ) -> schemas.MessageListResponse:
        itinerary, _ = get_accessible(self.itineraries, self.members, user_id, itinerary_id)
        items = [self._item(m, user_id, lang) for m in self.messages.list(itinerary.id, after=after, limit=limit)]
        return schemas.MessageListResponse(items=items, last_message_id=items[-1].message_id if items else after)

    # ------------------------------------------------------------------ 52. 보내기 → send_message (아래)
    # ------------------------------------------------------------------ 60. 실시간 연결
    def can_connect(self, user_id: int, itinerary_id: int) -> str | None:
        """연결해도 되면 None, 아니면 이유 ('not_found' / 'forbidden')."""
        itinerary = self.itineraries.get(itinerary_id)
        if itinerary is None:
            return "not_found"
        if role_of(itinerary, user_id, self.members) is None:
            return "forbidden"
        return None

    def realtime_payload(self, message: Message, receiver_id: int, lang: str) -> dict | None:
        """연결된 한 사람에게 보낼 새 메시지 알림. 그 사람이 더 볼 수 없으면 None (연결을 닫게)."""
        if self.can_connect(receiver_id, message.itinerary_id) is not None:
            return None
        return {"type": "message", "message": self._item(message, receiver_id, lang).model_dump(mode="json")}

    def send_message(self, user_id: int, itinerary_id: int, content: str) -> Message:
        """메시지를 저장하고 저장한 메시지를 그대로 돌려준다 (실시간 알림을 만들 때 씀)."""
        itinerary, _ = get_accessible(self.itineraries, self.members, user_id, itinerary_id)
        check_text(self.moderator, content, "content")
        return self.messages.add(itinerary.id, user_id, content)

    def to_item(self, message: Message, user_id: int, lang: str) -> schemas.MessageItem:
        return self._item(message, user_id, lang)

    # ------------------------------------------------------------------ 공통
    def _sender(self, message: Message, lang: str) -> schemas.Sender:
        user = self.users.get(message.sender_id) if message.sender_id is not None else None
        if user is None:  # 탈퇴한 회원 (메모리: 회원이 없음, DB: sender_id가 NULL)
            return schemas.Sender(user_id=None, nickname=FORMER_MEMBER.get(lang, FORMER_MEMBER["ko"]), profile_image_url=None)
        return schemas.Sender(user_id=user.id, nickname=user.nickname, profile_image_url=user.profile_image_url)

    def _item(self, message: Message, user_id: int, lang: str) -> schemas.MessageItem:
        return schemas.MessageItem(
            message_id=message.id,
            sender=self._sender(message, lang),
            content=message.content,
            created_at=message.created_at,
            is_mine=message.sender_id == user_id,
        )
