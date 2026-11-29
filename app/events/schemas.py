"""서울 행사 소식 응답 모양 (명세서 34번). 행사 제목·장소는 서울시 데이터라 한국어만 있다."""

from datetime import date, datetime

from pydantic import BaseModel


class EventItem(BaseModel):
    title: str
    category: str | None  # 전시/미술, 축제, 교육/체험 등
    place_name: str | None
    district: str | None  # 종로구 등
    start_date: date
    end_date: date
    image_url: str | None
    link_url: str | None  # 서울문화포털 행사 페이지 (없으면 주최 쪽 링크)
    is_free: bool | None
    is_ongoing: bool  # 오늘 진행 중이면 true, 곧 열리면 false


class EventListResponse(BaseModel):
    items: list[EventItem]
    source: str
    updated_at: datetime | None  # 서울시에서 받아 온 시각
    is_available: bool  # 행사를 받아 왔는지. false면 화면은 기본 행사를 보여 준다
