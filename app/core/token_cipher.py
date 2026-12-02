"""카카오·네이버 리프레시 토큰 암호화 (DB에 저장할 때).

이 토큰이 새면 남이 그 사람의 카카오·네이버 연결을 끊을 수 있어서, DB에는 암호문만 둔다.
키(OAUTH_TOKEN_KEY)는 아무 긴 문자열이면 된다. SHA-256으로 Fernet 키(32바이트)를 만든다.
키가 없으면 저장하지 않는다(None). 탈퇴 때 연결 끊기만 건너뛰고 나머지는 그대로 동작한다.
"""

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)


class TokenCipher:
    def __init__(self, key: str) -> None:
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest())) if key else None

    def encrypt(self, value: str | None) -> str | None:
        if value is None:
            return None
        if self._fernet is None:
            logger.warning("OAUTH_TOKEN_KEY가 없어 카카오·네이버 리프레시 토큰을 저장하지 않습니다")
            return None
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str | None) -> str | None:
        if value is None or self._fernet is None:
            return None
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken:
            logger.warning("리프레시 토큰을 풀지 못했습니다 (OAUTH_TOKEN_KEY가 바뀌었을 수 있음)")
            return None
