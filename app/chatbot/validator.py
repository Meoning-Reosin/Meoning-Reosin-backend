"""LLM이 쓴 챗봇 답이 쓸 만한지 확인한다. 하나라도 어긋나면 LLM 답을 버리고 정해 둔 답(규칙 기반)으로 대체한다.

LLM이 돌려준 글: {"answer", "found": bool, "evidence_ids": [문단 번호], "place_ids": [장소 번호], "action_id": 기능 번호 | null}

필수
  1. JSON 객체이고 answer가 비어 있지 않다
  2. evidence_ids는 우리가 준 문단의 번호뿐이다 (빈 목록은 괜찮다: 앱 기능 안내, 이용 정보, "모르옵니다")
  3. place_ids는 우리가 [장소 정보]를 준 장소의 번호뿐이다
  4. action_id는 null이거나 앱 기능 번호다
  5. found는 true/false다. 없으면 근거(문단·장소 정보·기능)를 하나라도 썼는지로 정한다
규칙
  1. 답이 글자 수 상한 이내다
  2. 답 안의 숫자(1897년, 09:00, 3층)는 인용한 문단, 쓴 장소 정보, 사용자 질문 중 어딘가에 있다 (설정으로 끌 수 있음)
     개수("34곳", "3개", "10 places")는 앱 소개(장소 수·지역별 개수)에 있어도 된다
     "세 곳"처럼 한글로 쓴 수는 확인하지 못한다
     시각은 바꿔 쓴 모양도 받는다: 09:00 → "9시", 18:00 → "오후 6시" (앞의 0을 뺀 수, 13~23시는 12를 뺀 수)
     "1. ", "2) " 같은 목록 번호와 프롬프트 이름표("기능 3", "문단 12", "장소 5")는 숫자로 보지 않는다
  3. 한국어가 아닌 화면(forbid_hangul)이면 답에 한글이 없다

순수 함수라 LLM·DB 없이 시험한다. 숫자·한글 확인은 연결 설명의 validator와 같은 함수를 쓴다.
"""

import json
import re
from dataclasses import dataclass

from app.recommendations.paragraphs import Paragraph
from app.recommendations.validator import ValidationFailed, has_hangul, numbers_in

__all__ = ["ValidAnswer", "ValidationFailed", "validate"]


@dataclass(frozen=True)
class ValidAnswer:
    answer: str
    cited: list[Paragraph]  # 인용한 문단 (evidence_ids 순서, 중복 없음)
    place_ids: list[int]  # [장소 정보]를 쓴 장소 (중복 없음)
    action_id: int | None
    found: bool  # 주어진 자료로 답했는지. false면 범위 밖 안내나 "모르옵니다" (응답의 is_fallback)


# 개수: 수 + 곳·개·places ("34곳", "3 places"). 이 수만 [앱 소개]의 숫자와 비교한다 (시각·연도는 앱 소개로 통과시키지 않음)
_COUNT = re.compile(r"(\d+)\s*(?:곳|개|places?\b)")

# 목록 번호: 글 처음이나 공백 뒤의 한두 자리 수 + 점·닫는 괄호 + 공백 ("1. 촬영", "2) 지도")
_LIST_MARKER = re.compile(r"(?:^|(?<=\s))\d{1,2}[.)](?=\s)", re.MULTILINE)
# 프롬프트 이름표: LLM이 자료 번호를 답에 옮겨 쓴 것 ("기능 1", "[문단 12]", "장소 5")
_LABEL = re.compile(r"(?:기능|문단|장소)\s*\d+")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)  # true를 1로 읽지 않게


def _with_clock_forms(numbers: set[str]) -> set[str]:
    """근거의 숫자에 시각을 바꿔 쓴 모양을 더한다 ("09" → "9", "18" → "6"). 연도처럼 큰 수는 그대로."""
    forms = set(numbers)
    for n in numbers:
        if n.isdigit() and int(n) <= 24:
            forms.add(str(int(n)))
            if 13 <= int(n) <= 24:
                forms.add(str(int(n) - 12))
    return forms


def _int_list(data: dict, key: str) -> list[int]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(_is_int(i) for i in value):
        raise ValidationFailed(f"{key}가 숫자 목록이 아님")
    return list(dict.fromkeys(value))  # 중복 제거, 순서 유지


def validate(
    raw: str,
    provided: list[Paragraph],
    place_info: dict[int, str],
    action_ids: set[int],
    question: str,
    *,
    max_chars: int,
    check_numbers: bool,
    forbid_hangul: bool = False,
    overview: str = "",
) -> ValidAnswer:
    """
    raw: LLM이 돌려준 글
    provided: LLM에게 준 문단 전부
    place_info: LLM에게 [장소 정보]로 준 장소 번호 → 그 글 (숫자 확인용)
    action_ids: 앱 기능 번호 (questions.json의 id)
    question: 사용자가 쓴 질문 (질문에 나온 숫자는 답에 써도 된다)
    overview: LLM에게 늘 주는 [앱 소개] 글 (장소 수 등. 이 숫자도 답에 써도 된다)
    """
    # 필수 1: 모양
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise ValidationFailed("JSON이 아님") from e
    if not isinstance(data, dict):
        raise ValidationFailed("JSON이 객체가 아님")
    answer = data.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise ValidationFailed("answer가 비어 있음")
    answer = answer.strip()

    # 필수 2·3: 준 번호만
    by_id = {p.paragraph_id: p for p in provided}
    evidence_ids = _int_list(data, "evidence_ids")
    unknown = [i for i in evidence_ids if i not in by_id]
    if unknown:
        raise ValidationFailed(f"주지 않은 문단 번호: {unknown}")
    cited = [by_id[i] for i in evidence_ids]
    place_ids = _int_list(data, "place_ids")
    unknown = [i for i in place_ids if i not in place_info]
    if unknown:
        raise ValidationFailed(f"장소 정보를 주지 않은 장소 번호: {unknown}")

    # 필수 4: 앱 기능 번호
    action_id = data.get("action_id")
    if action_id is not None and (not _is_int(action_id) or action_id not in action_ids):
        raise ValidationFailed(f"없는 기능 번호: {action_id!r}")

    # 필수 5: 답을 찾았는지
    found = data.get("found")
    if found is None:
        found = bool(cited or place_ids or action_id is not None)
    elif not isinstance(found, bool):
        raise ValidationFailed(f"found가 true/false가 아님: {found!r}")

    # 규칙 1: 글자 수
    if len(answer) > max_chars:
        raise ValidationFailed(f"답이 {len(answer)}자 (상한 {max_chars}자)")

    # 규칙 2: 답의 숫자는 인용한 문단, 쓴 장소 정보, 질문에 있어야 함
    if check_numbers:
        sources = [question] + [p.content for p in cited] + [place_info[i] for i in place_ids]
        allowed = _with_clock_forms(set().union(*(numbers_in(text) for text in sources)))
        text = _LABEL.sub("", _LIST_MARKER.sub("", answer))
        counts = set(_COUNT.findall(text))
        invented = (numbers_in(_COUNT.sub("", text)) - allowed) | (counts - allowed - numbers_in(overview))
        if invented:
            raise ValidationFailed(f"근거에 없는 숫자: {sorted(invented)}")

    # 규칙 3: 한국어가 아닌 화면에는 한글이 없어야 함
    if forbid_hangul and has_hangul(answer):
        raise ValidationFailed("답에 한글이 섞여 있음")

    return ValidAnswer(answer, cited, place_ids, action_id, found)
