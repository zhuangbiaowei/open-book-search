"""OBS 搜索索引包。"""

from obs_index.base import IndexPort, WorkDoc
from obs_index.build import build_work_doc
from obs_index.pg_index import PgSearchIndex, index_doc, index_metadata

__all__ = [
    "IndexPort",
    "PgSearchIndex",
    "WorkDoc",
    "build_work_doc",
    "index_doc",
    "index_metadata",
]
