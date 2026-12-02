"""사진 인식 기록 저장소: 메모리 버전과 DB 버전이 똑같이 동작하는지.

DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py). 장소 1~10은 conftest가 넣어 둔다.
confidence는 DB에서 real(소수 7자리 정도)이라 0.75처럼 정확히 표현되는 값으로 확인한다.
"""

import pytest
from sqlalchemy import text

from app.auth.repository import PostgresUserRepository, UserRepository
from app.core.token_cipher import TokenCipher
from app.recognitions import config
from app.recognitions.repository import PostgresRecognitionLogRepository, RecognitionLogRepository


@pytest.fixture(params=["memory", "db"])
def stores(request):
    """(회원, 인식 기록). DB 쪽은 기록이 회원을 가리키므로 둘 다 DB."""
    if request.param == "memory":
        return UserRepository(), RecognitionLogRepository()
    engine = request.getfixturevalue("clean_db")
    return PostgresUserRepository(engine, TokenCipher("")), PostgresRecognitionLogRepository(engine)


def make_user(users, pid="me"):
    return users.create(
        provider="google", provider_user_id=pid, email=f"{pid}@example.com", nickname=pid,
        profile_image_url=None, language="ko", consents={"terms": True}, terms_version="2026-11",
    )


def test_add_get_select(stores):
    users, logs = stores
    me = make_user(users)
    matched = logs.add(user_id=me.id, predicted_place_id=3, confidence=0.75, is_success=True, candidates=())
    failed = logs.add(user_id=None, predicted_place_id=5, confidence=0.25, is_success=False, candidates=(5, 2, 7))
    nothing = logs.add(user_id=None, predicted_place_id=None, confidence=0.0, is_success=False, candidates=())

    assert (matched.user_id, matched.predicted_place_id, matched.confidence, matched.is_success, matched.candidates) == (
        me.id, 3, 0.75, True, ())
    assert matched.selected_place_id is None and matched.created_at is not None
    assert failed.id != matched.id
    assert logs.get(failed.id) == failed
    assert logs.get(failed.id).candidates == (5, 2, 7)  # 후보 순서 그대로
    assert logs.get(nothing.id).predicted_place_id is None
    assert logs.get(999_999) is None

    logs.select(failed.id, 2)
    assert logs.get(failed.id).selected_place_id == 2
    logs.select(failed.id, 7)  # 다시 고르면 바뀜
    assert logs.get(failed.id).selected_place_id == 7


def test_forget_user_keeps_logs(stores):
    users, logs = stores
    me, other = make_user(users), make_user(users, "other")
    mine = logs.add(user_id=me.id, predicted_place_id=1, confidence=0.5, is_success=True, candidates=())
    theirs = logs.add(user_id=other.id, predicted_place_id=1, confidence=0.5, is_success=True, candidates=())
    logs.forget_user(me.id)
    assert logs.get(mine.id).user_id is None  # 기록은 남고 회원 번호만 지움
    assert logs.get(mine.id).predicted_place_id == 1
    assert logs.get(theirs.id).user_id == other.id


# ---------------------------------------------------------------- DB에서만 확인할 것


def test_db_records_model_version_and_survives_withdrawal(clean_db):
    users = PostgresUserRepository(clean_db, TokenCipher(""))
    logs = PostgresRecognitionLogRepository(clean_db)
    me = make_user(users)
    log = logs.add(user_id=me.id, predicted_place_id=1, confidence=0.5, is_success=True, candidates=())
    with clean_db.connect() as conn:
        assert conn.execute(text("SELECT model_version FROM recognition_logs WHERE log_id = :id"), {"id": log.id}).scalar() == (
            config.VISION_MODEL_VERSION)
    users.delete(me.id)  # 회원 줄만 지워도 FK가 user_id를 비움
    assert logs.get(log.id).user_id is None
