"""서울 행사 소식 API 주소 (router 층).

34. GET /api/v1/events   홈 배너와 행사 소식 화면 (로그인 불필요)
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.errors import get_language
from app.events import schemas
from app.events.service import EventService
from app.external.deps import get_seoul_api
from app.external.seoul import SeoulOpenApi

router = APIRouter(prefix="/api/v1/events", tags=["홈"])


def get_event_service(seoul: Annotated[SeoulOpenApi, Depends(get_seoul_api)]) -> EventService:
    return EventService(seoul)


@router.get("", response_model=schemas.EventListResponse)
def list_events(
    service: Annotated[EventService, Depends(get_event_service)],
    lang: Annotated[str, Depends(get_language)],
    size: Annotated[int, Query(ge=1, le=50)] = 10,
):
    """진행 중이거나 30일 안에 열리는 서울 행사. 받아 오지 못하면 빈 목록과 is_available=false (200)."""
    return service.list_events(lang=lang, size=size)
