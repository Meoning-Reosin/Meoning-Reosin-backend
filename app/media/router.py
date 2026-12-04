"""DB에 등록된 사진·음성 경로를 읽기 전용 임시 Blob 주소로 넘겨준다.

컨테이너는 비공개로 두고, 서버의 관리 ID로 받은 키로 SAS를 만든다 (계정 키를 쓰지 않음).
"""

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

SAS_LIFETIME = timedelta(minutes=15)
KEY_LIFETIME = timedelta(hours=1)
CLOCK_SKEW = timedelta(minutes=5)

REGISTERED = text(
    """
    SELECT 1 FROM place_images WHERE blob_path = :path
    UNION ALL SELECT 1 FROM places WHERE thumbnail_path = :path
    UNION ALL SELECT 1 FROM courses WHERE thumbnail_path = :path
    UNION ALL SELECT 1 FROM place_scripts WHERE audio_path = :path
    LIMIT 1
    """
)

_key_cache: dict = {}


def is_registered(path: str) -> bool:
    engine = get_engine()
    if engine is None:
        return False
    with engine.connect() as conn:
        return conn.execute(REGISTERED, {"path": path}).first() is not None


@lru_cache
def blob_service() -> BlobServiceClient:
    return BlobServiceClient(get_settings().azure_storage_account_url, credential=DefaultAzureCredential())


def delegation_key(now: datetime):
    if not _key_cache or _key_cache["expiry"] - now < SAS_LIFETIME + CLOCK_SKEW:
        expiry = now + KEY_LIFETIME
        _key_cache["key"] = blob_service().get_user_delegation_key(now - CLOCK_SKEW, expiry)
        _key_cache["expiry"] = expiry
    return _key_cache["key"]


def signed_url(path: str, container: str | None = None) -> str:
    """읽기 전용 15분짜리 주소. container를 안 주면 장소 사진·음성 컨테이너."""
    now = datetime.now(timezone.utc)
    service = blob_service()
    container = container or get_settings().azure_storage_container
    sas = generate_blob_sas(
        account_name=service.account_name,
        container_name=container,
        blob_name=path,
        user_delegation_key=delegation_key(now),
        permission=BlobSasPermissions(read=True),
        start=now - CLOCK_SKEW,
        expiry=now + SAS_LIFETIME,
    )
    return f"{service.url.rstrip('/')}/{container}/{quote(path)}?{sas}"


@router.get("/{blob_path:path}", status_code=302, response_class=RedirectResponse)
def media(blob_path: str):
    if not get_settings().azure_storage_account_url or not is_registered(blob_path):
        raise AppError("MEDIA_NOT_FOUND")
    return RedirectResponse(signed_url(blob_path), status_code=302, headers={"Cache-Control": "private, max-age=300"})