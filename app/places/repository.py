"""관광지 데이터 읽기 (repository 층).

기준 데이터(장소·카테고리·코스)는 서버가 켜질 때 한 번 읽어 메모리에 둔다. 읽는 곳은 두 가지:
- STORAGE=db (배포): DB 테이블만 읽는다. places, place_categories, place_images, place_scripts, place_operating_info,
  categories(+axes), courses, course_items, course_categories. 진짜 데이터는 데이터·인프라 담당이 넣는다.
  화면에 영업 시간·사진이 나오려면 place_operating_info, place_images, thumbnail_path도 채워야 한다.
  데이터를 다시 넣으면 서버를 다시 켜야(새 리비전) 반영된다.
- 기본 (테스트·로컬 개발): app/places/data/places.json. 장소 10개짜리 예시 데이터로, 배포에서는 쓰지 않는다.
DB 줄을 places.json과 같은 모양으로 바꾼 뒤 같은 PlaceRepository에 넣으므로 service와 router는 어느 쪽인지 모른다.
어떤 칸에 무엇을 넣는지는 tests/db/test_place_repository_from_db.py의 insert_reference_data가 보여 준다.

DB 사진 경로(thumbnail_path, place_images.blob_path, place_scripts.audio_path) → 주소:
  "http..."나 "/"로 시작하면 그대로, 아니면 "/api/v1/media/" 뒤에 붙인다 (예: "places/1.jpg").
  Blob으로 옮기면 전체 주소를 넣으면 된다.

이 층의 규칙: 데이터를 꺼내 주기만 한다. 정렬·거르기·계산 같은 판단은 service가 한다.
"""

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, text

from app.core.storage import db_engine

DATA_FILE = Path(__file__).parent / "data" / "places.json"
MEDIA_PREFIX = "/api/v1/media/"
LANGS = ("ko", "en")  # DB에 칸이 있는 언어

# 언어별 글자: {"ko": "...", "en": "..."}
Localized = dict[str, str]


def pick(text: Localized | None, lang: str) -> str | None:
    """고른 언어의 글자를 꺼낸다. 그 언어가 없으면 한국어로."""
    if not text:
        return None
    return text.get(lang) or text.get("ko")


@dataclass(frozen=True)
class Category:
    id: int
    group: str  # history / sns / content / festival
    axis: str | None  # 추천 축: era(시대) / building(건물) / religion(종교). 지역 카테고리는 None (거리순)
    name: Localized
    description: Localized


@dataclass(frozen=True)
class OperatingInfo:
    always_open: bool  # 바깥 유적처럼 언제나 볼 수 있으면 True
    open: str | None  # "09:00" (always_open이면 None)
    close: str | None
    closed_weekdays: tuple[int, ...]  # 쉬는 요일. 월=0 ... 일=6
    opening_hours: Localized  # 화면에 보여줄 문구
    last_admission: str | None
    closed_days: Localized
    admission_fee: Localized
    reservation: Localized
    source_url: str | None


@dataclass(frozen=True)
class Script:
    script_id: int
    content: str
    audio_url: str | None
    duration_seconds: int | None


@dataclass(frozen=True)
class Place:
    id: int
    name: Localized
    area: Localized
    address: str
    lat: float
    lng: float
    category_ids: tuple[int, ...]
    expected_visit_minutes: int
    thumbnail_url: str | None
    images: tuple[dict, ...]  # url, author, license, license_url, source (사진이 오면 채움)
    summary: Localized
    highlights: dict[str, list[str]]
    audio: dict | None  # url, duration_seconds, source
    operating: OperatingInfo
    scripts: dict[str, Script]  # 언어 코드 → 해설 대본 (오디를 못 받을 때 쓰는 임시 대본)
    congestion_area: str | None = None  # 서울시 실시간 도시데이터의 장소 이름 (주요 121장소 중 가장 가까운 곳)
    # 한국관광공사 TourAPI 번호: 언어 → (contentid, contenttypeid). 국문·영문 서비스는 번호가 다르다. 없으면 이름으로 찾는다
    tour_ids: dict[str, tuple[str, str]] = field(default_factory=dict)
    # 오디 검색어: 언어 → 검색어. 오디에 다른 이름으로 올라간 장소만 적는다 (예: 영어 "Dongnimmun Gate"). 없으면 장소 이름
    odii_keywords: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Course:
    id: int
    group: str
    category_ids: tuple[int, ...]
    title: Localized
    subtitle: Localized
    description: Localized
    thumbnail_url: str | None
    place_ids: tuple[int, ...]  # 걷는 순서대로


class PlaceRepository:
    def __init__(self, data: dict) -> None:
        self._categories = {c["id"]: _to_category(c) for c in data["categories"]}
        self._places = {p["id"]: _to_place(p) for p in data["places"]}
        self._courses = {c["id"]: _to_course(c) for c in data["courses"]}

    @classmethod
    def from_file(cls, path: Path = DATA_FILE) -> "PlaceRepository":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def from_db(cls, engine: Engine) -> "PlaceRepository":
        return cls(load_reference_data(engine))

    # --- 장소 ---
    def list_places(self) -> list[Place]:
        return list(self._places.values())

    def get_place(self, place_id: int) -> Place | None:
        return self._places.get(place_id)

    # --- 카테고리 ---
    def list_categories(self) -> list[Category]:
        return list(self._categories.values())

    def get_category(self, category_id: int) -> Category | None:
        return self._categories.get(category_id)

    # --- 코스 ---
    def list_courses(self) -> list[Course]:
        return list(self._courses.values())

    def get_course(self, course_id: int) -> Course | None:
        return self._courses.get(course_id)


@lru_cache
def get_place_repository() -> PlaceRepository:
    """서버가 켜질 때 한 번만 읽는다. STORAGE=db면 DB, 아니면 places.json.
    테스트에서는 dependency_overrides로 바꿔 끼운다."""
    engine = db_engine()
    return PlaceRepository.from_db(engine) if engine is not None else PlaceRepository.from_file()


# --- DB → places.json과 같은 모양 ---
def media_url(path: str | None) -> str | None:
    if not path:
        return None
    return path if path.startswith(("http://", "https://", "/")) else MEDIA_PREFIX + path


def _loc(row, column: str) -> dict[str, str]:
    """name_ko, name_en → {"ko": ..., "en": ...}. 빈 언어는 넣지 않는다 (pick이 한국어로 대신함)."""
    return {lang: row[f"{column}_{lang}"] for lang in LANGS if row[f"{column}_{lang}"]}


def _hhmm(value) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def _rows(conn, sql: str) -> list:
    return list(conn.execute(text(sql)).mappings())


def _group(rows, key: str) -> dict:
    grouped: dict = {}
    for row in rows:
        grouped.setdefault(row[key], []).append(row)
    return grouped


# 영업 정보가 아직 없는 장소: 언제 여는지 모르므로 "닫힘"으로 보이고 문구는 비워 둔다 (관광공사 정보가 오면 그쪽을 씀)
_UNKNOWN_OPERATING = {
    "always_open": False, "open": None, "close": None, "closed_weekdays": [], "opening_hours": {},
    "last_admission": None, "closed_days": {}, "admission_fee": {}, "reservation": {}, "source_url": None,
}


def _operating(rows: list) -> dict:
    if not rows:
        return dict(_UNKNOWN_OPERATING)
    by_lang = {r["language"]: r for r in rows}
    base = by_lang.get("ko") or rows[0]  # 시각·요일은 언어와 상관없으므로 한국어 줄 기준
    return {
        "always_open": base["always_open"],
        "open": _hhmm(base["open_time"]),
        "close": _hhmm(base["close_time"]),
        "closed_weekdays": list(base["closed_weekdays"]),
        "last_admission": base["last_admission"],
        "source_url": base["source_url"],
        **{
            name: {lang: r[name] for lang, r in by_lang.items() if r[name]}
            for name in ("opening_hours", "closed_days", "admission_fee", "reservation")
        },
    }


def load_reference_data(engine: Engine) -> dict:
    with engine.connect() as conn:
        categories = _rows(
            conn,
            "SELECT c.*, a.key AS axis_key FROM categories c LEFT JOIN axes a ON a.axis_id = c.axis_id ORDER BY c.category_id",
        )
        places = _rows(conn, "SELECT * FROM places ORDER BY place_id")
        place_categories = _group(_rows(conn, "SELECT * FROM place_categories ORDER BY place_id, category_id"), "place_id")
        images = _group(
            _rows(conn, "SELECT * FROM place_images WHERE NOT is_reference ORDER BY place_id, sort_order, image_id"), "place_id"
        )
        scripts = _group(_rows(conn, "SELECT * FROM place_scripts ORDER BY place_id, language"), "place_id")
        operating = _group(_rows(conn, "SELECT * FROM place_operating_info ORDER BY place_id, language"), "place_id")
        courses = _rows(conn, "SELECT * FROM courses ORDER BY course_id")
        course_items = _group(_rows(conn, "SELECT * FROM course_items ORDER BY course_id, item_order"), "course_id")
        course_categories = _group(
            _rows(conn, "SELECT * FROM course_categories ORDER BY course_id, category_id"), "course_id"
        )

    def place(row) -> dict:
        pid = row["place_id"]
        place_images = [
            {"image_id": i["image_id"], "url": media_url(i["blob_path"]), "author": i["author"], "license": i["license"],
             "license_url": i["license_url"], "source": i["source"]}
            for i in images.get(pid, [])
        ]
        return {
            "id": pid,
            "name": _loc(row, "name"),
            "area": _loc(row, "area"),
            "address": row["address"] or "",
            "lat": row["lat"],
            "lng": row["lng"],
            "category_ids": [r["category_id"] for r in place_categories.get(pid, [])],
            "expected_visit_minutes": row["expected_visit_minutes"],
            "thumbnail_url": media_url(row["thumbnail_path"]) or (place_images[0]["url"] if place_images else None),
            "images": place_images,
            "summary": _loc(row, "summary"),
            "highlights": {lang: list(row[f"viewing_point_{lang}"]) for lang in LANGS if row[f"viewing_point_{lang}"]},
            "audio": None,  # 장소 음원은 따로 없다. 해설 음원은 scripts의 audio_url
            "operating": _operating(operating.get(pid, [])),
            "scripts": {
                s["language"]: {"script_id": s["script_id"], "content": s["content"], "audio_url": media_url(s["audio_path"]),
                                "duration_seconds": s["duration_seconds"]}
                for s in scripts.get(pid, [])
            },
            "congestion_area": row["congestion_area"],
            "tour": {lang: [row[f"tour_id_{lang}"], row[f"tour_type_id_{lang}"]] for lang in LANGS if row[f"tour_id_{lang}"]},
            "odii": {lang: row[f"odii_story_{lang}"] for lang in LANGS if row[f"odii_story_{lang}"]},
        }

    return {
        "categories": [
            {"id": c["category_id"], "group": c["category_group"], "axis": c["axis_key"], "name": _loc(c, "name"),
             "description": _loc(c, "description")}
            for c in categories
        ],
        "places": [place(p) for p in places],
        "courses": [
            {"id": c["course_id"], "group": c["course_group"],
             "category_ids": [r["category_id"] for r in course_categories.get(c["course_id"], [])],
             "title": _loc(c, "title"), "subtitle": _loc(c, "subtitle"), "description": _loc(c, "description"),
             "thumbnail_url": media_url(c["thumbnail_path"]),
             "place_ids": [r["place_id"] for r in course_items.get(c["course_id"], [])]}
            for c in courses
        ],
    }


# --- JSON → 데이터 클래스 ---
def _to_category(raw: dict) -> Category:
    return Category(
        id=raw["id"], group=raw["group"], axis=raw.get("axis"), name=raw["name"], description=raw["description"]
    )


def _to_place(raw: dict) -> Place:
    op = raw["operating"]
    return Place(
        id=raw["id"],
        name=raw["name"],
        area=raw["area"],
        address=raw["address"],
        lat=raw["lat"],
        lng=raw["lng"],
        category_ids=tuple(raw["category_ids"]),
        expected_visit_minutes=raw["expected_visit_minutes"],
        thumbnail_url=raw.get("thumbnail_url"),
        images=tuple(raw.get("images", [])),
        summary=raw["summary"],
        highlights=raw.get("highlights", {}),
        audio=raw.get("audio"),
        operating=OperatingInfo(
            always_open=op["always_open"],
            open=op.get("open"),
            close=op.get("close"),
            closed_weekdays=tuple(op.get("closed_weekdays", [])),
            opening_hours=op["opening_hours"],
            last_admission=op.get("last_admission"),
            closed_days=op["closed_days"],
            admission_fee=op["admission_fee"],
            reservation=op["reservation"],
            source_url=op.get("source_url"),
        ),
        scripts={lang: Script(**s) for lang, s in raw.get("scripts", {}).items()},
        congestion_area=raw.get("congestion_area"),
        tour_ids={lang: (str(ids[0]), str(ids[1])) for lang, ids in (raw.get("tour") or {}).items()},
        odii_keywords=dict(raw.get("odii") or {}),
    )


def _to_course(raw: dict) -> Course:
    return Course(
        id=raw["id"],
        group=raw["group"],
        category_ids=tuple(raw["category_ids"]),
        title=raw["title"],
        subtitle=raw["subtitle"],
        description=raw["description"],
        thumbnail_url=raw.get("thumbnail_url"),
        place_ids=tuple(raw["place_ids"]),
    )
