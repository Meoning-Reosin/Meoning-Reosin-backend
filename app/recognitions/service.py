"""사진 인식 업무 규칙 (service 층).

- 인식기(client)가 돌려준 예측 중 1등의 유사도가 기준(CONFIDENCE_THRESHOLD) 이상이면 "인식 성공",
  아니면 "인식 실패"다. 실패해도 오류가 아니라 200 응답이다 (명세서 3번).
- 실패하면 가능성이 높은 순서로 후보를 최대 CANDIDATE_COUNT곳 함께 준다 (REC-08, Q-16).
- 인식할 때마다 기록을 남기고 그 번호(recognition_id)를 돌려준다. 사용자가 후보를 고르면 기록에 더한다 (API 4).
"""

from app.core.errors import AppError
from app.places import errors as _place_errors  # noqa: F401  PLACE_NOT_FOUND 등록
from app.places.repository import PlaceRepository, pick
from app.recognitions import config
from app.recognitions.client import Recognizer
from app.recognitions.repository import RecognitionLogRepository
from app.recognitions.schemas import Candidate, RecognitionResponse, RecognitionStatus


class RecognitionService:
    def __init__(self, recognizer: Recognizer, places: PlaceRepository, logs: RecognitionLogRepository) -> None:
        self.recognizer = recognizer
        self.places = places
        self.logs = logs

    def recognize(
        self, image: bytes, lat: float | None, lng: float | None, *, user_id: int | None, lang: str
    ) -> RecognitionResponse:
        predictions = [p for p in self.recognizer.predict(image, lat, lng) if self.places.get_place(p.place_id)]
        if not predictions:  # 장소 데이터에 없는 장소만 나온 경우 (데이터 실수)
            raise AppError("PLACE_NOT_FOUND")
        top = predictions[0]
        matched = top.confidence >= config.CONFIDENCE_THRESHOLD
        candidates = [] if matched else predictions[: config.CANDIDATE_COUNT]
        log = self.logs.add(
            user_id=user_id,
            predicted_place_id=top.place_id,
            confidence=top.confidence,
            is_success=matched,
            candidates=tuple(c.place_id for c in candidates),
        )
        return RecognitionResponse(
            recognition_id=log.id,
            status=RecognitionStatus.MATCHED if matched else RecognitionStatus.NOT_MATCHED,
            place_id=top.place_id if matched else None,
            confidence=top.confidence,
            candidates=[self._candidate(c.place_id, c.confidence, lang) for c in candidates],
        )

    def select(self, recognition_id: int, place_id: int) -> None:
        """후보에서(또는 검색으로) 고른 장소를 기록한다 (API 4). 안 불러도 화면 흐름은 동작한다."""
        if self.logs.get(recognition_id) is None:
            raise AppError("RECOGNITION_NOT_FOUND")
        if self.places.get_place(place_id) is None:
            raise AppError("PLACE_NOT_FOUND")
        self.logs.select(recognition_id, place_id)

    def _candidate(self, place_id: int, confidence: float, lang: str) -> Candidate:
        place = self.places.get_place(place_id)
        return Candidate(
            place_id=place.id,
            name=pick(place.name, lang),
            name_en=pick(place.name, "en"),
            thumbnail_url=place.thumbnail_url,
            confidence=confidence,
        )
