"""알림 오류 코드와 언어별 메시지."""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "NOTIFICATION_NOT_FOUND": (
        status.HTTP_404_NOT_FOUND,
        {"ko": "없는 알림입니다.", "en": "Notification not found."},
    ),
}

register_errors(_ERRORS)
