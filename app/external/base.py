"""바깥 API 공통 도우미: HTTP 호출, 시간 지나면 버리는 메모리 캐시, 글자 정리."""

import html
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx

log = logging.getLogger("app.external")

TIMEOUT_SECONDS = 5  # 바깥 서버가 늦으면 이만큼만 기다리고 포기한다
_MISSING = object()


class TTLCache:
    """키별로 값을 ttl초 동안 기억한다. 실패(None)도 짧게 기억해서 같은 실패를 계속 부르지 않는다."""

    def __init__(self, ttl_seconds: float, failure_ttl_seconds: float = 60, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl_seconds
        self.failure_ttl = failure_ttl_seconds
        self.clock = clock
        self._lock = threading.Lock()
        self._items: dict[Any, tuple[float, Any]] = {}

    def get_or_load(self, key: Any, load: Callable[[], Any]) -> Any:
        now = self.clock()
        with self._lock:
            hit = self._items.get(key, _MISSING)
        if hit is not _MISSING and hit[0] > now:
            return hit[1]
        value = load()
        ttl = self.ttl if value not in (None, [], {}) else self.failure_ttl
        with self._lock:
            self._items[key] = (now + ttl, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


def get_json(http: httpx.Client, url: str, params: dict | None = None, *, name: str) -> Any | None:
    """GET 해서 JSON을 돌려준다. 연결 실패, 오류 코드, JSON이 아닌 응답(공공데이터포털은 키 오류를 XML로 줌)이면 None."""
    try:
        response = http.get(url, params=params, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        log.warning("%s 호출 실패: %s", name, type(exc).__name__)
        return None
    if response.status_code != 200:
        log.warning("%s 응답 %s", name, response.status_code)
        return None
    try:
        return response.json()
    except ValueError:
        log.warning("%s JSON이 아닌 응답: %s", name, _mask(response.text[:200]))
        return None


def post_json(http: httpx.Client, url: str, body: dict, *, headers: dict | None = None, name: str) -> Any | None:
    """POST(JSON) 해서 JSON을 돌려준다. 실패하면 None (get_json과 같은 규칙)."""
    try:
        response = http.post(url, json=body, headers=headers, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        log.warning("%s 호출 실패: %s", name, type(exc).__name__)
        return None
    if response.status_code != 200:
        log.warning("%s 응답 %s: %s", name, response.status_code, _mask(response.text[:200]))
        return None
    try:
        return response.json()
    except ValueError:
        log.warning("%s JSON이 아닌 응답: %s", name, _mask(response.text[:200]))
        return None


def normalize_key(key: str) -> str:
    """공공데이터포털에서 Encoding 키(%2B 같은 글자 포함)를 넣었어도 Decoding 키로 바꿔 쓴다 (두 번 인코딩 방지)."""
    key = key.strip()
    return unquote(key) if "%" in key else key


def clean_text(value: str | None) -> str | None:
    """<br> 같은 HTML 태그와 &amp; 같은 표시를 정리한다. 비면 None."""
    if not value:
        return None
    text = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    return text or None


def same_name(a: str, b: str) -> bool:
    """띄어쓰기·가운뎃점·괄호를 빼고 한쪽 이름이 다른 쪽에 들어 있으면 같은 장소로 본다."""

    def norm(s: str) -> str:
        return re.sub(r"[\s·()\[\]\-]", "", s).lower()

    x, y = norm(a), norm(b)
    return bool(x and y) and (x in y or y in x)


def _mask(text: str) -> str:
    """혹시 응답에 키가 섞여 나와도 로그에 남지 않게 긴 영문·숫자 덩어리를 가린다."""
    return re.sub(r"[A-Za-z0-9%+/=]{30,}", "***", text)
