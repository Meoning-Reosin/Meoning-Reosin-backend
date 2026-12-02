"""관광지 목록(API 11)의 인기 집계: 관광지 탭 '많이 찾는 장소'의 지금 인기·찜 수·코스 저장 수.

- recent_bookmark_count: 최근 7일 동안 받은 찜 수
- saved_course_count: 그 장소를 담은 일정 수 (한 일정에 두 번 담아도 1)
- ranking_updated_at: 집계한 시각
테스트마다 회원·찜·일정 저장소를 새로 끼운다. 관광지는 진짜 데이터 파일을 쓴다.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.repository import UserRepository, get_user_repository
from app.bookmarks.repository import BookmarkRepository, get_bookmark_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.itineraries.repository import ItineraryRepository, get_itinerary_repository
from app.main import app

PLACES = "/api/v1/places"


@pytest.fixture
def env():
    users, bookmarks, itineraries = UserRepository(), BookmarkRepository(), ItineraryRepository()
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_bookmark_repository] = lambda: bookmarks
    app.dependency_overrides[get_itinerary_repository] = lambda: itineraries
    yield SimpleNamespace(users=users, bookmarks=bookmarks, itineraries=itineraries)
    app.dependency_overrides.clear()


def make_user(env, pid):
    return env.users.create(
        provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname=pid,
        profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11",
    )


def by_id(body) -> dict[int, dict]:
    return {c["place_id"]: c for c in body["items"]}


def test_place_list_ranking_counts(env):
    a, b, c = make_user(env, "a"), make_user(env, "b"), make_user(env, "c")
    # 찜: 3번 장소는 셋 다 (그중 하나는 열흘 전), 5번은 하나
    for user in (a, b, c):
        env.bookmarks.add(user.id, 3)
    env.bookmarks._items[(c.id, 3)] = datetime.now(UTC) - timedelta(days=10)
    env.bookmarks.add(a.id, 5)
    # 일정: 1번 장소는 두 일정에 (한 일정에 두 번 담아도 1), 3번은 한 일정에
    first = env.itineraries.create(a.id, "정동", None)
    second = env.itineraries.create(b.id, "종로", None)
    for place_id in (1, 3, 1):
        env.itineraries.add_item(first.id, place_id, None)
    env.itineraries.add_item(second.id, 1, None)

    before = datetime.now(UTC)
    body = TestClient(app).get(PLACES, params={"size": 100}).json()
    cards = by_id(body)

    assert (cards[3]["bookmark_count"], cards[3]["recent_bookmark_count"], cards[3]["saved_course_count"]) == (3, 2, 1)
    assert (cards[5]["bookmark_count"], cards[5]["recent_bookmark_count"], cards[5]["saved_course_count"]) == (1, 1, 0)
    assert (cards[1]["bookmark_count"], cards[1]["recent_bookmark_count"], cards[1]["saved_course_count"]) == (0, 0, 2)
    assert all(isinstance(card["recent_bookmark_count"], int) for card in body["items"])  # 모든 장소에 값이 있다 (0 포함)

    updated = datetime.fromisoformat(body["ranking_updated_at"])
    assert updated.tzinfo is not None
    assert before - timedelta(seconds=5) <= updated <= datetime.now(UTC) + timedelta(seconds=5)


def test_bookmark_list_cards_also_have_counts(env):
    """찜 목록 등 같은 카드를 쓰는 다른 화면도 값이 채워진다 (응답 모양이 같게)."""
    a = make_user(env, "a")
    env.bookmarks.add(a.id, 3)
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234")
    app.dependency_overrides[get_settings] = lambda: settings
    token, _ = create_token(settings, "access", str(a.id), timedelta(minutes=5))
    client = TestClient(app)
    client.cookies.set(ACCESS_COOKIE, token)
    items = client.get("/api/v1/bookmarks").json()["items"]
    assert [(i["place_id"], i["recent_bookmark_count"], i["saved_course_count"]) for i in items] == [(3, 1, 0)]
