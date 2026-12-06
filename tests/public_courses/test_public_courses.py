"""공개 코스 API 테스트 (명세서 44, 45, 53~58번).

테스트마다 회원·일정·공개 코스 찜 저장소를 새로 만들어 끼운다. 관광지는 진짜 데이터 파일을 쓴다.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.repository import UserRepository, get_user_repository
from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.itineraries.course_adds import CourseAddRepository, get_course_add_repository
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.main import app
from app.public_courses.repository import CourseBookmarkRepository, get_course_bookmark_repository

ITN = "/api/v1/itineraries"
PUB = "/api/v1/public-courses"


@pytest.fixture
def env():
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234")
    users, itineraries, course_bookmarks = UserRepository(), ItineraryRepository(), CourseBookmarkRepository()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_repository] = lambda: users
    place_bookmarks = BookmarkRepository()
    app.dependency_overrides[get_bookmark_repository] = lambda: place_bookmarks
    app.dependency_overrides[get_itinerary_repository] = lambda: itineraries
    app.dependency_overrides[get_course_bookmark_repository] = lambda: course_bookmarks
    course_adds = CourseAddRepository()
    app.dependency_overrides[get_course_add_repository] = lambda: course_adds  # 담긴 수가 테스트끼리 섞이지 않게
    yield SimpleNamespace(settings=settings, users=users, itineraries=itineraries, course_bookmarks=course_bookmarks)
    app.dependency_overrides.clear()


def client_for(env, sub: str = "alice") -> TestClient:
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


def new_itinerary(client: TestClient, title: str = "정동 산책", place_ids=(1, 10, 7)) -> int:
    itinerary_id = client.post(ITN, json={"title": title}).json()["itinerary_id"]
    for place_id in place_ids:
        assert client.post(f"{ITN}/items", json={"itinerary_id": itinerary_id, "place_id": place_id}).status_code == 201
    return itinerary_id


def publish(client: TestClient, itinerary_id: int):
    return client.put(f"{ITN}/{itinerary_id}/publication")


def ids(response) -> list[int]:
    return [c["course_id"] for c in response.json()["items"]]


# ---------------------------------------------------------------- 44·45. 공개 / 비공개


def test_publish_and_unpublish(env):
    alice = client_for(env)
    itinerary_id = new_itinerary(alice)

    r = publish(alice, itinerary_id)
    assert r.status_code == 200
    body = r.json()
    assert body["course_id"] == itinerary_id
    assert body["author"]["nickname"] == "alice"
    assert body["is_mine"] is True
    assert [p["place_id"] for p in body["places"]] == [1, 10, 7]
    assert body["places"][0]["walk_minutes_from_previous"] is None
    assert body["total_minutes"] == body["total_visit_minutes"] + body["total_walk_minutes"]
    assert "memo" not in body["places"][0]  # 만든 사람의 메모는 공개하지 않는다
    assert alice.get(f"{ITN}/{itinerary_id}").json()["is_public"] is True

    # 다시 공개해도 공개 시각은 그대로
    assert publish(alice, itinerary_id).json()["published_at"] == body["published_at"]

    assert alice.delete(f"{ITN}/{itinerary_id}/publication").status_code == 204
    assert alice.get(f"{ITN}/{itinerary_id}").json()["is_public"] is False
    assert TestClient(app).get(f"{PUB}/{itinerary_id}").status_code == 404
    assert alice.delete(f"{ITN}/{itinerary_id}/publication").status_code == 204  # 이미 비공개여도 204


def test_publish_rules(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    empty = new_itinerary(alice, place_ids=())
    r = publish(alice, empty)
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "EMPTY_ITINERARY")

    itinerary_id = new_itinerary(alice)
    assert publish(bob, itinerary_id).json()["detail"]["code"] == "FORBIDDEN"
    assert bob.delete(f"{ITN}/{itinerary_id}/publication").status_code == 403
    assert publish(alice, 999).json()["detail"]["code"] == "ITINERARY_NOT_FOUND"
    assert TestClient(app).put(f"{ITN}/{itinerary_id}/publication").status_code == 401


def test_editing_itinerary_changes_public_course(env):
    """Q-39: 공개 코스는 일정에 표시만 한 것이라, 일정을 고치면 바로 바뀐다."""
    alice = client_for(env)
    itinerary_id = new_itinerary(alice)
    publish(alice, itinerary_id)
    alice.patch(f"{ITN}/{itinerary_id}", json={"title": "새 이름"})
    alice.post(f"{ITN}/items", json={"itinerary_id": itinerary_id, "place_id": 6})
    body = TestClient(app).get(f"{PUB}/{itinerary_id}").json()
    assert body["title"] == "새 이름"
    assert [p["place_id"] for p in body["places"]] == [1, 10, 7, 6]


# ---------------------------------------------------------------- 53·54. 목록 / 상세


def test_list_sorted_by_bookmarks_then_recent(env):
    alice, bob, carol = client_for(env, "alice"), client_for(env, "bob"), client_for(env, "carol")
    first = new_itinerary(alice, "첫 코스")
    second = new_itinerary(bob, "둘째 코스")
    private = new_itinerary(carol, "비공개")
    publish(alice, first)
    publish(bob, second)

    guest = TestClient(app)
    r = guest.get(PUB)
    assert r.status_code == 200
    assert ids(r) == [second, first]  # 찜이 같으면 최근에 공개한 순
    assert private not in ids(r)
    card = r.json()["items"][0]
    assert card["author"]["nickname"] == "bob"
    assert card["place_count"] == 3
    assert card["place_names"] == ["환구단", "구세군 중앙회관", "배재학당 역사박물관"]
    assert card["thumbnail_url"] == "/api/v1/media/places/1.jpg"
    assert (card["is_bookmarked"], card["is_mine"]) == (False, False)

    carol.put(f"{PUB}/{first}/bookmark")
    assert ids(guest.get(PUB)) == [first, second]  # 찜이 많은 순
    assert guest.get(PUB, params={"size": 1}).json()["total"] == 2


def test_detail_for_guest_and_owner(env):
    alice = client_for(env)
    itinerary_id = new_itinerary(alice)
    publish(alice, itinerary_id)
    assert TestClient(app).get(f"{PUB}/{itinerary_id}").json()["is_mine"] is False
    assert alice.get(f"{PUB}/{itinerary_id}").json()["is_mine"] is True
    assert TestClient(app).get(f"{PUB}/999").json()["detail"]["code"] == "PUBLIC_COURSE_NOT_FOUND"


def test_english_place_names(env):
    alice = client_for(env)
    itinerary_id = new_itinerary(alice)
    publish(alice, itinerary_id)
    body = TestClient(app).get(f"{PUB}/{itinerary_id}", headers={"Accept-Language": "en"}).json()
    assert body["places"][0]["name"] == "Hwangudan"


# ---------------------------------------------------------------- 55~57. 찜


def test_bookmark_flow(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    itinerary_id = new_itinerary(alice)
    publish(alice, itinerary_id)

    r = bob.put(f"{PUB}/{itinerary_id}/bookmark")
    assert r.status_code == 200
    assert r.json() == {"course_id": itinerary_id, "bookmark_count": 1, "is_bookmarked": True}
    assert bob.put(f"{PUB}/{itinerary_id}/bookmark").json()["bookmark_count"] == 1  # 두 번 눌러도 1
    assert bob.get(f"{PUB}/{itinerary_id}").json()["is_bookmarked"] is True
    assert ids(bob.get("/api/v1/bookmarks/courses")) == [itinerary_id]

    # 비공개로 바꾸면 찜 목록에서 빠지고, 다시 공개하면 돌아온다
    alice.delete(f"{ITN}/{itinerary_id}/publication")
    assert ids(bob.get("/api/v1/bookmarks/courses")) == []
    assert bob.put(f"{PUB}/{itinerary_id}/bookmark").status_code == 404
    publish(alice, itinerary_id)
    assert bob.get(f"{PUB}/{itinerary_id}").json()["bookmark_count"] == 1

    assert bob.delete(f"{PUB}/{itinerary_id}/bookmark").status_code == 204
    assert bob.delete(f"{PUB}/{itinerary_id}/bookmark").status_code == 204
    assert bob.get("/api/v1/bookmarks/courses").json()["total"] == 0


def test_bookmark_login_required(env):
    guest = TestClient(app)
    assert guest.put(f"{PUB}/1/bookmark").status_code == 401
    assert guest.get("/api/v1/bookmarks/courses").status_code == 401
    assert guest.post(f"{PUB}/1/copy").status_code == 401


def test_place_bookmarks_still_work(env):
    """/bookmarks/courses 를 더했어도 장소 찜(20~22)은 그대로."""
    alice = client_for(env)
    assert alice.post("/api/v1/bookmarks", json={"place_id": 1}).status_code == 201
    assert alice.get("/api/v1/bookmarks").json()["total"] == 1


# ---------------------------------------------------------------- 58. 따라 걷기


def test_copy_makes_independent_itinerary(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    course_id = new_itinerary(alice, "정동 한 바퀴")
    publish(alice, course_id)

    r = bob.post(f"{PUB}/{course_id}/copy")
    assert r.status_code == 201
    copied = r.json()["itinerary_id"]
    assert r.json()["added_count"] == 3
    mine = bob.get(f"{ITN}/{copied}").json()
    assert mine["title"] == "정동 한 바퀴"
    assert mine["is_public"] is False
    assert [i["place"]["place_id"] for i in mine["items"]] == [1, 10, 7]

    # 원래 코스를 고쳐도 복사본은 그대로
    alice.post(f"{ITN}/items", json={"itinerary_id": course_id, "place_id": 6})
    assert bob.get(f"{ITN}/{copied}").json()["item_count"] == 3


# ---------------------------------------------------------------- 탈퇴


def test_account_deletion_removes_courses_and_course_bookmarks(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    alice_course = new_itinerary(alice)
    bob_course = new_itinerary(bob, "밥 코스")
    publish(alice, alice_course)
    publish(bob, bob_course)
    alice.put(f"{PUB}/{bob_course}/bookmark")

    assert alice.delete("/api/v1/users/me").status_code == 204
    guest = TestClient(app)
    assert ids(guest.get(PUB)) == [bob_course]
    assert guest.get(f"{PUB}/{bob_course}").json()["bookmark_count"] == 0


# ---------------------------------------------------------------- 53. 기간별 인기 순위 (홈 TOP 10)


def _backdate(env, user_id: int, course_id: int, days: float):
    """공개 코스 찜 시각을 과거로 돌린다."""
    env.course_bookmarks._items[(user_id, course_id)] -= timedelta(days=days)


def test_period_ranking(env):
    alice, bob, carol = client_for(env), client_for(env, "bob"), client_for(env, "carol")
    old_hit = new_itinerary(alice, "옛날 인기")  # 찜 3개, 모두 열흘 전
    weekly = new_itinerary(alice, "이번 주")  # 찜 2개, 사흘 전
    today = new_itinerary(alice, "오늘")  # 찜 1개, 방금
    for course_id in (old_hit, weekly, today):
        assert publish(alice, course_id).status_code == 200
    for who in (alice, bob, carol):
        who.put(f"{PUB}/{old_hit}/bookmark")
        _backdate(env, who.user_id, old_hit, 10)
    for who in (bob, carol):
        who.put(f"{PUB}/{weekly}/bookmark")
        _backdate(env, who.user_id, weekly, 3)
    bob.put(f"{PUB}/{today}/bookmark")

    plain = alice.get(PUB).json()
    assert ids_of(plain) == [old_hit, weekly, today]  # 기간 없이: 전체 찜 순 (그대로)
    assert plain["ranking_period"] is None
    assert {c["period_bookmark_count"] for c in plain["items"]} == {None}

    daily = alice.get(PUB, params={"period": "daily"}).json()
    assert daily["ranking_period"] == "daily"
    assert [(c["course_id"], c["period_bookmark_count"]) for c in daily["items"]] == [
        (today, 1), (old_hit, 0), (weekly, 0)]  # 같은 0이면 전체 찜 순
    assert daily["items"][1]["bookmark_count"] == 3  # 전체 찜 수는 그대로 따로

    weekly_r = alice.get(PUB, params={"period": "weekly"}).json()
    assert [(c["course_id"], c["period_bookmark_count"]) for c in weekly_r["items"]] == [
        (weekly, 2), (today, 1), (old_hit, 0)]

    monthly = alice.get(PUB, params={"period": "monthly"}).json()
    assert [(c["course_id"], c["period_bookmark_count"]) for c in monthly["items"]] == [
        (old_hit, 3), (weekly, 2), (today, 1)]

    assert alice.get(PUB, params={"period": "yearly"}).status_code == 422


def ids_of(body) -> list[int]:
    return [c["course_id"] for c in body["items"]]


def test_period_ranking_paging_and_bookmarked_list(env):
    alice, bob = client_for(env), client_for(env, "bob")
    courses = [new_itinerary(alice, f"코스 {n}") for n in range(3)]
    for course_id in courses:
        publish(alice, course_id)
    bob.put(f"{PUB}/{courses[2]}/bookmark")

    page1 = alice.get(PUB, params={"period": "weekly", "size": 2}).json()
    page2 = alice.get(PUB, params={"period": "weekly", "size": 2, "page": 2}).json()
    assert ids_of(page1)[0] == courses[2] and page1["total"] == 3
    assert len(ids_of(page1) + ids_of(page2)) == 3

    mine = bob.get("/api/v1/bookmarks/courses").json()  # 57. 찜한 공개 코스: 기간 값 없음
    assert mine["ranking_period"] is None
    assert mine["items"][0]["period_bookmark_count"] is None


def test_course_lists_read_authors_at_once(env, monkeypatch):
    """공개 코스 목록·코스 피드는 작성자를 코스마다 묻지 않고 한 번에 받는다."""
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    for client, title in [(alice, "정동"), (alice, "북촌"), (bob, "서촌")]:
        assert publish(client, new_itinerary(client, title)).status_code == 200

    def one_by_one(user_id):
        raise AssertionError("목록에서 회원을 하나씩 읽으면 안 된다")

    monkeypatch.setattr(env.users, "get", one_by_one)
    asked = []
    profiles = env.users.profiles


    def counted(ids):
        ids = list(ids)
        asked.append(sorted(set(ids)))
        return profiles(ids)

    monkeypatch.setattr(env.users, "profiles", counted)
    anonymous = TestClient(app)
    listed = anonymous.get("/api/v1/public-courses").json()["items"]
    assert sorted(c["author"]["nickname"] for c in listed) == ["alice", "alice", "bob"]
    feed = anonymous.get("/api/v1/course-feed", params={"type": "public"}).json()["items"]
    assert sorted(c["author"]["name"] for c in feed) == ["alice", "alice", "bob"]
    assert len(asked) == 2 and asked[0] == asked[1] == sorted([alice.user_id, bob.user_id])
