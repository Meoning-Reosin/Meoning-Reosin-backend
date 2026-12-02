"""장소마다 혼잡도 지역(places.congestion_area)을 좌표로 계산해 채운다.

서울시 실시간 혼잡도는 '주요 121장소' 단위라, 장소마다 어느 지역의 혼잡도를 보여 줄지 정해야 한다.
규칙은 app/places/congestion_areas.py (지역 안이면 그 지역, 겹치면 가장 작은 지역, 밖이면 700m 안의 가장 가까운 지역).

- 기본은 비어 있는 장소만 채운다 (사람이 고친 값을 지우지 않게). --all 이면 모두 다시 계산한다.
- 한 트랜잭션으로 실행하므로 중간에 실패하면 아무것도 저장되지 않는다. 여러 번 실행해도 안전하다.
- 700m 안에 지역이 없는 장소는 비워 둔다 (화면에 "혼잡도를 받아 오지 못했어요"). 목록 끝에 따로 보여 준다.

사용: DATABASE_URL 환경변수를 설정한 뒤 backend 폴더에서
    python scripts/fill_congestion_area.py --dry-run   (끝에서 취소, 결과만 보기)
    python scripts/fill_congestion_area.py             (비어 있는 장소만 저장)
    python scripts/fill_congestion_area.py --all       (모든 장소를 다시 계산해 저장)
"""

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # backend 폴더의 app 패키지를 쓰려고

from sqlalchemy import Connection, create_engine, text  # noqa: E402

from app.core.db import sqlalchemy_url  # noqa: E402
from app.places.congestion_areas import find_area  # noqa: E402


@dataclass(frozen=True)
class Change:
    place_id: int
    name: str
    before: str | None
    after: str | None
    inside: bool  # False면 지역 밖이라 가장 가까운 지역을 붙였거나(after 있음) 못 붙임(after 없음)
    distance_m: float


def fill_congestion_areas(conn: Connection, *, overwrite: bool = False) -> list[Change]:
    """계산하고 값이 바뀌는 장소만 UPDATE한다. 계산한 모든 장소의 결과를 돌려준다 (바뀌지 않은 것 포함)."""
    where = "" if overwrite else "WHERE congestion_area IS NULL OR congestion_area = ''"
    rows = conn.execute(text(f"SELECT place_id, name_ko, lat, lng, congestion_area FROM places {where} ORDER BY place_id"))
    changes = []
    for place_id, name, lat, lng, before in rows.fetchall():
        match = find_area(lat, lng)
        after = match.name if match else None
        if after is not None and after != before:  # 못 찾았을 때는 있던 값을 지우지 않는다
            conn.execute(
                text("UPDATE places SET congestion_area = :area WHERE place_id = :id"), {"area": after, "id": place_id}
            )
        changes.append(
            Change(place_id, name, before, after, match.inside if match else False, match.distance_m if match else -1)
        )
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description="장소 좌표로 혼잡도 지역(congestion_area)을 채운다")
    parser.add_argument("--dry-run", action="store_true", help="저장하지 않고 결과만 본다 (끝에서 취소)")
    parser.add_argument("--all", action="store_true", help="이미 값이 있는 장소도 다시 계산한다")
    args = parser.parse_args()

    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL 환경변수가 없습니다")

    engine = create_engine(sqlalchemy_url(url))
    with engine.connect() as conn:
        changes = fill_congestion_areas(conn, overwrite=args.all)
        for c in changes:
            if c.after is None:
                continue
            how = "안" if c.inside else f"밖 {c.distance_m:.0f}m"
            mark = "  " if c.before == c.after else "→ "
            print(f"{mark}{c.place_id:>4} {c.name}: {c.before or '(비어 있음)'} → {c.after} ({how})")
        missing = [c for c in changes if c.after is None]
        if missing:
            print(f"\n가까운 지역이 없어 비워 둔 장소 {len(missing)}곳 (혼잡도 화면에 '받아 오지 못했어요'):")
            for c in missing:
                print(f"     {c.place_id:>4} {c.name}")
        updated = sum(1 for c in changes if c.after is not None and c.after != c.before)
        print(f"\n계산 {len(changes)}곳, 바뀜 {updated}곳, 비워 둠 {len(missing)}곳")

        if args.dry_run:
            conn.rollback()
            print("시험만 했습니다 (저장하지 않음)")
        else:
            conn.commit()
            print("저장했습니다")
    engine.dispose()


if __name__ == "__main__":
    main()
