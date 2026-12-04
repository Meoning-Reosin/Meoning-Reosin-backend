"""코스 대표 사진: 일정에 담긴 장소 중 하나를 골라 그 장소 사진을 대표로 쓴다

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

사진을 새로 올리지 않고 장소를 고른다 (비워 두면 첫 장소 사진).
칸을 더하기만 해서 지금 돌고 있는 코드에는 영향이 없다.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE itineraries ADD COLUMN thumbnail_place_id integer "
        "REFERENCES places (place_id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE itineraries DROP COLUMN thumbnail_place_id")
