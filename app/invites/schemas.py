"""초대·함께하는 사람 API의 응답 모양 (명세서 46~49번).

명세서 응답 필드 탭에 이 번호들의 칸이 아직 없어서, 화면(S19-E, S19-I, S19-A)에 필요한 값으로 정했다.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

Role = Literal["owner", "member"]


class InviteResponse(BaseModel):
    """46. 초대 링크 만들기"""

    token: str
    path: str  # 프론트 주소 뒤에 붙일 경로: /invites/{token}
    url: str | None  # 서버 설정(FRONTEND_URL)으로 만든 전체 주소. 설정이 없으면 null → 프론트가 지금 주소로 만든다
    expires_at: datetime


class PreviewPlace(BaseModel):
    order: int
    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None


class InvitePreview(BaseModel):
    """47. 초대 미리보기 (로그인 없이)"""

    itinerary_id: int
    title: str
    host_nickname: str  # 초대한 사람(일정을 만든 사람)
    member_count: int  # 만든 사람 포함
    max_members: int
    is_full: bool
    expires_at: datetime
    places: list[PreviewPlace]
    my_role: Role | None  # 로그인했고 이미 함께하는 중이면 owner/member, 아니면 null


class JoinResponse(BaseModel):
    """48. 참여"""

    itinerary_id: int
    joined: bool  # 이번에 새로 참여했으면 true, 이미 함께하는 중이었으면 false


class Member(BaseModel):
    user_id: int
    nickname: str
    profile_image_url: str | None
    role: Role
    joined_at: datetime | None  # 만든 사람은 일정을 만든 시각


class MemberListResponse(BaseModel):
    """49. 함께하는 사람"""

    items: list[Member]
    max_members: int
