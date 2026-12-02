"""카카오·네이버 리프레시 토큰 암호화 (DB에 저장할 때).

이 토큰이 새면 남이 그 사람의 카카오·네이버 연결을 끊을 수 있어서, DB에는 암호문만 둔다.

키(OAUTH_TOKEN_KEY)는 Fernet 키(44자)를 그대로 쓴다. 사람이 정한 문자열을 해시로 바꾸지 않는다
(짧은 문자열이면 DB가 새었을 때 키를 맞혀 볼 수 있어서). 키 만들기:
  python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

키가 없거나 형식이 틀리면 저장하지 않는다(None). 탈퇴 때 연결 끊기만 건너뛰고 나머지는 그대로 동작한다.
"""

import logging

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)


def _load_fernet(key: str) -> Fernet | None:
    if not key:
        return None
    try:
        return Fernet(key.strip())
    except ValueError:
        # 키 값은 로그에 남기지 않는다
        logger.warning("OAUTH_TOKEN_KEY 형식이 맞지 않아 카카오·네이버 리프레시 토큰을 저장하지 않습니다 (Fernet 키 44자 필요)")
        return None


class TokenCipher:
    def __init__(self, key: str) -> None:
        self._fernet = _load_fernet(key)

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, value: str | None) -> str | None:
        if value is None:
            return None
        if self._fernet is None:
            logger.warning("OAUTH_TOKEN_KEY가 없거나 틀려서 카카오·네이버 리프레시 토큰을 저장하지 않습니다")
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
