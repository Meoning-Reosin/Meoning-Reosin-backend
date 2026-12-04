"""코스 대표 사진 (일정 상세·목록, 공개 코스 카드·상세, 전체 코스 목록이 함께 쓴다).

일정에 담긴 장소 중 고른 장소(thumbnail_place_id)의 사진을 대표로 쓴다.
- 고르지 않았거나, 고른 장소를 일정에서 뺐거나, 그 장소에 사진이 없으면 사진이 있는 첫 장소
"""

from app.itineraries.repository import Itinerary
from app.places.repository import PlaceRepository


def cover_url(itinerary: Itinerary, places: PlaceRepository) -> str | None:
    in_order = [p for item in itinerary.items if (p := places.get_place(item.place_id)) is not None]
    chosen = next((p for p in in_order if p.id == itinerary.thumbnail_place_id), None)
    if chosen is not None and chosen.thumbnail_url:
        return chosen.thumbnail_url
    return next((p.thumbnail_url for p in in_order if p.thumbnail_url), None)


def chosen_place_id(itinerary: Itinerary) -> int | None:
    """고른 장소가 아직 일정에 있을 때만 그 번호 (뺐으면 None: 화면은 '선택 안 함'으로 보임)."""
    pid = itinerary.thumbnail_place_id
    return pid if any(item.place_id == pid for item in itinerary.items) else None
