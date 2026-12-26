from __future__ import annotations

import asyncio
import json
import sqlite3
import stat
import sys
from pathlib import Path

import httpx
import pytest
from obs_api.main import create_app
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    Format,
)

from tests.integration.conftest import disable_live_network

pytestmark = pytest.mark.integration

MD5 = "1aa834bc39dc024e903445a8e6d4585f"


def _fake_cli(tmp_path: Path) -> Path:
    script = tmp_path / "swarmholler"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
args = sys.argv[1:]
if "--json" in args:
    print(json.dumps([{{"title": "Pride and Prejudice", "author": "Austen, Jane",
        "md5": "{MD5}", "source_id": "libgenrs:fiction:53024"}}]))
    raise SystemExit(0)
if "--get" in args:
    out = Path(args[args.index("--output-dir") + 1])
    out.mkdir(parents=True, exist_ok=True)
    target = out / "pride.epub"
    target.write_bytes(b"ok")
    print("Verified", target)
    raise SystemExit(0)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _swarm_record(
    *,
    record_id: str = "swarmholler:1",
    title: str = "罗马帝国衰亡史",
    catalog: str = "books",
    md5: str = MD5,
    cli_source_id: str = "5747005",
) -> AdapterRecord:
    return AdapterRecord(
        source_id="swarmholler",
        source_record_id=record_id,
        title=title,
        authors=["Edward Gibbon"],
        language="zh",
        formats=[Format.PDF],
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.METADATA_ONLY,
                url="https://example.org/catalog/" + record_id,
            )
        ],
        metadata_license="mixed_local_catalog",
        source_url="https://example.org/catalog/" + record_id,
        extra={
            "catalog": "swarmholler",
            "swarmholler_download": {
                "catalog": catalog,
                "md5": md5,
                "source_id": cli_source_id,
            },
        },
    )


def _configure_service(container, tmp_path: Path) -> Path:
    script = _fake_cli(tmp_path)
    (tmp_path / "releases.db").touch()
    (tmp_path / "zlib3.db").touch()
    (tmp_path / "aa-index").mkdir(exist_ok=True)
    (tmp_path / "aa-index" / "torrents.json").write_text("{}", encoding="utf-8")
    service = container.swarmholler
    service.catalog_dir = tmp_path
    service.cli_path = script
    service.download_dir = tmp_path / "downloads"
    service.download_enabled = True
    return script


@pytest.mark.asyncio
async def test_unified_search_exposes_resource_download_and_runs_job(container, client, tmp_path):
    disable_live_network(container)
    _configure_service(container, tmp_path)
    ingest = await container.ingest.ingest_records([_swarm_record()])
    resource_id = ingest[0].resource_id
    work_id = ingest[0].work_id

    search = await client.get("/api/v1/search", params={"q": "罗马帝国衰亡史"})
    await container.search_service.wait_for_background()
    assert search.status_code == 200
    item = search.json()["results"][0]
    assert item["work_id"] == work_id
    downloads = item["downloads"]
    assert len(downloads) == 1
    assert downloads[0]["resource_id"] == resource_id
    assert downloads[0]["edition_id"] == ingest[0].edition_id
    assert downloads[0]["format"] == "pdf"
    assert downloads[0]["provider"] == "swarmholler"
    assert downloads[0]["available"] is True
    # 公开响应不暴露 MD5 / CLI source_id
    assert "md5" not in downloads[0]
    assert "download_source_id" not in downloads[0]

    detail = await client.get(f"/api/v1/works/{work_id}")
    assert detail.status_code == 200
    resource = detail.json()["editions"][0]["resources"][0]
    assert resource["download"]["available"] is True
    assert resource["download"]["resource_id"] == resource_id

    first = await client.post(f"/api/v1/resources/{resource_id}/download")
    assert first.status_code == 200
    job_id = first.json()["job_id"]
    job = None
    for _ in range(50):
        poll = await client.get(f"/api/v1/swarmholler/jobs/{job_id}")
        assert poll.status_code == 200
        job = poll.json()
        if job["status"] in {"done", "error"}:
            break
        await asyncio.sleep(0.05)
    assert job is not None and job["status"] == "done"
    assert job["path"].endswith("pride.epub")
    assert Path(job["path"]).is_file()

    # 连续点击/重复提交：返回同一任务，不重复创建
    second = await client.post(f"/api/v1/resources/{resource_id}/download")
    assert second.status_code == 200
    assert second.json()["job_id"] == job_id
    assert second.json()["duplicate"] is True
    jobs = await client.get("/api/v1/swarmholler/jobs")
    assert jobs.status_code == 200
    assert jobs.json()["count"] == 1


@pytest.mark.asyncio
async def test_downloadable_filter_only_returns_downloadable_works(container, client, tmp_path):
    disable_live_network(container)
    _configure_service(container, tmp_path)
    await container.ingest.ingest_records(
        [
            _swarm_record(record_id="swarmholler:dl", title="可下载的书"),
            AdapterRecord(
                source_id="openlibrary",
                source_record_id="OL_NO_DOWNLOAD",
                title="仅书目的书",
                authors=["某作者"],
                language="zh",
                access_points=[
                    AdapterAccessPoint(
                        access_type=AccessType.METADATA_ONLY,
                        url="https://openlibrary.org/works/OL_NO_DOWNLOAD",
                    )
                ],
                metadata_license="cc0",
                source_url="https://openlibrary.org/works/OL_NO_DOWNLOAD",
            ),
        ]
    )
    all_results = await client.get("/api/v1/search", params={"q": "的"})
    await container.search_service.wait_for_background()
    assert len(all_results.json()["results"]) >= 2

    filtered = await client.get(
        "/api/v1/search", params={"q": "的", "downloadable": "true"}
    )
    await container.search_service.wait_for_background()
    assert filtered.status_code == 200
    titles = [item["title"] for item in filtered.json()["results"]]
    assert "可下载的书" in titles
    assert "仅书目的书" not in titles


@pytest.mark.asyncio
async def test_cli_missing_keeps_search_working_and_marks_download_unavailable(
    container, client, tmp_path
):
    disable_live_network(container)
    _configure_service(container, tmp_path)
    container.swarmholler.cli_path = tmp_path / "missing-swarmholler"
    ingest = await container.ingest.ingest_records([_swarm_record()])
    resource_id = ingest[0].resource_id

    search = await client.get("/api/v1/search", params={"q": "罗马帝国衰亡史"})
    await container.search_service.wait_for_background()
    assert search.status_code == 200
    item = search.json()["results"][0]
    assert item["downloads"][0]["available"] is False
    assert item["downloads"][0]["unavailable_reason"] == "cli_missing"

    response = await client.post(f"/api/v1/resources/{resource_id}/download")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "OBS-DL-002"


@pytest.mark.asyncio
async def test_resource_download_rejected_in_public_and_readonly_modes(container, tmp_path):
    _configure_service(container, tmp_path)
    ingest = await container.ingest.ingest_records([_swarm_record()])
    resource_id = ingest[0].resource_id

    for mode in ("readonly", "public"):
        settings = container.settings.model_copy(update={"mode": mode})
        app = create_app(container=container, settings=settings)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(f"/api/v1/resources/{resource_id}/download")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "OBS-AUTH-002"


@pytest.mark.asyncio
async def test_old_swarmholler_execution_endpoints_are_removed(container, client):
    search = await client.get("/api/v1/swarmholler/search", params={"q": "x"})
    assert search.status_code == 404
    download = await client.post(
        "/api/v1/swarmholler/download",
        json={"md5": MD5, "source_id": "libgenrs:fiction:53024"},
    )
    assert download.status_code == 404


def _build_connector_catalog(catalog_dir: Path) -> Path:
    """创建真实 Swarmholler SQLite 索引（同书名同作者、不同格式，仅一个含下载映射）。"""
    import sqlite3

    catalog_dir.mkdir(parents=True, exist_ok=True)
    (catalog_dir / "aa-index").mkdir(exist_ok=True)
    (catalog_dir / "aa-index" / "torrents.json").write_text("{}", encoding="utf-8")
    con = sqlite3.connect(catalog_dir / "libgen.db")
    con.executescript(
        """
        create table books(family text, id integer, md5 blob, title text, author text,
                           year text, lang text, extension text);
        create virtual table terms using fts5(title, author, content='books',
            tokenize='unicode61 remove_diacritics 2', detail=column, columnsize=0);
        """
    )
    md5_alpha = "5" * 32
    md5_beta = "6" * 32
    rows = [
        # Alpha：可下载 EPUB 在前，不可下载 PDF 在后
        (
            "fiction",
            81001,
            bytes.fromhex(md5_alpha),
            "Connector Order Alpha",
            "Author, Ada",
            "2024",
            "en",
            "epub",
        ),
        (
            "fiction",
            81002,
            None,
            "Connector Order Alpha",
            "Author, Ada",
            "2024",
            "en",
            "pdf",
        ),
        # Beta：不可下载 PDF 在前，可下载 EPUB 在后（交换返回顺序）
        (
            "fiction",
            81003,
            None,
            "Connector Order Beta",
            "Author, Ada",
            "2024",
            "en",
            "pdf",
        ),
        (
            "fiction",
            81004,
            bytes.fromhex(md5_beta),
            "Connector Order Beta",
            "Author, Ada",
            "2024",
            "en",
            "epub",
        ),
    ]
    con.executemany("insert into books values(?,?,?,?,?,?,?,?)", rows)
    con.execute("insert into terms(terms) values('rebuild')")
    con.commit()
    con.close()
    return catalog_dir


@pytest.mark.asyncio
async def test_connector_to_download_keeps_both_formats_and_cli_runs_only_after_post(
    container, client, tmp_path
):
    from obs_core.models import AdapterSearchResult

    # 仅保留 swarmholler 连接器真实执行；其它实时连接器不访问网络
    for adapter in container.registry.live():
        if adapter.source_id == "swarmholler":
            continue

        async def empty_search(query, _adapter=adapter):
            return AdapterSearchResult(source_id=_adapter.manifest.id, records=[])

        adapter.search = empty_search  # type: ignore[method-assign]

    catalog_dir = _build_connector_catalog(tmp_path / "catalog")
    adapter = container.registry.get("swarmholler")
    assert adapter is not None
    adapter.config.options["catalog_dir"] = str(catalog_dir)
    adapter.config.options["catalog_dir_env"] = None

    args_log = tmp_path / "cli-args.jsonl"
    script = tmp_path / "swarmholler"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
args = sys.argv[1:]
with Path({str(args_log)!r}).open("a", encoding="utf-8") as f:
    f.write(json.dumps(args, ensure_ascii=False) + "\\n")
if "--get" in args:
    out = Path(args[args.index("--output-dir") + 1])
    out.mkdir(parents=True, exist_ok=True)
    target = out / "book.epub"
    target.write_bytes(b"ok")
    print("Verified", target)
    raise SystemExit(0)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    service = container.swarmholler
    service.catalog_dir = catalog_dir
    service.cli_path = script
    service.download_dir = tmp_path / "downloads"
    service.download_enabled = True

    for title, expected_md5, expected_source_id in (
        ("Connector Order Alpha", "5" * 32, "libgenrs:fiction:81001"),
        ("Connector Order Beta", "6" * 32, "libgenrs:fiction:81004"),
    ):
        if args_log.exists():
            args_log.unlink()
        search = await client.get("/api/v1/search", params={"q": title})
        await container.search_service.wait_for_background()
        assert search.status_code == 200
        item = search.json()["results"][0]
        assert item["title"] == title
        assert len(item["downloads"]) == 1
        assert item["downloads"][0]["available"] is True
        resource_id = item["downloads"][0]["resource_id"]
        assert item["downloads"][0]["format"] == "epub"

        detail = await client.get(f"/api/v1/works/{item['work_id']}")
        assert detail.status_code == 200
        resources = detail.json()["editions"][0]["resources"] + [
            r for e in detail.json()["editions"][1:] for r in e["resources"]
        ]
        assert len(resources) == 2
        assert {r["format"] for r in resources} == {"epub", "pdf"}
        downloadable = [r for r in resources if r["download"] and r["download"]["available"]]
        assert len(downloadable) == 1
        assert downloadable[0]["resource_id"] == resource_id

        # 搜索/入库/打开详情阶段都不应调用 CLI
        assert not args_log.exists()

        started = await client.post(f"/api/v1/resources/{resource_id}/download")
        assert started.status_code == 200
        job_id = started.json()["job_id"]
        for _ in range(50):
            poll = await client.get(f"/api/v1/swarmholler/jobs/{job_id}")
            if poll.json()["status"] in {"done", "error"}:
                break
            await asyncio.sleep(0.05)
        assert poll.json()["status"] == "done"
        recorded = [json.loads(line) for line in args_log.read_text().splitlines() if line.strip()]
        assert len(recorded) == 1
        args = recorded[0]
        assert args[args.index("--get") + 1] == expected_md5
        assert args[args.index("--source-id") + 1] == expected_source_id


@pytest.mark.asyncio
async def test_whole_archive_release_is_unavailable_and_rejected_without_cli_call(
    container, client, tmp_path
):
    disable_live_network(container)
    _configure_service(container, tmp_path)
    releases_db = tmp_path / "releases.db"
    releases_db.unlink()
    con = sqlite3.connect(releases_db)
    con.executescript(
        """
        create table releases(id integer primary key, name text unique, btih text);
        create table links(source_id integer primary key, release integer);
        """
    )
    con.execute(
        "insert into releases(id, name, btih) values(1,?,?)",
        ("pilimi-zlib2-17950000-18039999.torrent", "0" * 40),
    )
    con.execute("insert into links(source_id, release) values(17950000, 1)")
    con.commit()
    con.close()

    md5 = "7" * 32
    ingest = await container.ingest.ingest_records(
        [_swarm_record(record_id="swarmholler:zlib2", md5=md5, cli_source_id="17950000")]
    )
    resource_id = ingest[0].resource_id

    search = await client.get("/api/v1/search", params={"q": "罗马帝国衰亡史"})
    await container.search_service.wait_for_background()
    assert search.status_code == 200
    download = search.json()["results"][0]["downloads"][0]
    assert download["available"] is False
    assert download["unavailable_reason"] == "release_archive_not_selectable"

    detail = await client.get(f"/api/v1/works/{ingest[0].work_id}")
    resource = detail.json()["editions"][0]["resources"][0]
    assert resource["download"]["available"] is False
    assert resource["download"]["unavailable_reason"] == "release_archive_not_selectable"

    response = await client.post(f"/api/v1/resources/{resource_id}/download")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "OBS-DL-003"
    jobs = await client.get("/api/v1/swarmholler/jobs")
    assert jobs.json()["count"] == 0


@pytest.mark.asyncio
async def test_cancel_download_job_endpoint_marks_job_cancelled(container, client, tmp_path):
    disable_live_network(container)
    script = _configure_service(container, tmp_path)
    script.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(10)\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)

    ingest = await container.ingest.ingest_records([_swarm_record()])
    resource_id = ingest[0].resource_id
    started = await client.post(f"/api/v1/resources/{resource_id}/download")
    assert started.status_code == 200
    job_id = started.json()["job_id"]

    cancelled = await client.post(f"/api/v1/swarmholler/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["phase"] == "cancelled"

    poll = await client.get(f"/api/v1/swarmholler/jobs/{job_id}")
    assert poll.status_code == 200
    assert poll.json()["status"] == "cancelled"

    missing = await client.post("/api/v1/swarmholler/jobs/DOES_NOT_EXIST/cancel")
    assert missing.status_code == 404
