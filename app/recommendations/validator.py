"""LLM이 쓴 연결 설명이 쓸 만한지 확인한다. 하나라도 어긋나면 설명을 쓰지 않고 대본 첫 문장으로 대체한다.

LLM이 돌려준 글: {"explanation": "...", "topic": "...", "evidence_ids": [문단 번호, ...]}

필수 (이게 안 맞으면 읽을 수도 믿을 수도 없음)
  1. JSON이고 explanation(글), evidence_ids(번호 목록)가 비어 있지 않다
  2. evidence_ids의 번호는 우리가 준 문단의 번호뿐이다 (없는 번호를 지어내지 않음)
규칙 (규칙 3은 설정으로 끌 수 있음)
  1. 인용한 문단에 두 장소의 문단이 각각 하나 이상 들어 있다 (한쪽 이야기만으로는 "이어진다"는 설명이 안 됨)
  2. 설명이 글자 수 상한 이내다 (언어별 설정)
  3. 설명 안의 숫자(1885, 3층)는 인용한 문단에도 있다 (연도·숫자가 LLM이 가장 쉽게 지어내는 것. 문자열 비교라 비용이 없음)
     방향 주의: 설명의 숫자 ⊆ 인용한 문단의 숫자. 인용한 문단에 있는 숫자를 설명이 안 써도 괜찮다.
  4. 한국어가 아닌 화면(forbid_hangul)이면 설명에 한글이 섞여 있지 않다 (근거 문단이 한국어라 옮기지 않고 그대로 베끼는 경우를 막음)
topic(화면 주제)은 있으면 쓰고, 없거나 너무 길면 버린다. 주제 때문에 설명 전체를 버리지는 않는다.

순수 함수라 LLM·DB 없이 시험한다.
"""

import json
import re
from dataclasses import dataclass

from app.recommendations import config
from app.recommendations.paragraphs import Paragraph


class ValidationFailed(Exception):
    """검증 실패. 메시지는 로그용 이유 (사용자에게 보이지 않음)"""


@dataclass(frozen=True)
class ValidExplanation:
    explanation: str
    cited: list[Paragraph]  # 인용한 문단 (evidence_ids 순서, 중복 없음)
    topic: str | None = None  # 화면 주제. LLM이 안 줬거나 너무 길면 None


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3})")
_HANGUL = re.compile("[\u1100-\u11ff\u3131-\u318e\uac00-\ud7a3]")


def has_hangul(text: str) -> bool:
    return bool(_HANGUL.search(text))


def numbers_in(text: str) -> set[str]:
    """글 안의 숫자들. 천 단위 쉼표는 없앤다 ("1,885" → "1885")."""
    return set(_NUMBER.findall(_THOUSANDS_COMMA.sub("", text)))


def validate(
    raw: str,
    provided: list[Paragraph],
    place_a: int,
    place_b: int,
    *,
    max_chars: int,
    check_numbers: bool,
    forbid_hangul: bool = False,
    topic_max_chars: int = config.RAG_TOPIC_MAX_CHARS,
) -> ValidExplanation:
    """
    raw: LLM이 돌려준 글
    provided: LLM에게 준 문단 전부 (두 장소의 문단)
    통과하면 ValidExplanation, 아니면 ValidationFailed
    """
    # 필수 1: 모양
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise ValidationFailed("JSON이 아님") from e
    if not isinstance(data, dict):
        raise ValidationFailed("JSON이 객체가 아님")
    explanation = data.get("explanation")
    if not isinstance(explanation, str) or not explanation.strip():
        raise ValidationFailed("explanation이 비어 있음")
    explanation = explanation.strip()
    evidence_ids = data.get("evidence_ids")
    if not isinstance(evidence_ids, list) or not evidence_ids:
        raise ValidationFailed("evidence_ids가 비어 있음")
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in evidence_ids):  # true를 1로 읽지 않게 bool 제외
        raise ValidationFailed("evidence_ids에 숫자가 아닌 값이 있음")

    # 필수 2: 준 문단의 번호만
    by_id = {p.paragraph_id: p for p in provided}
    unknown = [i for i in evidence_ids if i not in by_id]
    if unknown:
        raise ValidationFailed(f"주지 않은 문단 번호: {unknown}")
    cited = [by_id[i] for i in dict.fromkeys(evidence_ids)]  # 중복 제거, 순서 유지

    # 규칙 1: 두 장소 모두 인용
    cited_places = {p.place_id for p in cited}
    if place_a not in cited_places or place_b not in cited_places:
        raise ValidationFailed("한쪽 장소의 문단만 인용함")

    # 규칙 2: 글자 수
    if len(explanation) > max_chars:
        raise ValidationFailed(f"설명이 {len(explanation)}자 (상한 {max_chars}자)")

    # 규칙 3: 설명의 숫자는 인용한 문단에 있어야 함
    if check_numbers:
        allowed = set().union(*(numbers_in(p.content) for p in cited))
        invented = numbers_in(explanation) - allowed
        if invented:
            raise ValidationFailed(f"인용한 문단에 없는 숫자: {sorted(invented)}")

    # 규칙 4: 한국어가 아닌 화면의 설명에는 한글이 없어야 함
    if forbid_hangul and has_hangul(explanation):
        raise ValidationFailed("설명에 한글이 섞여 있음")

    # 화면 주제: 없거나 문자열이 아니거나 너무 길거나 (한글 금지인데) 한글이 있으면 버림. 설명은 버리지 않음
    topic = data.get("topic")
    topic = topic.strip() if isinstance(topic, str) else ""
    if not topic or len(topic) > topic_max_chars or (forbid_hangul and has_hangul(topic)):
        topic = None

    return ValidExplanation(explanation, cited, topic)
