"""다음 장소 추천(18)과 두 장소의 연결 설명(19) 테스트.

진짜 장소 데이터(app/places/data/places.json)를 쓴다. 기준 장소는 1번 환구단 [대한제국, 정동·시청].
환구단에서 가까운 순: 구세군 중앙회관(10) 529m, 배재학당(7) 591m, 구 러시아공사관 터(6) 845m,
우정총국(3) 964m, 탑골공원(4) 976m — 다섯 곳이 반경 1km 안.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.main import app
from app.places.bookmark_reader import get_bookmark_reader
from app.places.repository import get_place_repository
from app.places.service import PlaceService
from app.recommendations.router import get_recommendation_service
from app.recommendations.scorer import CategoryAxisScorer
from app.recommendations.service import RecommendationService, _first_sentence

PLACES = "/api/v1/places"


class FakeBookmarks:
    def __init__(self):
        self.by_place: dict[int, int] = {}
        self.mine: set[tuple[int, int]] = set()

    def count(self, place_id: int) -> int:
        return self.by_place.get(place_id, 0)

    def is_bookmarked(self, user_id: int, place_id: int) -> bool:
        return (user_id, place_id) in self.mine

    def counts(self) -> dict[int, int]:
        return dict(self.by_place)

    def list_place_ids(self, user_id: int) -> list[int]:
        return [pid for uid, pid in self.mine if uid == user_id]


@pytest.fixture
def env():
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234")
    users = UserRepository()
    bookmarks = FakeBookmarks()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_bookmark_reader] = lambda: bookmarks
    yield SimpleNamespace(client=TestClient(app), settings=settings, users=users, bookmarks=bookmarks)
    app.dependency_overrides.clear()


def use_service(env, radius_m: int, min_results: int) -> None:
    """반경·최소 개수를 바꾼 서비스를 끼운다."""
    repo = get_place_repository()
    service = RecommendationService(repo, PlaceService(repo, env.bookmarks), CategoryAxisScorer(repo), radius_m, min_results)
    app.dependency_overrides[get_recommendation_service] = lambda: service


def ids(response) -> list[int]:
    return [i["place_id"] for i in response.json()["items"]]


# --- 18. 다음 장소 추천 ---
def test_recommend_overall_ranks_shared_categories_first(env):
    r = env.client.get(f"{PLACES}/1/recommendations")
    assert r.status_code == 200
    body = r.json()
    assert body["base_place"]["place_id"] == 1
    assert body["basis"] == "overall"
    assert body["category_id"] is None
    assert body["radius_m"] == 1000
    # 칩 = 기준 장소의 카테고리, 축 함께
    assert [(f["category_id"], f["axis"]) for f in body["filters"]] == [(3, "era"), (7, "region")]
    # 두 카테고리를 다 같이 가진 러시아공사관이 1등, 정동·시청만 같은 두 곳, 겹침 없는 두 곳 순
    assert ids(r) == [6, 10, 7, 3, 4]
    first = body["items"][0]
    assert first["matched_categories"] == ["대한제국", "정동·시청"]
    assert 0 <= first["relevance"] <= 1
    assert first["within_radius"] is True
    assert first["congestion"] is None
    assert first["relation_summary"].startswith("대한제국 · 정동·시청")
    assert body["items"][-1]["matched_categories"] == []
    assert all(i["place_id"] != 1 for i in body["items"])


def test_recommend_axis_chip_uses_axis_score_times_link(env):
    r = env.client.get(f"{PLACES}/1/recommendations", params={"category_id": 3})
    body = r.json()
    assert body["basis"] == "axis"
    assert body["items"][0]["place_id"] == 6  # 대한제국을 같이 가진 곳
    assert body["items"][0]["relevance"] == 1.0
    assert all(i["relevance"] == 0 for i in body["items"][1:])
    # 점수가 같으면 가까운 순
    assert ids(r)[1:] == [10, 7, 3, 4]


def test_recommend_region_chip_sorts_by_distance(env):
    r = env.client.get(f"{PLACES}/1/recommendations", params={"category_id": 7})
    assert r.json()["basis"] == "distance"
    assert ids(r) == [10, 7, 6, 3, 4]


def test_recommend_remaining_minutes_filters_by_walk_plus_visit(env):
    r = env.client.get(f"{PLACES}/1/recommendations", params={"remaining_minutes": 45})
    for item in r.json()["items"]:
        assert item["walk_minutes"] + item["expected_visit_minutes"] <= 45


def test_recommend_fills_from_outside_radius_when_too_few(env):
    # 대한의원(5)은 가장 가까운 곳도 1km 넘게 떨어져 있다
    r = env.client.get(f"{PLACES}/5/recommendations")
    items = r.json()["items"]
    assert len(items) == 3
    assert all(i["within_radius"] is False for i in items)
    assert {i["place_id"] for i in items} == {4, 3, 2}  # 가까운 세 곳


def test_recommend_radius_and_size(env):
    use_service(env, radius_m=600, min_results=0)
    r = env.client.get(f"{PLACES}/1/recommendations")
    assert sorted(ids(r)) == [7, 10]
    app.dependency_overrides.pop(get_recommendation_service)
    assert len(env.client.get(f"{PLACES}/1/recommendations", params={"size": 2}).json()["items"]) == 2


def test_recommend_uses_my_location_for_walk(env):
    # 현재 위치를 러시아공사관 바로 앞으로 보내면 거리가 그 위치에서 계산된다
    r = env.client.get(f"{PLACES}/1/recommendations", params={"lat": 37.5684, "lng": 126.9713})
    russia = next(i for i in r.json()["items"] if i["place_id"] == 6)
    assert russia["distance_m"] == 0
    assert russia["walk_minutes"] == 1


def test_recommend_includes_bookmark_state(env):
    user = env.users.create(
        provider="google",
        provider_user_id="sub-1",
        email="a@example.com",
        nickname="산책자",
        profile_image_url=None,
        language="ko",
        consents={"terms": True, "privacy": True},
        terms_version="2026-11-27",
    )
    token, _ = create_token(env.settings, "access", str(user.id), timedelta(minutes=5))
    env.client.cookies.set(ACCESS_COOKIE, token)
    env.bookmarks.by_place[6] = 4
    env.bookmarks.mine.add((user.id, 6))
    item = env.client.get(f"{PLACES}/1/recommendations").json()["items"][0]
    assert (item["place_id"], item["bookmark_count"], item["is_bookmarked"]) == (6, 4, True)


def test_recommend_english(env):
    body = env.client.get(f"{PLACES}/1/recommendations", headers={"Accept-Language": "en"}).json()
    assert body["base_place"]["name"] == "Hwangudan"
    assert body["items"][0]["relation_summary"].startswith("Linked through")


def test_recommend_errors(env):
    assert env.client.get(f"{PLACES}/999/recommendations").json()["detail"]["code"] == "PLACE_NOT_FOUND"
    r = env.client.get(f"{PLACES}/1/recommendations", params={"category_id": 999})
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "CATEGORY_NOT_FOUND")
    r = env.client.get(f"{PLACES}/1/recommendations", params={"lat": 37.5})
    assert r.json()["detail"]["code"] == "INVALID_LOCATION"
    assert env.client.get(f"{PLACES}/1/recommendations", params={"size": 0}).status_code == 422


# --- 19. 두 장소의 연결 설명 ---
def test_relation_with_shared_categories(env):
    r = env.client.get(f"{PLACES}/1/relations/6")
    assert r.status_code == 200
    body = r.json()
    assert body["from_place"]["place_id"] == 1
    assert body["to_place"]["place_id"] == 6
    assert body["topic"] == "대한제국"
    assert "대한제국" in body["explanation"] and "환구단" in body["explanation"]
    assert body["is_fallback"] is False
    assert [ref["title"] for ref in body["references"]] == ["환구단 소개", "구 러시아공사관 터 소개"]
    assert body["visit_info"]["distance_m"] == 845
    assert body["visit_info"]["walk_minutes"] == 17


def test_relation_without_shared_categories_falls_back_to_script(env):
    body = env.client.get(f"{PLACES}/2/relations/9").json()  # 광화문 [조선, 종로] → 독립문 [개화기, 서대문]
    assert body["is_fallback"] is True
    assert not body["explanation"].startswith("[")  # [임시 대본] 표시는 뺀다
    assert body["references"][0]["source"] == "odii"


def test_relation_errors(env):
    r = env.client.get(f"{PLACES}/1/relations/1")
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "SAME_PLACE")
    assert env.client.get(f"{PLACES}/1/relations/999").json()["detail"]["code"] == "PLACE_NOT_FOUND"


def test_first_sentence():
    assert _first_sentence("[임시 대본] 첫 문장입니다. 둘째 문장.") == "첫 문장입니다."
    assert _first_sentence("One. Two.") == "One."


def test_every_category_axis_is_known():
    repo = get_place_repository()
    assert {c.axis for c in repo.list_categories()} <= {"era", "building", "religion", None}
