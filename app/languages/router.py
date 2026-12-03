"""지원 언어 목록 (API 2). 언어 선택 화면(S02)이 고를 수 있는 언어를 서버에서 받는다.

언어를 늘릴 때는 LANGUAGES에 한 줄을 넣고 available=True로 바꾼다 (앱을 다시 배포하지 않아도 목록이 바뀜).
지원 언어는 한국어·영어 두 가지다 (중국어는 2026-11-30 회의에서 제외).
지금 서버의 다른 API는 ko·en만 알아듣고, 모르는 언어는 ko로 답한다 (core/errors.resolve_language).
"""

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1/languages", tags=["공통"])


class LanguageItem(BaseModel):
    code: str  # Accept-Language에 넣을 값
    name: str  # 그 언어로 쓴 이름 (언어 선택 화면에 그대로 보여 줌)
    name_ko: str
    name_en: str
    available: bool  # false면 화면에 '준비 중'


class LanguageListResponse(BaseModel):
    items: list[LanguageItem]
    default: str


LANGUAGES = [
    LanguageItem(code="ko", name="한국어", name_ko="한국어", name_en="Korean", available=True),
    LanguageItem(code="en", name="English", name_ko="영어", name_en="English", available=True),
]


@router.get("", response_model=LanguageListResponse)
def list_languages():
    return LanguageListResponse(items=LANGUAGES, default="ko")
