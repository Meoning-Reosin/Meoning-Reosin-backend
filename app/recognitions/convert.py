"""올라온 사진을 줄이고, 아이폰 사진(HEIC/HEIF)은 JPEG로 바꾼다.

아이폰은 사진을 HEIC로 저장하는데, Azure AI Vision은 HEIC를 받지 않는다 (JPEG·PNG·WEBP 등만).
그래서 HEIC가 오면 받자마자 JPEG로 바꾸고, 그 뒤(인식, 기록, 프로필 저장)는 JPEG만 다룬다.

- 사진 방향: 아이폰은 '옆으로 찍힌 사진'을 회전 정보로 저장한다. 바꿀 때 실제로 돌려서 저장한다.
- 크기: 프로필 사진은 긴 변 PROFILE_SIDE_PX, 사진 인식은 RECOGNITION_SIDE_PX로 줄인다 (HEIC는 늘, 다른 사진은 클 때만).
- 위치 같은 촬영 정보(EXIF)는 새 JPEG에 넣지 않는다.
- 이미 작은 JPEG·PNG·WEBP는 손대지 않고 그대로 돌려준다.

바꾸는 데 0.1~1초쯤 걸리므로 이벤트 루프가 아니라 스레드에서 부른다 (router의 run_in_threadpool).

사진 인식(API 3)은 shrink_for_recognition을 쓴다: HEIC뿐 아니라 큰 JPEG·PNG·WEBP도 긴 변 RECOGNITION_SIDE_PX로 줄인다.
배포 서버에서 재 보니 4032px 원본은 약 3.2초, 1024px는 약 1.3초였고 인식 점수는 같았다 (Azure에 보내는 사진이 작을수록 빠름).
"""

from io import BytesIO

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from app.recognitions.image_type import detect_image_type

register_heif_opener()  # Pillow가 HEIC/HEIF를 열 수 있게 한다

PROFILE_SIDE_PX = 512  # 프로필 사진: 화면에서 최대 60px 원으로만 보여서 512px면 충분 (3배 화면에서도 180px)
PROFILE_QUALITY = 85
RECOGNITION_SIDE_PX = 1024  # 사진 인식: 이보다 크면 줄여서 Azure로 보낸다
RECOGNITION_QUALITY = 85


class ImageConvertError(Exception):
    """HEIC로 보이지만 열 수 없는 파일 (깨졌거나 HEIC 안에 사진이 없음)."""


def _to_jpeg(data: bytes, max_side: int, quality: int) -> bytes:
    with Image.open(BytesIO(data)) as image:
        if image.format == "JPEG":
            image.draft("RGB", (max_side, max_side))  # 큰 JPEG는 1/2·1/4 크기로 바로 읽어서 빠르다 (요청보다 작아지지는 않음)
        image = ImageOps.exif_transpose(image)  # 회전 정보대로 실제로 돌린다 (새 JPEG에는 회전 정보가 없으므로)
        image = image.convert("RGB")  # JPEG는 투명도(알파)·10비트 색을 담지 못한다
        image.thumbnail((max_side, max_side))  # 비율 유지, 작은 사진은 키우지 않음
        out = BytesIO()
        image.save(out, format="JPEG", quality=quality)
    return out.getvalue()


def _shrink(data: bytes, max_side: int, quality: int) -> bytes:
    """HEIC는 늘 JPEG로, JPEG·PNG·WEBP는 긴 변이 max_side보다 클 때만 줄인 JPEG로.

    HEIC를 못 열면 ImageConvertError (브라우저·Azure 모두 HEIC를 못 쓰므로). JPEG·PNG·WEBP를 못 열면 원본을 그대로
    돌려준다 (예전과 같은 동작: 종류 검사는 부르는 쪽이 한다).
    """
    if detect_image_type(data) == "heic":
        try:
            return _to_jpeg(data, max_side, quality)
        except Exception as e:  # Pillow·libheif는 파일 상태에 따라 여러 종류의 오류를 낸다
            raise ImageConvertError(type(e).__name__) from e
    try:
        with Image.open(BytesIO(data)) as image:
            if max(image.size) <= max_side:
                return data  # 이미 작으면 손대지 않음
        return _to_jpeg(data, max_side, quality)
    except Exception:
        return data


def shrink_for_profile(data: bytes) -> bytes:
    """프로필 사진용: 긴 변 PROFILE_SIDE_PX JPEG로 (HEIC는 늘, 다른 사진은 클 때만)."""
    return _shrink(data, PROFILE_SIDE_PX, PROFILE_QUALITY)


def shrink_for_recognition(data: bytes) -> bytes:
    """사진 인식용: 긴 변 RECOGNITION_SIDE_PX JPEG로 (HEIC는 늘, 다른 사진은 클 때만)."""
    return _shrink(data, RECOGNITION_SIDE_PX, RECOGNITION_QUALITY)
