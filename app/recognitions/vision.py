"""Azure AI Vision 멀티모달 임베딩: 사진 → 벡터 1024개 (길이 1로 정규화).

AI 레포 recognition/build_index.py가 참조 사진을 벡터로 만들 때와 같은 주소·버전을 쓴다.
저장할 때와 찾을 때 모델 버전이 다르면 비교할 수 없으므로 VISION_MODEL_VERSION을 함께 바꾼다.

https://{endpoint}/computervision/retrieval:vectorizeImage?api-version=2024-02-01&model-version=2023-04-15
- 본문: 사진 바이트 (Content-Type: application/octet-stream)
- 응답: {"modelVersion": "...", "vector": [1024개]}
- 받는 형식: JPEG, PNG, GIF, BMP, WEBP, ICO, TIFF, MPO (HEIC는 안 받음), 20MB 이하
"""

import math

import httpx

from app.recognitions import config


class VisionError(Exception):
    """Azure 호출 실패: 연결 실패, 시간 초과, 429(요청이 너무 많음), 5xx, 이상한 응답. → 503"""


class ImageUnreadable(Exception):
    """Azure가 사진 자체를 읽지 못함 (400: 깨진 파일, 너무 작은 사진 등). → 다른 사진으로 다시"""


def normalize(vector: list[float]) -> list[float]:
    length = math.sqrt(sum(x * x for x in vector))
    if length == 0:
        raise VisionError("길이가 0인 벡터")
    return [x / length for x in vector]


class AzureVisionClient:
    def __init__(self, endpoint: str, key: str, http: httpx.Client | None = None) -> None:
        self.url = endpoint.rstrip("/") + "/computervision/retrieval:vectorizeImage"
        self.key = key
        # 연결을 다시 쓰도록 하나를 만들어 둔다 (요청마다 TLS 연결을 새로 맺지 않게)
        self.http = http or httpx.Client(timeout=config.VISION_TIMEOUT_S)

    def embed_image(self, image: bytes) -> list[float]:
        params = {"api-version": config.VISION_API_VERSION, "model-version": config.VISION_MODEL_VERSION}
        headers = {"Ocp-Apim-Subscription-Key": self.key, "Content-Type": "application/octet-stream"}
        try:
            response = self.http.post(self.url, params=params, headers=headers, content=image)
        except httpx.HTTPError as e:  # 연결 끊김, 시간 초과
            raise VisionError(f"연결 실패: {type(e).__name__}") from e

        if response.status_code == 400:
            raise ImageUnreadable(response.text[:150])
        if response.status_code != 200:  # 401(키 틀림), 429, 5xx
            raise VisionError(f"응답 {response.status_code}: {response.text[:150]}")
        try:
            vector = response.json()["vector"]
        except (ValueError, KeyError, TypeError) as e:
            raise VisionError("응답에 vector가 없음") from e
        if len(vector) != config.EMBEDDING_DIM:
            raise VisionError(f"벡터 길이가 {len(vector)}개 ({config.EMBEDDING_DIM}개여야 함)")
        return normalize(vector)
