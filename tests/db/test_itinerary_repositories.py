"""일정 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py). 장소 1~10은 conftest가 넣어 둔다.
DB 버전이 돌려준 일정은 사본이라, 바뀐 뒤 모습은 get()으로 다시 꺼내서 확인한다 (service도 그렇게 쓴다).
"""

from datetime import UTC, date, datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.auth.repository import PostgresUserRepository, UserRepository
from app.core.token_cipher import TokenCipher
from app.itineraries.repository import ItineraryRepository, PostgresItineraryRepository


@pytest.fixture(params=["memory", "db"])
def stores(request):
    """(회원 저장소, 일정 저장소). DB 쪽은 일정이 회원을 가리키므로 둘 다 DB."""
    if request.param == "memory":
        return UserRepository(), ItineraryRepository()
    engine = request.getfixturevalue("clean_db")
    return PostgresUserRepository(engine, TokenCipher(Fernet.generate_key().decode())), PostgresItineraryRepository(engine)


def make_user(users, pid="g-1"):
    return users.create(
        provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname="산책자",
        profile_image_url=None, language="ko", consents={"terms": True, "privacy": True}, terms_version="2026-11",
    )


def place_ids(repo, itinerary_id):
    return [item.place_id for item in repo.get(itinerary_id).items]


def test_create_get_update(stores):
    users, repo = stores
    me = make_user(users)
    it = repo.create(me.id, "정동 산책", date(2026, 12, 20))
    assert (it.owner_id, it.title, it.travel_date, it.items, it.is_public) == (me.id, "정동 산책", date(2026, 12, 20), [], False)
    assert it.published_at is None and it.created_at is not None

    updated = repo.update(it.id, title="종로 산책", travel_date=None)
    assert (updated.title, updated.travel_date) == ("종로 산책", None)
    assert updated.updated_at >= it.updated_at
    assert repo.get(it.id).title == "종로 산책"
    assert repo.get(999_999) is None


def test_end_date(stores):
    users, repo = stores
    it = repo.create(make_user(users).id, "부산 여행", date(2026, 12, 20), date(2026, 12, 22))
    assert (it.travel_date, it.end_date) == (date(2026, 12, 20), date(2026, 12, 22))
    assert repo.create(make_user(users, "g-2").id, "하루", date(2026, 12, 20)).end_date is None
    repo.update(it.id, end_date=None)
    assert repo.get(it.id).end_date is None
    repo.update(it.id, end_date=date(2026, 12, 21))
    assert repo.get(it.id).end_date == date(2026, 12, 21)


def test_thumbnail_place(stores):
    users, repo = stores
    it = repo.create(make_user(users).id, "대표 사진", None)
    assert it.thumbnail_place_id is None
    repo.update(it.id, thumbnail_place_id=3)
    assert repo.get(it.id).thumbnail_place_id == 3
    repo.update(it.id, thumbnail_place_id=None)
    assert repo.get(it.id).thumbnail_place_id is None


def test_publish_fields(stores):
    users, repo = stores
    it = repo.create(make_user(users).id, "공개할 일정", None)
    when = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    repo.update(it.id, is_public=True, published_at=when)
    assert [c.id for c in repo.list_public()] == [it.id]
    assert repo.get(it.id).published_at == when
    repo.update(it.id, is_public=False)
    assert repo.list_public() == []
    assert repo.get(it.id).published_at == when  # 비공개로 바꿔도 공개 시각은 남음


def test_list_owned_recent_first(stores):
    users, repo = stores
    me, other = make_user(users), make_user(users, "g-2")
    first = repo.create(me.id, "첫째", None)
    second = repo.create(me.id, "둘째", None)
    repo.create(other.id, "남의 일정", None)
    assert [i.id for i in repo.list_owned(me.id)] == [second.id, first.id]
    repo.add_item(first.id, 1, None)  # 항목이 바뀌면 최근 일정이 된다
    assert [i.id for i in repo.list_owned(me.id)] == [first.id, second.id]


def test_items_add_update_move_remove(stores):
    users, repo = stores
    it = repo.create(make_user(users).id, "순서 시험", None)
    a = repo.add_item(it.id, 1, "첫 장소")
    b = repo.add_item(it.id, 2, None)
    c = repo.add_item(it.id, 3, None)
    assert (a.place_id, a.memo, a.visited_at, a.itinerary_id) == (1, "첫 장소", None, it.id)
    assert place_ids(repo, it.id) == [1, 2, 3]

    when = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    repo.update_item(it.id, b.id, memo="메모", visited_at=when)
    got = repo.get_item(it.id, b.id)
    assert (got.memo, got.visited_at) == ("메모", when)
    assert repo.get_item(it.id, 999_999) is None

    repo.move_item(it.id, c.id, 0)  # 3을 맨 앞으로
    assert place_ids(repo, it.id) == [3, 1, 2]
    repo.move_item(it.id, c.id, 2)  # 다시 맨 뒤로
    assert place_ids(repo, it.id) == [1, 2, 3]

    repo.remove_item(it.id, a.id)  # 맨 앞을 빼면 나머지가 당겨진다
    assert place_ids(repo, it.id) == [2, 3]
    d = repo.add_item(it.id, 4, None)  # 뺀 뒤에 담아도 맨 뒤
    assert place_ids(repo, it.id) == [2, 3, 4]
    repo.move_item(it.id, d.id, 1)
    assert place_ids(repo, it.id) == [2, 4, 3]


def test_delete_and_delete_owned_by(stores):
    users, repo = stores
    me, other = make_user(users), make_user(users, "g-2")
    keep = repo.create(other.id, "남의 일정", None)
    gone = repo.create(me.id, "지울 일정", None)
    item = repo.add_item(gone.id, 1, None)
    repo.delete(gone.id)
    assert repo.get(gone.id) is None
    assert repo.get_item(gone.id, item.id) is None

    repo.create(me.id, "하나", None)
    repo.create(me.id, "둘", None)
    repo.delete_owned_by(me.id)
    assert repo.list_owned(me.id) == []
    assert repo.get(keep.id) is not None


def test_count_itineraries_by_place(stores):
    users, repo = stores
    me, other = make_user(users), make_user(users, "g-2")
    first = repo.create(me.id, "정동 산책", None)
    second = repo.create(other.id, "종로 산책", None)
    repo.create(me.id, "빈 일정", None)
    for place_id in (1, 3, 1):  # 한 일정에 두 번 담아도 1로 센다
        repo.add_item(first.id, place_id, None)
    repo.add_item(second.id, 1, None)

    assert repo.count_itineraries_by_place() == {1: 2, 3: 1}
    repo.delete(second.id)
    assert repo.count_itineraries_by_place() == {1: 1, 3: 1}


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_visit_order_column_stays_1_to_n(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(""))
    repo = PostgresItineraryRepository(clean_db)
    it = repo.create(make_user(users).id, "순서 칸", None)
    items = [repo.add_item(it.id, p, None) for p in (1, 2, 3, 4)]
    repo.move_item(it.id, items[3].id, 0)
    repo.remove_item(it.id, items[1].id)
    with clean_db.connect() as conn:
        orders = conn.execute(
            text("SELECT place_id, visit_order FROM itinerary_items WHERE itinerary_id = :id ORDER BY visit_order"),
            {"id": it.id},
        ).all()
    assert [tuple(r) for r in orders] == [(4, 1), (1, 2), (3, 3)]


def test_db_deleting_owner_removes_itineraries(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(""))
    repo = PostgresItineraryRepository(clean_db)
    me = make_user(users)
    it = repo.create(me.id, "탈퇴하면 사라짐", None)
    repo.add_item(it.id, 1, None)
    users.delete(me.id)
    assert repo.get(it.id) is None


@pytest.fixture(params=["memory", "db"])
def add_stores(request):
    from app.itineraries.course_adds import CourseAddRepository, PostgresCourseAddRepository

    if request.param == "memory":
        return UserRepository(), ItineraryRepository(), CourseAddRepository()
    engine = request.getfixturevalue("clean_db")
    users = PostgresUserRepository(engine, TokenCipher(Fernet.generate_key().decode()))
    return users, PostgresItineraryRepository(engine), PostgresCourseAddRepository(engine)


def test_course_adds(add_stores):
    users, repo, adds = add_stores
    a, b = make_user(users, "g-a"), make_user(users, "g-b")
    it = repo.create(a.id, "담은 일정", None)
    adds.record("curated", 1, a.id, it.id)
    adds.record("curated", 1, a.id, it.id)  # 같은 사람은 한 번
    adds.record("curated", 1, b.id, None)
    adds.record("public", 7, b.id, None)
    assert adds.counts("curated") == {1: 2} and adds.counts("public") == {7: 1}
    repo.delete(it.id)  # 일정을 지워도 기록은 남음
    assert adds.counts("curated") == {1: 2}
    adds.delete_user(b.id)
    assert adds.counts("curated") == {1: 1} and adds.counts("public") == {}
