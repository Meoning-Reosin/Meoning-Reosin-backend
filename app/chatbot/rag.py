"""해치 챗봇의 AI 답 (BOT-02): 근거 검색 → 프롬프트 → Azure OpenAI → 검증.

흐름
1. 근거를 모은다
   - 근거 문단: 질문을 임베딩해서 place_paragraph(연결 설명과 같은 표)에서 찾는다.
     기준 장소가 있으면 그 장소 문단 PLACE_K개를 먼저 넣고, 모든 장소의 문단 중 가까운 것으로 TOP_K개까지 채운다.
   - 장소 정보: 기준 장소, 그다음 찾은 문단의 장소 순으로 INFO_PLACES곳 (운영 시간·입장료는 문단에 없어서 장소 데이터로)
   - 앱 소개: 등록된 장소 수와 지역별 개수 (늘 넣는다. 위 두 가지는 일부 장소뿐이라 "몇 곳이야?"에 답할 수 없음)
2. 프롬프트를 만들어 LLM에게 보낸다 (prompt.py) → {"answer", "found", "evidence_ids", "place_ids", "action_id"}
3. 검증한다 (validator.py)
4. 통과하면 RagAnswer, 어느 단계든 실패하면 None → service가 정해 둔 답(규칙 기반)으로 대체한다
   Azure 콘텐츠 필터에 걸리면(ContentFiltered) None이 아니라 그대로 올린다 → service가 거절 답을 준다

실패 이유는 로그에만 남긴다. 질문 원문은 로그에 남기지 않는다.
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.chatbot import config, prompt
from app.chatbot.validator import ValidationFailed, validate
from app.core.config import get_settings
from app.core.db import get_engine
from app.places.repository import Place
from app.recommendations.azure_openai import AzureOpenAIClient, AzureOpenAIError, ContentFiltered
from app.recommendations.paragraphs import Paragraph, PostgresParagraphs

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RagAnswer:
    answer: str
    cited: list[Paragraph]  # 답에 쓴 문단
    place_ids: list[int]  # 답에 [장소 정보]를 쓴 장소
    action_id: int | None  # 바로 가기로 붙일 앱 기능 (questions.json의 id)
    found: bool = True  # 주어진 자료로 답했는지 (false면 범위 밖 안내나 "모르옵니다")


class Llm(Protocol):
    def embed(self, text: str) -> list[float]: ...

    def chat_json(self, messages: list[dict]) -> str: ...


class Paragraphs(Protocol):
    def nearest(self, place_id: int, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]: ...

    def search(self, vector: list[float], k: int, source: str, model_version: str) -> list[Paragraph]: ...


class ChatRag:
    def __init__(
        self,
        paragraphs: Paragraphs,
        llm: Llm,
        questions: list[dict],
        source: str = config.SOURCE,
        model_version: str = config.EMBED_MODEL_VERSION,
        top_k: int = config.TOP_K,
        place_k: int = config.PLACE_K,
        info_places: int = config.INFO_PLACES,
        max_chars: dict[str, int] = config.MAX_CHARS,
        check_numbers: bool = config.CHECK_NUMBERS,
    ) -> None:
        self.paragraphs = paragraphs
        self.llm = llm
        self.questions = questions
        self.action_ids = {q["id"] for q in questions}
        self.source = source
        self.model_version = model_version
        self.top_k = top_k
        self.place_k = place_k
        self.info_places = info_places
        self.max_chars = max_chars
        self.check_numbers = check_numbers

    def answer(
        self,
        message: str,
        *,
        lang: str,
        places: dict[int, Place],
        base: Place | None = None,
        history: list[dict] | None = None,
    ) -> RagAnswer | None:
        """
        places: 장소 번호 → 장소 (전체)
        base: 장소 화면에서 열었거나 글에 나온 장소
        history: 앞선 대화 (이미 개수를 줄여서 준다)
        """
        max_chars = self.max_chars.get(lang) or self.max_chars["ko"]
        try:
            found = self._find(message, base)
            info_places = self._info_places(base, found, places)
            overview = prompt.app_overview(list(places.values()), lang)
            messages = prompt.build_messages(
                message, found, info_places, self.questions, places, lang=lang, max_chars=max_chars, base=base, history=history,
                history_max_chars=config.HISTORY_MAX_CHARS, overview=overview,
            )
            raw = self.llm.chat_json(messages)
            valid = validate(
                raw,
                found,
                {p.id: prompt.place_info(p, lang) for p in info_places},
                self.action_ids,
                message,
                max_chars=max_chars,
                check_numbers=self.check_numbers,
                forbid_hangul=lang != "ko",
                overview=overview,
            )
        except ContentFiltered:
            raise
        except (AzureOpenAIError, SQLAlchemyError, ValidationFailed) as e:
            logger.warning("챗봇 AI 답 실패 → 정해 둔 답으로 대체: %s: %s", type(e).__name__, e)
            return None
        return RagAnswer(valid.answer, valid.cited, valid.place_ids, valid.action_id, valid.found)

    def _find(self, message: str, base: Place | None) -> list[Paragraph]:
        # 기준 장소 이름을 붙여 임베딩한다 ("언제 지어졌어?"만으로는 어느 장소인지 모름)
        query = f"{base.name.get('ko')}: {message}" if base else message
        vector = self.llm.embed(query)
        first = self.paragraphs.nearest(base.id, vector, self.place_k, self.source, self.model_version) if base else []
        rest = self.paragraphs.search(vector, self.top_k, self.source, self.model_version)
        merged = {p.paragraph_id: p for p in first + rest}  # 기준 장소 문단이 먼저, 겹치면 하나만
        return list(merged.values())[: max(self.top_k, len(first))]

    def _info_places(self, base: Place | None, found: list[Paragraph], places: dict[int, Place]) -> list[Place]:
        ids = ([base.id] if base else []) + [p.place_id for p in found]
        return [places[i] for i in dict.fromkeys(ids) if i in places][: self.info_places]


@lru_cache
def _azure_client() -> AzureOpenAIClient:
    s = get_settings()
    return AzureOpenAIClient(s.azure_openai_endpoint, s.azure_openai_key, s.azure_openai_chat_deployment, s.azure_openai_embed_deployment)


def get_chat_rag() -> ChatRag | None:
    """AI 답기. 쓸 수 없으면(키·DB 없음, 로컬 개발, CHAT_ANSWERER=rule) None → service가 정해 둔 답만 쓴다."""
    if config.ANSWERER == "rule":
        return None
    if not get_settings().rag_configured:
        if config.ANSWERER == "rag":
            logger.warning("CHAT_ANSWERER=rag인데 Azure OpenAI 설정이나 DATABASE_URL이 비어 있어 정해 둔 답만 씀")
        return None
    from app.chatbot.service import load_questions  # service가 이 파일을 불러오므로 여기서 불러 순환을 피한다

    return ChatRag(PostgresParagraphs(get_engine()), _azure_client(), load_questions()["questions"])
