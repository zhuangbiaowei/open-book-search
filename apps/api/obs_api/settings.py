"""应用配置：全部来自环境变量（前缀 OBS_）与可选 .env。"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _repo_root() -> Path:
    # apps/api/obs_api/settings.py → 仓库根
    return Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OBS_", env_file=".env", extra="ignore")

    mode: str = "private"  # public | private | readonly
    database_url: str = "postgresql+psycopg://obs:obs@localhost:5432/obs"
    redis_url: str = "redis://localhost:6379/0"
    config_dir: str = str(_repo_root() / "config")

    api_key: str | None = None
    public_rate_limit_per_minute: int = 120
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    request_budget_ms: int = 1800
    search_candidate_limit: int = 80
    # 跨语言书名翻译查找（Wikidata）：别名表未命中且搜索无结果时的通用兜底
    enable_translation_lookup: bool = True
    translation_timeout_seconds: float = 2.5
    live_records_per_source: int = 8
    query_cache_ttl_seconds: int = 60
    source_record_ttl_days: int = 7
    availability_stale_hours: int = 24

    # 配置文件热加载轮询间隔（秒）；0 表示关闭
    config_watch_interval_seconds: float = 10.0

    # 后台任务
    sync_interval_hours: int = 24
    enable_availability_probe: bool = True

    log_level: str = "INFO"

    @property
    def ranking_config_path(self) -> Path:
        return Path(self.config_dir) / "ranking.yaml"

    @property
    def resolve_config_path(self) -> Path:
        return Path(self.config_dir) / "resolve.yaml"

    @property
    def sources_config_path(self) -> Path:
        return Path(self.config_dir) / "sources.yaml"

    @property
    def aliases_config_path(self) -> Path:
        return Path(self.config_dir) / "aliases.yaml"

    @property
    def is_readonly(self) -> bool:
        return self.mode == "readonly"
