"""아이폰 사진(HEIC/HEIF)을 JPEG로 바꾼다.

아이폰은 사진을 HEIC로 저장하는데, Azure AI Vision은 HEIC를 받지 않는다 (JPEG·PNG·WEBP 등만).
그래서 HEIC가 오면 받자마자 JPEG로 바꾸고, 그 뒤(인식, 기록, 프로필 저장)는 JPEG만 다룬다.

- 사진 방향: 아이폰은 '옆으로 찍힌 사진'을 회전 정보로 저장한다. 바꿀 때 실제로 돌려서 저장한다.
- 크기: 긴 변을 MAX_SIDE_PX로 줄인다 (보통 4032px → 2048px). Azure로 보내는 용량과 시간이 줄고 인식에는 충분하다.
- 위치 같은 촬영 정보(EXIF)는 새 JPEG에 넣지 않는다.
- JPEG·PNG·WEBP는 손대지 않고 그대로 돌려준다.

바꾸는 데 0.1~1초쯤 걸리므로 이벤트 루프가 아니라 스레드에서 부른다 (router의 run_in_threadpool).
"""

from io import BytesIO

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from app.recognitions.image_type import detect_image_type

register_heif_opener()  # Pillow가 HEIC/HEIF를 열 수 있게 한다

MAX_SIDE_PX = 2048
JPEG_QUALITY = 90


class ImageConvertError(Exception):
    """HEIC로 보이지만 열 수 없는 파일 (깨졌거나 HEIC 안에 사진이 없음)."""


def heic_to_jpeg(data: bytes) -> bytes:
    """HEIC면 JPEG 바이트로 바꿔 돌려주고, 아니면 받은 그대로 돌려준다."""
    if detect_image_type(data) != "heic":
        return data
    try:
        with Image.open(BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image)  # 회전 정보대로 실제로 돌린다
            image = image.convert("RGB")  # JPEG는 투명도(알파)·10비트 색을 담지 못한다
            image.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX))  # 비율 유지, 작은 사진은 키우지 않음
            out = BytesIO()
            image.save(out, format="JPEG", quality=JPEG_QUALITY)
    except Exception as e:  # Pillow·libheif는 파일 상태에 따라 여러 종류의 오류를 낸다
        raise ImageConvertError(type(e).__name__) from e
    return out.getvalue()
