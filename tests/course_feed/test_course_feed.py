"""전체 코스 목록 API 테스트 (추천 코스 + 공개 코스).

공개 코스 테스트의 저장소 갈아 끼우기와 도우미를 그대로 쓴다. 관광지·추천 코스는 진짜 데이터 파일(추천 코스 2개).
"""

from fastapi.testclient import TestClient

from app.course_feed.service import OFFICIAL_AUTHOR
from app.main import app
from tests.public_courses.test_public_courses import client_for, env, new_itinerary, publish  # noqa: F401  env는 fixture

FEED = "/api/v1/course-feed"


def keys(response) -> list[tuple[str, int]]:
    return [(c["type"], c["course_id"]) for c in response.json()["items"]]


def publish_course(client, title, place_ids) -> int:
    itinerary_id = new_itinerary(client, title, place_ids)
    assert publish(client, itinerary_id).status_code == 200
    return itinerary_id


def test_feed_mixes_curated_and_public_with_author(env):
    alice = client_for(env)
    course_id = publish_course(alice, "정동 산책", (1, 10, 7))

    response = TestClient(app).get(FEED)  # 로그인 없이

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3 and body["sort"] == "popular"
    cards = {(c["type"], c["course_id"]): c for c in body["items"]}
    curated = cards[("curated", 1)]
    assert curated["author"] == {"name": OFFICIAL_AUTHOR, "is_official": True, "user_id": None, "profile_image_url": None}
    assert curated["bookmark_count"] is None and curated["published_at"] is None
    public = cards[("public", course_id)]
    assert public["author"]["name"] == "alice" and public["author"]["is_official"] is False
    assert public["author"]["user_id"] == alice.user_id
    assert public["place_count"] == 3 and public["subtitle"] is None
    assert public["thumbnail_url"] is not None  # 첫 장소 사진
    for card in body["items"]:
        assert card["total_minutes"] == card["total_visit_minutes"] + card["total_walk_minutes"]
        assert card["itinerary_count"] is None  # 담긴 수는 아직 집계하지 않음


def test_type_filter(env):
    alice = client_for(env)
    course_id = publish_course(alice, "정동 산책", (1, 10, 7))

    assert keys(alice.get(FEED, params={"type": "curated"})) == [("curated", 1), ("curated", 2)]
    assert keys(alice.get(FEED, params={"type": "public"})) == [("public", course_id)]


def test_popular_puts_bookmarked_public_first(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    liked = publish_course(alice, "찜 받은 코스", (1, 10))
    plain = publish_course(alice, "찜 없는 코스", (2, 3))
    assert bob.put(f"/api/v1/public-courses/{liked}/bookmark").status_code == 200

    response = bob.get(FEED)

    # 찜 수 → 추천 코스 먼저 → 최근 공개 순
    assert keys(response) == [("public", liked), ("curated", 1), ("curated", 2), ("public", plain)]
    first = response.json()["items"][0]
    assert first["bookmark_count"] == 1 and first["is_bookmarked"] is True


def test_walk_time_and_distance_sorts_are_ascending(env):
    alice = client_for(env)
    publish_course(alice, "가까운 두 곳", (1, 2))
    publish_course(alice, "먼 세 곳", (1, 10, 7))

    for sort, field in (("walk_time", "total_walk_minutes"), ("distance", "total_distance_m")):
        items = alice.get(FEED, params={"sort": sort}).json()["items"]
        values = [c[field] for c in items]
        assert values == sorted(values), sort


def test_latest_puts_newest_public_first_and_curated_last(env):
    alice = client_for(env)
    older = publish_course(alice, "먼저 공개", (1, 2))
    newer = publish_course(alice, "나중 공개", (3, 4))

    assert keys(alice.get(FEED, params={"sort": "latest"})) == [
        ("public", newer), ("public", older), ("curated", 1), ("curated", 2),
    ]


def test_category_filter_checks_course_and_public_places(env):
    alice = client_for(env)
    data_course = alice.get("/api/v1/courses/2").json()
    place_id = data_course["places"][0]["place_id"]
    category_id = alice.get(f"/api/v1/places/{place_id}").json()["categories"][0]["category_id"]
    with_category = publish_course(alice, "그 카테고리 장소 포함", (place_id,))

    found = keys(alice.get(FEED, params={"category_id": category_id}))

    assert ("public", with_category) in found
    curated_ids = {c["course_id"] for c in alice.get("/api/v1/courses", params={"category_id": category_id}).json()["items"]}
    assert {cid for kind, cid in found if kind == "curated"} == curated_ids


def test_paging_and_bad_sort(env):
    alice = client_for(env)
    publish_course(alice, "정동 산책", (1, 10, 7))

    page = alice.get(FEED, params={"size": 2, "page": 2}).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert alice.get(FEED, params={"sort": "random"}).status_code == 422
