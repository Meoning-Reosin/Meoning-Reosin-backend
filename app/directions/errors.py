"""길 찾기 오류 코드와 언어별 메시지."""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "ROUTE_PLACES_INVALID": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {"ko": "장소 번호를 2~15개, 쉼표로 이어서 보내 주세요 (예: 1,3,5).", "en": "Send 2–15 place IDs separated by commas (e.g. 1,3,5)."},
    ),
}

register_errors(_ERRORS)
