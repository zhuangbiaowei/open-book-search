from __future__ import annotations

import asyncio
import json
import stat
import sys
from pathlib import Path

import pytest
from obs_api.swarmholler_service import SwarmhollerError, SwarmhollerService


def _fake_cli(tmp_path: Path) -> tuple[Path, Path]:
    args_log = tmp_path / "args.jsonl"
    script = tmp_path / "swarmholler"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path
log = Path({str(args_log)!r})
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\\n")
args = sys.argv[1:]
if "--json" in args:
    print(json.dumps([
        {{"title": "Pride and Prejudice", "author": "Austen, Jane", "year": "1813",
          "lang": "en", "format": "epub", "md5": "1aa834bc39dc024e903445a8e6d4585f",
          "source_id": "libgenrs:fiction:53024"}},
        {{"title": "Only Metadata", "author": "", "md5": "", "source_id": -1}},
    ], ensure_ascii=False))
    raise SystemExit(0)
if "--get" in args:
    out = Path(args[args.index("--output-dir") + 1])
    out.mkdir(parents=True, exist_ok=True)
    target = out / "pride.epub"
    target.write_bytes(b"fake-ebook")
    print("Verified", target)
    raise SystemExit(0)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, args_log


def _service(tmp_path: Path, script: Path, **overrides) -> SwarmhollerService:
    return SwarmhollerService(
        catalog_dir=tmp_path,
        cli_path=script,
        download_dir=tmp_path / "downloads",
        **overrides,
    )


@pytest.mark.asyncio
async def test_swarmholler_search_invokes_cli_and_returns_rows(tmp_path):
    script, args_log = _fake_cli(tmp_path)
    service = _service(tmp_path, script)
    rows = await service.search(q="pride", catalog="libgen", limit=2)
    assert rows[0]["title"] == "Pride and Prejudice"
    assert rows[0]["md5"] == "1aa834bc39dc024e903445a8e6d4585f"
    assert rows[0]["source_id"] == "libgenrs:fiction:53024"
    invoked = json.loads(args_log.read_text().splitlines()[0])
    assert "--json" in invoked and "--catalog" in invoked and "libgen" in invoked
    assert "--" in invoked and "pride" in invoked


@pytest.mark.asyncio
async def test_swarmholler_download_runs_background_job_and_verifies_path(tmp_path):
    script, args_log = _fake_cli(tmp_path)
    service = _service(tmp_path, script)
    job = service.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="libgenrs:fiction:53024")
    assert job["job_id"]
    finished = await service.wait_for_job(job["job_id"])
    assert finished is not None
    assert finished["status"] == "done"
    assert finished["phase"] == "completed"
    assert finished["progress"] == 1.0
    assert finished["path"].endswith("pride.epub")
    assert Path(finished["path"]).is_file()
    invoked = json.loads(args_log.read_text().splitlines()[-1])
    assert "--get" in invoked
    assert "1aa834bc39dc024e903445a8e6d4585f" in invoked
    assert "libgenrs:fiction:53024" in invoked
    assert "--output-dir" in invoked
    assert str(tmp_path / "downloads") in invoked
    await service.shutdown()


@pytest.mark.asyncio
async def test_swarmholler_download_validates_inputs_and_can_be_disabled(tmp_path):
    script, _ = _fake_cli(tmp_path)
    service = _service(tmp_path, script)
    with pytest.raises(SwarmhollerError):
        service.start_download(md5="not-md5", source_id="x")
    with pytest.raises(SwarmhollerError):
        service.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="")
    disabled = _service(tmp_path, script, download_enabled=False)
    with pytest.raises(SwarmhollerError) as exc:
        disabled.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="x")
    assert exc.value.status_code == 403
    status = disabled.status()
    assert status["cli_exists"] is True


@pytest.mark.asyncio
async def test_swarmholler_search_rejects_unknown_catalog_and_requires_query(tmp_path):
    script, _ = _fake_cli(tmp_path)
    service = _service(tmp_path, script)
    with pytest.raises(SwarmhollerError):
        await service.search(q="x", catalog="bad")
    with pytest.raises(SwarmhollerError):
        await service.search(q="", title="", author="")


@pytest.mark.asyncio
async def test_swarmholler_download_error_exposes_concise_cli_reason(tmp_path):
    script = tmp_path / "swarmholler"
    script.write_text(
        f"""#!{sys.executable}
import sys
print("usage: swarmholler [-h] [--get MD5] [--output-dir OUTPUT_DIR]", file=sys.stderr)
print("swarmholler: error: No unique release mapped. Check --json results and specify --source-id if ambiguous.", file=sys.stderr)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    service = _service(tmp_path, script)
    job = service.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="x")
    finished = await service.wait_for_job(job["job_id"])
    assert finished is not None
    assert finished["status"] == "error"
    assert "No unique release mapped" in finished["error"]
    assert "usage: swarmholler" not in finished["error"]


@pytest.mark.asyncio
async def test_swarmholler_search_timeout_raises_controlled_error(tmp_path):
    script = tmp_path / "swarmholler"
    script.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(2)\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    service = _service(tmp_path, script, search_timeout_seconds=0.05)
    with pytest.raises(SwarmhollerError) as exc:
        await service.search(q="slow")
    assert exc.value.code == "OBS-SH-006"


@pytest.mark.asyncio
async def test_swarmholler_duplicate_download_returns_existing_job(tmp_path):
    script, _ = _fake_cli(tmp_path)
    service = _service(tmp_path, script)
    first = service.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="libgenrs:fiction:53024")
    second = service.start_download(md5="1aa834bc39dc024e903445a8e6d4585f", source_id="libgenrs:fiction:53024")
    await service.wait_for_job(first["job_id"])
    assert second["job_id"] == first["job_id"]
    assert second["duplicate"] is True
    assert len(service.list_jobs()) == 1


def test_swarmholler_progress_line_parsing():
    from obs_api.swarmholler_service import DownloadJob, SwarmhollerService

    job = DownloadJob(id="j", md5="0" * 32, source_id="x", timeout=60)
    SwarmhollerService._apply_progress_line(
        job, "[#208 512KiB/2MiB(25%) CN:2 DL:128KiB ETA:12s]"
    )
    assert job.phase == "downloading"
    assert job.progress == 0.25
    assert job.downloaded_bytes == 512 * 1024
    assert job.total_bytes == 2 * 1024 * 1024
    assert job.stall_timeout == 180


def test_swarmholler_cancel_available_after_stall_threshold() -> None:
    from obs_api.swarmholler_service import DownloadJob

    job = DownloadJob(id="j", md5="0" * 32, source_id="x", timeout=60, stall_timeout=180)
    job.status = "running"
    job.stalled_seconds = 179.9
    assert job.as_dict()["cancel_available"] is False
    job.stalled_seconds = 180
    assert job.as_dict()["cancel_available"] is True
    job.status = "done"
    assert job.as_dict()["cancel_available"] is False


@pytest.mark.asyncio
async def test_swarmholler_keeps_waiting_past_stall_threshold_until_cancelled(tmp_path):
    script = tmp_path / "swarmholler"
    script.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(10)\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    service = _service(tmp_path, script, stall_timeout_seconds=0.3)
    job = service.start_download(
        md5="1aa834bc39dc024e903445a8e6d4585f", source_id="libgenrs:fiction:53024"
    )
    assert job["timeout"] > 600
    assert job["stall_timeout_seconds"] == 0.3
    assert job["cancel_available"] is False

    await asyncio.sleep(0.8)
    still_running = service.get_job(job["job_id"])
    assert still_running is not None
    assert still_running["status"] == "running"
    assert still_running["stalled_seconds"] >= 0.3
    assert still_running["cancel_available"] is True

    cancelled = service.cancel_job(job["job_id"])
    assert cancelled is not None
    assert cancelled["status"] == "cancelled"
    assert cancelled["phase"] == "cancelled"
    finished = await asyncio.wait_for(service.wait_for_job(job["job_id"]), timeout=3)
    assert finished is not None
    assert finished["status"] == "cancelled"
    assert finished["cancel_available"] is False


def test_swarmholler_enriches_proxy_connection_refused_error(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7888")
    detail = SwarmhollerService._enrich_download_error(
        "<urlopen error [Errno 111] Connection refused>"
    )
    assert "代理 http://127.0.0.1:7888" in detail
    assert "http_proxy" in detail
    assert "Connection refused" in detail


def _write_releases_db(path: Path, links: dict[int, str]) -> None:
    import sqlite3

    con = sqlite3.connect(path)
    con.executescript(
        """
        create table releases(id integer primary key, name text unique, btih text);
        create table links(source_id integer primary key, release integer);
        """
    )
    for idx, (source_id, name) in enumerate(links.items(), start=1):
        con.execute(
            "insert into releases(id, name, btih) values(?,?,?)",
            (idx, name, f"{idx:040x}"),
        )
        con.execute("insert into links(source_id, release) values(?,?)", (source_id, idx))
    con.commit()
    con.close()


def test_swarmholler_marks_whole_archive_release_not_selectable(tmp_path: Path) -> None:
    script, _ = _fake_cli(tmp_path)
    _write_releases_db(
        tmp_path / "releases.db",
        {
            5747005: "pilimi-zlib-5730000-5749999.torrent",
            17950000: "pilimi-zlib2-17950000-18039999.torrent",
        },
    )
    service = _service(tmp_path, script)
    assert service.resource_ready("books", md5="a" * 32, source_id="5747005") == (
        True,
        None,
    )
    assert service.resource_ready("books", md5="b" * 32, source_id="17950000") == (
        False,
        "release_archive_not_selectable",
    )
