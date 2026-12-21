"""M7/M8 集成测试：/metrics、配置热加载、同步健壮性、复核队列。"""

from __future__ import annotations

import shutil
from pathlib import Path

import httpx
import pytest
import yaml
from obs_adapters.base import AdapterError
from obs_adapters.config import set_source_enabled
from obs_api.container import Container
from obs_api.ingest import _record_to_json
from obs_api.main import create_app
from obs_api.models import Edition, Resource, ReviewQueue, SyncState, Work
from obs_api.review import approve_review, list_edits, list_reviews, reject_review
from obs_api.settings import Settings
from obs_core.models import (
    AccessType,
    AdapterAccessPoint,
    AdapterRecord,
    Format,
    Query,
    SyncBatch,
)
from obs_core.ulid import new_ulid
from sqlalchemy import func, select

from tests.integration.conftest import disable_live_network

REPO_ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


def _pride_gutenberg() -> AdapterRecord:
    return AdapterRecord(
        source_id="gutenberg",
        source_record_id="1342",
        title="Pride and Prejudice",
        authors=["Austen, Jane"],
        language="en",
        subjects=["Courtship -- Fiction"],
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
    )


def _pride_openlibrary() -> AdapterRecord:
    return AdapterRecord(
        source_id="openlibrary",
        source_record_id="OL66554W",
        title="Pride and Prejudice",
        authors=["Jane Austen"],
        language="en",
        published_year=1813,
        isbn13="9780141439518",
        access_points=[
            AdapterAccessPoint(
                access_type=AccessType.FREE_ONLINE_READ,
                url="https://archive.org/details/prideandprejudice00aust",
            )
        ],
        metadata_license="cc0",
        source_url="https://openlibrary.org/works/OL66554W",
    )


# ---------------------------------------------------------------------------
# /metrics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_search_source_and_index_metrics(container, client):
    disable_live_network(container)
    await container.ingest.ingest_records([_pride_gutenberg()])

    first = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert first.status_code == 200
    assert first.json()["partial"] is False
    second = await client.get("/api/v1/search", params={"q": "pride and prejudice"})
    assert second.status_code == 200
    assert second.json()["cache"] == "hit"

    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    text = response.text

    assert "# TYPE obs_search_requests_total counter" in text
    assert 'obs_search_requests_total{outcome="ok",partial="false"}' in text
    assert "# TYPE obs_search_duration_seconds histogram" in text
    assert 'obs_search_duration_seconds_bucket{stage="federation"' in text
    assert 'obs_source_requests_total{outcome="ok",source_id="gutenberg"}' in text
    assert 'obs_source_duration_seconds_count{source_id="gutenberg"}' in text
    assert "obs_search_cache_hits_total 1" in text
    assert "obs_index_docs_total 1" in text
    assert 'obs_access_points_total{status="pending"} 1' in text
    assert 'obs_source_health{source_id="gutenberg",status="ok"} 1' in text
    assert 'obs_source_circuit_state{source_id="gutenberg"} 0' in text


# ---------------------------------------------------------------------------
# 配置热加载（M7）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_reload_endpoint_and_readonly_rejection(container, client):
    response = await client.post("/api/v1/admin/reload")
    assert response.status_code == 200
    payload = response.json()
    assert "reloaded_at" in payload
    assert "ranking_version" in payload
    assert payload["sources"]["gutenberg"] is True
    assert payload["alias_groups"]["titles"] >= 15

    readonly_settings = container.settings.model_copy(update={"mode": "readonly"})
    readonly_app = create_app(container=container, settings=readonly_settings)
    transport = httpx.ASGITransport(app=readonly_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        blocked = await http_client.post("/api/v1/admin/reload")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "OBS-AUTH-002"


@pytest.mark.asyncio
async def test_reload_applies_source_disable_and_ranking_changes_without_restart(tmp_path, schema):
    config_dir = tmp_path / "config"
    shutil.copytree(REPO_ROOT / "config", config_dir)
    settings = Settings(
        database_url=schema,
        redis_url="redis://127.0.0.1:6399/0",
        config_dir=str(config_dir),
        mode="private",
    )
    container = Container(settings)
    await container.startup()
    try:
        disable_live_network(container)
        await container.ingest.ingest_records([_pride_gutenberg()])

        ids_before = [m.id for m in container.registry.enabled_manifests()]
        assert "gutenberg" in ids_before

        set_source_enabled(config_dir / "sources.yaml", "gutenberg", False)
        ranking_path = config_dir / "ranking.yaml"
        ranking = yaml.safe_load(ranking_path.read_text(encoding="utf-8"))
        ranking["version"] = "v9-test"
        ranking["min_title_match"] = 0.5
        ranking_path.write_text(yaml.safe_dump(ranking, allow_unicode=True), encoding="utf-8")

        summary = await container.reload_config()
        assert summary["sources"]["gutenberg"] is False
        assert summary["ranking_version"] == "v9-test"
        assert summary["min_title_match"] == 0.5

        adapter = container.registry.get("gutenberg")
        assert adapter is not None and adapter.config.enabled is False
        assert "gutenberg" not in [m.id for m in container.registry.enabled_manifests()]

        result = await container.search_service.search(Query(text="pride and prejudice"))
        assert result["rank_config_version"] == "v9-test"
        assert len(result["results"]) == 1
    finally:
        await container.shutdown()


# ---------------------------------------------------------------------------
# 同步健壮性（M8）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sync_restarts_from_scratch_on_expired_resumption_token(container):
    adapter = container.registry.get("doab")
    assert adapter is not None
    async with container.session_factory() as session:
        session.add(SyncState(source_id="doab", cursor="expired-token", status="paused"))
        await session.commit()

    calls: list[str | None] = []

    async def fake_sync(cursor=None):
        calls.append(cursor)
        if cursor == "expired-token":
            raise AdapterError("OAI error: badResumptionToken", "doab")
        return SyncBatch(records=[], next_cursor="c2", done=False)

    adapter.sync_metadata = fake_sync  # type: ignore[method-assign]
    stats = await container.sync_service.sync_source("doab", max_batches=1)
    assert calls == ["expired-token", None]
    assert stats["batches"] == 1
    assert stats["cursor"] == "c2"
    assert stats["status"] == "paused"
    assert stats["error"] is None
    async with container.session_factory() as session:
        state = await session.get(SyncState, "doab")
        assert state is not None and state.cursor == "c2" and state.status == "paused"


@pytest.mark.asyncio
async def test_sync_time_budget_pauses_before_next_batch(container):
    adapter = container.registry.get("doab")
    assert adapter is not None
    calls = 0

    async def fake_sync(cursor=None):
        nonlocal calls
        calls += 1
        return SyncBatch(records=[], next_cursor="next", done=False)

    adapter.sync_metadata = fake_sync  # type: ignore[method-assign]
    stats = await container.sync_service.sync_source("doab", max_batches=5, max_seconds=0.0)
    assert stats["batches"] == 0
    assert stats["status"] == "paused"
    assert calls == 0
    async with container.session_factory() as session:
        state = await session.get(SyncState, "doab")
        assert state is not None and state.status == "paused"


# ---------------------------------------------------------------------------
# 复核队列与审计（M8）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_review_approve_and_reject_flow(container):
    ingest_results = await container.ingest.ingest_records([_pride_gutenberg()])
    work_id = ingest_results[0].work_id

    review_one = new_ulid()
    review_two = new_ulid()
    record_payload = _record_to_json(_pride_openlibrary())
    async with container.session_factory() as session:
        session.add_all(
            [
                ReviewQueue(
                    id=review_one,
                    source_id="openlibrary",
                    source_record_id="OL66554W",
                    candidate_work_id=work_id,
                    score=0.78,
                    reason="similarity_in_review_band",
                    record=record_payload,
                ),
                ReviewQueue(
                    id=review_two,
                    source_id="openlibrary",
                    source_record_id="OL_OTHER",
                    candidate_work_id=work_id,
                    score=0.74,
                    reason="similarity_in_review_band",
                    record={**record_payload, "source_record_id": "OL_OTHER"},
                ),
            ]
        )
        await session.commit()

    open_items = await list_reviews(container.session_factory, status="open")
    assert {item["id"] for item in open_items} == {review_one, review_two}
    assert all(item["title"] == "Pride and Prejudice" for item in open_items)

    approved = await approve_review(container.ingest, review_one)
    assert approved["status"] == "approved"
    assert approved["work_id"] == work_id
    assert approved["decision"] == "review_approved"

    async with container.session_factory() as session:
        editions = await session.scalar(
            select(func.count()).select_from(Edition).where(Edition.work_id == work_id)
        )
        resources = await session.scalar(select(func.count()).select_from(Resource))
        assert editions == 2
        assert resources == 2
        works = await session.scalar(select(func.count()).select_from(Work))
        assert works == 1

    rejected = await reject_review(container.session_factory, review_two)
    assert rejected["status"] == "rejected"
    with pytest.raises(ValueError):
        await approve_review(container.ingest, review_two)

    assert await list_reviews(container.session_factory, status="open") == []
    assert len(await list_reviews(container.session_factory, status="approved")) == 1
    assert len(await list_reviews(container.session_factory, status="all")) == 2

    edits = await list_edits(container.session_factory, work_id)
    actions = [entry["action"] for entry in edits]
    assert "work_created" in actions
    assert "work_merged_by_review" in actions
    assert await container.index.count() == 1


@pytest.mark.asyncio
async def test_sources_endpoint_includes_sync_state(container, client):
    adapter = container.registry.get("doab")
    assert adapter is not None

    async def fake_sync(cursor=None):
        return SyncBatch(records=[], next_cursor=None, done=True)

    adapter.sync_metadata = fake_sync  # type: ignore[method-assign]
    stats = await container.sync_service.sync_source("doab", max_batches=2)
    assert stats["status"] == "idle"

    payload = (await client.get("/api/v1/sources")).json()
    by_id = {source["id"]: source for source in payload["sources"]}
    sync_info = by_id["doab"]["sync"]
    assert sync_info is not None
    assert sync_info["status"] == "idle"
    assert sync_info["checkpoint_at"] is not None
    assert by_id["gutenberg"]["sync"] is None
