"""회원 기능 오류 코드와 언어별 메시지.

쓰는 법: raise AppError("코드"). 응답 모양과 언어 고르기는 app/core/errors.py가 맡는다.
"""

from fastapi import status

from app.core.errors import register_errors

_ERRORS = {
    "GOOGLE_NOT_CONFIGURED": (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        {"ko": "Google 로그인이 아직 설정되지 않았습니다.", "en": "Google sign-in is not configured yet."},
    ),
    "GOOGLE_LOGIN_CANCELLED": (
        status.HTTP_400_BAD_REQUEST,
        {"ko": "Google 로그인이 취소되었습니다.", "en": "Google sign-in was cancelled."},
    ),
    "INVALID_STATE": (
        status.HTTP_400_BAD_REQUEST,
        {
            "ko": "로그인 요청이 만료되었거나 올바르지 않습니다. 처음부터 다시 로그인해 주세요.",
            "en": "The sign-in request expired or is invalid. Please sign in again.",
        },
    ),
    "GOOGLE_AUTH_FAILED": (
        status.HTTP_502_BAD_GATEWAY,
        {"ko": "Google 계정 확인에 실패했습니다. 다시 시도해 주세요.", "en": "Could not verify your Google account. Please try again."},
    ),
    "GOOGLE_EMAIL_NOT_VERIFIED": (
        status.HTTP_403_FORBIDDEN,
        {"ko": "이메일 인증이 끝난 Google 계정만 사용할 수 있습니다.", "en": "Only Google accounts with a verified email can be used."},
    ),
    "SIGNUP_TOKEN_INVALID": (
        status.HTTP_401_UNAUTHORIZED,
        {"ko": "가입 시간이 지났습니다. 처음부터 다시 로그인해 주세요.", "en": "Sign-up expired. Please sign in again."},
    ),
    "TERMS_REQUIRED": (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {"ko": "이용약관과 개인정보 수집·이용에 동의해야 가입할 수 있습니다.", "en": "You must agree to the terms and privacy policy to sign up."},
    ),
    "NOT_AUTHENTICATED": (
        status.HTTP_401_UNAUTHORIZED,
        {"ko": "로그인이 필요합니다.", "en": "Please sign in."},
    ),
    "REFRESH_TOKEN_INVALID": (
        status.HTTP_401_UNAUTHORIZED,
        {"ko": "로그인이 만료되었습니다. 다시 로그인해 주세요.", "en": "Your session has expired. Please sign in again."},
    ),
    "PROFILE_IMAGE_TOO_LARGE": (
        status.HTTP_413_CONTENT_TOO_LARGE,
        {"ko": "프로필 사진은 5MB 이하여야 합니다.", "en": "Profile photo must be 5MB or smaller."},
    ),
    "PROFILE_IMAGE_UNSUPPORTED": (
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        {"ko": "jpeg, png, webp, heic 사진만 올릴 수 있습니다.", "en": "Only JPEG, PNG, WebP and HEIC photos are supported."},
    ),
}

# --- 카카오·네이버 로그인 ---
_ERRORS.update(
    {
        "OAUTH_NOT_CONFIGURED": (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"ko": "이 로그인 방법은 아직 설정되지 않았습니다.", "en": "This sign-in method is not configured yet."},
        ),
        "OAUTH_LOGIN_CANCELLED": (
            status.HTTP_400_BAD_REQUEST,
            {"ko": "로그인이 취소되었습니다.", "en": "Sign-in was cancelled."},
        ),
        "OAUTH_AUTH_FAILED": (
            status.HTTP_502_BAD_GATEWAY,
            {"ko": "계정 확인에 실패했습니다. 다시 시도해 주세요.", "en": "Could not verify your account. Please try again."},
        ),
        # detail에 provider(google/kakao/naver/email)가 함께 온다. 프론트가 "Google로 가입된 이메일이에요"처럼 보여 준다
        "EMAIL_ALREADY_USED": (
            status.HTTP_409_CONFLICT,
            {
                "ko": "이미 다른 방법으로 가입된 이메일입니다. 그 방법으로 로그인해 주세요.",
                "en": "This email is already registered with another sign-in method. Please use that method.",
            },
        ),
    }
)

# --- 이메일 가입·로그인 ---
_ERRORS.update(
    {
        "EMAIL_CODE_INVALID": (
            status.HTTP_400_BAD_REQUEST,
            {
                "ko": "인증 코드가 맞지 않거나 시간이 지났습니다. 코드를 다시 받아 주세요.",
                "en": "The code is wrong or has expired. Please request a new one.",
            },
        ),
        # detail에 retry_after(초)가 함께 온다
        "EMAIL_CODE_TOO_SOON": (
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"ko": "코드를 너무 자주 요청했습니다. 잠시 후 다시 시도해 주세요.", "en": "Too many code requests. Please try again shortly."},
        ),
        "MAIL_SEND_FAILED": (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"ko": "메일을 보내지 못했습니다. 잠시 후 다시 시도해 주세요.", "en": "Could not send the email. Please try again shortly."},
        ),
        "WEAK_PASSWORD": (
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"ko": "비밀번호는 8~64자이고 영문과 숫자를 모두 넣어야 합니다.", "en": "Passwords must be 8–64 characters with letters and numbers."},
        ),
        "INVALID_CREDENTIALS": (
            status.HTTP_401_UNAUTHORIZED,
            {"ko": "이메일 또는 비밀번호가 맞지 않습니다.", "en": "The email or password is incorrect."},
        ),
        # detail에 retry_after(초)가 함께 온다
        "LOGIN_LOCKED": (
            status.HTTP_429_TOO_MANY_REQUESTS,
            {
                "ko": "비밀번호를 여러 번 틀려 잠시 로그인할 수 없습니다. 10분 뒤에 다시 시도하거나 비밀번호를 재설정해 주세요.",
                "en": "Too many failed attempts. Try again in 10 minutes or reset your password.",
            },
        ),
    }
)

# --- 로그인한 상태에서 비밀번호 바꾸기 ---
# 401을 쓰지 않는다: 프론트가 401이면 로그인 만료로 보고 토큰을 새로 받으려 하기 때문
_ERRORS.update(
    {
        "PASSWORD_NOT_SET": (
            status.HTTP_400_BAD_REQUEST,
            {
                "ko": "소셜 로그인으로 가입한 계정은 비밀번호가 없습니다. 가입한 서비스에서 바꿔 주세요.",
                "en": "Accounts that sign in with a social account have no password here.",
            },
        ),
        "CURRENT_PASSWORD_WRONG": (
            status.HTTP_400_BAD_REQUEST,
            {"ko": "지금 비밀번호가 맞지 않습니다.", "en": "Your current password is incorrect."},
        ),
        "PASSWORD_SAME": (
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"ko": "새 비밀번호가 지금 비밀번호와 같습니다.", "en": "The new password is the same as the current one."},
        ),
    }
)

register_errors(_ERRORS)
