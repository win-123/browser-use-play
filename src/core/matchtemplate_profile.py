"""matchingTemplate 页面画像解析。"""

from __future__ import annotations

import re
from typing import Any, Optional


MAX_WALK_DEPTH = 20


def normalize_field_key(value: Optional[str]) -> str:
    """把模板字段别名收敛成可比对的基础键。"""
    if not value:
        return ''

    normalized = str(value).strip()
    for suffix in ('_search_input', '_input', '_btn', '_search'):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
    normalized = re.sub(r'^[a-z]+_form_\d+_', '', normalized)
    return normalized


def normalize_action_key(value: Optional[str]) -> str:
    """把按钮文案/名称收敛成可比较的动作键。"""
    if not value:
        return ''
    return re.sub(r'\s+', '', str(value).strip())


def extract_uidata_root(template_payload: Any) -> Optional[dict]:
    """从 matchingTemplate 原始返回中提取首个 uidata 节点。"""
    if not template_payload:
        return None

    if isinstance(template_payload, dict):
        uidata = ((template_payload.get('data') or {}).get('uidata')) or template_payload.get('uidata')
        if isinstance(uidata, list) and uidata:
            first = uidata[0]
            return first if isinstance(first, dict) else None

        if template_payload.get('nodeType'):
            return template_payload

    return None


def _walk_nodes(obj: Any, node_type: str, results: list[dict], depth: int = 0) -> None:
    if not obj or depth > MAX_WALK_DEPTH:
        return

    items = obj if isinstance(obj, list) else [obj]
    for item in items:
        if isinstance(item, dict) and item.get('nodeType') == node_type:
            results.append(item)

        if isinstance(item, dict):
            for value in item.values():
                if isinstance(value, (dict, list)):
                    _walk_nodes(value, node_type, results, depth + 1)
        elif isinstance(item, list):
            _walk_nodes(item, node_type, results, depth + 1)


def _normalize_string_list(value: Any) -> list[str]:
    if value is None:
        return []

    if isinstance(value, str):
        return [value] if value.strip() else []

    if isinstance(value, list):
        results: list[str] = []
        for item in value:
            results.extend(_normalize_string_list(item))
        return [item for item in results if item]

    if isinstance(value, dict):
        for key in ('dataField', 'field', 'name', 'code', 'value', 'id'):
            raw = value.get(key)
            if isinstance(raw, str) and raw.strip():
                return [raw.strip()]
        return []

    return []


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {'1', 'true', 'yes', 'y'}
    return False


def _dedupe_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    results: list[str] = []
    for value in values:
        text = str(value or '').strip()
        if not text or text in seen:
            continue
        seen.add(text)
        results.append(text)
    return results


def _extract_form_items(root: dict) -> list[dict]:
    raw_items: list[dict] = []
    _walk_nodes(root, 'formItem', raw_items)

    items: list[dict] = []
    for item in raw_items:
        replace_items = _normalize_replace_items(item.get('replaceItems'), owner_field=item.get('dataField'))
        normalized = {
            'dataField': item.get('dataField', '') or '',
            'label': item.get('label', '') or '',
            'name': item.get('name', '') or '',
            'nullable': item.get('nullable'),
            'required': item.get('nullable') in {0, '0', False},
            'divCode': item.get('divCode', '') or '',
            'parentKey': item.get('parentKey', '') or '',
            'locked': _to_bool(item.get('locked')),
            'busDisplayFields': _normalize_string_list(item.get('busDisplayFields')),
            'replaceItems': replace_items,
        }
        items.append(normalized)
    return items


def _extract_buttons(root: dict) -> list[dict]:
    raw_items: list[dict] = []
    _walk_nodes(root, 'leafItem', raw_items)

    buttons: list[dict] = []
    for item in raw_items:
        buttons.append(
            {
                'label': item.get('label', '') or '',
                'name': item.get('name', '') or '',
                'divCode': item.get('divCode', '') or '',
                'parentKey': item.get('parentKey', '') or '',
            }
        )
    return buttons


def _normalize_replace_items(replace_items: Any, owner_field: Optional[str] = None) -> list[dict]:
    if not isinstance(replace_items, list):
        return []

    normalized_items: list[dict] = []
    owner = normalize_field_key(owner_field)

    for item in replace_items:
        if not isinstance(item, dict):
            continue

        sources = _normalize_string_list(item.get('from'))
        targets = _normalize_string_list(item.get('to'))

        if owner and not targets:
            targets = [owner]
        if owner and not sources:
            sources = [owner]

        normalized_items.append(
            {
                'from': [normalize_field_key(field) for field in sources if normalize_field_key(field)],
                'to': [normalize_field_key(field) for field in targets if normalize_field_key(field)],
                'locked': _to_bool(item.get('locked')),
                'busDisplayFields': _normalize_string_list(item.get('busDisplayFields')),
            }
        )

    return normalized_items


def _build_dependency_edges(form_items: list[dict]) -> list[dict]:
    edges: list[dict] = []

    for item in form_items:
        owner_field = normalize_field_key(item.get('dataField'))
        for replace in item.get('replaceItems', []):
            sources = replace.get('from') or ([owner_field] if owner_field else [])
            targets = replace.get('to') or ([owner_field] if owner_field else [])
            if not sources or not targets:
                continue

            for source in sources:
                for target in targets:
                    edges.append(
                        {
                            'from': source,
                            'to': target,
                            'locked': replace.get('locked', False),
                            'ownerField': owner_field,
                            'busDisplayFields': replace.get('busDisplayFields', []),
                        }
                    )

    deduped: list[dict] = []
    seen: set[tuple[str, str, bool]] = set()
    for edge in edges:
        key = (edge['from'], edge['to'], bool(edge.get('locked')))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(edge)
    return deduped


def _build_runtime_field_aliases(item: dict) -> list[str]:
    raw_candidates = [
        item.get('name', ''),
        item.get('dataField', ''),
        normalize_field_key(item.get('name')),
        normalize_field_key(item.get('dataField')),
    ]
    return _dedupe_preserve_order(raw_candidates)


def _build_value_selectors(aliases: list[str]) -> list[str]:
    selectors: list[str] = []
    for alias in aliases:
        selectors.extend(
            [
                f'input[fieldid="{alias}"]',
                f'textarea[fieldid="{alias}"]',
                f'input[fieldid="{alias}_search_input"]',
                f'input[fieldid="{alias}_input"]',
                f'textarea[fieldid="{alias}_input"]',
                f'[fieldid="{alias}"] input',
                f'[fieldid="{alias}"] textarea',
            ]
        )
    return _dedupe_preserve_order(selectors)


def _build_trigger_selectors(aliases: list[str]) -> list[str]:
    selectors: list[str] = []
    for alias in aliases:
        selectors.extend(
            [
                f'[fieldid="{alias}_btn"]',
                f'i[fieldid="{alias}_btn_icon"]',
                f'[fieldid="{alias}_btn_icon"]',
            ]
        )
    return _dedupe_preserve_order(selectors)


def _build_modal_selectors(aliases: list[str]) -> list[str]:
    selectors: list[str] = []
    for alias in aliases:
        selectors.extend(
            [
                f'[fieldid="{alias}_modal"]',
                f'[fieldid="{alias}"]',
            ]
        )
    return _dedupe_preserve_order(selectors)


def _build_field_operation_profile(item: dict, field_map: dict[str, dict]) -> dict:
    """为字段补充固定操作协议，避免运行时临场猜类型。"""
    semantic_key = normalize_field_key(item.get('dataField'))
    incoming = (field_map.get(semantic_key) or {}).get('incomingDependencies', [])
    outgoing = (field_map.get(semantic_key) or {}).get('outgoingDependencies', [])
    locked = bool(item.get('locked')) or bool((field_map.get(semantic_key) or {}).get('locked'))

    label = str(item.get('label', '') or '')
    template_name = str(item.get('name', '') or '')
    aliases = _build_runtime_field_aliases(item)

    profile = {
        'mode': 'text_input',
        'openMode': 'direct_input',
        'selectStrategy': 'none',
        'confirmStrategy': 'none',
        'dataLoadStrategy': 'none',
        'readOnlyDerived': locked and bool(incoming),
        'preferTrigger': False,
        'verifyTargets': [semantic_key],
    }

    if template_name.endswith('_input') or any(alias.endswith('_input') for alias in aliases):
        profile.update(
            {
                'mode': 'popup_reference',
                'openMode': 'trigger_first',
                'selectStrategy': 'popup_first_valid',
                'confirmStrategy': 'outer_confirm_then_verify',
                'dataLoadStrategy': 'popup_query_first',
                'preferTrigger': True,
            }
        )

    if '摘要' in label or semantic_key == 'useDesSelect':
        profile.update(
            {
                'mode': 'searchable_select_or_input',
                'openMode': 'prefer_direct_input',
                'selectStrategy': 'direct_input_or_dropdown',
                'confirmStrategy': 'none',
                'dataLoadStrategy': 'none',
                'preferTrigger': False,
            }
        )

    if semantic_key == 'payeeAcctName':
        profile.update(
            {
                'mode': 'popup_reference',
                'openMode': 'trigger_first',
                'selectStrategy': 'iframe_or_table_first_valid',
                'confirmStrategy': 'outer_confirm_then_verify',
                'dataLoadStrategy': 'popup_query_first',
                'preferTrigger': True,
                'verifyTargets': ['payeeAcctName', 'payeeAcctNo', 'payeeAcctBankName'],
            }
        )

    if semantic_key == 'payeeAcctBankName':
        if locked and incoming:
            profile.update(
                {
                    'mode': 'derived_or_popup_reference',
                    'openMode': 'skip_if_derived',
                    'selectStrategy': 'popup_first_valid',
                    'confirmStrategy': 'outer_confirm_then_verify',
                    'dataLoadStrategy': 'popup_query_first',
                    'readOnlyDerived': True,
                    'preferTrigger': True,
                    'verifyTargets': ['payeeAcctBankName'],
                }
            )
        else:
            profile.update(
                {
                    'mode': 'popup_reference',
                    'openMode': 'trigger_first',
                    'selectStrategy': 'popup_first_valid',
                    'confirmStrategy': 'outer_confirm_then_verify',
                    'dataLoadStrategy': 'popup_query_first',
                    'preferTrigger': True,
                }
            )

    if semantic_key in {'fundTraobjTypeCode', 'internalDepCode'}:
        profile.update(
            {
                'mode': 'popup_reference',
                'openMode': 'trigger_first',
                'selectStrategy': 'popup_first_valid',
                'confirmStrategy': 'outer_confirm_then_verify',
                'dataLoadStrategy': 'popup_query_first',
                'preferTrigger': True,
            }
        )

    if outgoing:
        profile['cascadeTargets'] = _dedupe_preserve_order([edge.get('to', '') for edge in outgoing if edge.get('to')])

    return profile


def build_matchtemplate_profile(template_payload: Any) -> dict:
    """把 matchingTemplate 原始返回转换成轻量页面画像。"""
    root = extract_uidata_root(template_payload)
    if not root:
        return {
            'formItems': [],
            'buttons': [],
            'dependencies': [],
            'fieldMap': {},
            'lockedFields': [],
            'autoFillTargets': [],
        }

    form_items = _extract_form_items(root)
    buttons = _extract_buttons(root)
    dependencies = _build_dependency_edges(form_items)

    field_map: dict[str, dict] = {}
    action_map: dict[str, dict] = {}
    for item in form_items:
        data_field = normalize_field_key(item.get('dataField'))
        if not data_field:
            continue

        field_map[data_field] = {
            'dataField': data_field,
            'label': item.get('label', ''),
            'name': item.get('name', ''),
            'nullable': item.get('nullable'),
            'required': item.get('required', False),
            'divCode': item.get('divCode', ''),
            'parentKey': item.get('parentKey', ''),
            'locked': item.get('locked', False),
            'busDisplayFields': item.get('busDisplayFields', []),
            'incomingDependencies': [],
            'outgoingDependencies': [],
        }

    for button in buttons:
        action_entry = {
            'label': button.get('label', '') or '',
            'name': button.get('name', '') or '',
            'divCode': button.get('divCode', '') or '',
            'parentKey': button.get('parentKey', '') or '',
            'buttonTexts': _dedupe_preserve_order([button.get('label', ''), button.get('name', '')]),
            'fieldidSelectors': _dedupe_preserve_order(
                [
                    f'[fieldid="{fieldid}"]'
                    for fieldid in [button.get('name', ''), button.get('divCode', '')]
                    if fieldid
                ]
            ),
        }
        for candidate in [button.get('label'), button.get('name'), button.get('divCode')]:
            normalized = normalize_action_key(candidate)
            if normalized and normalized not in action_map:
                action_map[normalized] = action_entry

    for edge in dependencies:
        source = edge['from']
        target = edge['to']

        if source in field_map:
            field_map[source]['outgoingDependencies'].append(edge)
        if target in field_map:
            field_map[target]['incomingDependencies'].append(edge)
            if edge.get('locked'):
                field_map[target]['locked'] = True

    locked_fields = sorted(
        field_name
        for field_name, item in field_map.items()
        if item.get('locked')
    )
    auto_fill_targets = sorted(
        {
            edge['to']
            for edge in dependencies
            if edge.get('from') and edge.get('to') and edge['from'] != edge['to']
        }
    )

    return {
        'formItems': form_items,
        'buttons': buttons,
        'dependencies': dependencies,
        'fieldMap': field_map,
        'actionMap': action_map,
        'lockedFields': locked_fields,
        'autoFillTargets': auto_fill_targets,
    }


def build_matchtemplate_locator_catalog(template_payload: Any) -> dict:
    """把 matchingTemplate 转成便于页面定位的一对一关系目录。"""
    profile = build_matchtemplate_profile(template_payload)

    field_catalog: dict[str, dict] = {}
    for item in profile.get('formItems', []):
        semantic_key = normalize_field_key(item.get('dataField'))
        if not semantic_key:
            continue

        aliases = _build_runtime_field_aliases(item)
        field_catalog[semantic_key] = {
            'relationType': 'field',
            'semanticKey': semantic_key,
            'label': item.get('label', ''),
            'templateName': item.get('name', ''),
            'rawDataField': item.get('dataField', ''),
            'runtimeAliases': aliases,
            'required': item.get('required', False),
            'locked': item.get('locked', False),
            'parentKey': item.get('parentKey', ''),
            'divCode': item.get('divCode', ''),
            'busDisplayFields': item.get('busDisplayFields', []),
            'locatorPlan': {
                'valueSelectors': _build_value_selectors(aliases),
                'triggerSelectors': _build_trigger_selectors(aliases),
                'modalSelectors': _build_modal_selectors(aliases),
                'treeNodePrefix': [f'{alias}_tree_content_' for alias in aliases],
                'treeSwitcherPrefix': [f'{alias}_tree_switcher_' for alias in aliases],
            },
            'operationProfile': _build_field_operation_profile(item, profile.get('fieldMap', {})),
            'incomingDependencies': profile.get('fieldMap', {}).get(semantic_key, {}).get('incomingDependencies', []),
            'outgoingDependencies': profile.get('fieldMap', {}).get(semantic_key, {}).get('outgoingDependencies', []),
        }

    action_catalog: dict[str, dict] = {}
    for button in profile.get('buttons', []):
        action_key = button.get('label') or button.get('name') or button.get('divCode')
        if not action_key:
            continue

        fieldid_candidates = _dedupe_preserve_order(
            [
                button.get('name', ''),
                button.get('divCode', ''),
            ]
        )
        action_catalog[action_key] = {
            'relationType': 'action',
            'semanticKey': action_key,
            'label': button.get('label', ''),
            'templateName': button.get('name', ''),
            'divCode': button.get('divCode', ''),
            'parentKey': button.get('parentKey', ''),
            'locatorPlan': {
                'buttonTexts': _dedupe_preserve_order([button.get('label', ''), button.get('name', '')]),
                'fieldidSelectors': _dedupe_preserve_order(
                    [f'[fieldid="{fieldid}"]' for fieldid in fieldid_candidates if fieldid]
                ),
            },
        }

    relation_catalog: list[dict] = []
    for edge in profile.get('dependencies', []):
        relation_catalog.append(
            {
                'relationType': 'dependency',
                'from': edge.get('from', ''),
                'to': edge.get('to', ''),
                'locked': edge.get('locked', False),
                'ownerField': edge.get('ownerField', ''),
                'busDisplayFields': edge.get('busDisplayFields', []),
            }
        )

    return {
        'fields': field_catalog,
        'actions': action_catalog,
        'relations': relation_catalog,
    }


def get_field_profile(page_profile: Optional[dict], *aliases: str) -> Optional[dict]:
    """按 dataField / fieldid 别名获取字段画像。"""
    if not page_profile:
        return None

    field_map = page_profile.get('fieldMap') or {}
    for alias in aliases:
        normalized = normalize_field_key(alias)
        if normalized and normalized in field_map:
            return field_map[normalized]
    return None


def get_action_profile(page_profile: Optional[dict], *aliases: str) -> Optional[dict]:
    """按按钮文案/模板名/divCode 获取动作画像。"""
    if not page_profile:
        return None

    action_map = page_profile.get('actionMap') or {}
    for alias in aliases:
        normalized = normalize_action_key(alias)
        if normalized and normalized in action_map:
            return action_map[normalized]
    return None
