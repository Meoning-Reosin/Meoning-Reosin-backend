"""카카오·네이버 로그인 테스트.

API 흐름은 가짜 클라이언트(FakeSocial)로, 카카오·네이버 응답 해석은 httpx.MockTransport로 시험한다.
진짜 카카오·네이버에는 접속하지 않는다.
"""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import social as social_module
from app.auth.repository import UserRepository, get_user_repository
from app.auth.social import (
    KakaoOAuthClient,
    NaverOAuthClient,
    SocialAuthError,
    SocialClients,
    SocialProfile,
    SocialTokens,
    get_social_clients,
)
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, SIGNUP_COOKIE, STATE_COOKIE
from app.main import app

SIGNUP_BODY = {"agree_terms": True, "agree_privacy": True}


class FakeSocial:
    def __init__(self, real, profile: SocialProfile):
        self.real = real
        self.provider = real.provider
        self.profile = profile
        self.error: Exception | None = None
        self.unlinked: list[str] = []
        self.unlink_error: Exception | None = None

    def build_authorization_url(self, state):
        return self.real.build_authorization_url(state)

    async def exchange_code(self, code, state):
        if self.error:
            raise self.error
        return SocialTokens("access", "refresh-1")

    async def fetch_profile(self, tokens):
        return self.profile

    async def unlink(self, refresh_token):
        if self.unlink_error:
            raise self.unlink_error
        self.unlinked.append(refresh_token)


def make_settings(**overrides) -> Settings:
    values = dict(
        kakao_client_id="kakao-id",
        kakao_client_secret="kakao-secret",
        naver_client_id="naver-id",
        naver_client_secret="naver-secret",
        jwt_secret="test-jwt-secret-that-is-long-enough-1234",
        frontend_url="",
        frontend_signup_url="",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def env():
    settings = make_settings()
    store = UserRepository()
    kakao = FakeSocial(
        KakaoOAuthClient(settings),
        SocialProfile("kakao", "111", None, "카카오친구", "https://k/p.jpg", "refresh-1"),
    )
    naver = FakeSocial(
        NaverOAuthClient(settings),
        SocialProfile("naver", "abc", "walker@naver.com", "네이버친구", None, "refresh-1"),
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_repository] = lambda: store
    app.dependency_overrides[get_social_clients] = lambda: SocialClients({"kakao": kakao, "naver": naver})
    client = TestClient(app, follow_redirects=False)
    yield SimpleNamespace(client=client, settings=settings, store=store, kakao=kakao, naver=naver)
    app.dependency_overrides.clear()


def start(client, provider):
    response = client.get(f"/api/v1/auth/oauth/{provider}/start")
    assert response.status_code == 302
    return response, parse_qs(urlparse(response.headers["location"]).query)["state"][0]


def callback(client, provider, state, **params):
    return client.get(f"/api/v1/auth/oauth/{provider}/callback", params={"code": "c", "state": state, **params})


def join(client, provider):
    _, state = start(client, provider)
    assert callback(client, provider, state).json()["status"] == "signup_required"
    response = client.post("/api/v1/auth/oauth/signup", json=SIGNUP_BODY)
    assert response.status_code == 201
    return response.json()


# ---------------------------------------------------------------- 시작


@pytest.mark.parametrize(
    ("provider", "host", "client_id"), [("kakao", "kauth.kakao.com", "kakao-id"), ("naver", "nid.naver.com", "naver-id")]
)
def test_start_redirects_with_state_cookie(env, provider, host, client_id):
    response, _ = start(env.client, provider)
    url = urlparse(response.headers["location"])
    query = parse_qs(url.query)
    assert url.netloc == host
    assert query["client_id"] == [client_id]
    assert query["redirect_uri"][0].endswith(f"/api/v1/auth/oauth/{provider}/callback")
    assert STATE_COOKIE in env.client.cookies


def test_start_without_keys_returns_503(env):
    env.settings.naver_client_secret = ""
    response = env.client.get("/api/v1/auth/oauth/naver/start")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "OAUTH_NOT_CONFIGURED"


def test_unknown_provider_is_rejected(env):
    assert env.client.get("/api/v1/auth/oauth/facebook/start").status_code == 422


# ---------------------------------------------------------------- 콜백 · 가입


def test_kakao_signup_without_email(env):
    user = join(env.client, "kakao")
    assert (user["provider"], user["email"], user["nickname"]) == ("kakao", None, "카카오친구")
    assert user["profile_image_url"] == "https://k/p.jpg"
    assert ACCESS_COOKIE in env.client.cookies
    stored = env.store.get(user["id"])
    assert (stored.provider_user_id, stored.oauth_refresh_token) == ("111", "refresh-1")


def test_naver_signup_then_login(env):
    first = join(env.client, "naver")
    assert (first["provider"], first["email"]) == ("naver", "walker@naver.com")
    env.client.cookies.clear()
    env.naver.profile.refresh_token = "refresh-2"
    _, state = start(env.client, "naver")
    body = callback(env.client, "naver", state).json()
    assert body["status"] == "logged_in"
    assert body["user"]["id"] == first["id"]
    assert env.store.get(first["id"]).oauth_refresh_token == "refresh-2"  # 새 토큰으로 바꿔 둔다


def test_callback_rejects_state_from_other_provider(env):
    _, state = start(env.client, "kakao")
    response = callback(env.client, "naver", state)
    assert response.json()["detail"]["code"] == "INVALID_STATE"


def test_google_callback_rejects_kakao_state(env):
    _, state = start(env.client, "kakao")
    response = env.client.get("/api/v1/auth/oauth/google/callback", params={"code": "c", "state": state})
    assert response.json()["detail"]["code"] == "INVALID_STATE"


def test_callback_cancelled(env):
    _, state = start(env.client, "kakao")
    response = env.client.get("/api/v1/auth/oauth/kakao/callback", params={"error": "access_denied", "state": state})
    assert response.json()["detail"]["code"] == "OAUTH_LOGIN_CANCELLED"


def test_callback_failure_returns_502(env):
    env.kakao.error = SocialAuthError("500")
    _, state = start(env.client, "kakao")
    assert callback(env.client, "kakao", state).json()["detail"]["code"] == "OAUTH_AUTH_FAILED"


def test_same_email_with_other_provider_is_blocked(env):
    env.store.create(
        provider="google",
        provider_user_id="g-1",
        email="Walker@Naver.com",
        nickname="구글",
        profile_image_url=None,
        language="ko",
        consents={},
        terms_version="v",
    )
    _, state = start(env.client, "naver")
    detail = callback(env.client, "naver", state).json()["detail"]
    assert (detail["code"], detail["provider"]) == ("EMAIL_ALREADY_USED", "google")
    assert SIGNUP_COOKIE not in env.client.cookies


def test_callback_error_redirects_to_frontend_with_provider(env):
    env.settings.frontend_url = "http://127.0.0.1:5173/login/done"
    env.store.create(
        provider="email",
        provider_user_id="walker@naver.com",
        email="walker@naver.com",
        nickname="메일",
        profile_image_url=None,
        language="ko",
        consents={},
        terms_version="v",
    )
    _, state = start(env.client, "naver")
    response = callback(env.client, "naver", state)
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query == {"login_error": ["email_already_used"], "provider": ["email"]}


# ---------------------------------------------------------------- 탈퇴 · 연결 끊기


def test_delete_unlinks_kakao(env):
    join(env.client, "kakao")
    assert env.client.delete("/api/v1/users/me").status_code == 204
    assert env.kakao.unlinked == ["refresh-1"]


def test_delete_continues_when_unlink_fails(env):
    user = join(env.client, "naver")
    env.naver.unlink_error = SocialAuthError("401 invalid_token")
    assert env.client.delete("/api/v1/users/me").status_code == 204
    assert env.store.get(user["id"]) is None


# ---------------------------------------------------------------- 카카오·네이버 응답 해석


def use_transport(monkeypatch, handler):
    calls = []

    def record(request):
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(social_module, "_transport", httpx.MockTransport(record))
    return calls


@pytest.mark.anyio
async def test_kakao_client_parses_profile(monkeypatch):
    def handler(request):
        if request.url.path == "/oauth/token":
            form = parse_qs(request.content.decode())
            assert form["client_secret"] == ["kakao-secret"]
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r"})
        assert request.headers["Authorization"] == "Bearer a"
        return httpx.Response(
            200,
            json={
                "id": 12345,
                "kakao_account": {
                    "profile": {"nickname": "해치", "profile_image_url": "https://k/1.jpg", "is_default_image": False},
                    "email": "hatch@kakao.com",
                    "is_email_valid": True,
                    "is_email_verified": False,  # 인증 안 된 이메일은 받지 않는다
                },
            },
        )

    use_transport(monkeypatch, handler)
    kakao = KakaoOAuthClient(make_settings())
    profile = await kakao.fetch_profile(await kakao.exchange_code("code", "state"))
    assert (profile.id, profile.name, profile.email, profile.picture, profile.refresh_token) == (
        "12345",
        "해치",
        None,
        "https://k/1.jpg",
        "r",
    )


@pytest.mark.anyio
async def test_naver_client_parses_profile_and_unlinks(monkeypatch):
    def handler(request):
        if request.url.host == "nid.naver.com":
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["delete"]:
                assert form["access_token"] == ["new-a"]
                return httpx.Response(200, json={"access_token": "new-a", "result": "success"})
            if form["grant_type"] == ["refresh_token"]:
                return httpx.Response(200, json={"access_token": "new-a"})
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r"})
        return httpx.Response(
            200, json={"resultcode": "00", "message": "success", "response": {"id": "nv-1", "nickname": "걷는이", "email": "w@naver.com"}}
        )

    calls = use_transport(monkeypatch, handler)
    naver = NaverOAuthClient(make_settings())
    profile = await naver.fetch_profile(await naver.exchange_code("code", "state"))
    assert (profile.id, profile.name, profile.email) == ("nv-1", "걷는이", "w@naver.com")
    await naver.unlink("r")
    assert [parse_qs(c.content.decode()).get("grant_type") for c in calls[-2:]] == [["refresh_token"], ["delete"]]


@pytest.mark.anyio
async def test_social_error_response_raises(monkeypatch):
    use_transport(monkeypatch, lambda request: httpx.Response(200, json={"error": "invalid_request"}))
    with pytest.raises(SocialAuthError):
        await NaverOAuthClient(make_settings()).exchange_code("code", "state")


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_start_without_keys_redirects_to_frontend_when_configured(env):
    env.settings.frontend_url = "http://127.0.0.1:5173/login/done"
    env.settings.kakao_client_id = ""
    response = env.client.get("/api/v1/auth/oauth/kakao/start")
    assert response.status_code == 302
    assert parse_qs(urlparse(response.headers["location"]).query) == {"login_error": ["oauth_not_configured"]}
