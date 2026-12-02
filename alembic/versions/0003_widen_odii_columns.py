"""places의 오디 검색어 열 길이 확대

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE places ALTER COLUMN odii_story_ko TYPE varchar(100)")
    op.execute("ALTER TABLE places ALTER COLUMN odii_story_en TYPE varchar(100)")


def downgrade() -> None:
    op.execute("ALTER TABLE places ALTER COLUMN odii_story_ko TYPE varchar(20)")
    op.execute("ALTER TABLE places ALTER COLUMN odii_story_en TYPE varchar(20)")