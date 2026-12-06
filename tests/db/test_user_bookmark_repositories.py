"""회원·찜 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

같은 시험을 두 저장소에 돌린다. DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.auth.repository import PostgresUserRepository, UserRepository
from app.bookmarks.repository import BookmarkRepository, PostgresBookmarkRepository
from app.core.token_cipher import TokenCipher

TEST_KEY = Fernet.generate_key().decode()
ALL_AGREED = {"terms": True, "privacy": True, "location": True, "camera": False, "photo_training": False}


@pytest.fixture(params=["memory", "db"])
def users(request):
    if request.param == "memory":
        return UserRepository()
    return PostgresUserRepository(request.getfixturevalue("clean_db"), TokenCipher(TEST_KEY))


@pytest.fixture(params=["memory", "db"])
def stores(request):
    """(회원 저장소, 찜 저장소). DB 쪽은 찜이 회원을 가리키므로 둘 다 DB."""
    if request.param == "memory":
        return UserRepository(), BookmarkRepository()
    engine = request.getfixturevalue("clean_db")
    return PostgresUserRepository(engine, TokenCipher(TEST_KEY)), PostgresBookmarkRepository(engine)


def make_user(repo, provider="google", pid="g-1", email="A@Example.com", **extra):
    return repo.create(
        provider=provider,
        provider_user_id=pid,
        email=email,
        nickname="산책자",
        profile_image_url=None,
        language="ko",
        consents=dict(ALL_AGREED),
        terms_version="2026-11",
        **extra,
    )


# ---------------------------------------------------------------- 회원


def test_create_and_find(users):
    user = make_user(users)
    assert user.id >= 1
    assert user.consents == ALL_AGREED
    assert user.terms_version == "2026-11"
    assert user.consents_updated_at is not None
    assert users.get(user.id).nickname == "산책자"
    assert users.get_by_provider("google", "g-1").id == user.id
    assert users.get_by_email("  a@example.COM ").id == user.id  # 대소문자·앞뒤 띄어쓰기 무시
    assert users.get(999) is None
    assert users.get_by_provider("kakao", "g-1") is None


def test_create_same_provider_id_returns_existing(users):
    first = make_user(users)
    again = make_user(users, email="other@example.com")
    assert again.id == first.id
    assert again.email == "A@Example.com"


def test_users_without_email(users):
    a = make_user(users, provider="kakao", pid="k-1", email=None)
    b = make_user(users, provider="kakao", pid="k-2", email=None)  # 이메일이 없는 회원은 여러 명 가능
    assert a.id != b.id
    assert users.get(a.id).email is None


def test_profiles_reads_many_users_at_once(users):
    a = make_user(users)
    b = make_user(users, pid="g-2", email="b@example.com")
    users.update(b.id, nickname="둘째")
    profiles = users.profiles([a.id, b.id, a.id, 9999])
    assert set(profiles) == {a.id, b.id}  # 없는 회원은 빠지고, 겹친 번호는 한 번
    assert profiles[a.id].nickname == "산책자" and profiles[b.id].nickname == "둘째"
    assert profiles[b.id].profile_image_url is None
    assert users.profiles([]) == {}


def test_update_and_consents(users):
    user = make_user(users)
    updated = users.update(user.id, nickname="새이름", language="en")
    assert (updated.nickname, updated.language) == ("새이름", "en")
    changed = users.update_consents(user.id, {"camera": True})
    assert changed.consents["camera"] is True
    assert changed.consents["terms"] is True  # 보내지 않은 항목은 그대로
    assert users.update(999, nickname="x") is None
    assert users.update_consents(999, {"camera": True}) is None


def test_oauth_refresh_token_round_trip(users):
    user = make_user(users, provider="kakao", pid="k-9", email=None, oauth_refresh_token="kakao-refresh")
    assert users.get(user.id).oauth_refresh_token == "kakao-refresh"
    users.update(user.id, oauth_refresh_token="kakao-refresh-2")
    assert users.get_by_provider("kakao", "k-9").oauth_refresh_token == "kakao-refresh-2"


def test_refresh_tokens(users):
    user = make_user(users)
    later = datetime.now(UTC) + timedelta(days=14)
    users.save_refresh_token("jti-1", user.id, later)
    users.save_refresh_token("jti-2", user.id, later)
    users.save_refresh_token("jti-old", user.id, datetime.now(UTC) - timedelta(seconds=1))
    assert users.is_refresh_token_active("jti-1", user.id)
    assert not users.is_refresh_token_active("jti-1", user.id + 1)  # 다른 회원의 토큰으로는 안 됨
    assert not users.is_refresh_token_active("jti-old", user.id)  # 만료
    assert not users.is_refresh_token_active("nope", user.id)

    users.revoke_refresh_token("jti-1")
    assert not users.is_refresh_token_active("jti-1", user.id)
    assert users.is_refresh_token_active("jti-2", user.id)

    users.revoke_all_refresh_tokens(user.id)
    assert not users.is_refresh_token_active("jti-2", user.id)


def test_delete_user(users):
    user = make_user(users)
    users.save_refresh_token("jti-1", user.id, datetime.now(UTC) + timedelta(days=1))
    users.delete(user.id)
    assert users.get(user.id) is None
    assert not users.is_refresh_token_active("jti-1", user.id)
    # 탈퇴한 뒤 같은 소셜 계정으로 다시 가입하면 새 회원
    assert make_user(users).id != user.id


# ---------------------------------------------------------------- 찜


def test_bookmarks(stores):
    users, bookmarks = stores
    me = make_user(users)
    other = make_user(users, pid="g-2", email="b@example.com")

    created, is_new = bookmarks.add(me.id, 3)
    assert is_new
    again, is_new = bookmarks.add(me.id, 3)
    assert (again, is_new) == (created, False)  # 두 번 찜해도 하나, 처음 시각 그대로

    bookmarks.add(me.id, 5)
    bookmarks.add(other.id, 3)
    assert bookmarks.list_place_ids(me.id) == [5, 3]  # 최근 것부터
    assert bookmarks.count(3) == 2
    assert bookmarks.is_bookmarked(me.id, 5)
    assert not bookmarks.is_bookmarked(other.id, 5)

    bookmarks.remove(me.id, 5)
    bookmarks.remove(me.id, 7)  # 없으면 아무 일도 없음
    assert bookmarks.list_place_ids(me.id) == [3]

    bookmarks.delete_user(me.id)
    assert bookmarks.list_place_ids(me.id) == []
    assert bookmarks.count(3) == 1


def _backdate_place_bookmark(bookmarks, user_id, place_id, when):
    """찜한 시각을 과거로 돌린다 (기간별 집계 시험용)."""
    if isinstance(bookmarks, BookmarkRepository):
        bookmarks._items[(user_id, place_id)] = when
    else:
        with bookmarks.engine.begin() as conn:
            conn.execute(
                text("UPDATE bookmarks SET created_at = :w WHERE user_id = :u AND place_id = :p"),
                {"w": when, "u": user_id, "p": place_id},
            )


def test_bookmark_counts_since(stores):
    users, bookmarks = stores
    me = make_user(users)
    other = make_user(users, pid="g-2", email="b@example.com")
    bookmarks.add(me.id, 3)
    bookmarks.add(other.id, 3)
    bookmarks.add(me.id, 5)
    now = datetime.now(UTC)
    _backdate_place_bookmark(bookmarks, me.id, 5, now - timedelta(days=10))  # 열흘 전 찜

    assert bookmarks.counts_since(now - timedelta(days=7)) == {3: 2}  # 5는 기간 밖이라 빠짐
    assert bookmarks.counts_since(now - timedelta(days=30)) == {3: 2, 5: 1}
    assert bookmarks.counts_since(now + timedelta(minutes=1)) == {}
    assert bookmarks.counts() == {3: 2, 5: 1}  # 전체 찜 수는 기간과 상관없이


def test_bookmark_counts_empty(stores):
    _, bookmarks = stores
    assert bookmarks.counts() == {}


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_stores_oauth_token_encrypted(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(TEST_KEY))
    user = make_user(users, provider="naver", pid="n-1", email=None, oauth_refresh_token="naver-refresh")
    with clean_db.connect() as conn:
        stored = conn.execute(text("SELECT oauth_refresh_token FROM users WHERE user_id = :id"), {"id": user.id}).scalar()
    assert stored and "naver-refresh" not in stored  # DB에는 암호문만
    # 키가 없으면 저장하지 않는다 (연결 끊기만 건너뜀)
    no_key = PostgresUserRepository(clean_db, TokenCipher(""))
    assert no_key.create(
        provider="naver", provider_user_id="n-2", email=None, nickname="닉네임", profile_image_url=None,
        language="ko", consents={}, terms_version="2026-11", oauth_refresh_token="t",
    ).oauth_refresh_token is None


def test_db_deleting_user_removes_their_bookmarks(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(TEST_KEY))
    bookmarks = PostgresBookmarkRepository(clean_db)
    user = make_user(users)
    bookmarks.add(user.id, 1)
    users.delete(user.id)
    assert bookmarks.count(1) == 0


def test_db_update_rejects_unknown_column(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(TEST_KEY))
    user = make_user(users)
    with pytest.raises(ValueError):
        users.update(user.id, provider="kakao")
