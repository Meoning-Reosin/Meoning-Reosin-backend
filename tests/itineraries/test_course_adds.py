"""코스 담긴 수 테스트 (#44): 추천 코스 담기(API 31)·공개 코스 따라 걷기(API 58) → 전체 코스 목록의 itinerary_count."""

from fastapi.testclient import TestClient

from app.itineraries.course_adds import CourseAddRepository
from app.main import app
from tests.public_courses.test_public_courses import client_for, env, new_itinerary, publish  # noqa: F401  env는 fixture

FEED = "/api/v1/course-feed"


def counts(**params):
    items = TestClient(app).get(FEED, params=params).json()["items"]
    return {(c["type"], c["course_id"]): c["itinerary_count"] for c in items}


def add_curated(client, course_id, itinerary_id=None):
    body = {"course_id": course_id} | ({"itinerary_id": itinerary_id} if itinerary_id else {})
    assert client.post("/api/v1/itineraries/courses", json=body).status_code == 201


def test_curated_course_count_is_people_not_clicks(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    add_curated(alice, 1)
    add_curated(alice, 1)  # 같은 사람이 다시 담아도 1
    add_curated(bob, 1, new_itinerary(bob, "내 일정", ()))  # 이미 있는 일정에 담아도 셈
    assert counts(type="curated") == {("curated", 1): 2, ("curated", 2): 0}


def test_public_course_copy_counts_except_owner(env):
    alice, bob, carol = client_for(env, "alice"), client_for(env, "bob"), client_for(env, "carol")
    course_id = new_itinerary(alice, "정동", (1, 10, 7))
    assert publish(alice, course_id).status_code == 200
    for client in (alice, bob, bob, carol):  # 만든 사람 복사는 빼고, bob은 한 번만
        assert client.post(f"/api/v1/public-courses/{course_id}/copy").status_code == 201
    assert counts(type="public") == {("public", course_id): 2}


def test_popular_sort_puts_most_added_first(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    add_curated(alice, 2)
    add_curated(bob, 2)
    first = TestClient(app).get(FEED, params={"size": 1}).json()["items"][0]
    assert (first["type"], first["course_id"], first["itinerary_count"]) == ("curated", 2, 2)


def test_account_deletion_removes_their_adds(env):
    alice = client_for(env, "alice")
    add_curated(alice, 1)
    assert counts(type="curated")[("curated", 1)] == 1
    assert alice.delete("/api/v1/users/me").status_code == 204
    assert counts(type="curated")[("curated", 1)] == 0


def test_memory_repository_counts_by_type():
    repo = CourseAddRepository()
    repo.record("curated", 1, 10, None)
    repo.record("public", 1, 10, 5)
    repo.record("curated", 1, 11, None)
    assert repo.counts("curated") == {1: 2} and repo.counts("public") == {1: 1}
    repo.delete_user(10)
    assert repo.counts("curated") == {1: 1} and repo.counts("public") == {}
