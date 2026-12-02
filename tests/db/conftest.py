"""DB 저장소 시험 준비.

TEST_DATABASE_URL이 있을 때만 돈다 (없으면 건너뜀). 예:
  docker compose up -d db
  DATABASE_URL=postgresql://dev:dev@127.0.0.1:5432/meoningreosin alembic upgrade head
  TEST_DATABASE_URL=postgresql://dev:dev@127.0.0.1:5432/meoningreosin pytest tests/db

테스트마다 서비스 데이터 테이블을 비운다 (TRUNCATE). 그래서 진짜 데이터가 있는 DB는 쓰지 않는다.
메모리 저장소와 DB 저장소에 같은 시험을 돌려 두 쪽의 동작이 같은지 확인한다.
"""

import os

import pytest
from sqlalchemy import create_engine, inspect, text

from app.core.db import sqlalchemy_url

# 테스트가 비우는 테이블 (장소·AI 테이블은 시험용 장소 몇 개만 넣고 지운다)
_TABLES = ["users", "bookmarks", "places", "email_codes"]


@pytest.fixture(scope="session")
def db_engine():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL이 없어 DB 저장소 시험을 건너뜁니다")
    engine = create_engine(sqlalchemy_url(url))
    if "alembic_version" not in inspect(engine).get_table_names():
        pytest.skip("테스트 DB에 테이블이 없습니다. 먼저 alembic upgrade head를 실행하세요")
    yield engine
    engine.dispose()


@pytest.fixture
def clean_db(db_engine):
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY CASCADE"))
        # 찜 시험용 장소 (bookmarks.place_id는 places를 가리킨다)
        conn.execute(
            text(
                """
                INSERT INTO places (place_id, name_ko, name_en, lat, lng, expected_visit_minutes)
                SELECT n, '장소' || n, 'Place ' || n, 37.56, 126.97, 30 FROM generate_series(1, 10) AS n
                """
            )
        )
    return db_engine
