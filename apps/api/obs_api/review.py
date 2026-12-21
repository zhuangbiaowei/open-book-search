"""复核队列（review_queue）与审计日志（edit_log）处理。

- list_reviews：列出复核条目（默认 open）；
- approve_review：人工确认「该记录属于候选 Work」→ 直接挂到该 Work 下（Edition/Resource/AccessPoints/标识符）、写审计、重建索引；
- reject_review：拒绝该候选合并（保持原样，不产生新数据）；
- list_edits：查询某实体的审计记录（归并/复核/审计动作）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.ingest import IngestService, record_from_json
from obs_api.models import EditLog, ReviewQueue


def _row_to_dict(row: ReviewQueue) -> dict[str, Any]:
    return {
        "id": row.id,
        "source_id": row.source_id,
        "source_record_id": row.source_record_id,
        "candidate_work_id": row.candidate_work_id,
        "score": row.score,
        "reason": row.reason,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "title": (row.record or {}).get("title"),
        "authors": (row.record or {}).get("authors"),
    }


async def list_reviews(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    status: str | None = "open",
    limit: int = 50,
) -> list[dict[str, Any]]:
    async with session_factory() as session:
        stmt = select(ReviewQueue).order_by(ReviewQueue.created_at.desc()).limit(limit)
        if status and status != "all":
            stmt = stmt.where(ReviewQueue.status == status)
        rows = (await session.execute(stmt)).scalars().all()
    return [_row_to_dict(row) for row in rows]


async def reject_review(
    session_factory: async_sessionmaker[AsyncSession], review_id: str, actor: str = "review"
) -> dict[str, Any]:
    async with session_factory() as session:
        row = await session.get(ReviewQueue, review_id)
        if row is None:
            raise KeyError(f"review not found: {review_id}")
        if row.status != "open":
            raise ValueError(f"review {review_id} is not open (status={row.status})")
        row.status = "rejected"
        await session.commit()
    return {"id": review_id, "status": "rejected", "actor": actor}


async def approve_review(ingest: IngestService, review_id: str, actor: str = "review") -> dict[str, Any]:
    async with ingest.session_factory() as session:
        row = await session.get(ReviewQueue, review_id)
        if row is None:
            raise KeyError(f"review not found: {review_id}")
        if row.status != "open":
            raise ValueError(f"review {review_id} is not open (status={row.status})")
        candidate_work_id = row.candidate_work_id
        payload = dict(row.record or {})
    if not candidate_work_id:
        raise ValueError("review has no candidate_work_id to merge into")
    record = record_from_json(payload)
    result = await ingest.attach_record_to_work(record, candidate_work_id, actor=actor)
    async with ingest.session_factory() as session:
        row = await session.get(ReviewQueue, review_id)
        if row is not None:
            row.status = "approved"
            await session.commit()
    return {
        "id": review_id,
        "status": "approved",
        "work_id": result.work_id,
        "edition_id": result.edition_id,
        "resource_id": result.resource_id,
        "decision": result.decision_type,
    }


async def list_edits(
    session_factory: async_sessionmaker[AsyncSession], entity_id: str, limit: int = 100
) -> list[dict[str, Any]]:
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(EditLog)
                .where(EditLog.entity_id == entity_id)
                .order_by(EditLog.created_at.asc())
                .limit(limit)
            )
        ).scalars().all()
    return [
        {
            "id": row.id,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "action": row.action,
            "actor": row.actor,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "diff": row.diff,
        }
        for row in rows
    ]
