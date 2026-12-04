"""맞춤코스 임시 규칙 (12/4 합의: 찜한 장소 + 근처 장소 1~2곳).

AI 파트 명세가 오면 이 파일을 AI 호출로 바꾸고(또는 나란히 두고) service의 engine만 바꾼다.

1. 찜한 장소를 최근 찜한 순으로 최대 MAX_PLACES곳
2. 찜하지 않은 장소 중, 찜한 장소 어느 하나에서 ADD_RADIUS_M 안에 있는 곳을 가까운 순으로 최대 MAX_ADDED곳 더함
   (자리가 MAX_PLACES를 넘으면 더하지 않음)
3. 걷는 순서: 출발점을 하나씩 바꿔 가며 '가장 가까운 곳으로 다음 이동'을 해 보고, 직선 합계가 가장 짧은 순서
   (장소가 8곳 이하라 금방 끝난다)
"""

from collections.abc import Sequence

from app.core.geo import distance_m
from app.places.repository import Place

MAX_PLACES = 8
MAX_ADDED = 2
ADD_RADIUS_M = 1500  # 도보 약 20분 (이보다 멀면 대중교통 추천 구간이 되므로 더하지 않음)


def _d(a: Place, b: Place) -> int:
    return distance_m(a.lat, a.lng, b.lat, b.lng)


def pick_places(bookmarked: Sequence[Place], all_places: Sequence[Place]) -> tuple[list[Place], set[int]]:
    """(코스에 넣을 장소, 더한 장소 번호). 찜이 없으면 ([], set())."""
    chosen = list(bookmarked[:MAX_PLACES])
    if not chosen:
        return [], set()
    chosen_ids = {p.id for p in chosen}
    room = min(MAX_ADDED, MAX_PLACES - len(chosen))
    near = sorted(
        ((min(_d(p, c) for c in chosen), p.id, p) for p in all_places if p.id not in chosen_ids),
        key=lambda x: (x[0], x[1]),
    )
    added = [p for dist, _, p in near if dist <= ADD_RADIUS_M][:room]
    return chosen + added, {p.id for p in added}


def walking_order(places: Sequence[Place]) -> list[Place]:
    if len(places) <= 2:
        return list(places)
    best: tuple[int, list[Place]] | None = None
    for start in places:
        order, rest, total = [start], [p for p in places if p is not start], 0
        while rest:
            nxt = min(rest, key=lambda p: (_d(order[-1], p), p.id))
            total += _d(order[-1], nxt)
            order.append(nxt)
            rest.remove(nxt)
        if best is None or total < best[0]:
            best = (total, order)
    return best[1]
