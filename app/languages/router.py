"""지원 언어 목록 (API 2). 언어 선택 화면(S02)이 고를 수 있는 언어를 서버에서 받는다.

언어를 늘릴 때는 LANGUAGES에 한 줄을 넣고 available=True로 바꾼다 (앱을 다시 배포하지 않아도 목록이 바뀜).
중국어(zh)는 오디 음원이 있는 언어라 넣어 두었고, 화면 번역과 장소 데이터(translations)가 준비되면 켠다.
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
    LanguageItem(code="zh", name="中文", name_ko="중국어", name_en="Chinese", available=False),
]


@router.get("", response_model=LanguageListResponse)
def list_languages():
    return LanguageListResponse(items=LANGUAGES, default="ko")
