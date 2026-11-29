"""프로필 사진 저장소 (API 41, 42).

지금은 Blob이 없어서 서버 폴더(PROFILE_IMAGE_DIR, 기본 backend/media/profiles)에 저장하고
/api/v1/media/profiles/{파일} 로 내보낸다 (main.py). 깃에는 올라가지 않는다(.gitignore의 media/).
⚠️ 서버를 다시 배포하면 폴더가 비므로 임시용이다. 회원 정보가 메모리라 어차피 함께 사라진다.

Azure Blob이 준비되면 BlobProfileImageStorage를 만들어 같은 세 메서드(save, delete, delete_user)를 채우고
get_profile_image_storage만 바꾼다. router·service는 그대로 둔다.
  - save: 컨테이너 profiles/{user_id}/{무작위}.{확장자}에 올리고 공개 주소(또는 SAS 주소) 돌려주기
  - delete: 그 주소의 blob 지우기 / delete_user: profiles/{user_id}/ 아래 모두 지우기
"""

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Protocol

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "media" / "profiles"
URL_PREFIX = "/api/v1/media/profiles"
MAX_BYTES = 5 * 1024 * 1024  # Q-34: 5MB
ALLOWED_TYPES = {"jpeg": "jpg", "png": "png", "webp": "webp"}  # Q-34: jpeg/png/webp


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


class LocalProfileImageStorage:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, user_id: int, data: bytes, extension: str) -> str:
        # 파일 이름에 무작위 값을 넣어서, 사진을 바꾸면 주소도 바뀌게 한다 (브라우저가 옛 사진을 붙잡고 있지 않게)
        name = f"{user_id}-{secrets.token_hex(8)}.{extension}"
        (self.directory / name).write_bytes(data)
        return f"{URL_PREFIX}/{name}"

    def delete(self, url: str | None) -> None:
        if not url or not url.startswith(URL_PREFIX + "/"):
            return
        name = url.removeprefix(URL_PREFIX + "/")
        if "/" in name or name.startswith("."):  # 폴더 밖 파일은 건드리지 않음
            return
        (self.directory / name).unlink(missing_ok=True)

    def delete_user(self, user_id: int) -> None:
        for path in self.directory.glob(f"{user_id}-*"):
            path.unlink(missing_ok=True)


def profile_image_dir() -> Path:
    return Path(os.getenv("PROFILE_IMAGE_DIR") or DEFAULT_DIR)


@lru_cache
def get_profile_image_storage() -> ProfileImageStorage:
    return LocalProfileImageStorage(profile_image_dir())
