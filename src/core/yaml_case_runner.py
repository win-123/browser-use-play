"""YAML 测试用例执行器。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .browser_agent import BrowserAgentWrapper
from .config_utils import load_yaml_config


NEGATIVE_MESSAGE_KEYWORDS = ("失败", "错误", "异常", "不可用", "无权限")
SUCCESS_MESSAGE_KEYWORDS = ("成功", "已提交", "提交成功", "操作成功", "处理成功")
NO_SELECTION_MESSAGE_KEYWORDS = ("请选择", "至少一条", "未选择", "请至少选择")


@dataclass
class SelectionPlan:
    """表格选行计划。"""

    requested: int
    search_term: Optional[str]
    raw_value: str


def infer_selection_count(raw_value: Optional[str]) -> int:
    """从自然语言描述推断应选择的行数。"""
    value = (raw_value or "").strip()
    if not value:
        return 0

    if any(token in value for token in ("不选", "不勾选", "不选择", "任何数据", "空提交")):
        return 0
    if any(token in value for token in ("多条", "多笔", "多行", "批量", "至少两条", "2条", "两条")):
        return 2
    if any(token in value for token in ("单条", "一条", "1条", "单笔", "单行")):
        return 1
    return 1


def contains_any_message(messages: list[str], keywords: tuple[str, ...]) -> bool:
    """判断消息列表中是否包含任一关键字。"""
    for message in messages:
        for keyword in keywords:
            if keyword in message:
                return True
    return False


def evaluate_case_assertion(
    selected_count: int,
    selected_row_texts: list[str],
    remaining_row_texts: list[str],
    messages: list[str],
) -> Optional[bool]:
    """
    基于通用规则评估当前场景是否通过。

    返回:
    - True: 明确通过
    - False: 明确失败
    - None: 无法仅凭通用规则判定
    """
    if contains_any_message(messages, NEGATIVE_MESSAGE_KEYWORDS):
        if selected_count == 0 and contains_any_message(messages, NO_SELECTION_MESSAGE_KEYWORDS):
            return True
        return False

    if selected_count == 0:
        if contains_any_message(messages, NO_SELECTION_MESSAGE_KEYWORDS):
            return True
        return None

    if contains_any_message(messages, NO_SELECTION_MESSAGE_KEYWORDS):
        return False

    if contains_any_message(messages, SUCCESS_MESSAGE_KEYWORDS):
        return True

    if selected_row_texts:
        disappeared = [
            row_text for row_text in selected_row_texts
            if row_text not in remaining_row_texts
        ]
        if len(disappeared) == len(selected_row_texts):
            return True

    return None


class YamlCaseRunner:
    """直接执行 YAML 用例。"""

    def __init__(self, config_path: str = "config", env_overrides: Optional[dict] = None):
        self.config_path = config_path
        self.env_overrides = env_overrides or {}
        self.agent = BrowserAgentWrapper(config_path, env_overrides=self.env_overrides)

    async def run_case_file(
        self,
        case_file: str,
        *,
        user_id: str = "A",
        headless: Optional[bool] = None,
        keep_open: bool = False,
        screenshot_dir: str = "artifacts/run_results",
    ) -> dict[str, Any]:
        """执行单个 YAML 用例文件。"""
        case_path = Path(case_file).resolve()
        raw_case_data = load_yaml_config(str(case_path))
        case_data = normalize_case_payload(raw_case_data)

        headless_flag = self.agent.env_config.get("headless", False) if headless is None else headless
        await self.agent.init_browser(
            headless=headless_flag,
            cdp_url=self.agent.env_config.get("cdp_url"),
        )

        result: dict[str, Any] = {
            "case_file": str(case_path),
            "case_name": case_data.get("case_name") or case_path.stem,
            "user_id": user_id,
            "success": False,
            "assertion_passed": None,
            "messages": [],
            "selected_row_texts": [],
        }

        try:
            logged_in = await self.agent.switch_user(user_id)
            if not logged_in:
                raise RuntimeError(f"用户 {user_id} 登录失败")

            await self._open_case_menu(case_data)
            await self._apply_preconditions(case_data, result)

            result["pre_submit_row_count"] = await self._count_visible_rows()
            messages_before = await self.agent._collect_messages()

            submit_button_name = (
                (case_data.get("submit_action") or {}).get("button_name")
                or (case_data.get("entry_button") or {}).get("name")
                or "提交"
            )
            clicked = await self.agent._click_button_by_text([submit_button_name])
            if not clicked:
                raise RuntimeError(f"未找到提交按钮: {submit_button_name}")

            await self.agent.playwright_page.wait_for_timeout(1200)
            first_messages = await self.agent._collect_messages()

            await self.agent._confirm_if_needed()
            await self.agent.playwright_page.wait_for_timeout(1800)
            final_messages = await self.agent._collect_messages()

            all_messages = self._merge_messages(messages_before, first_messages, final_messages)
            result["messages"] = all_messages
            result["current_url"] = self.agent.playwright_page.url
            result["post_submit_row_count"] = await self._count_visible_rows()
            result["remaining_row_texts"] = await self._collect_visible_row_texts(limit=20)
            result["assertion_passed"] = evaluate_case_assertion(
                selected_count=result.get("selected_count", 0),
                selected_row_texts=result.get("selected_row_texts", []),
                remaining_row_texts=result.get("remaining_row_texts", []),
                messages=all_messages,
            )
            result["success"] = True
            result["screenshot_path"] = await self._capture_screenshot(
                screenshot_dir,
                result["case_name"],
            )
            return result

        except Exception as exc:
            result["error"] = str(exc)
            result["current_url"] = self.agent.playwright_page.url if self.agent.playwright_page else None
            try:
                result["messages"] = self._merge_messages(result.get("messages", []), await self.agent._collect_messages())
                result["screenshot_path"] = await self._capture_screenshot(
                    screenshot_dir,
                    f"{result['case_name']}-error",
                )
            except Exception:
                pass
            return result

        finally:
            if not keep_open:
                await self.agent.close()

    async def _open_case_menu(self, case_data: dict[str, Any]):
        menu_path = case_data.get("menu_path")
        if not menu_path:
            raise RuntimeError("YAML 缺少 menu_path")

        try:
            await self.agent._open_menu_with_fallback(menu_path)
        except Exception:
            leaf_menu = self.agent._normalize_menu_path(menu_path)[-1]
            service_code = case_data.get("service_code")
            if not service_code:
                raise
            await self.agent._open_menu_by_api(leaf_menu, service_code=service_code)

        await self.agent.playwright_page.wait_for_timeout(2000)

    async def _apply_preconditions(self, case_data: dict[str, Any], result: dict[str, Any]):
        preconditions = case_data.get("preconditions") or []
        for item in preconditions:
            condition_type = item.get("type")
            if condition_type == "step_bar_select":
                target = item.get("value") or item.get("label")
                if not target:
                    continue
                switched = await self._switch_step_bar(target)
                if not switched:
                    raise RuntimeError(f"步骤条切换失败: {target}")
            elif condition_type == "table_row_select":
                plan = SelectionPlan(
                    requested=infer_selection_count(item.get("value")),
                    search_term=item.get("search_term"),
                    raw_value=item.get("value") or "",
                )
                selected_row_texts = await self._select_rows_for_plan(plan)
                result["selected_count"] = len(selected_row_texts)
                result["selected_row_texts"] = selected_row_texts
                if len(selected_row_texts) < plan.requested:
                    raise RuntimeError(
                        f"列表选行不足: 期望 {plan.requested} 条, 实际 {len(selected_row_texts)} 条, 条件={plan.raw_value}"
                    )

    async def _switch_step_bar(self, target: str) -> bool:
        page = self.agent.playwright_page
        selectors = [
            f'.ant-steps-item:has-text("{target}")',
            f'.wui-steps-item:has-text("{target}")',
            f'[class*="step"]:has-text("{target}")',
            f'[class*="tab"]:has-text("{target}")',
            f'[role="tab"]:has-text("{target}")',
        ]

        for selector in selectors:
            locator = await self.agent._first_visible_locator(page.locator(selector))
            if locator is None:
                continue
            try:
                await self.agent._click_locator_with_fallback(locator)
                await page.wait_for_timeout(1500)
                if await self._step_bar_target_is_active(target):
                    return True
                return True
            except Exception:
                continue

        locator = await self.agent._first_visible_locator(page.get_by_text(target, exact=True))
        if locator is None:
            return False

        await self.agent._click_locator_with_fallback(locator)
        await page.wait_for_timeout(1500)
        return True

    async def _step_bar_target_is_active(self, target: str) -> bool:
        page = self.agent.playwright_page
        active_selectors = [
            f'.ant-steps-item-active:has-text("{target}")',
            f'[class*="step"][class*="active"]:has-text("{target}")',
            f'[aria-current="step"]:has-text("{target}")',
            f'[aria-selected="true"]:has-text("{target}")',
        ]
        for selector in active_selectors:
            locator = page.locator(selector).first
            try:
                if await locator.is_visible(timeout=500):
                    return True
            except Exception:
                continue
        return False

    async def _select_rows_for_plan(self, plan: SelectionPlan) -> list[str]:
        if plan.requested <= 0:
            return []

        rows = self.agent.playwright_page.locator(".wui-table-tbody tr, table tbody tr")
        count = await rows.count()
        selected_row_texts: list[str] = []

        for index in range(count):
            row = rows.nth(index)
            try:
                if not await row.is_visible(timeout=300):
                    continue
                text = (await row.text_content() or "").strip()
            except Exception:
                continue

            if not text:
                continue
            if plan.search_term and plan.search_term not in text:
                continue

            picked = await self._select_single_row(row, multi=len(selected_row_texts) > 0)
            if not picked:
                continue

            selected_row_texts.append(text)
            if len(selected_row_texts) >= plan.requested:
                break

        if selected_row_texts:
            await self.agent.playwright_page.wait_for_timeout(800)
        return selected_row_texts

    async def _select_single_row(self, row, *, multi: bool = False) -> bool:
        before_count = await self._get_selected_row_count()
        checkbox_selectors = [
            'input[type="checkbox"]',
            '.ant-checkbox-input',
            '[role="checkbox"]',
            '[class*="checkbox"]',
        ]

        for selector in checkbox_selectors:
            checkbox = row.locator(selector).first
            try:
                if not await checkbox.is_visible(timeout=300):
                    continue
            except Exception:
                continue

            try:
                tag_name = await checkbox.evaluate("(el) => el.tagName.toLowerCase()")
            except Exception:
                tag_name = ""

            try:
                if tag_name == "input":
                    await checkbox.check(force=True)
                else:
                    await self.agent._click_locator_with_fallback(checkbox)
                await self.agent.playwright_page.wait_for_timeout(500)
                if await self._selection_took_effect(row, before_count):
                    return True
            except Exception:
                continue

        cells = row.locator("td")
        try:
            cell_count = await cells.count()
        except Exception:
            cell_count = 0

        if cell_count > 0:
            first_cell = cells.nth(0)
            first_cell_candidates = [
                first_cell,
                first_cell.locator("label").first,
                first_cell.locator("span").first,
                first_cell.locator("div").first,
            ]
            for candidate in first_cell_candidates:
                try:
                    if not await candidate.is_visible(timeout=300):
                        continue
                    await self.agent._click_locator_with_fallback(candidate)
                    await self.agent.playwright_page.wait_for_timeout(500)
                    if await self._selection_took_effect(row, before_count):
                        return True
                except Exception:
                    continue

        if multi:
            for index in range(1, cell_count):
                cell = cells.nth(index)
                try:
                    if not await cell.is_visible(timeout=300):
                        continue
                    await cell.click(modifiers=["Meta"], timeout=3000)
                    await self.agent.playwright_page.wait_for_timeout(500)
                    if await self._selection_took_effect(row, before_count):
                        return True
                except Exception:
                    continue

        activated = await self.agent._activate_table_row(row)
        if not activated:
            return False
        return await self._selection_took_effect(row, before_count)

    async def _count_visible_rows(self) -> int:
        return len(await self._collect_visible_row_texts(limit=200))

    async def _collect_visible_row_texts(self, *, limit: int = 20) -> list[str]:
        rows = self.agent.playwright_page.locator(".wui-table-tbody tr, table tbody tr")
        count = await rows.count()
        texts: list[str] = []
        for index in range(min(count, limit)):
            row = rows.nth(index)
            try:
                if not await row.is_visible(timeout=200):
                    continue
                text = (await row.text_content() or "").strip()
            except Exception:
                continue
            if text:
                texts.append(text)
        return texts

    async def _get_selected_row_count(self) -> Optional[int]:
        page = self.agent.playwright_page
        patterns = [
            re.compile(r"已选\s*(\d+)\s*行"),
            re.compile(r"选中\s*(\d+)\s*行"),
        ]
        candidate_selectors = [
            "body",
            '[class*="footer"]',
            '[class*="summary"]',
            '[class*="pagination"]',
        ]
        for selector in candidate_selectors:
            locator = page.locator(selector).first
            try:
                if not await locator.is_visible(timeout=200):
                    continue
                text = (await locator.text_content() or "").strip()
            except Exception:
                continue
            for pattern in patterns:
                match = pattern.search(text)
                if match:
                    return int(match.group(1))
        return None

    async def _selection_took_effect(self, row, before_count: Optional[int]) -> bool:
        after_count = await self._get_selected_row_count()
        if before_count is not None and after_count is not None and after_count > before_count:
            return True

        try:
            class_name = await row.get_attribute("class") or ""
        except Exception:
            class_name = ""
        if any(token in class_name.lower() for token in ("selected", "checked", "active")):
            return True

        return False

    async def _capture_screenshot(self, screenshot_dir: str, case_name: str) -> str:
        page = self.agent.playwright_page
        output_dir = Path(screenshot_dir).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in case_name)
        output_path = output_dir / f"{safe_name}.png"
        await page.screenshot(path=str(output_path), full_page=True)
        return str(output_path)

    def _merge_messages(self, *message_groups: list[str]) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        for group in message_groups:
            for message in group or []:
                if not message or message in seen:
                    continue
                seen.add(message)
                merged.append(message)
        return merged


async def run_yaml_case(
    case_file: str,
    *,
    config_path: str = "config",
    user_id: str = "A",
    headless: Optional[bool] = None,
    keep_open: bool = False,
    screenshot_dir: str = "artifacts/run_results",
) -> dict[str, Any]:
    """执行单个 YAML 用例的便捷入口。"""
    runner = YamlCaseRunner(config_path=config_path)
    return await runner.run_case_file(
        case_file,
        user_id=user_id,
        headless=headless,
        keep_open=keep_open,
        screenshot_dir=screenshot_dir,
    )


async def run_yaml_cases(
    case_files: list[str],
    *,
    config_path: str = "config",
    user_id: str = "A",
    headless: Optional[bool] = None,
    keep_open: bool = False,
    screenshot_dir: str = "artifacts/run_results",
) -> list[dict[str, Any]]:
    """顺序执行多个 YAML 用例。"""
    results: list[dict[str, Any]] = []
    for index, case_file in enumerate(case_files):
        result = await run_yaml_case(
            case_file,
            config_path=config_path,
            user_id=user_id,
            headless=headless,
            keep_open=keep_open and index == len(case_files) - 1,
            screenshot_dir=screenshot_dir,
        )
        results.append(result)
    return results


def normalize_case_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """兼容 v2 / v3 YAML，统一成当前执行器内部结构。"""
    if "case_info" not in payload:
        return payload

    case_info = payload.get("case_info") or {}
    runtime_meta = payload.get("runtime_meta") or {}
    action_rows = payload.get("actions") or []
    preconditions = payload.get("preconditions") or []
    form_fields = payload.get("form_fields") or []
    assertions = payload.get("assertions") or []

    normalized = {
        "case_name": case_info.get("case_name"),
        "business_name": case_info.get("business_name"),
        "menu_path": case_info.get("menu_path"),
        "designer_url": runtime_meta.get("designer_url"),
        "service_code": runtime_meta.get("service_code"),
        "app_code": runtime_meta.get("app_code"),
        "domain_key": runtime_meta.get("domain_key"),
        "page_code": runtime_meta.get("page_code"),
        "biz_obj_code": runtime_meta.get("biz_obj_code"),
        "page_id": runtime_meta.get("page_id"),
        "operation_mode": case_info.get("operation_type") or "create",
        "entry_button": {
            "name": case_info.get("entry_button_name"),
            "fieldid": runtime_meta.get("entry_button_fieldid"),
        },
        "preconditions": normalize_v3_preconditions(preconditions, action_rows),
        "step_bar": {
            "enabled": any(item.get("condition_type") == "step_bar" for item in preconditions),
            "locator_hint": runtime_meta.get("step_bar_locator_hint"),
            "steps": [],
        },
        "form_fields": normalize_v3_form_fields(form_fields),
        "selection_features": {
            "has_popup_select": any(item.get("condition_type") == "popup_select" for item in preconditions),
            "has_tree_select": any(item.get("condition_type") == "tree_select" for item in preconditions),
            "has_table_row_select": any(item.get("condition_type") == "table_select" for item in preconditions),
        },
        "save_action": {
            "button_name": find_action_target(action_rows, "save") or "保存",
            "button_div_code": None,
        },
        "submit_action": {
            "enabled": any(item.get("action_type") == "submit" for item in action_rows),
            "button_name": find_action_target(action_rows, "submit") or case_info.get("entry_button_name") or "提交",
            "button_div_code": None,
        },
        "success_criteria": normalize_v3_assertions_to_criteria(assertions),
        "approval_flow": payload.get("approval_flow") or [],
        "steps": normalize_v3_actions_to_steps(action_rows),
        "automation_notes": {
            "workflow": "",
            "suitable_for_template_driven": False,
            "needs_special_handler": False,
            "special_risks": [],
            "locator_hints": [],
            "comments": case_info.get("remarks") or "",
        },
    }
    return normalized


def normalize_v3_preconditions(
    rows: list[dict[str, Any]],
    action_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    select_row_action = find_action(action_rows, "select_row")
    select_row_meta = parse_select_row_action_value(select_row_action.get("value")) if select_row_action else {}
    for row in rows:
        condition_type = row.get("condition_type")
        mapped_type = {
            "step_bar": "step_bar_select",
            "table_select": "table_row_select",
            "popup_select": "popup_select",
            "tree_select": "page_tree_select",
        }.get(condition_type, condition_type)
        value = row.get("value")
        if mapped_type == "table_row_select" and row.get("target") and value:
            count = derive_table_select_count(row, select_row_meta)
            status_value = select_row_meta.get("match") or value
            if count <= 0:
                value = "不勾选任何数据"
            elif count == 1:
                value = f"一条{row.get('target')}为{status_value}的数据"
            else:
                value = f"多条{row.get('target')}为{status_value}的数据"
        result.append(
            {
                "type": mapped_type,
                "label": row.get("target"),
                "value": row.get("target") if mapped_type == "step_bar_select" else value,
                "parent_code": None,
                "search_term": (select_row_meta.get("match") or row.get("value")) if mapped_type == "table_row_select" else None,
                "notes": row.get("notes"),
            }
        )
    return result


def normalize_v3_form_fields(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        result.append(
            {
                "name": row.get("field_name"),
                "record_no": row.get("record_no"),
                "step": row.get("step_name"),
                "control_type": row.get("control_type"),
                "value": row.get("value"),
                "required": row.get("required", False),
                "data_field": None,
                "section": "",
                "options": [],
                "notes": row.get("notes") or "",
            }
        )
    return result


def normalize_v3_assertions_to_criteria(rows: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    for row in rows:
        assert_type = row.get("assert_type")
        expected = row.get("expected")
        if assert_type and expected:
            result.append(f"{assert_type}: {expected}")
    return result


def normalize_v3_actions_to_steps(rows: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    for row in sorted(rows, key=lambda item: int(item.get("seq") or 0)):
        action_type = row.get("action_type") or "action"
        target = row.get("target") or ""
        notes = row.get("notes") or ""
        content = f"{action_type} {target}".strip()
        if notes:
            content = f"{content} - {notes}"
        result.append(content)
    return result


def find_action_target(rows: list[dict[str, Any]], action_type: str) -> Optional[str]:
    action = find_action(rows, action_type)
    return action.get("target") if action else None


def find_action(rows: list[dict[str, Any]], action_type: str) -> Optional[dict[str, Any]]:
    for row in rows:
        if row.get("action_type") == action_type:
            return row
    return None


def parse_select_row_action_value(raw_value: Any) -> dict[str, Any]:
    text = str(raw_value or "").strip()
    if not text:
        return {}
    result: dict[str, Any] = {}
    for part in re.split(r"[;；]+", text):
        item = part.strip()
        if not item:
            continue
        if "=" in item:
            key, value = item.split("=", 1)
            key = key.strip()
            value = value.strip()
            if key == "count" and value.isdigit():
                result[key] = int(value)
            else:
                result[key] = value
        elif "match" not in result:
            result["match"] = item
    return result


def derive_table_select_count(row: dict[str, Any], action_meta: dict[str, Any]) -> int:
    if isinstance(action_meta.get("count"), int):
        return action_meta["count"]
    operator = str(row.get("operator") or "").strip().lower()
    if operator in {"multi", "multiple"}:
        return 2
    if operator in {"none", "empty"}:
        return 0
    return 1
