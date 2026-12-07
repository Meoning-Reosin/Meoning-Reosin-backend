"""TMAP 걷는 길 기억: walk_paths

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07

TMAP 보행자 경로 무료 한도(하루 1,000건)를 매일 넘었다. 받은 길을 서버 메모리에만 두어서 배포·재시작·서버 대수만큼
같은 길을 다시 물었기 때문이다. 한 번 받은 장소 사이 길을 여기에 두고 다시 묻지 않는다 (app/external/walk_store.py).
좌표는 소수 넷째 자리(≈10m)로 반올림해 10,000을 곱한 정수로 둔다 (실수 비교 오차 없이 같은 길을 찾으려고).
장소 번호가 아니라 좌표로 찾아서 외래 키는 없다. 테이블을 새로 만들기만 해서 지금 돌고 있는 코드에는 영향이 없다.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE walk_paths (
            start_lat_e4 integer NOT NULL,
            start_lng_e4 integer NOT NULL,
            end_lat_e4 integer NOT NULL,
            end_lng_e4 integer NOT NULL,
            distance_m integer NOT NULL CHECK (distance_m >= 0),
            seconds integer NOT NULL CHECK (seconds >= 0),
            path jsonb NOT NULL,
            fetched_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (start_lat_e4, start_lng_e4, end_lat_e4, end_lng_e4)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE walk_paths")
