"""바깥 공공 API 연동 테스트. 진짜 서버는 부르지 않고 httpx.MockTransport로 정해 둔 응답을 돌려준다.

응답 모양은 서울시 샘플 키로 받은 실제 응답(실시간 인구, 문화행사)과 공공데이터포털 문서의 모양을 따랐다.
"""

from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from app.events.service import EventService
from app.external import deps
from app.external.base import TTLCache, clean_text, normalize_key, same_name
from app.external.odii import OdiiApi
from app.external.seoul import SeoulOpenApi
from app.external.tour import TourApi
from app.main import app

PLACES = "/api/v1/places"


def fake_http(handler):
    """handler(request) → httpx.Response. 몇 번 불렸는지 calls에 센다."""
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(wrapped))
    client.calls = calls
    return client


def citydata(level="보통", area="덕수궁길·정동길"):
    return {
        "SeoulRtd.citydata_ppltn": [
            {"AREA_NM": area, "AREA_CD": "POI000", "AREA_CONGEST_LVL": level, "AREA_CONGEST_MSG": "안내 문구", "PPLTN_TIME": "2026-11-29 17:25"}
        ]
    }


def event_row(title, start, end, district="종로구"):
    return {
        "TITLE": title,
        "CODENAME": "전시/미술",
        "GUNAME": district,
        "PLACE": "어딘가",
        "STRTDATE": f"{start} 00:00:00.0",
        "END_DATE": f"{end} 00:00:00.0",
        "MAIN_IMG": "https://img",
        "HMPG_ADDR": "https://culture.seoul.go.kr/x",
        "IS_FREE": "무료",
        "LAT": "37.5",
        "LOT": "126.9",
    }


def data_go(items):
    return {"response": {"header": {"resultCode": "0000"}, "body": {"items": {"item": items} if items else ""}}}


# ---------------------------------------------------------------- 공통 도우미


def test_helpers():
    assert clean_text("09:00~18:00<br>입장 마감 17:00<br />&amp; 휴관") == "09:00~18:00\n입장 마감 17:00\n& 휴관"
    assert clean_text("  ") is None
    assert normalize_key("abc%2Bdef%3D%3D") == "abc+def=="
    assert normalize_key("abc+def==") == "abc+def=="
    assert same_name("구 러시아공사관 터", "구러시아공사관")
    assert not same_name("환구단", "독립문")


def test_ttl_cache_remembers_and_expires():
    now = [0.0]
    cache = TTLCache(ttl_seconds=10, failure_ttl_seconds=2, clock=lambda: now[0])
    loads = []
    assert cache.get_or_load("a", lambda: loads.append(1) or "v") == "v"
    assert cache.get_or_load("a", lambda: loads.append(1) or "w") == "v"
    now[0] = 11
    assert cache.get_or_load("a", lambda: loads.append(1) or "w") == "w"
    assert len(loads) == 2


# ---------------------------------------------------------------- 서울시


def test_seoul_congestion_and_cache():
    http = fake_http(lambda r: httpx.Response(200, json=citydata("약간 붐빔")))
    seoul = SeoulOpenApi("key", http)
    reading = seoul.congestion("덕수궁길·정동길")
    assert (reading.level, reading.area_name, reading.measured_at.hour) == ("약간 붐빔", "덕수궁길·정동길", 17)
    assert "%EB%8D%95" in str(http.calls[0].url)  # 장소 이름은 주소에 맞게 인코딩
    seoul.congestion("덕수궁길·정동길")
    assert len(http.calls) == 1  # 5분 안에는 다시 부르지 않음


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<RESULT><CODE>ERROR-500</CODE></RESULT>"),  # 키 오류 등은 XML로 옴
        httpx.Response(500),
        httpx.Response(200, json={"RESULT": {"RESULT.CODE": "INFO-200"}}),
        httpx.Response(200, json=citydata(level="이상한 값")),
    ],
)
def test_seoul_congestion_failures_return_none(response):
    assert SeoulOpenApi("key", fake_http(lambda r: response)).congestion("광화문·덕수궁") is None


def test_seoul_connection_error_returns_none():
    def boom(request):
        raise httpx.ConnectTimeout("slow")

    assert SeoulOpenApi("key", fake_http(boom)).congestion("광화문·덕수궁") is None


def test_seoul_without_key_does_not_call():
    http = fake_http(lambda r: httpx.Response(200, json=citydata()))
    assert SeoulOpenApi("", http).congestion("광화문·덕수궁") is None
    assert SeoulOpenApi("", http).cultural_events() == []
    assert http.calls == []


def test_event_selection():
    rows = [
        event_row("끝난 행사", "2026-10-01", "2026-11-01"),
        event_row("먼 미래", "2027-03-01", "2027-03-02"),
        event_row("강남 진행 중", "2026-11-01", "2026-12-31", district="강남구"),
        event_row("종로 곧 시작", "2026-12-10", "2026-12-20"),
        event_row("중구 진행 중", "2026-11-20", "2026-12-05", district="중구"),
    ]
    http = fake_http(lambda r: httpx.Response(200, json={"culturalEventInfo": {"row": rows}}))
    service = EventService(SeoulOpenApi("key", http), today=lambda: date(2026, 11, 29))
    result = service.list_events(lang="ko", size=10)
    # 끝난 행사·30일 뒤 행사는 빠지고, 우리 구(중구·종로구) 먼저, 그다음 시작일 순
    assert [e.title for e in result.items] == ["중구 진행 중", "종로 곧 시작", "강남 진행 중"]
    assert result.items[0].is_ongoing and not result.items[1].is_ongoing
    assert result.items[0].is_free is True
    assert result.is_available and result.updated_at is not None


# ---------------------------------------------------------------- TourAPI · 오디


def tour_handler(request):
    op = request.url.path.rsplit("/", 1)[-1]
    if op == "searchKeyword2":
        return httpx.Response(200, json=data_go([
            {"title": "환구단 주차장", "contentid": "999", "contenttypeid": "25"},
            {"title": "환구단", "contentid": "126508", "contenttypeid": "12"},
        ]))
    if op == "detailIntro2":
        assert request.url.params["contentId"] in ("126508", "250299")  # 250299 = places.json에 적어 둔 환구단 번호
        return httpx.Response(200, json=data_go({"usetime": "상시 개방<br>", "restdate": "연중무휴"}))
    return httpx.Response(404)


def test_tour_operating_info():
    http = fake_http(tour_handler)
    tour = TourApi("key%2B", http)
    info = tour.operating_info("환구단", "ko")
    # "환구단 주차장"이 먼저 와도 이름이 똑같은 관광지 "환구단"(126508)을 고른다 (detailIntro2에서 확인)
    assert info.opening_hours == "상시 개방"
    assert http.calls[0].url.params["serviceKey"] == "key+"  # Encoding 키를 넣어도 한 번만 인코딩
    assert http.calls[0].url.params["_type"] == "json"


def test_tour_pinned_content_id():
    http = fake_http(tour_handler)
    info = TourApi("key", http).operating_info("환구단", "ko", pinned=("126508", "12"))
    assert (info.opening_hours, info.closed_days, info.admission_fee) == ("상시 개방", "연중무휴", None)
    assert [c.url.path.rsplit("/", 1)[-1] for c in http.calls] == ["detailIntro2"]  # 번호가 있으면 검색하지 않음


def test_tour_search_uses_seoul_region_code():
    http = fake_http(tour_handler)
    TourApi("key", http).find_content("환구단")
    assert http.calls[0].url.params["lDongRegnCd"] == "11"  # areaCode는 KorService2에서 비어 있어서 쓰지 않음


def test_tour_placeholder_text_is_ignored():
    body = data_go({"usetime": "※ 자세한 사항은 전화 문의 요망", "restdate": "※ 자세한 사항은 전화 문의 요망"})
    http = fake_http(lambda r: httpx.Response(200, json=body))
    assert TourApi("key", http).operating_info("환구단", pinned=("250299", "12")) is None


def test_tour_key_error_xml_returns_none():
    http = fake_http(lambda r: httpx.Response(200, text="<OpenAPI_ServiceResponse>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</OpenAPI_ServiceResponse>"))
    assert TourApi("key", http).operating_info("환구단") is None


def test_odii_story_prefers_matching_title():
    items = [
        {"title": "서울의 궁궐 이야기", "script": "다른 이야기", "audioUrl": "a.mp3", "playTime": "100"},
        {"title": "환구단, 황제의 제단", "script": "<p>1897년 고종이…</p>", "audioUrl": "b.mp3", "playTime": "154"},
    ]
    http = fake_http(lambda r: httpx.Response(200, json=data_go(items)))
    story = OdiiApi("key", http).story("환구단", "ko")
    assert (story.script, story.audio_url, story.duration_seconds) == ("1897년 고종이…", "b.mp3", 154)
    assert http.calls[0].url.params["langCode"] == "ko"


def test_odii_prefers_story_with_audio():
    items = [
        {"title": "Tapgol Park", "script": "no audio", "audioUrl": ""},
        {"title": "Tapgol Park", "script": "with audio", "audioUrl": "t.mp3"},
    ]
    story = OdiiApi("key", fake_http(lambda r: httpx.Response(200, json=data_go(items)))).story("Tapgol Park", "en")
    assert (story.script, story.audio_url) == ("with audio", "t.mp3")


def test_odii_no_result():
    assert OdiiApi("key", fake_http(lambda r: httpx.Response(200, json=data_go([])))).story("없는 곳") is None


# ---------------------------------------------------------------- API로 확인


@pytest.fixture
def client():
    seoul = SeoulOpenApi("key", fake_http(lambda r: httpx.Response(200, json=citydata("붐빔", "광화문·덕수궁"))))
    tour = TourApi("key", fake_http(tour_handler))
    odii_items = [{"title": "환구단", "script": "오디 대본", "audioUrl": "https://odii/a.mp3", "playTime": "154"}]
    odii = OdiiApi("key", fake_http(lambda r: httpx.Response(200, json=data_go(odii_items))))
    app.dependency_overrides[deps.get_seoul_api] = lambda: seoul
    app.dependency_overrides[deps.get_tour_api] = lambda: tour
    app.dependency_overrides[deps.get_odii_api] = lambda: odii
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_congestion_api(client):
    body = client.get(f"{PLACES}/1/congestion").json()
    assert (body["level"], body["level_code"], body["is_available"]) == ("붐빔", "crowded", True)
    assert body["area_name"] == "광화문·덕수궁"
    assert body["change_vs_yesterday_percent"] is None
    en = client.get(f"{PLACES}/1/congestion", headers={"Accept-Language": "en"}).json()
    assert en["message"] is None and en["source"] == "Seoul real-time city data"
    assert client.get(f"{PLACES}/999/congestion").status_code == 404


def test_congestion_api_without_key():
    body = TestClient(app).get(f"{PLACES}/1/congestion").json()  # conftest가 키 없는 클라이언트를 끼움
    assert (body["level"], body["is_available"], body["area_name"]) == (None, False, "광화문·덕수궁")


def test_operating_info_uses_tour_api(client):
    body = client.get(f"{PLACES}/1/operating-info").json()
    assert body["source"] == "한국관광공사 TourAPI"
    assert body["updated_at"] is not None
    assert body["closed_days"] == "연중무휴"


def test_operating_info_falls_back_without_key():
    body = TestClient(app).get(f"{PLACES}/1/operating-info").json()
    assert body["source"] is None and body["opening_hours"]


def test_script_uses_odii(client):
    body = client.get(f"{PLACES}/1/script").json()
    assert (body["source"], body["content"], body["audio_url"], body["duration_seconds"]) == (
        "odii",
        "오디 대본",
        "https://odii/a.mp3",
        154,
    )


def test_recommendation_cards_get_congestion(client):
    items = client.get(f"{PLACES}/1/recommendations").json()["items"]
    assert items and all(i["congestion"] == "붐빔" for i in items)
    assert client.get(f"{PLACES}/1/relations/6").json()["visit_info"]["congestion"] == "붐빔"


def test_events_api_without_key():
    body = TestClient(app).get("/api/v1/events").json()
    assert body == {"items": [], "source": "서울시 문화행사 정보", "updated_at": None, "is_available": False}
