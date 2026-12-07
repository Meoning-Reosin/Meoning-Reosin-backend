"""TMAP 한도 아끼기 (app/external/tmap.py, walk_store.py, 12/7).

- 받은 길은 DB(walk_paths)에 두고, DB에 있으면 TMAP을 부르지 않는다 (배포·재시작 뒤에도)
- 사용자 현재 위치처럼 매번 다른 좌표는 DB에 넣지 않는다 (persist=False)
- 하루 한도 초과(429 QUOTA)면 한국 시간 자정까지, 다른 429는 1분 동안 부르지 않는다
- 실패는 1시간 기억한다
"""

from datetime import datetime

import httpx

from app.external.tmap import FAILURE_TTL_SECONDS, KST, RATE_LIMIT_PAUSE_SECONDS, TmapApi, seconds_until_kst_midnight
from app.external.walk_store import MemoryWalkStore
from tests.directions.test_directions import tmap_response

A, B, C = (37.5658, 126.9750), (37.5662, 126.9770), (37.5700, 126.9800)
QUOTA = {"error": {"id": "429", "category": "gw", "code": "QUOTA_EXCEEDED", "message": "Daily quota exceeded"}}
RATE = {"error": {"id": "429", "category": "gw", "code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests"}}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(handler, store=None, clock=None):
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    api = TmapApi("k", http=httpx.Client(transport=httpx.MockTransport(wrapped)), store=store, clock=clock or Clock())
    return api, calls


def ok(_request):
    return httpx.Response(200, json=tmap_response())


def test_saved_path_is_used_without_calling_tmap():
    store = MemoryWalkStore()
    first, calls = make(ok, store)
    found = first.walk(A, B)
    assert found.distance_m == 850 and len(calls) == 1
    assert len(store.rows) == 1

    # 배포·재시작 = 메모리가 빈 새 TmapApi. DB에 있으니 TMAP을 부르지 않는다
    second, calls2 = make(ok, store)
    again = second.walk(A, B)
    assert again == found and calls2 == []


def test_current_location_is_not_saved():
    store = MemoryWalkStore()
    api, calls = make(ok, store)
    assert api.walk(A, B, persist=False) is not None
    assert store.rows == {} and len(calls) == 1


def test_daily_quota_pauses_until_kst_midnight():
    clock = Clock()
    api, calls = make(lambda r: httpx.Response(429, json=QUOTA), clock=clock)
    assert api.walk(A, B) is None and len(calls) == 1
    assert api.paused
    assert api.walk(B, C) is None and len(calls) == 1  # 다른 구간도 부르지 않음

    clock.now += seconds_until_kst_midnight() + 1  # 자정이 지나면 다시 부름
    assert not api.paused
    api.walk(C, A)
    assert len(calls) == 2


def test_other_429_pauses_one_minute():
    clock = Clock()
    api, calls = make(lambda r: httpx.Response(429, json=RATE), clock=clock)
    api.walk(A, B)
    assert api.paused
    clock.now += RATE_LIMIT_PAUSE_SECONDS + 1
    assert not api.paused
    api.walk(B, C)
    assert len(calls) == 2


def test_saved_path_still_served_while_paused():
    store = MemoryWalkStore()
    store.put(((37.5658, 126.975), (37.5662, 126.977)), 850, 660, ((37.5658, 126.975), (37.5662, 126.977)))
    api, calls = make(lambda r: httpx.Response(429, json=QUOTA), store)
    api.walk(B, C)  # 한도 초과 → 멈춤
    assert api.walk(A, B).distance_m == 850 and len(calls) == 1  # 저장된 길은 그대로 나온다


def test_failure_is_remembered_for_an_hour():
    clock = Clock()
    api, calls = make(lambda r: httpx.Response(500), clock=clock)
    api.walk(A, B)
    clock.now += FAILURE_TTL_SECONDS - 1
    api.walk(A, B)
    assert len(calls) == 1
    clock.now += 2
    api.walk(A, B)
    assert len(calls) == 2


def test_seconds_until_kst_midnight():
    assert seconds_until_kst_midnight(datetime(2026, 12, 7, 23, 0, tzinfo=KST)) == 3600
    assert seconds_until_kst_midnight(datetime(2026, 12, 7, 0, 0, tzinfo=KST)) == 24 * 3600
