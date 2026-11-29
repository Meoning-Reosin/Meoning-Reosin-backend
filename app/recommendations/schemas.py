"""추천 API의 응답 모양. 필드 이름과 뜻은 API 명세서(응답 필드 탭)의 18, 19번과 같다.

명세서에 없던 필드(카드에서 바로 찜하고 지도에 보이려고 더한 것):
- 18번 items[]: area, lat, lng, distance_m, categories, bookmark_count, is_bookmarked, within_radius
- 18번: radius_m, category_id, basis
- 19번 visit_info.distance_m
"""

from typing import Literal

from pydantic import BaseModel

from app.places.schemas import CategoryBrief

Basis = Literal["overall", "axis", "distance"]


class PlaceBrief(BaseModel):
    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None = None


class Filter(BaseModel):
    category_id: int
    name: str
    axis: str | None  # era / building / religion. 지역 카테고리는 null (누르면 가까운 순)


# --- 18. 다음 장소 추천 ---
class RecommendationItem(BaseModel):
    place_id: int
    name: str
    name_en: str
    area: str
    thumbnail_url: str | None
    lat: float
    lng: float
    relevance: float  # 0~1. 높은 순으로 정렬
    distance_m: int  # 출발 위치(현재 위치, 없으면 지금 장소)에서의 직선거리
    walk_minutes: int
    expected_visit_minutes: int
    is_open_now: bool
    congestion: str | None  # 혼잡도(15번 level). 서울시 데이터를 붙이기 전까지 null
    matched_categories: list[str]  # 지금 장소와 같이 가진 카테고리 이름
    relation_summary: str  # 왜 추천했는지 한 줄
    categories: list[CategoryBrief]
    bookmark_count: int
    is_bookmarked: bool
    within_radius: bool  # 반경 밖에서 채운 장소면 false


class RecommendationResponse(BaseModel):
    base_place: PlaceBrief
    filters: list[Filter]  # 화면 위 카테고리 칩 = 지금 장소가 가진 카테고리
    category_id: int | None  # 적용된 칩. 없으면 null(전체)
    basis: Basis  # overall(전체) / axis(시대·건물·종교 칩) / distance(지역 칩)
    radius_m: int
    items: list[RecommendationItem]


# --- 19. 두 장소의 연결 설명 ---
class Reference(BaseModel):
    title: str
    source: str
    paragraph_id: int | None  # RAG 근거 문단 번호. 지금은 문단 데이터가 없어 null


class VisitInfo(BaseModel):
    walk_minutes: int
    distance_m: int
    is_open_now: bool
    congestion: str | None


class RelationResponse(BaseModel):
    from_place: PlaceBrief
    to_place: PlaceBrief
    topic: str
    explanation: str
    references: list[Reference]
    visit_info: VisitInfo
    is_fallback: bool  # 설명을 만들지 못해 대본 첫 문장을 보냈으면 true
