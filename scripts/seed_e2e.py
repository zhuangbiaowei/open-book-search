"""为 E2E 测试准备确定性数据（不访问外网）。

前置：OBS_DATABASE_URL 指向 E2E 库；OBS_CONFIG_DIR=tests/e2e-config（外部网络连接器已禁用，
仅启用读取本地临时 SQLite 夹具的 swarmholler）。
写入：一部被两个源归并的著作《Pride and Prejudice》（free_download + free_online_read）、
一部仅书目信息的著作以便测试空结果分支，以及本地 Swarmholler 夹具 + 假 CLI，
用于覆盖“同书名同作者不同格式、仅一个可下载、交换返回顺序”的完整下载按钮回归。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import stat
import sys
from pathlib import Path

from obs_api.container import Container
from obs_api.settings import Settings
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    Format,
)
from sqlalchemy import text

# 回归夹具中使用到的确定性 MD5（仅测试用）
MD5_ALPHA = "1" * 32
MD5_BETA = "2" * 32
MD5_GAMMA_BOOKS = "3" * 32
MD5_GAMMA_LIBGEN = "4" * 32
MD5_DELTA_SLOW = "5" * 32


def _build_download_regression_fixture(catalog_dir: Path) -> None:
    """构造 Swarmholler 本地索引 + 假 CLI（不访问网络）。

    夹具包含三部同书名、同作者的著作，每部都有两个不同格式的资源，且仅一个可下载：

    - Alpha：libgen.db 插入顺序为 [可下载 EPUB, 不可下载 PDF]；
    - Beta：libgen.db 插入顺序为 [不可下载 PDF, 可下载 EPUB]（与 Alpha 顺序相反）；
    - Gamma：swarmholler.db（books，缺失 releases.db → 不可下载）EPUB +
      libgen.db（libgen 就绪 → 可下载）PDF；两个资源都有下载映射，用于验证
      前端在 options 同时包含可用/不可用项且可用项位于第二位时仍选中正确资源。
    """
    if catalog_dir.exists():
        shutil.rmtree(catalog_dir)
    catalog_dir.mkdir(parents=True, exist_ok=True)
    # libgen 下载就绪条件：aa-index/torrents.json 存在；books 故意缺少 releases.db 使其不可下载
    (catalog_dir / "aa-index").mkdir(parents=True, exist_ok=True)
    (catalog_dir / "aa-index" / "torrents.json").write_text("{}", encoding="utf-8")
    (catalog_dir / "downloads").mkdir(parents=True, exist_ok=True)

    # --- libgen.db ---
    con = sqlite3.connect(catalog_dir / "libgen.db")
    con.executescript(
        """
        create table books(family text, id integer, md5 blob, title text, author text,
                           year text, lang text, extension text);
        create virtual table terms using fts5(title, author, content='books',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.executemany(
        "insert into books values(?,?,?,?,?,?,?,?)",
        [
            # Alpha：先可下载 EPUB，后不可下载 PDF
            (
                "fiction",
                90001,
                bytes.fromhex(MD5_ALPHA),
                "Download Button Regression Alpha",
                "Regression, Ada",
                "2024",
                "en",
                "epub",
            ),
            (
                "fiction",
                90002,
                None,
                "Download Button Regression Alpha",
                "Regression, Ada",
                "2024",
                "en",
                "pdf",
            ),
            # Beta：先不可下载 PDF，后可下载 EPUB（交换返回顺序）
            (
                "fiction",
                90003,
                None,
                "Download Button Regression Beta",
                "Regression, Ada",
                "2024",
                "en",
                "pdf",
            ),
            (
                "fiction",
                90004,
                bytes.fromhex(MD5_BETA),
                "Download Button Regression Beta",
                "Regression, Ada",
                "2024",
                "en",
                "epub",
            ),
            # Gamma：libgen 侧可下载 PDF
            (
                "nonfiction",
                90005,
                bytes.fromhex(MD5_GAMMA_LIBGEN),
                "Download Button Regression Gamma",
                "Regression, Ada",
                "2024",
                "en",
                "pdf",
            ),
            # Delta：用于验证长时间无进展不自动失败，超过阈值出现取消按钮
            (
                "fiction",
                90007,
                bytes.fromhex(MD5_DELTA_SLOW),
                "Download Button Regression Delta",
                "Regression, Ada",
                "2024",
                "en",
                "epub",
            ),
        ],
    )
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()

    # --- swarmholler.db ---
    con = sqlite3.connect(catalog_dir / "swarmholler.db")
    con.executescript(
        """
        create table books(id integer primary key, title text, author text, year text,
                           lang text, format text, md5 blob, source_id integer);
        create virtual table words using fts5(title, author, content='books',
            content_rowid='id', tokenize='unicode61 remove_diacritics 2',
            detail=column, columnsize=0);
        """
    )
    con.execute(
        "insert into books(title, author, year, lang, format, md5, source_id) values(?,?,?,?,?,?,?)",
        (
            "Download Button Regression Gamma",
            "Regression, Ada",
            "2024",
            "en",
            "epub",
            bytes.fromhex(MD5_GAMMA_BOOKS),
            90006,
        ),
    )
    con.execute("insert into words(words) values('rebuild')")
    con.commit()
    con.close()

    # --- 假 Swarmholler CLI：任何调用都会追加到日志；只有 --get 才创建校验文件 ---
    script = catalog_dir / "swarmholler"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
args = sys.argv[1:]
log = Path(__file__).with_name("cli-invocations.jsonl")
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps(args, ensure_ascii=False) + "\\n")
if "--get" in args:
    md5 = args[args.index("--get") + 1]
    if md5 == "{MD5_DELTA_SLOW}":
        import time
        time.sleep(30)
    out = Path(args[args.index("--output-dir") + 1])
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{{md5}}.epub"
    target.write_bytes(b"e2e-ebook")
    print("Verified", target)
    raise SystemExit(0)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


def _fixture_dir() -> Path:
    configured = os.environ.get("OBS_E2E_SWARMHOLLER_DIR")
    if configured:
        return Path(configured)
    directory = Path(__file__).resolve().parents[1] / "tests" / ".e2e-swarmholler"
    os.environ["OBS_E2E_SWARMHOLLER_DIR"] = str(directory)
    return directory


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
    fixture_dir = _fixture_dir()
    _build_download_regression_fixture(fixture_dir)
    os.environ.setdefault("OBS_E2E_CLI_LOG", str(fixture_dir / "cli-invocations.jsonl"))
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
