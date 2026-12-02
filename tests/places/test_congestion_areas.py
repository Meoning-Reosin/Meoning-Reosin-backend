"""좌표 → 혼잡도 지역(congestion_area) 계산. 서울시 121장소 경계 파일로 판단한다."""

import json
from pathlib import Path

import pytest

from app.places.congestion_areas import MAX_DISTANCE_M, find_area, load_areas


def test_all_121_areas_loaded():
    areas = load_areas()
    assert len(areas) == 121
    assert len({a.name for a in areas}) == 121
    assert all(a.area_m2 > 0 for a in areas)
    assert "광화문·덕수궁" in {a.name for a in areas}


@pytest.mark.parametrize(
    ("lat", "lng", "expected"),
    [
        (37.576, 126.9769, "경복궁"),  # 광화문: 경복궁·광화문·덕수궁 둘 다 안 → 더 작은 경복궁
        (37.5733, 126.9839, "인사동"),  # 우정총국
        (37.5655, 126.9733, "덕수궁길·정동길"),  # 배재학당 역사박물관
        (37.5723, 126.9596, "서대문독립공원"),  # 독립문
    ],
)
def test_inside_an_area(lat, lng, expected):
    match = find_area(lat, lng)
    assert (match.name, match.inside, match.distance_m) == (expected, True, 0.0)


def test_outside_but_near_picks_nearest_area():
    match = find_area(37.5684, 126.9713)  # 구 러시아공사관 터: 덕수궁길·정동길 경계에서 약 40m 밖
    assert match.name == "덕수궁길·정동길"
    assert match.inside is False
    assert 0 < match.distance_m <= MAX_DISTANCE_M


def test_far_from_every_area_is_none():
    assert find_area(37.4979, 127.3000) is None  # 서울 밖 (경기 광주 쪽)
    assert find_area(37.5684, 126.9713, max_distance_m=10) is None  # 가까운 지역도 허용 거리보다 멀면 None


def test_every_sample_place_gets_an_area():
    """places.json(시험용) 장소 10곳은 모두 지역이 정해진다."""
    data = json.loads((Path(__file__).resolve().parents[2] / "app/places/data/places.json").read_text(encoding="utf-8"))
    names = {a.name for a in load_areas()}
    for place in data["places"]:
        match = find_area(place["lat"], place["lng"])
        assert match is not None and match.name in names, place["name"]
