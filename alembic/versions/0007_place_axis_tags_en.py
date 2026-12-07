"""추천 칩 영어 태그: place_axis_tags.tags_en

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07

tags_en[i]는 tags[i]의 영어 표기다 (같은 순서). 영어 화면의 칩 이름으로만 쓰고, 추천 점수·임베딩은 그대로
한국어 tags 기준이다. AI 레포 embed_tags.py가 채운다.
기본값 빈 배열이라 컬럼을 추가하자마자 지금 돌고 있는 코드와 기존 줄에 영향이 없다 (영어 태그가 비면 한국어 태그를 보여 준다).
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE place_axis_tags ADD COLUMN tags_en text[] NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE place_axis_tags DROP COLUMN tags_en")
