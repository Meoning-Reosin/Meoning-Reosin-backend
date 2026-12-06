from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.media import router as media

client = TestClient(app)


def test_registered_path_redirects(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_storage_account_url", "https://example.blob.core.windows.net")
    monkeypatch.setattr(media, "is_registered", lambda path: True)
    monkeypatch.setattr(media, "signed_url", lambda path: f"https://example.test/{path}?sas")
    response = client.get("/api/v1/media/audio/ko/1.mp3", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.test/audio/ko/1.mp3?sas"


def test_unknown_path_is_404(monkeypatch):
    monkeypatch.setattr(get_settings(), "azure_storage_account_url", "https://example.blob.core.windows.net")
    monkeypatch.setattr(media, "is_registered", lambda path: False)
    response = client.get("/api/v1/media/1/9999.jpg", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "MEDIA_NOT_FOUND"


def test_local_place_images_still_served():
    assert client.get("/api/v1/media/places/1.jpg").status_code == 200

# ---------------------------------------------------------------- 사진 주소를 같게 만들어 브라우저가 다시 받지 않게


def _fake_key():
    from azure.storage.blob import UserDelegationKey

    key = UserDelegationKey()
    key.signed_oid, key.signed_tid, key.signed_service, key.signed_version = "oid", "tid", "b", "2026-10-06"
    key.signed_start, key.signed_expiry = "2026-12-06T00:00:00Z", "2026-12-06T23:00:00Z"
    key.value = "c2VjcmV0LWtleS1mb3ItdGVzdHMtb25seQ=="
    return key


def test_signed_url_is_same_within_window_and_cacheable(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.media import router as m

    monkeypatch.setattr(m, "blob_service", lambda: SimpleNamespace(account_name="acct", url="https://acct.blob.test/"))
    monkeypatch.setattr(m, "delegation_key", lambda now, until: _fake_key())
    monkeypatch.setattr(get_settings(), "azure_storage_container", "curated")
    times = iter([datetime(2026, 12, 6, 14, 1, tzinfo=timezone.utc), datetime(2026, 12, 6, 14, 29, tzinfo=timezone.utc),
                  datetime(2026, 12, 6, 14, 31, tzinfo=timezone.utc)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(times)

    monkeypatch.setattr(m, "datetime", Clock)
    first, same, next_window = (m.signed_url("390/000.jpg") for _ in range(3))
    assert first == same != next_window  # 같은 30분 창이면 같은 주소
    assert first.startswith("https://acct.blob.test/curated/390/000.jpg?") and "rscc=private" in first
    assert "se=2026-12-06T15%3A00%3A00Z" in first and "st=" not in first  # 창 시작(14:00)+60분, 시작 시각 없음


def test_redirect_cache_lasts_while_url_is_valid():
    from datetime import datetime, timezone

    from app.media.router import redirect_cache_control

    assert redirect_cache_control(datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)) == "private, max-age=3300"
    assert redirect_cache_control(datetime(2026, 12, 6, 14, 29, 59, tzinfo=timezone.utc)) == "private, max-age=1501"


def test_registered_paths_are_remembered(monkeypatch):
    from app.media import router as m

    calls = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, query, params=None):
            calls.append("all" if params is None else "one")
            return type("R", (), {"scalars": lambda self: iter(["1/000.jpg", "audio/ko/1.mp3"]), "first": lambda self: None})()

    monkeypatch.setattr(m, "get_engine", lambda: type("E", (), {"connect": lambda self: Conn()})())
    monkeypatch.setattr(m, "_registered", {"paths": frozenset(), "loaded_at": None})
    assert m.is_registered("1/000.jpg") and m.is_registered("audio/ko/1.mp3") and m.is_registered("1/000.jpg")
    assert calls == ["all"]  # 목록을 한 번만 읽고 기억한다
    assert m.is_registered("9/999.jpg") is False and calls == ["all", "one"]  # 목록에 없으면 한 번 더 직접 확인
