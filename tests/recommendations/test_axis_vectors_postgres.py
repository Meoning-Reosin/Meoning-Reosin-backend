"""장소 축 벡터 SQL을 진짜 PostgreSQL(pgvector)에서 시험한다.

TEST_DATABASE_URL이 있을 때만 돈다 (평소에는 건너뜀). 운영 DB가 아니라 비워도 되는 시험용 DB를 쓴다.
테이블 axes_test, place_axis_tags_test를 만들었다가 지운다.
    TEST_DATABASE_URL=postgresql://계정:비밀번호@127.0.0.1:5432/test python -m pytest tests/recommendations/test_axis_vectors_postgres.py

같은 줄을 InMemoryAxisVectors(파이썬 계산)에도 넣고 결과가 같은지 본다.
"""

import math
import os
import random
import re

import pytest
from sqlalchemy import create_engine, text

from app.core.db import sqlalchemy_url
from app.recommendations import axis_vectors
from app.recommendations.axis_vectors import AxisRow, ChipTag, InMemoryAxisVectors, PostgresAxisVectors
from app.recognitions.references import to_pgvector

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

AXES_TABLE = "axes_test"
TAGS_TABLE = "place_axis_tags_test"
MODEL = "text-embedding-3-small"
DIM = 1536


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine(sqlalchemy_url(URL))
    for name in ("_AXIS_SCORES", "_LINK_SIMILARITIES", "_PLACE_TAGS"):
        sql = str(getattr(axis_vectors, name))
        sql = re.sub(r"\bplace_axis_tags\b", TAGS_TABLE, sql)
        sql = re.sub(r"\baxes\b", AXES_TABLE, sql)
        monkeypatch.setattr(axis_vectors, name, text(sql))
    with eng.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"DROP TABLE IF EXISTS {TAGS_TABLE}, {AXES_TABLE}"))
        conn.execute(
            text(
                f"CREATE TABLE {AXES_TABLE} (axis_id serial PRIMARY KEY, key varchar UNIQUE, "
                "name_ko varchar, name_en varchar, description_ko text)"
            )
        )
        conn.execute(
            text(
                f"CREATE TABLE {TAGS_TABLE} (tag_id bigserial PRIMARY KEY, place_id integer, "
                f"axis_id integer REFERENCES {AXES_TABLE}(axis_id), model_version varchar, tags text[], tags_en text[] NOT NULL DEFAULT '{{}}', "
                f"score double precision, evidence text, reviewed boolean, embedding vector({DIM}), "
                "created_at timestamptz DEFAULT now(), UNIQUE(place_id, axis_id, model_version))"
            )
        )
        conn.execute(
            text(f"INSERT INTO {AXES_TABLE} (key, name_ko) VALUES ('era', '시대'), ('building', '건물'), ('religion', '종교')")
        )
    yield eng
    with eng.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {TAGS_TABLE}, {AXES_TABLE}"))
    eng.dispose()


def insert(engine, rows: list[AxisRow]) -> None:
    with engine.begin() as conn:
        for r in rows:
            conn.execute(
                text(
                    f"INSERT INTO {TAGS_TABLE} (place_id, axis_id, model_version, tags, tags_en, evidence, reviewed, score, embedding) "
                    f"SELECT :p, axis_id, :m, :tags, :tags_en, '근거', true, :s, CAST(:e AS vector) FROM {AXES_TABLE} WHERE key = :a"
                ),
                {"p": r.place_id, "a": r.axis, "m": r.model_version, "s": r.score, "e": to_pgvector(r.embedding),
                 "tags": list(r.tags) or ["태그"], "tags_en": list(r.tags_en)},
            )


def test_postgres_matches_python(engine):
    random.seed(1)

    def row(place_id, axis, model_version=MODEL):
        return AxisRow(place_id, axis, model_version, round(random.random(), 3), unit([random.gauss(0, 1) for _ in range(DIM)]))

    rows = [row(p, "era") for p in (1, 6, 7, 10)] + [row(p, "building") for p in (3, 5, 7)]
    rows += [row(1, "era", "old-model"), row(9, "era", "old-model")]  # 다른 모델 버전은 비교하지 않는다
    insert(engine, rows)
    pg, mem = PostgresAxisVectors(engine), InMemoryAxisVectors(rows)

    # 축 점수
    assert pg.axis_scores("era", MODEL) == pytest.approx(mem.axis_scores("era", MODEL))
    assert set(pg.axis_scores("era", MODEL)) == {1, 6, 7, 10}
    assert pg.axis_scores("religion", MODEL) == {}  # 그 축 줄이 하나도 없음
    assert pg.axis_scores("era", "other") == {}

    # 연결 유사도: 지금 장소는 빼고, 같은 축·같은 모델 버전끼리만
    links = pg.link_similarities(1, "era", MODEL)
    assert set(links) == {6, 7, 10}
    assert links == pytest.approx(mem.link_similarities(1, "era", MODEL), abs=1e-5)
    assert pg.link_similarities(7, "building", MODEL) == pytest.approx(mem.link_similarities(7, "building", MODEL), abs=1e-5)

    # 지금 장소에 그 축 줄이 없으면 빈 결과 (scorer가 B안으로 처리)
    assert pg.link_similarities(3, "era", MODEL) == {}


def test_place_tags_same_as_memory(engine):
    e = unit([1.0] + [0.0] * (DIM - 1))
    rows = [
        AxisRow(1, "era", MODEL, 0.7, e, ("대한제국", "개화기"), ("Korean Empire",)),  # 영어가 모자란 자리는 한국어
        AxisRow(1, "building", MODEL, 0.5, e, ("붉은 벽돌",)),
        AxisRow(1, "era", "old-model", 0.5, e, ("옛 태그",)),  # 다른 모델 버전은 읽지 않음
        AxisRow(2, "era", MODEL, 0.5, e, ("조선",)),
    ]
    insert(engine, rows)
    got = PostgresAxisVectors(engine).place_tags(1, MODEL)
    assert got == {
        "era": [ChipTag("대한제국", "Korean Empire"), ChipTag("개화기", "개화기")],  # tags 순서 그대로, 영어가 없으면 한국어
        "building": [ChipTag("붉은 벽돌", "붉은 벽돌")],
    }
    assert got == InMemoryAxisVectors(rows).place_tags(1, MODEL)
    assert PostgresAxisVectors(engine).place_tags(99, MODEL) == {}
