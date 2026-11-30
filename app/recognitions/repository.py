"""사진 인식 기록 (repository 층, 임시: 메모리).

DB 테이블: recognition_logs (recognition_id, user_id, image_url, predicted_place_id, confidence,
is_success, candidates, selected_place_id, created_at). 인식이 잘 맞는지 확인할 때 쓴다 (REC-06).
사진은 저장하지 않는다. 사진 보관은 학습 활용에 동의한 사람만, Blob이 준비되면 (Q-47, REC-07).
"""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime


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


_repository = RecognitionLogRepository()


def get_recognition_log_repository() -> RecognitionLogRepository:
    return _repository
