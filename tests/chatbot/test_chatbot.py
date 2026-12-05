"""해치 챗봇 테스트 (명세서 39, 59번). 진짜 질문 파일(app/chatbot/data/questions.json)과 장소 데이터를 쓴다."""

import pytest
from fastapi.testclient import TestClient

from app.chatbot.service import load_questions
from app.main import app
from app.moderation.client import ModerationResult, get_moderator

CHAT = "/api/v1/chat"
BLOCKED_TEXT = "막아야 할 말"  # 가짜 검사기가 막는 글 (테스트에 실제 욕설을 넣지 않는다)


class FakeModerator:
    """BLOCKED_TEXT만 막고, 받은 글과 칸 이름을 기록한다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def check(self, text: str, field: str | None = None) -> ModerationResult:
        self.calls.append((text, field))
        return ModerationResult(blocked=text == BLOCKED_TEXT)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def moderator():
    fake = FakeModerator()
    app.dependency_overrides[get_moderator] = lambda: fake  # conftest가 테스트마다 다시 금칙어 검사기로 돌려놓는다
    return fake


def ask(client, lang="ko", **body):
    return client.post(CHAT, json=body, headers={"Accept-Language": lang})


def test_question_file_is_consistent():
    data = load_questions()
    ids = [q["id"] for q in data["questions"]]
    assert len(ids) == len(set(ids))
    for q in data["questions"]:
        for field in ("text", "answer"):
            assert q[field]["ko"] and q[field]["en"], (q["id"], field)
        assert q["keywords"] and q["action"]["path"].startswith("/")
        assert q.get("dynamic") in (None, "nearby", "next")


def test_questions_list(client):
    body = client.get(f"{CHAT}/questions").json()
    assert body["greeting"].startswith("소인 도승지 해치")
    assert body["items"][0] == {"question_id": 1, "text": "사진으로 장소를 찾으려면?"}
    en = client.get(f"{CHAT}/questions", headers={"Accept-Language": "en"}).json()
    assert en["items"][0]["text"] == "How do I identify a place?"


def test_question_button(client):
    body = ask(client, message="아무 글자", question_id=6).json()
    assert body["matched_question_id"] == 6
    assert body["action"] == {"label": "내 일정 열기", "path": "/itineraries"}
    assert body["is_fallback"] is False


def test_keyword_match(client):
    body = ask(client, message="사진 찍으면 어디인지 알려줘").json()
    assert (body["matched_question_id"], body["action"]["path"]) == (1, "/capture")
    assert ask(client, message="서울 축제 언제 해?").json()["matched_question_id"] == 5
    assert ask(client, message="친구랑 같이 걷고 싶어").json()["matched_question_id"] == 6


def test_nearby_from_location(client):
    body = ask(client, message="근처 관광지", lat=37.5655, lng=126.9733).json()  # 배재학당 바로 앞
    assert body["matched_question_id"] == 2
    cards = body["related_places"]
    assert len(cards) == 3
    assert cards[0]["place_id"] == 7 and cards[0]["distance_m"] < 50
    assert [c["distance_m"] for c in cards] == sorted(c["distance_m"] for c in cards)


def test_nearby_from_named_place(client):
    cards = ask(client, message="환구단 근처에 뭐 있어?").json()["related_places"]
    assert [c["place_id"] for c in cards] == [10, 7, 6]  # 환구단 자신은 빼고 가까운 순
    assert all(c["walk_minutes"] for c in cards)


def test_nearby_without_any_location(client):
    body = ask(client, message="주변 관광지 알려줘").json()
    assert body["matched_question_id"] == 2 and body["related_places"] == []


def test_next_from_place_screen(client):
    body = ask(client, message="다음엔 어디로 가요?", place_id=1).json()
    assert body["matched_question_id"] == 8
    assert body["related_places"][0]["place_id"] == 6  # 환구단과 카테고리가 가장 많이 겹치는 곳
    assert body["action"]["path"] == "/places/1/related"


def test_place_introduction(client):
    body = ask(client, message="딜쿠샤 알려줘").json()
    assert body["matched_question_id"] is None and body["is_fallback"] is False
    assert body["answer"].startswith("딜쿠샤에 대해 아뢰옵니다.")
    assert body["related_places"][0]["place_id"] == 8
    assert body["references"][0]["title"] == "딜쿠샤 소개"
    assert body["action"]["path"] == "/places/8"
    # 긴 이름이 먼저: '구 러시아공사관 터'
    assert ask(client, message="구 러시아공사관 터가 궁금해").json()["related_places"][0]["place_id"] == 6
    en = ask(client, "en", message="Tell me about Dilkusha").json()
    assert en["answer"].startswith("Dilkusha:")


def test_fallback(client):
    body = ask(client, message="점심 맛집 추천해줘").json()
    assert body["is_fallback"] is True
    assert body["action"] is None and body["related_places"] == []
    assert ask(client, "en", message="lunch?").json()["answer"].startswith("I couldn't find that.")


# ---------------------------------------------------------------- 비속어 검사


def test_blocked_message_gets_refusal(client, moderator):
    body = ask(client, message=BLOCKED_TEXT).json()
    assert body["is_blocked"] is True and body["is_fallback"] is False
    assert body["answer"] == load_questions()["blocked"]["ko"]
    assert body["related_places"] == [] and body["action"] is None and body["matched_question_id"] is None
    assert moderator.calls == [(BLOCKED_TEXT, "chat")]
    en = ask(client, "en", message=BLOCKED_TEXT).json()
    assert en["is_blocked"] is True and en["answer"] == load_questions()["blocked"]["en"]


def test_clean_message_is_checked_then_answered(client, moderator):
    body = ask(client, message="사진 찍으면 어디인지 알려줘").json()
    assert body["is_blocked"] is False and body["matched_question_id"] == 1
    assert moderator.calls == [("사진 찍으면 어디인지 알려줘", "chat")]


def test_question_button_is_not_checked(client, moderator):
    body = ask(client, message=BLOCKED_TEXT, question_id=6).json()
    assert body["is_blocked"] is False and body["matched_question_id"] == 6
    assert moderator.calls == []


def test_validation(client):
    assert ask(client, message="   ").status_code == 422
    assert ask(client, message="가" * 501).status_code == 422
    assert ask(client, message="x", place_id=999).json()["detail"]["code"] == "PLACE_NOT_FOUND"
    assert ask(client, message="x", lat=37.5).json()["detail"]["code"] == "INVALID_LOCATION"
