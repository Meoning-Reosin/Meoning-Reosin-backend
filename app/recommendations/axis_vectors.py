"""장소 축 벡터 (repository 층).

DB 테이블 (AI 레포 recommend/embed_tags.py가 채움, 백엔드는 읽기만)
  axes             axis_id, key(era / building / religion), name_ko, name_en, description_ko
  place_axis_tags  tag_id, place_id, axis_id, model_version, tags, tags_en, score, evidence, reviewed,
                   embedding vector(1536, 길이 1), created_at
                   UNIQUE(place_id, axis_id, model_version)

- 축 점수: 이 장소가 그 축에 얼마나 강한가. embed_tags.py가 계산해 넣은 score(0~1)를 그대로 읽는다.
- 칩 태그: 지금 장소의 축별 태그 글자(tags)와 그 영어 표기(tags_en, 같은 순서). 추천 화면 위 칩이 된다 (API 18).
  점수·정렬은 한국어 tags 기준이고, tags_en은 영어 화면의 칩 이름에만 쓴다. tags_en이 비면 한국어를 대신 쓴다.
- 연결 유사도: 두 장소의 같은 축 벡터끼리 코사인 유사도. 벡터가 모두 길이 1이라
  pgvector의 코사인 "거리" <=> 로 1 - 거리 = 유사도. 비교는 DB(pgvector)가 한다 (사진 인식 references.py와 같게).

태그가 빈 축은 줄이 없다 (embed_tags.py가 넣지 않음). 줄이 없는 장소는 결과 dict에서 빠진다.
"""

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import Engine, text


@dataclass(frozen=True)
class ChipTag:
    """칩 태그 하나. ko는 식별자(칩을 누르면 API 18·19에 그대로 돌아옴), en은 영어 화면에 보일 글자."""

    ko: str
    en: str


def pair_tags(tags: list[str] | None, tags_en: list[str] | None) -> list[ChipTag]:
    """tags[i]와 tags_en[i]를 짝짓는다. 영어가 모자라거나 비어 있으면 그 자리는 한국어 태그를 쓴다."""
    tags, tags_en = list(tags or []), list(tags_en or [])
    pairs = []
    for i, ko in enumerate(tags):
        en = tags_en[i].strip() if i < len(tags_en) and tags_en[i] else ""
        pairs.append(ChipTag(ko, en or ko))
    return pairs


class AxisVectors(Protocol):
    def axis_scores(self, axis: str, model_version: str) -> dict[int, float]:
        """그 축 줄이 있는 장소마다 축 점수. {place_id: 0~1}"""
        ...

    def link_similarities(self, base_place_id: int, axis: str, model_version: str) -> dict[int, float]:
        """지금 장소와 다른 장소들의 그 축 코사인 유사도. {place_id: 유사도}
        지금 장소에 그 축 줄이 없으면 빈 dict.
        """
        ...

    def place_tags(self, place_id: int, model_version: str) -> dict[str, list[ChipTag]]:
        """이 장소의 축별 태그. {axis: [ChipTag(ko, en), ...]} (tags 순서 그대로). 줄이 없는 축은 빠진다."""
        ...


_AXIS_SCORES = text(
    """
    SELECT t.place_id, t.score
    FROM place_axis_tags t
    JOIN axes a ON a.axis_id = t.axis_id
    WHERE a.key = :axis AND t.model_version = :model_version
    """
)

# b = 지금 장소의 줄, o = 같은 축·같은 모델 버전의 다른 장소 줄
_LINK_SIMILARITIES = text(
    """
    SELECT o.place_id, 1 - (o.embedding <=> b.embedding) AS similarity
    FROM place_axis_tags b
    JOIN axes a ON a.axis_id = b.axis_id
    JOIN place_axis_tags o
      ON o.axis_id = b.axis_id AND o.model_version = b.model_version AND o.place_id <> b.place_id
    WHERE b.place_id = :base_place_id AND a.key = :axis AND b.model_version = :model_version
    """
)


_PLACE_TAGS = text(
    """
    SELECT a.key, t.tags, t.tags_en
    FROM place_axis_tags t
    JOIN axes a ON a.axis_id = t.axis_id
    WHERE t.place_id = :place_id AND t.model_version = :model_version
    """
)


class PostgresAxisVectors:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def axis_scores(self, axis: str, model_version: str) -> dict[int, float]:
        with self.engine.connect() as conn:
            rows = conn.execute(_AXIS_SCORES, {"axis": axis, "model_version": model_version})
            return {int(place_id): float(score) for place_id, score in rows}

    def link_similarities(self, base_place_id: int, axis: str, model_version: str) -> dict[int, float]:
        params = {"base_place_id": base_place_id, "axis": axis, "model_version": model_version}
        with self.engine.connect() as conn:
            return {int(place_id): float(similarity) for place_id, similarity in conn.execute(_LINK_SIMILARITIES, params)}

    def place_tags(self, place_id: int, model_version: str) -> dict[str, list[ChipTag]]:
        with self.engine.connect() as conn:
            rows = conn.execute(_PLACE_TAGS, {"place_id": place_id, "model_version": model_version})
            return {axis: pair_tags(tags, tags_en) for axis, tags, tags_en in rows}


@dataclass(frozen=True)
class AxisRow:
    """place_axis_tags 한 줄 (테스트·로컬 시험용)"""

    place_id: int
    axis: str
    model_version: str
    score: float
    embedding: list[float]  # 길이 1
    tags: tuple[str, ...] = ()
    tags_en: tuple[str, ...] = ()  # tags와 같은 순서의 영어 표기. 비면 한국어를 대신 쓴다


class InMemoryAxisVectors:
    """테스트·로컬 시험용. DB 없이 같은 계산을 한다."""

    def __init__(self, rows: list[AxisRow] | None = None) -> None:
        self.rows = rows or []

    def _rows(self, axis: str, model_version: str) -> dict[int, AxisRow]:
        return {r.place_id: r for r in self.rows if r.axis == axis and r.model_version == model_version}

    def axis_scores(self, axis: str, model_version: str) -> dict[int, float]:
        return {place_id: r.score for place_id, r in self._rows(axis, model_version).items()}

    def link_similarities(self, base_place_id: int, axis: str, model_version: str) -> dict[int, float]:
        rows = self._rows(axis, model_version)
        base = rows.get(base_place_id)
        if base is None:
            return {}
        return {
            place_id: sum(x * y for x, y in zip(base.embedding, r.embedding))
            for place_id, r in rows.items()
            if place_id != base_place_id
        }

    def place_tags(self, place_id: int, model_version: str) -> dict[str, list[ChipTag]]:
        return {
            r.axis: pair_tags(list(r.tags), list(r.tags_en))
            for r in self.rows
            if r.place_id == place_id and r.model_version == model_version
        }
