"""Azure OpenAI 호출(azure_openai.py) 테스트. 진짜 Azure에는 접속하지 않고 httpx.MockTransport로 정해 둔 응답을 돌려준다."""

import json
import math

import httpx
import pytest

from app.recommendations import config
from app.recommendations.azure_openai import AzureOpenAIClient, AzureOpenAIError, ContentFiltered

DIM = config.EMBEDDING_DIM


def make_client(handler):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return AzureOpenAIClient("https://example.openai.azure.com/", "secret-key", "chat-dep", "embed-dep", http=http)


def reply(status=200, body=None, text=None):
    return httpx.Response(status, json=body) if text is None else httpx.Response(status, text=text)


# --- 임베딩 ---
def test_embed_sends_request_and_normalizes():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers["api-key"]
        seen["body"] = json.loads(request.content)
        return reply(body={"data": [{"index": 0, "embedding": [3.0] + [4.0] + [0.0] * (DIM - 2)}]})

    vector = make_client(handler).embed("붉은 벽돌")
    assert seen["url"].startswith("https://example.openai.azure.com/openai/deployments/embed-dep/embeddings?")
    assert f"api-version={config.OPENAI_API_VERSION}" in seen["url"]
    assert seen["key"] == "secret-key"
    assert seen["body"] == {"input": ["붉은 벽돌"]}
    assert len(vector) == DIM and vector[:2] == pytest.approx([0.6, 0.8])
    assert math.sqrt(sum(x * x for x in vector)) == pytest.approx(1.0)


@pytest.mark.parametrize(
    "response",
    [
        reply(500, text="boom"),
        reply(429, text="slow down"),
        reply(401, text="bad key"),
        reply(text="not json"),
        reply(body={"data": []}),
        reply(body={"nothing": 1}),
        reply(body={"data": [{"embedding": [1.0] * 10}]}),  # 벡터 길이가 이상함
        reply(body={"data": [{"embedding": [0.0] * DIM}]}),  # 길이 0 벡터
    ],
)
def test_embed_failures_raise_one_error_type(response):
    with pytest.raises(AzureOpenAIError):
        make_client(lambda request: response).embed("글")


def test_connection_failure_raises():
    def handler(request):
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(AzureOpenAIError, match="연결 실패"):
        make_client(handler).embed("글")


# --- chat ---
def chat_body(content='{"explanation": "설명", "evidence_ids": [1, 2]}', finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def test_chat_json_sends_messages_and_returns_text():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return reply(body=chat_body())

    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert make_client(handler).chat_json(messages) == '{"explanation": "설명", "evidence_ids": [1, 2]}'
    assert "/openai/deployments/chat-dep/chat/completions?" in seen["url"]
    assert seen["body"]["messages"] == messages
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["temperature"] == config.OPENAI_TEMPERATURE
    assert seen["body"]["max_tokens"] == config.OPENAI_MAX_TOKENS


@pytest.mark.parametrize(
    "response",
    [
        reply(500, text="boom"),
        reply(400, text="content filter"),
        reply(body={"choices": []}),
        reply(body={"nothing": 1}),
        reply(body=chat_body(content=None)),  # 내용 필터에 걸리면 content가 null
        reply(body=chat_body(content="   ")),
        reply(body=chat_body(finish="length")),  # 길이 제한으로 잘림
    ],
)
def test_chat_failures_raise_one_error_type(response):
    with pytest.raises(AzureOpenAIError):
        make_client(lambda request: response).chat_json([{"role": "user", "content": "u"}])


@pytest.mark.parametrize(
    "response",
    [
        reply(400, body={"error": {"code": "content_filter", "message": "filtered"}}),  # 질문이 걸림
        reply(body=chat_body(content=None, finish="content_filter")),  # 답이 걸림
    ],
)
def test_content_filter_is_told_apart(response):
    with pytest.raises(ContentFiltered):
        make_client(lambda request: response).chat_json([{"role": "user", "content": "u"}])


def test_other_400_is_not_content_filter():
    with pytest.raises(AzureOpenAIError) as e:
        make_client(lambda request: reply(400, body={"error": {"code": "BadRequest"}})).chat_json([{"role": "user", "content": "u"}])
    assert not isinstance(e.value, ContentFiltered)
