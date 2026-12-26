from __future__ import annotations

from pathlib import Path

import pytest
from obs_adapters.config import SourceConfig
from obs_adapters.swarmholler import SwarmhollerAdapter
from obs_core.models import AccessType, AdapterQuery, Format

from tests.helpers import build_swarmholler_catalog


def _adapter(catalog_dir: Path) -> SwarmhollerAdapter:
    return SwarmhollerAdapter(
        SourceConfig(source_id="swarmholler", options={"catalog_dir": str(catalog_dir)})
    )


@pytest.mark.asyncio
async def test_empty_catalog_dir_returns_empty_without_error(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path / "missing")
    result = await adapter.search(AdapterQuery(text="Pride and Prejudice"))
    await adapter.aclose()
    assert result.records == []
    assert result.source_id == "swarmholler"
    assert adapter.available_catalogs() == []


@pytest.mark.asyncio
async def test_searches_across_swarmholler_catalogs_and_maps_fields(tmp_path: Path) -> None:
    catalog_dir = build_swarmholler_catalog(tmp_path / "swarmholler")
    adapter = _adapter(catalog_dir)
    assert set(adapter.available_catalogs()) == {
        "swarmholler",
        "libgen",
        "zlib3",
        "arxiv",
        "papers",
        "native_aa",
    }
    try:
        # 1) swarmholler.db：跳过 Gutenberg 行（source_id<0），保留 Z-Library 快照行；仅书目信息、无下载链接
        pride = await adapter.search(AdapterQuery(text="Pride Prejudice", page_size=10))
        assert len(pride.records) == 1
        record = pride.records[0]
        assert record.title == "Pride and Prejudice"
        assert record.authors == ["Austen, Jane"]
        assert record.language == "en"
        assert record.formats == [Format.EPUB]
        assert record.access_points == []  # 非开放目录：不生成下载链接
        assert record.metadata_license == "mixed_local_catalog"
        assert record.source_record_id.startswith("swarmholler:")
        assert record.extra["catalog"] == "swarmholler"

        # 2) libgen.db
        dune = await adapter.search(AdapterQuery(text="Dune"))
        assert [r.title for r in dune.records] == ["Dune"]
        assert dune.records[0].published_year == 1965
        assert dune.records[0].source_record_id.startswith("libgen:")
        assert dune.records[0].access_points == []

        # 3) zlib3.db：isbns JSON 抽取有效 ISBN-13
        sapiens = await adapter.search(AdapterQuery(text="Sapiens"))
        assert [r.title for r in sapiens.records] == ["Sapiens"]
        assert sapiens.records[0].isbn13 == "9780141439518"
        assert sapiens.records[0].source_record_id.startswith("zlib3:")

        # 4) arxiv.db：开放获取 → 在线阅读入口（arxiv.org）
        attention = await adapter.search(AdapterQuery(text="Attention"))
        assert [r.title for r in attention.records] == ["Attention Is All You Need"]
        paper = attention.records[0]
        assert paper.access_points[0].access_type is AccessType.FREE_ONLINE_READ
        assert paper.access_points[0].url == "https://arxiv.org/abs/2101.00001"
        assert paper.source_url == "https://arxiv.org/abs/2101.00001"
        assert paper.metadata_license == "arxiv_open_access"
        assert paper.authors == ["Vaswani, Ashish", "Shazeer, Noam"]

        # 5) papers.db（IACR ePrint）：开放获取 → 在线阅读入口
        security = await adapter.search(AdapterQuery(text="Security Something"))
        assert [r.title for r in security.records] == ["On the Security of Something"]
        iacr = security.records[0]
        assert iacr.access_points[0].access_type is AccessType.FREE_ONLINE_READ
        assert iacr.access_points[0].url == "https://eprint.iacr.org/2024/123"
        assert iacr.metadata_license == "CC BY"

        # 6) 中文标题（FTS 前缀匹配）
        honglou = await adapter.search(AdapterQuery(text="红楼梦"))
        assert [r.title for r in honglou.records] == ["红楼梦"]
        assert honglou.records[0].language == "zh"

        # 7) native_aa：有 DOI → metadata_only 指向 doi.org
        monograph = await adapter.search(AdapterQuery(text="Monograph"))
        assert [r.title for r in monograph.records] == ["A Native Metadata Monograph"]
        native = monograph.records[0]
        assert native.doi == "10.1234/native.1"
        assert native.source_record_id == "nativeaa:0102"
        assert native.access_points[0].access_type is AccessType.METADATA_ONLY
        assert native.access_points[0].url == "https://doi.org/10.1234/native.1"

        # 8) 作者检索
        by_author = await adapter.search(AdapterQuery(author="Herbert"))
        assert [r.title for r in by_author.records] == ["Dune"]

        # 9) DOI 精确查询（native_aa dois 表）
        by_doi = await adapter.search(AdapterQuery(doi="10.1234/native.1"))
        assert [r.title for r in by_doi.records] == ["A Native Metadata Monograph"]
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_pagination_and_dedupe_across_catalogs(tmp_path: Path) -> None:
    catalog_dir = build_swarmholler_catalog(tmp_path / "swarmholler")
    adapter = _adapter(catalog_dir)
    try:
        first = await adapter.search(AdapterQuery(text="Pride Prejudice", page_size=1, page=1))
        assert len(first.records) == 1
        second = await adapter.search(AdapterQuery(text="Pride Prejudice", page_size=1, page=2))
        assert second.records == []

        # 同一著作在多个目录重复出现时按 (标题, 作者) 去重：Dune 只在 libgen，但搜索 "the" 会跨目录
        results = await adapter.search(AdapterQuery(text="the", page_size=20))
        keys = [(r.title.lower(), "|".join(r.authors).lower()) for r in results.records]
        assert len(keys) == len(set(keys))
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_isbn_query_returns_empty_and_broken_db_is_ignored(tmp_path: Path) -> None:
    catalog_dir = tmp_path / "broken"
    catalog_dir.mkdir()
    (catalog_dir / "swarmholler.db").write_bytes(b"not a sqlite database")
    adapter = _adapter(catalog_dir)
    try:
        assert (await adapter.search(AdapterQuery(isbn13="9780141439518"))).records == []
        broken = await adapter.search(AdapterQuery(text="Pride"))
        assert broken.records == []
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_env_var_overrides_catalog_dir(tmp_path: Path, monkeypatch) -> None:
    catalog_dir = build_swarmholler_catalog(tmp_path / "envcatalog")
    monkeypatch.setenv("OBS_SWARMHOLLER_TEST_DIR", str(catalog_dir))
    adapter = SwarmhollerAdapter(
        SourceConfig(
            source_id="swarmholler",
            options={"catalog_dir": str(tmp_path / "wrong"), "catalog_dir_env": "OBS_SWARMHOLLER_TEST_DIR"},
        )
    )
    try:
        result = await adapter.search(AdapterQuery(text="Dune"))
        assert [r.title for r in result.records] == ["Dune"]
    finally:
        await adapter.aclose()


def _build_libgen_fixture(directory: Path, rows: list[tuple]) -> Path:
    import sqlite3

    directory.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(directory / "libgen.db")
    con.executescript(
        """
        create table books(family text, id integer, md5 blob, title text, author text,
                           year text, lang text, extension text);
        create virtual table terms using fts5(title, author, content='books',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    con.executemany("insert into books values(?,?,?,?,?,?,?,?)", rows)
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()
    return directory


@pytest.mark.asyncio
async def test_same_title_author_different_formats_retained_in_both_orders(tmp_path: Path) -> None:
    """同书名、同作者、不同格式的两个资源必须保留；交换源返回顺序也不能丢弃其中一个。"""
    md5 = "1" * 32
    downloadable = (
        "fiction",
        1,
        bytes.fromhex(md5),
        "Same Title",
        "Author, Ada",
        "2024",
        "en",
        "epub",
    )
    metadata_only = (
        "fiction",
        2,
        None,
        "Same Title",
        "Author, Ada",
        "2024",
        "en",
        "pdf",
    )

    for order, rows in (
        ("downloadable_first", [downloadable, metadata_only]),
        ("downloadable_last", [metadata_only, downloadable]),
    ):
        catalog_dir = _build_libgen_fixture(tmp_path / order, rows)
        adapter = _adapter(catalog_dir)
        try:
            result = await adapter.search(AdapterQuery(text="Same Title", page_size=10))
        finally:
            await adapter.aclose()

        assert len(result.records) == 2, order
        assert [r.source_record_id for r in result.records] == [
            f"libgen:fiction:{r[1]}" for r in rows
        ]
        assert {r.formats[0] for r in result.records} == {Format.EPUB, Format.PDF}
        downloads = [
            (r.source_record_id, r.extra.get("swarmholler_download"))
            for r in result.records
            if r.extra.get("swarmholler_download")
        ]
        assert len(downloads) == 1, order
        assert downloads[0][0] == "libgen:fiction:1"
        assert downloads[0][1]["md5"] == md5
