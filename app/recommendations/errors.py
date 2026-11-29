"""추천 오류 코드와 언어별 메시지. 없는 장소는 관광지의 PLACE_NOT_FOUND를 같이 쓴다."""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "SAME_PLACE": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {"ko": "서로 다른 두 장소를 골라 주세요.", "en": "Choose two different places."},
    ),
    "CATEGORY_NOT_FOUND": (
        status.HTTP_404_NOT_FOUND,
        {"ko": "없는 카테고리입니다.", "en": "Category not found."},
    ),
}

register_errors(_ERRORS)
