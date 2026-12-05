"""사진 인식 API 주소 (router 층).

3. POST /api/v1/recognitions                              사진으로 장소 알아보기 (로그인 선택)
4. POST /api/v1/recognitions/{recognition_id}/selection   후보에서 고른 장소 알리기 (로그인 선택)

router가 하는 일: 사진 파일과 위치를 받아 검사(용량, 빈 파일, 실제 이미지 형식) → HEIC면 JPEG로 바꾸기 → service에게 인식 맡기기.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.core.deps import OptionalUser
from app.core.errors import AppError, get_language
from app.places.repository import PlaceRepository, get_place_repository
from app.recognitions import config
from app.recognitions import errors as _errors  # noqa: F401  오류 코드 등록
from app.recognitions.client import Recognizer, get_recognizer
from app.recognitions.convert import ImageConvertError, shrink_for_recognition
from app.recognitions.image_type import detect_image_type
from app.recognitions.repository import RecognitionLogRepository, get_recognition_log_repository
from app.recognitions.schemas import RecognitionResponse, SelectionRequest
from app.recognitions.service import RecognitionService

router = APIRouter(prefix="/api/v1/recognitions", tags=["recognitions"])


def get_recognition_service(
    recognizer: Annotated[Recognizer, Depends(get_recognizer)],
    places: Annotated[PlaceRepository, Depends(get_place_repository)],
    logs: Annotated[RecognitionLogRepository, Depends(get_recognition_log_repository)],
) -> RecognitionService:
    return RecognitionService(recognizer, places, logs)


Service = Annotated[RecognitionService, Depends(get_recognition_service)]


@router.post("", response_model=RecognitionResponse)
async def recognize(
    service: Service,
    user: OptionalUser,
    lang: Annotated[str, Depends(get_language)],
    image: Annotated[UploadFile, File(description="촬영하거나 갤러리에서 고른 사진 1장")],
    lat: Annotated[float | None, Form(ge=-90, le=90, description="현재 위치 위도 (선택)")] = None,
    lng: Annotated[float | None, Form(ge=-180, le=180, description="현재 위치 경도 (선택)")] = None,
):
    """사진 한 장으로 장소를 인식한다 (API 3). 실패해도 200이고 status로 구분하며, 실패하면 후보 최대 3곳."""
    if (lat is None) != (lng is None):
        raise AppError("INVALID_LOCATION")

    # 최대 용량보다 1바이트만 더 읽어 보면, 큰 파일을 끝까지 읽지 않고도 "너무 크다"를 알 수 있다.
    data = await image.read(config.MAX_IMAGE_BYTES + 1)
    if len(data) > config.MAX_IMAGE_BYTES:
        raise AppError("IMAGE_TOO_LARGE")
    if not data:
        raise AppError("EMPTY_FILE")
    # Content-Type은 보내는 쪽이 바꿀 수 있으므로 믿지 않고 파일 앞부분으로 형식을 판단한다.
    if detect_image_type(data) is None:
        raise AppError("UNSUPPORTED_IMAGE_TYPE")

    # 큰 사진은 긴 변 1024px JPEG로 줄인다 (Azure 인식이 빨라짐, 점수는 같음). 아이폰 HEIC도 여기서 JPEG가 된다.
    # 줄이기와 실제 인식(Azure 호출, DB 검색)은 오래 걸리므로 이벤트 루프를 막지 않도록 별도 스레드에서 실행
    try:
        data = await run_in_threadpool(shrink_for_recognition, data)
    except ImageConvertError as e:
        raise AppError("IMAGE_UNREADABLE") from e
    return await run_in_threadpool(
        lambda: service.recognize(data, lat, lng, user_id=user.id if user else None, lang=lang)
    )


@router.post("/{recognition_id}/selection", status_code=status.HTTP_204_NO_CONTENT)
def select_candidate(recognition_id: int, body: SelectionRequest, service: Service):
    """인식 실패 화면에서 고른 장소를 기록한다 (API 4). 인식이 잘 맞는지 확인하는 데 쓴다."""
    service.select(recognition_id, body.place_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
