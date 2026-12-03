"""아이폰 사진(HEIC)을 JPEG로 바꾸는지 (app/recognitions/convert.py, 사진 인식 API 3).

진짜 HEIC 파일을 테스트 안에서 pillow-heif로 만들어 쓴다 (저장소에 사진 파일을 두지 않으려고).
"""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.recognitions.client import Prediction, get_recognizer
from app.recognitions.convert import MAX_SIDE_PX, ImageConvertError, heic_to_jpeg
from app.recognitions.image_type import detect_image_type
from app.recognitions.repository import RecognitionLogRepository, get_recognition_log_repository

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
BROKEN_HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00"  # 앞부분만 HEIC이고 사진이 없음


def make_heic(size=(4032, 3024), mode="RGB", exif_orientation=None) -> bytes:
    """아이폰 사진처럼 큰 HEIC를 만든다."""
    image = Image.new(mode, size, (200, 120, 40, 255)[: len(mode)])
    out = BytesIO()
    kwargs = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation  # Orientation
        kwargs["exif"] = exif.tobytes()
    image.save(out, format="HEIF", quality=50, **kwargs)
    return out.getvalue()


def open_jpeg(data: bytes) -> Image.Image:
    assert detect_image_type(data) == "jpeg"
    return Image.open(BytesIO(data))


# ---------------------------------------------------------------- 바꾸기 함수


def test_heic_becomes_smaller_jpeg():
    heic = make_heic()
    assert detect_image_type(heic) == "heic"
    image = open_jpeg(heic_to_jpeg(heic))
    assert image.size == (MAX_SIDE_PX, 1536)  # 4032x3024 → 긴 변 2048, 비율 유지


def test_small_heic_is_not_enlarged():
    assert open_jpeg(heic_to_jpeg(make_heic((640, 480)))).size == (640, 480)


def test_heic_with_transparency_becomes_rgb_jpeg():
    assert open_jpeg(heic_to_jpeg(make_heic((300, 200), mode="RGBA"))).mode == "RGB"


def test_rotated_photo_is_saved_upright():
    # 아이폰을 세로로 들고 찍으면 가로 사진 + '90도 돌려서 보기' 정보로 저장된다
    image = open_jpeg(heic_to_jpeg(make_heic((400, 300), exif_orientation=6)))
    assert image.size == (300, 400)
    assert image.getexif().get(0x0112) in (None, 1)  # 회전 정보가 남아 두 번 돌아가지 않게


def test_other_types_are_returned_as_is():
    assert heic_to_jpeg(JPEG) is JPEG


def test_broken_heic_raises():
    with pytest.raises(ImageConvertError):
        heic_to_jpeg(BROKEN_HEIC)


# ---------------------------------------------------------------- 사진 인식 API

client = TestClient(app)


class CapturingRecognizer:
    """받은 사진 바이트를 기억하고 광화문(2)으로 인식한다."""

    def __init__(self):
        self.image = None

    def predict(self, image, lat, lng):
        self.image = image
        return [Prediction(2, 0.95)]


@pytest.fixture
def recognizer():
    rec = CapturingRecognizer()
    app.dependency_overrides[get_recognizer] = lambda: rec
    app.dependency_overrides[get_recognition_log_repository] = RecognitionLogRepository
    yield rec
    app.dependency_overrides.pop(get_recognizer, None)
    app.dependency_overrides.pop(get_recognition_log_repository, None)


def post(content: bytes):
    return client.post("/api/v1/recognitions", files={"image": ("IMG_0001.HEIC", content, "image/heic")})


def test_api_recognizes_heic_as_jpeg(recognizer):
    res = post(make_heic())
    assert res.status_code == 200
    assert (res.json()["status"], res.json()["place_id"]) == ("matched", 2)
    assert detect_image_type(recognizer.image) == "jpeg"  # 인식기(Azure)에는 JPEG가 간다


def test_api_jpeg_is_passed_unchanged(recognizer):
    client.post("/api/v1/recognitions", files={"image": ("a.jpg", JPEG, "image/jpeg")})
    assert recognizer.image == JPEG


def test_api_broken_heic_is_unreadable(recognizer):
    res = post(BROKEN_HEIC)
    assert (res.status_code, res.json()["detail"]["code"]) == (422, "IMAGE_UNREADABLE")
    assert recognizer.image is None  # 인식기를 부르지 않는다
