"""Runtime schema capture for SmartPage."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from .matchtemplate_profile import extract_uidata_root


DEFAULT_URL_KEYWORDS = (
    "matchingtemplate",
    "btnsource",
    "buttonsource",
)


class CaptureError(RuntimeError):
    """Raised when schema capture setup or parsing fails."""


def _is_object(value: Any) -> bool:
    return isinstance(value, dict)


def _has_btnsource_payload(payload: Any) -> bool:
    if not payload:
        return False

    stack = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            stack.extend(current)
            continue
        if not _is_object(current):
            continue

        for key, value in current.items():
            if str(key).lower() == "btnsource" and isinstance(value, list):
                return True
            if isinstance(value, (dict, list)):
                stack.append(value)

    return False


def is_supported_schema_payload(payload: Any) -> bool:
    """Whether a payload contains supported runtime UI schema."""
    return bool(extract_uidata_root(payload)) or _has_btnsource_payload(payload)


@dataclass(frozen=True)
class SchemaEntry:
    payload: dict[str, Any]
    source: str
    url: str
    captured_at: str


class JsonCapture:
    """Capture and store runtime schema payloads from Playwright responses."""

    def __init__(self, url_keywords: Optional[tuple[str, ...]] = None):
        self.url_keywords = tuple(
            str(keyword).lower() for keyword in (url_keywords or DEFAULT_URL_KEYWORDS)
        )
        self.entries: list[SchemaEntry] = []
        self.page = None
        self._network_attached = False

    def attach(self, page) -> None:
        if page is None:
            raise CaptureError("attach(page) requires a Playwright page")

        if self._network_attached:
            return

        self.page = page
        self.page.on("response", self._on_response)
        self._network_attached = True

    def detach(self) -> None:
        if self.page is not None and self._network_attached:
            self.page.remove_listener("response", self._on_response)
        self.page = None
        self._network_attached = False

    def clear(self) -> None:
        self.entries = []

    def get_entries(self) -> list[SchemaEntry]:
        return list(self.entries)

    def ingest(
        self,
        payload: dict[str, Any],
        *,
        source: str = "manual",
        url: Optional[str] = None,
    ) -> bool:
        if not is_supported_schema_payload(payload):
            return False

        self.entries.append(
            SchemaEntry(
                payload=payload,
                source=source,
                url=url or "",
                captured_at=datetime.utcnow().isoformat(timespec="seconds"),
            )
        )
        return True

    async def capture_response(self, response) -> bool:
        if not self._should_capture_response(response):
            return False

        try:
            payload = await response.json()
        except Exception:
            return False

        url = _response_url(response)
        return self.ingest(payload, source=url or "network", url=url)

    def _on_response(self, response) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.capture_response(response))

    def _should_capture_response(self, response) -> bool:
        url = (_response_url(response) or "").lower()
        if any(keyword in url for keyword in self.url_keywords):
            return True

        request = getattr(response, "request", None)
        resource_type = getattr(request, "resource_type", "")
        if callable(resource_type):
            resource_type = resource_type()
        if str(resource_type or "").lower() not in {"xhr", "fetch"}:
            return False

        return any(keyword in url for keyword in self.url_keywords)


def _response_url(response) -> str:
    url = getattr(response, "url", "")
    return url() if callable(url) else str(url or "")

