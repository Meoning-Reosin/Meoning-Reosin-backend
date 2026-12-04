"""근거 문단 검색 SQL을 진짜 PostgreSQL(pgvector)에서 시험한다.

TEST_DATABASE_URL이 있을 때만 돈다 (평소에는 건너뜀). 운영 DB가 아니라 비워도 되는 시험용 DB를 쓴다.
테이블 place_paragraph_test를 만들었다가 지운다.
    TEST_DATABASE_URL=postgresql://계정:비밀번호@127.0.0.1:5432/test python -m pytest tests/recommendations/test_paragraphs_postgres.py

같은 줄을 InMemoryParagraphs(파이썬 계산)에도 넣고 결과가 같은지 본다.
"""

import math
import os
import random
import re

import pytest
from sqlalchemy import create_engine, text

from app.core.db import sqlalchemy_url
from app.recognitions.references import to_pgvector
from app.recommendations import paragraphs
from app.recommendations.paragraphs import InMemoryParagraphs, ParagraphRow, PostgresParagraphs

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")

TABLE = "place_paragraph_test"
MODEL = "text-embedding-3-small"
DIM = 1536


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine(sqlalchemy_url(URL))
    for name in ("_NEAREST", "_CLOSEST_PAIRS", "_SEARCH"):
        sql = re.sub(r"\bplace_paragraph\b", TABLE, str(getattr(paragraphs, name)))
        monkeypatch.setattr(paragraphs, name, text(sql))
    with eng.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
        conn.execute(
            text(
                f"CREATE TABLE {TABLE} (paragraph_id bigserial PRIMARY KEY, place_id integer NOT NULL, "
                "source varchar NOT NULL, seq integer NOT NULL, content_ko text NOT NULL, model_version varchar NOT NULL, "
                f"embedding vector({DIM}) NOT NULL, created_at timestamptz DEFAULT now(), "
                "UNIQUE(place_id, source, seq, model_version))"
            )
        )
    yield eng
    with eng.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
    eng.dispose()


def insert(engine, rows: list[ParagraphRow]) -> None:
    with engine.begin() as conn:
        for r in rows:
            conn.execute(
                text(
                    f"INSERT INTO {TABLE} (paragraph_id, place_id, source, seq, content_ko, model_version, embedding) "
                    "VALUES (:id, :p, :s, :q, :c, :m, CAST(:e AS vector))"
                ),
                {"id": r.paragraph_id, "p": r.place_id, "s": r.source, "q": r.seq, "c": r.content, "m": r.model_version, "e": to_pgvector(r.embedding)},
            )


def test_postgres_matches_python(engine):
    random.seed(1)
    next_id = iter(range(1, 1000))

    def row(place_id, seq, source="script", model_version=MODEL):
        return ParagraphRow(next(next_id), place_id, source, seq, f"장소{place_id} 문단{seq}", model_version, unit([random.gauss(0, 1) for _ in range(DIM)]))

    rows = [row(1, s) for s in (1, 2, 3, 4)] + [row(7, s) for s in (1, 2, 3)] + [row(9, 1)]
    rows += [row(1, 1, model_version="old-model"), row(7, 1, source="intro")]  # 다른 모델 버전·다른 원본은 비교하지 않는다
    insert(engine, rows)
    pg, mem = PostgresParagraphs(engine), InMemoryParagraphs(rows)
    query = unit([random.gauss(0, 1) for _ in range(DIM)])

    # 한 장소에서 벡터와 가까운 k개
    got = pg.nearest(1, query, 3, "script", MODEL)
    want = mem.nearest(1, query, 3, "script", MODEL)
    assert [p.paragraph_id for p in got] == [p.paragraph_id for p in want]
    assert [p.similarity for p in got] == pytest.approx([p.similarity for p in want], abs=1e-5)
    assert [p.content for p in got] == [p.content for p in want] and all(p.place_id == 1 and p.source == "script" for p in got)
    assert pg.nearest(1, query, 10, "script", MODEL) and len(pg.nearest(1, query, 10, "script", MODEL)) == 4
    assert pg.nearest(99, query, 3, "script", MODEL) == []
    assert pg.nearest(1, query, 3, "script", "other") == []
    assert [p.place_id for p in pg.nearest(7, query, 5, "intro", MODEL)] == [7]

    # 두 장소 문단의 가장 가까운 짝 k개
    got_pairs = pg.closest_pairs(1, 7, 3, "script", MODEL)
    want_pairs = mem.closest_pairs(1, 7, 3, "script", MODEL)
    assert [(a.paragraph_id, b.paragraph_id) for a, b in got_pairs] == [(a.paragraph_id, b.paragraph_id) for a, b in want_pairs]
    assert [a.similarity for a, _ in got_pairs] == pytest.approx([a.similarity for a, _ in want_pairs], abs=1e-5)
    assert all(a.place_id == 1 and b.place_id == 7 and a.source == b.source == "script" for a, b in got_pairs)
    assert pg.closest_pairs(1, 99, 3, "script", MODEL) == []
    assert pg.closest_pairs(1, 7, 3, "script", "other") == []

    # 모든 장소에서 벡터와 가까운 k개 (챗봇)
    got = pg.search(query, 5, "script", MODEL)
    want = mem.search(query, 5, "script", MODEL)
    assert [p.paragraph_id for p in got] == [p.paragraph_id for p in want]
    assert [p.similarity for p in got] == pytest.approx([p.similarity for p in want], abs=1e-5)
    assert all(p.source == "script" for p in got)
    assert pg.search(query, 5, "script", "other") == []
