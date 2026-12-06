"""비속어 검사 테스트.

- 검사기: 금칙어 목록(글자 정리 포함), 모델 서버 응답 해석, 모델 서버 장애 때 금칙어 목록으로 계속하기
- API: 닉네임(소셜·이메일 가입, 내 정보), 일정 이름, 메모, 일정 대화에서 걸리면 400 INAPPROPRIATE_TEXT
모델 서버는 진짜로 부르지 않고 httpx.MockTransport로 흉내 낸다.
"""

import json

import httpx
import pytest

from app.core.config import Settings
from app.moderation import client as moderation
from app.moderation.client import RemoteModerator, WordListModerator, check_text, get_moderator
from tests.auth.test_auth import CALLBACK, SIGNUP_BODY, start_login
from tests.auth.test_auth import env as auth_env  # noqa: F401  픽스처
from tests.itineraries.test_itineraries import URL, client_for, new_itinerary
from tests.itineraries.test_itineraries import env as itinerary_env  # noqa: F401  픽스처

BAD = "씨 1발"


# ---------------------------------------------------------------- 금칙어 목록


@pytest.mark.parametrize("text", ["씨발", "씨 1 발", "개.새.끼", "F.U.C.K you", "ㅅㅂ", "닉네임병신"])
def test_wordlist_blocks_variants(text):
    assert WordListModerator().check(text).blocked


@pytest.mark.parametrize("text", ["정동 산책", "시발점에서 출발", "Seoul walk", "덕수궁 돌담길 🌸", ""])
def test_wordlist_allows_normal_text(text):
    assert not WordListModerator().check(text).blocked


# ---------------------------------------------------------------- 모델 서버


def remote(handler) -> tuple[RemoteModerator, list]:
    calls = []

    def record(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return RemoteModerator("http://model/moderate", http=httpx.Client(transport=httpx.MockTransport(record))), calls


def test_remote_uses_model_answer():
    checker, calls = remote(
        lambda r: httpx.Response(200, json={"blocked": True, "labels": ["악플/욕설"], "score": 0.93, "model_version": "unsmile-1"})
    )

    result = checker.check("돌려 까는 말")

    assert result.blocked and result.labels == ["악플/욕설"] and result.score == 0.93 and result.model_version == "unsmile-1"
    assert json.loads(calls[0].read()) == {"text": "돌려 까는 말"}


def test_remote_sends_field_when_given():
    """어느 칸인지 함께 보낸다. 모델 서버는 닉네임만 모델로 판정한다."""
    checker, calls = remote(lambda r: httpx.Response(200, json={"blocked": False}))

    checker.check("정동 산책", "nickname")
    check_text(checker, "덕수궁 메모", "memo")

    assert [json.loads(c.read()) for c in calls] == [
        {"text": "정동 산책", "field": "nickname"},
        {"text": "덕수궁 메모", "field": "memo"},
    ]


def test_remote_clean_text_passes():
    checker, _ = remote(lambda r: httpx.Response(200, json={"blocked": False, "labels": [], "score": 0.01}))
    assert not checker.check("정동 산책").blocked


def test_remote_skips_model_when_wordlist_hits():
    checker, calls = remote(lambda r: httpx.Response(200, json={"blocked": False}))

    assert checker.check(BAD).blocked
    assert calls == []


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500),
        lambda r: httpx.Response(200, text="not json"),
        lambda r: httpx.Response(200, json={"result": "ok"}),
        lambda r: (_ for _ in ()).throw(httpx.ConnectTimeout("timeout")),
    ],
)
def test_remote_failure_falls_back_to_wordlist(handler, caplog):
    checker, _ = remote(handler)

    assert not checker.check("정동 산책").blocked  # 모델이 죽어도 입력은 막히지 않는다
    assert "금칙어 목록만으로" in caplog.text


def test_get_moderator_picks_by_setting(monkeypatch):
    monkeypatch.setattr(moderation, "get_settings", lambda: Settings(_env_file=None))
    assert isinstance(get_moderator(), WordListModerator)
    monkeypatch.setattr(moderation, "get_settings", lambda: Settings(_env_file=None, moderation_url="http://model/m"))
    assert isinstance(get_moderator(), RemoteModerator)


# ---------------------------------------------------------------- API


def assert_inappropriate(response, field):
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "INAPPROPRIATE_TEXT"
    assert response.json()["detail"]["field"] == field


def test_social_signup_rejects_chosen_nickname(auth_env):  # noqa: F811
    state = start_login(auth_env.client)
    auth_env.client.get(CALLBACK, params={"code": "abc", "state": state})

    response = auth_env.client.post("/api/v1/auth/oauth/signup", json={**SIGNUP_BODY, "nickname": "씨발놈아"})

    assert_inappropriate(response, "nickname")
    assert auth_env.store.get_by_email("tester@example.com") is None


def test_social_signup_replaces_bad_default_name(auth_env):  # noqa: F811
    auth_env.google.profile = auth_env.google.profile.__class__(
        sub="s-bad", email="bad@example.com", name="병신같은이름", picture=None
    )
    state = start_login(auth_env.client)
    auth_env.client.get(CALLBACK, params={"code": "abc", "state": state})

    response = auth_env.client.post("/api/v1/auth/oauth/signup", json=SIGNUP_BODY)

    assert response.status_code == 201
    nickname = response.json()["nickname"]
    assert nickname.startswith("산책자") and len(nickname) == 7


def test_update_me_rejects_bad_nickname(auth_env):  # noqa: F811
    state = start_login(auth_env.client)
    auth_env.client.get(CALLBACK, params={"code": "abc", "state": state})
    auth_env.client.post("/api/v1/auth/oauth/signup", json=SIGNUP_BODY)

    assert_inappropriate(auth_env.client.patch("/api/v1/users/me", json={"nickname": "개새끼"}), "nickname")
    assert auth_env.client.get("/api/v1/users/me").json()["nickname"] == "테스터"


def test_itinerary_title_and_memo(itinerary_env):  # noqa: F811
    client = client_for(itinerary_env)
    assert_inappropriate(client.post(URL, json={"title": BAD}), "title")

    itinerary_id = new_itinerary(client, place_ids=[1])
    assert_inappropriate(client.patch(f"{URL}/{itinerary_id}", json={"title": "존나 좋은 코스"}), "title")
    assert_inappropriate(
        client.post(f"{URL}/items", json={"itinerary_id": itinerary_id, "place_id": 2, "memo": "fuck"}), "memo"
    )
    item_id = client.get(f"{URL}/{itinerary_id}").json()["items"][0]["item_id"]
    assert_inappropriate(client.patch(f"{URL}/{itinerary_id}/items/{item_id}", json={"memo": "ㅅㅂ"}), "memo")

    detail = client.get(f"{URL}/{itinerary_id}").json()
    assert detail["title"] == "정동 산책" and len(detail["items"]) == 1 and detail["items"][0]["memo"] is None


@pytest.mark.usefixtures("extensions")  # 확장안(일정 채팅)
def test_message_content(itinerary_env):  # noqa: F811
    client = client_for(itinerary_env)
    itinerary_id = new_itinerary(client)

    assert_inappropriate(client.post(f"{URL}/{itinerary_id}/messages", json={"content": "지랄하네"}), "content")
    assert client.post(f"{URL}/{itinerary_id}/messages", json={"content": "몇 시에 만나요?"}).status_code == 201
    assert [m["content"] for m in client.get(f"{URL}/{itinerary_id}/messages").json()["items"]] == ["몇 시에 만나요?"]
