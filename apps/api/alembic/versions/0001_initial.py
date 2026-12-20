"""initial schema (MVP 四层模型 + 索引表 + 扩展与索引)

Revision ID: 0001_initial
Revises:
Create Date: 2025-01-01
"""

from __future__ import annotations

from alembic import op
from obs_api.models import Base
from obs_index.pg_index import index_metadata

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    Base.metadata.create_all(bind=bind)
    index_metadata.create_all(bind=bind)

    # 索引表检索索引（FTS + trigram 模糊匹配）
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_fts "
        "ON index_doc USING GIN (to_tsvector('simple', search_text))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_title_trgm "
        "ON index_doc USING GIN (title_norm gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_languages ON index_doc USING GIN (languages)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_index_doc_formats ON index_doc USING GIN (formats)"
    )
    # 归并候选召回的 trigram 索引
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_work_title_trgm ON work USING GIN (title_norm gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_edition_fingerprint_trgm ON edition USING GIN (fingerprint gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_access_point_due "
        "ON access_point (status, last_checked_at)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    index_metadata.drop_all(bind=bind)
    Base.metadata.drop_all(bind=bind)
