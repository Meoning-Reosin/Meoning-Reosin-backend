"""길 찾기 테스트 (API 14, 63). TMAP은 진짜로 부르지 않고 httpx.MockTransport로 정해 둔 응답을 준다."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.external import deps
from app.external.tmap import TmapApi, parse_route
from app.main import app

client = TestClient(app)


def tmap_response(distance=850, seconds=660, start=(126.9750, 37.5658), end=(126.9770, 37.5662)):
    """TMAP 보행자 경로 응답 모양 (좌표는 [경도, 위도])."""
    mid = (126.9760, 37.5665)
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(start)},
             "properties": {"totalDistance": distance, "totalTime": seconds, "pointType": "SP"}},
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(start), list(mid)]},
             "properties": {"distance": 400}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(mid)}, "properties": {"pointType": "GP"}},
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(mid), list(end)]},
             "properties": {"distance": 450}},
        ],
    }


def use_tmap(handler):
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    api = TmapApi("test-tmap-key", http=httpx.Client(transport=httpx.MockTransport(wrapped)))
    app.dependency_overrides[deps.get_tmap_api] = lambda: api
    return calls


def test_parse_route_joins_lines_and_flips_coordinates():
    walk = parse_route(tmap_response())
    assert (walk.distance_m, walk.seconds) == (850, 660)
    assert walk.path == ((37.5658, 126.975), (37.5665, 126.976), (37.5662, 126.977))  # 가운데 점은 한 번만


@pytest.mark.parametrize("data", [None, {}, {"features": []}, {"error": {"code": "INVALID_API_KEY"}}])
def test_parse_route_bad_shapes(data):
    assert parse_route(data) is None


def test_directions_uses_tmap():
    calls = use_tmap(lambda r: httpx.Response(200, json=tmap_response()))
    res = client.get("/api/v1/places/1/directions", params={"lat": 37.5658, "lng": 126.9750})
    assert res.status_code == 200
    body = res.json()
    assert (body["source"], body["distance_m"], body["walk_minutes"], body["mode"]) == ("tmap", 850, 11, "walk")
    assert body["path"][0] == [37.5658, 126.975]
    links = body["map_links"]
    assert "kakao" not in links  # 12/4: 네이버 지도로 통일
    assert links["naver"].startswith("https://map.naver.com/p/search/")
    assert links["naver_app"].startswith("nmap://route/walk?slat=37.5658&slng=126.975&sname=")
    assert links["naver_transit_app"].startswith("nmap://route/public?")
    assert "appname=" in links["naver_app"]
    sent = json.loads(calls[0].content)
    assert calls[0].headers["appKey"] == "test-tmap-key"
    assert (sent["startY"], sent["startX"], sent["reqCoordType"]) == ("37.5658", "126.975", "WGS84GEO")


def test_directions_falls_back_to_estimate_without_key():
    body = client.get("/api/v1/places/1/directions", params={"lat": 37.5658, "lng": 126.9750}).json()
    assert body["source"] == "estimate"
    assert len(body["path"]) == 2 and body["walk_minutes"] >= 1


def test_directions_falls_back_when_tmap_fails():
    use_tmap(lambda r: httpx.Response(429, json={"error": {"code": "QUOTA_EXCEEDED"}}))
    body = client.get("/api/v1/places/1/directions", params={"lat": 37.5658, "lng": 126.9750}).json()
    assert body["source"] == "estimate"


def test_directions_needs_location_and_real_place():
    assert client.get("/api/v1/places/1/directions").status_code == 422
    res = client.get("/api/v1/places/999/directions", params={"lat": 37.5, "lng": 126.9})
    assert res.status_code == 404 and res.json()["detail"]["code"] == "PLACE_NOT_FOUND"


def test_far_away_location_does_not_call_tmap():
    calls = use_tmap(lambda r: httpx.Response(200, json=tmap_response()))
    body = client.get("/api/v1/places/1/directions", params={"lat": 35.1796, "lng": 129.0756}).json()  # 부산
    assert body["source"] == "estimate" and calls == []


def test_walk_route_legs_and_cache():
    calls = use_tmap(lambda r: httpx.Response(200, json=tmap_response()))
    first = client.get("/api/v1/routes/walk", params={"place_ids": "1,2,3"}).json()
    assert [(leg["from_place_id"], leg["to_place_id"]) for leg in first["legs"]] == [(1, 2), (2, 3)]
    assert (first["total_distance_m"], first["total_walk_minutes"], first["source"]) == (1700, 22, "tmap")
    client.get("/api/v1/routes/walk", params={"place_ids": "1,2,3"})
    assert len(calls) == 2  # 같은 구간은 다시 부르지 않음


def test_walk_route_mixed_source_when_one_leg_fails():
    responses = iter([httpx.Response(200, json=tmap_response()), httpx.Response(500)])
    use_tmap(lambda r: next(responses))
    body = client.get("/api/v1/routes/walk", params={"place_ids": "1,2,3"}).json()
    assert [leg["source"] for leg in body["legs"]] == ["tmap", "estimate"]
    assert body["source"] == "estimate"


@pytest.mark.parametrize("ids", ["1", "a,b", "1,-2", ",".join(["1"] * 16)])
def test_walk_route_rejects_bad_ids(ids):
    res = client.get("/api/v1/routes/walk", params={"place_ids": ids})
    assert res.status_code == 422 and res.json()["detail"]["code"] == "ROUTE_PLACES_INVALID"


def test_walk_route_unknown_place():
    res = client.get("/api/v1/routes/walk", params={"place_ids": "1,999"})
    assert res.status_code == 404


def test_only_place_to_place_paths_are_saved():
    """장소 사이 길(API 63)은 DB에 기억하고, 현재 위치 → 장소(API 14)는 기억하지 않는다 (TMAP 한도 아끼기)"""
    from app.external.walk_store import MemoryWalkStore

    store = MemoryWalkStore()
    api = TmapApi("k", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=tmap_response()))), store=store)
    app.dependency_overrides[deps.get_tmap_api] = lambda: api
    client.get("/api/v1/places/1/directions", params={"lat": 37.5658, "lng": 126.9750})
    assert store.rows == {}
    client.get("/api/v1/routes/walk", params={"place_ids": "1,2"})
    assert len(store.rows) == 1
