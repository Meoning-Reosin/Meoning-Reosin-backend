import pytest
from fastapi.testclient import TestClient

from app.core.errors import resolve_language
from app.main import app
from app.places.repository import get_place_repository
from app.recognitions import config
from app.recognitions.client import Prediction, StubRecognizer, get_recognizer
from app.recognitions.image_type import detect_image_type
from app.recognitions.repository import RecognitionLogRepository, get_recognition_log_repository

client = TestClient(app)
URL = "/api/v1/recognitions"


class FakeRecognizer:
    """정해 둔 예측을 돌려주고, 받은 위치를 기억한다."""

    def __init__(self, predictions):
        self.predictions = predictions
        self.received = None

    def predict(self, image, lat, lng):
        self.received = {"lat": lat, "lng": lng}
        return self.predictions


@pytest.fixture(autouse=True)
def fresh_logs():
    logs = RecognitionLogRepository()
    app.dependency_overrides[get_recognition_log_repository] = lambda: logs
    yield logs
    app.dependency_overrides.pop(get_recognition_log_repository, None)
    app.dependency_overrides.pop(get_recognizer, None)


def use(recognizer):
    app.dependency_overrides[get_recognizer] = lambda: recognizer
    return recognizer

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 "
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00"
PDF = b"%PDF-1.7\n" + b"\x00" * 16


def upload(content: bytes = JPEG, content_type: str = "image/jpeg", data=None, headers=None):
    return client.post(
        URL,
        files={"image": ("photo.jpg", content, content_type)},
        data=data,
        headers=headers,
    )


@pytest.mark.parametrize(
    ("data", "expected"),
    [(JPEG, "jpeg"), (PNG, "png"), (WEBP, "webp"), (HEIC, "heic"), (PDF, None), (b"RIFF", None)],
)
def test_detect_image_type(data, expected):
    assert detect_image_type(data) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [(None, "ko"), ("en-US,en;q=0.9", "en"), ("ko-KR", "ko"), ("ja", "ko"), ("EN", "en")],
)
def test_resolve_language(header, expected):
    assert resolve_language(header) == expected


def test_matched():
    res = upload()  # 기본 임시 인식기(fixed): 늘 1번 장소
    assert res.status_code == 200
    body = res.json()
    assert (body["status"], body["place_id"], body["confidence"], body["candidates"]) == ("matched", 1, 0.9, [])
    assert body["recognition_id"] == 1


def test_not_matched_returns_three_candidates(fresh_logs):
    use(FakeRecognizer([Prediction(3, 0.2), Prediction(4, 0.15), Prediction(2, 0.1), Prediction(5, 0.05)]))
    body = upload(headers={"Accept-Language": "en"}).json()
    assert (body["status"], body["place_id"], body["confidence"]) == ("not_matched", None, 0.2)
    assert [c["place_id"] for c in body["candidates"]] == [3, 4, 2]
    assert body["candidates"][0]["name"] == body["candidates"][0]["name_en"]  # 영어 화면
    assert body["candidates"][0]["thumbnail_url"] == "/api/v1/media/places/3.jpg"
    log = fresh_logs.get(body["recognition_id"])
    assert (log.is_success, log.candidates) == (False, (3, 4, 2))


def test_threshold_is_configurable(monkeypatch):
    monkeypatch.setattr(config, "CONFIDENCE_THRESHOLD", 0.95)
    res = upload()
    assert res.json()["status"] == "not_matched"


def test_location_is_passed_to_predict():
    fake = use(FakeRecognizer([Prediction(1, 0.9)]))
    res = upload(data={"lat": "37.5658", "lng": "126.9751"})
    assert res.status_code == 200
    assert fake.received == {"lat": 37.5658, "lng": 126.9751}


def test_selection(fresh_logs):
    use(FakeRecognizer([Prediction(3, 0.2), Prediction(4, 0.15)]))
    rid = upload().json()["recognition_id"]
    assert client.post(f"{URL}/{rid}/selection", json={"place_id": 4}).status_code == 204
    assert fresh_logs.get(rid).selected_place_id == 4
    assert client.post(f"{URL}/999/selection", json={"place_id": 4}).json()["detail"]["code"] == "RECOGNITION_NOT_FOUND"
    assert client.post(f"{URL}/{rid}/selection", json={"place_id": 999}).json()["detail"]["code"] == "PLACE_NOT_FOUND"


@pytest.mark.parametrize(
    ("mode", "lat", "lng", "matched", "first"),
    [
        ("fixed", None, None, True, 1),
        ("fail", None, None, False, 1),
        ("location", 37.5655, 126.9733, True, 7),  # 배재학당 바로 앞
        ("location", 37.5547, 126.9707, False, 7),  # 서울역 근처: 300m 안에 장소 없음 → 가까운 순 후보(배재학당 1.2km)
        ("location", None, None, True, 1),  # 위치가 없으면 fixed처럼
    ],
)
def test_stub_modes(mode, lat, lng, matched, first):
    predictions = StubRecognizer(get_place_repository(), mode).predict(b"", lat, lng)
    assert (predictions[0].confidence >= config.CONFIDENCE_THRESHOLD) is matched
    assert predictions[0].place_id == first
    assert all(p.confidence < config.CONFIDENCE_THRESHOLD for p in predictions[1:])
    assert len(predictions) == 4


def test_rejects_only_one_coordinate():
    res = upload(data={"lat": "37.5"})
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "INVALID_LOCATION"


def test_rejects_out_of_range_coordinate():
    res = upload(data={"lat": "91", "lng": "126.9"})
    assert res.status_code == 422


def test_accepts_image_with_generic_content_type():
    # 일부 클라이언트는 application/octet-stream으로 보낸다. 실제 바이트가 이미지면 통과.
    res = upload(content=PNG, content_type="application/octet-stream")
    assert res.status_code == 200


def test_rejects_non_image_disguised_as_jpeg():
    res = upload(content=PDF, content_type="image/jpeg")
    assert res.status_code == 415
    assert res.json()["detail"]["code"] == "UNSUPPORTED_IMAGE_TYPE"


def test_rejects_too_large(monkeypatch):
    monkeypatch.setattr(config, "MAX_IMAGE_BYTES", 10)
    res = upload(content=JPEG)
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "IMAGE_TOO_LARGE"


def test_rejects_empty_file():
    res = upload(content=b"")
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == "EMPTY_FILE"


def test_error_message_follows_accept_language():
    ko = upload(content=b"").json()["detail"]["message"]
    en = upload(content=b"", headers={"Accept-Language": "en"}).json()["detail"]["message"]
    assert ko == "빈 파일입니다."
    assert en == "The file is empty."


def test_requires_image():
    res = client.post(URL)
    assert res.status_code == 422
