"""아이폰 사진(HEIC)을 JPEG로 바꾸는지 (app/recognitions/convert.py, 사진 인식 API 3).

진짜 HEIC 파일을 테스트 안에서 pillow-heif로 만들어 쓴다 (저장소에 사진 파일을 두지 않으려고).
"""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.recognitions.client import Prediction, get_recognizer
from app.recognitions.convert import (
    PROFILE_SIDE_PX,
    RECOGNITION_SIDE_PX,
    ImageConvertError,
    shrink_for_profile,
    shrink_for_recognition,
)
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
    image = open_jpeg(shrink_for_profile(heic))
    assert image.size == (PROFILE_SIDE_PX, 384)  # 4032x3024 → 긴 변 512, 비율 유지


def test_small_heic_is_not_enlarged():
    assert open_jpeg(shrink_for_profile(make_heic((400, 300)))).size == (400, 300)


def test_heic_with_transparency_becomes_rgb_jpeg():
    assert open_jpeg(shrink_for_profile(make_heic((300, 200), mode="RGBA"))).mode == "RGB"


def test_rotated_photo_is_saved_upright():
    # 아이폰을 세로로 들고 찍으면 가로 사진 + '90도 돌려서 보기' 정보로 저장된다
    image = open_jpeg(shrink_for_profile(make_heic((400, 300), exif_orientation=6)))
    assert image.size == (300, 400)
    assert image.getexif().get(0x0112) in (None, 1)  # 회전 정보가 남아 두 번 돌아가지 않게


def test_unreadable_non_heic_is_returned_as_is():
    assert shrink_for_profile(JPEG) is JPEG  # 종류 검사는 router가 한다


def test_broken_heic_raises():
    with pytest.raises(ImageConvertError):
        shrink_for_profile(BROKEN_HEIC)


# ---------------------------------------------------------------- 인식용 줄이기


def make_image(fmt: str, size=(4032, 3024), mode="RGB", exif_orientation=None) -> bytes:
    image = Image.new(mode, size, (30, 90, 160, 255)[: len(mode)])
    out = BytesIO()
    kwargs = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs["exif"] = exif.tobytes()
    image.save(out, format=fmt, **kwargs)
    return out.getvalue()


def test_big_jpeg_and_png_are_shrunk_for_profile():
    for fmt in ("JPEG", "PNG"):
        image = open_jpeg(shrink_for_profile(make_image(fmt)))
        assert image.size == (PROFILE_SIDE_PX, 384)


def test_small_profile_photo_is_left_alone():
    png = make_image("PNG", (300, 300), mode="RGBA")
    assert shrink_for_profile(png) is png


def test_big_jpeg_is_shrunk_for_recognition():
    image = open_jpeg(shrink_for_recognition(make_image("JPEG")))
    assert image.size == (RECOGNITION_SIDE_PX, 768)


def test_rotated_jpeg_is_turned_before_shrinking():
    # 휴대폰 세로 사진: 가로로 저장하고 '90도 돌려 보기'(6)를 적어 둠 → 실제로 돌려서 세로 1024
    image = open_jpeg(shrink_for_recognition(make_image("JPEG", exif_orientation=6)))
    assert image.size == (768, RECOGNITION_SIDE_PX)


def test_big_png_and_webp_become_jpeg():
    assert open_jpeg(shrink_for_recognition(make_image("PNG", (3000, 2000), "RGBA"))).size == (1024, 683)
    assert open_jpeg(shrink_for_recognition(make_image("WEBP", (2000, 3000)))).size == (683, 1024)


def test_small_photo_is_left_alone():
    small = make_image("JPEG", (800, 600))
    assert shrink_for_recognition(small) is small
    assert shrink_for_recognition(JPEG) is JPEG  # 열 수 없는 JPEG도 그대로 (Azure가 판단)


def test_heic_is_shrunk_for_recognition():
    assert open_jpeg(shrink_for_recognition(make_heic())).size == (RECOGNITION_SIDE_PX, 768)
    with pytest.raises(ImageConvertError):
        shrink_for_recognition(BROKEN_HEIC)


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
    assert open_jpeg(recognizer.image).size == (RECOGNITION_SIDE_PX, 768)


def test_api_shrinks_big_jpeg(recognizer):
    client.post("/api/v1/recognitions", files={"image": ("a.jpg", make_image("JPEG"), "image/jpeg")})
    assert open_jpeg(recognizer.image).size == (RECOGNITION_SIDE_PX, 768)


def test_api_jpeg_is_passed_unchanged(recognizer):
    client.post("/api/v1/recognitions", files={"image": ("a.jpg", JPEG, "image/jpeg")})
    assert recognizer.image == JPEG


def test_api_broken_heic_is_unreadable(recognizer):
    res = post(BROKEN_HEIC)
    assert (res.status_code, res.json()["detail"]["code"]) == (422, "IMAGE_UNREADABLE")
    assert recognizer.image is None  # 인식기를 부르지 않는다
