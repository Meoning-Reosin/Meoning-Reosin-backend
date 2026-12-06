"""알림 테스트 (API 64~69). 초대 참여·나가기·메시지·일정 삭제가 알림을 만드는지, 읽음·설정·탈퇴를 본다."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.invites.repository import InviteRepository, get_invite_repository
from app.itineraries.members import MemberRepository, get_member_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.main import app
from app.messages.realtime import MessageHub, get_message_hub
from app.messages.repository import MessageRepository, get_message_repository
from app.notifications.repository import NotificationRepository, get_notification_repository

pytestmark = pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)을 이 파일 동안 켬

ITN = "/api/v1/itineraries"
NTF = "/api/v1/notifications"


@pytest.fixture
def env():
    settings = Settings(
        _env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234", frontend_url="http://127.0.0.1:5173/login/done"
    )
    repos = SimpleNamespace(
        users=UserRepository(), itineraries=ItineraryRepository(), members=MemberRepository(), invites=InviteRepository(),
        messages=MessageRepository(), hub=MessageHub(), notifications=NotificationRepository(), settings=settings,
    )
    app.dependency_overrides.update({
        get_settings: lambda: settings,
        get_user_repository: lambda: repos.users,
        get_itinerary_repository: lambda: repos.itineraries,
        get_member_repository: lambda: repos.members,
        get_invite_repository: lambda: repos.invites,
        get_message_repository: lambda: repos.messages,
        get_message_hub: lambda: repos.hub,
        get_notification_repository: lambda: repos.notifications,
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
    client.user_id = user.id
    return client


def join(owner, guest, walk):
    token = owner.post(f"{ITN}/{walk}/invites").json()["token"]
    return guest.post(f"/api/v1/invites/{token}/join")


@pytest.fixture
def trio(env):
    alice, bob, carol = (client_for(env, n) for n in ("alice", "bob", "carol"))
    walk = alice.post(ITN, json={"title": "정동 산책"}).json()["itinerary_id"]
    join(alice, bob, walk)
    return SimpleNamespace(alice=alice, bob=bob, carol=carol, walk=walk)


def items(client, **params):
    return client.get(NTF, params=params).json()["items"]


def messages(client):
    return [n for n in items(client) if n["type"] == "message"]


def test_join_notifies_owner_and_members(trio):
    join(trio.alice, trio.carol, trio.walk)
    alice, bob, carol = items(trio.alice), items(trio.bob), items(trio.carol)
    assert [(n["type"], n["actor"]["nickname"]) for n in alice] == [("member_joined", "carol"), ("member_joined", "bob")]
    assert [n["actor"]["nickname"] for n in bob] == ["carol"]
    assert carol == []  # 내가 한 일은 알림 없음
    assert alice[0]["link"] == f"/itineraries/{trio.walk}" and alice[0]["itinerary_title"] == "정동 산책"


def test_joining_again_does_not_notify(trio):
    join(trio.alice, trio.bob, trio.walk)
    assert len(items(trio.alice)) == 1


def test_messages_merge_into_one_notification(trio):
    for text in ("환구단부터 갈까요?", "아니면 덕수궁?"):
        trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": text})
    [n] = messages(trio.alice)
    assert (n["type"], n["count"], n["preview"], n["actor"]["nickname"]) == ("message", 2, "아니면 덕수궁?", "bob")
    assert n["link"] == f"/itineraries/{trio.walk}/chat"
    assert all(x["type"] != "message" for x in items(trio.bob))  # 보낸 사람은 받지 않음


def test_after_reading_a_new_message_starts_a_new_notification(trio):
    trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": "하나"})
    trio.alice.post(f"{NTF}/read-all")
    trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": "둘"})
    assert [(n["count"], n["is_read"]) for n in messages(trio.alice)] == [(1, False), (1, True)]


def test_long_message_preview_is_cut(trio):
    trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": "가" * 200})
    assert len(messages(trio.alice)[0]["preview"]) == 80


def test_no_message_notification_while_chat_is_open(trio):
    with trio.alice.websocket_connect(f"{ITN}/{trio.walk}/messages/ws") as ws:
        ws.receive_json()
        trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": "보고 있죠?"})
        ws.receive_json()
    assert messages(trio.alice) == []
    assert len(messages(trio.carol)) == 0  # carol은 참여자가 아님


def test_walk_chat_setting_off_stops_message_notifications(trio):
    assert trio.alice.get("/api/v1/users/me/notification-settings").json() == {"walk_chat": True, "events": True}
    res = trio.alice.patch("/api/v1/users/me/notification-settings", json={"walk_chat": False})
    assert res.json() == {"walk_chat": False, "events": True}
    trio.bob.post(f"{ITN}/{trio.walk}/messages", json={"content": "안녕"})
    assert messages(trio.alice) == []
    join(trio.alice, trio.carol, trio.walk)
    assert [n["type"] for n in items(trio.alice)] == ["member_joined", "member_joined"]  # 참여 알림은 계속 옴


def test_leave_notifies_rest_and_clears_leavers_notifications(trio):
    join(trio.alice, trio.carol, trio.walk)
    assert len(items(trio.bob)) == 1
    trio.bob.delete(f"{ITN}/{trio.walk}/members/me")
    assert items(trio.bob) == []
    assert [(n["type"], n["actor"]["nickname"]) for n in items(trio.carol)] == [("member_left", "bob")]
    assert items(trio.alice)[0]["type"] == "member_left"


def test_delete_notifies_members_without_link(trio):
    trio.alice.post(f"{ITN}/{trio.walk}/messages", json={"content": "곧 지울게요"})
    assert trio.alice.delete(f"{ITN}/{trio.walk}").status_code == 204
    [n] = items(trio.bob)  # 메시지 알림은 지우고 삭제 알림만
    assert (n["type"], n["link"], n["itinerary_title"], n["actor"]["nickname"]) == ("itinerary_deleted", None, "정동 산책", "alice")
    assert all(x["type"] != "itinerary_deleted" for x in items(trio.alice))


def test_member_cannot_delete_and_nobody_is_notified(trio):
    assert trio.bob.delete(f"{ITN}/{trio.walk}").status_code == 403
    assert all(n["type"] != "itinerary_deleted" for n in items(trio.alice))


def test_unread_count_read_one_and_read_all(trio):
    join(trio.alice, trio.carol, trio.walk)
    assert trio.alice.get(f"{NTF}/unread-count").json() == {"unread_count": 2}
    first = items(trio.alice)[0]["notification_id"]
    assert trio.alice.post(f"{NTF}/{first}/read").json() == {"updated": 1, "unread_count": 1}
    assert trio.alice.post(f"{NTF}/{first}/read").json()["updated"] == 0
    assert [n["is_read"] for n in items(trio.alice, unread_only="true")] == [False]
    assert trio.alice.post(f"{NTF}/read-all").json() == {"updated": 1, "unread_count": 0}


def test_cannot_read_someone_elses_notification(trio):
    nid = items(trio.alice)[0]["notification_id"]
    res = trio.bob.post(f"{NTF}/{nid}/read")
    assert res.status_code == 404 and res.json()["detail"]["code"] == "NOTIFICATION_NOT_FOUND"


def test_paging(trio, env):
    for name in ("d1", "d2", "d3"):
        join(trio.alice, client_for(env, name), trio.walk)
    body = trio.alice.get(NTF, params={"page": 2, "size": 2}).json()
    assert (body["total"], len(body["items"]), body["unread_count"]) == (4, 2, 4)


def test_login_required():
    client = TestClient(app)
    assert client.get(NTF).status_code == 401
    assert client.get("/api/v1/users/me/notification-settings").status_code == 401


def test_account_deletion_forgets_user(trio, env):
    join(trio.alice, trio.carol, trio.walk)
    trio.carol.patch("/api/v1/users/me/notification-settings", json={"events": False})
    assert trio.carol.delete("/api/v1/users/me").status_code == 204
    names = [n["actor"]["nickname"] for n in items(trio.alice)]
    assert names[0] == "탈퇴한 사용자"
    assert env.notifications.list(trio.carol.user_id) == []
    assert env.notifications.get_settings(trio.carol.user_id).events is True  # 설정도 지워져 기본값
