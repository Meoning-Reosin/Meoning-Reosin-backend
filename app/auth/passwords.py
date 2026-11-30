"""비밀번호 규칙과 저장 (argon2id).

- 규칙: 8~64자, 영문과 숫자를 모두 넣는다.
- 저장: 비밀번호 원문은 어디에도 남기지 않고 argon2id로 바꾼 값(password_hash)만 저장한다.
  같은 비밀번호도 매번 다른 값이 나온다(소금값이 들어감). 확인할 때는 verify로 비교한다.
"""

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 8
MAX_LENGTH = 64

_hasher = PasswordHasher()
# 회원이 없을 때도 비교하는 시간이 비슷하도록 쓰는 가짜 값 (응답 시간으로 가입 여부를 알 수 없게)
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-1")


def is_valid_password(password: str) -> bool:
    return (
        MIN_LENGTH <= len(password) <= MAX_LENGTH
        and re.search(r"[A-Za-z]", password) is not None
        and re.search(r"[0-9]", password) is not None
    )


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
