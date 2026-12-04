"""맞춤코스 API의 응답 모양.

AI 추천이 붙어도 이 모양은 그대로 두고 courses 안의 내용만 바뀌게 한다 (engine으로 구분).
"""

from typing import Literal

from pydantic import BaseModel

from app.places.schemas import CoursePlace

CustomStatus = Literal["ok", "need_bookmarks"]
Engine = Literal["rule", "ai"]  # rule: 임시 규칙 (찜 + 근처 장소) / ai: AI 파트 추천 (연결 예정)


class CustomCoursePlace(CoursePlace):
    from_bookmarks: bool  # 내가 찜한 장소면 true, 맞춤으로 더한 장소면 false (화면에 '추천' 표시)


class CustomCourse(BaseModel):
    title: str
    places: list[CustomCoursePlace]  # 걷는 순서대로
    place_count: int
    added_place_count: int  # 찜 말고 더한 장소 수 (0~2)
    thumbnail_url: str | None  # 첫 장소 사진
    total_visit_minutes: int
    total_walk_minutes: int  # 장소 사이 도보 (TMAP)
    total_minutes: int  # 관람 + 도보
    total_distance_m: int
    route_source: Literal["tmap", "estimate"]  # 구간이 모두 TMAP이면 tmap (처음엔 estimate일 수 있음)


class CustomCourseResponse(BaseModel):
    status: CustomStatus  # need_bookmarks: 찜한 장소가 없어 코스를 못 만듦 → 화면은 '장소를 찜해 주세요' 안내
    bookmark_count: int  # 찜한 장소 수
    engine: Engine
    courses: list[CustomCourse]  # 지금은 0개(need_bookmarks) 또는 1개. AI가 붙으면 여러 개일 수 있음
