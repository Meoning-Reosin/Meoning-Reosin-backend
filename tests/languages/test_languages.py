from fastapi.testclient import TestClient

from app.main import app


def test_languages():
    body = TestClient(app).get("/api/v1/languages").json()
    assert body["default"] == "ko"
    assert [(i["code"], i["available"]) for i in body["items"]] == [("ko", True), ("en", True), ("zh", False)]
    assert body["items"][2]["name"] == "中文"
