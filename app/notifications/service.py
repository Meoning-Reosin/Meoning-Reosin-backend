"""알림 규칙 (service 층).

언제 누구에게 알림을 만드나 (MVP는 앱 안 알림만. 웹 푸시는 확장안)
| 일 | 받는 사람 |
|---|---|
| 초대로 누가 참여 (48) | 그 일정의 만든 사람 + 다른 참여자 |
| 참여자가 나감 (61) | 남아 있는 사람 모두 |
| 새 메시지 (52) | 보낸 사람, 지금 대화 화면을 열어 둔 사람(WebSocket 연결), 일정 대화 알림을 끈 사람을 뺀 모두 |
| 만든 사람이 일정 삭제 (27) | 참여자 모두 (더 이상 들어갈 수 없으니 알려 줌) |

알림을 만들다 실패해도 원래 요청(참여·메시지·삭제)은 실패시키지 않는다 → 부르는 쪽에서 safe()로 감싼다.
"""

import logging
from collections.abc import Callable, Iterable

from app.auth.repository import UserRepository
from app.core.errors import AppError
from app.itineraries.members import MemberRepository
from app.itineraries.repository import Itinerary, ItineraryRepository
from app.notifications import schemas
from app.notifications.repository import Notification, NotificationRepository, NotificationSettings

log = logging.getLogger("app.notifications")

PREVIEW_CHARS = 80
FORMER_MEMBER = {"ko": "탈퇴한 사용자", "en": "Former member"}


def safe(action: Callable[[], None]) -> None:
    """알림은 덤이다. 실패해도 로그만 남기고 원래 요청은 그대로 성공시킨다."""
    try:
        action()
    except Exception:  # noqa: BLE001
        log.exception("알림을 만들지 못했습니다")


class NotificationService:
    def __init__(self, repo: NotificationRepository, itineraries: ItineraryRepository, members: MemberRepository,
                 users: UserRepository) -> None:
        self.repo = repo
        self.itineraries = itineraries
        self.members = members
        self.users = users

    # ------------------------------------------------------------------ 알림 만들기
    def _people(self, itinerary: Itinerary) -> list[int]:
        return [itinerary.owner_id] + [uid for uid, _ in self.members.list_members(itinerary.id)]

    def _nickname(self, user_id: int) -> str | None:
        user = self.users.get(user_id)
        return user.nickname if user else None

    def _send(self, itinerary: Itinerary, recipients: Iterable[int], type_, actor_id: int) -> None:
        nickname = self._nickname(actor_id)
        for uid in dict.fromkeys(recipients):
            if uid != actor_id:
                self.repo.add(uid, type_, itinerary.id, itinerary.title, actor_id, nickname)

    def member_joined(self, itinerary_id: int, actor_id: int) -> None:
        itinerary = self.itineraries.get(itinerary_id)
        if itinerary:
            self._send(itinerary, self._people(itinerary), "member_joined", actor_id)

    def member_left(self, itinerary_id: int, actor_id: int) -> None:
        """나간 뒤에 부른다. 나간 사람이 받은 그 일정 알림은 지운다 (이제 들어갈 수 없으므로)."""
        itinerary = self.itineraries.get(itinerary_id)
        if itinerary:
            self.repo.delete_for_itinerary(itinerary_id, user_id=actor_id)
            self._send(itinerary, self._people(itinerary), "member_left", actor_id)

    def message_sent(self, itinerary_id: int, actor_id: int, content: str, watching: set[int]) -> None:
        itinerary = self.itineraries.get(itinerary_id)
        if itinerary is None:
            return
        nickname = self._nickname(actor_id) or ""
        preview = content if len(content) <= PREVIEW_CHARS else content[: PREVIEW_CHARS - 1] + "…"
        for uid in dict.fromkeys(self._people(itinerary)):
            if uid == actor_id or uid in watching or not self.repo.get_settings(uid).walk_chat:
                continue
            self.repo.add_or_merge_message(uid, itinerary.id, itinerary.title, actor_id, nickname, preview)

    def itinerary_deleting(self, itinerary_id: int, actor_id: int) -> Callable[[], None]:
        """지우기 전에 받는 사람을 기억해 두고, 지운 뒤 부를 함수를 돌려준다."""
        itinerary = self.itineraries.get(itinerary_id)
        recipients = self._people(itinerary) if itinerary else []

        def after_delete() -> None:
            if itinerary is None:
                return
            self.repo.delete_for_itinerary(itinerary_id)
            self._send(itinerary, recipients, "itinerary_deleted", actor_id)

        return after_delete

    # ------------------------------------------------------------------ 64~69. 보기·읽음·설정
    def list(self, user_id: int, *, unread_only: bool, page: int, size: int, lang: str) -> schemas.NotificationListResponse:
        rows = self.repo.list(user_id, unread_only=unread_only)
        start = (page - 1) * size
        return schemas.NotificationListResponse(
            items=[self._item(n, lang) for n in rows[start : start + size]],
            unread_count=self.repo.unread_count(user_id),
            page=page, size=size, total=len(rows),
        )

    def unread_count(self, user_id: int) -> schemas.UnreadCountResponse:
        return schemas.UnreadCountResponse(unread_count=self.repo.unread_count(user_id))

    def read(self, user_id: int, notification_id: int | None) -> schemas.ReadResponse:
        if notification_id is not None and self.repo.get(user_id, notification_id) is None:
            raise AppError("NOTIFICATION_NOT_FOUND")
        updated = self.repo.mark_read(user_id, notification_id)
        return schemas.ReadResponse(updated=updated, unread_count=self.repo.unread_count(user_id))

    def get_settings(self, user_id: int) -> schemas.NotificationSettingsResponse:
        s = self.repo.get_settings(user_id)
        return schemas.NotificationSettingsResponse(walk_chat=s.walk_chat, events=s.events)

    def update_settings(self, user_id: int, body: schemas.NotificationSettingsUpdate) -> schemas.NotificationSettingsResponse:
        current = self.repo.get_settings(user_id)
        saved = self.repo.save_settings(user_id, NotificationSettings(
            walk_chat=current.walk_chat if body.walk_chat is None else body.walk_chat,
            events=current.events if body.events is None else body.events,
        ))
        return schemas.NotificationSettingsResponse(walk_chat=saved.walk_chat, events=saved.events)

    # ------------------------------------------------------------------ 공통
    def _item(self, n: Notification, lang: str) -> schemas.NotificationItem:
        user = self.users.get(n.actor_id) if n.actor_id is not None else None
        actor = schemas.Actor(
            user_id=user.id if user else None,
            nickname=user.nickname if user else (n.actor_nickname if n.actor_id is not None and n.actor_nickname else FORMER_MEMBER.get(lang, FORMER_MEMBER["ko"])),
            profile_image_url=user.profile_image_url if user else None,
        )
        exists = self.itineraries.get(n.itinerary_id) is not None
        link = None
        if exists and n.type != "itinerary_deleted":
            link = f"/itineraries/{n.itinerary_id}/chat" if n.type == "message" else f"/itineraries/{n.itinerary_id}"
        return schemas.NotificationItem(
            notification_id=n.id, type=n.type, itinerary_id=n.itinerary_id, itinerary_title=n.itinerary_title,
            actor=actor, preview=n.preview, count=n.count, link=link, created_at=n.created_at, is_read=n.read_at is not None,
        )
