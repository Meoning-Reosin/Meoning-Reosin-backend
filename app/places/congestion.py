"""혼잡도 (API 15). 서울시 실시간 도시데이터(app/external/seoul.py)를 장소에 연결한다.

서울시 데이터는 장소가 아니라 지역 단위다 (주요 121장소). 그래서 장소마다 가장 가까운 지역 이름을
places.json의 congestion_area에 적어 두고 그 지역의 혼잡도를 보여 준다 (Q-18).
키가 없거나 서울시 서버가 답하지 않으면 level=null (화면은 "정보 없음").
MVP는 지금 혼잡도만. 전날 대비 변화(change_vs_yesterday_percent)는 기록을 쌓는 확장안이라 늘 null.
"""

from concurrent.futures import ThreadPoolExecutor

from app.core.errors import AppError
from app.external.seoul import SeoulOpenApi
from app.places import errors as _errors  # noqa: F401  PLACE_NOT_FOUND 등록
from app.places import schemas
from app.places.repository import Place, PlaceRepository

SOURCE = {"ko": "서울시 실시간 도시데이터", "en": "Seoul real-time city data"}
LEVEL_CODES = {"여유": "relaxed", "보통": "normal", "약간 붐빔": "slightly_crowded", "붐빔": "crowded"}


class CongestionService:
    def __init__(self, repo: PlaceRepository, seoul: SeoulOpenApi) -> None:
        self.repo = repo
        self.seoul = seoul

    def get(self, place_id: int, *, lang: str) -> schemas.CongestionResponse:
        place = self.repo.get_place(place_id)
        if place is None:
            raise AppError("PLACE_NOT_FOUND")
        reading = self.seoul.congestion(place.congestion_area or "")
        return schemas.CongestionResponse(
            level=reading.level if reading else None,
            level_code=LEVEL_CODES.get(reading.level) if reading else None,
            message=reading.message if reading and lang == "ko" else None,  # 서울시 안내 문구는 한국어만 있다
            area_name=reading.area_name if reading else place.congestion_area,
            change_vs_yesterday_percent=None,
            source=SOURCE.get(lang, SOURCE["ko"]),
            updated_at=reading.measured_at if reading else None,
            is_available=reading is not None,
        )

    def prefetch(self, places: list[Place]) -> None:
        """여러 장소의 혼잡도를 한꺼번에(동시에) 받아 캐시에 넣는다. 추천 카드처럼 여러 장소를 보여 줄 때 먼저 부른다.

        하나씩 차례로 부르면 서울시 서버가 느릴 때 카드 수만큼 기다리게 된다.
        """
        if not self.seoul.enabled:
            return
        areas = {p.congestion_area for p in places if p.congestion_area}
        if len(areas) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(areas))) as pool:
                list(pool.map(self.seoul.congestion, areas))

    def level(self, place: Place) -> str | None:
        """추천 카드처럼 혼잡도 한 단어만 필요할 때. 없으면 None."""
        reading = self.seoul.congestion(place.congestion_area or "")
        return reading.level if reading else None
