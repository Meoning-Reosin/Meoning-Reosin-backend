"""Azure OpenAI 호출: 글 → 임베딩 벡터, 대화 → JSON 글 (연결 설명 RAG용).

AI 레포 description/load_paragraphs.py, recommend/embed_tags.py가 쓰는 것과 같은 REST 주소·버전이다.
임베딩은 문단을 만들 때 쓴 모델(배포)과 같아야 문단 벡터와 비교할 수 있다.

POST {endpoint}/openai/deployments/{배포 이름}/embeddings?api-version=...
  본문 {"input": ["글"]} → {"data": [{"index": 0, "embedding": [1536개]}]}
POST {endpoint}/openai/deployments/{배포 이름}/chat/completions?api-version=...
  본문 {"messages": [...], "response_format": {"type": "json_object"}} → {"choices": [{"message": {"content": "..."}}]}

Azure 콘텐츠 필터에 걸린 경우(질문이 걸리면 400 + error.code "content_filter", 답이 걸리면 finish_reason
"content_filter")는 ContentFiltered로 따로 올린다. 챗봇은 이때 다른 실패와 달리 정해 둔 거절 답을 준다.
그 밖의 실패는 모두 AzureOpenAIError 하나로 올린다. 사용자가 기다리는 요청이라 다시 시도하지 않고 바로 실패시킨다
(explainer가 잡아서 대본 첫 문장으로 대체).
"""

import math

import httpx

from app.recommendations import config


class AzureOpenAIError(Exception):
    """Azure OpenAI 호출 실패: 연결 실패, 시간 초과, 401·429·5xx, 이상한 응답. → 설명을 만들지 못함"""


class ContentFiltered(AzureOpenAIError):
    """Azure 콘텐츠 필터(혐오·폭력·성적·자해, 프롬프트 공격)에 질문이나 답이 걸림"""


def _is_content_filter(response: httpx.Response) -> bool:
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return False
    return isinstance(error, dict) and error.get("code") == "content_filter"


def normalize(vector: list[float]) -> list[float]:
    length = math.sqrt(sum(x * x for x in vector))
    if length == 0:
        raise AzureOpenAIError("길이가 0인 벡터")
    return [x / length for x in vector]


class AzureOpenAIClient:
    def __init__(
        self,
        endpoint: str,
        key: str,
        chat_deployment: str,
        embed_deployment: str,
        http: httpx.Client | None = None,
    ) -> None:
        self.base = endpoint.rstrip("/") + "/openai/deployments"
        self.chat_deployment = chat_deployment
        self.embed_deployment = embed_deployment
        self.headers = {"api-key": key, "Content-Type": "application/json"}
        # 연결을 다시 쓰도록 하나를 만들어 둔다 (요청마다 TLS 연결을 새로 맺지 않게)
        self.http = http or httpx.Client(timeout=config.OPENAI_TIMEOUT_S)

    def _post(self, deployment: str, path: str, body: dict) -> dict:
        url = f"{self.base}/{deployment}/{path}"
        try:
            response = self.http.post(url, params={"api-version": config.OPENAI_API_VERSION}, headers=self.headers, json=body)
        except httpx.HTTPError as e:  # 연결 끊김, 시간 초과
            raise AzureOpenAIError(f"연결 실패: {type(e).__name__}") from e
        if response.status_code == 400 and _is_content_filter(response):
            raise ContentFiltered("질문이 콘텐츠 필터에 걸림")
        if response.status_code != 200:  # 400(요청 거부), 401(키 틀림), 404(배포 이름 틀림), 429, 5xx
            raise AzureOpenAIError(f"응답 {response.status_code}: {response.text[:150]}")
        try:
            return response.json()
        except ValueError as e:
            raise AzureOpenAIError("응답이 JSON이 아님") from e

    def embed(self, text: str) -> list[float]:
        """글 하나 → 길이 1로 정규화한 벡터 (1536개)"""
        data = self._post(self.embed_deployment, "embeddings", {"input": [text]})
        try:
            vector = data["data"][0]["embedding"]
        except (KeyError, IndexError, TypeError) as e:
            raise AzureOpenAIError("응답에 embedding이 없음") from e
        if len(vector) != config.EMBEDDING_DIM:
            raise AzureOpenAIError(f"벡터 길이가 {len(vector)}개 ({config.EMBEDDING_DIM}개여야 함, 배포 모델 확인)")
        return normalize(vector)

    def chat_json(self, messages: list[dict]) -> str:
        """대화 → 모델이 쓴 글 (JSON 문자열이어야 함. 맞는지는 validator가 확인)"""
        body = {
            "messages": messages,
            "temperature": config.OPENAI_TEMPERATURE,
            "max_tokens": config.OPENAI_MAX_TOKENS,
            "response_format": {"type": "json_object"},
        }
        data = self._post(self.chat_deployment, "chat/completions", body)
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise AzureOpenAIError("응답에 choices가 없음") from e
        if choice.get("finish_reason") == "content_filter":
            raise ContentFiltered("답이 콘텐츠 필터에 걸림")
        if choice.get("finish_reason") == "length":  # 글자 수 제한에 걸려 JSON이 잘렸을 수 있음
            raise AzureOpenAIError("응답이 길이 제한으로 잘림")
        if not isinstance(content, str) or not content.strip():  # 내용 필터에 걸리면 content가 null
            raise AzureOpenAIError("응답 내용이 비어 있음")
        return content
