"""추천 점수 계산 창구 (축 점수, 연결 유사도).

AI 파트 결정(11/29):
    추천 점수 = 후보의 축 점수 × 지금 장소와 후보의 연결 유사도
    - 축 점수: 이 장소가 그 축(시대·건물·종교)에 얼마나 강한가. 장소 축 벡터 ↔ 축 설명 문장 벡터의 코사인 유사도 (DB에 저장)
    - 연결 유사도: 두 장소가 그 축으로 얼마나 이어지나. 두 장소의 축 벡터끼리 코사인 유사도 (추천할 때 계산)

점수 계산기 두 가지 (get_axis_scorer가 고름, 환경변수 RECOMMEND_SCORER = auto / vector / category)
- VectorAxisScorer: AI 파트의 place_axis_tags(축 점수·임베딩)로 계산한다 (axis_vectors.py)
    - 후보에 그 축 줄이 없으면(태그가 빈 축) 결과에서 뺀다 (has_axis = False → service가 뺌)
    - 지금 장소에 그 축 줄이 없으면 연결 유사도를 1로 보고 후보의 축 점수만으로 정렬한다 (11/30 결정 B안.
      칩은 팀이 붙인 카테고리라 그대로 두고, 태그가 빈 것은 대본이 모자란 것으로 본다)
    - 그 축 줄이 DB에 하나도 없거나(embed_tags.py를 아직 안 돌림) DB를 읽지 못하면 CategoryAxisScorer로 대신한다
- CategoryAxisScorer: 임시. 팀이 넣은 카테고리로 어림한다. DATABASE_URL이 없을 때 (로컬 개발, 데모)

service와 router는 이 창구(AxisScorer)만 본다.
"""

import logging
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.db import get_engine
from app.places.repository import Place, PlaceRepository, get_place_repository
from app.recommendations import config
from app.recommendations.axis_vectors import AxisVectors, ChipTag, PostgresAxisVectors

logger = logging.getLogger(__name__)

AXES = ("era", "building", "religion")


class AxisScorer(Protocol):
    def has_axis(self, place: Place, axis: str) -> bool:
        """이 장소를 그 축으로 추천할 수 있나. False인 후보는 결과에서 뺀다."""
        ...

    def axis_score(self, place: Place, axis: str) -> float:
        """0~1. 이 장소가 그 축에 얼마나 강한가."""
        ...

    def link_similarity(self, base: Place, other: Place, axis: str) -> float:
        """0~1. 두 장소가 그 축으로 얼마나 이어지나."""
        ...

    def chip_tags(self, place: Place) -> dict[str, list[ChipTag]] | None:
        """이 장소의 AI 태그 {축: [ChipTag(ko, en), ...]}. 쓸 수 없으면(태그 없음, DB 없음) None → service가 카테고리 칩으로 대신."""
        ...


class CategoryAxisScorer:
    """임시: 카테고리로 어림한다.

    - 축 점수: 그 축의 카테고리를 하나라도 가지면 1, 아니면 0
    - 연결 유사도: 그 축 안에서 두 장소 카테고리의 자카드 유사도 (겹치는 수 / 합친 수)
    - 후보를 빼지 않는다 (0점이어도 가까운 순으로 보여 준다)
    """

    def __init__(self, repo: PlaceRepository) -> None:
        self.repo = repo

    def _axis_categories(self, place: Place, axis: str) -> set[int]:
        return {
            cid for cid in place.category_ids if (c := self.repo.get_category(cid)) is not None and c.axis == axis
        }

    def has_axis(self, place: Place, axis: str) -> bool:
        return True

    def axis_score(self, place: Place, axis: str) -> float:
        return 1.0 if self._axis_categories(place, axis) else 0.0

    def link_similarity(self, base: Place, other: Place, axis: str) -> float:
        a, b = self._axis_categories(base, axis), self._axis_categories(other, axis)
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)

    def chip_tags(self, place: Place) -> dict[str, list[ChipTag]] | None:
        return None  # AI 태그가 없다 → 카테고리 칩


class VectorAxisScorer:
    """AI 파트의 장소 축 벡터로 계산한다.

    요청마다 새로 만든다 (get_axis_scorer). DB에서 읽은 값은 이 요청 안에서만 기억한다:
    축 점수는 축마다 한 번, 연결 유사도는 (지금 장소, 축)마다 한 번 읽는다 → 한 요청에 쿼리 두 번.
    화면 위 칩을 만들려고 지금 장소의 태그(chip_tags)를 한 번 더 읽는다.
    """

    def __init__(
        self,
        vectors: AxisVectors,
        fallback: AxisScorer,
        model_version: str = config.EMBED_MODEL_VERSION,
    ) -> None:
        self.vectors = vectors
        self.fallback = fallback  # 그 축 줄이 없거나 DB를 읽지 못할 때
        self.model_version = model_version
        self._scores: dict[str, dict[int, float] | None] = {}  # 축 → {place_id: 축 점수}. None이면 fallback
        self._links: dict[tuple[int, str], dict[int, float]] = {}  # (지금 장소, 축) → {place_id: 연결 유사도}

    def _axis_scores(self, axis: str) -> dict[int, float] | None:
        """그 축의 축 점수. 쓸 수 없으면(줄이 하나도 없음, DB 오류) None."""
        if axis not in self._scores:
            try:
                scores = self.vectors.axis_scores(axis, self.model_version)
            except SQLAlchemyError as e:
                logger.warning("장소 축 벡터 DB 조회 실패 → 카테고리로 대신: %s", type(e).__name__)
                scores = None
            else:
                if not scores:
                    logger.warning(
                        "장소 축 벡터 없음: 축 %s, 모델 버전 %s (embed_tags.py를 돌렸는지 확인) → 카테고리로 대신",
                        axis,
                        self.model_version,
                    )
            self._scores[axis] = scores or None
        return self._scores[axis]

    def _link_similarities(self, base: Place, axis: str) -> dict[int, float]:
        key = (base.id, axis)
        if key not in self._links:
            try:
                self._links[key] = self.vectors.link_similarities(base.id, axis, self.model_version)
            except SQLAlchemyError as e:
                logger.warning("연결 유사도 DB 조회 실패 → 연결 유사도 0: %s", type(e).__name__)
                self._links[key] = {}
        return self._links[key]

    def has_axis(self, place: Place, axis: str) -> bool:
        scores = self._axis_scores(axis)
        if scores is None:
            return self.fallback.has_axis(place, axis)
        return place.id in scores

    def axis_score(self, place: Place, axis: str) -> float:
        scores = self._axis_scores(axis)
        if scores is None:
            return self.fallback.axis_score(place, axis)
        return scores.get(place.id, 0.0)

    def link_similarity(self, base: Place, other: Place, axis: str) -> float:
        scores = self._axis_scores(axis)
        if scores is None:
            return self.fallback.link_similarity(base, other, axis)
        if base.id not in scores:
            return 1.0  # B안: 지금 장소에 그 축 줄이 없으면 후보의 축 점수만으로 정렬
        similarity = self._link_similarities(base, axis).get(other.id, 0.0)
        return min(1.0, max(0.0, similarity))  # 코사인 유사도는 -1~1. 응답은 0~1만 쓰므로 자른다

    def chip_tags(self, place: Place) -> dict[str, list[ChipTag]] | None:
        try:
            tags = self.vectors.place_tags(place.id, self.model_version)
        except SQLAlchemyError as e:
            logger.warning("장소 태그 DB 조회 실패 → 카테고리 칩으로 대신: %s", type(e).__name__)
            return None
        tags = {
            axis: [ChipTag(t.ko.strip(), t.en.strip() or t.ko.strip()) for t in tags.get(axis, []) if t.ko and t.ko.strip()]
            for axis in AXES
        }
        tags = {axis: values for axis, values in tags.items() if values}
        return tags or None


def use_vectors() -> bool:
    if config.SCORER == "category":
        return False
    configured = bool(get_settings().database_url)
    if config.SCORER == "vector" and not configured:
        logger.warning("RECOMMEND_SCORER=vector인데 DATABASE_URL이 비어 있어 카테고리 점수를 씀")
    return configured


def get_axis_scorer() -> AxisScorer:
    category = CategoryAxisScorer(get_place_repository())
    if use_vectors():
        return VectorAxisScorer(PostgresAxisVectors(get_engine()), category)
    return category
