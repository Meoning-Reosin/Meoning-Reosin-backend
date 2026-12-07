"""TMAP 보행자 경로를 DB에 오래 기억한다 (walk_paths 테이블, Alembic 0008).

서버 메모리에만 기억하면 배포·재시작·서버 대수만큼 같은 길을 다시 묻게 되어 TMAP 무료 한도(하루 1,000건)를
매일 넘었다 (12/7). 장소 사이 길은 정해진 몇백 가지라, 한 번 받은 길을 DB에 두면 다시 묻지 않는다.

- 열쇠: 출발·도착 좌표를 소수 넷째 자리(≈10m)로 반올림해 10,000을 곱한 정수 4개 (TmapApi 캐시 열쇠와 같다)
- 값: 걷는 거리(m), 시간(초), 길 좌표 [[위도, 경도], ...]
- 사용자의 현재 위치처럼 매번 다른 좌표는 넣지 않는다 (TmapApi.walk(persist=False))

DB가 없거나 테이블이 아직 없으면(0008 적용 전) 경고만 남기고 메모리 기억만 쓴다. 길 찾기는 계속 된다.
"""

import json
import logging
from typing import Protocol

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.storage import db_engine

log = logging.getLogger(__name__)

Key = tuple[tuple[float, float], tuple[float, float]]  # ((출발 위도, 경도), (도착 위도, 경도)), 소수 넷째 자리


def _ints(key: Key) -> dict:
    (slat, slng), (elat, elng) = key
    return {
        "slat": round(slat * 10_000),
        "slng": round(slng * 10_000),
        "elat": round(elat * 10_000),
        "elng": round(elng * 10_000),
    }


class WalkStore(Protocol):
    def get(self, key: Key) -> tuple[int, int, tuple[tuple[float, float], ...]] | None:
        """(거리 m, 시간 초, 길 좌표) 또는 None"""
        ...

    def put(self, key: Key, distance_m: int, seconds: int, path: tuple[tuple[float, float], ...]) -> None: ...


class MemoryWalkStore:
    """테스트·DB 없는 환경용"""

    def __init__(self) -> None:
        self.rows: dict[Key, tuple[int, int, tuple[tuple[float, float], ...]]] = {}

    def get(self, key: Key):
        return self.rows.get(key)

    def put(self, key: Key, distance_m: int, seconds: int, path) -> None:
        self.rows[key] = (distance_m, seconds, tuple(path))


_GET = text(
    """
    SELECT distance_m, seconds, path FROM walk_paths
    WHERE start_lat_e4 = :slat AND start_lng_e4 = :slng AND end_lat_e4 = :elat AND end_lng_e4 = :elng
    """
)
_PUT = text(
    """
    INSERT INTO walk_paths (start_lat_e4, start_lng_e4, end_lat_e4, end_lng_e4, distance_m, seconds, path)
    VALUES (:slat, :slng, :elat, :elng, :distance_m, :seconds, CAST(:path AS jsonb))
    ON CONFLICT (start_lat_e4, start_lng_e4, end_lat_e4, end_lng_e4)
    DO UPDATE SET distance_m = EXCLUDED.distance_m, seconds = EXCLUDED.seconds, path = EXCLUDED.path, fetched_at = now()
    """
)


class PostgresWalkStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get(self, key: Key):
        try:
            with self.engine.connect() as conn:
                row = conn.execute(_GET, _ints(key)).first()
        except SQLAlchemyError as e:
            log.warning("저장해 둔 걷는 길을 읽지 못했습니다 (메모리 기억만 씀): %s", type(e).__name__)
            return None
        if row is None:
            return None
        path = row.path if isinstance(row.path, list) else json.loads(row.path)
        return int(row.distance_m), int(row.seconds), tuple((float(lat), float(lng)) for lat, lng in path)

    def put(self, key: Key, distance_m: int, seconds: int, path) -> None:
        params = {**_ints(key), "distance_m": distance_m, "seconds": seconds, "path": json.dumps([list(p) for p in path])}
        try:
            with self.engine.begin() as conn:
                conn.execute(_PUT, params)
        except SQLAlchemyError as e:
            log.warning("걷는 길을 저장하지 못했습니다 (메모리 기억만 씀): %s", type(e).__name__)


def default_walk_store() -> WalkStore | None:
    """STORAGE=db이고 DATABASE_URL이 있으면 DB. 아니면 None (메모리 기억만)."""
    engine = db_engine()
    return PostgresWalkStore(engine) if engine is not None else None

