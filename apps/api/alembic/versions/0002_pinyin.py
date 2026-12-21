"""pinyin index columns (中文拼音检索)

Revision ID: 0002_pinyin
Revises: 0001_initial
Create Date: 2025-01-02
"""

from __future__ import annotations

from alembic import op

revision = "0002_pinyin"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE index_doc ADD COLUMN IF NOT EXISTS pinyin_full text NOT NULL DEFAULT ''")
    op.execute(
        "ALTER TABLE index_doc ADD COLUMN IF NOT EXISTS pinyin_initials text NOT NULL DEFAULT ''"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_pinyin_full_trgm "
        "ON index_doc USING GIN (pinyin_full gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_pinyin_initials ON index_doc (pinyin_initials)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_index_doc_pinyin_full_trgm")
    op.execute("DROP INDEX IF EXISTS ix_index_doc_pinyin_initials")
    op.execute("ALTER TABLE index_doc DROP COLUMN IF EXISTS pinyin_full")
    op.execute("ALTER TABLE index_doc DROP COLUMN IF EXISTS pinyin_initials")
