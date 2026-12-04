"""챗봇 AI 답 검증(app/chatbot/validator.py) 테스트. 순수 함수라 LLM·DB 없이 시험한다."""

import json

import pytest

from app.chatbot.validator import ValidationFailed, validate
from app.recommendations.paragraphs import Paragraph

PARAS = [
    Paragraph(11, 1, "script", 1, "환구단은 1897년에 만들어졌다.", 0.9),
    Paragraph(21, 7, "script", 1, "배재학당은 1885년에 세워졌다.", 0.8),
]
INFO = {3: "- 운영 시간: 09:00~18:00\n- 쉬는 날: 매주 월요일", 1: "- 입장료: 무료"}
ACTIONS = {1, 2, 3}


def run(
    answer="환구단은 1897년에 만들어졌사옵니다.", evidence_ids=(11,), place_ids=(), action_id=None, question="언제?", max_chars=100,
    check_numbers=True, found=None, **kw,
):
    body = {"answer": answer, "evidence_ids": list(evidence_ids), "place_ids": list(place_ids), "action_id": action_id}
    if found is not None:
        body["found"] = found
    raw = json.dumps(body, ensure_ascii=False)
    return validate(raw, PARAS, INFO, ACTIONS, question, max_chars=max_chars, check_numbers=check_numbers, **kw)


def test_good_answer():
    valid = run()
    assert valid.answer == "환구단은 1897년에 만들어졌사옵니다."
    assert [p.paragraph_id for p in valid.cited] == [11] and valid.place_ids == [] and valid.action_id is None


def test_feature_answer_without_paragraphs():
    valid = run(answer="촬영 화면을 여시옵소서.", evidence_ids=(), action_id=1)
    assert valid.cited == [] and valid.action_id == 1


def test_place_info_answer():
    valid = run(answer="09:00~18:00에 여옵니다.", evidence_ids=(), place_ids=(3, 3))
    assert valid.place_ids == [3] and valid.cited == []


def test_missing_lists_are_empty():
    valid = validate(json.dumps({"answer": "모르옵니다"}), PARAS, INFO, ACTIONS, "q", max_chars=100, check_numbers=True)
    assert valid.cited == [] and valid.place_ids == [] and valid.action_id is None


def test_duplicates_removed_in_order():
    assert [p.paragraph_id for p in run(evidence_ids=(21, 11, 21), answer="두 곳").cited] == [21, 11]


def test_list_numbers_are_not_counted():
    run(answer="1. 사진으로 장소 찾기 2. 가까운 관광지 보기 3) 일정 짜기", evidence_ids=())
    run(answer="할 수 있는 일:\n1. 촬영\n2. 지도", evidence_ids=())
    run(answer="기능 1로 사진을 찾고, 기능 2로 지도를 보시옵소서.", evidence_ids=())  # 프롬프트 이름표
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="1. 환구단은 1900년에 세워졌사옵니다.")  # 목록 번호는 빼도 지어낸 연도는 걸린다


def test_found():
    assert run(answer="워크크는 서울 역사 도보 여행 앱이옵니다.", evidence_ids=(), found=True).found is True  # 앱 소개
    assert run(answer="답하기 어렵사옵니다.", evidence_ids=(), found=False).found is False  # 범위 밖
    assert run().found is True  # found가 없으면 근거를 썼는지로 정한다
    assert run(answer="모르옵니다.", evidence_ids=()).found is False
    with pytest.raises(ValidationFailed, match="found"):
        run(found="yes")


def test_number_from_app_overview_is_allowed():
    run(answer="장소가 34곳 있사옵니다.", evidence_ids=(), overview="- 등록된 장소: 34곳")
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="장소가 3곳 있사옵니다.", evidence_ids=(), overview="- 등록된 장소: 34곳")
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="34시에 여옵니다.", evidence_ids=(), overview="- 등록된 장소: 34곳")  # 개수가 아닌 수는 앱 소개로 통과 안 됨


def test_clock_written_differently_is_allowed():
    run(answer="오전 9시부터 오후 6시까지 여옵니다.", evidence_ids=(), place_ids=(3,))  # 장소 정보는 09:00~18:00
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="오전 10시에 여옵니다.", evidence_ids=(), place_ids=(3,))


def test_number_from_question_is_allowed():
    run(answer="1896년 일은 문단에 없사옵니다.", evidence_ids=(), question="1896년에 무슨 일이 있었어?")


@pytest.mark.parametrize(
    "raw, reason",
    [
        ("not json", "JSON이 아님"),
        ("[1, 2]", "객체가 아님"),
        (json.dumps({"answer": "  "}), "answer가 비어"),
        (json.dumps({"answer": "a", "evidence_ids": "11"}), "숫자 목록이 아님"),
        (json.dumps({"answer": "a", "evidence_ids": [True]}), "숫자 목록이 아님"),
        (json.dumps({"answer": "a", "evidence_ids": [99]}), "주지 않은 문단"),
        (json.dumps({"answer": "a", "place_ids": [8]}), "장소 정보를 주지 않은"),
        (json.dumps({"answer": "a", "place_ids": "3"}), "숫자 목록이 아님"),
        (json.dumps({"answer": "a", "action_id": 9}), "없는 기능"),
        (json.dumps({"answer": "a", "action_id": "1"}), "없는 기능"),
    ],
)
def test_shape_failures(raw, reason):
    with pytest.raises(ValidationFailed, match=reason):
        validate(raw, PARAS, INFO, ACTIONS, "q", max_chars=100, check_numbers=True)


def test_rule_failures():
    with pytest.raises(ValidationFailed, match="상한"):
        run(max_chars=5)
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="환구단은 1900년에 만들어졌사옵니다.")
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="배재학당은 1885년", evidence_ids=(11,))  # 인용하지 않은 문단의 숫자
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="10:00에 여옵니다.", evidence_ids=(), place_ids=(3,))  # 장소 정보에 없는 시각
    with pytest.raises(ValidationFailed, match="없는 숫자"):
        run(answer="09:00에 여옵니다.", evidence_ids=(), place_ids=(1,))  # 쓴다고 한 장소의 정보에 없는 숫자
    with pytest.raises(ValidationFailed, match="한글"):
        run(answer="It is 환구단.", forbid_hangul=True)
    run(answer="환구단은 1900년", check_numbers=False)  # 숫자 확인을 끄면 통과
