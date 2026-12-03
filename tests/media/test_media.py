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