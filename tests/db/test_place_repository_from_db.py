"""관광지 기준 데이터: 시드로 DB에 넣고 DB에서 읽은 결과가 places.json에서 읽은 것과 같은지.

scripts/seed_reference_data.py로 places.json을 DB에 넣고, PlaceRepository.from_db()로 다시 읽어 비교한다.
DB가 정하는 번호(해설 script_id, 사진 image_id)만 다를 수 있다.
DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

import dataclasses
import importlib.util
import json
import os
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import text

from app.places.repository import DATA_FILE, PlaceRepository, media_url

_SEED = Path(__file__).resolve().parents[2] / "scripts" / "seed_reference_data.py"


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_reference_data", _SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_seed(data: dict) -> None:
    seed = _seed_module()
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as conn:
        axis_ids = dict(conn.execute("SELECT key, axis_id FROM axes").fetchall())
        seed.seed_categories(conn, data["categories"], axis_ids)
        seed.seed_places(conn, data["places"])
        seed.seed_courses(conn, data["courses"])


@pytest.fixture
def seeded(clean_db):
    with clean_db.begin() as conn:  # conftest가 넣은 시험용 장소는 비우고 places.json만 넣는다
        conn.execute(text("TRUNCATE places, categories, courses RESTART IDENTITY CASCADE"))
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    run_seed(data)
    return clean_db, data


def comparable(place):
    """DB가 정하는 번호는 빼고 비교"""
    return dataclasses.replace(
        place,
        scripts={lang: dataclasses.replace(s, script_id=0) for lang, s in place.scripts.items()},
        images=tuple({k: v for k, v in image.items() if k != "image_id"} for image in place.images),
    )


def test_db_matches_json(seeded):
    engine, _ = seeded
    from_file, from_db = PlaceRepository.from_file(), PlaceRepository.from_db(engine)

    assert from_db.list_categories() == from_file.list_categories()
    assert from_db.list_courses() == from_file.list_courses()
    assert [p.id for p in from_db.list_places()] == [p.id for p in from_file.list_places()]
    for expected in from_file.list_places():
        assert comparable(from_db.get_place(expected.id)) == comparable(expected), expected.id


def test_seed_twice_is_safe_and_keeps_later_thumbnail(seeded):
    engine, data = seeded
    with engine.begin() as conn:  # 나중에 Blob 주소로 바꿔 둔 썸네일
        conn.execute(text("UPDATE places SET thumbnail_path = 'https://blob.example/1.jpg' WHERE place_id = 1"))
    run_seed(data)  # 다시 넣어도
    repo = PlaceRepository.from_db(engine)
    assert repo.get_place(1).thumbnail_url == "https://blob.example/1.jpg"  # 지우지 않음
    with engine.connect() as conn:
        images = conn.execute(text("SELECT count(*) FROM place_images")).scalar()
    assert images == sum(len(p.get("images") or []) for p in data["places"])  # 사진이 두 벌이 되지 않음


def test_place_without_operating_info_or_images(clean_db):
    """conftest의 시험용 장소처럼 영업 정보·사진이 아직 없는 장소도 읽을 수 있다."""
    repo = PlaceRepository.from_db(clean_db)
    place = repo.get_place(1)
    assert (place.name, place.thumbnail_url, place.images, place.scripts) == ({"ko": "장소1", "en": "Place 1"}, None, (), {})
    assert (place.operating.always_open, place.operating.open, place.operating.opening_hours) == (False, None, {})


def test_media_url():
    assert media_url(None) is None
    assert media_url("places/1.jpg") == "/api/v1/media/places/1.jpg"
    assert media_url("/api/v1/media/places/1.jpg") == "/api/v1/media/places/1.jpg"
    assert media_url("https://blob.example/a.jpg") == "https://blob.example/a.jpg"
