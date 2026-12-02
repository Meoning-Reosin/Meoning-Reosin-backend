"""기준 데이터(카테고리·장소·해설·코스)를 places.json에서 DB로 넣는다 (시드).

- 같은 번호는 갱신하므로 여러 번 실행해도 안전하다.
- 한 트랜잭션으로 실행하므로 중간에 실패하면 아무것도 저장되지 않는다.
- 장소를 지우고 다시 넣지 않는다 (벡터·태그가 함께 지워지므로).
- thumbnail_path는 비어 있을 때만 채운다. 해설의 title·source·audio_path는 건드리지 않는다 (나중에 채운 값을 지우지 않게).
- 영업 정보(place_operating_info)는 언어별로 갱신한다. 사진(place_images)은 같은 경로가 없을 때만 넣는다.
- 사진 경로는 "/api/v1/media/" 뒤 부분만 저장한다 (예: "places/1.jpg"). 백엔드가 주소로 바꾼다.

사용: DATABASE_URL 환경변수를 설정한 뒤
    python scripts/seed_reference_data.py --dry-run   (끝에서 취소, 시험만)
    python scripts/seed_reference_data.py             (저장)
"""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

DATA_FILE = Path(__file__).resolve().parent.parent / "app" / "places" / "data" / "places.json"

UPSERT_CATEGORY = """
INSERT INTO categories (category_id, category_group, axis_id, name_ko, name_en, description_ko, description_en)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (category_id) DO UPDATE SET
    category_group = EXCLUDED.category_group,
    axis_id = EXCLUDED.axis_id,
    name_ko = EXCLUDED.name_ko,
    name_en = EXCLUDED.name_en,
    description_ko = EXCLUDED.description_ko,
    description_en = EXCLUDED.description_en
"""

UPSERT_PLACE = """
INSERT INTO places (
    place_id, name_ko, name_en, area_ko, area_en, address, lat, lng, expected_visit_minutes,
    summary_ko, summary_en, viewing_point_ko, viewing_point_en, congestion_area,
    tour_id_ko, tour_type_id_ko, tour_id_en, tour_type_id_en, odii_story_ko, odii_story_en
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (place_id) DO UPDATE SET
    name_ko = EXCLUDED.name_ko,
    name_en = EXCLUDED.name_en,
    area_ko = EXCLUDED.area_ko,
    area_en = EXCLUDED.area_en,
    address = EXCLUDED.address,
    lat = EXCLUDED.lat,
    lng = EXCLUDED.lng,
    expected_visit_minutes = EXCLUDED.expected_visit_minutes,
    summary_ko = EXCLUDED.summary_ko,
    summary_en = EXCLUDED.summary_en,
    viewing_point_ko = EXCLUDED.viewing_point_ko,
    viewing_point_en = EXCLUDED.viewing_point_en,
    congestion_area = EXCLUDED.congestion_area,
    tour_id_ko = EXCLUDED.tour_id_ko,
    tour_type_id_ko = EXCLUDED.tour_type_id_ko,
    tour_id_en = EXCLUDED.tour_id_en,
    tour_type_id_en = EXCLUDED.tour_type_id_en,
    odii_story_ko = EXCLUDED.odii_story_ko,
    odii_story_en = EXCLUDED.odii_story_en,
    updated_at = now()
"""

UPSERT_SCRIPT = """
INSERT INTO place_scripts (place_id, language, content)
VALUES (%s, %s, %s)
ON CONFLICT (place_id, language) DO UPDATE SET content = EXCLUDED.content
"""

UPSERT_OPERATING = """
INSERT INTO place_operating_info (
    place_id, language, always_open, open_time, close_time, closed_weekdays,
    opening_hours, closed_days, last_admission, admission_fee, reservation, source_url
)
VALUES (%s, %s, %s, %s::time, %s::time, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (place_id, language) DO UPDATE SET
    always_open = EXCLUDED.always_open,
    open_time = EXCLUDED.open_time,
    close_time = EXCLUDED.close_time,
    closed_weekdays = EXCLUDED.closed_weekdays,
    opening_hours = EXCLUDED.opening_hours,
    closed_days = EXCLUDED.closed_days,
    last_admission = EXCLUDED.last_admission,
    admission_fee = EXCLUDED.admission_fee,
    reservation = EXCLUDED.reservation,
    source_url = EXCLUDED.source_url,
    fetched_at = now()
"""

INSERT_IMAGE = """
INSERT INTO place_images (place_id, blob_path, author, license, license_url, source, sort_order)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (blob_path) DO NOTHING
"""

UPSERT_COURSE = """
INSERT INTO courses (
    course_id, course_group, title_ko, title_en, subtitle_ko, subtitle_en, description_ko, description_en
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (course_id) DO UPDATE SET
    course_group = EXCLUDED.course_group,
    title_ko = EXCLUDED.title_ko,
    title_en = EXCLUDED.title_en,
    subtitle_ko = EXCLUDED.subtitle_ko,
    subtitle_en = EXCLUDED.subtitle_en,
    description_ko = EXCLUDED.description_ko,
    description_en = EXCLUDED.description_en
"""

COUNT_TABLES = (
    "axes",
    "categories",
    "places",
    "place_categories",
    "place_scripts",
    "place_operating_info",
    "place_images",
    "courses",
    "course_items",
    "course_categories",
)


def pick(values, lang):
    """{"ko": ..., "en": ...} 에서 언어별 값. 없으면 None"""
    return (values or {}).get(lang)


def tour_pair(tour, lang):
    """{"ko": ["콘텐츠 번호", "콘텐츠 종류"]} → (번호, 종류). 없으면 (None, None)"""
    value = (tour or {}).get(lang)
    return (value[0], value[1]) if value else (None, None)


MEDIA_PREFIX = "/api/v1/media/"


def media_path(url):
    """"/api/v1/media/places/1.jpg" → "places/1.jpg". 다른 주소(전체 주소 등)는 그대로"""
    if not url:
        return None
    return url[len(MEDIA_PREFIX):] if url.startswith(MEDIA_PREFIX) else url


def seed_categories(conn, categories, axis_ids):
    for c in categories:
        axis_key = c.get("axis")
        if axis_key is not None and axis_key not in axis_ids:
            sys.exit(f"axes에 '{axis_key}' 축이 없습니다 (카테고리 {c['id']})")
        conn.execute(
            UPSERT_CATEGORY,
            (
                c["id"],
                c["group"],
                axis_ids.get(axis_key) if axis_key else None,
                pick(c["name"], "ko"),
                pick(c["name"], "en"),
                pick(c.get("description"), "ko"),
                pick(c.get("description"), "en"),
            ),
        )


def seed_places(conn, places):
    for p in places:
        tour_ko, type_ko = tour_pair(p.get("tour"), "ko")
        tour_en, type_en = tour_pair(p.get("tour"), "en")
        conn.execute(
            UPSERT_PLACE,
            (
                p["id"],
                pick(p["name"], "ko"),
                pick(p["name"], "en"),
                pick(p.get("area"), "ko"),
                pick(p.get("area"), "en"),
                p.get("address"),
                p["lat"],
                p["lng"],
                p["expected_visit_minutes"],
                pick(p.get("summary"), "ko"),
                pick(p.get("summary"), "en"),
                pick(p.get("highlights"), "ko") or [],
                pick(p.get("highlights"), "en") or [],
                p.get("congestion_area"),
                tour_ko,
                type_ko,
                tour_en,
                type_en,
                pick(p.get("odii"), "ko"),
                pick(p.get("odii"), "en"),
            ),
        )

    place_ids = [p["id"] for p in places]
    conn.execute("DELETE FROM place_categories WHERE place_id = ANY(%s)", (place_ids,))
    for p in places:
        for category_id in p.get("category_ids", []):
            conn.execute(
                "INSERT INTO place_categories (place_id, category_id) VALUES (%s, %s)",
                (p["id"], category_id),
            )

    for p in places:
        for lang, script in (p.get("scripts") or {}).items():
            conn.execute(UPSERT_SCRIPT, (p["id"], lang, script["content"]))

    for p in places:
        thumbnail = media_path(p.get("thumbnail_url"))
        if thumbnail:
            conn.execute(
                "UPDATE places SET thumbnail_path = %s WHERE place_id = %s AND thumbnail_path IS NULL",
                (thumbnail, p["id"]),
            )
        for order, image in enumerate(p.get("images") or []):
            conn.execute(
                INSERT_IMAGE,
                (p["id"], media_path(image["url"]), image.get("author"), image.get("license"),
                 image.get("license_url"), image.get("source"), order),
            )
        op = p.get("operating")
        if op:
            for lang in ("ko", "en"):
                conn.execute(
                    UPSERT_OPERATING,
                    (
                        p["id"], lang, op["always_open"], op.get("open"), op.get("close"),
                        op.get("closed_weekdays") or [],
                        pick(op.get("opening_hours"), lang), pick(op.get("closed_days"), lang),
                        op.get("last_admission"),
                        pick(op.get("admission_fee"), lang), pick(op.get("reservation"), lang),
                        op.get("source_url"),
                    ),
                )


def seed_courses(conn, courses):
    for c in courses:
        conn.execute(
            UPSERT_COURSE,
            (
                c["id"],
                c["group"],
                pick(c["title"], "ko"),
                pick(c["title"], "en"),
                pick(c.get("subtitle"), "ko"),
                pick(c.get("subtitle"), "en"),
                pick(c.get("description"), "ko"),
                pick(c.get("description"), "en"),
            ),
        )

    for c in courses:
        thumbnail = media_path(c.get("thumbnail_url"))
        if thumbnail:
            conn.execute(
                "UPDATE courses SET thumbnail_path = %s WHERE course_id = %s AND thumbnail_path IS NULL",
                (thumbnail, c["id"]),
            )

    course_ids = [c["id"] for c in courses]
    conn.execute("DELETE FROM course_items WHERE course_id = ANY(%s)", (course_ids,))
    conn.execute("DELETE FROM course_categories WHERE course_id = ANY(%s)", (course_ids,))
    for c in courses:
        for order, place_id in enumerate(c.get("place_ids", []), start=1):
            conn.execute(
                "INSERT INTO course_items (course_id, place_id, item_order) VALUES (%s, %s, %s)",
                (c["id"], place_id, order),
            )
        for category_id in c.get("category_ids", []):
            conn.execute(
                "INSERT INTO course_categories (course_id, category_id) VALUES (%s, %s)",
                (c["id"], category_id),
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="places.json의 기준 데이터를 DB에 넣는다")
    parser.add_argument("--dry-run", action="store_true", help="저장하지 않고 시험만 한다 (끝에서 취소)")
    args = parser.parse_args()

    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL 환경변수가 없습니다")

    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))

    with psycopg.connect(url) as conn:
        axis_ids = dict(conn.execute("SELECT key, axis_id FROM axes").fetchall())
        if not axis_ids:
            sys.exit("axes가 비어 있습니다. 마이그레이션(alembic upgrade head)을 먼저 하세요")

        seed_categories(conn, data["categories"], axis_ids)
        seed_places(conn, data["places"])
        seed_courses(conn, data["courses"])

        for table in COUNT_TABLES:
            count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(f"{table}: {count}")

        if args.dry_run:
            conn.rollback()
            print("시험만 했습니다 (저장하지 않음)")
        else:
            print("저장했습니다")


if __name__ == "__main__":
    main()