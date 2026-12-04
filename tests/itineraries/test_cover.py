"""코스 대표 사진 테스트: 일정에 담긴 장소 중 하나를 골라 대표 사진으로 (안 고르면 첫 장소 사진)."""

from fastapi.testclient import TestClient

from app.main import app
from app.places.repository import get_place_repository
from tests.public_courses.test_public_courses import client_for, env, new_itinerary, publish  # noqa: F401  env는 fixture

URL = "/api/v1/itineraries"


def photo(place_id):
    return get_place_repository().get_place(place_id).thumbnail_url


def test_default_is_first_place_photo(env):
    alice = client_for(env)
    iid = new_itinerary(alice, "정동", (1, 10, 7))
    detail = alice.get(f"{URL}/{iid}").json()
    assert (detail["thumbnail_place_id"], detail["thumbnail_url"]) == (None, photo(1))
    assert alice.get(URL).json()["items"][0]["thumbnail_url"] == photo(1)
    empty = alice.post(URL, json={"title": "빈 일정"}).json()
    assert empty["thumbnail_url"] is None


def test_choose_and_clear_cover(env):
    alice = client_for(env)
    iid = new_itinerary(alice, "정동", (1, 10, 7))
    body = alice.patch(f"{URL}/{iid}", json={"thumbnail_place_id": 10}).json()
    assert (body["thumbnail_place_id"], body["thumbnail_url"]) == (10, photo(10))
    assert alice.get(URL).json()["items"][0]["thumbnail_url"] == photo(10)

    body = alice.patch(f"{URL}/{iid}", json={"thumbnail_place_id": None}).json()
    assert (body["thumbnail_place_id"], body["thumbnail_url"]) == (None, photo(1))


def test_cover_must_be_in_itinerary_and_owner_only(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    iid = new_itinerary(alice, "정동", (1, 10, 7))
    r = alice.patch(f"{URL}/{iid}", json={"thumbnail_place_id": 2})
    assert (r.status_code, r.json()["detail"]["code"]) == (400, "THUMBNAIL_PLACE_NOT_IN_ITINERARY")
    assert bob.patch(f"{URL}/{iid}", json={"thumbnail_place_id": 10}).status_code == 403


def test_removing_the_chosen_place_falls_back_to_first(env):
    alice = client_for(env)
    iid = new_itinerary(alice, "정동", (1, 10, 7))
    alice.patch(f"{URL}/{iid}", json={"thumbnail_place_id": 10})
    item_id = next(i["item_id"] for i in alice.get(f"{URL}/{iid}").json()["items"] if i["place"]["place_id"] == 10)
    assert alice.delete(f"{URL}/{iid}/items/{item_id}").status_code == 204
    detail = alice.get(f"{URL}/{iid}").json()
    assert (detail["thumbnail_place_id"], detail["thumbnail_url"]) == (None, photo(1))


def test_public_course_feed_and_copy_use_cover(env):
    alice, bob = client_for(env, "alice"), client_for(env, "bob")
    iid = new_itinerary(alice, "정동", (1, 10, 7))
    alice.patch(f"{URL}/{iid}", json={"thumbnail_place_id": 7})
    assert publish(alice, iid).status_code == 200

    anyone = TestClient(app)
    assert anyone.get(f"/api/v1/public-courses/{iid}").json()["thumbnail_url"] == photo(7)
    assert anyone.get("/api/v1/public-courses").json()["items"][0]["thumbnail_url"] == photo(7)
    card = next(c for c in anyone.get("/api/v1/course-feed", params={"type": "public"}).json()["items"])
    assert card["thumbnail_url"] == photo(7)

    copied = bob.post(f"/api/v1/public-courses/{iid}/copy").json()["itinerary_id"]
    assert bob.get(f"{URL}/{copied}").json()["thumbnail_place_id"] == 7
