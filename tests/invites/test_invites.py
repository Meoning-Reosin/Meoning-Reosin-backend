"""초대·함께하는 사람·일정 대화 테스트 (명세서 46~52번, 권한 Q-36, 인원·만료 Q-37, 탈퇴 Q-33).

테스트마다 저장소를 새로 만들어 끼운다. 관광지는 진짜 데이터 파일을 쓴다.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.repository import UserRepository, get_user_repository
from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.invites.repository import InviteRepository, get_invite_repository
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.main import app
from app.messages.repository import MessageRepository, get_message_repository
from app.public_courses.repository import CourseBookmarkRepository, get_course_bookmark_repository

ITN = "/api/v1/itineraries"


@pytest.fixture
def env():
    settings = Settings(
        _env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234", frontend_url="http://127.0.0.1:5173/login/done"
    )
    repos = SimpleNamespace(
        users=UserRepository(),
        itineraries=ItineraryRepository(),
        members=MemberRepository(),
        invites=InviteRepository(),
        messages=MessageRepository(),
        bookmarks=BookmarkRepository(),
        course_bookmarks=CourseBookmarkRepository(),
    )
    app.dependency_overrides.update(
        {
            get_settings: lambda: settings,
            get_user_repository: lambda: repos.users,
            get_itinerary_repository: lambda: repos.itineraries,
            get_member_repository: lambda: repos.members,
            get_invite_repository: lambda: repos.invites,
            get_message_repository: lambda: repos.messages,
            get_bookmark_repository: lambda: repos.bookmarks,
            get_course_bookmark_repository: lambda: repos.course_bookmarks,
        }
    )
    repos.settings = settings
    yield repos
    app.dependency_overrides.clear()


def client_for(env, sub: str) -> TestClient:
    user = env.users.create(
        provider="google",
        provider_user_id=sub,
        email=f"{sub}@example.com",
        nickname=sub,
        profile_image_url=None,
        language="ko",
        consents={"terms": True, "privacy": True},
        terms_version="2026-11-27",
    )
    token, _ = create_token(env.settings, "access", str(user.id), timedelta(minutes=5))
    client = TestClient(app)
    client.cookies.set(ACCESS_COOKIE, token)
    client.user_id = user.id
    return client


def new_walk(client, title="정동 산책", place_ids=(1, 10)) -> int:
    itinerary_id = client.post(ITN, json={"title": title}).json()["itinerary_id"]
    for place_id in place_ids:
        client.post(f"{ITN}/items", json={"itinerary_id": itinerary_id, "place_id": place_id})
    return itinerary_id


def invite_token(client, itinerary_id) -> str:
    return client.post(f"{ITN}/{itinerary_id}/invites").json()["token"]


@pytest.fixture
def pair(env):
    """앨리스가 만든 일정에 밥이 초대로 들어온 상태."""
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    walk = new_walk(alice)
    assert bob.post(f"/api/v1/invites/{invite_token(alice, walk)}/join").status_code == 200
    return SimpleNamespace(alice=alice, bob=bob, walk=walk)


# ---------------------------------------------------------------- 46. 초대 링크


def test_create_invite_reuses_valid_link(env):
    alice = client_for(env, "alice")
    walk = new_walk(alice)
    r = alice.post(f"{ITN}/{walk}/invites")
    assert r.status_code == 201
    body = r.json()
    assert body["path"] == f"/invites/{body['token']}"
    assert body["url"] == f"http://127.0.0.1:5173/invites/{body['token']}"  # FRONTEND_URL의 앞부분 + 경로
    expires = datetime.fromisoformat(body["expires_at"])
    assert timedelta(days=6, hours=23) < expires - datetime.now(UTC) <= timedelta(days=7)
    assert alice.post(f"{ITN}/{walk}/invites").json()["token"] == body["token"]


def test_only_owner_creates_invite(pair, env):
    r = pair.bob.post(f"{ITN}/{pair.walk}/invites")
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "OWNER_ONLY")
    carol = client_for(env, "carol")
    assert carol.post(f"{ITN}/{pair.walk}/invites").json()["detail"]["code"] == "FORBIDDEN"
    assert TestClient(app).post(f"{ITN}/{pair.walk}/invites").status_code == 401


# ---------------------------------------------------------------- 47. 미리보기


def test_preview_without_login(env):
    alice = client_for(env, "alice")
    walk = new_walk(alice)
    token = invite_token(alice, walk)
    body = TestClient(app).get(f"/api/v1/invites/{token}").json()
    assert body["title"] == "정동 산책"
    assert body["host_nickname"] == "alice"
    assert (body["member_count"], body["max_members"], body["is_full"]) == (1, 10, False)
    assert [p["place_id"] for p in body["places"]] == [1, 10]
    assert body["my_role"] is None
    assert alice.get(f"/api/v1/invites/{token}").json()["my_role"] == "owner"


def test_preview_unknown_or_expired(env):
    alice = client_for(env, "alice")
    walk = new_walk(alice)
    token = invite_token(alice, walk)
    assert TestClient(app).get("/api/v1/invites/nope").json()["detail"]["code"] == "INVITE_NOT_FOUND"
    # 만료: 저장된 초대의 만료 시각을 과거로 바꾼다
    invite = env.invites.get(token)
    env.invites._items[token] = invite.__class__(**{**invite.__dict__, "expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    assert TestClient(app).get(f"/api/v1/invites/{token}").status_code == 404
    # 만료됐으면 새 링크를 만든다
    assert alice.post(f"{ITN}/{walk}/invites").json()["token"] != token


def test_preview_of_deleted_itinerary(env):
    alice = client_for(env, "alice")
    walk = new_walk(alice)
    token = invite_token(alice, walk)
    alice.delete(f"{ITN}/{walk}")
    assert TestClient(app).get(f"/api/v1/invites/{token}").status_code == 404


# ---------------------------------------------------------------- 48. 참여


def test_join_and_join_again(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    walk = new_walk(alice)
    token = invite_token(alice, walk)
    assert bob.post(f"/api/v1/invites/{token}/join").json() == {"itinerary_id": walk, "joined": True}
    assert bob.post(f"/api/v1/invites/{token}/join").json() == {"itinerary_id": walk, "joined": False}
    assert alice.post(f"/api/v1/invites/{token}/join").json()["joined"] is False  # 만든 사람은 이미 함께하는 중
    assert TestClient(app).post(f"/api/v1/invites/{token}/join").status_code == 401


def test_join_limit_is_ten(env):
    alice = client_for(env, "alice")
    walk = new_walk(alice)
    token = invite_token(alice, walk)
    for i in range(9):
        assert client_for(env, f"u{i}").post(f"/api/v1/invites/{token}/join").status_code == 200
    r = client_for(env, "late").post(f"/api/v1/invites/{token}/join")
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "ITINERARY_FULL")
    assert TestClient(app).get(f"/api/v1/invites/{token}").json()["is_full"] is True


# ---------------------------------------------------------------- 권한 (Q-36)


def test_member_can_view_and_edit_places(pair):
    detail = pair.bob.get(f"{ITN}/{pair.walk}").json()
    assert (detail["my_role"], detail["member_count"]) == ("member", 2)
    assert pair.alice.get(f"{ITN}/{pair.walk}").json()["my_role"] == "owner"

    assert pair.bob.post(f"{ITN}/items", json={"itinerary_id": pair.walk, "place_id": 7}).status_code == 201
    item = pair.bob.get(f"{ITN}/{pair.walk}").json()["items"][0]
    assert pair.bob.patch(f"{ITN}/{pair.walk}/items/{item['item_id']}", json={"visited": True}).status_code == 200
    assert pair.bob.patch(f"{ITN}/{pair.walk}/items/{item['item_id']}", json={"visit_order": 3}).status_code == 200
    assert pair.bob.delete(f"{ITN}/{pair.walk}/items/{item['item_id']}").status_code == 204


def test_owner_only_actions(pair):
    for response in [
        pair.bob.patch(f"{ITN}/{pair.walk}", json={"title": "바꿈"}),
        pair.bob.delete(f"{ITN}/{pair.walk}"),
    ]:
        assert (response.status_code, response.json()["detail"]["code"]) == (403, "OWNER_ONLY")
    assert pair.bob.put(f"{ITN}/{pair.walk}/publication").status_code == 403


def test_joined_walk_in_my_list(pair):
    items = pair.bob.get(ITN).json()["items"]
    assert [(i["itinerary_id"], i["my_role"], i["member_count"]) for i in items] == [(pair.walk, "member", 2)]


# ---------------------------------------------------------------- 49. 함께하는 사람 · 나가기


def test_members_list(pair, env):
    body = pair.bob.get(f"{ITN}/{pair.walk}/members").json()
    assert [(m["nickname"], m["role"]) for m in body["items"]] == [("alice", "owner"), ("bob", "member")]
    assert body["max_members"] == 10
    assert client_for(env, "carol").get(f"{ITN}/{pair.walk}/members").status_code == 403


def test_leave(pair):
    assert pair.alice.delete(f"{ITN}/{pair.walk}/members/me").json()["detail"]["code"] == "OWNER_CANNOT_LEAVE"
    assert pair.bob.delete(f"{ITN}/{pair.walk}/members/me").status_code == 204
    assert pair.bob.get(f"{ITN}/{pair.walk}").status_code == 403
    assert pair.bob.get(ITN).json()["total"] == 0


# ---------------------------------------------------------------- 50~52. 대화


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_messages_flow(pair):
    r = pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "  환구단부터 갈까요?  "})
    assert r.status_code == 201
    first = r.json()
    assert (first["content"], first["is_mine"], first["sender"]["nickname"]) == ("환구단부터 갈까요?", True, "bob")
    second = pair.alice.post(f"{ITN}/{pair.walk}/messages", json={"content": "좋아요"}).json()

    body = pair.alice.get(f"{ITN}/{pair.walk}/messages").json()
    assert [(m["content"], m["is_mine"]) for m in body["items"]] == [("환구단부터 갈까요?", False), ("좋아요", True)]
    assert body["last_message_id"] == second["message_id"]

    # after: 새 메시지만
    newer = pair.bob.get(f"{ITN}/{pair.walk}/messages", params={"after": first["message_id"]}).json()
    assert [m["content"] for m in newer["items"]] == ["좋아요"]
    empty = pair.bob.get(f"{ITN}/{pair.walk}/messages", params={"after": second["message_id"]}).json()
    assert empty == {"items": [], "last_message_id": second["message_id"]}


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_message_rules(pair, env):
    assert pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "   "}).status_code == 422
    assert pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "가" * 501}).status_code == 422
    carol = client_for(env, "carol")
    assert carol.post(f"{ITN}/{pair.walk}/messages", json={"content": "hi"}).status_code == 403
    assert carol.get(f"{ITN}/{pair.walk}/messages").status_code == 403


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_conversations(pair):
    solo = new_walk(pair.alice, "혼자 산책", place_ids=())
    pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "안녕하세요"})
    items = pair.alice.get("/api/v1/conversations").json()["items"]
    assert [i["itinerary_id"] for i in items] == [pair.walk, solo]  # 최근 대화가 있는 일정 먼저
    first = items[0]
    assert first["last_message"]["content"] == "안녕하세요"
    assert first["last_message"]["sender_nickname"] == "bob"
    assert first["last_message"]["is_mine"] is False
    assert first["member_count"] == 2
    assert items[1]["last_message"] is None
    assert [i["my_role"] for i in pair.bob.get("/api/v1/conversations").json()["items"]] == ["member"]


# ---------------------------------------------------------------- 탈퇴 (Q-33)


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_member_deletion_keeps_messages_as_former_member(pair):
    pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "먼저 갈게요"})
    assert pair.bob.delete("/api/v1/users/me").status_code == 204
    messages = pair.alice.get(f"{ITN}/{pair.walk}/messages").json()["items"]
    assert messages[0]["sender"] == {"user_id": None, "nickname": "탈퇴한 사용자", "profile_image_url": None}
    members = pair.alice.get(f"{ITN}/{pair.walk}/members").json()["items"]
    assert [m["nickname"] for m in members] == ["alice"]


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_owner_deletion_removes_walk_for_members(pair):
    assert pair.alice.delete("/api/v1/users/me").status_code == 204
    assert pair.bob.get(f"{ITN}/{pair.walk}").status_code == 404
    assert pair.bob.get(ITN).json()["total"] == 0
    assert pair.bob.get("/api/v1/conversations").json()["items"] == []



# ---------------------------------------------------------------- 확장안: 일정 채팅은 연결하지 않음 (알림은 그대로)


def test_chat_is_unplugged_but_notifications_stay(pair):
    """일정 채팅 주소는 없고(404) 채팅 알림도 생기지 않는다. 참여 알림 등 나머지 알림은 그대로 (12-06)."""
    for path in [f"{ITN}/{pair.walk}/messages", "/api/v1/conversations"]:
        assert pair.alice.get(path).status_code == 404, path
    assert pair.bob.post(f"{ITN}/{pair.walk}/messages", json={"content": "안녕"}).status_code == 404
    paths = app.openapi()["paths"]
    assert not any("messages" in p or "conversations" in p for p in paths)
    assert "/api/v1/notifications" in paths and "/api/v1/users/me/notification-settings" in paths

    items = pair.alice.get("/api/v1/notifications").json()["items"]
    assert [n["type"] for n in items] == ["member_joined"]  # 밥이 들어온 알림은 오고, 메시지 알림은 없다
    assert pair.alice.get("/api/v1/notifications/unread-count").status_code == 200
