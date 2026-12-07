"""연결 설명 RAG(explainer.py, prompt.py)와 API 19 테스트.

진짜 Azure OpenAI와 DB에는 접속하지 않는다.
- LLM·임베딩: FakeLlm이 정해 둔 글을 돌려주고, 받은 요청을 기록한다.
- 문단: InMemoryParagraphs (SQL은 test_paragraphs_postgres.py에서 진짜 PostgreSQL이 있을 때만 시험).
문단 벡터는 3차원으로 줄여 쓴다. x = 건물, y = 시대(연도), z = 종교.
장소 번호·이름은 진짜 장소 데이터(places.json)를 쓴다: 1 환구단, 7 배재학당 역사박물관.
"""

import json
import math

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.errors import AppError
from app.main import app
from app.places.repository import get_place_repository
from app.recommendations import config, prompt
from app.recommendations.azure_openai import AzureOpenAIError
from app.recommendations.explainer import REGION, Chip, RagExplainer, get_explainer, make_chip
from app.recommendations.paragraphs import InMemoryParagraphs, Paragraph, ParagraphRow

MODEL = config.EMBED_MODEL_VERSION
A, B = 1, 7
PLACES = "/api/v1/places"


def unit(v):
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v]


ROWS = [
    ParagraphRow(11, A, "script", 1, "환구단은 1897년에 만들어졌다.", MODEL, unit([0, 1, 0.1])),
    ParagraphRow(12, A, "script", 2, "하늘에 제사를 지내던 곳이다.", MODEL, unit([0, 0.1, 1])),
    ParagraphRow(21, B, "script", 1, "배재학당은 1885년에 세워졌다.", MODEL, unit([0.1, 1, 0])),
    ParagraphRow(22, B, "script", 2, "붉은 벽돌 건물이다.", MODEL, unit([1, 0, 0.1])),
]
CHIP_VECTORS = {"개화기": unit([0, 1, 0]), "붉은 벽돌": unit([1, 0, 0]), "제사": unit([0, 0, 1])}

GOOD = json.dumps({"explanation": "두 곳 모두 개화기에 세워졌어요.", "evidence_ids": [11, 21]}, ensure_ascii=False)


class FakeLlm:
    def __init__(self, answer=GOOD, embed_error=None, chat_error=None):
        self.answer = answer
        self.embed_error = embed_error
        self.chat_error = chat_error
        self.embedded: list[str] = []
        self.messages: list[list[dict]] = []

    def embed(self, text):
        self.embedded.append(text)
        if self.embed_error:
            raise self.embed_error
        return CHIP_VECTORS[text]

    def chat_json(self, messages):
        self.messages.append(messages)
        if self.chat_error:
            raise self.chat_error
        return self.answer


def make(llm=None, rows=ROWS, **kw):
    llm = llm or FakeLlm()
    kw.setdefault("top_k", 1)
    return RagExplainer(InMemoryParagraphs(rows), llm, **kw), llm


def explain(explainer, chip=None, lang="ko"):
    return explainer.explain(A, "환구단", B, "배재학당", lang=lang, chip=chip)


def sent_text(llm):
    """LLM에게 보낸 마지막 요청의 사용자 글"""
    return llm.messages[-1][1]["content"]


# --- 근거 문단 찾기 ---
def test_axis_chip_embeds_tag_and_takes_nearest_paragraphs_of_each_place():
    explainer, llm = make()
    result = explain(explainer, Chip("building", "붉은 벽돌"))
    assert llm.embedded == ["붉은 벽돌"]  # 칩 태그를 임베딩
    text = sent_text(llm)
    assert "[22] 붉은 벽돌 건물이다." in text  # B에서는 칩과 가장 가까운 문단
    assert "[21]" not in text
    assert "주제: 붉은 벽돌" in text
    assert result is None  # GOOD은 11·21을 인용하는데 이번에는 11·22를 줬으므로 21은 "주지 않은 번호" → 검증 실패


def test_axis_chip_success_returns_topic_and_references():
    explainer, llm = make()
    result = explain(explainer, Chip("era", "개화기"))
    assert llm.embedded == ["개화기"]
    assert "[11]" in sent_text(llm) and "[21]" in sent_text(llm)
    assert result.text == "두 곳 모두 개화기에 세워졌어요."
    assert result.topic == "개화기"
    assert [(r.title, r.source, r.paragraph_id) for r in result.references] == [
        ("환구단 해설 대본", "odii", 11),
        ("배재학당 해설 대본", "odii", 21),
    ]


@pytest.mark.parametrize("chip", [None, Chip(REGION, "종로"), Chip(REGION, None)])
def test_no_chip_or_region_chip_uses_closest_pair_without_embedding(chip):
    explainer, llm = make()
    result = explain(explainer, chip)
    assert llm.embedded == []  # 칩 임베딩을 부르지 않음
    text = sent_text(llm)
    assert "[11]" in text and "[21]" in text  # 연도끼리 가장 가까운 짝
    assert "[12]" not in text and "[22]" not in text
    assert result.topic == (chip.tag if chip else None)


def test_closest_pairs_do_not_repeat_paragraphs_and_respect_k():
    explainer, llm = make(top_k=3)
    explain(explainer, None)
    text = sent_text(llm)
    for pid in ("[11]", "[12]", "[21]", "[22]"):  # 짝은 최대 3개지만 장소마다 문단은 겹치지 않게 모음
        assert text.count(pid) == 1


# --- 만들지 못하는 경우 → None (service가 대본 첫 문장으로 대체) ---
def test_place_without_paragraphs_skips_llm():
    explainer, llm = make(rows=[r for r in ROWS if r.place_id == A])
    assert explain(explainer, None) is None
    assert explain(explainer, Chip("era", "개화기")) is None
    assert llm.messages == []  # 근거가 없으면 LLM을 부르지 않음


def test_other_model_version_or_source_is_not_used():
    explainer, llm = make(model_version="other-model")
    assert explain(explainer, None) is None
    explainer, llm = make(source="intro")
    assert explain(explainer, None) is None


@pytest.mark.parametrize(
    "answer",
    [
        "그냥 글",
        json.dumps({"explanation": "", "evidence_ids": [11, 21]}),
        json.dumps({"explanation": "설명", "evidence_ids": []}),
        json.dumps({"explanation": "설명", "evidence_ids": [11, 999]}),  # 주지 않은 번호
        json.dumps({"explanation": "설명", "evidence_ids": [11]}),  # 한쪽만 인용
        json.dumps({"explanation": "가" * 201, "evidence_ids": [11, 21]}, ensure_ascii=False),  # 너무 김
        json.dumps({"explanation": "환구단은 1900년에 만들어졌어요.", "evidence_ids": [11, 21]}, ensure_ascii=False),  # 지어낸 연도
    ],
)
def test_validation_failure_returns_none(answer):
    explainer, _ = make(FakeLlm(answer))
    assert explain(explainer, None) is None


def test_number_check_switch():
    answer = json.dumps({"explanation": "환구단은 1900년에 만들어졌어요.", "evidence_ids": [11, 21]}, ensure_ascii=False)
    assert explain(make(FakeLlm(answer), check_numbers=True)[0], None) is None
    assert explain(make(FakeLlm(answer), check_numbers=False)[0], None).text.startswith("환구단은 1900년")


@pytest.mark.parametrize(
    "llm",
    [
        FakeLlm(chat_error=AzureOpenAIError("응답 500")),
        FakeLlm(embed_error=AzureOpenAIError("연결 실패")),
    ],
)
def test_azure_failure_returns_none(llm):
    assert explain(make(llm)[0], Chip("era", "개화기")) is None


def test_database_failure_returns_none():
    class BrokenParagraphs:
        def nearest(self, *a, **k):
            raise OperationalError("select", {}, Exception("연결 끊김"))

        closest_pairs = nearest

    explainer = RagExplainer(BrokenParagraphs(), FakeLlm())
    assert explain(explainer, None) is None
    assert explain(explainer, Chip("era", "개화기")) is None


def test_english_uses_english_limit_and_references():
    answer = json.dumps({"explanation": "Both were built in the same era.", "evidence_ids": [11, 21]})
    explainer, llm = make(FakeLlm(answer), max_chars={"ko": 200, "en": 400})
    result = explainer.explain(A, "Hwangudan", B, "Paichai", lang="en", chip=None)
    assert result.text == "Both were built in the same era."
    assert [r.title for r in result.references] == ["Hwangudan narration", "Paichai narration"]
    system = llm.messages[-1][0]["content"]
    assert "English" in system and "400자" in system
    assert "[11] 환구단은 1897년에 만들어졌다." in sent_text(llm)  # 근거 문단은 한국어 그대로


def test_english_accepts_up_to_check_limit():
    """영어는 프롬프트로 400자를 요청하고, 검증은 600자까지 받는다 (운영에서 436~532자로 전부 대체되던 문제, 12/7)"""
    text = "Both were built in the same era. " * 15  # 495자
    answer = json.dumps({"explanation": text.strip(), "evidence_ids": [11, 21]})
    explainer, llm = make(FakeLlm(answer), max_chars={"ko": 200, "en": 400}, check_max_chars={"ko": 200, "en": 600})
    result = explainer.explain(A, "Hwangudan", B, "Paichai", lang="en", chip=None)
    assert result is not None and result.text == text.strip()
    assert "400자" in llm.messages[-1][0]["content"]  # 요청 길이는 그대로


def test_english_over_check_limit_falls_back():
    answer = json.dumps({"explanation": "x" * 601, "evidence_ids": [11, 21]})
    explainer, _ = make(FakeLlm(answer), max_chars={"ko": 200, "en": 400}, check_max_chars={"ko": 200, "en": 600})
    assert explainer.explain(A, "Hwangudan", B, "Paichai", lang="en", chip=None) is None


def test_default_check_limits():
    assert config.RAG_CHECK_MAX_CHARS == {"ko": 200, "en": 600}  # 한국어는 요청 길이 그대로, 영어는 1.5배


# --- 영어 화면: 주제(topic)와 한글 혼입 ---
EN_ANSWER = json.dumps(
    {"explanation": "Both were built in the same era.", "topic": "Enlightenment era", "evidence_ids": [11, 21]}
)


def explain_en(explainer, chip=None):
    return explainer.explain(A, "Hwangudan", B, "Paichai", lang="en", chip=chip)


def test_english_topic_comes_from_llm_not_the_korean_chip_tag():
    explainer, llm = make(FakeLlm(EN_ANSWER))
    result = explain_en(explainer, Chip("era", "개화기"))
    assert result.topic == "Enlightenment era"  # 한국어 칩 태그 "개화기"가 아님
    assert "개화기" in sent_text(llm)  # 칩은 LLM에게 주제로 전달됨 (옮겨 쓰라고 요청)


def test_english_topic_missing_or_korean_becomes_none():
    for topic in (None, "개화기"):
        extra = {} if topic is None else {"topic": topic}
        answer = json.dumps({"explanation": "Both were built then.", "evidence_ids": [11, 21], **extra})
        result = explain_en(make(FakeLlm(answer))[0], Chip("era", "개화기"))
        assert result.text == "Both were built then." and result.topic is None  # service가 영어 대체 문구를 정함


def test_no_chip_means_no_topic_so_service_uses_default_text():
    explainer, _ = make(FakeLlm(EN_ANSWER))
    assert explain_en(explainer, None).topic is None  # LLM이 topic을 줘도 칩이 없으면 쓰지 않음
    assert explain_en(explainer, Chip(REGION, None)).topic == "Enlightenment era"  # 지역 칩도 칩이므로 LLM 주제를 씀


def test_korean_topic_is_still_the_chip_tag():
    answer = json.dumps({"explanation": "두 곳 모두 개화기에 세워졌어요.", "topic": "LLM 주제", "evidence_ids": [11, 21]}, ensure_ascii=False)
    explainer, _ = make(FakeLlm(answer))
    assert explain(explainer, Chip("era", "개화기")).topic == "개화기"  # 한국어는 지금과 같음
    assert explain(explainer, None).topic is None  # 칩이 없으면 service가 정함


def test_english_explanation_with_korean_text_fails():
    answer = json.dumps({"explanation": "Both stand near 환구단.", "topic": "Era", "evidence_ids": [11, 21]})
    assert explain_en(make(FakeLlm(answer))[0]) is None  # 한글이 섞이면 실패 → 영어 대본 첫 문장으로 대체
    # 한국어 화면에서는 한글이 당연히 괜찮음
    assert explain(make()[0], None) is not None


def test_english_prompt_asks_to_translate_and_for_topic():
    explainer, llm = make(FakeLlm(EN_ANSWER))
    explain_en(explainer, Chip("era", "개화기"))
    system = llm.messages[-1][0]["content"]
    assert "한글을 그대로 섞지 않는다" in system and "장소 이름은 아래에 적힌 이름 그대로" in system
    assert '"topic"' in system and "English" in system
    assert "Hwangudan" in sent_text(llm) and "Paichai" in sent_text(llm)  # 장소 이름은 영어로 전달
    explain(make()[0], None)  # 한국어는 옮겨 쓰라는 문장이 없어야 함
    ko_llm = FakeLlm()
    explain(make(ko_llm)[0], None)
    assert "한글을 그대로 섞지 않는다" not in ko_llm.messages[-1][0]["content"] and '"topic"' in ko_llm.messages[-1][0]["content"]


def test_prompt_topic_length_is_a_setting():
    system, _ = prompt.build_messages("A", "B", [], [], lang="en", max_chars=300, topic_max_chars=12)
    assert "12자 이내" in system["content"]


# --- 칩 ---
def test_make_chip():
    assert make_chip(None, None) is None
    assert make_chip("era", " 개화기 ") == Chip("era", "개화기")
    assert make_chip("region", None) == Chip(REGION, None)
    assert make_chip("region", "종로") == Chip(REGION, "종로")
    for axis, tag in [("era", None), ("era", "  "), (None, "개화기"), ("category", "x"), ("", "x")]:
        with pytest.raises(AppError) as e:
            make_chip(axis, tag)
        assert e.value.code == "INVALID_CHIP"


# --- 프롬프트 ---
def test_prompt_has_rules_names_chip_and_ordered_paragraphs():
    a = [Paragraph(12, A, "script", 2, "둘째 문단", 0.9), Paragraph(11, A, "script", 1, "첫째 문단", 0.5)]
    b = [Paragraph(21, B, "script", 1, "B 문단", 0.7)]
    system, user = prompt.build_messages("환구단", "배재학당", a, b, lang="ko", max_chars=150, chip_tag="개화기")
    assert (system["role"], user["role"]) == ("system", "user")
    assert "한국어" in system["content"] and "150자" in system["content"]
    assert "evidence_ids" in system["content"] and "JSON" in system["content"]
    assert "지금 장소(A): 환구단" in user["content"] and "다음 장소(B): 배재학당" in user["content"]
    assert "사용자가 고른 주제: 개화기" in user["content"]
    assert user["content"].index("[11] 첫째 문단") < user["content"].index("[12] 둘째 문단")  # 읽는 순서(seq)로 줌
    _, no_chip = prompt.build_messages("환구단", "배재학당", a, b, lang="en", max_chars=300)
    assert "주제" not in no_chip["content"]


# --- API 19 ---
@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.pop(get_explainer, None)


def use_explainer(explainer):
    app.dependency_overrides[get_explainer] = lambda: explainer


def test_api_relation_uses_rag_explanation(client):
    explainer, llm = make()
    use_explainer(explainer)
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "era", "chip_tag": "개화기"}).json()
    assert body["explanation"] == "두 곳 모두 개화기에 세워졌어요."
    assert body["is_fallback"] is False
    assert body["topic"] == "개화기"
    assert [r["paragraph_id"] for r in body["references"]] == [11, 21]
    assert llm.embedded == ["개화기"]


def test_api_relation_without_chip_uses_shared_category_as_topic(client):
    use_explainer(make()[0])
    body = client.get(f"{PLACES}/{A}/relations/6").json()  # 환구단 → 구 러시아공사관 터: 문단이 없는 장소
    assert body["is_fallback"] is True
    body = client.get(f"{PLACES}/{A}/relations/{B}").json()
    assert body["is_fallback"] is False
    repo = get_place_repository()  # 임시 데이터의 카테고리 이름을 글자로 박지 않고 데이터에서 읽는다
    shared = [repo.get_category(c).name["ko"] for c in repo.get_place(A).category_ids if c in repo.get_place(B).category_ids]
    assert shared and body["topic"] == shared[0]  # 칩이 없으면 같이 가진 카테고리 이름


def test_api_relation_falls_back_to_first_script_sentence_when_rag_fails(client):
    use_explainer(make(FakeLlm("그냥 글"))[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "era", "chip_tag": "개화기"}).json()
    assert body["is_fallback"] is True  # 같이 가진 카테고리가 있어도 RAG가 실패하면 대본 첫 문장
    assert not body["explanation"].startswith("[")
    assert body["references"][0]["source"] == "odii"
    assert body["topic"] == "가까운 장소"


def test_api_relation_english(client):
    answer = json.dumps({"explanation": "Both were built then.", "evidence_ids": [11, 21]})
    use_explainer(make(FakeLlm(answer), max_chars={"ko": 200, "en": 400})[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", headers={"Accept-Language": "en"}).json()
    assert body["explanation"] == "Both were built then."
    assert body["references"][0]["title"].endswith("narration")


def test_api_relation_english_topic_is_english(client):
    use_explainer(make(FakeLlm(EN_ANSWER))[0])
    headers = {"Accept-Language": "en"}
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "era", "chip_tag": "개화기"}, headers=headers).json()
    assert body["topic"] == "Enlightenment era"
    assert "개화기" not in json.dumps(body, ensure_ascii=False)  # 영어 응답 어디에도 한국어 칩 태그가 없음
    assert not any(ch for ch in body["topic"] + body["explanation"] if "가" <= ch <= "힣")


def test_api_relation_english_without_chip_uses_default_text_not_llm_topic(client):
    use_explainer(make(FakeLlm(EN_ANSWER))[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", headers={"Accept-Language": "en"}).json()
    repo = get_place_repository()
    shared = [repo.get_category(c).name["en"] for c in repo.get_place(A).category_ids if c in repo.get_place(B).category_ids]
    assert body["topic"] == (shared[0] if shared else "Connected story")  # LLM의 "Enlightenment era"가 아님


def test_api_relation_english_without_llm_topic_uses_english_category_or_generic(client):
    answer = json.dumps({"explanation": "Both were built then.", "evidence_ids": [11, 21]})  # topic 없음
    use_explainer(make(FakeLlm(answer))[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "era", "chip_tag": "개화기"}, headers={"Accept-Language": "en"}).json()
    repo = get_place_repository()
    shared = [repo.get_category(c).name["en"] for c in repo.get_place(A).category_ids if c in repo.get_place(B).category_ids]
    assert body["topic"] == (shared[0] if shared else "Connected story")  # 영어 이름. 한국어 칩 태그가 새지 않음
    assert not any("가" <= ch <= "힣" for ch in body["topic"])


def test_api_relation_english_fallback_is_english(client):
    use_explainer(make(FakeLlm("not json"))[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "era", "chip_tag": "개화기"}, headers={"Accept-Language": "en"}).json()
    assert body["is_fallback"] is True and body["topic"] == "Nearby place"
    assert not any("가" <= ch <= "힣" for ch in body["explanation"] + body["topic"] + body["references"][0]["title"])


def test_api_relation_without_explainer_keeps_template(client):
    # conftest가 끼운 None: 예전 템플릿 문장 (기존 동작 그대로)
    body = client.get(f"{PLACES}/{A}/relations/6").json()
    assert body["is_fallback"] is False and "대한제국" in body["explanation"]


@pytest.mark.parametrize(
    "params",
    [{"chip_axis": "era"}, {"chip_tag": "개화기"}, {"chip_axis": "category", "chip_tag": "x"}, {"chip_axis": "building", "chip_tag": "  "}],
)
def test_api_relation_invalid_chip(client, params):
    r = client.get(f"{PLACES}/{A}/relations/{B}", params=params)
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "INVALID_CHIP")


def test_api_relation_region_chip_needs_no_tag(client):
    use_explainer(make()[0])
    body = client.get(f"{PLACES}/{A}/relations/{B}", params={"chip_axis": "region"}).json()
    assert body["is_fallback"] is False


# ---------------------------------------------------------------- 만든 설명을 기억해 두기 (같은 두 장소를 다시 보면 LLM을 안 부름)


def test_cached_explainer_reuses_explanations():
    from app.recommendations.explainer import CachedExplainer, Explanation, ExplanationCache

    calls = []

    class Inner:
        def explain(self, a_id, a_name, b_id, b_name, *, lang, chip):
            calls.append((a_id, b_id, lang, chip))
            return None if b_id == 99 else Explanation(text=f"{a_name}→{b_name}", topic=None, references=[])

    now = [0.0]
    cache = ExplanationCache(ttl_seconds=60, max_items=2, clock=lambda: now[0])
    explainer = CachedExplainer(Inner(), cache)
    era = Chip("era", "조선")

    first = explainer.explain(2, "광화문", 12, "경회루", lang="ko", chip=None)
    assert explainer.explain(2, "광화문", 12, "경회루", lang="ko", chip=None) is first
    assert len(calls) == 1  # 두 번째는 기억한 것
    explainer.explain(2, "광화문", 12, "경회루", lang="en", chip=None)  # 언어가 다르면 따로
    explainer.explain(2, "광화문", 12, "경회루", lang="ko", chip=era)  # 칩이 다르면 따로
    assert len(calls) == 3

    assert explainer.explain(2, "광화문", 99, "없음", lang="ko", chip=None) is None
    explainer.explain(2, "광화문", 99, "없음", lang="ko", chip=None)
    assert len(calls) == 5  # 실패(None)는 기억하지 않고 다시 만들어 본다

    explainer.explain(2, "광화문", 12, "경회루", lang="ko", chip=era)  # 가장 최근 것은 남아 있다 (최대 2개)
    assert len(calls) == 5
    now[0] = 61  # 기억 시간이 지나면 다시 만든다
    explainer.explain(2, "광화문", 12, "경회루", lang="ko", chip=era)
    assert len(calls) == 6


def test_get_explainer_wraps_rag_with_shared_cache(monkeypatch):
    from app.recommendations import explainer as module

    monkeypatch.setattr(module, "use_rag", lambda: True)
    monkeypatch.setattr(module, "get_engine", lambda: None)
    monkeypatch.setattr(module, "_azure_client", lambda: object())
    first, second = module.get_explainer(), module.get_explainer()
    assert isinstance(first, module.CachedExplainer) and isinstance(first.inner, RagExplainer)
    assert first.cache is second.cache  # 요청마다 설명기를 새로 만들어도 기억은 함께 쓴다
