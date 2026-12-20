"""统一错误模型：{code, message, details?, trace_id}。"""

from __future__ import annotations

from typing import Any


class OBSException(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class NotFoundError(OBSException):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code=code, message=message, status_code=404)


class ReadOnlyModeError(OBSException):
    def __init__(self) -> None:
        super().__init__(code="OBS-AUTH-002", message="service is in read-only mode", status_code=403)
