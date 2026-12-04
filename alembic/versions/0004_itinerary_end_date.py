"""여행 일정 종료일 (여러 날 일정: 기간만 표시, 장소를 날짜별로 나누지는 않음)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04

칸을 더하기만 해서 지금 돌고 있는 코드에는 영향이 없다 (새 코드 배포 전에 먼저 적용해도 됨).
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE itineraries ADD COLUMN end_date date")
    op.execute(
        "ALTER TABLE itineraries ADD CONSTRAINT ck_itineraries_end_date "
        "CHECK (end_date IS NULL OR (travel_date IS NOT NULL AND end_date >= travel_date))"
    )
    # 달력(월별 조회): 날짜가 있는 일정만
    op.execute("CREATE INDEX ix_itineraries_owner_dates ON itineraries (owner_id, travel_date, end_date)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_itineraries_owner_dates")
    op.execute("ALTER TABLE itineraries DROP CONSTRAINT ck_itineraries_end_date")
    op.execute("ALTER TABLE itineraries DROP COLUMN end_date")
