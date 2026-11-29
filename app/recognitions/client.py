"""사진 인식 외부 연동 (client 층).

여기는 "사진을 주면 어느 장소인지 예측해 주는" 쪽이다. 결과는 가능성이 높은 순서의 예측 목록이다.
확정안(Q-27 A안): Azure AI Vision으로 사진을 벡터로 바꾸고, DB(pgvector)의 장소 사진 벡터
(place_image_embeddings, AI 레포 build_index.py가 채움)와 비교해 가장 비슷한 장소들을 고른다.

지금은 Azure·DB가 없어서 StubRecognizer가 임시 결과를 만든다. 모드는 환경변수 RECOGNITION_STUB_MODE:
- fixed    (기본) 늘 1번 장소(환구단)로 성공. 데모가 끊기지 않게
- location 현재 위치에서 STUB_MATCH_RADIUS_M 안에 장소가 있으면 그 장소로 성공, 아니면 실패 + 가까운 순 후보
- fail     늘 실패 + 후보 (인식 실패 화면 S11 시험용)

실제 연결 때 할 일: AzureVisionRecognizer를 만들어 predict만 채우고 get_recognizer가 그것을 돌려주게 한다.
  1) 사진 → Azure Vision vectorizeImage (모델 버전 VISION_MODEL_VERSION) → 길이 1로 정규화
  2) SELECT place_id, 1 - (embedding <=> :v) AS similarity FROM place_image_embeddings
     WHERE model_version = :ver ORDER BY embedding <=> :v LIMIT 20  → 장소별 최고 유사도로 묶어 상위 몇 곳
  3) 위치가 있으면 멀리 떨어진 장소를 빼거나 점수를 낮춘다 (REC-04)
service와 router는 그대로 둔다.
"""

from dataclasses import dataclass
from typing import Protocol

from app.core.geo import distance_m
from app.places.repository import PlaceRepository, get_place_repository
from app.recognitions import config


@dataclass(frozen=True)
class Prediction:
    place_id: int
    confidence: float  # 0~1. 확률이 아니라 유사도 (화면에 %로 보여 주지 않음, AI README)


class Recognizer(Protocol):
    def predict(self, image: bytes, lat: float | None, lng: float | None) -> list[Prediction]:
        """가능성이 높은 순서의 예측 목록 (최소 1개)."""
        ...


class StubRecognizer:
    """임시 인식기. 사진 내용은 보지 않는다."""

    def __init__(self, places: PlaceRepository, mode: str = config.STUB_MODE) -> None:
        self.places = places
        self.mode = mode

    def predict(self, image: bytes, lat: float | None, lng: float | None) -> list[Prediction]:
        places = self.places.list_places()
        if lat is not None and lng is not None:
            ordered = sorted(places, key=lambda p: (distance_m(lat, lng, p.lat, p.lng), p.id))
            nearest = distance_m(lat, lng, ordered[0].lat, ordered[0].lng)
        else:
            first = self.places.get_place(config.STUB_FIXED_PLACE_ID) or places[0]
            ordered = [first] + sorted(
                (p for p in places if p.id != first.id), key=lambda p: (distance_m(first.lat, first.lng, p.lat, p.lng), p.id)
            )
            nearest = None

        if self.mode == "fail":
            top = 0.42
        elif self.mode == "location" and nearest is not None:
            top = 0.9 if nearest <= config.STUB_MATCH_RADIUS_M else 0.45
        else:  # fixed (위치 없이 location 모드도 여기)
            top = 0.9
        # 1등은 top, 뒤 후보는 기준값보다 낮게 조금씩 내려간다
        scores = [top] + [round(min(top, 0.45) - 0.07 * i, 2) for i in range(1, 4)]
        return [Prediction(p.id, score) for p, score in zip(ordered[:4], scores)]


def get_recognizer() -> Recognizer:
    return StubRecognizer(get_place_repository())
