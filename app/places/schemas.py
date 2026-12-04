"""관광지·카테고리·코스 API의 응답 모양.

필드 이름과 뜻은 API 명세서(응답 필드 탭)의 11, 12, 13, 16, 17, 32, 33번과 같다.
name, area, summary처럼 언어가 있는 값은 Accept-Language로 고른 언어로 채우고,
name_en처럼 _en이 붙은 값은 언제나 영어다.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.directions.schemas import TransitLinks

Group = Literal["history", "sns", "content", "festival"]
SortOrder = Literal["distance", "bookmarks", "name"]


class CategoryBrief(BaseModel):
    category_id: int
    name: str


# --- 11. 관광지 목록·검색 ---
class PlaceCard(BaseModel):
    place_id: int
    name: str
    name_en: str
    area: str
    thumbnail_url: str | None  # 사진이 오기 전까지 null
    address: str
    lat: float
    lng: float
    distance_m: int | None  # 위치를 안 보내면 null
    walk_minutes: int | None
    bookmark_count: int
    recent_bookmark_count: int  # 최근 7일 동안 받은 찜 수 (관광지 탭 '지금 인기')
    saved_course_count: int  # 이 장소를 담은 일정 수 (관광지 탭 '코스 저장 수 많은')
    is_bookmarked: bool  # 비회원이면 false
    expected_visit_minutes: int
    categories: list[CategoryBrief]


class PlaceListResponse(BaseModel):
    items: list[PlaceCard]
    sort: SortOrder
    page: int
    size: int
    total: int
    ranking_updated_at: datetime  # 찜 수·인기 집계를 한 시각 (요청할 때마다 바로 센다)


# --- 12. 장소 상세 ---
class PlaceImage(BaseModel):
    image_id: int
    url: str
    author: str | None
    license: str | None
    license_url: str | None
    source: str | None


class Introduction(BaseModel):
    summary: str  # 고른 언어
    summary_en: str
    highlights: list[str]  # 관람 포인트 (고른 언어)


class Audio(BaseModel):
    url: str
    duration_seconds: int | None
    source: str  # odii


class PlaceDetail(BaseModel):
    place_id: int
    name: str
    name_en: str
    area: str
    address: str
    lat: float
    lng: float
    images: list[PlaceImage]
    categories: list[CategoryBrief]
    introduction: Introduction
    audio: Audio | None  # 음성이 없으면 null
    is_bookmarked: bool
    bookmark_count: int


# --- 13. 운영 정보 ---
class OperatingInfoResponse(BaseModel):
    # 문구는 장소마다 아직 비어 있을 수 있다 (DB 칸이 비었고 관광공사 정보도 없을 때). 비어 있으면 null
    opening_hours: str | None
    last_admission: str | None
    closed_days: str | None
    admission_fee: str | None
    reservation: str | None
    expected_visit_minutes: int
    is_open_now: bool
    source: str | None
    source_url: str | None
    updated_at: datetime | None  # TourAPI에서 가져온 시각. 임시 데이터는 null


# --- 15. 혼잡도 ---
class CongestionResponse(BaseModel):
    level: str | None  # 여유 / 보통 / 약간 붐빔 / 붐빔. 데이터가 없으면 null
    level_code: Literal["relaxed", "normal", "slightly_crowded", "crowded"] | None  # 화면 번역·색에 쓰는 코드
    message: str | None  # 서울시 안내 문구 (한국어만, 영어 화면에서는 null)
    area_name: str | None  # 혼잡도를 가져온 지역 이름 (서울시 데이터는 지역 단위)
    change_vs_yesterday_percent: float | None  # 확장안. 기록을 저장하지 않으므로 늘 null (Q-18)
    source: str
    updated_at: datetime | None  # 서울시 기준 시각 (한국 시간)
    is_available: bool  # 지금 혼잡도를 받아 왔는지


# --- 16. 해설 대본 ---
class ScriptResponse(BaseModel):
    script_id: int
    language: str
    content: str
    source: str  # odii(오디에서 받아 옴) / sample(오디를 못 받아 임시 대본)
    audio_url: str | None
    duration_seconds: int | None
    title: str | None = None  # 오디 이야기 제목


# --- 17. 카테고리 목록 ---
class CategoryItem(BaseModel):
    category_id: int
    name: str
    name_en: str
    description: str | None  # DB에 설명이 없으면 null
    group: Group


class CategoryListResponse(BaseModel):
    items: list[CategoryItem]


# --- 32. 추천 코스 목록 ---
class CourseCard(BaseModel):
    course_id: int
    title: str
    title_en: str
    subtitle: str | None  # DB에 부제가 없으면 null
    group: Group
    thumbnail_url: str | None
    place_count: int
    total_minutes: int  # 관람 + 도보 (어림값)


class CourseListResponse(BaseModel):
    items: list[CourseCard]
    page: int
    size: int
    total: int


# --- 33. 코스 상세 ---
class CoursePlace(BaseModel):
    order: int  # 1부터
    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None
    expected_visit_minutes: int
    distance_m_from_previous: int | None  # 앞 장소에서 걸어오는 거리 (TMAP, 못 받으면 어림값). 첫 장소는 null
    walk_minutes_from_previous: int | None  # 앞 장소에서 걸어오는 시간. 첫 장소는 null
    walk_source_from_previous: Literal["tmap", "estimate"] | None  # tmap / estimate(화면에 '추정'). 첫 장소는 null
    transit_recommended: bool  # 앞 장소에서 걷기엔 멀다 (도보 20분 이상) → 대중교통 추천·지도 앱 링크
    transit_links: TransitLinks | None = None  # transit_recommended일 때만: 앞 장소 → 이 장소 네이버 지도 대중교통 길찾기


class CourseDetail(BaseModel):
    course_id: int
    title: str
    title_en: str
    subtitle: str | None  # DB에 부제·설명이 없으면 null
    description: str | None
    places: list[CoursePlace]
    total_minutes: int
    total_distance_m: int  # 장소 사이 걷는 거리 합계
    route_source: Literal["tmap", "estimate"]  # 구간이 모두 TMAP이면 tmap
