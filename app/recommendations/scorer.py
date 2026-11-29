"""추천 점수 계산 창구 (축 점수, 연결 유사도).

AI 파트 결정(11/29):
    추천 점수 = 후보의 축 점수 × 지금 장소와 후보의 연결 유사도
    - 축 점수: 이 장소가 그 축(시대·건물·종교)에 얼마나 강한가. 장소 축 벡터 ↔ 축 설명 문장 벡터의 코사인 유사도 (DB에 저장)
    - 연결 유사도: 두 장소가 그 축으로 얼마나 이어지나. 두 장소의 축 벡터끼리 코사인 유사도 (추천할 때 계산)

지금은 벡터가 없어서 CategoryAxisScorer가 팀이 넣은 카테고리로 어림한다.
AI 파트의 place_axis_tags(축 점수·임베딩)가 DB에 들어오면 같은 두 메서드를 가진
VectorAxisScorer를 만들어 get_axis_scorer만 바꾸면 된다. service와 router는 그대로 둔다.
"""

from typing import Protocol

from app.places.repository import Place, PlaceRepository, get_place_repository

AXES = ("era", "building", "religion")


class AxisScorer(Protocol):
    def axis_score(self, place: Place, axis: str) -> float:
        """0~1. 이 장소가 그 축에 얼마나 강한가."""
        ...

    def link_similarity(self, base: Place, other: Place, axis: str) -> float:
        """0~1. 두 장소가 그 축으로 얼마나 이어지나."""
        ...


class CategoryAxisScorer:
    """임시: 카테고리로 어림한다.

    - 축 점수: 그 축의 카테고리를 하나라도 가지면 1, 아니면 0
    - 연결 유사도: 그 축 안에서 두 장소 카테고리의 자카드 유사도 (겹치는 수 / 합친 수)
    """

    def __init__(self, repo: PlaceRepository) -> None:
        self.repo = repo

    def _axis_categories(self, place: Place, axis: str) -> set[int]:
        return {
            cid for cid in place.category_ids if (c := self.repo.get_category(cid)) is not None and c.axis == axis
        }

    def axis_score(self, place: Place, axis: str) -> float:
        return 1.0 if self._axis_categories(place, axis) else 0.0

    def link_similarity(self, base: Place, other: Place, axis: str) -> float:
        a, b = self._axis_categories(base, axis), self._axis_categories(other, axis)
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)


def get_axis_scorer() -> AxisScorer:
    return CategoryAxisScorer(get_place_repository())
