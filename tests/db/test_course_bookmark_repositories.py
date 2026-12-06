"""공개 코스 찜 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.auth.repository import PostgresUserRepository, UserRepository
from app.core.token_cipher import TokenCipher
from app.itineraries.repository import ItineraryRepository, PostgresItineraryRepository
from app.public_courses.repository import CourseBookmarkRepository, PostgresCourseBookmarkRepository


@pytest.fixture(params=["memory", "db"])
def stores(request):
    """(회원, 일정, 코스 찜). DB 쪽은 찜이 회원·일정을 가리키므로 모두 DB."""
    if request.param == "memory":
        return UserRepository(), ItineraryRepository(), CourseBookmarkRepository()
    engine = request.getfixturevalue("clean_db")
    return (
        PostgresUserRepository(engine, TokenCipher("")),
        PostgresItineraryRepository(engine),
        PostgresCourseBookmarkRepository(engine),
    )


def make_user(users, pid):
    return users.create(
        provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname=pid,
        profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11",
    )


def test_course_bookmarks(stores):
    users, itineraries, bookmarks = stores
    owner, me, other = make_user(users, "owner"), make_user(users, "me"), make_user(users, "other")
    first = itineraries.create(owner.id, "정동 코스", None)
    second = itineraries.create(owner.id, "북촌 코스", None)

    bookmarks.add(me.id, first.id)
    bookmarks.add(me.id, first.id)  # 이미 찜했으면 그대로
    bookmarks.add(me.id, second.id)
    bookmarks.add(other.id, first.id)

    assert bookmarks.count(first.id) == 2
    assert bookmarks.count(second.id) == 1
    assert bookmarks.is_bookmarked(me.id, first.id)
    assert not bookmarks.is_bookmarked(owner.id, first.id)
    assert bookmarks.list_itinerary_ids(me.id) == [second.id, first.id]  # 최근에 찜한 것부터
    assert bookmarks.list_itinerary_ids(owner.id) == []

    bookmarks.remove(me.id, second.id)
    bookmarks.remove(me.id, second.id)  # 없으면 아무 일도 없음
    assert bookmarks.list_itinerary_ids(me.id) == [first.id]

    bookmarks.delete_user(me.id)
    assert bookmarks.list_itinerary_ids(me.id) == []
    assert bookmarks.count(first.id) == 1  # 다른 사람 찜은 그대로


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_deleting_course_or_user_removes_bookmarks(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(""))
    itineraries = PostgresItineraryRepository(clean_db)
    bookmarks = PostgresCourseBookmarkRepository(clean_db)
    owner, me = make_user(users, "owner"), make_user(users, "me")
    course = itineraries.create(owner.id, "지울 코스", None)
    keep = itineraries.create(owner.id, "남길 코스", None)
    bookmarks.add(me.id, course.id)
    bookmarks.add(me.id, keep.id)

    itineraries.delete(course.id)  # 코스를 지우면 그 찜도 사라짐
    assert bookmarks.list_itinerary_ids(me.id) == [keep.id]

    users.delete(me.id)  # 탈퇴하면 그 회원의 찜도 사라짐
    assert bookmarks.count(keep.id) == 0


def test_course_bookmark_counts_since(stores):
    users, itineraries, bookmarks = stores
    owner, me, other = make_user(users, "owner"), make_user(users, "me"), make_user(users, "other")
    first = itineraries.create(owner.id, "정동 코스", None)
    second = itineraries.create(owner.id, "북촌 코스", None)
    bookmarks.add(me.id, first.id)
    bookmarks.add(other.id, first.id)
    bookmarks.add(me.id, second.id)
    now = datetime.now(UTC)
    old = now - timedelta(days=3)  # 사흘 전 찜: 주간에는 들고 일간에는 빠짐
    if isinstance(bookmarks, CourseBookmarkRepository):
        bookmarks._items[(me.id, second.id)] = old
    else:
        with bookmarks.engine.begin() as conn:
            conn.execute(
                text("UPDATE course_bookmarks SET created_at = :w WHERE user_id = :u AND itinerary_id = :i"),
                {"w": old, "u": me.id, "i": second.id},
            )

    assert bookmarks.counts_since(now - timedelta(days=1)) == {first.id: 2}
    assert bookmarks.counts_since(now - timedelta(days=7)) == {first.id: 2, second.id: 1}
    assert bookmarks.counts() == {first.id: 2, second.id: 1}
