"""서비스 데이터를 메모리에 둘지 DB에 둘지 고른다.

STORAGE=db 이고 DATABASE_URL이 있을 때만 DB를 쓴다. 기본은 memory라서,
DB에 테이블을 만들기 전(alembic upgrade head 전)에 배포해도 서버가 깨지지 않는다.

각 기능의 get_..._repository()가 이 함수를 보고 메모리 저장소나 DB 저장소를 돌려준다.
service와 router는 어느 쪽인지 모른다 (두 저장소의 함수 이름과 결과가 같다).
"""

from sqlalchemy import Engine

from app.core.config import get_settings
from app.core.db import get_engine


def db_engine() -> Engine | None:
    """DB 저장을 쓸 때만 엔진, 아니면 None."""
    if get_settings().storage.strip().lower() != "db":
        return None
    return get_engine()
