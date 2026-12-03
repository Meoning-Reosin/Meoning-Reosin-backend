"""이메일 가입·로그인·비밀번호 재설정 테스트. 메일은 보내지 않고 ConsoleMailer에 쌓인 코드를 꺼내 쓴다."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.email_codes import EmailCodeRepository, get_email_code_repository
from app.auth.mailer import ConsoleMailer, MailError, compose, get_mailer
from app.auth.passwords import hash_password, is_valid_password, verify_password
from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE
from app.main import app

EMAIL = "walker@example.com"
PASSWORD = "walk2026seoul"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


@pytest.fixture
def env():
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234")
    store = UserRepository()
    clock = Clock()
    codes = EmailCodeRepository(now=clock)
    mailer = ConsoleMailer()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_repository] = lambda: store
    app.dependency_overrides[get_email_code_repository] = lambda: codes
    app.dependency_overrides[get_mailer] = lambda: mailer
    yield SimpleNamespace(client=TestClient(app), store=store, clock=clock, mailer=mailer, codes=codes)
    app.dependency_overrides.clear()


def last_code(env, purpose="signup"):
    return [code for _, p, code in env.mailer.sent if p == purpose][-1]


def signup(env, email=EMAIL, password=PASSWORD, **extra):
    assert env.client.post("/api/v1/auth/email/signup/code", json={"email": email}).status_code == 204
    body = {
        "email": email,
        "code": last_code(env),
        "password": password,
        "nickname": "산책러",
        "agree_terms": True,
        "agree_privacy": True,
        **extra,
    }
    return env.client.post("/api/v1/auth/email/signup", json=body)


# ---------------------------------------------------------------- 비밀번호


@pytest.mark.parametrize(
    ("password", "ok"),
    [("abcd1234", True), ("abcdefgh", False), ("12345678", False), ("ab12", False), ("a1" * 33, False)],
)
def test_password_rule(password, ok):
    assert is_valid_password(password) is ok


def test_password_hash_roundtrip():
    stored = hash_password(PASSWORD)
    assert PASSWORD not in stored
    assert verify_password(stored, PASSWORD)
    assert not verify_password(stored, "wrong1234")
    assert not verify_password(None, PASSWORD)


# ---------------------------------------------------------------- 가입


def test_signup_and_login(env):
    response = signup(env, email="  Walker@Example.COM ")
    assert response.status_code == 201
    user = response.json()
    assert (user["provider"], user["email"], user["nickname"]) == ("email", EMAIL, "산책러")
    assert ACCESS_COOKIE in env.client.cookies
    assert env.store.get(user["id"]).password_hash != PASSWORD

    env.client.cookies.clear()
    login = env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": PASSWORD})
    assert login.status_code == 200
    assert login.json()["id"] == user["id"]
    assert env.client.get("/api/v1/users/me").status_code == 200


def test_signup_rejects_wrong_code(env):
    env.client.post("/api/v1/auth/email/signup/code", json={"email": EMAIL})
    body = {"email": EMAIL, "code": "000000", "password": PASSWORD, "nickname": "산책러", "agree_terms": True, "agree_privacy": True}
    if last_code(env) == "000000":
        body["code"] = "111111"
    response = env.client.post("/api/v1/auth/email/signup", json=body)
    assert response.json()["detail"]["code"] == "EMAIL_CODE_INVALID"


def test_signup_rejects_weak_password_and_missing_terms(env):
    assert signup(env, password="password").json()["detail"]["code"] == "WEAK_PASSWORD"
    env.clock.advance(seconds=61)
    assert signup(env, agree_terms=False).json()["detail"]["code"] == "TERMS_REQUIRED"


def test_code_expires_after_10_minutes(env):
    env.client.post("/api/v1/auth/email/signup/code", json={"email": EMAIL})
    code = last_code(env)
    env.clock.advance(minutes=11)
    body = {"email": EMAIL, "code": code, "password": PASSWORD, "nickname": "산책러", "agree_terms": True, "agree_privacy": True}
    assert env.client.post("/api/v1/auth/email/signup", json=body).json()["detail"]["code"] == "EMAIL_CODE_INVALID"


def test_code_is_dropped_after_five_wrong_tries(env):
    code = env.codes.issue("signup", EMAIL)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert not env.codes.check("signup", EMAIL, wrong)
    assert not env.codes.check("signup", EMAIL, code)  # 맞는 코드도 이제는 안 됨


def test_resend_limits(env):
    url = "/api/v1/auth/email/signup/code"
    assert env.client.post(url, json={"email": EMAIL}).status_code == 204
    too_soon = env.client.post(url, json={"email": EMAIL})
    assert too_soon.status_code == 429
    assert too_soon.json()["detail"]["retry_after"] == 60
    for _ in range(4):
        env.clock.advance(seconds=61)
        assert env.client.post(url, json={"email": EMAIL}).status_code == 204
    env.clock.advance(seconds=61)
    assert env.client.post(url, json={"email": EMAIL}).status_code == 429  # 1시간에 5번까지


def test_signup_code_for_used_email_tells_provider(env):
    env.store.create(
        provider="google",
        provider_user_id="g-1",
        email=EMAIL,
        nickname="구글",
        profile_image_url=None,
        language="ko",
        consents={},
        terms_version="v",
    )
    detail = env.client.post("/api/v1/auth/email/signup/code", json={"email": EMAIL}).json()["detail"]
    assert (detail["code"], detail["provider"]) == ("EMAIL_ALREADY_USED", "google")
    assert env.mailer.sent == []


def test_mail_failure_allows_retry(env):
    class Broken(ConsoleMailer):
        def send_code(self, *args):
            raise MailError("SMTPAuthenticationError")

    app.dependency_overrides[get_mailer] = lambda: Broken()
    response = env.client.post("/api/v1/auth/email/signup/code", json={"email": EMAIL})
    assert response.json()["detail"]["code"] == "MAIL_SEND_FAILED"
    app.dependency_overrides[get_mailer] = lambda: env.mailer
    assert env.client.post("/api/v1/auth/email/signup/code", json={"email": EMAIL}).status_code == 204  # 바로 다시 가능


def test_invalid_email_is_422(env):
    assert env.client.post("/api/v1/auth/email/signup/code", json={"email": "not-an-email"}).status_code == 422


# ---------------------------------------------------------------- 로그인


def test_login_wrong_password_and_unknown_email_look_the_same(env):
    signup(env)
    env.client.cookies.clear()
    wrong = env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": "wrong1234"})
    unknown = env.client.post("/api/v1/auth/email/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_login_locks_after_five_failures(env):
    signup(env)
    env.client.cookies.clear()
    for _ in range(5):
        env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": "wrong1234"})
    locked = env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": PASSWORD})
    assert locked.status_code == 429
    assert locked.json()["detail"]["code"] == "LOGIN_LOCKED"
    env.clock.advance(minutes=11)
    assert env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200


# ---------------------------------------------------------------- 비밀번호 재설정


def test_password_reset(env):
    user = signup(env).json()
    env.client.cookies.clear()
    assert env.client.post("/api/v1/auth/email/password-reset/code", json={"email": EMAIL}).status_code == 204
    code = last_code(env, "reset")
    new = "newWalk2027"
    response = env.client.post(
        "/api/v1/auth/email/password-reset", json={"email": EMAIL, "code": code, "new_password": new}
    )
    assert response.status_code == 204
    assert env.store._refresh_tokens == {} or all(uid != user["id"] for uid, _ in env.store._refresh_tokens.values())
    assert env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 401
    assert env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": new}).status_code == 200


def test_password_reset_code_for_unknown_email_is_silent(env):
    response = env.client.post("/api/v1/auth/email/password-reset/code", json={"email": "nobody@example.com"})
    assert response.status_code == 204
    assert env.mailer.sent == []


def test_password_reset_wrong_code(env):
    signup(env)
    env.client.post("/api/v1/auth/email/password-reset/code", json={"email": EMAIL})
    code = last_code(env, "reset")
    wrong = "000000" if code != "000000" else "111111"
    response = env.client.post(
        "/api/v1/auth/email/password-reset", json={"email": EMAIL, "code": wrong, "new_password": "newWalk2027"}
    )
    assert response.json()["detail"]["code"] == "EMAIL_CODE_INVALID"


# ---------------------------------------------------------------- 메일 문구


def test_mail_text_has_code_in_both_languages():
    assert "123456" in compose("signup", "123456", "ko")[1]
    subject, body = compose("reset", "654321", "en")
    assert "Password reset" in subject and "654321" in body


# ---------------------------------------------------------------- 비밀번호 바꾸기 (로그인한 상태)

URL_CHANGE = "/api/v1/users/me/password"


def test_change_password_keeps_this_device_and_logs_out_others(env):
    signup(env)
    other = TestClient(app)  # 다른 기기
    assert other.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200
    other_refresh = other.cookies.get("wcc_refresh")

    response = env.client.put(URL_CHANGE, json={"current_password": PASSWORD, "new_password": "newWalk2027"})
    assert response.status_code == 204
    assert env.client.get("/api/v1/users/me").status_code == 200  # 지금 기기는 계속 로그인
    assert env.client.post("/api/v1/auth/refresh").status_code == 200  # 새 리프레시 토큰도 동작

    other.cookies.clear()
    other.cookies.set("wcc_refresh", other_refresh, path="/api/v1/auth")
    assert other.post("/api/v1/auth/refresh").status_code == 401  # 다른 기기는 로그아웃

    env.client.cookies.clear()
    assert env.client.post("/api/v1/auth/email/login", json={"email": EMAIL, "password": "newWalk2027"}).status_code == 200


@pytest.mark.parametrize(
    ("current", "new", "code"),
    [
        ("wrong1234", "newWalk2027", "CURRENT_PASSWORD_WRONG"),
        (PASSWORD, "short1", "WEAK_PASSWORD"),
        (PASSWORD, PASSWORD, "PASSWORD_SAME"),
    ],
)
def test_change_password_rules(env, current, new, code):
    signup(env)
    response = env.client.put(URL_CHANGE, json={"current_password": current, "new_password": new})
    assert response.json()["detail"]["code"] == code
    assert response.status_code != 401  # 401이면 프론트가 로그인 만료로 착각한다


def test_change_password_locks_after_five_wrong_tries(env):
    signup(env)
    for _ in range(5):
        env.client.put(URL_CHANGE, json={"current_password": "wrong1234", "new_password": "newWalk2027"})
    locked = env.client.put(URL_CHANGE, json={"current_password": PASSWORD, "new_password": "newWalk2027"})
    assert locked.json()["detail"]["code"] == "LOGIN_LOCKED"


def test_change_password_not_for_social_accounts(env):
    user = env.store.create(
        provider="kakao",
        provider_user_id="k-1",
        email=None,
        nickname="카카오",
        profile_image_url=None,
        language="ko",
        consents={},
        terms_version="v",
    )
    from app.core.deps import get_current_user

    app.dependency_overrides[get_current_user] = lambda: user
    response = env.client.put(URL_CHANGE, json={"current_password": "x", "new_password": "newWalk2027"})
    assert response.json()["detail"]["code"] == "PASSWORD_NOT_SET"


def test_change_password_requires_login(env):
    assert env.client.put(URL_CHANGE, json={"current_password": "a", "new_password": "b"}).status_code == 401


def test_signup_rejects_inappropriate_nickname(env):
    response = signup(env, nickname="미친놈")

    assert response.status_code == 400
    assert response.json()["detail"] == {**response.json()["detail"], "code": "INAPPROPRIATE_TEXT", "field": "nickname"}
