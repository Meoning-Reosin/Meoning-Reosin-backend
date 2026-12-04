"""코스 담긴 수 기록 (이슈 #44). 추천 코스를 일정에 담거나(API 31) 공개 코스를 따라 걸으면(API 58) 남긴다.

담긴 수 = 그 코스를 일정에 담은 회원 수. 한 사람이 여러 번 담아도 1로 센다 (같은 사람이 눌러서 순위를 올리지 못하게).
일정을 지워도 기록은 남는다. 회원이 탈퇴하면 그 회원의 기록은 지운다.

- CourseAddRepository: 메모리 (기본, 테스트) / PostgresCourseAddRepository: DB 테이블 course_adds (STORAGE=db)
"""

import threading
from functools import lru_cache
from typing import Literal

from sqlalchemy import Engine, text

from app.core.storage import db_engine

CourseType = Literal["curated", "public"]


class CourseAddRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._adds: dict[tuple[str, int, int], int | None] = {}  # (종류, 코스, 회원) → 처음 담은 일정

    def record(self, course_type: CourseType, course_id: int, user_id: int, itinerary_id: int | None) -> None:
        with self._lock:
            self._adds.setdefault((course_type, course_id, user_id), itinerary_id)

    def counts(self, course_type: CourseType) -> dict[int, int]:
        """코스 번호 → 담은 회원 수 (담긴 적 없는 코스는 빠짐)."""
        result: dict[int, int] = {}
        for kind, course_id, _ in list(self._adds):
            if kind == course_type:
                result[course_id] = result.get(course_id, 0) + 1
        return result

    def delete_user(self, user_id: int) -> None:
        with self._lock:
            for key in [k for k in self._adds if k[2] == user_id]:
                del self._adds[key]


class PostgresCourseAddRepository:
    """course_adds. 같은 회원이 다시 담으면 무시한다 (UNIQUE + ON CONFLICT DO NOTHING). 탈퇴는 DB 규칙(CASCADE)으로 지워진다."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def record(self, course_type: CourseType, course_id: int, user_id: int, itinerary_id: int | None) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO course_adds (course_type, course_id, user_id, itinerary_id)
                    VALUES (:t, :c, :u, :i)
                    ON CONFLICT (course_type, course_id, user_id) DO NOTHING
                    """
                ),
                {"t": course_type, "c": course_id, "u": user_id, "i": itinerary_id},
            )

    def counts(self, course_type: CourseType) -> dict[int, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT course_id, count(*) FROM course_adds WHERE course_type = :t GROUP BY course_id"),
                {"t": course_type},
            )
            return {course_id: count for course_id, count in rows}

    def delete_user(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM course_adds WHERE user_id = :u"), {"u": user_id})


_repository = CourseAddRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresCourseAddRepository:
    return PostgresCourseAddRepository(engine)


def get_course_add_repository() -> CourseAddRepository | PostgresCourseAddRepository:
    """서버 전체가 함께 쓰는 저장소 하나. STORAGE=db면 DB, 아니면 메모리. 테스트에서는 dependency_overrides로 바꿔 끼운다."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
