"""Runtime mapping builder for SmartPage."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .matchtemplate_profile import (
    build_matchtemplate_profile,
    extract_uidata_root,
    normalize_action_key,
    normalize_field_key,
)


ACTION_CONTAINER_KEYS = {
    "btnsource",
    "buttons",
    "buttonlist",
    "buttonsource",
    "toolbar",
    "toolbarbuttons",
    "actions",
    "actionlist",
}

ACTION_TRANSLATIONS = {
    "保存并新增": ("save", "and", "add"),
    "保存并继续": ("save", "and", "continue"),
    "预览签章": ("preview", "sign"),
    "提交": ("submit",),
    "签章": ("sign",),
    "撤回": ("withdraw",),
    "撤销": ("revoke",),
    "撤销签章": ("revoke", "sign"),
    "保存": ("save",),
    "新增": ("create",),
    "查询": ("query",),
    "审核": ("approve",),
    "确认": ("confirm",),
    "删除": ("remove",),
    "关闭": ("close",),
}


class MappingError(RuntimeError):
    """Base error for SmartPage runtime mapping."""


class MappingNotFoundError(MappingError):
    """Raised when a runtime mapping cannot be built."""


class MappingConflictError(MappingError):
    """Raised when a runtime mapping is not unique."""


def normalize_lookup_text(value: Optional[str]) -> str:
    return re.sub(r"[\s:：*]+", "", str(value or "").strip())


def _normalize_path_part(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())


def _dedupe_texts(values: list[str]) -> list[str]:
    seen: set[str] = set()
    results: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        results.append(text)
    return results


def _camel_case(parts: list[str]) -> str:
    if not parts:
        return ""
    first, *rest = [part for part in parts if part]
    return first + "".join(part[:1].upper() + part[1:] for part in rest)


def translate_action_label_to_method_name(label: str) -> str:
    """Convert a Chinese action label into an English camelCase method name."""
    raw = str(label or "").strip()
    if not raw:
        raise MappingError("Action label is empty; cannot generate method name")

    translated = ACTION_TRANSLATIONS.get(raw)
    if translated:
        return _camel_case(list(translated))

    ascii_tokens = [
        token.lower()
        for token in re.sub(r"[^a-zA-Z0-9 ]+", " ", raw).split()
        if token.strip()
    ]
    if ascii_tokens:
        return _camel_case(ascii_tokens)

    raise MappingError(f"Cannot translate action label into method name: {label}")


@dataclass(frozen=True)
class FieldSchema:
    stable_key: str
    label: str
    template_name: str
    raw_data_field: str


@dataclass(frozen=True)
class ActionSchema:
    stable_key: str
    label: str
    name: str
    div_code: str
    visible: int
    enabled: int
    source_type: str
    action_role: str = "generic"
    variant_code: str = ""


@dataclass(frozen=True)
class TabSchema:
    stable_key: str
    label: str
    div_code: str


@dataclass(frozen=True)
class StepSchema:
    stable_key: str
    label: str
    step_value: str
    step_code: str
    div_code: str = ""


@dataclass(frozen=True)
class RowCondition:
    field_key: str
    operator: str
    value: str


@dataclass(frozen=True)
class ActionVariantSchema:
    variant_code: str
    condition_text: str
    step_values: tuple[str, ...]
    row_conditions: tuple[RowCondition, ...]
    actions: tuple[ActionSchema, ...]

    def matches_step(self, step_item: "ResolvedStep | StepSchema | None") -> bool:
        if step_item is None or not self.step_values:
            return step_item is not None or not self.step_values

        step_aliases = {
            normalize_lookup_text(step_item.label),
            normalize_lookup_text(step_item.stable_key),
            normalize_lookup_text(getattr(step_item, "step_value", "")),
            normalize_lookup_text(getattr(step_item, "step_code", "")),
            normalize_field_key(step_item.stable_key),
            normalize_field_key(getattr(step_item, "step_value", "")),
            normalize_field_key(getattr(step_item, "step_code", "")),
        }
        return any(
            normalize_lookup_text(value) in step_aliases or normalize_field_key(value) in step_aliases
            for value in self.step_values
        )


@dataclass(frozen=True)
class DomFieldCandidate:
    fieldid: str
    label_text: str = ""
    tag_name: str = ""
    input_type: str = ""
    role: str = ""
    class_name: str = ""
    host_tag_name: str = ""
    container_fieldids: tuple[str, ...] = ()


@dataclass(frozen=True)
class DomActionCandidate:
    fieldid: str
    text: str = ""
    tag_name: str = ""
    role: str = ""
    class_name: str = ""


@dataclass(frozen=True)
class DomTabCandidate:
    fieldid: str
    text: str = ""
    node_key: str = ""
    active: bool = False


@dataclass(frozen=True)
class DomStepCandidate:
    fieldid: str
    text: str = ""
    node_key: str = ""
    active: bool = False


@dataclass(frozen=True)
class ResolvedField:
    stable_key: str
    label: str
    template_name: str
    raw_data_field: str
    fieldid: str
    behavior_type: str = "text_input"
    tag_name: str = ""
    role: str = ""
    class_name: str = ""
    confidence: int = 0
    reasoning: tuple[str, ...] = ()

    @property
    def aliases(self) -> list[str]:
        return _dedupe_texts(
            [
                self.label,
                self.stable_key,
                self.template_name,
                self.raw_data_field,
            ]
        )


@dataclass(frozen=True)
class ResolvedAction:
    stable_key: str
    label: str
    name: str
    div_code: str
    fieldid: str
    method_name: str
    visible: int
    enabled: int
    source_type: str
    action_role: str = "generic"
    variant_code: str = ""
    behavior_type: str = "button"
    tag_name: str = ""
    role: str = ""
    class_name: str = ""
    confidence: int = 0
    reasoning: tuple[str, ...] = ()

    @property
    def aliases(self) -> list[str]:
        return _dedupe_texts(
            [
                self.label,
                self.stable_key,
                self.name,
                self.div_code,
                self.variant_code,
            ]
        )


@dataclass(frozen=True)
class ResolvedTab:
    stable_key: str
    label: str
    div_code: str
    fieldid: str
    active: bool
    behavior_type: str = "tab"
    confidence: int = 0
    reasoning: tuple[str, ...] = ()

    @property
    def aliases(self) -> list[str]:
        return _dedupe_texts(
            [
                self.label,
                self.stable_key,
                self.div_code,
                self.fieldid,
            ]
        )


@dataclass(frozen=True)
class ResolvedStep:
    stable_key: str
    label: str
    step_value: str
    step_code: str
    div_code: str
    fieldid: str
    active: bool
    behavior_type: str = "step"
    confidence: int = 0
    reasoning: tuple[str, ...] = ()

    @property
    def aliases(self) -> list[str]:
        return _dedupe_texts(
            [
                self.label,
                self.stable_key,
                self.step_value,
                self.step_code,
                self.div_code,
                self.fieldid,
            ]
        )


@dataclass(frozen=True)
class ResolvedActionVariant:
    variant_code: str
    condition_text: str
    step_values: tuple[str, ...]
    row_conditions: tuple[RowCondition, ...]
    actions: tuple[ResolvedAction, ...]

    def matches_row_context(self, row_context: Optional[dict[str, Any]] = None) -> bool:
        if not self.row_conditions:
            return True
        if not row_context:
            return False

        normalized_context = {
            normalize_lookup_text(key) or normalize_field_key(key): str(value)
            for key, value in row_context.items()
        }
        for condition in self.row_conditions:
            context_key = normalize_lookup_text(condition.field_key) or normalize_field_key(condition.field_key)
            current_value = normalized_context.get(context_key)
            if current_value is None:
                return False
            if not _row_condition_matches(current_value, condition):
                return False
        return True


@dataclass(frozen=True)
class SemanticTarget:
    semantic_type: str
    stable_key: str
    label: str
    fieldid: str
    behavior_type: str
    tag_name: str = ""
    role: str = ""
    class_name: str = ""
    action_role: str = ""
    confidence: int = 0
    reasoning: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuntimeMapping:
    fields: tuple[ResolvedField, ...]
    actions: tuple[ResolvedAction, ...]
    tabs: tuple[ResolvedTab, ...] = ()
    steps: tuple[ResolvedStep, ...] = ()
    action_variants: tuple[ResolvedActionVariant, ...] = ()
    sources: tuple[str, ...] = ()
    _field_alias_index: dict[str, ResolvedField] = field(default_factory=dict)
    _action_alias_index: dict[str, ResolvedAction] = field(default_factory=dict)
    _tab_alias_index: dict[str, ResolvedTab] = field(default_factory=dict)
    _step_alias_index: dict[str, ResolvedStep] = field(default_factory=dict)
    _footer_action_alias_index: dict[str, ResolvedAction] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "_field_alias_index", self._build_field_alias_index())
        object.__setattr__(self, "_action_alias_index", self._build_action_alias_index())
        object.__setattr__(self, "_tab_alias_index", self._build_tab_alias_index())
        object.__setattr__(self, "_step_alias_index", self._build_step_alias_index())
        object.__setattr__(self, "_footer_action_alias_index", self._build_footer_action_alias_index())

    def _build_field_alias_index(self) -> dict[str, ResolvedField]:
        index: dict[str, ResolvedField] = {}
        for field_item in self.fields:
            for alias in field_item.aliases:
                key = normalize_lookup_text(alias) or normalize_field_key(alias)
                if key and key not in index:
                    index[key] = field_item
        return index

    def _build_action_alias_index(self) -> dict[str, ResolvedAction]:
        index: dict[str, ResolvedAction] = {}
        for action_item in self.actions:
            for alias in action_item.aliases:
                key = normalize_lookup_text(alias) or normalize_action_key(alias)
                if not key:
                    continue
                existing = index.get(key)
                if existing is None or (
                    existing.source_type != "btnSource" and action_item.source_type == "btnSource"
                ):
                    index[key] = action_item
        return index

    def _build_tab_alias_index(self) -> dict[str, ResolvedTab]:
        index: dict[str, ResolvedTab] = {}
        for tab_item in self.tabs:
            for alias in tab_item.aliases:
                key = normalize_lookup_text(alias) or normalize_action_key(alias)
                if key and key not in index:
                    index[key] = tab_item
        return index

    def _build_step_alias_index(self) -> dict[str, ResolvedStep]:
        index: dict[str, ResolvedStep] = {}
        for step_item in self.steps:
            for alias in step_item.aliases:
                key = normalize_lookup_text(alias) or normalize_action_key(alias)
                if key and key not in index:
                    index[key] = step_item
        return index

    def _build_footer_action_alias_index(self) -> dict[str, ResolvedAction]:
        index: dict[str, ResolvedAction] = {}
        for action_item in self.actions:
            if action_item.action_role != "footer":
                continue
            for alias in action_item.aliases:
                key = normalize_lookup_text(alias) or normalize_action_key(alias)
                if key and key not in index:
                    index[key] = action_item
        return index

    def get_field(self, alias: str) -> ResolvedField:
        key = normalize_lookup_text(alias) or normalize_field_key(alias)
        field_item = self._field_alias_index.get(key)
        if field_item is None:
            raise MappingNotFoundError(f"Field not found in runtime mapping: {alias}")
        return field_item

    def describe_field(self, alias: str) -> SemanticTarget:
        field_item = self.get_field(alias)
        return SemanticTarget(
            semantic_type="field",
            stable_key=field_item.stable_key,
            label=field_item.label,
            fieldid=field_item.fieldid,
            behavior_type=field_item.behavior_type,
            tag_name=field_item.tag_name,
            role=field_item.role,
            class_name=field_item.class_name,
            confidence=field_item.confidence,
            reasoning=field_item.reasoning,
        )

    def get_action_by_label(self, label: str) -> ResolvedAction:
        key = normalize_lookup_text(label) or normalize_action_key(label)
        action_item = self._action_alias_index.get(key)
        if action_item is None:
            raise MappingNotFoundError(f"Action not found in runtime mapping: {label}")
        return action_item

    def describe_action(
        self,
        label: str,
        *,
        step_alias: Optional[str] = None,
        row_context: Optional[dict[str, Any]] = None,
    ) -> SemanticTarget:
        action_item = self.resolve_action(label, step_alias=step_alias, row_context=row_context)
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

    def get_footer_action(self, label: str) -> ResolvedAction:
        key = normalize_lookup_text(label) or normalize_action_key(label)
        action_item = self._footer_action_alias_index.get(key)
        if action_item is None:
            raise MappingNotFoundError(f"Footer action not found in runtime mapping: {label}")
        return action_item

    def get_tab(self, alias: str) -> ResolvedTab:
        key = normalize_lookup_text(alias) or normalize_action_key(alias)
        tab_item = self._tab_alias_index.get(key)
        if tab_item is None:
            raise MappingNotFoundError(f"Tab not found in runtime mapping: {alias}")
        return tab_item

    def describe_tab(self, alias: str) -> SemanticTarget:
        tab_item = self.get_tab(alias)
        return SemanticTarget(
            semantic_type="tab",
            stable_key=tab_item.stable_key,
            label=tab_item.label,
            fieldid=tab_item.fieldid,
            behavior_type=tab_item.behavior_type,
            confidence=tab_item.confidence,
            reasoning=tab_item.reasoning,
        )

    def get_step(self, alias: str) -> ResolvedStep:
        key = normalize_lookup_text(alias) or normalize_action_key(alias)
        step_item = self._step_alias_index.get(key)
        if step_item is None:
            raise MappingNotFoundError(f"Step not found in runtime mapping: {alias}")
        return step_item

    def describe_step(self, alias: str) -> SemanticTarget:
        step_item = self.get_step(alias)
        return SemanticTarget(
            semantic_type="step",
            stable_key=step_item.stable_key,
            label=step_item.label,
            fieldid=step_item.fieldid,
            behavior_type=step_item.behavior_type,
            confidence=step_item.confidence,
            reasoning=step_item.reasoning,
        )

    def get_current_step(self) -> Optional[ResolvedStep]:
        for step_item in self.steps:
            if step_item.active:
                return step_item
        return None

    def list_visible_enabled_actions(self) -> list[ResolvedAction]:
        current_step = self.get_current_step()
        if current_step is not None and self.action_variants:
            return [
                action_item
                for action_item in self.list_actions_for_step(current_step.label)
                if action_item.visible == 1 and action_item.enabled == 1 and action_item.source_type == "btnSource"
            ]
        return [
            action_item
            for action_item in self.actions
            if action_item.visible == 1 and action_item.enabled == 1 and action_item.source_type == "btnSource"
        ]

    def list_footer_actions(self) -> list[ResolvedAction]:
        return [
            action_item
            for action_item in self.actions
            if action_item.visible == 1 and action_item.enabled == 1 and action_item.action_role == "footer"
        ]

    def list_tabs(self) -> list[ResolvedTab]:
        return list(self.tabs)

    def list_steps(self) -> list[ResolvedStep]:
        return list(self.steps)

    def list_actions_for_step(
        self,
        step_alias: Optional[str] = None,
        *,
        row_context: Optional[dict[str, Any]] = None,
    ) -> list[ResolvedAction]:
        step_item = self.get_step(step_alias) if step_alias else self.get_current_step()
        if step_item is None or not self.action_variants:
            return list(self.actions)

        variant_actions: list[ResolvedAction] = []
        seen_fieldids: set[str] = set()
        for variant in self.action_variants:
            if not _action_variant_matches_step(variant, step_item):
                continue
            if not variant.matches_row_context(row_context):
                continue
            for action_item in variant.actions:
                if action_item.fieldid in seen_fieldids:
                    continue
                seen_fieldids.add(action_item.fieldid)
                variant_actions.append(action_item)

        if variant_actions:
            return variant_actions
        return list(self.actions)

    def resolve_action(
        self,
        label: str,
        *,
        step_alias: Optional[str] = None,
        row_context: Optional[dict[str, Any]] = None,
    ) -> ResolvedAction:
        candidates = [
            action_item
            for action_item in self.list_actions_for_step(step_alias, row_context=row_context)
            if _action_alias_matches(action_item, label)
        ]
        if not candidates:
            return self.get_action_by_label(label)

        unique_fieldids = {item.fieldid for item in candidates}
        if len(unique_fieldids) != 1:
            raise MappingConflictError(f"Action is ambiguous in current step context: {label}")
        return candidates[0]


def extract_form_items(payload: Any) -> list[FieldSchema]:
    profile = build_matchtemplate_profile(payload)
    results: list[FieldSchema] = []
    for item in profile.get("formItems", []):
        stable_key = normalize_field_key(item.get("dataField"))
        label = str(item.get("label", "") or "")
        if not stable_key or not label:
            continue
        results.append(
            FieldSchema(
                stable_key=stable_key,
                label=label,
                template_name=str(item.get("name", "") or ""),
                raw_data_field=str(item.get("dataField", "") or ""),
            )
        )
    return results


def extract_leaf_actions(payload: Any) -> list[ActionSchema]:
    root = extract_uidata_root(payload)
    if not root:
        return []

    raw_items = _collect_nodes_with_ancestors(root, lambda node: node.get("nodeType") == "leafItem")
    results: list[ActionSchema] = []
    for item, ancestors in raw_items:
        stable_key = str(item.get("divCode") or item.get("name") or item.get("label") or "").strip()
        label = str(item.get("label") or "")
        if not stable_key or not label:
            continue
        visible = 0 if int(item.get("hide", 0) or 0) == 1 else 1
        action_role = _infer_leaf_action_role(item, ancestors)
        results.append(
            ActionSchema(
                stable_key=stable_key,
                label=label,
                name=str(item.get("name") or ""),
                div_code=str(item.get("divCode") or ""),
                visible=visible,
                enabled=1,
                source_type="leafItem",
                action_role=action_role,
            )
        )
    return results


def extract_tab_items(payload: Any) -> list[TabSchema]:
    root = extract_uidata_root(payload)
    if not root:
        return []

    raw_items = _collect_nodes_with_ancestors(
        root,
        lambda node: str(node.get("label") or "").strip(),
    )
    results: list[TabSchema] = []
    for item, ancestors in raw_items:
        if not _belongs_to_tabs(item, ancestors):
            continue
        if str(item.get("nodeType") or "") == "tabs":
            continue
        direct_parent = ancestors[-1] if ancestors else {}
        if str(direct_parent.get("nodeType") or "") != "tabs" and str(direct_parent.get("name") or "") not in {
            "LCDTabs",
            "LCDBITabs",
        }:
            continue
        results.append(
            TabSchema(
                stable_key=str(item.get("divCode") or item.get("label") or "").strip(),
                label=str(item.get("label") or "").strip(),
                div_code=str(item.get("divCode") or "").strip(),
            )
        )
    return results


def extract_step_items(payload: Any) -> list[StepSchema]:
    root = extract_uidata_root(payload)
    if not root:
        return []

    raw_items = _collect_nodes_with_ancestors(
        root,
        lambda node: _is_step_node(node),
    )
    results: list[StepSchema] = []
    seen: set[str] = set()
    for item, _ancestors in raw_items:
        label = str(item.get("label") or item.get("title") or "").strip()
        step_value = _extract_step_value(item)
        step_code = _extract_step_code(item)
        div_code = str(item.get("divCode") or item.get("key") or "").strip()
        stable_key = str(step_value or step_code or div_code or label).strip()
        if not stable_key or not label:
            continue
        unique_key = f"{normalize_lookup_text(label)}::{normalize_lookup_text(step_value or step_code or div_code)}"
        if unique_key in seen:
            continue
        seen.add(unique_key)
        results.append(
            StepSchema(
                stable_key=stable_key,
                label=label,
                step_value=step_value,
                step_code=step_code,
                div_code=div_code,
            )
        )
    return results


def extract_btnsource_actions(payload: Any) -> list[ActionSchema]:
    results: list[ActionSchema] = []
    stack: list[tuple[Any, bool]] = [(payload, False)]
    while stack:
        current, in_status_variant = stack.pop()
        if isinstance(current, list):
            stack.extend((item, in_status_variant) for item in current)
            continue
        if not isinstance(current, dict):
            continue

        for key, value in current.items():
            normalized_key = str(key).lower()
            if normalized_key == "statustobtn" and isinstance(value, list):
                stack.extend((item, True) for item in value)
                continue
            if normalized_key == "btnsource" and isinstance(value, list):
                if in_status_variant:
                    continue
                for item in value:
                    stable_key = str(
                        item.get("divCode") or item.get("name") or item.get("label") or ""
                    ).strip()
                    label = str(item.get("label") or item.get("name") or "")
                    if not stable_key or not label:
                        continue
                    results.append(
                        ActionSchema(
                            stable_key=stable_key,
                            label=label,
                            name=str(item.get("name") or ""),
                            div_code=str(item.get("divCode") or ""),
                            visible=int(item.get("bVisible", item.get("visible", 0)) or 0),
                            enabled=int(item.get("bEnable", item.get("enabled", 0)) or 0),
                            source_type="btnSource",
                        )
                    )
            elif isinstance(value, (dict, list)):
                stack.append((value, in_status_variant))
    return results


def extract_action_variants(payload: Any) -> list[ActionVariantSchema]:
    results: list[ActionVariantSchema] = []
    stack = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            stack.extend(current)
            continue
        if not isinstance(current, dict):
            continue

        for key, value in current.items():
            normalized_key = str(key).lower()
            if normalized_key == "statustobtn" and isinstance(value, list):
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    variant_code = str(
                        item.get("cCode")
                        or item.get("code")
                        or item.get("key")
                        or item.get("stepValue")
                        or ""
                    ).strip()
                    condition = item.get("cCondition")
                    condition_text = _stringify_condition(condition)
                    step_values = _dedupe_texts(
                        [
                            *_extract_step_values_from_condition(condition),
                            *(_normalize_condition_tokens(item.get("stepValue"))),
                            *(_normalize_condition_tokens(item.get("stepValues"))),
                            *(_normalize_condition_tokens(item.get("stepcode"))),
                            *(_normalize_condition_tokens(item.get("stepCode"))),
                            variant_code,
                        ]
                    )
                    row_conditions = tuple(_extract_row_conditions(condition))
                    actions = tuple(
                        _build_action_schema_from_btnsource(action_item, variant_code=variant_code)
                        for action_item in (item.get("btnSource") or [])
                        if isinstance(action_item, dict)
                    )
                    if not variant_code or not actions:
                        continue
                    results.append(
                        ActionVariantSchema(
                            variant_code=variant_code,
                            condition_text=condition_text,
                            step_values=tuple(step_values),
                            row_conditions=row_conditions,
                            actions=actions,
                        )
                    )
            elif isinstance(value, (dict, list)):
                stack.append(value)
    return results


async def collect_dom_snapshot(page) -> dict[str, list[dict[str, Any]]]:
    """Collect fieldid-bound field and action candidates from the current page."""
    return await page.evaluate(
        """() => {
            const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
            const normalizeText = (text) => (text || '').replace(/[\\s\\n\\r\\t]+/g, ' ').trim();
            const normalizeLabel = (text) => normalizeText(text).replace(/[：:*]/g, '').trim();

            const fieldItems = [];
            const seenFields = new Set();
            const fieldNodes = Array.from(document.querySelectorAll(
              'input[fieldid], textarea[fieldid], select[fieldid], [fieldid] input, [fieldid] textarea, [fieldid] select'
            ));

            for (const node of fieldNodes) {
              if (!visible(node)) continue;
              const directFieldId = node.getAttribute('fieldid');
              const host = node.closest('[fieldid]');
              const fieldid = directFieldId || (host ? host.getAttribute('fieldid') : '');
              if (!fieldid || seenFields.has(fieldid)) continue;
              seenFields.add(fieldid);

              const container =
                node.closest('.form-item, .wui-form-item, [class*="formItem"], [class*="form-item"], td, th') ||
                host ||
                node.parentElement;

              let labelText = '';
              const containerFieldIds = [];
              if (container) {
                const relatedNodes = [container, ...container.querySelectorAll('[fieldid]')];
                for (const relatedNode of relatedNodes) {
                  const relatedFieldId = relatedNode.getAttribute && relatedNode.getAttribute('fieldid');
                  if (relatedFieldId) containerFieldIds.push(relatedFieldId);
                }

                const labels = Array.from(container.querySelectorAll('label, span, div, td, th'));
                for (const labelNode of labels) {
                  if (!visible(labelNode)) continue;
                  const text = normalizeLabel(labelNode.textContent);
                  if (!text || text.length > 40) continue;
                  if (labelNode.querySelector('input, textarea, select, button, [role="button"]')) continue;
                  if (text === fieldid) continue;
                  labelText = text;
                  break;
                }
              }

              fieldItems.push({
                fieldid,
                label_text: labelText,
                tag_name: String(node.tagName || '').toLowerCase(),
                input_type: String(node.getAttribute('type') || '').toLowerCase(),
                role: String(node.getAttribute('role') || '').toLowerCase(),
                class_name: String(node.className || ''),
                host_tag_name: String((host && host.tagName) || '').toLowerCase(),
                container_fieldids: Array.from(new Set(containerFieldIds)),
              });
            }

            const actionItems = [];
            const seenActions = new Set();
            const actionNodes = Array.from(document.querySelectorAll('[fieldid]'));
            for (const node of actionNodes) {
              if (!visible(node)) continue;
              const fieldid = node.getAttribute('fieldid');
              if (!fieldid || seenActions.has(fieldid)) continue;

              const className = String(node.className || '');
              const tagName = String(node.tagName || '').toLowerCase();
              const isButtonLike =
                tagName === 'button' ||
                node.getAttribute('role') === 'button' ||
                /button|btn/i.test(className) ||
                /btn/i.test(fieldid);

              if (!isButtonLike) continue;
              seenActions.add(fieldid);
              actionItems.push({
                fieldid,
                text: normalizeText(node.innerText || node.textContent || ''),
                tag_name: tagName,
                role: String(node.getAttribute('role') || '').toLowerCase(),
                class_name: className,
              });
            }

            const tabItems = [];
            const seenTabs = new Set();
            const tabNodes = Array.from(document.querySelectorAll('[role="tab"], [role="tab"] [fieldid], [fieldid$="_tab"]'));
            for (const rawNode of tabNodes) {
              const node = rawNode.closest('[role="tab"]') || rawNode;
              if (!visible(node)) continue;

              const fieldNode =
                (node.hasAttribute('fieldid') ? node : node.querySelector('[fieldid]')) ||
                (String(rawNode.getAttribute && rawNode.getAttribute('fieldid') || '').endsWith('_tab') ? rawNode : null);
              const fieldid = fieldNode && fieldNode.getAttribute ? fieldNode.getAttribute('fieldid') : '';
              if (!fieldid || seenTabs.has(fieldid)) continue;
              seenTabs.add(fieldid);

              tabItems.push({
                fieldid,
                text: normalizeText(node.innerText || node.textContent || fieldNode.innerText || fieldNode.textContent || ''),
                node_key: String(node.getAttribute('nodekey') || fieldNode.getAttribute('nodekey') || ''),
                active:
                  String(node.getAttribute('aria-selected') || '').toLowerCase() === 'true' ||
                  /active/i.test(String(node.className || '')),
              });
            }

            const stepItems = [];
            const seenSteps = new Set();
            const stepNodes = Array.from(document.querySelectorAll(
              '.wui-steps-item, .ant-steps-item, [aria-current="step"], [class*="steps"] [fieldid], [class*="step"] [fieldid]'
            ));
            for (const rawNode of stepNodes) {
              const node =
                rawNode.closest('.wui-steps-item, .ant-steps-item, [aria-current="step"], [role="listitem"]') ||
                rawNode;
              if (!visible(node)) continue;

              const fieldNode =
                (node.hasAttribute('fieldid') ? node : node.querySelector('[fieldid]')) ||
                (rawNode.hasAttribute('fieldid') ? rawNode : null);
              const fieldid = fieldNode && fieldNode.getAttribute ? fieldNode.getAttribute('fieldid') : '';
              if (!fieldid || seenSteps.has(fieldid)) continue;
              seenSteps.add(fieldid);

              stepItems.push({
                fieldid,
                text: normalizeText(node.innerText || node.textContent || fieldNode.innerText || fieldNode.textContent || ''),
                node_key: String(node.getAttribute('nodekey') || fieldNode.getAttribute('nodekey') || ''),
                active:
                  String(node.getAttribute('aria-current') || '').toLowerCase() === 'step' ||
                  /active|process|current/i.test(String(node.className || '')),
              });
            }

            return { fields: fieldItems, actions: actionItems, tabs: tabItems, steps: stepItems };
        }"""
    )


def build_runtime_mapping(
    schema_payloads: list[dict[str, Any]],
    dom_snapshot: Optional[dict[str, Any]] = None,
) -> RuntimeMapping:
    if not schema_payloads:
        raise MappingNotFoundError("No schema entries were captured")

    dom_snapshot = dom_snapshot or {}
    dom_fields = [DomFieldCandidate(**item) for item in dom_snapshot.get("fields", [])]
    dom_actions = [DomActionCandidate(**item) for item in dom_snapshot.get("actions", [])]
    dom_tabs = [DomTabCandidate(**item) for item in dom_snapshot.get("tabs", [])]
    dom_steps = [DomStepCandidate(**item) for item in dom_snapshot.get("steps", [])]

    field_map: dict[str, ResolvedField] = {}
    action_map: dict[str, ResolvedAction] = {}
    tab_map: dict[str, ResolvedTab] = {}
    step_map: dict[str, ResolvedStep] = {}
    action_variants: list[ResolvedActionVariant] = []
    sources: list[str] = []

    for entry in schema_payloads:
        payload = entry.get("payload")
        if not payload:
            continue

        source = str(entry.get("source") or entry.get("url") or "runtime").strip()
        if source:
            sources.append(source)

        for field_item in extract_form_items(payload):
            candidate = _resolve_unique_field(field_item, dom_fields)
            unique_key = f"{field_item.stable_key}::{normalize_lookup_text(field_item.label)}"
            if unique_key not in field_map:
                field_map[unique_key] = ResolvedField(
                    stable_key=field_item.stable_key,
                    label=field_item.label,
                    template_name=field_item.template_name,
                    raw_data_field=field_item.raw_data_field,
                    fieldid=candidate.fieldid,
                    behavior_type=_infer_field_behavior(candidate),
                    tag_name=candidate.tag_name,
                    role=candidate.role,
                    class_name=candidate.class_name,
                    confidence=_score_field_candidate(field_item, candidate),
                    reasoning=tuple(_explain_field_resolution(field_item, candidate)),
                )

        for tab_item in extract_tab_items(payload):
            try:
                candidate = _resolve_unique_tab(tab_item, dom_tabs)
            except MappingError:
                continue
            unique_key = f"{normalize_lookup_text(tab_item.label)}::{normalize_field_key(tab_item.div_code)}"
            if unique_key not in tab_map:
                tab_map[unique_key] = ResolvedTab(
                    stable_key=tab_item.stable_key,
                    label=tab_item.label,
                    div_code=tab_item.div_code,
                    fieldid=candidate.fieldid,
                    active=candidate.active,
                    confidence=_score_tab_candidate(tab_item, candidate),
                    reasoning=tuple(_explain_tab_resolution(tab_item, candidate)),
                )

        for step_item in extract_step_items(payload):
            try:
                candidate = _resolve_unique_step(step_item, dom_steps)
            except MappingError:
                continue
            unique_key = f"{normalize_lookup_text(step_item.label)}::{normalize_lookup_text(step_item.step_value or step_item.step_code or step_item.stable_key)}"
            if unique_key not in step_map:
                step_map[unique_key] = ResolvedStep(
                    stable_key=step_item.stable_key,
                    label=step_item.label,
                    step_value=step_item.step_value,
                    step_code=step_item.step_code,
                    div_code=step_item.div_code,
                    fieldid=candidate.fieldid,
                    active=candidate.active,
                    confidence=_score_step_candidate(step_item, candidate),
                    reasoning=tuple(_explain_step_resolution(step_item, candidate)),
                )

    current_step = next((item for item in step_map.values() if item.active), None)

    for entry in schema_payloads:
        payload = entry.get("payload")
        if not payload:
            continue

        for action_item in [*extract_leaf_actions(payload), *extract_btnsource_actions(payload)]:
            if not (action_item.visible == 1 and action_item.enabled == 1):
                continue
            try:
                candidate = _resolve_unique_action(action_item, dom_actions)
            except MappingNotFoundError:
                # Schema-visible actions may be hidden at runtime by onMount rules or surface state.
                continue
            _store_resolved_action(action_map, action_item, candidate)

        for variant in extract_action_variants(payload):
            if current_step is None or not variant.matches_step(current_step):
                continue

            resolved_actions: list[ResolvedAction] = []
            for action_item in variant.actions:
                if not (action_item.visible == 1 and action_item.enabled == 1):
                    continue
                try:
                    candidate = _resolve_unique_action(action_item, dom_actions)
                except MappingError:
                    continue
                resolved_action = _build_resolved_action(action_item, candidate)
                resolved_actions.append(resolved_action)
                _store_resolved_action(action_map, action_item, candidate)

            if resolved_actions:
                action_variants.append(
                    ResolvedActionVariant(
                        variant_code=variant.variant_code,
                        condition_text=variant.condition_text,
                        step_values=variant.step_values,
                        row_conditions=variant.row_conditions,
                        actions=tuple(resolved_actions),
                    )
                )

    return RuntimeMapping(
        fields=tuple(field_map.values()),
        actions=tuple(action_map.values()),
        tabs=tuple(tab_map.values()),
        steps=tuple(step_map.values()),
        action_variants=tuple(action_variants),
        sources=tuple(_dedupe_texts(sources)),
    )


def _resolve_unique_field(
    field_item: FieldSchema,
    candidates: list[DomFieldCandidate],
) -> DomFieldCandidate:
    scored = []
    for candidate in candidates:
        score = _score_field_candidate(field_item, candidate)
        if score > 0:
            scored.append((score, candidate))
    if not scored:
        raise MappingNotFoundError(f"Field mapping not found: {field_item.label}")

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score = scored[0][0]
    best_matches = [candidate for score, candidate in scored if score == best_score]
    unique_fieldids = {candidate.fieldid for candidate in best_matches}
    if len(unique_fieldids) != 1:
        raise MappingConflictError(f"Field mapping is not unique: {field_item.label}")
    return best_matches[0]


def _resolve_unique_action(
    action_item: ActionSchema,
    candidates: list[DomActionCandidate],
) -> DomActionCandidate:
    scored = []
    for candidate in candidates:
        score = _score_action_candidate(action_item, candidate)
        if score > 0:
            scored.append((score, candidate))
    if not scored:
        raise MappingNotFoundError(f"Action mapping not found: {action_item.label}")

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score = scored[0][0]
    best_matches = [candidate for score, candidate in scored if score == best_score]
    unique_fieldids = {candidate.fieldid for candidate in best_matches}
    if len(unique_fieldids) != 1:
        raise MappingConflictError(f"Action mapping is not unique: {action_item.label}")
    return best_matches[0]


def _resolve_unique_tab(
    tab_item: TabSchema,
    candidates: list[DomTabCandidate],
) -> DomTabCandidate:
    scored = []
    for candidate in candidates:
        score = _score_tab_candidate(tab_item, candidate)
        if score > 0:
            scored.append((score, candidate))
    if not scored:
        raise MappingNotFoundError(f"Tab mapping not found: {tab_item.label}")

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score = scored[0][0]
    best_matches = [candidate for score, candidate in scored if score == best_score]
    unique_fieldids = {candidate.fieldid for candidate in best_matches}
    if len(unique_fieldids) != 1:
        raise MappingConflictError(f"Tab mapping is not unique: {tab_item.label}")
    return best_matches[0]


def _resolve_unique_step(
    step_item: StepSchema,
    candidates: list[DomStepCandidate],
) -> DomStepCandidate:
    scored = []
    for candidate in candidates:
        score = _score_step_candidate(step_item, candidate)
        if score > 0:
            scored.append((score, candidate))
    if not scored:
        raise MappingNotFoundError(f"Step mapping not found: {step_item.label}")

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score = scored[0][0]
    best_matches = [candidate for score, candidate in scored if score == best_score]
    unique_fieldids = {candidate.fieldid for candidate in best_matches}
    if len(unique_fieldids) != 1:
        raise MappingConflictError(f"Step mapping is not unique: {step_item.label}")
    return best_matches[0]


def _score_field_candidate(field_item: FieldSchema, candidate: DomFieldCandidate) -> int:
    score = 0
    field_label = normalize_lookup_text(field_item.label)
    candidate_label = normalize_lookup_text(candidate.label_text)
    candidate_base = normalize_field_key(candidate.fieldid)
    container_bases = [normalize_field_key(value) for value in candidate.container_fieldids]

    if field_label and candidate_label == field_label:
        score += 100
    if field_item.stable_key and candidate_base == field_item.stable_key:
        score += 80
    if field_item.template_name and candidate_base == normalize_field_key(field_item.template_name):
        score += 60
    if field_item.raw_data_field and candidate_base == normalize_field_key(field_item.raw_data_field):
        score += 60
    if field_item.stable_key in container_bases:
        score += 40
    return score


def _score_action_candidate(action_item: ActionSchema, candidate: DomActionCandidate) -> int:
    score = 0
    action_label = normalize_lookup_text(action_item.label)
    candidate_text = normalize_lookup_text(candidate.text)
    candidate_base = normalize_field_key(candidate.fieldid)

    if action_label and candidate_text == action_label:
        score += 100
    if action_item.div_code and candidate_base == normalize_field_key(action_item.div_code):
        score += 80
    if action_item.name and candidate_base == normalize_field_key(action_item.name):
        score += 60
    return score


def _score_tab_candidate(tab_item: TabSchema, candidate: DomTabCandidate) -> int:
    score = 0
    tab_label = normalize_lookup_text(tab_item.label)
    candidate_text = normalize_lookup_text(candidate.text)
    candidate_field = normalize_field_key(candidate.fieldid)
    candidate_node_key = normalize_field_key(candidate.node_key)
    tab_div_code = normalize_field_key(tab_item.div_code)

    if tab_label and candidate_text == tab_label:
        score += 100
    if tab_div_code and candidate_node_key == tab_div_code:
        score += 90
    if tab_div_code and candidate_field == normalize_field_key(f"{tab_item.div_code}_tab"):
        score += 80
    if candidate.active:
        score += 5
    return score


def _score_step_candidate(step_item: StepSchema, candidate: DomStepCandidate) -> int:
    score = 0
    step_label = normalize_lookup_text(step_item.label)
    candidate_text = normalize_lookup_text(candidate.text)
    step_key = normalize_field_key(step_item.div_code or step_item.step_value or step_item.step_code or step_item.stable_key)
    candidate_field = normalize_field_key(candidate.fieldid)
    candidate_node_key = normalize_field_key(candidate.node_key)

    if step_label and candidate_text == step_label:
        score += 100
    if step_key and candidate_node_key == step_key:
        score += 90
    if step_key and candidate_field == step_key:
        score += 80
    if candidate.active:
        score += 5
    return score


def _belongs_to_tabs(item: dict[str, Any], ancestors: tuple[dict[str, Any], ...]) -> bool:
    if str(item.get("nodeType") or "") == "tabs":
        return False
    for ancestor in ancestors:
        if str(ancestor.get("nodeType") or "") == "tabs":
            return True
        if str(ancestor.get("name") or "") == "LCDTabs":
            return True
    return False


def _infer_leaf_action_role(item: dict[str, Any], ancestors: tuple[dict[str, Any], ...]) -> str:
    if _has_table_action(item):
        return "table_toolbar"

    for ancestor in reversed(ancestors):
        if str(ancestor.get("nodeType") or "") != "toolbar":
            continue
        toolbar_label = str(ancestor.get("label") or "")
        if "表格工具条" in toolbar_label:
            return "table_toolbar"
        return "footer"

    return "generic"


def _has_table_action(item: dict[str, Any]) -> bool:
    for action in item.get("actions", {}).get("onClick", []) or []:
        if str(action.get("actionType") or "") == "table":
            return True
    return False


def _build_action_schema_from_btnsource(item: dict[str, Any], *, variant_code: str = "") -> ActionSchema:
    return ActionSchema(
        stable_key=str(item.get("divCode") or item.get("name") or item.get("label") or "").strip(),
        label=str(item.get("label") or item.get("name") or ""),
        name=str(item.get("name") or ""),
        div_code=str(item.get("divCode") or ""),
        visible=int(item.get("bVisible", item.get("visible", 0)) or 0),
        enabled=int(item.get("bEnable", item.get("enabled", 0)) or 0),
        source_type="btnSource",
        variant_code=variant_code,
    )


def _build_resolved_action(action_item: ActionSchema, candidate: DomActionCandidate) -> ResolvedAction:
    return ResolvedAction(
        stable_key=action_item.stable_key,
        label=action_item.label,
        name=action_item.name,
        div_code=action_item.div_code,
        fieldid=candidate.fieldid,
        method_name=translate_action_label_to_method_name(action_item.label),
        visible=action_item.visible,
        enabled=action_item.enabled,
        source_type=action_item.source_type,
        action_role=action_item.action_role,
        variant_code=action_item.variant_code,
        behavior_type=_infer_action_behavior(action_item, candidate),
        tag_name=candidate.tag_name,
        role=candidate.role,
        class_name=candidate.class_name,
        confidence=_score_action_candidate(action_item, candidate),
        reasoning=tuple(_explain_action_resolution(action_item, candidate)),
    )


def _infer_field_behavior(candidate: DomFieldCandidate) -> str:
    input_type = str(candidate.input_type or "").lower()
    class_name = str(candidate.class_name or "").lower()
    fieldid = str(candidate.fieldid or "").lower()
    tag_name = str(candidate.tag_name or "").lower()
    if tag_name == "select":
        return "native_select"
    if any(token in fieldid for token in ("search_input",)) or "select" in class_name:
        return "search_select"
    if "date" in input_type or "date" in fieldid:
        return "date_input"
    if tag_name == "textarea":
        return "textarea"
    return "text_input"


def _infer_action_behavior(action_item: ActionSchema, candidate: DomActionCandidate) -> str:
    class_name = str(candidate.class_name or "").lower()
    role = str(candidate.role or "").lower()
    if role == "menuitem":
        return "menuitem"
    if "dropdown-trigger" in class_name:
        return "dropdown_trigger"
    if action_item.action_role == "footer":
        return "footer_button"
    return "button"


def _explain_field_resolution(field_item: FieldSchema, candidate: DomFieldCandidate) -> list[str]:
    reasons = [f"field '{field_item.label}' matched runtime fieldid '{candidate.fieldid}'"]
    if normalize_lookup_text(candidate.label_text) == normalize_lookup_text(field_item.label):
        reasons.append("runtime label matched schema label")
    if normalize_field_key(candidate.fieldid) == field_item.stable_key:
        reasons.append("runtime fieldid base matched schema stable key")
    if field_item.template_name and normalize_field_key(candidate.fieldid) == normalize_field_key(field_item.template_name):
        reasons.append("runtime fieldid base matched template name")
    reasons.append(f"detected behavior: {_infer_field_behavior(candidate)}")
    return reasons


def _explain_action_resolution(action_item: ActionSchema, candidate: DomActionCandidate) -> list[str]:
    reasons = [f"action '{action_item.label}' matched runtime fieldid '{candidate.fieldid}'"]
    if normalize_lookup_text(candidate.text) == normalize_lookup_text(action_item.label):
        reasons.append("runtime action text matched schema label")
    if action_item.div_code and normalize_field_key(candidate.fieldid) == normalize_field_key(action_item.div_code):
        reasons.append("runtime fieldid base matched schema divCode")
    if action_item.name and normalize_field_key(candidate.fieldid) == normalize_field_key(action_item.name):
        reasons.append("runtime fieldid base matched schema name")
    reasons.append(f"detected behavior: {_infer_action_behavior(action_item, candidate)}")
    return reasons


def _explain_tab_resolution(tab_item: TabSchema, candidate: DomTabCandidate) -> list[str]:
    reasons = [f"tab '{tab_item.label}' matched runtime fieldid '{candidate.fieldid}'"]
    if normalize_lookup_text(candidate.text) == normalize_lookup_text(tab_item.label):
        reasons.append("runtime tab text matched schema label")
    if candidate.active:
        reasons.append("runtime tab is currently active")
    return reasons


def _explain_step_resolution(step_item: StepSchema, candidate: DomStepCandidate) -> list[str]:
    reasons = [f"step '{step_item.label}' matched runtime fieldid '{candidate.fieldid}'"]
    if normalize_lookup_text(candidate.text) == normalize_lookup_text(step_item.label):
        reasons.append("runtime step text matched schema label")
    if candidate.active:
        reasons.append("runtime step is currently active")
    return reasons


def _store_resolved_action(
    action_map: dict[str, ResolvedAction],
    action_item: ActionSchema,
    candidate: DomActionCandidate,
) -> None:
    unique_key = (
        f"{normalize_lookup_text(action_item.label)}::"
        f"{normalize_field_key(action_item.div_code or action_item.name or action_item.stable_key)}"
    )
    next_action = _build_resolved_action(action_item, candidate)
    existing = action_map.get(unique_key)
    if existing is None or _prefer_action(next_action, existing):
        action_map[unique_key] = next_action


def _prefer_action(next_action: ResolvedAction, existing: ResolvedAction) -> bool:
    if bool(next_action.variant_code) != bool(existing.variant_code):
        return bool(next_action.variant_code)
    if existing.source_type != "btnSource" and next_action.source_type == "btnSource":
        return True
    return False


def _action_alias_matches(action_item: ResolvedAction, alias: str) -> bool:
    lookup_key = normalize_lookup_text(alias) or normalize_action_key(alias)
    return any(
        (normalize_lookup_text(candidate) or normalize_action_key(candidate)) == lookup_key
        for candidate in action_item.aliases
    )


def _action_variant_matches_step(
    variant: ResolvedActionVariant,
    step_item: ResolvedStep,
) -> bool:
    if not variant.step_values:
        return True
    step_aliases = {
        normalize_lookup_text(step_item.label),
        normalize_lookup_text(step_item.stable_key),
        normalize_lookup_text(step_item.step_value),
        normalize_lookup_text(step_item.step_code),
        normalize_field_key(step_item.stable_key),
        normalize_field_key(step_item.step_value),
        normalize_field_key(step_item.step_code),
    }
    return any(
        normalize_lookup_text(value) in step_aliases or normalize_field_key(value) in step_aliases
        for value in variant.step_values
    )


def _row_condition_matches(current_value: str, condition: RowCondition) -> bool:
    current = normalize_lookup_text(current_value)
    expected_values = [normalize_lookup_text(value) for value in _split_condition_values(condition.value)]
    operator = str(condition.operator or "").strip().lower()

    if operator in {"!=", "<>", "ne"}:
        return current not in expected_values
    if operator in {"in", "contains", "包含"}:
        return current in expected_values
    return current in expected_values


def _is_step_node(node: dict[str, Any]) -> bool:
    if str(node.get("name") or "") == "YDFStepsNext":
        return False
    return bool(
        str(node.get("label") or node.get("title") or "").strip()
        and (_extract_step_value(node) or _extract_step_code(node))
    )


def _extract_step_value(node: dict[str, Any]) -> str:
    return str(
        node.get("stepValue")
        or node.get("stepvalue")
        or (node.get("props") or {}).get("stepValue")
        or (node.get("props") or {}).get("stepvalue")
        or ""
    ).strip()


def _extract_step_code(node: dict[str, Any]) -> str:
    return str(
        node.get("stepcode")
        or node.get("stepCode")
        or node.get("stepto")
        or node.get("stepTo")
        or (node.get("props") or {}).get("stepcode")
        or (node.get("props") or {}).get("stepCode")
        or ""
    ).strip()


def _normalize_condition_tokens(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item for item in _split_condition_values(value) if item]
    if isinstance(value, list):
        results: list[str] = []
        for item in value:
            results.extend(_normalize_condition_tokens(item))
        return results
    return []


def _split_condition_values(value: Any) -> list[str]:
    text = str(value or "").strip().strip("[]()")
    if not text:
        return []
    parts = re.split(r"[,|]", text)
    return [part.strip().strip("\"'") for part in parts if part.strip().strip("\"'")]


def _stringify_condition(condition: Any) -> str:
    if condition is None:
        return ""
    if isinstance(condition, str):
        return condition.strip()
    if isinstance(condition, dict):
        if isinstance(condition.get("text"), str):
            return str(condition.get("text")).strip()
        if isinstance(condition.get("items"), list):
            parts: list[str] = []
            for item in condition.get("items") or []:
                left = _formula_operand_to_text(item.get("l"))
                op = _formula_operand_to_text(item.get("op"))
                right = _formula_operand_to_text(item.get("r"))
                if left or op or right:
                    parts.append(f"{left} {op} {right}".strip())
            return " and ".join(part for part in parts if part)
    if isinstance(condition, list):
        return " and ".join(_stringify_condition(item) for item in condition if _stringify_condition(item))
    return str(condition)


def _extract_step_values_from_condition(condition: Any) -> list[str]:
    results: list[str] = []
    if isinstance(condition, dict):
        items = condition.get("items")
        if isinstance(items, list):
            for item in items:
                left = _formula_operand_to_text(item.get("l")).lower()
                right = _formula_operand_to_text(item.get("r"))
                if "step" in left:
                    results.extend(_split_condition_values(right))
        else:
            for value in condition.values():
                results.extend(_extract_step_values_from_condition(value))
    elif isinstance(condition, list):
        for item in condition:
            results.extend(_extract_step_values_from_condition(item))
    elif isinstance(condition, str):
        for match in re.finditer(
            r"(stepvalue|stepcode|stepto)\s*(?:==|=|===|in|包含)\s*['\"]?([A-Za-z0-9_,|-]+)",
            condition,
            re.IGNORECASE,
        ):
            results.extend(_split_condition_values(match.group(2)))
    return _dedupe_texts(results)


def _extract_row_conditions(condition: Any) -> list[RowCondition]:
    results: list[RowCondition] = []
    if isinstance(condition, dict):
        items = condition.get("items")
        if isinstance(items, list):
            for item in items:
                field_key = _formula_operand_to_text(item.get("l"))
                if not field_key or "step" in field_key.lower():
                    continue
                operator = _formula_operand_to_text(item.get("op")) or "=="
                value = _formula_operand_to_text(item.get("r"))
                if not value:
                    continue
                results.append(RowCondition(field_key=field_key, operator=operator, value=value))
        else:
            for value in condition.values():
                results.extend(_extract_row_conditions(value))
    elif isinstance(condition, list):
        for item in condition:
            results.extend(_extract_row_conditions(item))
    elif isinstance(condition, str):
        for match in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_.]+)\s*(==|=|===|!=|<>|in|包含)\s*['\"]?([A-Za-z0-9_,|-]+)",
            condition,
        ):
            field_key, operator, value = match.groups()
            if "step" in field_key.lower():
                continue
            results.append(RowCondition(field_key=field_key, operator=operator, value=value))
    return results


def _formula_operand_to_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("code", "label", "value", "text", "key"):
            raw = value.get(key)
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
    return ""


def _collect_nodes_with_ancestors(
    obj: Any,
    predicate,
    *,
    ancestors: tuple[dict[str, Any], ...] = (),
) -> list[tuple[dict[str, Any], tuple[dict[str, Any], ...]]]:
    results: list[tuple[dict[str, Any], tuple[dict[str, Any], ...]]] = []

    if isinstance(obj, list):
        for item in obj:
            results.extend(_collect_nodes_with_ancestors(item, predicate, ancestors=ancestors))
        return results

    if not isinstance(obj, dict):
        return results

    if predicate(obj):
        results.append((obj, ancestors))

    next_ancestors = ancestors + (obj,)
    for value in obj.values():
        if isinstance(value, (dict, list)):
            results.extend(_collect_nodes_with_ancestors(value, predicate, ancestors=next_ancestors))
    return results


def _walk_nodes(obj: Any, predicate, results: list[dict]) -> None:
    if isinstance(obj, list):
        for item in obj:
            _walk_nodes(item, predicate, results)
        return
    if not isinstance(obj, dict):
        return

    if predicate(obj):
        results.append(obj)

    for key, value in obj.items():
        if _normalize_path_part(key) in ACTION_CONTAINER_KEYS:
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        results.append(item)
        if isinstance(value, (dict, list)):
            _walk_nodes(value, predicate, results)
