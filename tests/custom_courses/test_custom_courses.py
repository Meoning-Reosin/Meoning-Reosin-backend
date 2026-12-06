"""맞춤코스 API 테스트 (GET /api/v1/custom-courses). 관광지는 진짜 데이터 파일, TMAP은 쓰지 않음(어림값).

맞춤코스는 확장안이라 app/main.py에 연결하지 않는다. 코드가 깨지지 않았는지 계속 확인하려고
주소를 부르는 테스트만 그 테스트 동안 router를 잠깐 붙였다가 뗀다 (plugged fixture).
"""

import pytest
from fastapi.testclient import TestClient

from app.core.geo import distance_m
from app.custom_courses.builder import ADD_RADIUS_M, MAX_ADDED, MAX_PLACES, pick_places, walking_order
from app.custom_courses.router import router as custom_courses_router
from app.directions.legs import LegFinder, get_leg_finder
from app.main import app
from app.places.repository import get_place_repository
from tests.public_courses.test_public_courses import client_for, env  # noqa: F401  env는 fixture

URL = "/api/v1/custom-courses"


@pytest.fixture
def plugged():
    """이 테스트 동안만 맞춤코스 router를 앱에 붙인다."""
    before = len(app.router.routes)
    app.include_router(custom_courses_router)
    app.openapi_schema = None
    yield
    del app.router.routes[before:]
    app.openapi_schema = None


@pytest.fixture
def no_tmap(env, plugged):  # noqa: F811
    app.dependency_overrides[get_leg_finder] = lambda: LegFinder()  # TMAP 없이 어림값
    return env


def bookmark(client, *place_ids):
    for pid in place_ids:
        assert client.post("/api/v1/bookmarks", json={"place_id": pid}).status_code in (200, 201)


def places():
    return get_place_repository()


def test_not_connected_in_app():
    # 확장안: 배포 앱에는 주소가 없다 (API 문서에도 안 보임)
    assert TestClient(app).get(URL).status_code == 404
    assert URL not in app.openapi()["paths"]


def test_requires_login(plugged):
    assert TestClient(app).get(URL).status_code == 401


def test_no_bookmarks_asks_for_bookmarks(no_tmap):
    body = client_for(no_tmap).get(URL).json()
    assert body == {"status": "need_bookmarks", "bookmark_count": 0, "engine": "rule", "courses": []}


def test_course_from_bookmarks_plus_nearby(no_tmap):
    alice = client_for(no_tmap)
    bookmark(alice, 1, 10, 7)

    body = alice.get(URL).json()

    assert (body["status"], body["bookmark_count"], body["engine"]) == ("ok", 3, "rule")
    [course] = body["courses"]
    stops = course["places"]
    ids = [s["place_id"] for s in stops]
    assert {1, 10, 7} <= set(ids) and len(ids) == len(set(ids))
    added = [s for s in stops if not s["from_bookmarks"]]
    assert len(added) == course["added_place_count"] <= MAX_ADDED
    assert course["place_count"] == len(stops)
    assert [s["order"] for s in stops] == list(range(1, len(stops) + 1))
    assert stops[0]["walk_minutes_from_previous"] is None
    assert course["total_minutes"] == course["total_visit_minutes"] + course["total_walk_minutes"]
    assert course["total_walk_minutes"] == sum(s["walk_minutes_from_previous"] or 0 for s in stops)
    assert course["route_source"] == "estimate"  # TMAP 없음
    assert course["title"] == "내 찜으로 만든 코스"
    assert alice.get(URL, headers={"Accept-Language": "en"}).json()["courses"][0]["title"].startswith("A course")


def test_added_places_are_near_a_bookmark():
    repo = places()
    bookmarked = [repo.get_place(1)]
    chosen, added = pick_places(bookmarked, repo.list_places())
    assert chosen[0].id == 1 and len(added) <= MAX_ADDED
    for p in chosen[1:]:
        assert p.id in added
        assert distance_m(p.lat, p.lng, chosen[0].lat, chosen[0].lng) <= ADD_RADIUS_M


def test_many_bookmarks_keep_recent_ones_and_add_nothing():
    repo = places()
    all_places = repo.list_places()
    assert len(all_places) > MAX_PLACES
    chosen, added = pick_places(all_places[: MAX_PLACES + 2], all_places)
    assert [p.id for p in chosen] == [p.id for p in all_places[:MAX_PLACES]] and added == set()


def test_walking_order_is_shortest_nearest_neighbour():
    repo = places()
    stops = [repo.get_place(i) for i in (1, 10, 7, 2)]
    ordered = walking_order(stops)

    def total(seq):
        return sum(distance_m(a.lat, a.lng, b.lat, b.lng) for a, b in zip(seq, seq[1:]))

    assert sorted(p.id for p in ordered) == [1, 2, 7, 10]
    assert total(ordered) <= total(stops)
