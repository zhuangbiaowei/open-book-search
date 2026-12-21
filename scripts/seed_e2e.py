"""为 E2E 测试准备确定性数据（不访问外网）。

前置：OBS_DATABASE_URL 指向 E2E 库；OBS_CONFIG_DIR=tests/e2e-config（所有连接器已禁用）。
写入：一部被两个源归并的著作《Pride and Prejudice》（free_download + free_online_read），
以及一部仅书目信息的著作以便测试空结果分支。
"""

from __future__ import annotations

import asyncio

from obs_api.container import Container
from obs_api.settings import Settings
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    Format,
)
from sqlalchemy import text

TABLES = (
    "work, edition, resource, access_point, identifier, source, work_merge, "
    "edit_log, review_queue, sync_state, feedback, index_doc"
)


def _records() -> list[AdapterRecord]:
    return [
        AdapterRecord(
            source_id="gutenberg",
            source_record_id="1342",
            title="Pride and Prejudice",
            authors=["Austen, Jane"],
            language="en",
            subjects=["Courtship -- Fiction", "England -- Fiction"],
            formats=[Format.EPUB, Format.TXT],
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_DOWNLOAD,
                    url="https://www.gutenberg.org/ebooks/1342.epub3.images",
                    format=Format.EPUB,
                    drm_free=True,
                )
            ],
            metadata_license="public_domain",
            source_url="https://www.gutenberg.org/ebooks/1342",
        ),
        AdapterRecord(
            source_id="openlibrary",
            source_record_id="OL66554W",
            title="Pride and Prejudice",
            authors=["Jane Austen"],
            language="en",
            published_year=1813,
            isbn13="9780141439518",
            subjects=["Courtship", "Fiction"],
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.FREE_ONLINE_READ,
                    url="https://archive.org/details/prideandprejudice00aust",
                )
            ],
            metadata_license="cc0",
            source_url="https://openlibrary.org/works/OL66554W",
            cover_url="https://covers.openlibrary.org/b/id/1067072-M.jpg",
        ),
        AdapterRecord(
            source_id="openlibrary",
            source_record_id="OL_JL_1",
            title="The Jungle Book",
            authors=["Kipling, Rudyard"],
            language="en",
            published_year=1894,
            access_points=[
                AdapterAccessPoint(
                    access_type=AccessType.METADATA_ONLY,
                    url="https://openlibrary.org/works/OL_JL_1",
                )
            ],
            metadata_license="cc0",
            source_url="https://openlibrary.org/works/OL_JL_1",
        ),
    ]


async def main() -> None:
    settings = Settings()
    container = Container(settings)
    await container.startup()
    try:
        async with container.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
        await container.ensure_sources()
        results = await container.ingest.ingest_records(_records(), actor="e2e-seed")
        print(f"seeded {len(results)} ingest results; index works: {await container.index.count()}")
    finally:
        await container.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
