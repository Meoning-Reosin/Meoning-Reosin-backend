"""서울 행사 소식 (API 34). 서울 열린데이터광장 문화행사 정보(app/external/seoul.py)를 고른다.

명세서 Q-43의 1차 안은 TourAPI 행사 정보였지만, 서울시 문화행사 정보로 만든다. 이유:
- 공식 행사 페이지 주소(서울문화포털)가 함께 와서 화면의 "자세히 보기"를 바로 이을 수 있다 (프론트 프로토타입도 서울문화포털을 씀).
- 혼잡도와 같은 서울시 키 하나로 된다.

고르는 규칙
- 끝난 행사는 뺀다. 오늘부터 UPCOMING_DAYS일 안에 시작하는 행사까지 넣는다.
- 우리 장소가 있는 구(중구·종로구·서대문구) 행사를 먼저, 그다음 시작일이 빠른 순.
- 키가 없거나 받아 오지 못하면 빈 목록 (화면은 앱에 넣어 둔 기본 행사를 보여 준다).
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.events import schemas
from app.external.seoul import SeoulOpenApi

KST = ZoneInfo("Asia/Seoul")
UPCOMING_DAYS = 30
NEARBY_DISTRICTS = ("중구", "종로구", "서대문구")  # 임시 장소 10곳이 있는 구
SOURCE = {"ko": "서울시 문화행사 정보", "en": "Seoul cultural events"}


def _today_kst() -> date:
    return datetime.now(KST).date()


class EventService:
    def __init__(self, seoul: SeoulOpenApi, today: Callable[[], date] = _today_kst) -> None:
        self.seoul = seoul
        self.today = today

    def list_events(self, *, lang: str, size: int) -> schemas.EventListResponse:
        today = self.today()
        until = today + timedelta(days=UPCOMING_DAYS)
        events = [e for e in self.seoul.cultural_events() if e.end_date >= today and e.start_date <= until]
        events.sort(key=lambda e: (e.district not in NEARBY_DISTRICTS, e.start_date, e.end_date, e.title))
        return schemas.EventListResponse(
            items=[
                schemas.EventItem(
                    title=e.title,
                    category=e.category,
                    place_name=e.place_name,
                    district=e.district,
                    start_date=e.start_date,
                    end_date=e.end_date,
                    image_url=e.image_url,
                    link_url=e.link_url,
                    is_free=e.is_free,
                    is_ongoing=e.start_date <= today,
                )
                for e in events[:size]
            ],
            source=SOURCE.get(lang, SOURCE["ko"]),
            updated_at=self.seoul.events_fetched_at if events else None,
            is_available=bool(events),
        )
