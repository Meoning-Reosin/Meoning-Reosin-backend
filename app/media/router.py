"""DB에 등록된 사진·음성 경로를 읽기 전용 임시 Blob 주소로 넘겨준다.

컨테이너는 비공개로 두고, 서버의 관리 ID로 받은 키로 SAS를 만든다 (계정 키를 쓰지 않음).
"""

import threading
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import quote

from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobSasPermissions, BlobServiceClient, generate_blob_sas
from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.errors import AppError, register_errors

register_errors({"MEDIA_NOT_FOUND": (404, {"ko": "파일을 찾을 수 없습니다.", "en": "File not found."})})

router = APIRouter(prefix="/api/v1/media", tags=["미디어"])

# 사진 주소(SAS)는 30분 창 안에서는 같은 주소가 나오게 만든다.
# 주소가 같아야 브라우저가 한 번 받은 사진을 다시 받지 않는다 (예전에는 요청마다 주소가 달라 매번 다시 받음).
SAS_WINDOW = timedelta(minutes=30)
SAS_LIFETIME = timedelta(minutes=60)  # 창 시작부터 60분 → 받은 뒤 적어도 30분은 쓸 수 있다
KEY_LIFETIME = timedelta(hours=6)  # 키가 바뀌면 주소도 바뀌므로 넉넉히
CLOCK_SKEW = timedelta(minutes=5)
IMAGE_CACHE = "private, max-age=3600"  # Blob이 사진과 함께 보내는 캐시 표시 (SAS의 rscc)
REGISTERED_TTL = 600  # 등록된 경로 목록을 서버가 기억하는 시간(초)

REGISTERED = text(
    """
    SELECT 1 FROM place_images WHERE blob_path = :path
    UNION ALL SELECT 1 FROM places WHERE thumbnail_path = :path
    UNION ALL SELECT 1 FROM courses WHERE thumbnail_path = :path
    UNION ALL SELECT 1 FROM place_scripts WHERE audio_path = :path
    LIMIT 1
    """
)
ALL_REGISTERED = text(
    """
    SELECT blob_path FROM place_images WHERE blob_path IS NOT NULL
    UNION SELECT thumbnail_path FROM places WHERE thumbnail_path IS NOT NULL
    UNION SELECT thumbnail_path FROM courses WHERE thumbnail_path IS NOT NULL
    UNION SELECT audio_path FROM place_scripts WHERE audio_path IS NOT NULL
    """
)

_key_cache: dict = {}
_registered: dict = {"paths": frozenset(), "loaded_at": None}
_registered_lock = threading.Lock()


def is_registered(path: str) -> bool:
    """DB에 등록된 사진·음성 경로인지. 사진마다 DB에 묻지 않게 전체 목록을 10분 동안 기억한다.

    목록에 없으면 한 번 더 DB에 직접 묻는다 (기억한 뒤에 새로 넣은 사진도 바로 보이게).
    """
    engine = get_engine()
    if engine is None:
        return False
    with _registered_lock:
        loaded_at = _registered["loaded_at"]
        if loaded_at is None or time.monotonic() - loaded_at > REGISTERED_TTL:
            with engine.connect() as conn:
                _registered["paths"] = frozenset(conn.execute(ALL_REGISTERED).scalars())
            _registered["loaded_at"] = time.monotonic()
        if path in _registered["paths"]:
            return True
    with engine.connect() as conn:
        return conn.execute(REGISTERED, {"path": path}).first() is not None


@lru_cache
def blob_service() -> BlobServiceClient:
    return BlobServiceClient(get_settings().azure_storage_account_url, credential=DefaultAzureCredential())


def sas_expiry(now: datetime) -> datetime:
    """now가 든 30분 창의 SAS 만료 시각. 같은 창이면 같은 값이라 주소가 같아진다."""
    window = SAS_WINDOW.total_seconds()
    start = datetime.fromtimestamp(now.timestamp() // window * window, timezone.utc)
    return start + SAS_LIFETIME


def delegation_key(now: datetime, until: datetime):
    """until(SAS 만료)까지 쓸 수 있는 키. 그보다 일찍 끝나는 키면 새로 받는다."""
    if not _key_cache or _key_cache["expiry"] < until + CLOCK_SKEW:
        expiry = now + KEY_LIFETIME
        _key_cache["key"] = blob_service().get_user_delegation_key(now - CLOCK_SKEW, expiry)
        _key_cache["expiry"] = expiry
    return _key_cache["key"]


def signed_url(path: str, container: str | None = None) -> str:
    """읽기 전용 임시 주소 (받은 뒤 30~60분 유효). container를 안 주면 장소 사진·음성 컨테이너.

    시작 시각은 넣지 않는다 (만든 즉시 쓸 수 있고, 같은 창 안에서 주소가 바뀌지 않게).
    """
    now = datetime.now(timezone.utc)
    expiry = sas_expiry(now)
    service = blob_service()
    container = container or get_settings().azure_storage_container
    sas = generate_blob_sas(
        account_name=service.account_name,
        container_name=container,
        blob_name=path,
        user_delegation_key=delegation_key(now, expiry),
        permission=BlobSasPermissions(read=True),
        expiry=expiry,
        cache_control=IMAGE_CACHE,
    )
    return f"{service.url.rstrip('/')}/{container}/{quote(path)}?{sas}"


def redirect_cache_control(now: datetime | None = None) -> str:
    """이동 응답(302)을 브라우저가 기억할 시간. 주소가 아직 쓸 수 있는 동안만 (최소 1분)."""
    now = now or datetime.now(timezone.utc)
    seconds = int((sas_expiry(now) - now - CLOCK_SKEW).total_seconds())  # 25~55분
    return f"private, max-age={max(60, seconds)}"


@router.get("/{blob_path:path}", status_code=302, response_class=RedirectResponse)
def media(blob_path: str):
    if not get_settings().azure_storage_account_url or not is_registered(blob_path):
        raise AppError("MEDIA_NOT_FOUND")
    return RedirectResponse(signed_url(blob_path), status_code=302, headers={"Cache-Control": redirect_cache_control()})