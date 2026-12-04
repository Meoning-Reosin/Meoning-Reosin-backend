"""여행 일정 종료일과 달력(월별) 조회 테스트."""

from tests.itineraries.test_itineraries import URL, client_for, env  # noqa: F401  env는 fixture


def make(client, title, travel_date=None, end_date=None):
    body = {"title": title, "travel_date": travel_date, "end_date": end_date}
    return client.post(URL, json={k: v for k, v in body.items() if v is not None})


def test_create_with_end_date(env):
    alice = client_for(env)
    r = make(alice, "부산 여행", "2026-12-20", "2026-12-22")
    assert r.status_code == 201
    assert (r.json()["travel_date"], r.json()["end_date"]) == ("2026-12-20", "2026-12-22")
    assert make(alice, "하루", "2026-12-20").json()["end_date"] is None
    summary = alice.get(URL).json()["items"][-1]
    assert (summary["travel_date"], summary["end_date"]) == ("2026-12-20", "2026-12-22")


def test_end_date_rules(env):
    alice = client_for(env)
    for travel, end in (("2026-12-20", "2026-12-19"), (None, "2026-12-19")):
        r = make(alice, "잘못된 기간", travel, end)
        assert (r.status_code, r.json()["detail"]["code"]) == (400, "INVALID_DATE_RANGE")
    assert make(alice, "같은 날", "2026-12-20", "2026-12-20").status_code == 201


def test_update_dates(env):
    alice = client_for(env)
    iid = make(alice, "여행", "2026-12-20").json()["itinerary_id"]

    def patch(body):
        return alice.patch(f"{URL}/{iid}", json=body)

    assert patch({"end_date": "2026-12-23"}).json()["end_date"] == "2026-12-23"
    r = patch({"travel_date": "2026-12-24"})  # 종료일보다 뒤로 옮기면 오류
    assert (r.status_code, r.json()["detail"]["code"]) == (400, "INVALID_DATE_RANGE")
    body = patch({"travel_date": "2026-12-21", "end_date": "2026-12-25"}).json()
    assert (body["travel_date"], body["end_date"]) == ("2026-12-21", "2026-12-25")
    assert patch({"end_date": None}).json()["end_date"] is None  # 하루짜리로
    patch({"end_date": "2026-12-22"})
    body = patch({"travel_date": None}).json()  # 날짜를 지우면 종료일도
    assert (body["travel_date"], body["end_date"]) == (None, None)
    assert patch({"title": "제목만"}).status_code == 200


def test_month_filter_returns_overlapping_trips_by_date(env):
    alice = client_for(env)
    nov_dec = make(alice, "11월 말~12월 초", "2026-11-29", "2026-12-02").json()["itinerary_id"]
    late = make(alice, "12월 말", "2026-12-30").json()["itinerary_id"]
    dec_jan = make(alice, "12월 31일~1월 2일", "2026-12-31", "2027-01-02").json()["itinerary_id"]
    make(alice, "11월", "2026-11-10")
    make(alice, "날짜 없음")

    def ids(month):
        r = alice.get(URL, params={"month": month})
        assert r.status_code == 200
        return [i["itinerary_id"] for i in r.json()["items"]]

    assert ids("2026-12") == [nov_dec, late, dec_jan]
    assert ids("2027-01") == [dec_jan]
    assert ids("2026-02") == []
    assert len(alice.get(URL).json()["items"]) == 5  # month 없으면 전부
    assert alice.get(URL, params={"month": "2026-13"}).status_code == 422
