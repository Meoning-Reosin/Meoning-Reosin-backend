"""인증 코드 메일 보내기.

MAIL_MODE
- console (기본): 메일을 보내지 않고 서버 로그에 코드를 찍는다. 로컬 개발·테스트용.
  팀원에게 Gmail 앱 비밀번호를 나눠 주지 않아도 가입·비밀번호 재설정을 시험할 수 있다.
- smtp: SMTP로 실제로 보낸다. Gmail은 smtp.gmail.com:465(SSL), SMTP_USERNAME=Gmail 주소,
  SMTP_PASSWORD=앱 비밀번호(2단계 인증을 켠 뒤 Google 계정 > 보안 > 앱 비밀번호). 하루 약 500통까지.
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Annotated, Protocol

from fastapi import Depends

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_TEXT = {
    "signup": {
        "ko": ("[워크크] 이메일 인증 코드", "워크크 가입 인증 코드는 {code} 입니다.\n10분 안에 입력해 주세요."),
        "en": ("[Walk Creator Crew] Verification code", "Your sign-up code is {code}.\nEnter it within 10 minutes."),
    },
    "reset": {
        "ko": ("[워크크] 비밀번호 재설정 코드", "비밀번호 재설정 코드는 {code} 입니다.\n10분 안에 입력해 주세요."),
        "en": ("[Walk Creator Crew] Password reset code", "Your password reset code is {code}.\nEnter it within 10 minutes."),
    },
}
_FOOTER = {
    "ko": "\n\n직접 요청하지 않았다면 이 메일은 무시해 주세요.",
    "en": "\n\nIf you didn't request this, you can ignore this email.",
}


class MailError(Exception):
    """메일을 보내지 못함 (SMTP 접속·로그인 실패 등)."""


class Mailer(Protocol):
    def send_code(self, to: str, purpose: str, code: str, lang: str) -> None: ...


def compose(purpose: str, code: str, lang: str) -> tuple[str, str]:
    lang = lang if lang in ("ko", "en") else "ko"
    subject, body = _TEXT[purpose][lang]
    return subject, body.format(code=code) + _FOOTER[lang]


class ConsoleMailer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []  # (받는 사람, 용도, 코드). 테스트에서 확인용

    def send_code(self, to: str, purpose: str, code: str, lang: str) -> None:
        self.sent.append((to, purpose, code))
        logger.warning("[MAIL_MODE=console] %s 인증 코드 → %s : %s", purpose, to, code)


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send_code(self, to: str, purpose: str, code: str, lang: str) -> None:
        s = self.settings
        subject, body = compose(purpose, code, lang)
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = formataddr((s.mail_from_name, s.mail_from or s.smtp_username))
        message["To"] = to
        message.set_content(body)
        try:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=15) as smtp:
                smtp.login(s.smtp_username, s.smtp_password)
                smtp.send_message(message)
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning("메일 보내기 실패: %s", type(exc).__name__)
            raise MailError(type(exc).__name__) from exc


_console = ConsoleMailer()


def get_mailer(settings: Annotated[Settings, Depends(get_settings)]) -> Mailer:
    if settings.mail_mode == "smtp" and settings.smtp_username and settings.smtp_password:
        return SmtpMailer(settings)
    return _console
