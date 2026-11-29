"""사진 인식 API의 요청·응답 모양 (명세서 3, 4번)."""

from enum import Enum

from pydantic import BaseModel, Field


class RecognitionStatus(str, Enum):
    MATCHED = "matched"
    NOT_MATCHED = "not_matched"


class Candidate(BaseModel):
    """인식 실패 때 보여 줄 후보 장소 (S11)"""

    place_id: int
    name: str
    name_en: str
    thumbnail_url: str | None
    confidence: float  # 유사도 0~1 (화면에 %로 보여 주지 않음)


class RecognitionResponse(BaseModel):
    recognition_id: int = Field(description="이번 인식 기록 번호. 후보를 고를 때(4번) 씀")
    status: RecognitionStatus
    place_id: int | None = Field(None, description="인식된 장소 ID (실패 시 null)")
    confidence: float = Field(..., ge=0, le=1, description="가장 비슷한 장소의 유사도 (0~1)")
    candidates: list[Candidate] = Field(default_factory=list, description="실패했을 때 후보 최대 3곳. 성공이면 빈 배열")


class SelectionRequest(BaseModel):
    place_id: int = Field(description="사용자가 후보 중에서(또는 검색해서) 고른 장소")
