"""관광지 기준 데이터: DB에서 읽은 결과가 places.json에서 읽은 것과 같은지.

places.json은 테스트·로컬 개발용 예시 데이터다. 실제 DB에는 데이터·인프라 담당이 진짜 데이터를 넣고, 서버는 DB만 읽는다.
여기서는 places.json을 이 테스트 안에서 직접 DB 테이블에 넣고, PlaceRepository.from_db()로 다시 읽어 비교한다.
그러면 실제 데이터를 어떤 칸에 넣어야 화면에 나오는지도 이 파일이 보여 준다 (insert_reference_data).
DB가 정하는 번호(해설 script_id, 사진 image_id)만 다를 수 있다.
DB 쪽은 TEST_DATABASE_URL이 있을 때만 돈다 (tests/db/conftest.py).
"""

import dataclasses
import json

import pytest
from sqlalchemy import text

from app.places.repository import DATA_FILE, MEDIA_PREFIX, PlaceRepository, media_url

LANGS = ("ko", "en")


def _loc(values: dict | None, column: str) -> dict:
    return {f"{column}_{lang}": (values or {}).get(lang) for lang in LANGS}


def _path(url: str | None) -> str | None:
    """"/api/v1/media/places/1.jpg" → "places/1.jpg" (DB에는 media 뒤 경로만 둔다)"""
    return url[len(MEDIA_PREFIX):] if url and url.startswith(MEDIA_PREFIX) else url


def insert_reference_data(conn, data: dict) -> None:
    axis_ids = dict(conn.execute(text("SELECT key, axis_id FROM axes")).all())
    for c in data["categories"]:
        conn.execute(
            text(
                "INSERT INTO categories (category_id, category_group, axis_id, name_ko, name_en, description_ko, description_en) "
                "VALUES (:id, :group, :axis_id, :name_ko, :name_en, :description_ko, :description_en)"
            ),
            {"id": c["id"], "group": c["group"], "axis_id": axis_ids.get(c.get("axis")),
             **_loc(c["name"], "name"), **_loc(c.get("description"), "description")},
        )
    for p in data["places"]:
        tour, odii = p.get("tour") or {}, p.get("odii") or {}
        conn.execute(
            text(
                "INSERT INTO places (place_id, name_ko, name_en, area_ko, area_en, address, lat, lng, expected_visit_minutes, "
                "summary_ko, summary_en, viewing_point_ko, viewing_point_en, thumbnail_path, congestion_area, "
                "tour_id_ko, tour_type_id_ko, tour_id_en, tour_type_id_en, odii_story_ko, odii_story_en) "
                "VALUES (:id, :name_ko, :name_en, :area_ko, :area_en, :address, :lat, :lng, :minutes, "
                ":summary_ko, :summary_en, :vp_ko, :vp_en, :thumbnail, :congestion, "
                ":tour_ko, :type_ko, :tour_en, :type_en, :odii_ko, :odii_en)"
            ),
            {
                "id": p["id"], **_loc(p["name"], "name"), **_loc(p.get("area"), "area"), "address": p.get("address"),
                "lat": p["lat"], "lng": p["lng"], "minutes": p["expected_visit_minutes"], **_loc(p.get("summary"), "summary"),
                "vp_ko": (p.get("highlights") or {}).get("ko") or [], "vp_en": (p.get("highlights") or {}).get("en") or [],
                "thumbnail": _path(p.get("thumbnail_url")), "congestion": p.get("congestion_area"),
                "tour_ko": (tour.get("ko") or [None, None])[0], "type_ko": (tour.get("ko") or [None, None])[1],
                "tour_en": (tour.get("en") or [None, None])[0], "type_en": (tour.get("en") or [None, None])[1],
                "odii_ko": odii.get("ko"), "odii_en": odii.get("en"),
            },
        )
        for category_id in p["category_ids"]:
            conn.execute(text("INSERT INTO place_categories VALUES (:p, :c)"), {"p": p["id"], "c": category_id})
        for order, image in enumerate(p.get("images") or []):
            conn.execute(
                text(
                    "INSERT INTO place_images (place_id, blob_path, author, license, license_url, source, sort_order) "
                    "VALUES (:p, :path, :author, :license, :license_url, :source, :order)"
                ),
                {"p": p["id"], "path": _path(image["url"]), "author": image.get("author"), "license": image.get("license"),
                 "license_url": image.get("license_url"), "source": image.get("source"), "order": order},
            )
        for lang, script in (p.get("scripts") or {}).items():
            conn.execute(
                text("INSERT INTO place_scripts (place_id, language, content, audio_path, duration_seconds) "
                     "VALUES (:p, :lang, :content, :audio, :duration)"),
                {"p": p["id"], "lang": lang, "content": script["content"], "audio": _path(script.get("audio_url")),
                 "duration": script.get("duration_seconds")},
            )
        op = p["operating"]
        for lang in LANGS:
            conn.execute(
                text(
                    "INSERT INTO place_operating_info (place_id, language, always_open, open_time, close_time, closed_weekdays, "
                    "opening_hours, closed_days, last_admission, admission_fee, reservation, source_url) "
                    "VALUES (:p, :lang, :always, CAST(:open AS time), CAST(:close AS time), :weekdays, "
                    ":hours, :closed, :last, :fee, :reservation, :url)"
                ),
                {"p": p["id"], "lang": lang, "always": op["always_open"], "open": op.get("open"), "close": op.get("close"),
                 "weekdays": op.get("closed_weekdays") or [], "hours": op["opening_hours"].get(lang),
                 "closed": op["closed_days"].get(lang), "last": op.get("last_admission"),
                 "fee": op["admission_fee"].get(lang), "reservation": op["reservation"].get(lang), "url": op.get("source_url")},
            )
    for c in data["courses"]:
        conn.execute(
            text(
                "INSERT INTO courses (course_id, course_group, title_ko, title_en, subtitle_ko, subtitle_en, "
                "description_ko, description_en, thumbnail_path) "
                "VALUES (:id, :group, :title_ko, :title_en, :subtitle_ko, :subtitle_en, :description_ko, :description_en, :thumb)"
            ),
            {"id": c["id"], "group": c["group"], **_loc(c["title"], "title"), **_loc(c.get("subtitle"), "subtitle"),
             **_loc(c.get("description"), "description"), "thumb": _path(c.get("thumbnail_url"))},
        )
        for order, place_id in enumerate(c["place_ids"], start=1):
            conn.execute(text("INSERT INTO course_items VALUES (:c, :p, :o)"), {"c": c["id"], "p": place_id, "o": order})
        for category_id in c["category_ids"]:
            conn.execute(text("INSERT INTO course_categories VALUES (:c, :cat)"), {"c": c["id"], "cat": category_id})


@pytest.fixture
def loaded(clean_db):
    with clean_db.begin() as conn:  # conftest가 넣은 시험용 장소는 비우고 places.json만 넣는다
        conn.execute(text("TRUNCATE places, categories, courses RESTART IDENTITY CASCADE"))
        insert_reference_data(conn, json.loads(DATA_FILE.read_text(encoding="utf-8")))
    return clean_db


def comparable(place):
    """DB가 정하는 번호는 빼고 비교"""
    return dataclasses.replace(
        place,
        scripts={lang: dataclasses.replace(s, script_id=0) for lang, s in place.scripts.items()},
        images=tuple({k: v for k, v in image.items() if k != "image_id"} for image in place.images),
    )


def test_db_matches_json(loaded):
    from_file, from_db = PlaceRepository.from_file(), PlaceRepository.from_db(loaded)

    assert from_db.list_categories() == from_file.list_categories()
    assert from_db.list_courses() == from_file.list_courses()
    assert [p.id for p in from_db.list_places()] == [p.id for p in from_file.list_places()]
    for expected in from_file.list_places():
        assert comparable(from_db.get_place(expected.id)) == comparable(expected), expected.id


def test_thumbnail_falls_back_to_first_image(loaded):
    with loaded.begin() as conn:
        conn.execute(text("UPDATE places SET thumbnail_path = NULL WHERE place_id = 1"))
    place = PlaceRepository.from_db(loaded).get_place(1)
    assert place.thumbnail_url == place.images[0]["url"]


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
