"""사진 인식 기록 (repository 층).

- RecognitionLogRepository: 메모리. 서버를 다시 켜면 사라진다 (기본, 테스트).
- PostgresRecognitionLogRepository: DB. STORAGE=db일 때. 두 클래스는 함수 이름과 결과가 같다.

DB 테이블: recognition_logs (log_id, user_id, predicted_place_id, confidence, is_success, candidates,
selected_place_id, model_version, image_path, created_at). 인식이 잘 맞는지 확인할 때 쓴다 (REC-06).
DB 버전은 model_version에 그때의 VISION_MODEL_VERSION을 같이 적는다 (모델을 바꾼 뒤 정확도를 비교하려고).
장소 번호는 places를 가리키므로(FK) DB에 장소 데이터가 먼저 들어 있어야 한다.
사진은 저장하지 않는다. 사진 보관은 학습 활용에 동의한 사람만, Blob이 준비되면 (Q-47, REC-07).
"""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import Engine, text

from app.core.storage import db_engine
from app.recognitions import config


@dataclass(frozen=True)
class RecognitionLog:
    id: int
    user_id: int | None  # 비회원이면 None
    predicted_place_id: int | None  # 근처에 장소가 없어 예측이 없으면 None
    confidence: float
    is_success: bool
    candidates: tuple[int, ...]  # 실패 때 보여 준 후보 장소
    selected_place_id: int | None = None  # 사용자가 후보에서 고른 장소 (API 4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class RecognitionLogRepository:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[int, RecognitionLog] = {}
        self._next_id = 1

    def add(self, **values) -> RecognitionLog:
        with self._lock:
            log = RecognitionLog(id=self._next_id, **values)
            self._items[log.id] = log
            self._next_id += 1
            return log

    def get(self, recognition_id: int) -> RecognitionLog | None:
        return self._items.get(recognition_id)

    def select(self, recognition_id: int, place_id: int) -> None:
        with self._lock:
            self._items[recognition_id] = replace(self._items[recognition_id], selected_place_id=place_id)

    def forget_user(self, user_id: int) -> None:
        """회원 탈퇴 때 기록에서 회원 번호만 지운다 (인식 품질 통계는 남김)."""
        with self._lock:
            for key, log in list(self._items.items()):
                if log.user_id == user_id:
                    self._items[key] = replace(log, user_id=None)


class PostgresRecognitionLogRepository:
    """DB 테이블 recognition_logs. 회원이 탈퇴하면 user_id만 비고 기록은 남는다 (FK ON DELETE SET NULL)."""

    _SELECT = (
        "SELECT log_id AS id, user_id, predicted_place_id, confidence, is_success, candidates, "
        "selected_place_id, created_at FROM recognition_logs"
    )

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _to_log(row) -> RecognitionLog:
        return RecognitionLog(**{**row, "candidates": tuple(row["candidates"])})

    def add(self, **values) -> RecognitionLog:
        values = {"selected_place_id": None, **values}
        values["candidates"] = list(values["candidates"])
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO recognition_logs (user_id, predicted_place_id, confidence, is_success, candidates, "
                    "selected_place_id, model_version) "
                    "VALUES (:user_id, :predicted_place_id, :confidence, :is_success, :candidates, "
                    ":selected_place_id, :model_version) "
                    "RETURNING log_id AS id, user_id, predicted_place_id, confidence, is_success, candidates, "
                    "selected_place_id, created_at"
                ),
                {**values, "model_version": config.VISION_MODEL_VERSION[:20]},
            ).mappings().one()
        return self._to_log(row)

    def get(self, recognition_id: int) -> RecognitionLog | None:
        with self.engine.connect() as conn:
            row = conn.execute(text(f"{self._SELECT} WHERE log_id = :id"), {"id": recognition_id}).mappings().first()
        return self._to_log(row) if row else None

    def select(self, recognition_id: int, place_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE recognition_logs SET selected_place_id = :place_id WHERE log_id = :id"),
                {"id": recognition_id, "place_id": place_id},
            )

    def forget_user(self, user_id: int) -> None:
        """회원 탈퇴 때 기록에서 회원 번호만 지운다 (인식 품질 통계는 남김)."""
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE recognition_logs SET user_id = NULL WHERE user_id = :user_id"), {"user_id": user_id})


_repository = RecognitionLogRepository()


@lru_cache
def _postgres_repository(engine: Engine) -> PostgresRecognitionLogRepository:
    return PostgresRecognitionLogRepository(engine)


def get_recognition_log_repository() -> RecognitionLogRepository | PostgresRecognitionLogRepository:
    """서버 전체가 함께 쓰는 인식 기록 저장소. STORAGE=db면 DB, 아니면 메모리."""
    engine = db_engine()
    return _postgres_repository(engine) if engine is not None else _repository
