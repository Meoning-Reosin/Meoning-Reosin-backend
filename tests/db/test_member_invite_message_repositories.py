"""참여자·초대 링크·일정 대화 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.auth.repository import PostgresUserRepository, UserRepository
from app.core.token_cipher import TokenCipher
from app.invites.repository import InviteRepository, PostgresInviteRepository
from app.itineraries.members import MemberRepository, PostgresMemberRepository
from app.itineraries.repository import ItineraryRepository, PostgresItineraryRepository
from app.messages.repository import MessageRepository, PostgresMessageRepository


@dataclass
class Stores:
    users: object
    itineraries: object
    members: object
    invites: object
    messages: object


@pytest.fixture(params=["memory", "db"])
def s(request):
    if request.param == "memory":
        return Stores(UserRepository(), ItineraryRepository(), MemberRepository(), InviteRepository(), MessageRepository())
    engine = request.getfixturevalue("clean_db")
    return Stores(
        PostgresUserRepository(engine, TokenCipher("")),
        PostgresItineraryRepository(engine),
        PostgresMemberRepository(engine),
        PostgresInviteRepository(engine),
        PostgresMessageRepository(engine),
    )


def make_user(s, pid):
    return s.users.create(
        provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname=pid,
        profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11",
    )


@pytest.fixture
def world(s):
    """만든 사람, 참여자 두 명, 일정 두 개"""
    owner, a, b = make_user(s, "owner"), make_user(s, "a"), make_user(s, "b")
    walk = s.itineraries.create(owner.id, "함께 걷기", None)
    other = s.itineraries.create(owner.id, "다른 일정", None)
    return owner, a, b, walk, other


# ---------------------------------------------------------------- 참여자


def test_members(s, world):
    owner, a, b, walk, other = world
    assert s.members.add(walk.id, a.id) is True
    assert s.members.add(walk.id, a.id) is False  # 이미 참여 중
    s.members.add(walk.id, b.id)
    s.members.add(other.id, a.id)

    assert s.members.is_member(walk.id, a.id)
    assert not s.members.is_member(walk.id, owner.id)  # 만든 사람은 참여자 표에 없음
    assert [uid for uid, _ in s.members.list_members(walk.id)] == [a.id, b.id]  # 먼저 참여한 순
    assert s.members.count(walk.id) == 2
    assert sorted(s.members.itinerary_ids_of(a.id)) == sorted([walk.id, other.id])

    s.members.remove(walk.id, b.id)
    s.members.remove(walk.id, b.id)  # 없으면 아무 일도 없음
    assert s.members.count(walk.id) == 1

    s.members.delete_user(a.id)
    assert s.members.itinerary_ids_of(a.id) == []
    assert s.members.count(walk.id) == 0


# ---------------------------------------------------------------- 초대 링크


def test_invites(s, world):
    owner, _, _, walk, other = world
    now = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    old = s.invites.create(walk.id, owner.id, now - timedelta(days=1), now + timedelta(days=6))
    new = s.invites.create(walk.id, owner.id, now, now + timedelta(days=7))
    s.invites.create(other.id, owner.id, now, now + timedelta(days=7))
    s.invites.create(walk.id, owner.id, now - timedelta(days=9), now - timedelta(days=2))  # 이미 끝남

    assert len(new.token) >= 20 and new.token != old.token
    got = s.invites.get(new.token)
    assert (got.itinerary_id, got.created_by, got.created_at, got.expires_at) == (walk.id, owner.id, now, now + timedelta(days=7))
    assert s.invites.get("nope") is None
    assert s.invites.latest_valid(walk.id, now).token == new.token  # 안 끝난 것 중 최근
    assert s.invites.latest_valid(walk.id, now + timedelta(days=8)) is None  # 모두 끝남


# ---------------------------------------------------------------- 일정 대화


def test_messages(s, world):
    owner, a, _, walk, other = world
    sent = [s.messages.add(walk.id, owner.id if i % 2 else a.id, f"메시지 {i}") for i in range(1, 6)]
    s.messages.add(other.id, owner.id, "다른 일정")

    first = sent[0]
    assert (first.itinerary_id, first.sender_id, first.content) == (walk.id, owner.id, "메시지 1")
    assert first.created_at is not None
    assert [m.content for m in s.messages.list(walk.id)] == [f"메시지 {i}" for i in range(1, 6)]
    assert [m.content for m in s.messages.list(walk.id, limit=2)] == ["메시지 4", "메시지 5"]  # 마지막 2개, 오래된 것부터
    assert [m.content for m in s.messages.list(walk.id, after=sent[1].id)] == ["메시지 3", "메시지 4", "메시지 5"]
    assert [m.content for m in s.messages.list(walk.id, after=sent[1].id, limit=1)] == ["메시지 3"]
    assert s.messages.list(walk.id, after=sent[-1].id) == []
    assert s.messages.last(walk.id).content == "메시지 5"
    assert s.messages.last(999_999) is None


# ---------------------------------------------------------------- DB에서만 확인할 것


@pytest.fixture
def db_world(clean_db):
    s = Stores(
        PostgresUserRepository(clean_db, TokenCipher("")),
        PostgresItineraryRepository(clean_db),
        PostgresMemberRepository(clean_db),
        PostgresInviteRepository(clean_db),
        PostgresMessageRepository(clean_db),
    )
    owner, a = make_user(s, "owner"), make_user(s, "a")
    walk = s.itineraries.create(owner.id, "함께 걷기", None)
    return s, owner, a, walk


def test_db_member_leaving_keeps_messages_without_sender(db_world):
    s, owner, a, walk = db_world
    s.members.add(walk.id, a.id)
    s.messages.add(walk.id, a.id, "안녕하세요")
    s.users.delete(a.id)  # 참여자 탈퇴
    assert s.members.count(walk.id) == 0
    message = s.messages.last(walk.id)
    assert (message.content, message.sender_id) == ("안녕하세요", None)  # 메시지는 남고 보낸 사람만 비움


def test_db_deleting_itinerary_removes_members_invites_messages(db_world, clean_db):
    s, owner, a, walk = db_world
    s.members.add(walk.id, a.id)
    now = datetime.now(UTC)
    invite = s.invites.create(walk.id, owner.id, now, now + timedelta(days=7))
    s.messages.add(walk.id, owner.id, "곧 출발해요")
    s.itineraries.delete(walk.id)
    assert s.members.count(walk.id) == 0
    assert s.invites.get(invite.token) is None
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM itinerary_messages")).scalar() == 0
