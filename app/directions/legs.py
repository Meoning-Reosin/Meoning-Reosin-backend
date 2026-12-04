"""장소와 장소 사이 걷는 거리·시간 (일정, 추천 코스, 공개 코스, 전체 코스 목록이 함께 쓴다).

모든 화면의 도보 숫자를 하나로 맞추려고 만든 곳이다 (12/4 회의: 도보는 TMAP 하나로 통일).
- TMAP 보행자 경로를 받으면 그 값(source="tmap"). 지도 화면의 /routes/walk와 같은 값이다.
- 키가 없거나 실패하면 직선거리 어림값(source="estimate"): 거리 = 직선 × 1.3, 시간 = 시속 약 4km.
- 도보가 LONG_WALK_MINUTES분 이상이면 transit_recommended=True. 화면은 "대중교통 추천"과 지도 앱 링크를 보여 준다.

장소 쌍마다 TMAP 값을 서버 메모리에 기억한다. 장소 쌍은 정해진 몇백 가지라 금방 다 채워지고 TMAP 한도도 아낀다.
- 상세 화면(wait=True): 모르는 구간은 그 자리에서 TMAP을 부른다.
- 목록 화면(wait=False): 코스가 많아 그 자리에서 다 부르면 느리므로, 모르는 구간은 어림값으로 답하고
  뒤에서(스레드) TMAP을 불러 둔다. 다음 요청부터는 TMAP 값이 나온다.
"""

import logging
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from app.core.geo import DETOUR_FACTOR, distance_m, walk_minutes
from app.external.deps import get_tmap_api
from app.external.tmap import MAX_STRAIGHT_M, TmapApi
from app.places.repository import Place

logger = logging.getLogger(__name__)

LONG_WALK_MINUTES = 20  # 이보다 오래 걸으면 대중교통을 권한다 (도보 20분 ≈ 1.3km)
BACKGROUND_WORKERS = 1  # 목록 화면에서 미리 불러 둘 때 동시에 부르는 수. TMAP 무료는 초당 호출 제한이 있어 하나씩 부른다

Source = Literal["tmap", "estimate"]


@dataclass(frozen=True)
class WalkLeg:
    distance_m: int  # 걷는 거리
    walk_minutes: int
    source: Source
    transit_recommended: bool


def estimate_leg(a: Place, b: Place) -> WalkLeg:
    straight = distance_m(a.lat, a.lng, b.lat, b.lng)
    minutes = walk_minutes(straight)
    return WalkLeg(round(straight * DETOUR_FACTOR), minutes, "estimate", minutes >= LONG_WALK_MINUTES)


def route_source(legs: Sequence[WalkLeg]) -> Source:
    """구간이 모두 TMAP이면 tmap, 하나라도 어림값이면 estimate (장소가 하나뿐이면 tmap: 걸을 구간이 없음)."""
    return "tmap" if all(leg.source == "tmap" for leg in legs) else "estimate"


class LegFinder:
    def __init__(self, tmap: TmapApi | None = None) -> None:
        self.tmap = tmap
        self._known: dict[tuple[int, int], WalkLeg] = {}  # TMAP에서 받은 구간만 기억 (어림값은 다시 시도)
        self._pending: set[tuple[int, int]] = set()
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None

    @property
    def enabled(self) -> bool:
        return self.tmap is not None and self.tmap.enabled

    def leg(self, a: Place, b: Place, *, wait: bool = True) -> WalkLeg:
        key = (a.id, b.id)
        known = self._known.get(key)
        if known is not None:
            return known
        if not self.enabled or not 0 < distance_m(a.lat, a.lng, b.lat, b.lng) <= MAX_STRAIGHT_M:
            return estimate_leg(a, b)
        if wait:
            return self._fetch(a, b) or estimate_leg(a, b)
        self._fetch_later(a, b)
        return estimate_leg(a, b)

    def route(self, places: Sequence[Place], *, wait: bool = True) -> list[WalkLeg]:
        """방문 순서대로 장소 사이 구간들 (장소 n곳이면 n-1개)."""
        return [self.leg(a, b, wait=wait) for a, b in zip(places, places[1:])]

    # ------------------------------------------------------------------
    def _fetch(self, a: Place, b: Place) -> WalkLeg | None:
        found = self.tmap.walk((a.lat, a.lng), (b.lat, b.lng), a.name.get("ko", ""), b.name.get("ko", ""))
        if found is None:
            return None
        minutes = max(1, -(-found.seconds // 60))  # 올림
        leg = WalkLeg(found.distance_m, minutes, "tmap", minutes >= LONG_WALK_MINUTES)
        self._known[(a.id, b.id)] = leg
        return leg

    def _fetch_later(self, a: Place, b: Place) -> None:
        key = (a.id, b.id)
        with self._lock:
            if key in self._pending:
                return
            self._pending.add(key)
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=BACKGROUND_WORKERS, thread_name_prefix="tmap-legs")
        self._pool.submit(self._fetch_and_forget, a, b)

    def _fetch_and_forget(self, a: Place, b: Place) -> None:
        try:
            self._fetch(a, b)
        except Exception as e:  # 뒤에서 도는 일이라 오류가 요청을 막지 않게 로그만 남긴다
            logger.warning("TMAP 구간을 미리 받지 못했습니다 (%s → %s): %s", a.id, b.id, e)
        finally:
            with self._lock:
                self._pending.discard((a.id, b.id))


@lru_cache
def get_leg_finder() -> LegFinder:
    """서버에 하나만 둔다 (기억해 둔 구간을 모든 요청이 같이 쓴다). 테스트에서는 dependency_overrides로 바꿔 끼운다."""
    return LegFinder(get_tmap_api())
