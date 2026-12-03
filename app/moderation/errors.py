"""비속어 검사 오류 코드와 언어별 메시지. 쓰는 법: raise AppError("INAPPROPRIATE_TEXT", field="nickname")."""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "INAPPROPRIATE_TEXT": (
        status.HTTP_400_BAD_REQUEST,
        {
            "ko": "부적절한 표현이 들어 있어요. 다른 표현으로 다시 입력해 주세요.",
            "en": "This contains inappropriate language. Please try different wording.",
        },
    ),
}

register_errors(_ERRORS)
