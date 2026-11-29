"""해치 챗봇 API의 요청·응답 모양 (명세서 39, 59번).

39번 응답은 명세서의 answer, references, related_places, is_fallback에 화면 바로 가기 버튼용 action과
고른 질문 번호(matched_question_id)를 더했다 (명세 설명의 "기능 바로가기(이동할 화면)").
"""

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500, description="질문 (1~500자)")
    question_id: int | None = Field(None, description="질문 버튼을 눌렀으면 그 번호 (59번 목록). 보내면 글자 대신 이 질문에 답한다")
    place_id: int | None = Field(None, description="장소 화면에서 열었으면 그 장소. '가까운 곳', '다음 장소'의 기준")
    lat: float | None = Field(None, ge=-90, le=90, description="현재 위치 (가까운 관광지 계산)")
    lng: float | None = Field(None, ge=-180, le=180)
    history: list[dict] | None = Field(None, description="앞선 대화 (Q-24). MVP는 쓰지 않음, 자유 대화(확장안)에서 씀")

    @field_validator("message", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value


class Action(BaseModel):
    label: str  # 버튼 글자
    path: str  # 열 화면 주소 (프론트 주소, 예: /capture)


class RelatedPlace(BaseModel):
    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None
    distance_m: int | None  # 기준 위치가 있으면 거리
    walk_minutes: int | None


class Reference(BaseModel):
    place_id: int
    title: str
    source: str
    paragraph_id: int | None  # RAG 근거 문단 (확장안). 지금은 null


class ChatResponse(BaseModel):
    answer: str
    references: list[Reference]
    related_places: list[RelatedPlace]  # 답 아래 붙일 장소 카드
    action: Action | None  # '바로 가기' 버튼
    matched_question_id: int | None  # 고른 질문 (장소 소개·못 찾음이면 null)
    is_fallback: bool  # 알맞은 답을 찾지 못해 기본 안내를 보냈는지


class QuestionItem(BaseModel):
    question_id: int
    text: str


class QuestionListResponse(BaseModel):
    """59. 해치 패널의 질문 버튼"""

    greeting: str  # 패널을 열 때 첫 인사
    items: list[QuestionItem]
