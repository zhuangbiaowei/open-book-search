"""现有数据修复：把历史上拆开的重复 Work 合并回同一著作。

判定条件（与 EntityResolver 的 exact_title_and_author 规则一致）：
标题归一化后完全相同，且第一作者归一化后完全相同（均为非空）。
合并时迁移 Edition、合并 Work 字段、写入 work_merge 重定向与 edit_log，并重建受影响索引。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from obs_core.normalize import normalize_author
from obs_core.ulid import new_ulid
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.models import Edition, EditLog, Identifier, Work, WorkMerge


def _merge_list(left: Sequence[str] | None, right: Sequence[str] | None, limit: int = 15) -> list[str]:
    merged = list(left or [])
    for item in right or []:
        if item and item not in merged:
            merged.append(item)
    return merged[:limit]


async def merge_duplicate_works(
    session_factory: async_sessionmaker[AsyncSession],
    index: Any = None,
    *,
    dry_run: bool = False,
    alias_table: Any = None,
) -> dict[str, Any]:
    groups_out: list[dict[str, Any]] = []
    merged_count = 0
    affected_primary_ids: set[str] = set()

    async with session_factory() as session:
        works = (await session.execute(select(Work))).scalars().all()
        groups: dict[tuple[str, str], list[Work]] = {}
        for work in works:
            first_author = normalize_author((work.authors or [""])[0]) if work.authors else ""
            key = (work.title_norm or "", first_author)
            if not key[0] or not key[1]:
                continue
            groups.setdefault(key, []).append(work)

        for (title_norm, author_norm), members in groups.items():
            if len(members) < 2:
                continue
            members.sort(
                key=lambda w: (
                    w.created_at is None,
                    w.created_at.timestamp() if w.created_at else 0.0,
                    w.first_published_year is None,
                    w.first_published_year or 0,
                    w.id,
                )
            )
            primary = members[0]
            others = members[1:]
            groups_out.append(
                {
                    "title_norm": title_norm,
                    "author_norm": author_norm,
                    "primary_work_id": primary.id,
                    "merged_work_ids": [other.id for other in others],
                }
            )
            if dry_run:
                continue

            for other in others:
                editions = (
                    await session.execute(select(Edition).where(Edition.work_id == other.id))
                ).scalars().all()
                for edition in editions:
                    # 通过关系赋值迁移（同时更新 other.editions 集合，避免 delete-orphan 级联误删）
                    edition.work = primary

                primary.authors = _merge_list(primary.authors, other.authors, 10)
                primary.languages = _merge_list(primary.languages, other.languages, 10)
                primary.subjects = _merge_list(primary.subjects, other.subjects, 15)
                primary.identifiers = _merge_list(primary.identifiers, other.identifiers, 50)
                if not primary.original_title and other.original_title:
                    primary.original_title = other.original_title
                if other.description and (
                    not primary.description or len(other.description) > len(primary.description)
                ):
                    primary.description = other.description
                if other.first_published_year is not None and (
                    primary.first_published_year is None
                    or other.first_published_year < primary.first_published_year
                ):
                    primary.first_published_year = other.first_published_year

                # work 级标识符行：删除旧作品的冗余行（Edition 级标识符随 Edition 迁移保留）
                await session.execute(
                    delete(Identifier).where(
                        Identifier.entity_type == "work", Identifier.entity_id == other.id
                    )
                )
                await session.execute(
                    update(EditLog)
                    .where(EditLog.entity_type == "work", EditLog.entity_id == other.id)
                    .values(entity_id=primary.id)
                )
                session.add(
                    WorkMerge(merged_work_id=other.id, target_work_id=primary.id)
                )
                session.add(
                    EditLog(
                        id=new_ulid(),
                        entity_type="work",
                        entity_id=primary.id,
                        action="work_merged_duplicate",
                        diff={
                            "merged_work_id": other.id,
                            "title_norm": title_norm,
                            "author_norm": author_norm,
                        },
                        actor="dedupe",
                    )
                )
                await session.delete(other)
                merged_count += 1
            affected_primary_ids.add(primary.id)
        if not dry_run:
            await session.commit()

    if not dry_run and index is not None and affected_primary_ids:
        from obs_index.build import build_work_doc

        from obs_api.repositories import load_work_domains

        async with session_factory() as session:
            domains = await load_work_domains(session, sorted(affected_primary_ids))
        docs = [build_work_doc(domain, alias_table) for domain in domains]
        if docs:
            await index.index(docs)
        # 被合并的旧作品索引文档由重定向与删除保证不再出现
        await index.delete(
            [wid for group in groups_out for wid in group["merged_work_ids"]]
        )

    return {
        "dry_run": dry_run,
        "groups": len(groups_out),
        "merged_works": merged_count,
        "details": groups_out[:50],
    }
