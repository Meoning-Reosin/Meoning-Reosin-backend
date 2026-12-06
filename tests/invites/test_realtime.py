"""일정 대화 실시간 연결 테스트 (API 60, Q-38).

TestClient.websocket_connect로 진짜 WebSocket처럼 연결한다. 메시지는 REST(52번)로 보내고,
연결된 사람에게 {"type": "message"} 알림이 오는지 본다.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.invites.repository import InviteRepository, get_invite_repository
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.main import app
from app.messages.realtime import MessageHub, get_message_hub
from app.messages.repository import MessageRepository, get_message_repository

pytestmark = pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)을 이 파일 동안 켬

ITN = "/api/v1/itineraries"


@pytest.fixture
def env():
    settings = Settings(
        _env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234", frontend_url="http://127.0.0.1:5173/login/done"
    )
    repos = SimpleNamespace(
        users=UserRepository(), itineraries=ItineraryRepository(), members=MemberRepository(),
        invites=InviteRepository(), messages=MessageRepository(), hub=MessageHub(), settings=settings,
    )
    app.dependency_overrides.update({
        get_settings: lambda: settings,
        get_user_repository: lambda: repos.users,
        get_itinerary_repository: lambda: repos.itineraries,
        get_member_repository: lambda: repos.members,
        get_invite_repository: lambda: repos.invites,
        get_message_repository: lambda: repos.messages,
        get_message_hub: lambda: repos.hub,
    })
    yield repos
    app.dependency_overrides.clear()


def client_for(env, sub):
    user = env.users.create(
        provider="google", provider_user_id=sub, email=f"{sub}@example.com", nickname=sub, profile_image_url=None,
        language="ko", consents={"terms": True, "privacy": True}, terms_version="2026-11-27",
    )
    token, _ = create_token(env.settings, "access", str(user.id), timedelta(minutes=5))
    client = TestClient(app)
    client.cookies.set(ACCESS_COOKIE, token)
    return client


@pytest.fixture
def pair(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    walk = alice.post(ITN, json={"title": "정동 산책"}).json()["itinerary_id"]
    token = alice.post(f"{ITN}/{walk}/invites").json()["token"]
    bob.post(f"/api/v1/invites/{token}/join")
    return SimpleNamespace(alice=alice, bob=bob, walk=walk)


def ws_url(walk, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"{ITN}/{walk}/messages/ws" + (f"?{query}" if query else "")


def test_message_is_pushed_to_connected_members(pair, env):
    with pair.alice.websocket_connect(ws_url(pair.walk)) as alice_ws, pair.bob.websocket_connect(ws_url(pair.walk)) as bob_ws:
        assert alice_ws.receive_json() == {"type": "ready"}
        assert bob_ws.receive_json() == {"type": "ready"}
        assert env.hub.count(pair.walk) == 2

        sent = pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "환구단부터 갈까요?"})
        assert sent.status_code == 201
        assert sent.json()["is_mine"] is True

        to_alice = alice_ws.receive_json()
        to_bob = bob_ws.receive_json()
        assert to_alice["type"] == "message"
        assert to_alice["message"]["content"] == "환구단부터 갈까요?"
        assert (to_alice["message"]["is_mine"], to_bob["message"]["is_mine"]) == (False, True)
        assert to_alice["message"]["message_id"] == sent.json()["message_id"]
    assert env.hub.count(pair.walk) == 0  # 화면을 닫으면 목록에서 빠짐


def test_ping_pong(pair):
    with pair.alice.websocket_connect(ws_url(pair.walk)) as ws:
        ws.receive_json()
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


@pytest.mark.parametrize(
    ("who", "walk_offset", "code"),
    [("guest", 0, 4401), ("carol", 0, 4403), ("alice", 999, 4404)],
)
def test_connection_refused(pair, env, who, walk_offset, code):
    client = TestClient(app) if who == "guest" else (client_for(env, "carol") if who == "carol" else pair.alice)
    with client.websocket_connect(ws_url(pair.walk + walk_offset)) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == code


def test_foreign_origin_is_refused(pair):
    with pair.alice.websocket_connect(ws_url(pair.walk), headers={"origin": "https://evil.example"}) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008


def test_frontend_origin_is_allowed(pair):
    with pair.alice.websocket_connect(ws_url(pair.walk), headers={"origin": "http://127.0.0.1:5173"}) as ws:
        assert ws.receive_json() == {"type": "ready"}


def test_member_who_left_is_disconnected_on_next_message(pair, env):
    with pair.bob.websocket_connect(ws_url(pair.walk)) as bob_ws:
        bob_ws.receive_json()
        pair.bob.delete(f"{ITN}/{pair.walk}/members/me")
        pair.alice.post(f"{ITN}/{pair.walk}/messages", json={"content": "누구 있어요?"})
        with pytest.raises(WebSocketDisconnect) as closed:
            bob_ws.receive_json()
        assert closed.value.code == 4403


def test_lang_query_is_accepted(pair, env):
    carol = client_for(env, "carol")
    token = pair.alice.post(f"{ITN}/{pair.walk}/invites").json()["token"]
    carol.post(f"/api/v1/invites/{token}/join")
    with pair.alice.websocket_connect(ws_url(pair.walk, lang="en")) as ws:
        ws.receive_json()
        carol.post(f"{ITN}/{pair.walk}/messages", json={"content": "bye"})
        assert ws.receive_json()["message"]["sender"]["nickname"] == "carol"
