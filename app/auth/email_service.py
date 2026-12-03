"""이메일 가입·로그인·비밀번호 재설정 (service 층).

가입
1. POST /auth/email/signup/code {email}: 6자리 코드를 메일로 보낸다. 이미 가입된 이메일이면 그 방법을 알려 준다.
2. POST /auth/email/signup {email, code, password, nickname, 약관 동의}: 코드가 맞으면 가입 + 로그인.

로그인: POST /auth/email/login {email, password}. 5번 틀리면 10분 잠금.
   가입하지 않은 이메일과 비밀번호가 틀린 경우를 같은 오류로 답한다 (가입 여부를 알 수 없게).

비밀번호 재설정
1. POST /auth/email/password-reset/code {email}: 이메일로 가입한 회원이면 코드를 보낸다.
   회원이 아니어도 똑같이 성공으로 답한다 (가입 여부를 알 수 없게).
2. POST /auth/email/password-reset {email, code, new_password}: 바꾸고, 모든 기기의 로그인을 끊는다.

비밀번호 바꾸기 (로그인한 상태): PUT /users/me/password {current_password, new_password}
   지금 비밀번호가 맞아야 한다 (5번 틀리면 로그인과 같이 10분 잠금). 다른 기기의 로그인은 끊고,
   지금 기기는 새 토큰으로 계속 로그인해 둔다.

이메일은 앞뒤 공백을 지우고 소문자로 바꿔 쓴다.
"""

from app.auth import errors as _errors  # noqa: F401  오류 코드 등록
from app.auth.email_codes import EmailCodeRepository, SendLimited
from app.auth.mailer import Mailer, MailError
from app.auth.passwords import hash_password, is_valid_password, verify_password
from app.auth.repository import User
from app.auth.schemas import EmailSignupRequest
from app.auth.service import AuthService, LoginTokens, consents_from
from app.core.errors import AppError
from app.moderation.client import check_text


def normalize_email(email: str) -> str:
    return email.strip().lower()


class EmailAuthService:
    def __init__(self, auth: AuthService, codes: EmailCodeRepository, mailer: Mailer) -> None:
        self.auth = auth
        self.repo = auth.repo
        self.codes = codes
        self.mailer = mailer

    def _send(self, purpose: str, email: str, lang: str) -> None:
        try:
            code = self.codes.issue(purpose, email)
        except SendLimited as exc:
            raise AppError("EMAIL_CODE_TOO_SOON", retry_after=exc.retry_after)
        try:
            self.mailer.send_code(email, purpose, code, lang)
        except MailError:
            self.codes.cancel_last_send(purpose, email)
            raise AppError("MAIL_SEND_FAILED")

    # ------------------------------------------------------------------ 가입
    def send_signup_code(self, email: str, lang: str) -> None:
        email = normalize_email(email)
        self.auth.ensure_email_free(email)
        self._send("signup", email, lang)

    def signup(self, body: EmailSignupRequest) -> tuple[User, LoginTokens]:
        email = normalize_email(body.email)
        if not (body.agree_terms and body.agree_privacy):
            raise AppError("TERMS_REQUIRED")
        if not is_valid_password(body.password):
            raise AppError("WEAK_PASSWORD")
        check_text(self.auth.moderator, body.nickname, "nickname")
        self.auth.ensure_email_free(email)
        if not self.codes.check("signup", email, body.code):
            raise AppError("EMAIL_CODE_INVALID")
        user = self.repo.create(
            provider="email",
            provider_user_id=email,
            email=email,
            nickname=body.nickname.strip(),
            profile_image_url=None,
            language=body.language,
            consents=consents_from(body),
            terms_version=body.terms_version,
            password_hash=hash_password(body.password),
        )
        return user, self.auth.issue_tokens(user)

    # ------------------------------------------------------------------ 로그인
    def login(self, email: str, password: str) -> tuple[User, LoginTokens]:
        email = normalize_email(email)
        locked = self.codes.locked_seconds(email)
        if locked:
            raise AppError("LOGIN_LOCKED", retry_after=locked)
        user = self.repo.get_by_provider("email", email)
        # 회원이 없어도 비밀번호 비교는 한다 (응답 시간으로 가입 여부를 알 수 없게)
        if not verify_password(user.password_hash if user else None, password) or user is None:
            self.codes.record_failure(email)
            raise AppError("INVALID_CREDENTIALS")
        self.codes.clear_failures(email)
        return user, self.auth.issue_tokens(user)

    # ------------------------------------------------------------------ 비밀번호 재설정
    def send_reset_code(self, email: str, lang: str) -> None:
        email = normalize_email(email)
        if self.repo.get_by_provider("email", email) is None:
            return  # 회원이 아니어도 같은 응답 (가입 여부를 알 수 없게)
        self._send("reset", email, lang)

    def reset_password(self, email: str, code: str, new_password: str) -> None:
        email = normalize_email(email)
        if not is_valid_password(new_password):
            raise AppError("WEAK_PASSWORD")
        user = self.repo.get_by_provider("email", email)
        if user is None or not self.codes.check("reset", email, code):
            raise AppError("EMAIL_CODE_INVALID")
        self.repo.update(user.id, password_hash=hash_password(new_password))
        self.repo.revoke_all_refresh_tokens(user.id)
        self.codes.clear_failures(email)

    # ------------------------------------------------------------------ 비밀번호 바꾸기 (로그인한 상태)
    def change_password(self, user: User, current_password: str, new_password: str) -> LoginTokens:
        if user.provider != "email" or not user.password_hash:
            raise AppError("PASSWORD_NOT_SET")
        email = normalize_email(user.email or "")
        locked = self.codes.locked_seconds(email)
        if locked:
            raise AppError("LOGIN_LOCKED", retry_after=locked)
        if not verify_password(user.password_hash, current_password):
            self.codes.record_failure(email)
            raise AppError("CURRENT_PASSWORD_WRONG")
        if not is_valid_password(new_password):
            raise AppError("WEAK_PASSWORD")
        if verify_password(user.password_hash, new_password):
            raise AppError("PASSWORD_SAME")
        self.repo.update(user.id, password_hash=hash_password(new_password))
        self.codes.clear_failures(email)
        self.repo.revoke_all_refresh_tokens(user.id)  # 다른 기기 로그아웃
        return self.auth.issue_tokens(user)  # 지금 기기는 새 토큰으로 계속
