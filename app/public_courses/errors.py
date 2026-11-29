"""공개 코스 오류 코드와 언어별 메시지.

ITINERARY_NOT_FOUND, FORBIDDEN은 여행 일정 기능(app/itineraries/errors.py)에 있는 것을 같이 쓴다.
"""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "PUBLIC_COURSE_NOT_FOUND": (
        status.HTTP_404_NOT_FOUND,
        {"ko": "없거나 비공개로 바뀐 코스입니다.", "en": "This course does not exist or is no longer public."},
    ),
    "EMPTY_ITINERARY": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {"ko": "장소를 1곳 이상 담아야 공개할 수 있어요.", "en": "Add at least one place before publishing."},
    ),
}

register_errors(_ERRORS)
