"""진짜 인식기(AzureVisionRecognizer) 테스트. AI 파트 연결자료 test_client.py를 지금 구조로 옮겼다.

진짜 Azure와 DB에는 접속하지 않는다.
- Azure: httpx.MockTransport로 정해 둔 응답을 돌려준다.
- DB: InMemoryReferenceVectors (SQL은 test_references_postgres.py에서 진짜 PostgreSQL이 있을 때만 시험).
참조 벡터는 3차원으로 줄여 쓰고, 장소 좌표는 진짜 장소 데이터(places.json)를 쓴다.
"""

import math

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.db import sqlalchemy_url
from app.main import app
from app.places.repository import get_place_repository
from app.recognitions import config
from app.recognitions.client import (
    AzureVisionRecognizer,
    Prediction,
    RecognitionUnavailable,
    UnsupportedForRecognition,
    get_recognizer,
    nearby_place_ids,
    rank,
)
from app.recognitions.references import InMemoryReferenceVectors, to_pgvector
from app.recognitions.vision import AzureVisionClient, ImageUnreadable, VisionError, normalize

VERSION = config.VISION_MODEL_VERSION
NEAR_GWANGHWAMUN = (37.5758, 126.9768)  # 광화문(2)에서 약 20m
NEAR_PAIJAI = (37.5656, 126.9735)  # 배재학당(7) 바로 앞, 구세군(10) 약 190m
GANGNAM = (37.4979, 127.0276)  # 우리 장소가 근처에 없음
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00"


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


class FakeVision:
    """정해 둔 벡터를 돌려주고 몇 번 불렸는지 센다."""

    def __init__(self, vector=None, error=None):
        self.vector = vector or unit([0.1, 1, 0.1])  # 배재학당(7) 참조와 가장 비슷한 사진
        self.error = error
        self.calls = 0

    def embed_image(self, image):
        self.calls += 1
        if self.error:
            raise self.error
        return self.vector


def vectors():
    return InMemoryReferenceVectors(
        {
            2: [(VERSION, [1, 0, 0])],
            7: [(VERSION, [0, 1, 0]), (VERSION, [0.6, 0.8, 0])],
            10: [(VERSION, [0, 0, 1])],
            3: [("2099-01-01", [0, 1, 0])],  # 다른 모델 버전: 비교하지 않음
        }
    )


def recognizer(vision=None, refs=None):
    return AzureVisionRecognizer(get_place_repository(), refs or vectors(), vision or FakeVision())


def vision_client(status, body=None, raise_error=None):
    def handler(request):
        if raise_error:
            raise raise_error
        assert request.url.params["model-version"] == VERSION
        assert request.url.params["api-version"] == "2024-02-01"
        assert request.headers["Ocp-Apim-Subscription-Key"] == "fake-key"
        return httpx.Response(status, json=body or {})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return AzureVisionClient("https://fake.cognitiveservices.azure.com/", "fake-key", http)


# ---------------------------------------------------------------- 후보 장소


def test_candidates_within_radius_nearest_first():
    assert nearby_place_ids(*NEAR_PAIJAI, get_place_repository(), 300)[:2] == [7, 10]


def test_candidates_radius_is_applied():
    assert nearby_place_ids(*NEAR_PAIJAI, get_place_repository(), 100) == [7]  # 구세군(약 190m)이 빠진다


def test_candidates_none_when_far():
    assert nearby_place_ids(*GANGNAM, get_place_repository(), 300) == []


def test_candidates_all_without_location():
    ids = nearby_place_ids(None, None, get_place_repository(), 300)
    assert ids == sorted(p.id for p in get_place_repository().list_places())  # 위치 권한 거부 등


# ---------------------------------------------------------------- 점수 순서


def test_rank_top_k_and_tie_order():
    assert rank({5: 0.7, 3: 0.9, 9: 0.7, 1: 0.2}, 3) == [Prediction(3, 0.9), Prediction(5, 0.7), Prediction(9, 0.7)]


def test_rank_clips_to_0_1():
    assert rank({1: 1.0000001, 2: -0.1}, 3) == [Prediction(1, 1.0), Prediction(2, 0.0)]


def test_in_memory_vectors_use_best_reference_and_same_version():
    refs = vectors()
    assert refs.places_with_vectors([2, 3, 7], VERSION) == {2, 7}
    assert refs.best_scores([7, 10], VERSION, [0.6, 0.8, 0]) == pytest.approx({7: 1.0, 10: 0.0})


def test_to_pgvector():
    assert to_pgvector([0.5, 1]) == "[0.5,1.0]"


def test_sqlalchemy_url_uses_psycopg3():
    assert sqlalchemy_url("postgresql://u:p@h:5432/db?sslmode=require") == "postgresql+psycopg://u:p@h:5432/db?sslmode=require"


# ---------------------------------------------------------------- 사진 → 벡터 (Azure AI Vision)


def test_normalize_makes_length_one():
    assert normalize([3, 4]) == pytest.approx([0.6, 0.8])


def test_embed_image_returns_unit_vector():
    v = vision_client(200, {"vector": [2.0] * 1024}).embed_image(JPEG)
    assert len(v) == 1024
    assert math.sqrt(sum(x * x for x in v)) == pytest.approx(1.0)


@pytest.mark.parametrize("status", [401, 429, 500])  # 키 틀림, 요청이 너무 많음, Azure 오류
def test_embed_image_raises_on_error_status(status):
    with pytest.raises(VisionError):
        vision_client(status, {"error": "x"}).embed_image(JPEG)


def test_embed_image_bad_photo_is_unreadable():
    with pytest.raises(ImageUnreadable):
        vision_client(400, {"error": {"code": "InvalidImageSize"}}).embed_image(JPEG)


def test_embed_image_raises_on_timeout():
    with pytest.raises(VisionError):
        vision_client(200, raise_error=httpx.ReadTimeout("timeout")).embed_image(JPEG)


def test_embed_image_raises_on_wrong_length():
    with pytest.raises(VisionError):
        vision_client(200, {"vector": [1.0] * 512}).embed_image(JPEG)


# ---------------------------------------------------------------- predict


def test_predict_picks_best_nearby_place():
    vision = FakeVision()
    predictions = recognizer(vision).predict(JPEG, *NEAR_PAIJAI)
    assert [p.place_id for p in predictions] == [7, 10]  # 광화문은 반경 밖
    assert vision.calls == 1


def test_predict_without_location_uses_all_places():
    predictions = recognizer(FakeVision([1.0, 0.0, 0.0])).predict(JPEG, None, None)  # 광화문(2) 참조와 같은 사진
    assert predictions[0] == Prediction(2, 1.0)
    assert len(predictions) == 3


def test_predict_top_k_is_configurable(monkeypatch):
    monkeypatch.setattr(config, "CANDIDATE_COUNT", 1)
    assert len(recognizer().predict(JPEG, None, None)) == 1


def test_predict_radius_is_configurable(monkeypatch):
    monkeypatch.setattr(config, "RADIUS_M", 100)
    assert [p.place_id for p in recognizer().predict(JPEG, *NEAR_PAIJAI)] == [7]


def test_predict_no_nearby_place_skips_azure():
    vision = FakeVision()
    assert recognizer(vision).predict(JPEG, *GANGNAM) == []
    assert vision.calls == 0


def test_predict_no_reference_vectors_skips_azure(monkeypatch):
    monkeypatch.setattr(config, "VISION_MODEL_VERSION", "2030-01-01")  # 이 버전의 참조 벡터는 없음
    vision = FakeVision()
    assert recognizer(vision).predict(JPEG, *NEAR_GWANGHWAMUN) == []
    assert vision.calls == 0


def test_predict_azure_failure_is_unavailable():
    with pytest.raises(RecognitionUnavailable):
        recognizer(FakeVision(error=VisionError("응답 429"))).predict(JPEG, *NEAR_GWANGHWAMUN)


def test_predict_db_failure_is_unavailable():
    from sqlalchemy.exc import OperationalError

    class BrokenVectors(InMemoryReferenceVectors):
        def places_with_vectors(self, place_ids, model_version):
            raise OperationalError("SELECT", {}, Exception("connection refused"))

    with pytest.raises(RecognitionUnavailable):
        recognizer(refs=BrokenVectors()).predict(JPEG, *NEAR_GWANGHWAMUN)


def test_predict_rejects_heic_before_azure():
    vision = FakeVision()
    with pytest.raises(UnsupportedForRecognition):
        recognizer(vision).predict(HEIC, None, None)
    assert vision.calls == 0


# ---------------------------------------------------------------- API까지 (service가 오류를 응답으로 바꾸는지)

client = TestClient(app)


def post(rec, content=JPEG, data=None):
    app.dependency_overrides[get_recognizer] = lambda: rec
    return client.post("/api/v1/recognitions", files={"image": ("photo.jpg", content, "image/jpeg")}, data=data)


def test_api_matched_with_real_recognizer():
    body = post(recognizer(FakeVision([0.6, 0.8, 0])), data={"lat": NEAR_PAIJAI[0], "lng": NEAR_PAIJAI[1]}).json()
    assert (body["status"], body["place_id"], body["candidates"]) == ("matched", 7, [])


def test_api_low_score_returns_candidates():
    body = post(recognizer(FakeVision(unit([0, 1, 1]))), data={"lat": NEAR_PAIJAI[0], "lng": NEAR_PAIJAI[1]}).json()
    assert body["status"] == "not_matched"  # 0.71 < 0.85
    assert [c["place_id"] for c in body["candidates"]] == [7, 10]


def test_api_no_nearby_place_is_not_matched_without_candidates():
    body = post(recognizer(), data={"lat": GANGNAM[0], "lng": GANGNAM[1]}).json()
    assert (body["status"], body["place_id"], body["confidence"], body["candidates"]) == ("not_matched", None, 0.0, [])


@pytest.mark.parametrize(
    ("rec", "content", "status", "code"),
    [
        (lambda: recognizer(FakeVision(error=VisionError("x"))), JPEG, 503, "RECOGNITION_UNAVAILABLE"),
        (lambda: recognizer(FakeVision(error=ImageUnreadable("x"))), JPEG, 422, "IMAGE_UNREADABLE"),
        (lambda: recognizer(), HEIC, 415, "HEIC_NOT_SUPPORTED"),
    ],
)
def test_api_errors(rec, content, status, code):
    res = post(rec(), content=content)
    assert res.status_code == status
    assert res.json()["detail"]["code"] == code
