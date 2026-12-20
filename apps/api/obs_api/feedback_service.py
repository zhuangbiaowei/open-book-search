"""FeedbackService：坏链/纠错反馈（不存 PII，URL 必须在已注册数据源域名内）。"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from obs_adapters.registry import AdapterRegistry
from obs_core.ulid import new_ulid
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from obs_api.errors import OBSException, ReadOnlyModeError
from obs_api.models import Feedback
from obs_api.settings import Settings

FEEDBACK_KINDS = {"broken_link", "metadata_error", "wrong_merge", "other"}


class FeedbackService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AdapterRegistry,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.settings = settings

    def _host_allowed(self, target_url: str) -> bool:
        parsed = urlparse(target_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        for adapter in self.registry.all():
            for domain in adapter.manifest.domains:
                allowed = domain.lower()
                if host == allowed or host.endswith("." + allowed):
                    return True
        return False

    async def submit(
        self, target_url: str, kind: str, note: str | None = None, work_id: str | None = None
    ) -> dict[str, Any]:
        if self.settings.is_readonly:
            raise ReadOnlyModeError()
        if kind not in FEEDBACK_KINDS:
            raise OBSException(
                "OBS-FB-001",
                f"invalid feedback kind; allowed: {sorted(FEEDBACK_KINDS)}",
                400,
            )
        if not self._host_allowed(target_url):
            raise OBSException(
                "OBS-FB-002", "target_url must belong to a registered data source domain", 400
            )
        feedback_id = new_ulid()
        async with self.session_factory() as session:
            session.add(
                Feedback(
                    id=feedback_id,
                    target_url=target_url[:2000],
                    kind=kind,
                    note=(note or "")[:2000] or None,
                    work_id=work_id,
                    status="open",
                )
            )
            await session.commit()
        return {"id": feedback_id, "status": "open", "kind": kind}
