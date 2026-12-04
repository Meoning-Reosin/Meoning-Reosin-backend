"""근거 문단 검색(paragraphs.py)의 파이썬 버전(InMemoryParagraphs) 테스트.
SQL은 test_paragraphs_postgres.py에서 진짜 PostgreSQL이 있을 때만 시험하고, 같은 줄로 결과가 같은지 본다."""

import math

from app.recommendations.paragraphs import InMemoryParagraphs, ParagraphRow

MODEL = "text-embedding-3-small"


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


# 3차원 벡터로 줄여 쓴다. x축 방향 = "건물", y축 방향 = "연도", z축 방향 = "종교"
ROWS = [
    ParagraphRow(1, 1, "script", 1, "환구단 건물", MODEL, unit([1, 0.1, 0])),
    ParagraphRow(2, 1, "script", 2, "환구단 연도", MODEL, unit([0, 1, 0.1])),
    ParagraphRow(3, 1, "script", 3, "환구단 제사", MODEL, unit([0, 0.1, 1])),
    ParagraphRow(4, 7, "script", 1, "배재학당 연도", MODEL, unit([0.1, 1, 0])),
    ParagraphRow(5, 7, "script", 2, "배재학당 건물", MODEL, unit([1, 0, 0.2])),
    ParagraphRow(6, 1, "script", 1, "옛 모델의 문단", "old-model", unit([1, 0, 0])),  # 다른 모델 버전은 비교하지 않음
    ParagraphRow(7, 1, "intro", 1, "장소 소개 문단", MODEL, unit([1, 0, 0])),  # 다른 원본은 섞지 않음
]


def store():
    return InMemoryParagraphs(ROWS)


def test_nearest_returns_closest_first_within_place_source_and_model():
    found = store().nearest(1, unit([1, 0, 0]), 2, "script", MODEL)
    assert [p.paragraph_id for p in found] == [1, 2]  # 건물 방향이 가장 가깝고, 나머지는 유사도가 같아 번호순
    assert {p.place_id for p in found} == {1}  # 다른 모델 버전(6)·다른 원본(7)은 섞이지 않음
    assert found[0].similarity > found[1].similarity


def test_nearest_respects_k_and_missing_place():
    assert len(store().nearest(1, unit([1, 0, 0]), 1, "script", MODEL)) == 1
    assert len(store().nearest(1, unit([1, 0, 0]), 10, "script", MODEL)) == 3  # 있는 만큼만
    assert store().nearest(99, unit([1, 0, 0]), 2, "script", MODEL) == []  # 문단이 없는 장소
    assert store().nearest(1, unit([1, 0, 0]), 2, "script", "other") == []
    assert [p.paragraph_id for p in store().nearest(1, unit([1, 0, 0]), 5, "intro", MODEL)] == [7]


def test_closest_pairs_orders_by_similarity():
    pairs = store().closest_pairs(1, 7, 2, "script", MODEL)
    assert len(pairs) == 2
    first_a, first_b = pairs[0]
    assert (first_a.place_id, first_b.place_id) == (1, 7)
    assert {first_a.paragraph_id, first_b.paragraph_id} in ({2, 4}, {1, 5})  # 연도끼리 또는 건물끼리
    assert pairs[0][0].similarity >= pairs[1][0].similarity
    assert pairs[0][0].similarity == pairs[0][1].similarity  # 한 짝은 같은 유사도


def test_closest_pairs_without_paragraphs_on_either_side():
    assert store().closest_pairs(1, 99, 2, "script", MODEL) == []
    assert store().closest_pairs(99, 1, 2, "script", MODEL) == []
    assert store().closest_pairs(1, 7, 2, "script", "other") == []


def test_search_looks_at_every_place_within_source_and_model():
    found = store().search(unit([1, 0, 0]), 3, "script", MODEL)
    assert [p.paragraph_id for p in found] == [1, 5, 4]  # 환구단 건물, 배재학당 건물, 배재학당 연도 (장소를 가리지 않음)
    assert all(p.source == "script" for p in found)  # 다른 모델 버전(6)·다른 원본(7)은 섞이지 않음
    assert store().search(unit([1, 0, 0]), 3, "script", "other") == []
