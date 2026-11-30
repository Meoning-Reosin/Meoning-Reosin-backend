"""사진 인식 오류 코드와 언어별 메시지.

쓰는 법: raise AppError("코드"). 응답 모양과 언어 고르기는 app/core/errors.py가 맡는다.
"""

from fastapi import status

from app.core.errors import register_errors
from app.recognitions import config

_ERRORS = {
    "EMPTY_FILE": (
        status.HTTP_400_BAD_REQUEST,
        {"ko": "빈 파일입니다.", "en": "The file is empty."},
    ),
    "IMAGE_TOO_LARGE": (
        status.HTTP_413_CONTENT_TOO_LARGE,
        {
            "ko": f"이미지 용량은 {config.MAX_IMAGE_MB}MB 이하여야 합니다.",
            "en": f"Image must be {config.MAX_IMAGE_MB}MB or smaller.",
        },
    ),
    "UNSUPPORTED_IMAGE_TYPE": (
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        {
            "ko": "지원하지 않는 이미지 형식입니다. (jpeg, png, webp, heic)",
            "en": "Unsupported image type. (jpeg, png, webp, heic)",
        },
    ),
    "HEIC_NOT_SUPPORTED": (
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        {
            "ko": "HEIC 사진은 인식할 수 없어요. JPEG나 PNG 사진으로 다시 시도해 주세요.",
            "en": "HEIC photos can't be recognized. Please try a JPEG or PNG photo.",
        },
    ),
    "IMAGE_UNREADABLE": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {
            "ko": "사진을 읽을 수 없어요. 다른 사진으로 다시 시도해 주세요.",
            "en": "We couldn't read this photo. Please try another one.",
        },
    ),
    "RECOGNITION_UNAVAILABLE": (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        {
            "ko": "지금은 사진 인식을 할 수 없어요. 잠시 후 다시 시도해 주세요.",
            "en": "Photo recognition is unavailable right now. Please try again shortly.",
        },
    ),
    "RECOGNITION_NOT_FOUND": (
        status.HTTP_404_NOT_FOUND,
        {"ko": "없는 인식 기록입니다.", "en": "Recognition not found."},
    ),
}

register_errors(_ERRORS)
