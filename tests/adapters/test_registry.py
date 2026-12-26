import pytest
from obs_adapters.base import BaseAdapter
from obs_adapters.config import SourceConfig, load_source_configs
from obs_adapters.registry import AdapterRegistry, load_builtin_adapters
from obs_core.models import AccessType


def test_builtin_registry_loads_all_sources() -> None:
    registry = load_builtin_adapters({})
    adapters = registry.all()
    assert len(adapters) == 12
    ids = {adapter.source_id for adapter in adapters}
    assert ids == {
        "gutenberg",
        "openlibrary",
        "internetarchive",
        "googlebooks",
        "doab",
        "oapen",
        "standardebooks",
        "shuge",
        "swarmholler",
        "manycopies",
        "sybil_library",
        "verified_links",
    }


def test_manifest_invariants() -> None:
    registry = load_builtin_adapters({})
    all_access = {a.value for a in AccessType}
    for adapter in registry.all():
        manifest = adapter.manifest
        assert manifest.id == adapter.source_id
        assert manifest.name
        assert manifest.domains, f"{manifest.id} must declare allowed domains"
        assert manifest.rate_limit.requests_per_minute > 0
        if manifest.supports_live_search:
            assert manifest.search_fields, f"{manifest.id} live search without search_fields"
        for access_type in manifest.access_types:
            assert access_type.value in all_access
        assert manifest.metadata_license


def test_disabled_source_is_not_used() -> None:
    configs = {"gutenberg": SourceConfig(source_id="gutenberg", enabled=False)}
    registry = load_builtin_adapters(configs)
    assert "gutenberg" in [adapter.source_id for adapter in registry.all()]
    assert "gutenberg" not in [adapter.source_id for adapter in registry.enabled()]
    assert "gutenberg" not in [a.id for a in registry.enabled_manifests()]


def test_registry_rejects_live_adapter_without_search_fields() -> None:
    from obs_core.models import AdapterManifest, RateLimit, SourceKind

    class BadAdapter(BaseAdapter):
        manifest = AdapterManifest(
            id="bad",
            name="Bad",
            kind=SourceKind.METADATA,
            description="",
            homepage="https://example.org",
            languages=("en",),
            book_types=("metadata",),
            search_fields=(),
            supports_bulk_sync=False,
            supports_live_search=True,
            requires_auth=False,
            rate_limit=RateLimit(requests_per_minute=10),
            metadata_license="unknown",
            access_types=(AccessType.METADATA_ONLY,),
            domains=("example.org",),
        )

    registry = AdapterRegistry()
    with pytest.raises(ValueError):
        registry.register(BadAdapter(SourceConfig(source_id="bad")))


def test_load_source_configs_reads_yaml_and_env(tmp_path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(
        """
sources:
  googlebooks:
    enabled: false
    rate_limit_rpm: 12
    api_key_env: TEST_GB_KEY
  shuge:
    enabled: true
    options:
      detail_limit: 3
""",
        encoding="utf-8",
    )
    configs = load_source_configs(path, env={"TEST_GB_KEY": "secret-key"})
    assert configs["googlebooks"].enabled is False
    assert configs["googlebooks"].rate_limit_rpm == 12
    assert configs["googlebooks"].api_key == "secret-key"
    assert configs["shuge"].option("detail_limit") == 3
