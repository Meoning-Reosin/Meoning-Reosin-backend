"""이메일 인증 코드 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

시계를 직접 움직여서 60초 제한, 1시간 5번 제한, 10분 만료를 확인한다.
DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.auth.email_codes import (
    MAX_ATTEMPTS,
    MAX_SENDS_PER_HOUR,
    RESEND_SECONDS,
    EmailCodeRepository,
    PostgresEmailCodeRepository,
    SendLimited,
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def tick(self, **delta) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(params=["memory", "db"])
def codes(request, clock):
    if request.param == "memory":
        return EmailCodeRepository(now=clock)
    return PostgresEmailCodeRepository(request.getfixturevalue("clean_db"), now=clock)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_issue_and_check(codes):
    code = codes.issue("signup", "a@example.com")
    assert len(code) == 6 and code.isdigit()
    assert not codes.check("signup", "a@example.com", wrong(code))
    assert codes.check("signup", "a@example.com", f" {code} ")  # 앞뒤 띄어쓰기 무시
    assert not codes.check("signup", "a@example.com", code)  # 한 번 쓰면 끝


def test_purposes_and_emails_are_separate(codes, clock):
    signup = codes.issue("signup", "a@example.com")
    reset = codes.issue("reset", "a@example.com")  # 용도가 다르면 60초 제한도 따로
    other = codes.issue("signup", "b@example.com")
    assert codes.check("signup", "b@example.com", other)
    assert codes.check("reset", "a@example.com", reset)
    assert codes.check("signup", "a@example.com", signup)


def test_unknown_email(codes):
    assert not codes.check("signup", "nobody@example.com", "123456")


def test_new_code_replaces_old(codes, clock):
    first = codes.issue("signup", "a@example.com")
    clock.tick(seconds=RESEND_SECONDS)
    second = codes.issue("signup", "a@example.com")
    if first != second:
        assert not codes.check("signup", "a@example.com", first)
    assert codes.check("signup", "a@example.com", second)


def test_code_expires_after_10_minutes(codes, clock):
    code = codes.issue("signup", "a@example.com")
    clock.tick(minutes=10)
    assert not codes.check("signup", "a@example.com", code)


def test_too_many_wrong_attempts_burns_code(codes):
    code = codes.issue("signup", "a@example.com")
    for _ in range(MAX_ATTEMPTS):
        assert not codes.check("signup", "a@example.com", wrong(code))
    assert not codes.check("signup", "a@example.com", code)  # 맞는 코드여도 이미 버려짐


def test_resend_waits_60_seconds(codes, clock):
    codes.issue("signup", "a@example.com")
    clock.tick(seconds=20)
    with pytest.raises(SendLimited) as e:
        codes.issue("signup", "a@example.com")
    assert e.value.retry_after == RESEND_SECONDS - 20
    clock.tick(seconds=RESEND_SECONDS - 20)
    codes.issue("signup", "a@example.com")


def test_five_sends_per_hour(codes, clock):
    for _ in range(MAX_SENDS_PER_HOUR):
        codes.issue("signup", "a@example.com")
        clock.tick(seconds=RESEND_SECONDS)
    with pytest.raises(SendLimited) as e:
        codes.issue("signup", "a@example.com")
    # 첫 발송(5분 전)부터 1시간이 지나야 다시 보낼 수 있다
    assert 55 * 60 <= e.value.retry_after <= 55 * 60 + 1
    clock.tick(minutes=56)
    assert codes.check("signup", "a@example.com", codes.issue("signup", "a@example.com"))


def test_cancel_last_send(codes):
    code = codes.issue("signup", "a@example.com")
    codes.cancel_last_send("signup", "a@example.com")  # 메일 보내기 실패
    assert not codes.check("signup", "a@example.com", code)  # 코드는 버려지고
    retry = codes.issue("signup", "a@example.com")  # 60초를 기다리지 않고 바로 다시 보낼 수 있다
    assert codes.check("signup", "a@example.com", retry)


def test_cancel_does_not_count_toward_hourly_limit(codes, clock):
    for _ in range(MAX_SENDS_PER_HOUR * 2):
        codes.issue("signup", "a@example.com")
        codes.cancel_last_send("signup", "a@example.com")
    codes.issue("signup", "a@example.com")  # 실패한 발송은 세지 않음


def test_login_lock(codes, clock):
    for _ in range(4):
        codes.record_failure("a@example.com")
    assert codes.locked_seconds("a@example.com") == 0
    codes.record_failure("a@example.com")
    assert codes.locked_seconds("a@example.com") > 0
    clock.tick(minutes=10)
    assert codes.locked_seconds("a@example.com") == 0
    for _ in range(5):
        codes.record_failure("a@example.com")
    codes.clear_failures("a@example.com")
    assert codes.locked_seconds("a@example.com") == 0


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_code_shared_between_servers(clean_db, clock):
    """서버 두 대: 한쪽에서 받은 코드를 다른 쪽에서 확인할 수 있다 (메모리 버전은 안 됨)."""
    server_a = PostgresEmailCodeRepository(clean_db, now=clock)
    server_b = PostgresEmailCodeRepository(clean_db, now=clock)
    code = server_a.issue("signup", "a@example.com")
    with pytest.raises(SendLimited):
        server_b.issue("signup", "a@example.com")  # 60초 제한도 같이 적용
    assert server_b.check("signup", "a@example.com", code)


def test_db_stores_only_hash(clean_db, clock):
    codes = PostgresEmailCodeRepository(clean_db, now=clock)
    code = codes.issue("signup", "a@example.com")
    with clean_db.connect() as conn:
        stored = conn.execute(text("SELECT code_hash FROM email_codes WHERE email = 'a@example.com'")).scalar()
    assert stored and code not in stored
