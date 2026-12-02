"""scripts/fill_congestion_area.py: DB의 places.congestion_area를 좌표로 채우기. TEST_DATABASE_URL이 있을 때만 돈다."""

import importlib.util
from pathlib import Path

from sqlalchemy import text

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fill_congestion_area.py"
_spec = importlib.util.spec_from_file_location("fill_congestion_area", _SCRIPT)
fill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fill)


def set_place(conn, place_id, lat, lng, area=None):
    conn.execute(
        text("UPDATE places SET lat = :lat, lng = :lng, congestion_area = :area WHERE place_id = :id"),
        {"lat": lat, "lng": lng, "area": area, "id": place_id},
    )


def areas(engine):
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT place_id, congestion_area FROM places WHERE place_id <= 4")).fetchall())


def test_fills_only_empty_places_by_default(clean_db):
    with clean_db.begin() as conn:
        set_place(conn, 1, 37.5733, 126.9839)  # 우정총국 → 인사동
        set_place(conn, 2, 37.5684, 126.9713)  # 구 러시아공사관 터 → 덕수궁길·정동길 (밖, 가까움)
        set_place(conn, 3, 37.576, 126.9769, "광화문·덕수궁")  # 사람이 넣은 값은 그대로
        set_place(conn, 4, 37.4979, 127.3000)  # 서울 밖 → 비워 둠
        conn.execute(text("DELETE FROM places WHERE place_id > 4"))

    with clean_db.begin() as conn:
        changes = fill.fill_congestion_areas(conn)

    assert {c.place_id for c in changes} == {1, 2, 4}  # 3은 값이 있어 계산하지 않음
    assert areas(clean_db) == {1: "인사동", 2: "덕수궁길·정동길", 3: "광화문·덕수궁", 4: None}
    near = next(c for c in changes if c.place_id == 2)
    assert near.inside is False and near.distance_m > 0


def test_all_recomputes_but_never_clears(clean_db):
    with clean_db.begin() as conn:
        set_place(conn, 1, 37.576, 126.9769, "광화문·덕수궁")  # 다시 계산하면 경복궁
        set_place(conn, 2, 37.4979, 127.3000, "손으로 넣은 값")  # 못 찾아도 지우지 않음
        conn.execute(text("DELETE FROM places WHERE place_id > 2"))

    with clean_db.begin() as conn:
        changes = fill.fill_congestion_areas(conn, overwrite=True)

    assert [(c.place_id, c.before, c.after) for c in changes] == [
        (1, "광화문·덕수궁", "경복궁"),
        (2, "손으로 넣은 값", None),
    ]
    assert areas(clean_db) == {1: "경복궁", 2: "손으로 넣은 값"}


def test_rerun_changes_nothing(clean_db):
    with clean_db.begin() as conn:
        set_place(conn, 1, 37.5733, 126.9839)
        conn.execute(text("DELETE FROM places WHERE place_id > 1"))
    with clean_db.begin() as conn:
        fill.fill_congestion_areas(conn)
    with clean_db.begin() as conn:
        assert fill.fill_congestion_areas(conn) == []  # 이제 빈 장소가 없음
        again = fill.fill_congestion_areas(conn, overwrite=True)
    assert [(c.before, c.after) for c in again] == [("인사동", "인사동")]
