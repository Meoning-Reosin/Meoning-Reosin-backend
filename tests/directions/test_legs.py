"""장소 사이 도보 구간 (app/directions/legs.py)과, 그 값을 쓰는 일정·코스 화면 API 테스트.

TMAP은 가짜(FakeTmap)로 바꿔 끼운다: 직선거리 × 2를 걷는 거리로, 1m = 1초로 답한다.
"""

import time

import pytest
from fastapi.testclient import TestClient

from app.core.geo import distance_m
from app.directions.legs import LONG_WALK_MINUTES, LegFinder, estimate_leg, get_leg_finder
from app.external.tmap import WalkPath
from app.main import app
from app.places.repository import PlaceRepository
from tests.public_courses.test_public_courses import client_for, env, new_itinerary, publish  # noqa: F401  env는 fixture

PLACES = PlaceRepository.from_file()


class FakeTmap:
    enabled = True

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self.fail = fail

    def walk(self, start, end, start_name="", end_name=""):
        self.calls.append((start, end))
        if self.fail:
            return None
        meters = distance_m(*start, *end) * 2
        return WalkPath(distance_m=meters, seconds=meters, path=(start, end))


def place(pid):
    return PLACES.get_place(pid)


# ---------------------------------------------------------------- LegFinder


def test_without_tmap_uses_estimate():
    leg = LegFinder().leg(place(1), place(2))
    assert leg == estimate_leg(place(1), place(2))
    assert leg.source == "estimate"


def test_tmap_value_is_used_and_remembered():
    tmap = FakeTmap()
    finder = LegFinder(tmap)

    first = finder.leg(place(1), place(2))
    again = finder.leg(place(1), place(2))

    meters = distance_m(place(1).lat, place(1).lng, place(2).lat, place(2).lng) * 2
    assert first.source == "tmap" and first.distance_m == meters
    assert first.walk_minutes == -(-meters // 60)  # 1m = 1초, 분은 올림
    assert again == first and len(tmap.calls) == 1  # 같은 구간은 다시 묻지 않는다


def test_tmap_failure_falls_back_to_estimate():
    leg = LegFinder(FakeTmap(fail=True)).leg(place(1), place(2))
    assert leg.source == "estimate"


def test_transit_recommended_when_walk_is_long():
    finder = LegFinder(FakeTmap())
    legs = [finder.leg(place(a), place(b)) for a in (1, 2, 3) for b in range(1, 35) if a != b and place(b)]
    assert all(leg.transit_recommended == (leg.walk_minutes >= LONG_WALK_MINUTES) for leg in legs)
    assert any(leg.transit_recommended for leg in legs) and any(not leg.transit_recommended for leg in legs)


def test_list_mode_answers_estimate_then_fills_in_background():
    tmap = FakeTmap()
    finder = LegFinder(tmap)

    first = finder.leg(place(1), place(2), wait=False)
    assert first.source == "estimate"
    for _ in range(100):  # 뒤에서 TMAP을 불러 둘 때까지 잠깐 기다린다
        if finder.leg(place(1), place(2), wait=False).source == "tmap":
            break
        time.sleep(0.01)
    assert finder.leg(place(1), place(2), wait=False).source == "tmap"
    assert len(tmap.calls) == 1


# ---------------------------------------------------------------- 화면 API


@pytest.fixture
def tmap(env):
    fake = FakeTmap()
    app.dependency_overrides[get_leg_finder] = lambda: LegFinder(fake)
    return fake


def test_itinerary_detail_uses_tmap_legs(env, tmap):
    alice = client_for(env)
    itinerary_id = new_itinerary(alice, "정동 산책", (1, 10, 7))

    body = alice.get(f"/api/v1/itineraries/{itinerary_id}").json()

    first, second, third = body["items"]
    assert first["walk_source_from_previous"] is None and first["transit_recommended"] is False
    assert second["walk_source_from_previous"] == "tmap" and third["walk_source_from_previous"] == "tmap"
    expected = distance_m(place(1).lat, place(1).lng, place(10).lat, place(10).lng) * 2
    assert second["distance_m_from_previous"] == expected
    assert body["route_source"] == "tmap"
    assert body["total_walk_minutes"] == second["walk_minutes_from_previous"] + third["walk_minutes_from_previous"]
    assert body["total_distance_m"] == second["distance_m_from_previous"] + third["distance_m_from_previous"]


def test_curated_and_public_course_detail_use_same_legs(env, tmap):
    alice = client_for(env)
    curated = alice.get("/api/v1/courses/1").json()
    place_ids = [p["place_id"] for p in curated["places"]]
    course_id = new_itinerary(alice, "같은 동선", place_ids)
    assert publish(alice, course_id).status_code == 200

    public = alice.get(f"/api/v1/public-courses/{course_id}").json()
    itinerary = alice.get(f"/api/v1/itineraries/{course_id}").json()

    def minutes(stops):
        return [s["walk_minutes_from_previous"] for s in stops]

    assert minutes(curated["places"]) == minutes(public["places"]) == minutes(itinerary["items"])
    assert curated["route_source"] == public["route_source"] == "tmap"
    assert curated["total_distance_m"] == public["total_distance_m"] == itinerary["total_distance_m"]


def test_course_feed_reports_route_source(env, tmap):
    client = TestClient(app)
    cards = client.get("/api/v1/course-feed", params={"type": "curated"}).json()["items"]
    assert {c["route_source"] for c in cards} <= {"tmap", "estimate"}
    assert all(c["total_minutes"] == c["total_visit_minutes"] + c["total_walk_minutes"] for c in cards)


def test_long_legs_carry_naver_transit_links(env, tmap):
    alice = client_for(env)
    curated = alice.get("/api/v1/courses/1").json()
    course_id = new_itinerary(alice, "먼 구간", [p["place_id"] for p in curated["places"]])
    assert publish(alice, course_id).status_code == 200
    public = alice.get(f"/api/v1/public-courses/{course_id}").json()
    itinerary = alice.get(f"/api/v1/itineraries/{course_id}").json()

    for stops in (curated["places"], public["places"], [i | i["place"] for i in itinerary["items"]]):
        assert any(s["transit_recommended"] for s in stops)  # 가짜 TMAP은 거리 ×2라 먼 구간이 생김
        for prev, stop in zip([None, *stops], stops):
            links = stop["transit_links"]
            assert (links is not None) == stop["transit_recommended"]
            if links:
                a, b = place(prev["place_id"]), place(stop["place_id"])
                assert links["naver_app"].startswith(f"nmap://route/public?slat={a.lat}&slng={a.lng}&sname=")
                assert f"dlat={b.lat}&dlng={b.lng}" in links["naver_app"]
                assert links["naver"].startswith("https://map.naver.com/p/search/")


def test_naver_app_route_encodes_names():
    from app.directions.map_links import naver_app_route

    url = naver_app_route((37.1, 127.1), "시청 앞", (37.2, 127.2), "덕수궁&정동", "public")
    assert url.startswith("nmap://route/public?slat=37.1&slng=127.1&sname=%EC%8B%9C%EC%B2%AD%20%EC%95%9E&")
    assert "dname=%EB%8D%95%EC%88%98%EA%B6%81%26%EC%A0%95%EB%8F%99" in url
