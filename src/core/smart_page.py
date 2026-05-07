"""High-level SmartPage facade built on capture, mapping, and executor."""

from __future__ import annotations

from typing import Optional

from .capture import DEFAULT_URL_KEYWORDS, JsonCapture
from .executor import ExecutionDecision, Executor
from .mapping import (
    MappingError,
    RuntimeMapping,
    SemanticTarget,
    build_runtime_mapping,
    collect_dom_snapshot,
)


class SmartPageError(RuntimeError):
    """Raised when SmartPage usage or lifecycle is invalid."""


class SmartPage:
    """Runtime-mapped, fieldid-only Playwright facade."""

    def __init__(
        self,
        page,
        *,
        capture_url_keywords: Optional[tuple[str, ...]] = None,
        timeout: int = 5000,
    ):
        self.page = page
        self.capture = JsonCapture(capture_url_keywords or DEFAULT_URL_KEYWORDS)
        self.executor = Executor(page, timeout=timeout)
        self.executor.set_network_observer(lambda: len(self.capture.get_entries()))
        self.mapping: Optional[RuntimeMapping] = None
        self._generated_method_names: list[str] = []
        self.capture.attach(page)

    async def sync(self) -> RuntimeMapping:
        await self.executor.wait_ready()
        dom_snapshot = await collect_dom_snapshot(self.page)
        schema_entries = [
            {
                "payload": entry.payload,
                "source": entry.source,
                "url": entry.url,
            }
            for entry in self.capture.get_entries()
        ]
        self.mapping = build_runtime_mapping(schema_entries, dom_snapshot=dom_snapshot)
        self._mount_action_methods()
        return self.mapping

    async def refresh_mapping(self) -> RuntimeMapping:
        return await self.sync()

    async def ensure_mapping(self, *, force: bool = False) -> RuntimeMapping:
        if force or self.mapping is None:
            return await self.sync()
        return self.mapping

    def ingest_payload(
        self,
        payload: dict,
        *,
        source: str = "manual",
        url: Optional[str] = None,
    ) -> bool:
        return self.capture.ingest(payload, source=source, url=url)

    async def capture_response(self, response) -> bool:
        return await self.capture.capture_response(response)

    async def click_by_label(self, label: str) -> None:
        mapping = self._require_mapping()
        action_target = mapping.describe_action(label)
        return await self.executor.click_target(action_target)

    async def click_footer_action(self, label: str) -> None:
        mapping = self._require_mapping()
        action_item = mapping.get_footer_action(label)
        return await self.executor.click_target(self._target_from_resolved_action(action_item))

    async def click(self, label: str) -> None:
        return await self.click_by_label(label)

    async def fill(self, name: str, value: object) -> None:
        mapping = self._require_mapping()
        field_target = mapping.describe_field(name)
        return await self.executor.fill_target(field_target, value)

    def explain_field(self, name: str):
        mapping = self._require_mapping()
        return mapping.describe_field(name)

    def explain_action(
        self,
        label: str,
        *,
        step_alias: Optional[str] = None,
        row_context: Optional[dict] = None,
    ):
        mapping = self._require_mapping()
        return mapping.describe_action(label, step_alias=step_alias, row_context=row_context)

    def explain_tab(self, name: str):
        mapping = self._require_mapping()
        return mapping.describe_tab(name)

    def explain_step(self, name: str):
        mapping = self._require_mapping()
        return mapping.describe_step(name)

    async def switch_tab(self, name: str, *, refresh_mapping: bool = True) -> None:
        mapping = self._require_mapping()
        decision = await self.executor.click_target(mapping.describe_tab(name))
        if refresh_mapping:
            await self.sync()
        return decision

    async def switch_step(self, name: str, *, refresh_mapping: bool = True) -> None:
        mapping = self._require_mapping()
        decision = await self.executor.click_target(mapping.describe_step(name))
        if refresh_mapping:
            await self.sync()
        return decision

    def get_decision_log(self) -> list[ExecutionDecision]:
        return self.executor.get_decision_log()

    def clear_decision_log(self) -> None:
        self.executor.clear_decision_log()

    def list_generated_methods(self) -> list[str]:
        return list(self._generated_method_names)

    def _require_mapping(self) -> RuntimeMapping:
        if self.mapping is None:
            raise SmartPageError("SmartPage mapping is not initialized. Call await smart_page.sync() first.")
        return self.mapping

    def _mount_action_methods(self) -> None:
        for method_name in self._generated_method_names:
            if hasattr(self, method_name):
                delattr(self, method_name)
        self._generated_method_names = []

        mapping = self._require_mapping()
        reserved_names = set(dir(self.__class__))
        generated: list[str] = []

        for action_item in mapping.list_visible_enabled_actions():
            method_name = action_item.method_name
            suffix = 2
            while method_name in reserved_names or hasattr(self, method_name):
                method_name = f"{action_item.method_name}{suffix}"
                suffix += 1

            async def _generated_method(resolved_action=action_item):
                await self.executor.click_target(self._target_from_resolved_action(resolved_action))

            setattr(self, method_name, _generated_method)
            self._generated_method_names.append(method_name)
            reserved_names.add(method_name)
            generated.append(f"{method_name} -> {action_item.label}")

        print("[SmartPage] generated methods:")
        for line in generated:
            print(f"- {line}")

    def _target_from_resolved_action(self, action_item) -> SemanticTarget:
        return SemanticTarget(
            semantic_type="action",
            stable_key=action_item.stable_key,
            label=action_item.label,
            fieldid=action_item.fieldid,
            behavior_type=action_item.behavior_type,
            tag_name=action_item.tag_name,
            role=action_item.role,
            class_name=action_item.class_name,
            action_role=action_item.action_role,
            confidence=action_item.confidence,
            reasoning=action_item.reasoning,
        )


__all__ = [
    "MappingError",
    "RuntimeMapping",
    "SmartPage",
    "SmartPageError",
    "build_runtime_mapping",
]
