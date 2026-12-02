"""LLM 설명 검증(validator.py) 테스트. LLM·DB 없이 글과 문단만으로 시험한다."""

import json

import pytest

from app.recommendations.paragraphs import Paragraph
from app.recommendations.validator import ValidationFailed, has_hangul, numbers_in, validate

A, B = 1, 7
PROVIDED = [
    Paragraph(11, A, "script", 1, "환구단은 1897년에 만들어졌다.", 0.9),
    Paragraph(12, A, "script", 2, "하늘에 제사를 지내던 곳이다.", 0.8),
    Paragraph(21, B, "script", 1, "배재학당은 1885년에 세워졌고 건물은 3층이다.", 0.9),
    Paragraph(22, B, "script", 2, "붉은 벽돌 건물이다.", 0.7),
]


def raw(explanation="두 곳 모두 개화기에 세워졌어요.", evidence_ids=(11, 21), **extra):
    return json.dumps({"explanation": explanation, "evidence_ids": list(evidence_ids), **extra}, ensure_ascii=False)


def run(text, *, max_chars=200, check_numbers=True, **kw):
    return validate(text, PROVIDED, A, B, max_chars=max_chars, check_numbers=check_numbers, **kw)


def fails(text, message, **kw):
    with pytest.raises(ValidationFailed, match=message):
        run(text, **kw)


def test_valid_explanation_returns_cited_paragraphs_in_order():
    result = run(raw(evidence_ids=[21, 11, 21]))  # 중복은 한 번만, 적은 순서대로
    assert result.explanation == "두 곳 모두 개화기에 세워졌어요."
    assert [p.paragraph_id for p in result.cited] == [21, 11]


def test_explanation_is_stripped():
    assert run(raw("  공백이 있어요.  ")).explanation == "공백이 있어요."


# --- 필수 1: 모양 ---
@pytest.mark.parametrize("text", ["", "그냥 글입니다", "{깨진 json", "[1, 2]", "null", "123"])
def test_not_a_json_object(text):
    fails(text, "JSON")


@pytest.mark.parametrize("explanation", ["", "   ", None, 5, ["문장"]])
def test_explanation_must_be_nonempty_text(explanation):
    fails(json.dumps({"explanation": explanation, "evidence_ids": [11, 21]}), "explanation")


def test_missing_keys():
    fails(json.dumps({"evidence_ids": [11, 21]}), "explanation")
    fails(json.dumps({"explanation": "설명"}), "evidence_ids")


@pytest.mark.parametrize("ids", [[], None, "11", 11, [11, "21"], [11, 21.5], [True, 21]])
def test_evidence_ids_must_be_nonempty_list_of_ints(ids):
    fails(json.dumps({"explanation": "설명", "evidence_ids": ids}), "evidence_ids")


# --- 필수 2: 준 문단의 번호만 ---
def test_unknown_paragraph_id():
    fails(raw(evidence_ids=[11, 999]), "주지 않은 문단")


# --- 규칙 1: 두 장소 모두 인용 ---
def test_must_cite_both_places():
    fails(raw(evidence_ids=[11, 12]), "한쪽")
    fails(raw(evidence_ids=[21, 22]), "한쪽")


# --- 규칙 2: 글자 수 ---
def test_length_limit():
    assert run(raw("가" * 200)).explanation == "가" * 200
    fails(raw("가" * 201), "201자")
    fails(raw("가" * 50), "상한 30자", max_chars=30)


# --- 규칙 3: 숫자는 인용한 문단에 있어야 함 ---
def test_numbers_in_explanation_must_be_in_cited_paragraphs():
    assert run(raw("환구단은 1897년, 배재학당은 1885년에 세워졌어요.")).cited  # 둘 다 인용한 문단에 있음
    fails(raw("환구단은 1900년에 만들어졌어요."), "1900")  # 지어낸 연도


def test_number_check_only_uses_cited_paragraphs():
    # 1885는 배재학당 문단(21)에 있지만, 21을 인용하지 않고 22만 인용하면 근거가 없는 숫자다
    fails(raw("배재학당은 1885년에 세워졌어요.", evidence_ids=[11, 22]), "1885")


def test_direction_explanation_numbers_subset_of_paragraph_numbers():
    # 인용한 문단에 3, 1885가 있어도 설명이 안 써도 된다 (반대 방향은 검사하지 않음)
    assert run(raw("두 곳 모두 근대 건물이에요.", evidence_ids=[11, 21])).cited


def test_number_check_can_be_turned_off():
    text = raw("환구단은 1900년에 만들어졌어요.")
    assert run(text, check_numbers=False).explanation.startswith("환구단은 1900년")


def test_numbers_in():
    assert numbers_in("1,885년 3층 2.5km 100") == {"1885", "3", "2.5", "100"}
    assert numbers_in("숫자 없음") == set()


# --- 규칙 4: 한국어가 아닌 화면의 설명에는 한글이 없어야 함 ---
def test_forbid_hangul_rejects_korean_left_in_english_explanation():
    fails(raw("Both were built in the Hwangudan 환구단 era."), "한글", forbid_hangul=True)
    fails(raw("The 붉은 벽돌 building."), "한글", forbid_hangul=True)
    assert run(raw("Both were built in the same era."), forbid_hangul=True).explanation  # 영어만이면 통과


def test_hangul_is_allowed_unless_forbidden():
    assert run(raw("두 곳 모두 개화기에 세워졌어요.")).explanation  # 한국어 화면의 기본값
    assert run(raw("English with 한글"), forbid_hangul=False).explanation


def test_has_hangul():
    assert has_hangul("환구단") and has_hangul("abc 가") and has_hangul("ㄱ")
    assert not has_hangul("Hwangudan 1897 - era.") and not has_hangul("")


# --- 화면 주제(topic) ---
def test_topic_is_returned_trimmed():
    assert run(raw(topic="  Red brick  ")).topic == "Red brick"


@pytest.mark.parametrize("topic", [None, "", "   ", 5, ["Red brick"], {"a": 1}, "x" * 31])
def test_missing_or_bad_topic_is_dropped_but_explanation_is_kept(topic):
    extra = {} if topic is None else {"topic": topic}
    result = run(raw(**extra))
    assert result.topic is None and result.explanation  # 주제 때문에 설명을 버리지 않음


def test_topic_length_limit_is_a_setting():
    assert run(raw(topic="x" * 30)).topic == "x" * 30
    assert run(raw(topic="x" * 20), topic_max_chars=10).topic is None


def test_topic_with_hangul_is_dropped_when_forbidden():
    result = run(raw("Both were built then.", topic="붉은 벽돌"), forbid_hangul=True)
    assert result.topic is None and result.explanation == "Both were built then."
    assert run(raw(topic="붉은 벽돌")).topic == "붉은 벽돌"  # 한국어 화면에서는 그대로
