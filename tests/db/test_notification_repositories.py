"""알림·알림 설정 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

import pytest

from app.auth.repository import PostgresUserRepository, UserRepository
from app.core.token_cipher import TokenCipher
from app.notifications import repository as notification_module
from app.notifications.repository import NotificationRepository, NotificationSettings, PostgresNotificationRepository

IT = 7  # 알림의 일정 번호는 FK가 아니라서 일정을 만들지 않아도 된다


@pytest.fixture(params=["memory", "db"])
def stores(request):
    """(회원, 알림). DB 쪽은 알림이 회원을 가리키므로 둘 다 DB."""
    if request.param == "memory":
        return UserRepository(), NotificationRepository()
    engine = request.getfixturevalue("clean_db")
    return PostgresUserRepository(engine, TokenCipher("")), PostgresNotificationRepository(engine)


@pytest.fixture
def people(stores):
    users, _ = stores
    return [
        users.create(
            provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname=pid,
            profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11",
        )
        for pid in ("me", "kim", "lee")
    ]


def types(repo, user_id, **kw):
    return [(n.type, n.itinerary_id) for n in repo.list(user_id, **kw)]


def test_add_list_get(stores, people):
    _, repo = stores
    me, kim, _ = people
    joined = repo.add(me.id, "member_joined", IT, "함께 걷기", kim.id, "kim")
    repo.add(me.id, "member_left", IT, "함께 걷기", kim.id, "kim")
    repo.add(kim.id, "member_joined", IT, "함께 걷기", me.id, "me")

    assert (joined.user_id, joined.type, joined.itinerary_title, joined.actor_id, joined.actor_nickname) == (
        me.id, "member_joined", "함께 걷기", kim.id, "kim")
    assert (joined.count, joined.read_at, joined.preview) == (1, None, None)
    assert types(repo, me.id) == [("member_left", IT), ("member_joined", IT)]  # 최근 것부터
    assert repo.get(me.id, joined.id) == joined
    assert repo.get(kim.id, joined.id) is None  # 남의 알림은 못 꺼냄


def test_message_notifications_merge_until_read(stores, people):
    _, repo = stores
    me, kim, lee = people
    repo.add_or_merge_message(me.id, IT, "함께 걷기", kim.id, "kim", "안녕")
    repo.add(me.id, "member_joined", IT, "함께 걷기", lee.id, "lee")
    merged = repo.add_or_merge_message(me.id, IT, "정동 걷기", lee.id, "lee", "반가워요")
    assert (merged.count, merged.preview, merged.actor_id, merged.itinerary_title) == (2, "반가워요", lee.id, "정동 걷기")
    assert types(repo, me.id) == [("message", IT), ("member_joined", IT)]  # 합친 알림이 맨 위로

    repo.add_or_merge_message(me.id, IT + 1, "다른 일정", kim.id, "kim", "다른 대화")  # 다른 일정은 따로
    assert len(repo.list(me.id)) == 3

    repo.mark_read(me.id, merged.id)
    fresh = repo.add_or_merge_message(me.id, IT, "정동 걷기", kim.id, "kim", "읽은 뒤 새 메시지")
    assert fresh.id != merged.id and fresh.count == 1  # 읽은 알림에는 합치지 않음


def test_read_and_unread_count(stores, people):
    _, repo = stores
    me, kim, _ = people
    first = repo.add(me.id, "member_joined", IT, "t", kim.id, "kim")
    repo.add(me.id, "member_left", IT, "t", kim.id, "kim")
    repo.add(kim.id, "member_joined", IT, "t", me.id, "me")
    assert repo.unread_count(me.id) == 2

    assert repo.mark_read(me.id, first.id) == 1
    assert repo.mark_read(me.id, first.id) == 0  # 이미 읽음
    assert repo.get(me.id, first.id).read_at is not None
    assert types(repo, me.id, unread_only=True) == [("member_left", IT)]
    assert repo.mark_read(me.id) == 1  # 나머지 전부
    assert repo.unread_count(me.id) == 0
    assert repo.unread_count(kim.id) == 1  # 남의 알림은 그대로


def test_delete_for_itinerary(stores, people):
    _, repo = stores
    me, kim, _ = people
    for uid in (me.id, kim.id):
        repo.add(uid, "member_joined", IT, "t", None, None)
        repo.add(uid, "member_joined", IT + 1, "다른 일정", None, None)
    repo.delete_for_itinerary(IT, user_id=kim.id)  # kim이 나감
    assert types(repo, kim.id) == [("member_joined", IT + 1)]
    assert len(repo.list(me.id)) == 2

    repo.add(me.id, "itinerary_deleted", IT, "t", kim.id, "kim")
    repo.delete_for_itinerary(IT, keep_type="itinerary_deleted")  # 일정 삭제: 삭제 알림만 남김
    assert types(repo, me.id) == [("itinerary_deleted", IT), ("member_joined", IT + 1)]
    repo.delete_for_itinerary(IT)
    assert types(repo, me.id) == [("member_joined", IT + 1)]


def test_keeps_only_latest_per_user(stores, people, monkeypatch):
    _, repo = stores
    me, kim, _ = people
    monkeypatch.setattr(notification_module, "MAX_PER_USER", 3)
    for i in range(5):
        repo.add(me.id, "member_joined", i, f"일정 {i}", None, None)
    repo.add(kim.id, "member_joined", 0, "일정 0", None, None)
    assert [n.itinerary_id for n in repo.list(me.id)] == [4, 3, 2]
    assert len(repo.list(kim.id)) == 1


def test_settings(stores, people):
    _, repo = stores
    me, kim, _ = people
    assert repo.get_settings(me.id) == NotificationSettings(walk_chat=True, events=True)  # 저장 전 기본값
    repo.save_settings(me.id, NotificationSettings(walk_chat=False, events=True))
    repo.save_settings(me.id, NotificationSettings(walk_chat=False, events=False))  # 덮어쓰기
    assert repo.get_settings(me.id) == NotificationSettings(walk_chat=False, events=False)
    assert repo.get_settings(kim.id) == NotificationSettings()


def test_delete_user(stores, people):
    _, repo = stores
    me, kim, _ = people
    repo.add(me.id, "member_joined", IT, "t", kim.id, "kim")
    repo.add(kim.id, "member_joined", IT, "t", me.id, "me")
    repo.save_settings(me.id, NotificationSettings(walk_chat=False))
    repo.delete_user(me.id)
    assert repo.list(me.id) == []
    assert repo.get_settings(me.id) == NotificationSettings()
    left = repo.list(kim.id)[0]
    assert (left.actor_id, left.actor_nickname) == (None, None)  # 남의 알림의 내 이름은 "탈퇴한 사용자"로


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_actor_nickname_is_current_and_withdrawal_clears_it(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(""))
    repo = PostgresNotificationRepository(clean_db)
    me, kim = (
        users.create(provider="google", provider_user_id=p, email=f"{p}@example.com", nickname=p,
                     profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11")
        for p in ("me", "kim")
    )
    note = repo.add(me.id, "member_joined", IT, "t", kim.id, "옛 닉네임")
    assert note.actor_nickname == "kim"  # DB는 닉네임을 따로 저장하지 않고 회원 정보에서 읽음
    users.update(kim.id, nickname="새닉네임")
    assert repo.get(me.id, note.id).actor_nickname == "새닉네임"
    users.delete(kim.id)  # 회원 줄만 지워도 FK가 actor_id를 비움
    assert (repo.get(me.id, note.id).actor_id, repo.get(me.id, note.id).actor_nickname) == (None, None)
