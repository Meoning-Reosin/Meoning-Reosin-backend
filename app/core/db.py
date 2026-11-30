"""PostgreSQL 연결 (SQLAlchemy 2 + psycopg 3).

지금은 사진 인식이 참조 벡터(place_image_embeddings)를 읽을 때만 쓴다. 나머지 저장소는 아직 메모리.
DB로 옮길 때 같은 엔진을 쓰고, 테이블은 Alembic으로 만든다.

DATABASE_URL이 postgresql:// 로 시작해도 psycopg 3 드라이버를 쓰도록 바꿔 끼운다
(AI 레포 .env.example과 같은 주소를 그대로 쓸 수 있게).
"""

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.core.config import get_settings


def sqlalchemy_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


@lru_cache
def get_engine() -> Engine | None:
    """DATABASE_URL이 없으면 None. 연결은 처음 쓸 때 맺는다 (서버는 DB 없이도 켜짐)."""
    url = get_settings().database_url
    if not url:
        return None
    # pool_pre_ping: 오래 놀던 연결이 끊겼으면 새로 맺는다 (Azure는 유휴 연결을 끊는다)
    return create_engine(sqlalchemy_url(url), pool_pre_ping=True, pool_size=5, max_overflow=5)
