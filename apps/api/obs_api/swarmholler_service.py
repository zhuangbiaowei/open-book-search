"""Swarmholler 本地搜索与下载服务（通过本机 Swarmholler CLI 执行）。

- 搜索：调用 `<catalog_dir>/swarmholler --json ...`，返回结构化书目结果；
- 下载：调用 `swarmholler --get <md5> --source-id <source_id> --output-dir <dir>`，
  以后台任务运行并轮询状态；文件由 Swarmholler 保存到本机下载目录，
  OpenBookSearch 不代理、不托管、不对外分发文件。

默认读取 `config/sources.yaml` 中 `swarmholler.options`：
`catalog_dir` / `catalog_dir_env` / `cli_path` / `download_dir` / `download_enabled`。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from obs_core.ulid import new_ulid

logger = logging.getLogger(__name__)

MD5_RE = re.compile(r"^[0-9a-fA-F]{32}$")
ALLOWED_CATALOGS = {"all", "native", "books", "libgen", "zlib3", "iacr", "arxiv"}
VERIFIED_PATH_RE = re.compile(r"^Verified\s+(.+)$", re.MULTILINE)
ARIA2_PROGRESS_RE = re.compile(
    r"([0-9.]+\s*[KMGTP]?i?B)\s*/\s*([0-9.]+\s*[KMGTP]?i?B)\s*\((\d+)%\)"
)
SIZE_RE = re.compile(r"([0-9.]+)\s*([KMGTP]?i?B)")
DEFAULT_CATALOG_DIR = "/home/zhuangbiaowei/Projects/swarmholler"
# 这些 release 的种子是整包 tar 归档（如 pilimi-zlib2-*.torrent 只含一个 .tar），
# Swarmholler CLI 无法只取其中单个文件，会在 retrieval.select 阶段拒绝下载整包。
_UNSUPPORTED_ARCHIVE_RELEASE_PREFIXES = ("pilimi-zlib2-",)


def _parse_size(value: str) -> int | None:
    match = SIZE_RE.search(value)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2).lower()
    factors = {
        "b": 1,
        "kb": 1000,
        "kib": 1024,
        "mb": 1000**2,
        "mib": 1024**2,
        "gb": 1000**3,
        "gib": 1024**3,
        "tb": 1000**4,
        "tib": 1024**4,
        "pb": 1000**5,
        "pib": 1024**5,
    }
    return int(number * factors.get(unit, 1))


class SwarmhollerError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class DownloadJob:
    id: str
    md5: str
    source_id: str
    timeout: int
    status: str = "queued"
    phase: str = "queued"
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    started_at: str | None = None
    finished_at: str | None = None
    last_update_at: str | None = None
    returncode: int | None = None
    path: str | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""
    error: str | None = None
    resource_id: str | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    progress: float | None = None
    # aria2 已输出过进度行时，以其字节/百分比为准，避免稀疏文件 st_size 虚高覆盖
    has_cli_progress: bool = False
    # 实际临时文件分配块估算字节（用于无进展/卡死检测）
    observed_bytes: int = 0
    last_progress_at: str | None = None
    stalled_seconds: float = 0.0
    # 连续无文件大小增长超过该秒数后，前端显示“取消”按钮；不会自动停止下载
    stall_timeout: float = 180.0
    cancel_requested: bool = field(default=False, repr=False, compare=False)
    process: Any | None = field(default=None, repr=False, compare=False)
    task: Any | None = field(default=None, repr=False, compare=False)

    def _elapsed_seconds(self) -> float | None:
        if not self.started_at:
            return None
        try:
            started = datetime.fromisoformat(self.started_at)
            finished = (
                datetime.fromisoformat(self.finished_at)
                if self.finished_at
                else datetime.now(UTC)
            )
            return round(max(0.0, (finished - started).total_seconds()), 1)
        except ValueError:
            return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "md5": self.md5,
            "source_id": self.source_id,
            "resource_id": self.resource_id,
            "timeout": self.timeout,
            "status": self.status,
            "phase": self.phase,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "last_update_at": self.last_update_at,
            "elapsed_seconds": self._elapsed_seconds(),
            "returncode": self.returncode,
            "path": self.path,
            "downloaded_bytes": self.downloaded_bytes,
            "total_bytes": self.total_bytes,
            "progress": self.progress,
            "last_progress_at": self.last_progress_at,
            "stalled_seconds": self.stalled_seconds,
            "stall_timeout_seconds": self.stall_timeout,
            "cancel_available": bool(
                self.status in {"queued", "running"}
                and self.stalled_seconds >= self.stall_timeout
            ),
            "stdout": self.stdout_tail,
            "stderr": self.stderr_tail,
            "error": self.error,
        }


class SwarmhollerService:
    def __init__(
        self,
        *,
        catalog_dir: str | Path = DEFAULT_CATALOG_DIR,
        cli_path: str | Path | None = None,
        download_dir: str | Path | None = None,
        download_enabled: bool = True,
        search_timeout_seconds: float = 30.0,
        max_jobs: int = 100,
        max_timeout_seconds: int = 7 * 24 * 3600,
        stall_timeout_seconds: float = 180.0,
    ) -> None:
        self.catalog_dir = Path(catalog_dir)
        self.cli_path = Path(cli_path) if cli_path else self.catalog_dir / "swarmholler"
        self.download_dir = Path(download_dir) if download_dir else self.catalog_dir / "downloads"
        self.download_enabled = download_enabled
        self.search_timeout_seconds = search_timeout_seconds
        self.max_jobs = max(10, max_jobs)
        self.max_timeout_seconds = max_timeout_seconds
        self.stall_timeout_seconds = float(stall_timeout_seconds)
        self._jobs: dict[str, DownloadJob] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._semaphore = asyncio.Semaphore(2)

    @staticmethod
    def _cli_error_message(output: str, fallback: str) -> str:
        lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
        for line in reversed(lines):
            if "swarmholler: error:" in line:
                return line.split("swarmholler: error:", 1)[1].strip()
        return (lines[-1] if lines else fallback)[:400]

    @staticmethod
    def _enrich_download_error(detail: str) -> str:
        if "Connection refused" in detail or "Errno 111" in detail:
            env_lower = {key.lower(): value for key, value in os.environ.items()}
            proxy = (
                env_lower.get("https_proxy")
                or env_lower.get("http_proxy")
                or env_lower.get("all_proxy")
            )
            if proxy:
                return (
                    f"获取种子元数据失败：代理 {proxy} 连接被拒绝。"
                    "请确认本地代理已启动，或清除 http_proxy/https_proxy/all_proxy "
                    f"环境变量后重启 API；原始错误：{detail}"
                )
            return (
                "获取种子元数据失败：连接被拒绝（可能是网络/代理不可达）；"
                f"原始错误：{detail}"
            )
        return detail

    # -- 状态 --------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        cli_exists = self.cli_path.is_file()
        return {
            "catalog_dir": str(self.catalog_dir),
            "cli_path": str(self.cli_path),
            "cli_exists": cli_exists,
            "cli_executable": cli_exists and os.access(self.cli_path, os.X_OK),
            "releases_db_exists": (self.catalog_dir / "releases.db").is_file(),
            "download_ready": bool(
                cli_exists
                and self.download_enabled
                and (self.catalog_dir / "releases.db").is_file()
            ),
            "download_dir": str(self.download_dir),
            "download_dir_exists": self.download_dir.is_dir(),
            "download_enabled": self.download_enabled,
            "catalogs": {
                name: (self.catalog_dir / f"{name}.db").is_file()
                for name in ("swarmholler", "libgen", "zlib3", "arxiv", "papers")
            },
        }

    # -- 搜索 --------------------------------------------------------------

    async def search(
        self,
        *,
        q: str = "",
        title: str = "",
        author: str = "",
        catalog: str = "all",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        if catalog not in ALLOWED_CATALOGS:
            raise SwarmhollerError(
                "OBS-SH-002",
                f"unsupported catalog: {catalog}; allowed: {sorted(ALLOWED_CATALOGS)}",
                422,
            )
        if not (q.strip() or title.strip() or author.strip()):
            raise SwarmhollerError("OBS-SH-002", "q, title or author is required", 422)
        if not self.cli_path.is_file():
            raise SwarmhollerError(
                "OBS-SH-001", f"swarmholler CLI not found: {self.cli_path}", 503
            )
        limit = max(1, min(100, int(limit)))
        args: list[str] = [
            str(self.cli_path),
            "--json",
            "--catalog",
            catalog,
            "-n",
            str(limit),
        ]
        if title.strip():
            args.extend(["--title", title.strip()])
        if author.strip():
            args.extend(["--author", author.strip()])
        if q.strip():
            args.extend(["--", q.strip()])
        stdout, stderr, returncode = await self._run_command(
            args, timeout=self.search_timeout_seconds
        )
        if returncode != 0:
            detail = self._cli_error_message(stderr or stdout, "unknown error")
            raise SwarmhollerError(
                "OBS-SH-003",
                f"swarmholler search failed (exit {returncode}): {detail}",
                502,
            )
        try:
            rows = json.loads(stdout or "[]")
        except json.JSONDecodeError as exc:
            raise SwarmhollerError(
                "OBS-SH-004", f"invalid JSON from swarmholler: {stdout[:200]}", 502
            ) from exc
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)][:limit]

    # -- 下载 --------------------------------------------------------------

    def catalog_ready(self, catalog: str = "books") -> tuple[bool, str | None]:
        """返回某目录是否具备通过 Swarmholler CLI 下载的条件与不可用原因。"""
        if not self.download_enabled:
            return False, "downloads_disabled"
        if not self.cli_path.is_file() or not os.access(self.cli_path, os.X_OK):
            return False, "cli_missing"
        if catalog == "libgen":
            if not (self.catalog_dir / "aa-index" / "torrents.json").is_file():
                return False, "torrents_inventory_missing"
        elif catalog == "books":
            if not (self.catalog_dir / "releases.db").is_file():
                return False, "releases_db_missing"
        elif catalog == "zlib3" and not (self.catalog_dir / "zlib3.db").is_file():
            return False, "zlib3_index_missing"
        return True, None

    def _release_name_for_source_id(self, source_id: str | int | None) -> str | None:
        """查询 releases.db 中某 source_id 对应的 release 文件名（仅 books 目录使用）。"""
        if source_id is None:
            return None
        try:
            sid = int(str(source_id).strip())
        except (TypeError, ValueError):
            return None
        db_path = self.catalog_dir / "releases.db"
        if not db_path.is_file():
            return None
        try:
            uri = db_path.resolve().as_uri() + "?mode=ro"
            with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=2.0)) as db:
                row = db.execute(
                    "select r.name from links l join releases r on r.id=l.release "
                    "where l.source_id=? limit 1",
                    (sid,),
                ).fetchone()
        except (sqlite3.Error, OSError):
            return None
        return str(row[0]) if row and row[0] else None

    def resource_ready(
        self,
        catalog: str = "books",
        *,
        md5: str | None = None,
        source_id: str | int | None = None,
    ) -> tuple[bool, str | None]:
        """返回具体资源是否可通过 Swarmholler CLI 执行单文件下载及不可用原因。"""
        ready, reason = self.catalog_ready(catalog)
        if not ready:
            return ready, reason
        if catalog == "books":
            release_name = self._release_name_for_source_id(source_id)
            if release_name and release_name.startswith(_UNSUPPORTED_ARCHIVE_RELEASE_PREFIXES):
                return False, "release_archive_not_selectable"
        return True, None

    def find_active_job(self, md5: str, source_id: str) -> dict[str, Any] | None:
        digest = (md5 or "").strip().lower()
        sid = str(source_id).strip()
        for job in self._jobs.values():
            if job.md5 == digest and job.source_id == sid and job.status in {
                "queued",
                "running",
                "done",
            }:
                payload = job.as_dict()
                payload["duplicate"] = True
                return payload
        return None

    def start_download(
        self,
        *,
        md5: str,
        source_id: str | int | None,
        timeout: int | None = None,
        resource_id: str | None = None,
        stall_timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not self.download_enabled:
            raise SwarmhollerError("OBS-SH-005", "swarmholler downloads are disabled", 403)
        if not self.cli_path.is_file():
            raise SwarmhollerError(
                "OBS-SH-001", f"swarmholler CLI not found: {self.cli_path}", 503
            )
        digest = (md5 or "").strip().lower()
        if not MD5_RE.fullmatch(digest):
            raise SwarmhollerError("OBS-SH-002", "md5 must be a 32-digit hex string", 422)
        if source_id is None or str(source_id).strip() == "":
            raise SwarmhollerError("OBS-SH-002", "source_id is required for download", 422)
        if timeout is None:
            timeout_value = self.max_timeout_seconds
        else:
            try:
                timeout_value = int(timeout)
            except (TypeError, ValueError) as exc:
                raise SwarmhollerError("OBS-SH-002", "timeout must be an integer", 422) from exc
            timeout_value = max(1, min(self.max_timeout_seconds, timeout_value))
        stall_value = max(
            0.1,
            float(self.stall_timeout_seconds if stall_timeout_seconds is None else stall_timeout_seconds),
        )
        existing = self.find_active_job(digest, str(source_id).strip())
        if existing is not None:
            return existing
        job = DownloadJob(
            id=new_ulid(),
            md5=digest,
            source_id=str(source_id).strip(),
            timeout=timeout_value,
            resource_id=resource_id,
            stall_timeout=stall_value,
        )
        self._jobs[job.id] = job
        self._prune_jobs()
        task = asyncio.create_task(self._run_download(job))
        job.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        payload = job.as_dict()
        payload["duplicate"] = False
        return payload

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        return job.as_dict() if job is not None else None

    def list_jobs(self) -> list[dict[str, Any]]:
        return [job.as_dict() for job in sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)]

    @staticmethod
    def _kill_process_tree(process: Any | None) -> None:
        if process is None or getattr(process, "returncode", None) is not None:
            return
        try:
            if hasattr(os, "killpg"):
                os.killpg(process.pid, signal.SIGKILL)
            else:  # pragma: no cover - 非 POSIX 兜底
                process.kill()
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(ProcessLookupError, OSError):
                process.kill()

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        """用户取消下载：终止子进程并把任务标记为 cancelled（不再自动恢复）。"""
        job = self._jobs.get(job_id)
        if job is None:
            return None
        if job.status in {"done", "error", "cancelled"}:
            return job.as_dict()
        job.cancel_requested = True
        process = job.process
        if process is not None and getattr(process, "returncode", None) is None:
            self._kill_process_tree(process)
        elif job.task is not None and not job.task.done():
            job.task.cancel()
        now = datetime.now(UTC).isoformat()
        job.status = "cancelled"
        job.phase = "cancelled"
        job.finished_at = now
        job.last_update_at = now
        job.error = None
        return job.as_dict()

    async def wait_for_job(self, job_id: str) -> dict[str, Any] | None:
        """测试/优雅关闭：等待下载任务完成。"""
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return self.get_job(job_id)

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

    @staticmethod
    def _apply_progress_line(job: DownloadJob, line: str) -> None:
        match = ARIA2_PROGRESS_RE.search(line)
        if match:
            downloaded = _parse_size(match.group(1))
            total = _parse_size(match.group(2))
            percent = int(match.group(3))
            if downloaded is not None:
                if job.has_cli_progress:
                    job.downloaded_bytes = max(downloaded, job.downloaded_bytes or 0)
                else:
                    job.downloaded_bytes = downloaded
            if total is not None and total > 0:
                job.total_bytes = total
            job.progress = max(0.0, min(1.0, percent / 100.0))
            job.has_cli_progress = True
            job.phase = "downloading"
            job.last_update_at = datetime.now(UTC).isoformat()
            return
        lowered = line.lower()
        if "resolving" in lowered or "manifest" in lowered or "fetching" in lowered:
            if job.phase in {"queued", "resolving"}:
                job.phase = "resolving"
                job.last_update_at = datetime.now(UTC).isoformat()
        elif "verified" in lowered:
            job.phase = "verifying"
            job.last_update_at = datetime.now(UTC).isoformat()

    async def _read_stream(
        self, stream: asyncio.StreamReader | None, job: DownloadJob, name: str
    ) -> str:
        if stream is None:
            return ""
        chunks: list[str] = []
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip("\r\n")
            chunks.append(text + "\n")
            if name == "stdout":
                job.stdout_tail = (job.stdout_tail + text + "\n")[-4000:]
            else:
                job.stderr_tail = (job.stderr_tail + text + "\n")[-4000:]
            self._apply_progress_line(job, text)
        return "".join(chunks)

    async def _monitor_download_dir(
        self, job: DownloadJob, preexisting: set[Path]
    ) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                dirs = [
                    path
                    for path in self.download_dir.glob(".swarmholler-*")
                    if path.is_dir() and path not in preexisting
                ]
                if not dirs:
                    continue
                downloaded = 0
                for folder in dirs:
                    for file_path in folder.rglob("*"):
                        try:
                            if file_path.is_file() and file_path.suffix != ".aria2":
                                stat = file_path.stat()
                                # 稀疏文件用实际分配块，避免文件长度提前虚高
                                allocated = getattr(stat, "st_blocks", 0) * 512
                                downloaded += allocated if allocated > 0 else stat.st_size
                        except OSError:
                            continue
                if downloaded > job.observed_bytes:
                    job.observed_bytes = downloaded
                if job.has_cli_progress:
                    # aria2 进度行是展示进度权威值；observed_bytes 仅用于卡死检测
                    if downloaded > 0:
                        job.last_update_at = datetime.now(UTC).isoformat()
                    continue
                if downloaded > 0 or job.phase == "queued":
                    job.phase = "downloading"
                    job.downloaded_bytes = downloaded
                    if job.total_bytes and job.total_bytes > 0:
                        job.progress = min(1.0, downloaded / job.total_bytes)
                    job.last_update_at = datetime.now(UTC).isoformat()
            except Exception:  # noqa: BLE001 - 进度扫描失败不影响下载
                continue

    async def _run_download(self, job: DownloadJob) -> None:
        job.status = "running"
        job.phase = "resolving"
        job.started_at = datetime.now(UTC).isoformat()
        job.last_update_at = job.started_at
        self.download_dir.mkdir(parents=True, exist_ok=True)
        args = [
            str(self.cli_path),
            "--get",
            job.md5,
            "--source-id",
            job.source_id,
            "--output-dir",
            str(self.download_dir),
            "--timeout",
            str(job.timeout),
        ]
        async with self._semaphore:
            if job.cancel_requested:
                return
            preexisting = set(self.download_dir.glob(".swarmholler-*"))
            process = await asyncio.create_subprocess_exec(
                *args,
                cwd=str(self.catalog_dir) if self.catalog_dir.is_dir() else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=os.environ.copy(),
                start_new_session=True,
            )
            job.process = process
            if job.cancel_requested:
                self._kill_process_tree(process)
            stdout_task = asyncio.create_task(self._read_stream(process.stdout, job, "stdout"))
            stderr_task = asyncio.create_task(self._read_stream(process.stderr, job, "stderr"))
            monitor_task = asyncio.create_task(self._monitor_download_dir(job, preexisting))
            try:
                started_mono = time.monotonic()
                last_progress_mono = started_mono
                last_observed = 0
                last_reported = 0
                job.last_progress_at = job.started_at
                while True:
                    try:
                        await asyncio.wait_for(process.wait(), timeout=0.5)
                        break
                    except TimeoutError:
                        pass
                    except asyncio.CancelledError:
                        self._kill_process_tree(process)
                        with contextlib.suppress(Exception):
                            await process.wait()
                        stdout_task.cancel()
                        stderr_task.cancel()
                        job.status = "error"
                        job.phase = "failed"
                        job.error = "download cancelled (service shutdown)"
                        job.finished_at = datetime.now(UTC).isoformat()
                        job.last_update_at = job.finished_at
                        raise
                    observed = max(job.observed_bytes, job.downloaded_bytes or 0)
                    reported = job.downloaded_bytes or 0
                    if observed > last_observed or reported > last_reported:
                        last_observed = max(last_observed, observed)
                        last_reported = max(last_reported, reported)
                        last_progress_mono = time.monotonic()
                        job.last_progress_at = datetime.now(UTC).isoformat()
                        job.stalled_seconds = 0.0
                    else:
                        stalled = time.monotonic() - last_progress_mono
                        job.stalled_seconds = round(stalled, 1)
                        # 没有自动超时：只有用户显式点击“取消”才会终止任务
                stdout_result, stderr_result = await asyncio.gather(
                    stdout_task, stderr_task, return_exceptions=True
                )
                stdout = stdout_result if isinstance(stdout_result, str) else job.stdout_tail
                stderr = stderr_result if isinstance(stderr_result, str) else job.stderr_tail
                returncode = int(process.returncode or 0)
            finally:
                monitor_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await monitor_task
                job.process = None
        if job.cancel_requested:
            job.status = "cancelled"
            job.phase = "cancelled"
            job.error = None
            job.returncode = returncode
            job.finished_at = job.finished_at or datetime.now(UTC).isoformat()
            job.last_update_at = job.finished_at
            return
        job.returncode = returncode
        job.finished_at = datetime.now(UTC).isoformat()
        job.last_update_at = job.finished_at
        if returncode == 0:
            job.phase = "verifying"
            match = VERIFIED_PATH_RE.search(stdout or "")
            job.path = match.group(1).strip() if match else None
            job.status = "done"
            job.phase = "completed"
            job.progress = 1.0
            if job.downloaded_bytes is None and job.path:
                with contextlib.suppress(OSError):
                    job.downloaded_bytes = Path(job.path).stat().st_size
            if job.total_bytes is None and job.downloaded_bytes is not None:
                job.total_bytes = job.downloaded_bytes
        else:
            job.status = "error"
            job.phase = "failed"
            detail = self._cli_error_message(stderr or stdout, "")
            detail = self._enrich_download_error(detail)
            if "No unique release mapped" in detail and not (self.catalog_dir / "releases.db").is_file():
                detail = (
                    "缺少 releases.db 映射，无法定位种子（请按 swarmholler/USAGE.md §5.6 构建映射后重试）；"
                    f"原始错误：{detail}"
                )
            job.error = f"swarmholler exit {returncode}: {detail}" if detail else f"swarmholler exit {returncode}"

    async def _run_command(
        self, args: list[str], *, timeout: float
    ) -> tuple[str, str, int]:
        process = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(self.catalog_dir) if self.catalog_dir.is_dir() else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=os.environ.copy(),
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(Exception):
                await process.wait()
            raise SwarmhollerError(
                "OBS-SH-006", f"command timed out after {timeout}s", 504
            ) from None
        return (
            (stdout_b or b"").decode("utf-8", errors="replace"),
            (stderr_b or b"").decode("utf-8", errors="replace"),
            int(process.returncode or 0),
        )

    def _prune_jobs(self) -> None:
        if len(self._jobs) <= self.max_jobs:
            return
        finished = sorted(
            (job for job in self._jobs.values() if job.status in {"done", "error"}),
            key=lambda j: j.created_at,
        )
        for job in finished[: len(self._jobs) - self.max_jobs]:
            self._jobs.pop(job.id, None)
