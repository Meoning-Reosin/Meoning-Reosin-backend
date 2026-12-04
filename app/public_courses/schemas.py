"""공개 코스 API의 응답 모양 (명세서 44, 45, 53~58번).

명세서 응답 필드 탭에 아직 이 번호들의 칸이 없어서, 화면(S19-P, S22, S22-A, S21-A)에 필요한 값으로 정했다.
공개 코스 번호(course_id)는 원래 여행 일정 번호와 같다. 공개 코스는 일정에 '공개' 표시를 한 것이기 때문이다 (Q-39).
메모·방문 체크처럼 만든 사람만의 정보는 공개 코스에 넣지 않는다.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.directions.schemas import TransitLinks

RankingPeriod = Literal["daily", "weekly", "monthly"]  # 홈 '인기 여행 코스 TOP 10'의 일간·주간·월간


class Author(BaseModel):
    user_id: int
    nickname: str  # 탈퇴하면 코스도 함께 지워지므로 늘 있다
    profile_image_url: str | None


class PublicCourseCard(BaseModel):
    """53 목록, 57 찜한 공개 코스의 카드"""

    course_id: int
    title: str
    author: Author
    thumbnail_url: str | None  # 대표 사진 (만든 사람이 고른 장소 사진, 없으면 첫 장소 사진)
    place_count: int
    place_names: list[str]  # 앞의 장소 이름 몇 개 (카드 미리보기)
    total_minutes: int  # 관람 + 도보 (어림값)
    bookmark_count: int
    period_bookmark_count: int | None  # period를 보냈을 때만: 그 기간 동안 받은 찜 수. 안 보내면 null
    is_bookmarked: bool  # 비회원이면 false
    is_mine: bool  # 내가 공개한 코스인지
    published_at: datetime


class PublicCourseListResponse(BaseModel):
    items: list[PublicCourseCard]
    page: int
    size: int
    total: int
    ranking_period: RankingPeriod | None  # 이 기간의 찜 수로 정렬했는지. period를 안 보냈으면 null (전체 찜 순)


class CoursePlace(BaseModel):
    order: int  # 1부터
    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None
    lat: float
    lng: float
    expected_visit_minutes: int
    distance_m_from_previous: int | None  # 앞 장소에서 걸어오는 거리 (TMAP, 못 받으면 어림값). 첫 장소는 null
    walk_minutes_from_previous: int | None
    walk_source_from_previous: Literal["tmap", "estimate"] | None  # tmap / estimate(화면에 '추정'). 첫 장소는 null
    transit_recommended: bool  # 앞 장소에서 걷기엔 멀다 (도보 20분 이상) → 대중교통 추천·지도 앱 링크
    transit_links: TransitLinks | None = None  # transit_recommended일 때만: 앞 장소 → 이 장소 네이버 지도 대중교통 길찾기


class PublicCourseDetail(BaseModel):
    """54 상세, 44 공개하기 응답"""

    course_id: int
    title: str
    author: Author
    thumbnail_url: str | None  # 대표 사진 (만든 사람이 고른 장소 사진, 없으면 첫 장소 사진)
    place_count: int
    total_visit_minutes: int
    total_walk_minutes: int
    total_minutes: int
    total_distance_m: int  # 장소 사이 걷는 거리 합계
    route_source: Literal["tmap", "estimate"]  # 구간이 모두 TMAP이면 tmap
    bookmark_count: int
    is_bookmarked: bool
    is_mine: bool
    published_at: datetime
    updated_at: datetime  # 원래 일정을 고치면 바뀜
    places: list[CoursePlace]


class BookmarkResponse(BaseModel):
    """55 찜하기 응답"""

    course_id: int
    bookmark_count: int
    is_bookmarked: bool


class CopyResponse(BaseModel):
    """58 따라 걷기 응답"""

    itinerary_id: int  # 새로 만든 내 일정
    added_count: int
