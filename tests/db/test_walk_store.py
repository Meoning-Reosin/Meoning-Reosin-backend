"""걷는 길 DB 저장소 (walk_paths, Alembic 0008). TEST_DATABASE_URL이 있을 때만 돈다."""

import pytest
from sqlalchemy import create_engine, text

from app.external.walk_store import PostgresWalkStore

KEY = ((37.5658, 126.975), (37.5662, 126.977))
PATH = ((37.5658, 126.975), (37.5665, 126.976), (37.5662, 126.977))


@pytest.fixture
def store(db_engine):
    with db_engine.begin() as conn:
        conn.execute(text("TRUNCATE walk_paths"))
    return PostgresWalkStore(db_engine)


def test_put_and_get(store):
    assert store.get(KEY) is None
    store.put(KEY, 850, 660, PATH)
    assert store.get(KEY) == (850, 660, PATH)


def test_put_again_updates(store):
    store.put(KEY, 850, 660, PATH)
    store.put(KEY, 900, 700, PATH[:2])
    assert store.get(KEY) == (900, 700, PATH[:2])


def test_missing_table_does_not_break(db_engine):
    """0008 적용 전 DB여도 오류 없이 None (메모리 기억만)"""
    broken = create_engine(db_engine.url.set(database="no_such_database_for_walk_store"))
    s = PostgresWalkStore(broken)
    assert s.get(KEY) is None
    s.put(KEY, 1, 1, PATH)  # 예외 없이 지나감
