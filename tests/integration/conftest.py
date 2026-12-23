"""集成测试夹具：需要 PostgreSQL（OBS_TEST_DATABASE_URL），缺失时自动跳过。"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from obs_api.container import Container
from obs_api.main import create_app
from obs_api.settings import Settings
from sqlalchemy import text

REPO_ROOT = Path(__file__).resolve().parents[2]


def _test_url() -> str | None:
    return os.environ.get("OBS_TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def schema():
    url = _test_url()
    if not url:
        pytest.skip("integration tests require OBS_TEST_DATABASE_URL")
    os.environ["OBS_DATABASE_URL"] = url

    from alembic import command
    from alembic.config import Config

    api_dir = REPO_ROOT / "apps" / "api"
    config = Config(str(api_dir / "alembic.ini"))
    config.set_main_option("script_location", str(api_dir / "alembic"))
    command.upgrade(config, "head")
    yield url


@pytest_asyncio.fixture
async def container(schema):
    settings = Settings(
        database_url=schema,
        redis_url="redis://127.0.0.1:6399/0",  # 不可达 → 自动回退进程内缓存/限流/熔断
        config_dir=str(REPO_ROOT / "config"),
        mode="private",
        # 集成测试默认不访问外部 Wikidata；需要测试翻译兜底时在用例中注入替身
        enable_translation_lookup=False,
    )
    container = Container(settings)
    await container.startup()
    async with container.engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE work, edition, resource, access_point, identifier, source, "
                "work_merge, edit_log, review_queue, sync_state, feedback, index_doc CASCADE"
            )
        )
    await container.ensure_sources()
    try:
        yield container
    finally:
        await container.shutdown()


@pytest_asyncio.fixture
async def client(container):
    app = create_app(container=container)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


def disable_live_network(container: Container) -> None:
    """把所有实时连接器的 search 替换为返回空结果，避免测试访问外网。"""
    from obs_core.models import AdapterSearchResult

    for adapter in container.registry.live():

        async def empty_search(query, _adapter=adapter):
            return AdapterSearchResult(source_id=_adapter.manifest.id, records=[])

        adapter.search = empty_search  # type: ignore[method-assign]
