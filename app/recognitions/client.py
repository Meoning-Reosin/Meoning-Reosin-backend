"""사진 인식 외부 연동 (client 층).

"사진을 주면 어느 장소인지 예측해 주는" 쪽이다. 결과는 가능성이 높은 순서의 예측 목록이다.
성공·실패 판정과 후보 고르기는 service가 한다.

인식기 두 가지 (get_recognizer가 고름, 환경변수 RECOGNITION_ENGINE = auto / azure / stub)
- AzureVisionRecognizer: 진짜 인식 (Q-27 A안, AI 파트 연결자료 client.py를 이 구조로 옮김)
    1. 위치가 있으면 반경(RECOGNITION_RADIUS_M) 안의 장소만 후보, 없으면 전체 장소
       후보가 0곳이면 Azure를 부르지 않고 빈 목록 → service가 "인식 실패, 후보 없음"
    2. 후보 중 참조 벡터가 있는 장소만 남김 (없으면 Azure를 부르지 않고 빈 목록. build_index.py를 돌렸는지 확인)
    3. 사진 → Azure AI Vision → 벡터 (길이 1)
    4. DB(pgvector)에서 장소별 최고 유사도 → 높은 순 (같으면 장소 번호 작은 순) 상위 몇 곳
- StubRecognizer: 임시 인식. Azure 키나 DATABASE_URL이 없을 때 (로컬 개발, 데모). 사진은 보지 않는다.
    RECOGNITION_STUB_MODE = fixed(늘 1번 장소로 성공) / location(반경 안 장소면 성공) / fail(늘 실패 + 후보)
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.geo import distance_m
from app.places.repository import PlaceRepository, get_place_repository
from app.recognitions import config
from app.recognitions.image_type import detect_image_type
from app.recognitions.references import PostgresReferenceVectors, ReferenceVectors
from app.recognitions.vision import AzureVisionClient, VisionError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Prediction:
    place_id: int
    confidence: float  # 0~1. 확률이 아니라 유사도 (화면에 %로 보여 주지 않음, AI README)


class RecognitionUnavailable(Exception):
    """인식 서비스(Azure·DB)를 지금 쓸 수 없음 → 503, 잠시 후 다시"""


class UnsupportedForRecognition(Exception):
    """인식기가 받지 않는 사진 형식 (Azure는 HEIC를 받지 않음) → 415"""


class Recognizer(Protocol):
    def predict(self, image: bytes, lat: float | None, lng: float | None) -> list[Prediction]:
        """가능성이 높은 순서의 예측 목록. 근처에 장소가 없으면 빈 목록."""
        ...


def nearby_place_ids(lat: float | None, lng: float | None, places: PlaceRepository, radius_m: int) -> list[int]:
    """위치가 있으면 반경 안의 장소를 가까운 순으로, 없으면(위치 권한 거부 등) 전체 장소를 번호 순으로."""
    if lat is None or lng is None:
        return sorted(p.id for p in places.list_places())
    nearby = [(distance_m(lat, lng, p.lat, p.lng), p.id) for p in places.list_places()]
    return [place_id for d, place_id in sorted(nearby) if d <= radius_m]


def rank(scores: dict[int, float], top_k: int) -> list[Prediction]:
    """점수 높은 순, 같으면 장소 번호 작은 순. 응답은 0~1만 허용하므로 범위를 넘으면 자른다."""
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    return [Prediction(place_id, min(1.0, max(0.0, score))) for place_id, score in ranked]


class AzureVisionRecognizer:
    def __init__(self, places: PlaceRepository, vectors: ReferenceVectors, vision: AzureVisionClient) -> None:
        self.places = places
        self.vectors = vectors
        self.vision = vision

    def predict(self, image: bytes, lat: float | None, lng: float | None) -> list[Prediction]:
        if detect_image_type(image) == "heic":
            raise UnsupportedForRecognition("heic")

        # 1. 후보 장소 (근처에 우리 장소가 없으면 Azure를 부르지 않는다)
        candidates = nearby_place_ids(lat, lng, self.places, config.RADIUS_M)
        if not candidates:
            return []
        version = config.VISION_MODEL_VERSION
        try:
            # 2. 참조 벡터가 있는 장소만 (없으면 Azure를 부르지 않는다)
            with_vectors = self.vectors.places_with_vectors(candidates, version)
            if not with_vectors:
                logger.warning("참조 벡터 없음: 후보 %s, 모델 버전 %s (build_index.py를 돌렸는지 확인)", candidates, version)
                return []
            # 3. 사진 → 벡터
            query = self.vision.embed_image(image)
            # 4. 비교 → 상위 몇 곳
            scores = self.vectors.best_scores([p for p in candidates if p in with_vectors], version, query)
        except VisionError as e:
            logger.warning("Azure AI Vision 실패: %s", e)
            raise RecognitionUnavailable("vision") from e
        except SQLAlchemyError as e:
            logger.warning("참조 벡터 DB 조회 실패: %s", type(e).__name__)
            raise RecognitionUnavailable("database") from e
        return rank(scores, config.CANDIDATE_COUNT)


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
            top = 0.9 if nearest <= config.RADIUS_M else 0.45
        else:  # fixed (위치 없이 location 모드도 여기)
            top = 0.9
        # 1등은 top, 뒤 후보는 기준값보다 낮게 조금씩 내려간다
        scores = [top] + [round(min(top, 0.45) - 0.07 * i, 2) for i in range(1, 4)]
        return [Prediction(p.id, score) for p, score in zip(ordered[:4], scores)]


def use_azure() -> bool:
    if config.ENGINE == "stub":
        return False
    configured = get_settings().vision_configured
    if config.ENGINE == "azure" and not configured:
        logger.warning("RECOGNITION_ENGINE=azure인데 AZURE_VISION_ENDPOINT·AZURE_VISION_KEY·DATABASE_URL 중 빈 값이 있어 임시 인식기를 씀")
    return configured


@lru_cache
def _azure_recognizer() -> AzureVisionRecognizer:
    """서버 전체가 하나를 함께 쓴다 (Azure HTTP 연결과 DB 연결을 다시 쓰려고)."""
    settings = get_settings()
    return AzureVisionRecognizer(
        get_place_repository(),
        PostgresReferenceVectors(get_engine()),
        AzureVisionClient(settings.azure_vision_endpoint, settings.azure_vision_key),
    )


def get_recognizer() -> Recognizer:
    if use_azure():
        return _azure_recognizer()
    return StubRecognizer(get_place_repository())
