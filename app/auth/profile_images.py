"""프로필 사진 저장소 (API 41, 42).

사진 주소는 어디에 저장하든 /api/v1/media/profiles/{회원번호}-{무작위}.{확장자} 로 같다 (회원 정보에는 이 주소가 저장됨).
- 배포 서버 (AZURE_PROFILE_CONTAINER 설정): Blob 비공개 컨테이너에 같은 이름으로 올린다.
  화면이 주소를 열면 서버가 15분짜리 읽기 전용 Blob 주소(SAS)로 넘겨준다 (장소 사진과 같은 방식, app/media).
- 로컬 개발 (설정 없음): 서버 폴더(PROFILE_IMAGE_DIR, 기본 backend/media/profiles)에 저장하고 그대로 내보낸다.
  깃에는 올라가지 않고(.gitignore의 media/), 컨테이너를 새로 배포하면 지워진다.
"""

import logging
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.core.config import get_settings
from app.core.errors import AppError, register_errors

logger = logging.getLogger(__name__)

register_errors(
    {
        "PROFILE_IMAGE_NOT_FOUND": (404, {"ko": "프로필 사진을 찾을 수 없습니다.", "en": "Profile photo not found."}),
        "PROFILE_IMAGE_SAVE_FAILED": (
            503,
            {"ko": "프로필 사진을 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
             "en": "Could not save the profile photo. Please try again later."},
        ),
    }
)

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "media" / "profiles"
URL_PREFIX = "/api/v1/media/profiles"
MAX_BYTES = 5 * 1024 * 1024  # Q-34: 5MB
ALLOWED_TYPES = {"jpeg": "jpg", "png": "png", "webp": "webp"}  # Q-34: jpeg/png/webp
CONTENT_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
FILE_NAME = re.compile(r"^\d+-[0-9a-f]{16}\.(jpg|png|webp)$")  # 우리가 만든 이름만 받는다 (폴더 밖·다른 파일 차단)


def new_file_name(user_id: int, extension: str) -> str:
    # 무작위 값을 넣어서, 사진을 바꾸면 주소도 바뀌게 한다 (브라우저가 옛 사진을 붙잡고 있지 않게)
    return f"{user_id}-{secrets.token_hex(8)}.{extension}"


def file_name_of(url: str | None) -> str | None:
    """우리가 저장한 사진 주소면 파일 이름, Google·카카오 사진처럼 남의 주소면 None."""
    if not url or not url.startswith(URL_PREFIX + "/"):
        return None
    name = url.removeprefix(URL_PREFIX + "/")
    return name if FILE_NAME.match(name) else None


class ProfileImageStorage(Protocol):
    def save(self, user_id: int, data: bytes, extension: str) -> str:
        """저장하고 화면에서 쓸 주소를 돌려준다."""
        ...

    def delete(self, url: str | None) -> None:
        """우리가 저장한 사진이면 지운다. Google 사진 주소처럼 남의 주소면 아무것도 안 함."""
        ...

    def delete_user(self, user_id: int) -> None:
        """회원 탈퇴 때 그 회원의 사진을 모두 지운다."""
        ...

    def serve(self, name: str) -> Response:
        """화면이 사진 주소를 열 때 돌려줄 응답 (파일 또는 Blob 임시 주소로 넘기기)."""
        ...


class LocalProfileImageStorage:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, user_id: int, data: bytes, extension: str) -> str:
        name = new_file_name(user_id, extension)
        (self.directory / name).write_bytes(data)
        return f"{URL_PREFIX}/{name}"

    def delete(self, url: str | None) -> None:
        name = file_name_of(url)
        if name:
            (self.directory / name).unlink(missing_ok=True)

    def delete_user(self, user_id: int) -> None:
        for path in self.directory.glob(f"{user_id}-*"):
            path.unlink(missing_ok=True)

    def serve(self, name: str) -> Response:
        path = self.directory / name
        if not path.is_file():
            raise AppError("PROFILE_IMAGE_NOT_FOUND")
        return FileResponse(path)


class BlobProfileImageStorage:
    """Azure Blob 비공개 컨테이너. 파일 이름은 서버 폴더와 같다 ({회원번호}-{무작위}.{확장자})."""

    def __init__(self, container) -> None:  # azure.storage.blob.ContainerClient
        self.container = container

    def save(self, user_id: int, data: bytes, extension: str) -> str:
        from azure.storage.blob import ContentSettings

        name = new_file_name(user_id, extension)
        try:
            self.container.upload_blob(
                name, data, overwrite=True, content_settings=ContentSettings(content_type=CONTENT_TYPES[extension])
            )
        except Exception as e:  # 권한이 없거나 Blob이 응답하지 않음
            logger.warning("프로필 사진을 Blob에 올리지 못했습니다: %s", e)
            raise AppError("PROFILE_IMAGE_SAVE_FAILED") from e
        return f"{URL_PREFIX}/{name}"

    def delete(self, url: str | None) -> None:
        name = file_name_of(url)
        if name:
            self._delete(name)

    def delete_user(self, user_id: int) -> None:
        for blob in self.container.list_blobs(name_starts_with=f"{user_id}-"):
            self._delete(blob.name)

    def serve(self, name: str) -> Response:
        from app.media.router import signed_url

        url = signed_url(name, self.container.container_name)
        return RedirectResponse(url, status_code=302, headers={"Cache-Control": "private, max-age=300"})

    def _delete(self, name: str) -> None:
        # 예전 사진을 못 지워도 새 사진 저장·탈퇴는 계속한다 (남은 파일은 이름만 있고 아무도 가리키지 않음)
        try:
            self.container.delete_blob(name)
        except Exception as e:
            logger.warning("프로필 사진 %s 를 Blob에서 지우지 못했습니다: %s", name, e)


def profile_image_dir() -> Path:
    return Path(os.getenv("PROFILE_IMAGE_DIR") or DEFAULT_DIR)


@lru_cache
def get_profile_image_storage() -> ProfileImageStorage:
    settings = get_settings()
    if settings.azure_profile_container and settings.azure_storage_account_url:
        from app.media.router import blob_service

        return BlobProfileImageStorage(blob_service().get_container_client(settings.azure_profile_container))
    return LocalProfileImageStorage(profile_image_dir())


# --- 사진 주소 열기: GET /api/v1/media/profiles/{파일 이름} (main.py에서 /api/v1/media 라우터보다 먼저 등록) ---
media_router = APIRouter(prefix=URL_PREFIX, tags=["미디어"])


@media_router.get("/{name}", response_class=Response)
def get_profile_image(name: str, storage: ProfileImageStorage = Depends(get_profile_image_storage)):
    """로그인 없이 열린다 (주소에 무작위 값이 있어 짐작할 수 없음). Blob이면 15분짜리 임시 주소로 넘겨준다."""
    if not FILE_NAME.match(name):
        raise AppError("PROFILE_IMAGE_NOT_FOUND")
    return storage.serve(name)
