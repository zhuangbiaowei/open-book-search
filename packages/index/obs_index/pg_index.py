"""PostgreSQL 搜索索引实现：FTS（to_tsvector/ts_rank）+ pg_trgm 模糊匹配。

设计说明（架构文档 ADR-0003）：
- 索引表 `index_doc` 是派生数据，可由数据库重建；
- 中文等无空格语言：文档构造阶段产出 bigram token，检索阶段以 OR 语义的 tsquery 匹配；
- 标识符（ISBN/DOI/OCLC）以精确子串匹配，命中时得分最高并由 Ranker 置顶。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from obs_core.models import IndexHit, ParsedQuery
from obs_core.normalize import normalize_text, normalize_title
from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    case,
    delete,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from obs_index.base import WorkDoc

index_metadata = MetaData()

index_doc = Table(
    "index_doc",
    index_metadata,
    Column("work_id", String(26), primary_key=True),
    Column("title", Text, nullable=False),
    Column("title_norm", Text, nullable=False, server_default=""),
    Column("authors", Text, nullable=False, server_default=""),
    Column("identifiers", Text, nullable=False, server_default=""),
    Column("languages", ARRAY(String), nullable=False, server_default="{}"),
    Column("subjects", Text, nullable=False, server_default=""),
    Column("description", Text, nullable=False, server_default=""),
    Column("year", Integer, nullable=True),
    Column("popularity", Integer, nullable=False, server_default="0"),
    Column("source_ids", ARRAY(String), nullable=False, server_default="{}"),
    Column("formats", ARRAY(String), nullable=False, server_default="{}"),
    Column("access_summary", JSONB, nullable=False, server_default="{}"),
    Column("search_text", Text, nullable=False, server_default=""),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

_TOKEN_SAFE_RE = re.compile(r"[^0-9A-Za-z\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_ts_query(terms: Sequence[str]) -> str | None:
    parts: list[str] = []
    for term in terms:
        cleaned = _TOKEN_SAFE_RE.sub("", term).lower()
        if cleaned:
            parts.append(cleaned)
    unique = list(dict.fromkeys(parts))
    if not unique:
        return None
    return " | ".join(unique)


def _identifier_tokens(parsed: ParsedQuery) -> list[str]:
    tokens: list[str] = []
    if parsed.isbn13:
        tokens.append(f"isbn13:{parsed.isbn13}")
    if parsed.isbn10:
        tokens.append(f"isbn10:{parsed.isbn10}")
    if parsed.doi:
        tokens.append(f"doi:{parsed.doi.lower()}")
    return tokens


class PgSearchIndex:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    @staticmethod
    def _to_row(doc: WorkDoc) -> dict[str, Any]:
        return {
            "work_id": doc.work_id,
            "title": doc.title,
            "title_norm": doc.title_norm,
            "authors": " ".join(doc.authors),
            "identifiers": " ".join(i.lower() for i in doc.identifiers),
            "languages": list(doc.languages),
            "subjects": " ".join(doc.subjects),
            "description": doc.description,
            "year": doc.year,
            "popularity": doc.popularity,
            "source_ids": list(doc.source_ids),
            "formats": list(doc.formats),
            "access_summary": dict(doc.access_summary),
            "search_text": doc.search_text,
        }

    async def index(self, docs: Sequence[WorkDoc]) -> None:
        if not docs:
            return
        values = [self._to_row(doc) for doc in docs]
        async with self.engine.begin() as conn:
            stmt = pg_insert(index_doc).values(values)
            update_cols: dict[str, Any] = {
                column.name: stmt.excluded[column.name]
                for column in index_doc.c
                if column.name != "work_id"
            }
            update_cols["updated_at"] = func.now()
            stmt = stmt.on_conflict_do_update(
                index_elements=[index_doc.c.work_id], set_=update_cols
            )
            await conn.execute(stmt)

    async def delete(self, work_ids: Sequence[str]) -> None:
        if not work_ids:
            return
        async with self.engine.begin() as conn:
            await conn.execute(delete(index_doc).where(index_doc.c.work_id.in_(list(work_ids))))

    async def count(self) -> int:
        async with self.engine.connect() as conn:
            result = await conn.execute(select(func.count()).select_from(index_doc))
            return int(result.scalar_one())

    async def list_work_ids(self) -> set[str]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(index_doc.c.work_id))).scalars().all()
            return {str(row) for row in rows}

    async def search(self, parsed: ParsedQuery, limit: int = 60) -> list[IndexHit]:
        conds: list[Any] = []
        score_parts: list[Any] = []

        for token in _identifier_tokens(parsed):
            pattern = f"%{_escape_like(token)}%"
            conds.append(index_doc.c.identifiers.like(pattern, escape="\\"))
            score_parts.append(literal(1.0))

        query_text = parsed.title or parsed.raw_text or parsed.author or parsed.publisher or ""
        qnorm = normalize_title(query_text) or normalize_text(query_text)
        if qnorm:
            pattern = f"%{_escape_like(qnorm)}%"
            conds.append(index_doc.c.title_norm.ilike(pattern, escape="\\"))
            conds.append(index_doc.c.search_text.ilike(pattern, escape="\\"))
            similarity = func.similarity(index_doc.c.title_norm, qnorm)
            conds.append(similarity > 0.15)
            score_parts.append(similarity)
            score_parts.append(
                case((index_doc.c.title_norm.ilike(pattern, escape="\\"), 0.6), else_=0.0)
            )

        ts_query = build_ts_query(parsed.terms)
        if ts_query:
            tsv = func.to_tsvector("simple", index_doc.c.search_text)
            tsquery = func.to_tsquery("simple", ts_query)
            conds.append(tsv.op("@@")(tsquery))
            score_parts.append(func.ts_rank(tsv, tsquery))

        if not conds:
            return []

        score_expr = func.greatest(*score_parts) if len(score_parts) > 1 else score_parts[0]
        stmt = select(index_doc.c.work_id, score_expr.label("score")).where(or_(*conds))

        if parsed.lang:
            stmt = stmt.where(index_doc.c.languages.contains([parsed.lang]))
        if parsed.year_from is not None:
            stmt = stmt.where(index_doc.c.year >= parsed.year_from)
        if parsed.year_to is not None:
            stmt = stmt.where(index_doc.c.year <= parsed.year_to)
        if parsed.access_type is not None:
            stmt = stmt.where(index_doc.c.access_summary.has_key(parsed.access_type.value))
        if parsed.format is not None:
            stmt = stmt.where(index_doc.c.formats.overlap([parsed.format.value]))

        stmt = stmt.order_by(score_expr.desc()).limit(limit)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return [
            IndexHit(work_id=str(row.work_id), score=float(row.score or 0.0))
            for row in rows
            if row.work_id
        ]
