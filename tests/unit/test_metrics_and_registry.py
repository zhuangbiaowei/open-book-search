from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from obs_adapters.config import load_source_configs, set_source_enabled
from obs_adapters.registry import load_builtin_adapters
from obs_api.metrics import Metrics
from obs_sdk import RegistryError, load_registry, registry_entries, verify_registry

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def test_metrics_render_counter_gauge_histogram() -> None:
    metrics = Metrics()
    metrics.describe("obs_demo_total", "demo counter", "counter")
    metrics.inc_counter("obs_demo_total", {"outcome": "ok"})
    metrics.inc_counter("obs_demo_total", {"outcome": "ok"}, 2)
    metrics.set_gauge("obs_demo_gauge", 3.5, {"source_id": 'a"b'})
    metrics.observe_histogram("obs_demo_duration_seconds", 0.3, {"stage": "index"})
    text = metrics.render()

    assert "# HELP obs_demo_total demo counter" in text
    assert "# TYPE obs_demo_total counter" in text
    assert 'obs_demo_total{outcome="ok"} 3' in text
    assert 'obs_demo_gauge{source_id="a\\"b"} 3.5' in text
    assert "# TYPE obs_demo_duration_seconds histogram" in text
    assert 'obs_demo_duration_seconds_bucket{stage="index",le="0.5"} 1' in text
    assert 'obs_demo_duration_seconds_bucket{stage="index",le="+Inf"} 1' in text
    assert 'obs_demo_duration_seconds_count{stage="index"} 1' in text
    assert "obs_demo_duration_seconds_sum{stage=\"index\"} 0.300000" in text


def test_metrics_snapshot_and_gauge_default() -> None:
    metrics = Metrics()
    metrics.set_gauge("obs_only_gauge", 1.0)
    metrics.inc_counter("obs_c", {"k": "v"})
    snapshot = metrics.snapshot()
    assert snapshot["gauges"]["obs_only_gauge{}"] == 1.0
    assert snapshot["counters"]["obs_c{'k': 'v'}"] == 1.0
    # 直方图按 le 累加
    metrics.observe_histogram("obs_h", 2.5)
    metrics.observe_histogram("obs_h", 0.2)
    text = metrics.render()
    assert 'obs_h_bucket{le="0.25"} 1' in text
    assert 'obs_h_bucket{le="3"} 2' in text
    assert 'obs_h_count 2' in text


# ---------------------------------------------------------------------------
# Connector Registry
# ---------------------------------------------------------------------------


def _registry_payload(connectors: list[dict]) -> dict:
    return {"schema_version": 1, "updated_at": "2026-12-21", "connectors": connectors}


def _entry(**overrides) -> dict:
    entry = {
        "id": "demo_source",
        "name": "Demo",
        "version": "0.1.0",
        "kind": "public_domain",
        "description": "demo connector",
        "origin": "builtin",
        "package": "obs-adapters",
        "license": "Apache-2.0",
        "metadata_license": "public_domain",
        "checksum": None,
        "review": {"status": "approved", "reviewed_at": "2026-12-21", "notes": "ok"},
    }
    entry.update(overrides)
    return entry


def test_repo_registry_verifies_against_builtin_manifests() -> None:
    registry = load_registry(REPO_ROOT / "registry/index.json")
    manifests = load_builtin_adapters({}).manifest_map()
    result = verify_registry(registry, manifests)
    assert result["ok"] is True, result["issues"]
    assert result["entries"] == 12
    assert result["approved"] >= 3
    assert {entry["id"] for entry in registry_entries(registry, status="approved")} == set(manifests)


def test_registry_detects_bad_entries() -> None:
    payload = _registry_payload(
        [
            _entry(id="dup"),
            _entry(id="dup"),
            _entry(id="Bad-Id"),
            _entry(id="git_no_checksum", origin="git", repository=None),
            _entry(
                id="pypi_bad_checksum",
                origin="pypi",
                checksum="md5:123",
            ),
            _entry(id="missing_reviewed", review={"status": "approved"}),
            _entry(id="bad_origin", origin="ftp"),
            _entry(id="bad_review", review={"status": "maybe"}),
        ]
    )
    result = verify_registry(payload, {})
    assert result["ok"] is False
    joined = "\n".join(f"{item['id']}: {item['issue']}" for item in result["issues"])
    assert "id 重复" in joined
    assert "id 不合法" in joined
    assert "checksum" in joined
    assert "repository" in joined
    assert "reviewed_at" in joined
    assert "origin" in joined
    assert "review.status" in joined


def test_registry_detects_manifest_drift() -> None:
    class FakeManifest:
        version = "9.9.9"
        kind = type("K", (), {"value": "public_domain"})()
        metadata_license = "other_license"
        access_types = ()

    result = verify_registry(_registry_payload([_entry()]), {"demo_source": FakeManifest()})
    assert result["ok"] is False
    joined = "\n".join(item["issue"] for item in result["issues"])
    assert "version" in joined and "metadata_license" in joined


def test_load_registry_errors(tmp_path: Path) -> None:
    with pytest.raises(RegistryError):
        load_registry(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(RegistryError):
        load_registry(bad)
    wrong_schema = tmp_path / "schema.json"
    wrong_schema.write_text(json.dumps({"schema_version": 2, "connectors": []}), encoding="utf-8")
    with pytest.raises(RegistryError):
        load_registry(wrong_schema)


# ---------------------------------------------------------------------------
# sources.yaml 启停持久化
# ---------------------------------------------------------------------------


def test_set_source_enabled_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(
        "sources:\n  gutenberg:\n    enabled: true\n    timeout_ms: 8000\n  shuge:\n    enabled: true\n",
        encoding="utf-8",
    )
    set_source_enabled(path, "gutenberg", False)
    configs = load_source_configs(path)
    assert configs["gutenberg"].enabled is False
    assert configs["gutenberg"].timeout_ms == 8000
    assert configs["shuge"].enabled is True

    set_source_enabled(path, "new_source", True)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["sources"]["new_source"]["enabled"] is True
    assert load_source_configs(path)["new_source"].enabled is True
