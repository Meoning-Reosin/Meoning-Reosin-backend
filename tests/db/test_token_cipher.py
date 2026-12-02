"""리프레시 토큰 암호화 키 처리 (DB 없이 돈다)."""

import logging

from cryptography.fernet import Fernet

from app.core.token_cipher import TokenCipher


def test_round_trip_with_fernet_key():
    cipher = TokenCipher(Fernet.generate_key().decode())
    assert cipher.enabled
    secret = cipher.encrypt("kakao-refresh")
    assert secret and "kakao-refresh" not in secret
    assert cipher.decrypt(secret) == "kakao-refresh"
    assert cipher.encrypt(None) is None and cipher.decrypt(None) is None


def test_key_with_surrounding_spaces_still_works():
    key = Fernet.generate_key().decode()
    assert TokenCipher(f"  {key}\n").decrypt(TokenCipher(key).encrypt("t")) == "t"


def test_empty_key_stores_nothing():
    cipher = TokenCipher("")
    assert not cipher.enabled
    assert cipher.encrypt("t") is None


def test_wrong_format_key_stores_nothing_and_does_not_log_key(caplog):
    with caplog.at_level(logging.WARNING):
        cipher = TokenCipher("my-short-password")  # 사람이 정한 문자열은 받지 않는다 (해시로 늘리지 않음)
    assert not cipher.enabled
    assert cipher.encrypt("t") is None
    assert "형식" in caplog.text
    assert "my-short-password" not in caplog.text


def test_other_key_cannot_decrypt():
    secret = TokenCipher(Fernet.generate_key().decode()).encrypt("t")
    assert TokenCipher(Fernet.generate_key().decode()).decrypt(secret) is None
