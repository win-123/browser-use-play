"""Semantic Playwright executor with runtime behavior loop and trace logging."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Optional

from .mapping import SemanticTarget


class ExecutorError(RuntimeError):
    """Raised when a semantic target cannot be executed deterministically."""


@dataclass(frozen=True)
class RuntimeObservation:
    url: str
    visible_dialogs: int
    visible_menus: int
    visible_listboxes: int
    visible_overlays: int
    visible_tables: int
    visible_tree_nodes: int
    visible_inputs: int
    active_fieldid: str = ""
    active_role: str = ""
    dom_signature: str = ""
    network_entries: int = 0


@dataclass(frozen=True)
class ExecutionTraceStep:
    phase: str
    message: str
    data: dict[str, Any]


@dataclass(frozen=True)
class ExecutionDecision:
    intent: str
    semantic_type: str
    label: str
    fieldid: str
    candidate_behavior: str
    resolved_behavior: str
    contract: str
    strategy: str
    selectors: tuple[str, ...]
    reasoning: tuple[str, ...]
    attempt: int
    success: bool
    trace: tuple[ExecutionTraceStep, ...]


class Executor:
    """Semantic executor that uses runtime behavior probing before acting."""

    DIALOG_SURFACE_SELECTORS = (
        ".yy-modal-holder",
        "#generalTransfer",
        ".wui-modal",
        ".ant-modal",
        '[role="dialog"]',
    )
    OPEN_SURFACE_SELECTORS = (
        '.wui-select-dropdown:not(.wui-select-dropdown-hidden)',
        '[role="listbox"]',
        '.wui-dropdown-menu',
        '.ant-dropdown-menu',
        '[role="menu"]',
    )
    SEARCH_INPUT_SELECTORS = (
        'input[type="search"]',
        'input[type="text"]',
        'textarea',
    )
    OPTION_SELECTORS = (
        '[role="option"]',
        '[aria-label]:not([aria-label=""])',
    )
    TREE_NODE_SELECTORS = (
        '.wui-select-tree-title span[title]',
        '.wui-tree-title',
        '.wui-select-tree-title',
        '[role="treeitem"]',
    )
    TABLE_ROW_SELECTORS = (
        '.wui-table-tbody tr',
        'tbody tr',
        '[role="row"]',
    )
    CONFIRM_BUTTON_SELECTORS = (
        'button',
        '[role="button"]',
        '.ant-btn',
        '.wui-btn',
        '.yy-btn',
    )

    def __init__(self, page, timeout: int = 5000):
        self.page = page
        self.timeout = timeout
        self._decision_log: list[ExecutionDecision] = []
        self._network_observer = None

    async def wait_ready(self) -> None:
        await self.page.wait_for_load_state("domcontentloaded")

    def set_network_observer(self, observer) -> None:
        self._network_observer = observer

    def get_decision_log(self) -> list[ExecutionDecision]:
        return list(self._decision_log)

    def clear_decision_log(self) -> None:
        self._decision_log.clear()

    async def click_by_fieldid(self, fieldid: str) -> ExecutionDecision:
        target = SemanticTarget(
            semantic_type="generic",
            stable_key=fieldid,
            label=fieldid,
            fieldid=fieldid,
            behavior_type="generic_clickable",
            reasoning=("legacy fieldid-only execution path",),
        )
        return await self.click_target(target)

    async def fill_by_fieldid(self, fieldid: str, value: object) -> ExecutionDecision:
        target = SemanticTarget(
            semantic_type="field",
            stable_key=fieldid,
            label=fieldid,
            fieldid=fieldid,
            behavior_type="text_input",
            reasoning=("legacy fieldid-only fill path",),
        )
        return await self.fill_target(target, value)

    async def click_target(self, target: SemanticTarget) -> ExecutionDecision:
        return await self._execute_runtime_loop(target=target, intent="click", value=None)

    async def fill_target(self, target: SemanticTarget, value: object) -> ExecutionDecision:
        return await self._execute_runtime_loop(target=target, intent="fill", value=value)

    async def _execute_runtime_loop(
        self,
        *,
        target: SemanticTarget,
        intent: str,
        value: object,
    ) -> ExecutionDecision:
        last_error: Optional[Exception] = None

        for attempt in range(1, 3):
            trace: list[ExecutionTraceStep] = []
            candidate_behavior = target.behavior_type or self._default_behavior_for(target, intent)
            self._trace(
                trace,
                "classify_candidate",
                "classify component from matchTemplate as candidate only",
                {
                    "semantic_type": target.semantic_type,
                    "label": target.label,
                    "fieldid": target.fieldid,
                    "candidate_behavior": candidate_behavior,
                },
            )

            before = await self._observe_runtime()
            self._trace(trace, "observe_before", "captured runtime state before probe", self._observation_dict(before))

            try:
                probe_selector = self._primary_probe_selector(target, intent)
                probe_locator = await self._resolve_protocol_target([probe_selector])
                self._trace(
                    trace,
                    "probe",
                    "executing interaction probe",
                    {
                        "intent": intent,
                        "probe_selector": probe_selector,
                        "attempt": attempt,
                    },
                )
                probe_consumed = await self._run_probe(
                    probe_locator=probe_locator,
                    target=target,
                    intent=intent,
                    candidate_behavior=candidate_behavior,
                    value=value,
                )
            except Exception as exc:
                last_error = exc
                self._trace(
                    trace,
                    "probe_failed",
                    "interaction probe failed",
                    {"error": str(exc), "attempt": attempt},
                )
                if attempt == 1:
                    continue
                raise ExecutorError(f"Runtime probe failed for {target.label}: {exc}") from exc

            after_probe = await self._observe_runtime()
            self._trace(trace, "observe_after_probe", "captured runtime state after probe", self._observation_dict(after_probe))

            resolved_behavior = self._refine_behavior(
                target=target,
                intent=intent,
                candidate_behavior=candidate_behavior,
                before=before,
                after=after_probe,
            )
            self._trace(
                trace,
                "reclassify",
                "re-classified component based on observed behavior",
                {
                    "candidate_behavior": candidate_behavior,
                    "resolved_behavior": resolved_behavior,
                },
            )

            contract = self._select_contract(target=target, intent=intent, behavior=resolved_behavior)
            self._trace(
                trace,
                "select_contract",
                "selected deterministic execution contract",
                {"contract": contract},
            )

            try:
                strategy, selectors = await self._execute_contract(
                    target=target,
                    intent=intent,
                    value=value,
                    contract=contract,
                    resolved_behavior=resolved_behavior,
                    probe_consumed=probe_consumed,
                    trace=trace,
                )
                decision = ExecutionDecision(
                    intent=intent,
                    semantic_type=target.semantic_type,
                    label=target.label,
                    fieldid=target.fieldid,
                    candidate_behavior=candidate_behavior,
                    resolved_behavior=resolved_behavior,
                    contract=contract,
                    strategy=strategy,
                    selectors=tuple(selectors),
                    reasoning=tuple(target.reasoning),
                    attempt=attempt,
                    success=True,
                    trace=tuple(trace),
                )
                self._decision_log.append(decision)
                return decision
            except Exception as exc:
                last_error = exc
                self._trace(
                    trace,
                    "contract_failed",
                    "execution contract failed",
                    {"error": str(exc), "contract": contract, "attempt": attempt},
                )
                if attempt == 1:
                    self._trace(
                        trace,
                        "retry",
                        "re-probe and retry classification once",
                        {"attempt": attempt},
                    )
                    continue
                failure = ExecutionDecision(
                    intent=intent,
                    semantic_type=target.semantic_type,
                    label=target.label,
                    fieldid=target.fieldid,
                    candidate_behavior=candidate_behavior,
                    resolved_behavior=resolved_behavior,
                    contract=contract,
                    strategy="failed",
                    selectors=(),
                    reasoning=tuple(target.reasoning),
                    attempt=attempt,
                    success=False,
                    trace=tuple(trace),
                )
                self._decision_log.append(failure)
                raise ExecutorError(
                    f"Semantic execution failed explicitly for {target.label}: {exc}"
                ) from exc

        raise ExecutorError(f"Semantic execution failed for {target.label}: {last_error}")

    async def _execute_contract(
        self,
        *,
        target: SemanticTarget,
        intent: str,
        value: object,
        contract: str,
        resolved_behavior: str,
        probe_consumed: bool,
        trace: list[ExecutionTraceStep],
    ) -> tuple[str, tuple[str, ...]]:
        if intent == "click":
            if contract in {"direct_action", "tab_switch", "step_switch", "menuitem_select", "open_surface"}:
                self._trace(
                    trace,
                    "execute_contract",
                    "probe already satisfied the click contract",
                    {"contract": contract, "probe_consumed": probe_consumed},
                )
                return contract, (self._primary_probe_selector(target, intent),)
            raise ExecutorError(f"Unsupported click contract: {contract}")

        if intent != "fill":
            raise ExecutorError(f"Unsupported intent: {intent}")

        if contract == "input":
            selectors = self._build_fill_selectors(target.fieldid, resolved_behavior)
            locator = await self._resolve_protocol_target(list(selectors))
            normalized = str(value if value is not None else "")
            self._trace(
                trace,
                "execute_contract",
                "executing input contract strictly",
                {"contract": contract, "selectors": list(selectors), "value": normalized},
            )
            tag_name = await locator.evaluate("el => el.tagName.toLowerCase()")
            if tag_name == "select":
                try:
                    await locator.select_option(label=normalized)
                except Exception:
                    await locator.select_option(value=normalized)
            else:
                await locator.fill(normalized, timeout=self.timeout)
            return "input", selectors

        if contract == "searchable_select":
            return await self._execute_searchable_select_contract(
                target=target,
                value=value,
                resolved_behavior=resolved_behavior,
                trace=trace,
            )

        if contract == "tree_selector":
            return await self._execute_tree_selector_contract(
                target=target,
                value=value,
                resolved_behavior=resolved_behavior,
                trace=trace,
            )

        if contract == "dialog_selector":
            return await self._execute_dialog_selector_contract(
                target=target,
                value=value,
                resolved_behavior=resolved_behavior,
                trace=trace,
            )

        if contract == "table_filter":
            return await self._execute_table_filter_contract(
                target=target,
                value=value,
                resolved_behavior=resolved_behavior,
                trace=trace,
            )

        raise ExecutorError(f"Unsupported fill contract: {contract}")

    async def _run_probe(
        self,
        *,
        probe_locator,
        target: SemanticTarget,
        intent: str,
        candidate_behavior: str,
        value: object,
    ) -> bool:
        if intent == "click":
            await probe_locator.click(timeout=self.timeout)
            return True

        if intent == "fill":
            await probe_locator.click(timeout=self.timeout)
            if candidate_behavior in {"text_input", "textarea", "native_select", "search_select", "date_input"}:
                return False
            _ = value
            return False

        raise ExecutorError(f"Unsupported probe intent: {intent}")

    def _refine_behavior(
        self,
        *,
        target: SemanticTarget,
        intent: str,
        candidate_behavior: str,
        before: RuntimeObservation,
        after: RuntimeObservation,
    ) -> str:
        if target.semantic_type in {"tab", "step"}:
            return candidate_behavior

        if after.visible_dialogs > before.visible_dialogs:
            if after.visible_tree_nodes > 0:
                return "tree_selector"
            return "dialog_selector"
        if after.visible_menus > before.visible_menus:
            return "dropdown_trigger" if intent == "click" else "search_select"
        if after.visible_listboxes > before.visible_listboxes:
            return "search_select"
        if after.visible_tables > before.visible_tables and intent == "fill":
            return "table_filter"
        return candidate_behavior

    def _select_contract(self, *, target: SemanticTarget, intent: str, behavior: str) -> str:
        if intent == "click":
            if target.semantic_type == "tab":
                return "tab_switch"
            if target.semantic_type == "step":
                return "step_switch"
            if behavior == "menuitem":
                return "menuitem_select"
            if behavior == "dropdown_trigger":
                return "open_surface"
            return "direct_action"

        if behavior in {"text_input", "textarea", "native_select", "date_input"}:
            return "input"
        if behavior == "search_select":
            return "searchable_select"
        if behavior == "tree_selector":
            return "tree_selector"
        if behavior == "dialog_selector":
            return "dialog_selector"
        if behavior == "table_filter":
            return "table_filter"
        raise ExecutorError(f"Unsupported behavior for fill contract: {behavior}")

    def _build_fill_selectors(self, fieldid: str, behavior: str) -> tuple[str, ...]:
        if behavior == "native_select":
            return (
                f'select[fieldid="{fieldid}"]',
                f'[fieldid="{fieldid}"] select',
            )
        if behavior == "textarea":
            return (
                f'textarea[fieldid="{fieldid}"]',
                f'[fieldid="{fieldid}"] textarea',
                f'input[fieldid="{fieldid}"]',
                f'[fieldid="{fieldid}"] input',
            )
        if behavior == "search_select":
            return (
                f'input[fieldid="{fieldid}"]',
                f'input[fieldid="{fieldid}_search_input"]',
                f'input[fieldid="{fieldid}_input"]',
                f'[fieldid="{fieldid}"] input',
            )
        return (
            f'input[fieldid="{fieldid}"]',
            f'textarea[fieldid="{fieldid}"]',
            f'[fieldid="{fieldid}"] input',
            f'[fieldid="{fieldid}"] textarea',
            f'select[fieldid="{fieldid}"]',
            f'[fieldid="{fieldid}"] select',
        )

    def _primary_probe_selector(self, target: SemanticTarget, intent: str) -> str:
        fieldid = target.fieldid
        if intent == "fill":
            selectors = self._build_fill_selectors(fieldid, target.behavior_type or "text_input")
            return selectors[0]
        if target.semantic_type == "action":
            return f'[fieldid="{fieldid}"]'
        if target.semantic_type in {"tab", "step"}:
            return f'[fieldid="{fieldid}"]'
        return f'[fieldid="{fieldid}"]'

    def _default_behavior_for(self, target: SemanticTarget, intent: str) -> str:
        if intent == "fill":
            return "text_input"
        if target.semantic_type == "tab":
            return "tab"
        if target.semantic_type == "step":
            return "step"
        return "button"

    async def _resolve_protocol_target(self, selectors: list[str]):
        if not selectors:
            raise ExecutorError("No selectors were provided to resolve semantic target")

        for selector in selectors:
            locator = self.page.locator(selector)
            visible_candidates = []
            count = await locator.count()
            for index in range(count):
                candidate = locator.nth(index)
                try:
                    if await candidate.is_visible():
                        visible_candidates.append(candidate)
                except Exception:
                    continue

            if len(visible_candidates) == 1:
                return visible_candidates[0]
            if len(visible_candidates) > 1:
                raise ExecutorError(
                    f"Semantic selector resolved to multiple visible elements: {selector}"
                )

        raise ExecutorError(
            "No visible element matched semantic selectors: " + ", ".join(selectors)
        )

    async def _execute_searchable_select_contract(
        self,
        *,
        target: SemanticTarget,
        value: object,
        resolved_behavior: str,
        trace: list[ExecutionTraceStep],
    ) -> tuple[str, tuple[str, ...]]:
        selectors = self._build_fill_selectors(target.fieldid, resolved_behavior)
        locator = await self._resolve_protocol_target(list(selectors))
        normalized = str(value if value is not None else "")
        if not self._normalize_match_text(normalized):
            raise ExecutorError("searchable-select requires a non-empty exact value")

        self._trace(
            trace,
            "execute_contract",
            "executing searchable-select contract strictly",
            {"contract": "searchable_select", "selectors": list(selectors), "value": normalized},
        )
        await locator.fill("", timeout=self.timeout)
        await locator.fill(normalized, timeout=self.timeout)
        await self.page.wait_for_timeout(300)
        after_fill = await self._observe_runtime()
        self._trace(trace, "observe_after_fill", "captured runtime state after typing", self._observation_dict(after_fill))

        current_value = await locator.evaluate("el => String(el.value || '').trim()")
        current_norm = self._normalize_match_text(current_value)
        expected_norm = self._normalize_match_text(normalized)

        if expected_norm and expected_norm in current_norm and after_fill.visible_dialogs == 0 and after_fill.visible_listboxes == 0 and after_fill.visible_menus == 0:
            return "searchable_select", selectors

        if after_fill.visible_dialogs > 0:
            if after_fill.visible_tree_nodes > 0:
                return await self._execute_tree_selector_contract(
                    target=target,
                    value=value,
                    resolved_behavior="tree_selector",
                    trace=trace,
                )
            if after_fill.visible_tables > 0:
                return await self._execute_table_filter_contract(
                    target=target,
                    value=value,
                    resolved_behavior="table_filter",
                    trace=trace,
                )
            return await self._execute_dialog_selector_contract(
                target=target,
                value=value,
                resolved_behavior="dialog_selector",
                trace=trace,
            )

        if after_fill.visible_tree_nodes > 0:
            return await self._execute_tree_selector_contract(
                target=target,
                value=value,
                resolved_behavior="tree_selector",
                trace=trace,
            )

        if after_fill.visible_tables > 0:
            return await self._execute_table_filter_contract(
                target=target,
                value=value,
                resolved_behavior="table_filter",
                trace=trace,
            )

        raise ExecutorError("searchable-select remained ambiguous after typing")

    async def _execute_tree_selector_contract(
        self,
        *,
        target: SemanticTarget,
        value: object,
        resolved_behavior: str,
        trace: list[ExecutionTraceStep],
    ) -> tuple[str, tuple[str, ...]]:
        surface = await self._resolve_surface_root(
            self.DIALOG_SURFACE_SELECTORS,
            trace,
            "tree selector dialog surface",
            optional=True,
        )
        allow_confirm = surface is not None
        if surface is None:
            surface = await self._resolve_surface_root(
                self.OPEN_SURFACE_SELECTORS,
                trace,
                "tree selector open surface",
                optional=False,
            )
        return await self._execute_surface_exact_match(
            strategy="dialog_tree_exact_match" if allow_confirm else "tree_surface_exact_match",
            root=surface,
            candidate_selectors=self.TREE_NODE_SELECTORS,
            value=value,
            target=target,
            resolved_behavior=resolved_behavior,
            trace=trace,
            allow_confirm=allow_confirm,
            close_on_select=not allow_confirm,
        )

    async def _execute_dialog_selector_contract(
        self,
        *,
        target: SemanticTarget,
        value: object,
        resolved_behavior: str,
        trace: list[ExecutionTraceStep],
    ) -> tuple[str, tuple[str, ...]]:
        surface = await self._resolve_surface_root(
            self.DIALOG_SURFACE_SELECTORS,
            trace,
            "dialog selector surface",
            optional=False,
        )
        if self._normalize_match_text(str(value if value is not None else "")):
            await self._fill_surface_search_input(surface, str(value), trace)

        if await self._surface_has_candidates(surface, self.TABLE_ROW_SELECTORS):
            return await self._execute_surface_exact_match(
                strategy="dialog_table_exact_match",
                root=surface,
                candidate_selectors=self.TABLE_ROW_SELECTORS,
                value=value,
                target=target,
                resolved_behavior=resolved_behavior,
                trace=trace,
                allow_confirm=True,
                close_on_select=False,
            )

        if await self._surface_has_candidates(surface, self.TREE_NODE_SELECTORS):
            return await self._execute_surface_exact_match(
                strategy="dialog_tree_exact_match",
                root=surface,
                candidate_selectors=self.TREE_NODE_SELECTORS,
                value=value,
                target=target,
                resolved_behavior=resolved_behavior,
                trace=trace,
                allow_confirm=True,
                close_on_select=False,
            )

        return await self._execute_surface_exact_match(
            strategy="dialog_option_exact_match",
            root=surface,
            candidate_selectors=self.OPTION_SELECTORS,
            value=value,
            target=target,
            resolved_behavior=resolved_behavior,
            trace=trace,
            allow_confirm=True,
            close_on_select=False,
        )

    async def _execute_table_filter_contract(
        self,
        *,
        target: SemanticTarget,
        value: object,
        resolved_behavior: str,
        trace: list[ExecutionTraceStep],
    ) -> tuple[str, tuple[str, ...]]:
        surface = await self._resolve_surface_root(
            self.DIALOG_SURFACE_SELECTORS,
            trace,
            "table filter dialog surface",
            optional=True,
        )
        allow_confirm = surface is not None
        root = surface or self.page
        if allow_confirm and self._normalize_match_text(str(value if value is not None else "")):
            await self._fill_surface_search_input(surface, str(value), trace)
        return await self._execute_surface_exact_match(
            strategy="dialog_table_exact_match" if allow_confirm else "table_surface_exact_match",
            root=root,
            candidate_selectors=self.TABLE_ROW_SELECTORS,
            value=value,
            target=target,
            resolved_behavior=resolved_behavior,
            trace=trace,
            allow_confirm=allow_confirm,
            close_on_select=not allow_confirm,
        )

    async def _execute_surface_exact_match(
        self,
        *,
        strategy: str,
        root,
        candidate_selectors: tuple[str, ...],
        value: object,
        target: SemanticTarget,
        resolved_behavior: str,
        trace: list[ExecutionTraceStep],
        allow_confirm: bool,
        close_on_select: bool,
    ) -> tuple[str, tuple[str, ...]]:
        expected = str(value if value is not None else "")
        expected_norm = self._normalize_match_text(expected)
        if not expected_norm:
            raise ExecutorError(f"{strategy} requires a non-empty exact value")

        field_value_before = await self._read_field_current_value(target.fieldid, resolved_behavior)
        candidates = await self._collect_surface_candidates(root, candidate_selectors)
        self._trace(
            trace,
            "collect_candidates",
            "collected visible selection candidates from runtime surface",
            {
                "strategy": strategy,
                "candidate_count": len(candidates),
                "candidate_texts": [candidate["text"] for candidate in candidates[:20]],
            },
        )

        matched = [candidate for candidate in candidates if candidate["normalized_text"] == expected_norm]
        if not matched:
            raise ExecutorError(f"{strategy} found no exact match for value '{expected}'")
        if len(matched) > 1:
            raise ExecutorError(f"{strategy} resolved to multiple exact matches for value '{expected}'")

        selected = matched[0]
        await selected["locator"].click(timeout=self.timeout)
        self._trace(
            trace,
            "select_candidate",
            "selected unique exact candidate",
            {"strategy": strategy, "text": selected["text"]},
        )
        await self.page.wait_for_timeout(200)

        if allow_confirm and await self._locator_is_visible(root):
            confirmed = await self._click_confirm_button(root, trace)
            if not confirmed and await self._locator_is_visible(root):
                raise ExecutorError(f"{strategy} requires an explicit confirm action before closing")

        after_select = await self._observe_runtime()
        self._trace(
            trace,
            "observe_after_surface_selection",
            "captured runtime state after surface selection",
            self._observation_dict(after_select),
        )

        field_value_after = await self._read_field_current_value(target.fieldid, resolved_behavior)
        after_norm = self._normalize_match_text(field_value_after)
        before_norm = self._normalize_match_text(field_value_before)
        if expected_norm and expected_norm in after_norm:
            return strategy, candidate_selectors
        if after_norm and after_norm != before_norm:
            return strategy, candidate_selectors
        if close_on_select and not await self._locator_is_visible(root):
            return strategy, candidate_selectors
        if allow_confirm and not await self._locator_is_visible(root):
            return strategy, candidate_selectors
        raise ExecutorError(f"{strategy} completed interaction but runtime result remained ambiguous")

    async def _surface_has_candidates(self, root, selectors: tuple[str, ...]) -> bool:
        for selector in selectors:
            locator = root.locator(selector)
            try:
                count = await locator.count()
            except Exception:
                count = 0
            for index in range(count):
                candidate = locator.nth(index)
                if await self._locator_is_visible(candidate):
                    return True
        return False

    async def _fill_surface_search_input(
        self,
        root,
        value: str,
        trace: list[ExecutionTraceStep],
    ) -> bool:
        candidates = await self._collect_visible_locators(root, self.SEARCH_INPUT_SELECTORS)
        if not candidates:
            self._trace(
                trace,
                "surface_search_skipped",
                "runtime surface had no unique search input",
                {"search_input_count": 0},
            )
            return False
        if len(candidates) > 1:
            raise ExecutorError("dialog selector found multiple visible search inputs; explicit search target required")

        locator = candidates[0]["locator"]
        await locator.fill("", timeout=self.timeout)
        await locator.fill(value, timeout=self.timeout)
        self._trace(
            trace,
            "surface_search_input",
            "filled unique search input inside runtime surface",
            {"value": value},
        )
        await self.page.wait_for_timeout(200)
        return True

    async def _resolve_surface_root(
        self,
        selectors: tuple[str, ...],
        trace: list[ExecutionTraceStep],
        label: str,
        *,
        optional: bool,
    ):
        candidates = await self._collect_visible_locators(self.page, selectors)
        self._trace(
            trace,
            "resolve_surface",
            "resolved runtime surface root candidates",
            {"label": label, "selectors": list(selectors), "candidate_count": len(candidates)},
        )
        if not candidates:
            if optional:
                return None
            raise ExecutorError(f"{label} was not visible at runtime")
        if len(candidates) > 1:
            raise ExecutorError(f"{label} was ambiguous at runtime")
        return candidates[0]["locator"]

    async def _collect_surface_candidates(self, root, selectors: tuple[str, ...]) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        for candidate in await self._collect_visible_locators(root, selectors):
            text = await self._read_locator_text(candidate["locator"])
            normalized_text = self._normalize_match_text(text)
            if not normalized_text:
                continue
            candidates.append(
                {
                    "selector": candidate["selector"],
                    "locator": candidate["locator"],
                    "text": text,
                    "normalized_text": normalized_text,
                }
            )
        return candidates

    async def _collect_visible_locators(self, root, selectors: tuple[str, ...]) -> list[dict[str, Any]]:
        visible: list[dict[str, Any]] = []
        for selector in selectors:
            locator = root.locator(selector)
            try:
                count = await locator.count()
            except Exception:
                count = 0
            for index in range(count):
                candidate = locator.nth(index)
                if await self._locator_is_visible(candidate):
                    visible.append({"selector": selector, "locator": candidate})
        return visible

    async def _click_confirm_button(
        self,
        root,
        trace: list[ExecutionTraceStep],
    ) -> bool:
        candidates = await self._collect_visible_locators(root, self.CONFIRM_BUTTON_SELECTORS)
        matches = []
        for candidate in candidates:
            text = await self._read_locator_text(candidate["locator"])
            normalized = self._normalize_match_text(text)
            if normalized in {"确定", "确认"}:
                matches.append({"locator": candidate["locator"], "text": text})

        self._trace(
            trace,
            "confirm_candidates",
            "resolved confirm button candidates inside runtime surface",
            {"candidate_count": len(matches), "texts": [item["text"] for item in matches]},
        )
        if not matches:
            return False
        if len(matches) > 1:
            raise ExecutorError("confirm button was ambiguous inside runtime surface")

        await matches[0]["locator"].click(timeout=self.timeout)
        self._trace(
            trace,
            "confirm_surface",
            "clicked unique confirm button inside runtime surface",
            {"text": matches[0]["text"]},
        )
        await self.page.wait_for_timeout(200)
        return True

    async def _locator_is_visible(self, locator) -> bool:
        try:
            return bool(await locator.is_visible(timeout=300))
        except TypeError:
            try:
                return bool(await locator.is_visible())
            except Exception:
                return False
        except Exception:
            return False

    async def _read_locator_text(self, locator) -> str:
        try:
            text = await locator.inner_text()
            if text:
                return str(text).strip()
        except Exception:
            pass
        try:
            text = await locator.text_content()
            if text:
                return str(text).strip()
        except Exception:
            pass
        for attr in ("aria-label", "title", "value"):
            try:
                text = await locator.get_attribute(attr)
                if text:
                    return str(text).strip()
            except Exception:
                continue
        return ""

    async def _read_field_current_value(self, fieldid: str, behavior: str) -> str:
        selectors = self._build_fill_selectors(fieldid, behavior)
        try:
            locator = await self._resolve_protocol_target(list(selectors))
        except Exception:
            return ""

        try:
            return str(
                await locator.evaluate(
                    """el => String(
                        (typeof el.value !== 'undefined' && el.value) ||
                        el.getAttribute('value') ||
                        el.textContent ||
                        ''
                    ).trim()"""
                )
            ).strip()
        except Exception:
            return ""

    def _normalize_match_text(self, value: object) -> str:
        return re.sub(r"[\s:：*]+", "", str(value or "").strip())

    async def _observe_runtime(self) -> RuntimeObservation:
        if not hasattr(self.page, "evaluate"):
            return RuntimeObservation(
                url="",
                visible_dialogs=0,
                visible_menus=0,
                visible_listboxes=0,
                visible_overlays=0,
                visible_tables=0,
                visible_tree_nodes=0,
                visible_inputs=0,
            )

        result = await self.page.evaluate(
            """() => {
                const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                const countVisible = (selector) =>
                    Array.from(document.querySelectorAll(selector)).filter(visible).length;
                const active = document.activeElement;
                const bodyText = (document.body && (document.body.innerText || document.body.textContent) || '')
                    .replace(/\\s+/g, ' ')
                    .trim()
                    .slice(0, 400);
                return {
                    url: location.href,
                    visible_dialogs: countVisible('.yy-modal-holder, #generalTransfer, .wui-modal, .ant-modal, [role="dialog"]'),
                    visible_menus: countVisible('.wui-dropdown-menu, .ant-dropdown-menu, [role="menu"]'),
                    visible_listboxes: countVisible('[role="listbox"], .wui-select-dropdown:not(.wui-select-dropdown-hidden)'),
                    visible_overlays: countVisible('.wui-spin-backdrop, .ant-spin-blur, .wui-loading, .ant-modal-mask'),
                    visible_tables: countVisible('.wui-table, table, .ant-table'),
                    visible_tree_nodes: countVisible('.wui-select-tree-treenode, .ant-tree-treenode, [role="treeitem"]'),
                    visible_inputs: countVisible('input, textarea, select'),
                    active_fieldid: active && active.getAttribute ? String(active.getAttribute('fieldid') || '') : '',
                    active_role: active && active.getAttribute ? String(active.getAttribute('role') || '') : '',
                    dom_signature: bodyText,
                };
            }"""
        )

        network_entries = 0
        if self._network_observer is not None:
            try:
                network_entries = int(self._network_observer() or 0)
            except Exception:
                network_entries = 0

        return RuntimeObservation(
            url=str(result.get("url") or ""),
            visible_dialogs=int(result.get("visible_dialogs") or 0),
            visible_menus=int(result.get("visible_menus") or 0),
            visible_listboxes=int(result.get("visible_listboxes") or 0),
            visible_overlays=int(result.get("visible_overlays") or 0),
            visible_tables=int(result.get("visible_tables") or 0),
            visible_tree_nodes=int(result.get("visible_tree_nodes") or 0),
            visible_inputs=int(result.get("visible_inputs") or 0),
            active_fieldid=str(result.get("active_fieldid") or ""),
            active_role=str(result.get("active_role") or ""),
            dom_signature=str(result.get("dom_signature") or ""),
            network_entries=network_entries,
        )

    def _observation_dict(self, observation: RuntimeObservation) -> dict[str, Any]:
        return {
            "url": observation.url,
            "visible_dialogs": observation.visible_dialogs,
            "visible_menus": observation.visible_menus,
            "visible_listboxes": observation.visible_listboxes,
            "visible_overlays": observation.visible_overlays,
            "visible_tables": observation.visible_tables,
            "visible_tree_nodes": observation.visible_tree_nodes,
            "visible_inputs": observation.visible_inputs,
            "active_fieldid": observation.active_fieldid,
            "active_role": observation.active_role,
            "network_entries": observation.network_entries,
        }

    def _trace(
        self,
        trace: list[ExecutionTraceStep],
        phase: str,
        message: str,
        data: Optional[dict[str, Any]] = None,
    ) -> None:
        trace.append(ExecutionTraceStep(phase=phase, message=message, data=data or {}))


__all__ = [
    "ExecutionDecision",
    "ExecutionTraceStep",
    "Executor",
    "ExecutorError",
    "RuntimeObservation",
]
