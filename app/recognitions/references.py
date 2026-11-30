"""장소 참조 사진 벡터 (repository 층).

DB 테이블 place_image_embeddings (AI 레포 build_index.py가 채움, 백엔드는 읽기만)
  embedding_id, image_id, place_id, model_version, embedding vector(1024, 길이 1), created_at
  UNIQUE(image_id, model_version)

한 장소에 참조 사진이 여러 장이면 가장 비슷한 사진의 점수를 그 장소 점수로 쓴다.
벡터가 모두 길이 1이라 코사인 유사도 = 내적. pgvector의 <=>는 코사인 "거리"이므로 1 - 거리 = 유사도.
비교는 DB(pgvector)가 한다. 사진 벡터 수천 개를 서버로 옮겨 오지 않게.
"""

from typing import Protocol

from sqlalchemy import Engine, text


class ReferenceVectors(Protocol):
    def places_with_vectors(self, place_ids: list[int], model_version: str) -> set[int]:
        """이 모델 버전의 참조 벡터가 하나라도 있는 장소."""
        ...

    def best_scores(self, place_ids: list[int], model_version: str, vector: list[float]) -> dict[int, float]:
        """장소마다 가장 비슷한 참조 사진의 코사인 유사도."""
        ...


def to_pgvector(vector: list[float]) -> str:
    """[0.1, 0.2] → "[0.1,0.2]" (pgvector 입력 형식)"""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


_PLACES_WITH_VECTORS = text(
    """
    SELECT DISTINCT place_id
    FROM place_image_embeddings
    WHERE place_id = ANY(:place_ids) AND model_version = :model_version
    """
)

_BEST_SCORES = text(
    """
    SELECT place_id, MAX(1 - (embedding <=> CAST(:vector AS vector))) AS score
    FROM place_image_embeddings
    WHERE place_id = ANY(:place_ids) AND model_version = :model_version
    GROUP BY place_id
    """
)


class PostgresReferenceVectors:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def places_with_vectors(self, place_ids: list[int], model_version: str) -> set[int]:
        if not place_ids:
            return set()
        with self.engine.connect() as conn:
            rows = conn.execute(_PLACES_WITH_VECTORS, {"place_ids": list(place_ids), "model_version": model_version})
            return {int(place_id) for (place_id,) in rows}

    def best_scores(self, place_ids: list[int], model_version: str, vector: list[float]) -> dict[int, float]:
        if not place_ids:
            return {}
        params = {"place_ids": list(place_ids), "model_version": model_version, "vector": to_pgvector(vector)}
        with self.engine.connect() as conn:
            return {int(place_id): float(score) for place_id, score in conn.execute(_BEST_SCORES, params)}


class InMemoryReferenceVectors:
    """테스트·로컬 시험용. {place_id: [(model_version, 벡터), ...]}"""

    def __init__(self, vectors: dict[int, list[tuple[str, list[float]]]] | None = None) -> None:
        self.vectors = vectors or {}

    def places_with_vectors(self, place_ids: list[int], model_version: str) -> set[int]:
        return {p for p in place_ids if any(v == model_version for v, _ in self.vectors.get(p, []))}

    def best_scores(self, place_ids: list[int], model_version: str, vector: list[float]) -> dict[int, float]:
        scores: dict[int, float] = {}
        for place_id in place_ids:
            refs = [ref for version, ref in self.vectors.get(place_id, []) if version == model_version]
            if refs:
                scores[place_id] = max(sum(x * y for x, y in zip(vector, ref)) for ref in refs)
        return scores
