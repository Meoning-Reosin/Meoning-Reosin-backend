"""전체 코스 목록 API의 응답 모양.

추천 코스(curated)와 공개 코스(public)는 번호가 따로 매겨져서 같은 번호가 있을 수 있다.
그래서 카드마다 type을 함께 보고 상세 화면을 고른다 (curated → /courses/{id}, public → /public-courses/{id}).
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

CourseType = Literal["curated", "public"]
FeedType = Literal["all", "curated", "public"]
FeedSort = Literal["popular", "walk_time", "distance", "latest"]


class FeedAuthor(BaseModel):
    name: str  # 추천 코스는 OFFICIAL_AUTHOR, 공개 코스는 닉네임
    is_official: bool  # 운영팀(WALK CREATOR CREW)이 만든 코스인지
    user_id: int | None  # 공개 코스만
    profile_image_url: str | None  # 공개 코스만


class FeedCourseCard(BaseModel):
    type: CourseType
    course_id: int
    title: str
    subtitle: str | None  # 추천 코스의 부제. 공개 코스는 null
    author: FeedAuthor
    thumbnail_url: str | None  # 지정한 사진, 없으면 첫 장소 사진
    place_count: int
    place_names: list[str]  # 앞의 장소 이름 몇 개 (카드 미리보기)
    total_visit_minutes: int
    total_walk_minutes: int  # 장소 사이 도보 (TMAP)
    total_minutes: int  # 관람 + 도보
    total_distance_m: int  # 장소 사이 걷는 거리 합계
    route_source: Literal["tmap", "estimate"]  # 구간이 모두 TMAP 값이면 tmap, 아직 어림값이 섞여 있으면 estimate
    bookmark_count: int | None  # 공개 코스만. 추천 코스는 찜 기능이 없어 null
    is_bookmarked: bool  # 비회원·추천 코스는 false
    itinerary_count: int  # 일정에 담긴 수: 이 코스를 일정에 담은 회원 수 (한 사람은 1번, 이슈 #44)
    published_at: datetime | None  # 공개 코스만: 공개한 시각


class FeedCourseListResponse(BaseModel):
    items: list[FeedCourseCard]
    page: int
    size: int
    total: int
    sort: FeedSort
