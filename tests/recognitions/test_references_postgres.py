"""참조 벡터 SQL을 진짜 PostgreSQL(pgvector)에서 시험한다.

TEST_DATABASE_URL이 있을 때만 돈다 (평소에는 건너뜀). 운영 DB가 아니라 비워도 되는 시험용 DB를 쓴다.
테이블 place_image_embeddings_test를 만들었다가 지운다.
    TEST_DATABASE_URL=postgresql://계정:비밀번호@127.0.0.1:5432/test python -m pytest tests/recognitions/test_references_postgres.py
"""

import math
import os
import random

import pytest
from sqlalchemy import create_engine, text

from app.core.db import sqlalchemy_url
from app.recognitions import references
from app.recognitions.references import InMemoryReferenceVectors, PostgresReferenceVectors, to_pgvector

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine(sqlalchemy_url(URL))
    table = "place_image_embeddings_test"
    for name in ("_PLACES_WITH_VECTORS", "_BEST_SCORES"):
        monkeypatch.setattr(references, name, text(str(getattr(references, name)).replace("place_image_embeddings", table)))
    with eng.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
        conn.execute(
            text(
                f"CREATE TABLE {table} (embedding_id bigserial PRIMARY KEY, image_id bigint, place_id integer, "
                "model_version varchar, embedding vector(1024), UNIQUE(image_id, model_version))"
            )
        )
    yield eng
    with eng.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {table}"))
    eng.dispose()


def test_postgres_matches_python(engine):
    random.seed(1)
    data: dict[int, list] = {}
    with engine.begin() as conn:
        for image_id, place_id in enumerate([1, 1, 2, 7, 7, 10], start=1):
            v = unit([random.gauss(0, 1) for _ in range(1024)])
            data.setdefault(place_id, []).append(("2023-04-15", v))
            conn.execute(
                text(
                    "INSERT INTO place_image_embeddings_test (image_id, place_id, model_version, embedding) "
                    "VALUES (:i, :p, '2023-04-15', CAST(:e AS vector))"
                ),
                {"i": image_id, "p": place_id, "e": to_pgvector(v)},
            )
    pg, mem = PostgresReferenceVectors(engine), InMemoryReferenceVectors(data)
    ids = [1, 2, 3, 7, 10]
    assert pg.places_with_vectors(ids, "2023-04-15") == {1, 2, 7, 10}
    assert pg.places_with_vectors(ids, "other") == set()
    query = unit([random.gauss(0, 1) for _ in range(1024)])
    assert pg.best_scores(ids, "2023-04-15", query) == pytest.approx(mem.best_scores(ids, "2023-04-15", query), abs=1e-5)
