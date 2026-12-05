"""프로필 사진 바꾸기·지우기 테스트 (API 41, 42). 진짜 폴더 대신 테스트용 임시 폴더에 저장한다."""

from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.auth.profile_images import (
    URL_PREFIX,
    BlobProfileImageStorage,
    LocalProfileImageStorage,
    get_profile_image_storage,
)
from app.auth.repository import UserRepository, get_user_repository
from app.core.config import Settings, get_settings
from app.core.security import ACCESS_COOKIE, create_token
from app.main import app
from tests.recognitions.test_convert import make_heic, make_image

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00"
URL = "/api/v1/users/me/profile-image"


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, jwt_secret="test-jwt-secret-that-is-long-enough-1234")
    users = UserRepository()
    storage = LocalProfileImageStorage(tmp_path)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_repository] = lambda: users
    app.dependency_overrides[get_profile_image_storage] = lambda: storage
    user = users.create(
        provider="google", provider_user_id="sub", email="a@example.com", nickname="산책자",
        profile_image_url="https://lh3.googleusercontent.com/a/photo", language="ko",
        consents={"terms": True, "privacy": True}, terms_version="2026-11-27",
    )
    token, _ = create_token(settings, "access", str(user.id), timedelta(minutes=5))
    client = TestClient(app)
    client.cookies.set(ACCESS_COOKIE, token)
    yield SimpleNamespace(client=client, dir=tmp_path, user=user)
    app.dependency_overrides.clear()


def put(client, data, name="me.jpg"):
    return client.put(URL, files={"image": (name, data, "image/jpeg")})


def test_upload_replace_and_delete(env):
    first = put(env.client, JPEG).json()["profile_image_url"]
    assert first.startswith(f"{URL_PREFIX}/{env.user.id}-") and first.endswith(".jpg")
    assert len(list(env.dir.iterdir())) == 1

    second = put(env.client, PNG).json()["profile_image_url"]
    assert second.endswith(".png") and second != first
    assert [p.name for p in env.dir.iterdir()] == [second.rsplit("/", 1)[1]]  # 예전 사진은 지움

    body = env.client.delete(URL).json()
    assert body["profile_image_url"] is None
    assert list(env.dir.iterdir()) == []


def test_delete_google_photo_only_clears_url(env):
    assert env.client.delete(URL).json()["profile_image_url"] is None


def test_heic_is_saved_as_jpeg(env):
    url = put(env.client, make_heic((800, 600)), name="IMG_0001.HEIC").json()["profile_image_url"]
    assert url.endswith(".jpg")
    saved = next(env.dir.iterdir()).read_bytes()
    assert saved.startswith(b"\xff\xd8\xff")
    assert Image.open(BytesIO(saved)).size == (512, 384)


def test_big_photo_is_saved_small(env):
    url = put(env.client, make_image("PNG", (2000, 1000))).json()["profile_image_url"]
    assert url.endswith(".jpg")  # 큰 PNG는 512px JPEG로
    saved = next(env.dir.iterdir()).read_bytes()
    assert Image.open(BytesIO(saved)).size == (512, 256)


def test_upload_rules(env):
    assert put(env.client, b"").json()["detail"]["code"] == "EMPTY_FILE"
    r = put(env.client, HEIC)  # 앞부분만 HEIC이고 열 수 없는 파일
    assert (r.status_code, r.json()["detail"]["code"]) == (415, "PROFILE_IMAGE_UNSUPPORTED")
    r = put(env.client, JPEG + b"\x00" * (5 * 1024 * 1024))
    assert (r.status_code, r.json()["detail"]["code"]) == (413, "PROFILE_IMAGE_TOO_LARGE")
    assert TestClient(app).put(URL, files={"image": ("a.jpg", JPEG, "image/jpeg")}).status_code == 401


def test_account_deletion_removes_files(env):
    put(env.client, JPEG)
    assert env.client.delete("/api/v1/users/me").status_code == 204
    assert list(env.dir.iterdir()) == []


def test_storage_ignores_foreign_paths(tmp_path):
    storage = LocalProfileImageStorage(tmp_path)
    (tmp_path / "keep.jpg").write_bytes(b"x")
    storage.delete("https://example.com/keep.jpg")
    storage.delete(f"{URL_PREFIX}/../keep.jpg")
    assert (tmp_path / "keep.jpg").exists()


# --- 사진 주소 열기 (GET /api/v1/media/profiles/{이름}) ---
def test_uploaded_photo_is_served(env):
    url = put(env.client, JPEG).json()["profile_image_url"]
    r = TestClient(app).get(url)  # 로그인 없이 열린다
    assert (r.status_code, r.content) == (200, JPEG)


def test_unknown_or_bad_names_are_404(env):
    for name in ("1-0123456789abcdef.jpg", "keep.jpg", "..%2Fkeep.jpg", "1-0123456789abcdef.gif"):
        r = env.client.get(f"{URL_PREFIX}/{name}")
        assert r.status_code == 404, name


# --- Blob 저장소 (가짜 컨테이너) ---
class FakeContainer:
    container_name = "profiles"

    def __init__(self, fail_upload=False):
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.fail_upload = fail_upload

    def upload_blob(self, name, data, overwrite, content_settings):
        if self.fail_upload:
            raise RuntimeError("AuthorizationPermissionMismatch")
        self.blobs[name] = (data, content_settings.content_type)

    def delete_blob(self, name):
        if name not in self.blobs:
            raise RuntimeError("BlobNotFound")
        del self.blobs[name]

    def list_blobs(self, name_starts_with):
        return [SimpleNamespace(name=n) for n in list(self.blobs) if n.startswith(name_starts_with)]


@pytest.fixture
def blob_env(env):
    container = FakeContainer()
    app.dependency_overrides[get_profile_image_storage] = lambda: BlobProfileImageStorage(container)
    env.container = container
    return env


def test_blob_upload_replace_delete(blob_env):
    first = put(blob_env.client, JPEG).json()["profile_image_url"]
    name = first.rsplit("/", 1)[1]
    assert blob_env.container.blobs == {name: (JPEG, "image/jpeg")}

    second = put(blob_env.client, PNG).json()["profile_image_url"]
    assert list(blob_env.container.blobs) == [second.rsplit("/", 1)[1]]  # 예전 사진은 지움
    assert blob_env.container.blobs[second.rsplit("/", 1)[1]][1] == "image/png"

    assert blob_env.client.delete(URL).json()["profile_image_url"] is None
    assert blob_env.container.blobs == {}


def test_blob_photo_redirects_to_signed_url(blob_env, monkeypatch):
    from app.media import router as media

    monkeypatch.setattr(media, "signed_url", lambda path, container=None: f"https://blob.test/{container}/{path}?sas")
    url = put(blob_env.client, JPEG).json()["profile_image_url"]
    name = url.rsplit("/", 1)[1]
    r = TestClient(app).get(url, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == f"https://blob.test/profiles/{name}?sas"


def test_blob_upload_failure_keeps_old_photo(blob_env):
    blob_env.container.fail_upload = True
    r = put(blob_env.client, JPEG)
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "PROFILE_IMAGE_SAVE_FAILED")
    assert blob_env.client.get("/api/v1/users/me").json()["profile_image_url"] == "https://lh3.googleusercontent.com/a/photo"


def test_blob_account_deletion_removes_only_own_photos(blob_env):
    put(blob_env.client, JPEG)
    blob_env.container.blobs["12-0123456789abcdef.jpg"] = (JPEG, "image/jpeg")  # 다른 회원 (번호가 1로 시작)
    assert blob_env.client.delete("/api/v1/users/me").status_code == 204
    assert list(blob_env.container.blobs) == ["12-0123456789abcdef.jpg"]


def test_blob_used_only_when_container_is_set(monkeypatch):
    settings = Settings(_env_file=None, azure_storage_account_url="https://example.blob.core.windows.net")
    monkeypatch.setattr("app.auth.profile_images.get_settings", lambda: settings)
    get_profile_image_storage.cache_clear()
    try:
        assert isinstance(get_profile_image_storage(), LocalProfileImageStorage)
    finally:
        get_profile_image_storage.cache_clear()
