"""연결 설명(API 19)을 RAG로 만든다: 근거 문단 검색 → 프롬프트 → Azure OpenAI → 검증.

흐름 (AI 파트 결정 12/1, 노션 "설명 프롬포트 (RAG)")
1. 근거 문단 찾기 (paragraphs.py)
   - 시대·건물·종교 칩: 칩 태그를 임베딩해서 두 장소의 문단 중 가까운 k개씩
   - 지역 칩, 칩 없음: 두 장소의 문단끼리 가장 가까운 짝에서 k개씩
2. 프롬프트를 만들어 LLM에게 보낸다 (prompt.py, azure_openai.py) → {"explanation", "evidence_ids"}
3. 검증한다 (validator.py)
4. 통과하면 Explanation, 어느 단계든 실패하면 None → service가 대본 첫 문장으로 대체한다 (is_fallback)

실패 이유는 로그에만 남긴다 (사용자에게는 대본 첫 문장이 보임). service는 이 창구(Explainer)만 본다.

만든 설명은 서버가 하루 동안 기억한다 (CachedExplainer). 같은 두 장소를 다시 보면 LLM을 부르지 않는다 (약 2초 → 0.4초).
"""

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.errors import AppError
from app.recommendations import config, prompt, schemas
from app.recommendations.azure_openai import AzureOpenAIClient, AzureOpenAIError
from app.recommendations.paragraphs import Paragraph, Paragraphs, PostgresParagraphs
from app.recommendations.scorer import AXES
from app.recommendations.validator import ValidationFailed, validate

logger = logging.getLogger(__name__)

REGION = "region"  # 지역 칩의 axis 값 (시대·건물·종교 축이 아니라 가까운 순으로 정렬하는 칩)


@dataclass(frozen=True)
class Chip:
    """사용자가 누른 칩. 칩은 지금 장소의 AI 태그이고, 값은 그 태그의 축 + 태그 글자다."""

    axis: str  # era / building / religion / region
    tag: str | None  # 칩에 쓰인 글 (예: "붉은 벽돌"). 지역 칩은 없을 수 있음


def make_chip(axis: str | None, tag: str | None) -> Chip | None:
    """API 19의 chip_axis, chip_tag → Chip. 둘 다 없으면 None(칩 없음). 잘못된 조합이면 INVALID_CHIP."""
    tag = tag.strip() if tag else None
    if axis is None:
        if tag:
            raise AppError("INVALID_CHIP")
        return None
    if axis == REGION:
        return Chip(REGION, tag or None)
    if axis in AXES and tag:
        return Chip(axis, tag)
    raise AppError("INVALID_CHIP")


@dataclass(frozen=True)
class Explanation:
    text: str
    topic: str | None  # 화면 주제. 칩이 있을 때만: 한국어는 칩 태그, 그 밖의 언어는 LLM이 만든 주제. 없으면 None (service가 기본 문구를 정함)
    references: list[schemas.Reference]  # 장소마다 하나 (그 장소에서 인용한 첫 문단)


class Explainer(Protocol):
    def explain(self, a_id: int, a_name: str, b_id: int, b_name: str, *, lang: str, chip: Chip | None) -> Explanation | None:
        """A에서 B로 이어지는 설명. 만들지 못하면 None."""
        ...


class Llm(Protocol):
    def embed(self, text: str) -> list[float]: ...

    def chat_json(self, messages: list[dict]) -> str: ...


# 인용 출처 이름 (service의 대본 대체 문구와 같은 말씨)
_TITLE = {
    "script": {"ko": "{name} 해설 대본", "en": "{name} narration"},
    "intro": {"ko": "{name} 소개", "en": "{name} introduction"},
}
_SOURCE = {"script": {"ko": "odii", "en": "odii"}, "intro": {"ko": "워크크 기획팀", "en": "Walk Creator Crew planning team"}}


def _topic(chip: Chip | None, lang: str, llm_topic: str | None) -> str | None:
    """화면에 보이는 주제. None이면 service가 기본 문구(같이 가진 카테고리 이름 등)를 쓴다.
    - 칩이 없으면 None
    - 칩 태그는 한국어뿐이라, 한국어 화면은 태그 그대로 쓰고 그 밖의 화면은 LLM이 화면 언어로 만든 주제를 쓴다 (비면 None)
    """
    if chip is None:
        return None
    return chip.tag if lang == "ko" else llm_topic


class RagExplainer:
    def __init__(
        self,
        paragraphs: Paragraphs,
        llm: Llm,
        source: str = config.RAG_SOURCE,
        model_version: str = config.EMBED_MODEL_VERSION,
        top_k: int = config.RAG_TOP_K,
        max_chars: dict[str, int] = config.RAG_MAX_CHARS,
        check_max_chars: dict[str, int] = config.RAG_CHECK_MAX_CHARS,
        check_numbers: bool = config.RAG_CHECK_NUMBERS,
    ) -> None:
        self.paragraphs = paragraphs
        self.llm = llm
        self.source = source
        self.model_version = model_version
        self.top_k = top_k
        self.max_chars = max_chars
        self.check_max_chars = check_max_chars
        self.check_numbers = check_numbers

    def explain(self, a_id: int, a_name: str, b_id: int, b_name: str, *, lang: str, chip: Chip | None) -> Explanation | None:
        max_chars = self.max_chars.get(lang) or self.max_chars["ko"]  # 프롬프트로 요청하는 길이
        check_max_chars = self.check_max_chars.get(lang) or max_chars  # 검증 상한 (영어는 요청 길이보다 넉넉하게)
        try:
            a_paragraphs, b_paragraphs = self._find(a_id, b_id, chip)
            if not a_paragraphs or not b_paragraphs:  # 한쪽 문단이 없으면 "이어진다"를 쓸 근거가 없음 → LLM을 부르지 않음
                logger.info("근거 문단 없음 → 대본 첫 문장으로 대체: 장소 %s(%d개) %s(%d개)", a_id, len(a_paragraphs), b_id, len(b_paragraphs))
                return None
            messages = prompt.build_messages(
                a_name, b_name, a_paragraphs, b_paragraphs, lang=lang, max_chars=max_chars, chip_tag=chip.tag if chip else None
            )
            raw = self.llm.chat_json(messages)
            valid = validate(
                raw,
                a_paragraphs + b_paragraphs,
                a_id,
                b_id,
                max_chars=check_max_chars,
                check_numbers=self.check_numbers,
                forbid_hangul=lang != "ko",  # 한국어가 아닌 화면에 한글이 섞이면 실패 → 그 언어의 대본 첫 문장으로 대체
            )
        except (AzureOpenAIError, SQLAlchemyError, ValidationFailed) as e:
            logger.warning("연결 설명 실패 → 대본 첫 문장으로 대체 (장소 %s→%s): %s: %s", a_id, b_id, type(e).__name__, e)
            return None

        return Explanation(
            text=valid.explanation,
            topic=_topic(chip, lang, valid.topic),
            references=self._references(valid.cited, {a_id: a_name, b_id: b_name}, lang),
        )

    def _find(self, a_id: int, b_id: int, chip: Chip | None) -> tuple[list[Paragraph], list[Paragraph]]:
        """두 장소의 근거 문단"""
        if chip is not None and chip.axis in AXES and chip.tag:
            vector = self.llm.embed(chip.tag)
            return (
                self.paragraphs.nearest(a_id, vector, self.top_k, self.source, self.model_version),
                self.paragraphs.nearest(b_id, vector, self.top_k, self.source, self.model_version),
            )
        pairs = self.paragraphs.closest_pairs(a_id, b_id, self.top_k, self.source, self.model_version)
        # 짝 k개에는 같은 문단이 여러 번 나올 수 있어서 장소마다 겹치지 않게 모은다
        a_paragraphs = list({a.paragraph_id: a for a, _ in pairs}.values())[: self.top_k]
        b_paragraphs = list({b.paragraph_id: b for _, b in pairs}.values())[: self.top_k]
        return a_paragraphs, b_paragraphs

    @staticmethod
    def _references(cited: list[Paragraph], names: dict[int, str], lang: str) -> list[schemas.Reference]:
        """인용한 문단 → 장소마다 하나 (화면이 "제목 (출처)"로 이어 붙여 보여 주므로 문단마다 만들지 않음)"""
        references = []
        for place_id, name in names.items():
            first = next(p for p in cited if p.place_id == place_id)  # validator가 두 장소 모두 인용했음을 확인함
            titles = _TITLE.get(first.source, _TITLE["script"])
            sources = _SOURCE.get(first.source, _SOURCE["script"])
            references.append(
                schemas.Reference(
                    title=titles.get(lang, titles["ko"]).format(name=name),
                    source=sources.get(lang, sources["ko"]),
                    paragraph_id=first.paragraph_id,
                )
            )
        return references


@lru_cache
def _azure_client() -> AzureOpenAIClient:
    s = get_settings()
    return AzureOpenAIClient(s.azure_openai_endpoint, s.azure_openai_key, s.azure_openai_chat_deployment, s.azure_openai_embed_deployment)


def use_rag() -> bool:
    if config.EXPLAINER == "template":
        return False
    configured = get_settings().rag_configured
    if config.EXPLAINER == "rag" and not configured:
        logger.warning("RECOMMEND_EXPLAINER=rag인데 Azure OpenAI 설정이나 DATABASE_URL이 비어 있어 템플릿 설명을 씀")
    return configured


class ExplanationCache:
    """만든 설명을 기억해 두는 곳. 서버 하나에 하나 (요청마다 새로 만드는 설명기와 따로 산다).

    실패(None)는 기억하지 않는다: 다음에 다시 만들어 본다.
    """

    def __init__(self, ttl_seconds: float = 24 * 3600, max_items: int = 2000, clock=time.monotonic) -> None:
        self.ttl = ttl_seconds
        self.max_items = max_items
        self.clock = clock
        self._items: OrderedDict[tuple, tuple[float, Explanation]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple) -> Explanation | None:
        with self._lock:
            found = self._items.get(key)
            if found is None:
                return None
            saved_at, explanation = found
            if self.clock() - saved_at > self.ttl:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return explanation

    def put(self, key: tuple, explanation: Explanation) -> None:
        with self._lock:
            self._items[key] = (self.clock(), explanation)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:  # 가장 오래 안 쓴 것부터 버린다
                self._items.popitem(last=False)


class CachedExplainer:
    """다른 설명기를 감싸서, 같은 (두 장소, 언어, 칩)이면 기억해 둔 설명을 돌려준다."""

    def __init__(self, inner: Explainer, cache: ExplanationCache) -> None:
        self.inner = inner
        self.cache = cache

    def explain(self, a_id: int, a_name: str, b_id: int, b_name: str, *, lang: str, chip: Chip | None) -> Explanation | None:
        key = (a_id, a_name, b_id, b_name, lang, chip)
        found = self.cache.get(key)
        if found is not None:
            return found
        explanation = self.inner.explain(a_id, a_name, b_id, b_name, lang=lang, chip=chip)
        if explanation is not None:
            self.cache.put(key, explanation)
        return explanation


_explanations = ExplanationCache()


def get_explainer() -> Explainer | None:
    """설명기. 쓸 수 없으면(키·DB 없음, 로컬 개발) None → service가 예전 템플릿 설명을 쓴다."""
    if not use_rag():
        return None
    return CachedExplainer(RagExplainer(PostgresParagraphs(get_engine()), _azure_client()), _explanations)
