"""장소 축 벡터로 매기는 추천 점수(VectorAxisScorer) 테스트.

DB 대신 InMemoryAxisVectors에 줄을 넣어 시험한다 (SQL은 test_axis_vectors_postgres.py).
진짜 장소 데이터(app/places/data/places.json)를 쓴다. 기준 장소는 1번 환구단 [대한제국, 정동·시청].
환구단에서 가까운 순: 구세군 중앙회관(10) 529m, 배재학당(7) 591m, 구 러시아공사관 터(6) 845m,
우정총국(3) 964m, 탑골공원(4) 976m — 다섯 곳이 반경 1km 안.

시험용 벡터는 2차원(길이 1)이다. 환구단 [1, 0]과의 내적 = 연결 유사도.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.main import app
from app.places.repository import get_place_repository
from app.places.service import PlaceService
from app.recommendations import scorer as scorer_module
from app.recommendations.axis_vectors import AxisRow, InMemoryAxisVectors
from app.recommendations.router import get_recommendation_service
from app.recommendations.scorer import CategoryAxisScorer, VectorAxisScorer, get_axis_scorer
from app.recommendations.service import RecommendationService

PLACES = "/api/v1/places"
MODEL = "text-embedding-3-small"
ERA_CHIP = 3  # 대한제국 (시대 축)
REGION_CHIP = 7  # 정동·시청 (지역, 축 없음)

# 시대 축 줄. 우정총국(3)·탑골공원(4)은 시대 태그가 비어 줄이 없다
HWANGUDAN = AxisRow(1, "era", MODEL, 0.7, [1.0, 0.0])
ERA_ROWS = [
    HWANGUDAN,
    AxisRow(6, "era", MODEL, 0.8, [0.8, 0.6]),  # 연결 0.8 → 0.8 × 0.8 = 0.64
    AxisRow(10, "era", MODEL, 0.5, [0.6, 0.8]),  # 연결 0.6 → 0.5 × 0.6 = 0.30
    AxisRow(7, "era", MODEL, 0.9, [0.0, 1.0]),  # 연결 0 → 0
]


class NoBookmarks:
    def count(self, place_id: int) -> int:
        return 0

    def is_bookmarked(self, user_id: int, place_id: int) -> bool:
        return False

    def counts(self) -> dict[int, int]:
        return {}

    def list_place_ids(self, user_id: int) -> list[int]:
        return []


class CountingVectors(InMemoryAxisVectors):
    """DB를 몇 번 읽었는지 센다."""

    def __init__(self, rows):
        super().__init__(rows)
        self.calls = 0

    def axis_scores(self, axis, model_version):
        self.calls += 1
        return super().axis_scores(axis, model_version)

    def link_similarities(self, base_place_id, axis, model_version):
        self.calls += 1
        return super().link_similarities(base_place_id, axis, model_version)


class BrokenVectors:
    """DB가 죽었을 때. links_only면 축 점수는 읽히고 연결 유사도만 실패한다."""

    def __init__(self, links_only: bool = False):
        self.links_only = links_only
        self.ok = InMemoryAxisVectors(ERA_ROWS)

    def axis_scores(self, axis, model_version):
        if self.links_only:
            return self.ok.axis_scores(axis, model_version)
        raise SQLAlchemyError("DB 연결 실패")

    def link_similarities(self, base_place_id, axis, model_version):
        raise SQLAlchemyError("DB 연결 실패")

    def place_tags(self, place_id, model_version):
        if self.links_only:
            return self.ok.place_tags(place_id, model_version)
        raise SQLAlchemyError("DB 연결 실패")


def vector_scorer(vectors, model_version: str = MODEL) -> VectorAxisScorer:
    return VectorAxisScorer(vectors, CategoryAxisScorer(get_place_repository()), model_version)


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.pop(get_recommendation_service, None)


def recommend(client, scorer, place_id: int = 1, category_id: int | None = ERA_CHIP, **service_options) -> dict:
    repo = get_place_repository()
    service = RecommendationService(repo, PlaceService(repo, NoBookmarks()), scorer, **service_options)
    app.dependency_overrides[get_recommendation_service] = lambda: service
    params = {} if category_id is None else {"category_id": category_id}
    r = client.get(f"{PLACES}/{place_id}/recommendations", params=params)
    assert r.status_code == 200
    return r.json()


def ranked(body: dict) -> list[tuple[int, float]]:
    return [(i["place_id"], i["relevance"]) for i in body["items"]]


# --- 점수 ---
def test_axis_chip_score_is_axis_score_times_link(client):
    body = recommend(client, vector_scorer(InMemoryAxisVectors(ERA_ROWS)))
    assert body["basis"] == "axis"
    assert ranked(body) == [(6, 0.64), (10, 0.3), (7, 0.0)]


def test_candidate_without_axis_row_is_left_out(client):
    # 우정총국(3)·탑골공원(4)은 반경 안이지만 시대 줄이 없어 0점으로도 보여 주지 않는다
    body = recommend(client, vector_scorer(InMemoryAxisVectors(ERA_ROWS)))
    assert {i["place_id"] for i in body["items"]}.isdisjoint({3, 4})


def test_base_without_axis_row_sorts_by_axis_score_only(client):
    # B안: 환구단에 시대 줄이 없으면 칩은 그대로 두고 후보의 축 점수만으로 정렬
    body = recommend(client, vector_scorer(InMemoryAxisVectors(ERA_ROWS[1:])))
    assert ranked(body) == [(7, 0.9), (6, 0.8), (10, 0.5)]
    assert ERA_CHIP in [f["category_id"] for f in body["filters"]]


def test_negative_cosine_is_clipped_to_zero():
    repo = get_place_repository()
    opposite = AxisRow(6, "era", MODEL, 0.8, [-1.0, 0.0])
    scorer = vector_scorer(InMemoryAxisVectors([HWANGUDAN, opposite]))
    assert scorer.link_similarity(repo.get_place(1), repo.get_place(6), "era") == 0.0


def test_fill_from_outside_radius_skips_places_without_axis_row(client):
    # 반경 600m 안에는 구세군(10)·배재학당(7)뿐 → 밖에서 한 곳을 채운다.
    # 밖에서 가까운 순은 러시아공사관(6) 845m, 우정총국(3) 964m, 탑골공원(4) 976m.
    # 이번에는 탑골공원에만 시대 줄이 있다 → 줄 없는 6·3을 건너뛰고 4를 채운다
    rows = [HWANGUDAN, ERA_ROWS[2], ERA_ROWS[3], AxisRow(4, "era", MODEL, 0.4, [1.0, 0.0])]
    body = recommend(client, vector_scorer(InMemoryAxisVectors(rows)), radius_m=600, min_results=3)
    assert [(i["place_id"], i["within_radius"]) for i in body["items"]] == [(10, True), (7, True), (4, False)]


# --- 축 칩이 아니면 빼지 않는다 ---
def test_overall_and_region_chip_do_not_leave_out_places(client):
    scorer = vector_scorer(InMemoryAxisVectors(ERA_ROWS))
    assert [i["place_id"] for i in recommend(client, scorer, category_id=None)["items"]] == [6, 10, 7, 3, 4]
    assert [i["place_id"] for i in recommend(client, scorer, category_id=REGION_CHIP)["items"]] == [10, 7, 6, 3, 4]


# --- 벡터를 쓸 수 없으면 카테고리 점수로 ---
def category_result(client) -> list[tuple[int, float]]:
    return ranked(recommend(client, CategoryAxisScorer(get_place_repository())))


def test_no_rows_for_axis_falls_back_to_categories(client):
    assert ranked(recommend(client, vector_scorer(InMemoryAxisVectors([])))) == category_result(client)


def test_other_model_version_is_not_compared(client):
    scorer = vector_scorer(InMemoryAxisVectors(ERA_ROWS), model_version="text-embedding-3-large")
    assert ranked(recommend(client, scorer)) == category_result(client)


def test_db_error_falls_back_to_categories(client):
    assert ranked(recommend(client, vector_scorer(BrokenVectors()))) == category_result(client)


def test_link_db_error_keeps_axis_rows_with_zero_link(client):
    body = recommend(client, vector_scorer(BrokenVectors(links_only=True)))
    assert sorted(ranked(body)) == [(6, 0.0), (7, 0.0), (10, 0.0)]


# --- DB 읽는 횟수 ---
def test_one_request_reads_db_twice(client):
    vectors = CountingVectors(ERA_ROWS)
    recommend(client, vector_scorer(vectors))
    assert vectors.calls == 2  # 축 점수 한 번 + 연결 유사도 한 번 (후보 수와 상관없이)


# --- 점수 계산기 고르기 ---
@pytest.mark.parametrize(
    ("mode", "database_url", "expected"),
    [
        ("auto", "postgresql://u:p@db/test", VectorAxisScorer),
        ("auto", "", CategoryAxisScorer),
        ("vector", "", CategoryAxisScorer),  # DB 주소가 없으면 쓸 수 없다
        ("category", "postgresql://u:p@db/test", CategoryAxisScorer),
    ],
)
def test_get_axis_scorer(monkeypatch, mode, database_url, expected):
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234", database_url=database_url)
    monkeypatch.setattr(scorer_module.config, "SCORER", mode)
    monkeypatch.setattr(scorer_module, "get_settings", lambda: settings)
    monkeypatch.setattr(scorer_module, "get_engine", lambda: None)  # 진짜 DB에 붙지 않게
    assert isinstance(get_axis_scorer(), expected)


# --- 화면 위 칩 (AI 태그 칩, 12/2) ---
TAGGED_ROWS = [
    AxisRow(
        1, "era", MODEL, 0.7, [1.0, 0.0],
        ("대한제국", "개화기", "대한제국", "근대", "일제강점기"),
        ("Korean Empire", "Enlightenment era", "Korean Empire", "Modern era", "Japanese rule"),
    ),
    AxisRow(1, "religion", MODEL, 0.4, [1.0, 0.0], ("제천 의례",), ("Heaven worship rite",)),
    AxisRow(1, "building", MODEL, 0.6, [1.0, 0.0], ("석조 제단", " "), ("Stone altar", "")),
    *ERA_ROWS[1:],
]


def chips(body: dict) -> list[tuple]:
    return [(f["axis"], f["tag"], f["name"], f["category_id"]) for f in body["filters"]]


def call(client, scorer, params: dict, lang: str = "ko"):
    repo = get_place_repository()
    service = RecommendationService(repo, PlaceService(repo, NoBookmarks()), scorer)
    app.dependency_overrides[get_recommendation_service] = lambda: service
    return client.get(f"{PLACES}/1/recommendations", params=params, headers={"Accept-Language": lang})


def test_filters_are_ai_tags_then_region(client):
    body = call(client, vector_scorer(InMemoryAxisVectors(TAGGED_ROWS)), {}).json()
    assert chips(body) == [
        ("era", "대한제국", "대한제국", None),  # 시대 → 건물 → 종교 순, 겹친 태그·빈 태그는 빼고 축마다 3개까지
        ("era", "개화기", "개화기", None),
        ("era", "근대", "근대", None),
        ("building", "석조 제단", "석조 제단", None),
        ("religion", "제천 의례", "제천 의례", None),
        ("region", None, "정동·시청", REGION_CHIP),  # 지역 칩은 카테고리 그대로
    ]


def test_filter_names_in_english(client):
    body = call(client, vector_scorer(InMemoryAxisVectors(TAGGED_ROWS)), {}, lang="en").json()
    assert chips(body) == [
        ("era", "대한제국", "Korean Empire", None),  # tag(눌렀을 때 돌아오는 값)는 한국어 그대로, name만 영어
        ("era", "개화기", "Enlightenment era", None),
        ("era", "근대", "Modern era", None),
        ("building", "석조 제단", "Stone altar", None),
        ("religion", "제천 의례", "Heaven worship rite", None),
        ("region", None, "Jeong-dong & City Hall", REGION_CHIP),
    ]


def test_filter_names_fall_back_to_korean_without_english_tags(client):
    rows = [AxisRow(1, "era", MODEL, 0.7, [1.0, 0.0], ("대한제국", "개화기"), ("Korean Empire",)), *ERA_ROWS[1:]]  # 개화기는 영어가 없음
    body = call(client, vector_scorer(InMemoryAxisVectors(rows)), {}, lang="en").json()
    assert [(f["tag"], f["name"]) for f in body["filters"][:2]] == [("대한제국", "Korean Empire"), ("개화기", "개화기")]


def test_english_tags_do_not_change_ranking(client):
    ko = call(client, vector_scorer(InMemoryAxisVectors(TAGGED_ROWS)), {"chip_axis": "era", "chip_tag": "개화기"}, lang="ko").json()
    en = call(client, vector_scorer(InMemoryAxisVectors(TAGGED_ROWS)), {"chip_axis": "era", "chip_tag": "개화기"}, lang="en").json()
    assert ranked(en) == ranked(ko)  # 영어 태그는 칩 이름만 바꾼다


def test_without_ai_tags_filters_are_categories(client):
    body = call(client, vector_scorer(InMemoryAxisVectors(ERA_ROWS[1:])), {}).json()  # 환구단에 태그 줄이 없음
    assert chips(body) == [("era", "대한제국", "대한제국", ERA_CHIP), ("region", None, "정동·시청", REGION_CHIP)]
    category = call(client, CategoryAxisScorer(get_place_repository()), {}).json()  # DB가 없을 때도 같은 칩
    assert chips(category) == chips(body)


def test_tag_chip_sorts_by_axis_like_category_chip(client):
    scorer = vector_scorer(InMemoryAxisVectors(TAGGED_ROWS))
    by_tag = call(client, scorer, {"chip_axis": "era", "chip_tag": "개화기"}).json()
    assert (by_tag["basis"], by_tag["chip_axis"], by_tag["chip_tag"], by_tag["category_id"]) == ("axis", "era", "개화기", None)
    assert ranked(by_tag) == [(6, 0.64), (10, 0.3), (7, 0.0)]
    other_tag = call(client, vector_scorer(InMemoryAxisVectors(TAGGED_ROWS)), {"chip_axis": "era", "chip_tag": "대한제국"}).json()
    assert ranked(other_tag) == ranked(by_tag)  # 같은 축의 태그는 목록이 같다 (합의 사항)


def test_region_chip_and_old_category_id(client):
    scorer = CategoryAxisScorer(get_place_repository())
    region = call(client, scorer, {"chip_axis": "region"}).json()
    old = call(client, scorer, {"category_id": REGION_CHIP}).json()
    assert region["basis"] == old["basis"] == "distance"
    assert ranked(region) == ranked(old)
    assert (region["chip_axis"], region["chip_tag"], old["category_id"], old["chip_axis"]) == ("region", None, REGION_CHIP, None)


def test_chip_axis_wins_over_category_id(client):
    body = call(client, CategoryAxisScorer(get_place_repository()), {"chip_axis": "region", "category_id": ERA_CHIP}).json()
    assert (body["basis"], body["category_id"]) == ("distance", None)


@pytest.mark.parametrize("params", [{"chip_axis": "era"}, {"chip_tag": "대한제국"}, {"chip_axis": "color", "chip_tag": "빨강"}])
def test_invalid_chip(client, params):
    r = call(client, CategoryAxisScorer(get_place_repository()), params)
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "INVALID_CHIP")


def test_tag_db_error_falls_back_to_category_chips(client):
    body = call(client, vector_scorer(BrokenVectors()), {}).json()
    assert chips(body) == [("era", "대한제국", "대한제국", ERA_CHIP), ("region", None, "정동·시청", REGION_CHIP)]
