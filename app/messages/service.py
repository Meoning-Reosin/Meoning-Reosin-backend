"""일정 대화 (명세서 50~52번). 일정을 만든 사람과 참여자만 보고 보낸다.

새 메시지 받기: 지금은 화면이 열려 있는 동안 몇 초마다 51번을 after와 함께 다시 부른다 (Q-38의 REST 부분).
WebSocket 실시간 알림(API 60)은 다음 단계. 붙여도 저장·조회는 이 API를 그대로 쓴다.
"""

from app.auth.repository import UserRepository
from app.itineraries.members import MemberRepository, get_accessible, role_of
from app.itineraries.repository import ItineraryRepository
from app.messages import schemas
from app.messages.repository import Message, MessageRepository

FORMER_MEMBER = {"ko": "탈퇴한 사용자", "en": "Former member"}


class MessageService:
    def __init__(
        self,
        messages: MessageRepository,
        itineraries: ItineraryRepository,
        members: MemberRepository,
        users: UserRepository,
    ) -> None:
        self.messages = messages
        self.itineraries = itineraries
        self.members = members
        self.users = users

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

    # ------------------------------------------------------------------ 52. 보내기
    def send(self, user_id: int, itinerary_id: int, content: str, *, lang: str) -> schemas.MessageItem:
        itinerary, _ = get_accessible(self.itineraries, self.members, user_id, itinerary_id)
        return self._item(self.messages.add(itinerary.id, user_id, content), user_id, lang)

    # ------------------------------------------------------------------ 공통
    def _sender(self, message: Message, lang: str) -> schemas.Sender:
        user = self.users.get(message.sender_id)
        if user is None:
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
