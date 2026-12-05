"""비속어 검사 (닉네임, 일정 이름, 메모, 일정 대화, 챗봇 질문).

검사기 두 가지 (get_moderator가 고름)
- WordListModerator: 금칙어 목록(config.py). MODERATION_URL이 없을 때, 테스트, 모델 서버 장애 때.
- RemoteModerator: ML 파트의 모델 서버에 묻는다 (POST {"text", "field"} → {"blocked", "labels", "score", "model_version"}).
  field는 어느 칸인지(nickname, title, memo, content, chat). 모델 서버가 칸마다 모델을 쓸지 정한다 (지금은 nickname, chat).
  금칙어 목록도 함께 적용한다. 모델 서버가 죽었거나 늦거나 이상한 답을 주면 경고 로그를 남기고
  금칙어 목록 결과만 쓴다 (모델 장애로 가입·일정 만들기가 막히지 않게).

service는 check_text(moderator, text, field)만 부른다. 걸리면 AppError("INAPPROPRIATE_TEXT", field=...).
챗봇은 400 대신 정해 둔 거절 답을 주려고 is_blocked(moderator, text, "chat")를 부른다.
"""

import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

import httpx

from app.core.config import get_settings
from app.core.errors import AppError
from app.moderation import config
from app.moderation import errors as _errors  # noqa: F401  INAPPROPRIATE_TEXT 등록

logger = logging.getLogger(__name__)

_NOT_LETTERS = re.compile(r"[^a-z가-힣ㄱ-ㆎ]")  # 영문 소문자, 한글 음절, 한글 자모만 남김


@dataclass(frozen=True)
class ModerationResult:
    blocked: bool
    labels: list[str] = field(default_factory=list)  # 걸린 까닭 (금칙어면 "wordlist", 모델이면 모델이 준 이름)
    score: float | None = None  # 모델 점수 (0~1). 금칙어 목록만 썼으면 None
    model_version: str | None = None


class TextModerator(Protocol):
    def check(self, text: str, field: str | None = None) -> ModerationResult: ...


def normalize(text: str) -> str:
    """비교용 글자: 소문자, 허용 단어 제거, 한글·영문 말고 모두 지움."""
    lowered = text.lower()
    compact = _NOT_LETTERS.sub("", lowered)
    for word in config.ALLOWED_WORDS:
        compact = compact.replace(word, "")
    return compact


class WordListModerator:
    def __init__(self, words: tuple[str, ...] = config.BLOCKED_WORDS) -> None:
        self.words = tuple(w.lower() for w in words)

    def check(self, text: str, field: str | None = None) -> ModerationResult:
        """금칙어 목록은 칸과 상관없이 같다."""
        compact = normalize(text)
        if any(word in compact for word in self.words):
            return ModerationResult(blocked=True, labels=["wordlist"])
        return ModerationResult(blocked=False)


class RemoteModerator:
    def __init__(self, url: str, fallback: TextModerator | None = None, http: httpx.Client | None = None) -> None:
        self.url = url
        self.fallback = fallback or WordListModerator()
        self.http = http or httpx.Client(timeout=config.REMOTE_TIMEOUT_S)

    def check(self, text: str, field: str | None = None) -> ModerationResult:
        local = self.fallback.check(text, field)
        if local.blocked:
            return local  # 확실히 걸리는 말은 모델 서버를 부르지 않는다
        try:
            payload = {"text": text} if field is None else {"text": text, "field": field}
            response = self.http.post(self.url, json=payload)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("blocked"), bool):
                raise ValueError("blocked 값이 없음")
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("비속어 모델 서버를 쓸 수 없어 금칙어 목록만으로 검사합니다: %s", e)
            return local
        score = data.get("score")
        return ModerationResult(
            blocked=data["blocked"],
            labels=[str(label) for label in data.get("labels") or []],
            score=float(score) if isinstance(score, (int, float)) else None,
            model_version=str(data["model_version"]) if data.get("model_version") else None,
        )


@lru_cache(maxsize=1)
def _remote(url: str) -> RemoteModerator:
    return RemoteModerator(url)  # HTTP 연결을 요청마다 새로 만들지 않게 하나를 같이 쓴다


def get_moderator() -> TextModerator:
    url = get_settings().moderation_url
    return _remote(url) if url else WordListModerator()


def is_blocked(moderator: TextModerator, text: str | None, field: str | None = None) -> bool:
    return bool(text and text.strip()) and moderator.check(text, field).blocked


def check_text(moderator: TextModerator, text: str | None, field_name: str) -> None:
    """걸리면 400 INAPPROPRIATE_TEXT. 응답 detail.field로 어느 칸인지 알려 준다 (nickname, title, memo, content)."""
    if is_blocked(moderator, text, field_name):
        raise AppError("INAPPROPRIATE_TEXT", field=field_name)
