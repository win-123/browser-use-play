"""通用表单自动填充模块

自动填充下拉框字段，文本字段由用户指定。
"""

import asyncio
import random
from datetime import datetime
from typing import Dict, Optional

from .smart_page import MappingError


class FormAutoFiller:
    """表单自动填充器"""

    # 不设置硬编码的文本默认值，由用户通过 key_fields 参数指定

    # 下拉框选择策略
    # 'first' - 选择第一个可用选项（用于人员等会变化的字段）
    # 'prefix:X' - 按编码前缀匹配（如 'prefix:002' 匹配 '002 综合处'）
    # 'value:X' - 按固定值匹配（用于是/否等固定选项）
    # 'keyword:X' - 搜索关键字后选择第一个匹配项
    DROPDOWN_ORDER = [
        ('internalDepCode', 'prefix:002'),     # 项目申报部门 - 按编码前缀
        ('proCatalogCode', 'prefix:901'),      # 执行项目分类 - 按编码前缀
        ('bgtTemplateCode', 'prefix:0320'),    # 预算模板 - 按编码前缀
        ('proPeriod', 'value:经常性'),          # 存续状态 - 固定值
        ('proManager', 'first'),               # 项目负责人 - 选择第一个可用人员（人员会变动）
        ('isPersonalPro', 'value:否'),         # 是否个人项目
        ('isScientific', 'value:否'),          # 是否科研项目
        ('isInnerPro', 'value:否'),            # 是否内转项目
        ('captialConsProTypeCode', 'first'),   # 基建项目类型 - 选择第一个
        ('enableAr', 'value:是'),              # 是否允许报销
    ]

    def __init__(
        self,
        page,
        modal,
        dropdown_order: Optional[list[tuple[str, str]]] = None,
        smart_page=None,
    ):
        self.page = page
        self.modal = modal
        self.dropdown_order = dropdown_order or self.DROPDOWN_ORDER
        self.smart_page = smart_page

    def _current_smart_page(self):
        return self.smart_page if getattr(self.smart_page, 'mapping', None) is not None else None

    def _emit_execution_trace(self, decision) -> None:
        if decision is None:
            return
        try:
            print(
                f"[TRACE] {decision.intent} {decision.label} "
                f"candidate={decision.candidate_behavior} resolved={decision.resolved_behavior} "
                f"contract={decision.contract} success={decision.success}"
            )
            for step in decision.trace:
                print(f"        - {step.phase}: {step.message} | {step.data}")
        except Exception:
            return

    async def _semantic_activate_section(self, section_name: str) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None or not section_name:
            return None

        try:
            smart_page.explain_step(section_name)
            decision = await smart_page.switch_step(section_name)
            self._emit_execution_trace(decision)
            return True
        except MappingError:
            pass

        try:
            smart_page.explain_tab(section_name)
            decision = await smart_page.switch_tab(section_name)
            self._emit_execution_trace(decision)
            return True
        except MappingError:
            return None

    async def _semantic_fill_field(self, fieldid: str, value: object) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None:
            return None

        try:
            smart_page.explain_field(fieldid)
        except MappingError:
            return None

        decision = await smart_page.fill(fieldid, value)
        self._emit_execution_trace(decision)
        return True

    async def _semantic_click_action(
        self,
        button_name: str,
        *,
        button_div_code: Optional[str] = None,
    ) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None:
            return None

        candidates = [button_div_code, button_name]
        seen: set[str] = set()
        for candidate in candidates:
            name = str(candidate or '').strip()
            if not name or name in seen:
                continue
            seen.add(name)
            try:
                smart_page.explain_action(name)
            except MappingError:
                continue
            decision = await smart_page.click_by_label(name)
            self._emit_execution_trace(decision)
            return True

        try:
            decision = await smart_page.click_footer_action(button_name)
            self._emit_execution_trace(decision)
            return True
        except Exception:
            return None

    async def force_click(self, locator):
        """强制点击（绕过遮挡）"""
        try:
            await locator.click(force=True, timeout=3000)
        except Exception:
            try:
                await locator.evaluate('el => el.click()')
            except Exception:
                pass

    async def force_fill(self, locator, value: str):
        """强制填充"""
        try:
            await self.force_click(locator)
            await locator.fill('')
            await locator.fill(str(value))
        except Exception:
            try:
                await locator.evaluate(f'el => {{ el.value = "{value}"; el.dispatchEvent(new Event("input", {{bubbles: true}})); }}')
            except Exception:
                pass

    async def activate_section(self, section_name: str) -> bool:
        """切换到指定页签/分区。"""
        if not section_name:
            return True

        semantic_result = await self._semantic_activate_section(section_name)
        if semantic_result is not None:
            return semantic_result

        candidates = [
            self.page.get_by_text(section_name, exact=True),
            self.modal.get_by_text(section_name, exact=True),
            self.page.locator(f'[title="{section_name}"]'),
        ]

        for locator in candidates:
            try:
                count = await locator.count()
            except Exception:
                count = 0

            for i in range(count):
                target = locator.nth(i)
                try:
                    if await target.is_visible(timeout=500):
                        await self.force_click(target)
                        await self.page.wait_for_timeout(1000)
                        return True
                except Exception:
                    continue

        print(f'  section {section_name}: 未找到可切换标签')
        return False

    async def fill_field(self, fieldid: str, value: object) -> bool:
        """按 fieldid 填充任意输入字段。"""
        if value is None or value == '':
            return False

        await self.wait_for_loading_done()
        await self.dismiss_messages()

        semantic_result = await self._semantic_fill_field(fieldid, value)
        if semantic_result is not None:
            return semantic_result

        self.modal = self.page.locator('.yy-modal-holder[id^="modalNew"]:visible, .yy-modal-holder:visible').first

        locators = [
            self.modal.locator(f'input[fieldid="{fieldid}"]').first,
            self.modal.locator(f'input[fieldid="{fieldid}_input"]').first,
            self.modal.locator(f'textarea[fieldid="{fieldid}"]').first,
            self.modal.locator(f'textarea[fieldid="{fieldid}_input"]').first,
            self.modal.locator(f'[fieldid="{fieldid}"] input').first,
            self.modal.locator(f'[fieldid="{fieldid}"] textarea').first,
            self.modal.locator(f'[fieldid="{fieldid}_input"]').first,
        ]

        for locator in locators:
            try:
                if await locator.is_visible(timeout=500):
                    await self.force_fill(locator, str(value))
                    print(f'  {fieldid} -> {value}')
                    return True
            except Exception:
                continue

        print(f'  {fieldid}: 未找到可填写控件')
        return False

    async def set_switch(self, fieldid: str, enabled: bool) -> bool:
        """设置开关型字段。"""
        trigger = self.modal.locator(f'[fieldid="{fieldid}"]').first
        try:
            if not await trigger.is_visible(timeout=500):
                return False
        except Exception:
            return False

        current_state = None
        try:
            current_state = await trigger.evaluate(
                """el => {
                    const checked = el.querySelector('[aria-checked]');
                    if (checked) return checked.getAttribute('aria-checked') === 'true';
                    return el.classList.contains('checked') || el.className.includes('checked');
                }"""
            )
        except Exception:
            pass

        if current_state is not None and bool(current_state) == enabled:
            return True

        await self.force_click(trigger)
        await self.page.wait_for_timeout(500)
        return True

    async def select_modal_by_value(self, fieldid: str, value: str = 'first') -> bool:
        """处理树弹窗/参照选择。"""
        await self.wait_for_loading_done()
        await self.dismiss_messages()

        trigger_candidates = [
            self.modal.locator(f'[fieldid="{fieldid}"]').first,
            self.modal.locator(f'input[fieldid="{fieldid}"]').first,
            self.modal.locator(f'input[fieldid="{fieldid}_search_input"]').first,
        ]

        trigger = None
        for candidate in trigger_candidates:
            try:
                if await candidate.is_visible(timeout=500):
                    trigger = candidate
                    break
            except Exception:
                continue

        if trigger is None:
            print(f'  {fieldid}: 未找到弹窗选择控件')
            return False

        await self.force_click(trigger)
        await self.page.wait_for_timeout(1500)

        popup = self.page.locator('.yy-modal-holder:visible').last
        try:
            if not await popup.is_visible(timeout=2000):
                print(f'  {fieldid}: 未弹出参照窗口')
                return False
        except Exception:
            return False

        rows = popup.locator('tbody tr, .wui-table-tbody tr')
        count = await rows.count()
        if count > 0:
            for i in range(count):
                row = rows.nth(i)
                try:
                    text = (await row.text_content() or '').strip()
                except Exception:
                    continue
                if not text:
                    continue
                if value == 'first' or value in text:
                    await self.force_click(row)
                    await self.page.wait_for_timeout(500)
                    break

        else:
            nodes = popup.locator('.wui-tree-title, .wui-select-tree-title, span[title]')
            node_count = await nodes.count()
            for i in range(node_count):
                node = nodes.nth(i)
                try:
                    text = (await node.text_content() or '').strip()
                except Exception:
                    continue
                if not text:
                    continue
                if value == 'first' or value in text:
                    await self.force_click(node)
                    await self.page.wait_for_timeout(500)
                    break

        confirm_candidates = [
            popup.locator('button:has-text("确定")').first,
            popup.locator('button:has-text("确认")').first,
        ]
        for candidate in confirm_candidates:
            try:
                if await candidate.is_visible(timeout=500):
                    await self.force_click(candidate)
                    await self.page.wait_for_timeout(1000)
                    return True
            except Exception:
                continue

        return False

    async def wait_for_loading_done(self, max_wait_ms: int = 10000):
        """等待 loading backdrop 消失"""
        for i in range(max_wait_ms // 500):
            backdrop = self.page.locator('.wui-spin-backdrop:visible')
            if await backdrop.count() == 0:
                return True
            await self.page.wait_for_timeout(500)
        return False

    async def dismiss_messages(self):
        """关闭所有消息弹窗"""
        await self.page.keyboard.press('Escape')
        await self.page.wait_for_timeout(200)
        await self.page.evaluate('document.body.click()')
        await self.page.wait_for_timeout(200)
        await self.page.keyboard.press('Escape')
        await self.page.wait_for_timeout(200)

    async def select_dropdown_by_value(self, fieldid: str, strategy: str) -> bool:
        """根据策略选择下拉框选项

        Args:
            fieldid: 字段ID
            strategy: 选择策略
                - 'first': 选择第一个可用选项
                - 'prefix:X': 按编码前缀匹配（如 'prefix:002'）
                - 'value:X': 按固定值匹配（如 'value:经常性'）
                - 'keyword:X': 搜索关键字后选择第一个匹配

        Returns:
            是否选择成功
        """
        # 1. 等待 loading 完成，确保干净的起始状态
        await self.wait_for_loading_done()
        await self.dismiss_messages()
        await self.page.wait_for_timeout(500)

        # 先关闭所有可能展开的下拉框
        await self.page.keyboard.press('Escape')
        await self.page.wait_for_timeout(300)

        # 解析策略
        if strategy == 'first':
            match_mode = 'first'
            target_value = ''
        elif strategy.startswith('prefix:'):
            match_mode = 'prefix'
            target_value = strategy[7:]
        elif strategy.startswith('value:'):
            match_mode = 'value'
            target_value = strategy[6:]
        elif strategy.startswith('keyword:'):
            match_mode = 'keyword'
            target_value = strategy[8:]
        else:
            match_mode = 'value'
            target_value = strategy

        # 清理字段名
        clean_fieldid = fieldid.replace('_search_input', '')

        # 2. 点击 input 元素展开下拉框（而不是 outer div）
        input_el = self.modal.locator(f'input[fieldid="{clean_fieldid}_search_input"]').first
        if not await input_el.is_visible(timeout=1000):
            # 尝试外层元素
            trigger = self.modal.locator(f'[fieldid="{clean_fieldid}"]').first
            if await trigger.is_visible(timeout=1000):
                await trigger.click(force=True, timeout=3000)
            else:
                print(f'  {fieldid}: 触发器不可见')
                return False
        else:
            # Focus 并点击 input (force=True 绕过 backdrop)
            await input_el.focus()
            await self.page.wait_for_timeout(200)
            await input_el.click(force=True, timeout=3000)

        await self.page.wait_for_timeout(1500)

        # 3. keyword 模式：先输入搜索关键字
        if match_mode == 'keyword':
            search_input = self.page.locator('.wui-select-dropdown:visible input[type="text"]:visible').first
            if await search_input.is_visible(timeout=1500):
                await search_input.fill(target_value)
                await self.page.wait_for_timeout(2500)

        # 4. 查找下拉框面板
        dropdown = self.page.locator('.wui-select-dropdown:not(.wui-select-dropdown-hidden)').last
        if not await dropdown.is_visible(timeout=2500):
            print(f'  {fieldid}: 下拉框面板未展开')
            await self.page.keyboard.press('Escape')
            return False

        # 5. 先尝试普通下拉框选项（aria-label）- 使用键盘导航
        normal_options = dropdown.locator('[aria-label]:not([aria-label=""])')
        normal_count = await normal_options.count()
        if normal_count > 0:
            result = await self._select_normal_option_keyboard(normal_options, normal_count, match_mode, target_value, fieldid)
            if result:
                return True

        # 6. 再尝试树形下拉框选项 - 使用 JS 事件链
        tree_title_spans = dropdown.locator('.wui-select-tree-title span[title]')
        tree_span_count = await tree_title_spans.count()
        if tree_span_count > 0:
            result = await self._select_tree_option_js(tree_title_spans, tree_span_count, match_mode, target_value, fieldid, input_el)
            if result:
                return True

        # 7. 备选：查找 .wui-select-tree-treenode
        tree_nodes = dropdown.locator('.wui-select-tree-treenode:visible')
        node_count = await tree_nodes.count()
        if node_count > 0:
            result = await self._select_tree_node_js(tree_nodes, node_count, match_mode, target_value, fieldid, input_el)
            if result:
                return True

        print(f'  {fieldid}: 未找到匹配选项 (策略: {strategy})')
        await self.page.keyboard.press('Escape')
        return False

    async def _select_normal_option_keyboard(self, options, count: int, match_mode: str, target_value: str, fieldid: str) -> bool:
        """通过搜索输入选择普通选项"""
        for i in range(count):
            opt = options.nth(i)
            try:
                aria_label = await opt.get_attribute('aria-label') or ''
                if not aria_label.strip():
                    continue

                should_select = False
                log_msg = ''

                if match_mode == 'first':
                    should_select = True
                    log_msg = f'选择第一个普通选项 "{aria_label}"'
                elif match_mode == 'prefix':
                    parts = aria_label.strip().split()
                    if parts and parts[0].startswith(target_value):
                        should_select = True
                        log_msg = f'找到前缀匹配 "{aria_label}"'
                elif match_mode == 'value':
                    if target_value in aria_label:
                        should_select = True
                        log_msg = f'找到普通选项 "{aria_label}"'
                elif match_mode == 'keyword':
                    if target_value in aria_label:
                        should_select = True
                        log_msg = f'找到关键字匹配 "{aria_label}"'

                if should_select:
                    print(f'  {fieldid}: {log_msg}')

                    # 尝试通过搜索输入选择（更可靠）
                    input_el = self.modal.locator(f'input[fieldid="{fieldid}_search_input"]').first

                    # 清空并输入目标值
                    await input_el.fill('')
                    await self.page.wait_for_timeout(200)

                    # 输入搜索关键字
                    search_value = target_value if match_mode in ['value', 'keyword', 'prefix'] else aria_label.split()[0]
                    await input_el.fill(search_value)
                    await self.page.wait_for_timeout(1500)

                    # 检查下拉框是否有匹配项
                    dropdown = self.page.locator('.wui-select-dropdown:not(.wui-select-dropdown-hidden)').last
                    if await dropdown.is_visible(timeout=2000):
                        filtered_opts = dropdown.locator('[aria-label]:not([aria-label=""])')
                        filtered_count = await filtered_opts.count()
                        if filtered_count > 0:
                            # 按 Enter 选择第一个匹配项
                            await self.page.keyboard.press('Enter')
                            await self.page.wait_for_timeout(1500)

                            # 检查是否成功
                            val = await input_el.evaluate('el => el.value')
                            if val:
                                print(f'  {fieldid}: ✓ 已选择 "{val}"')
                                await self.page.keyboard.press('Escape')
                                await self.page.wait_for_timeout(300)
                                return True

                    # 如果搜索方式失败，尝试键盘导航
                    print(f'  {fieldid}: 搜索方式失败，尝试键盘导航')

                    # 先清空输入
                    await input_el.fill('')
                    await self.page.wait_for_timeout(500)

                    # 重新打开下拉框
                    await input_el.click(timeout=2000)
                    await self.page.wait_for_timeout(1500)

                    # 按一次 ArrowDown 选择第一个，然后 Enter
                    await self.page.keyboard.press('ArrowDown')
                    await self.page.wait_for_timeout(300)
                    await self.page.keyboard.press('Enter')
                    await self.page.wait_for_timeout(1000)

                    val = await input_el.evaluate('el => el.value')
                    if val:
                        print(f'  {fieldid}: ✓ 已选择 "{val}"')
                        await self.page.keyboard.press('Escape')
                        await self.page.wait_for_timeout(300)
                        return True

                    print(f'  {fieldid}: 选择失败')
                    await self.page.keyboard.press('Escape')
                    return False

            except Exception:
                continue

        return False

    async def _select_tree_option_js(self, spans, count: int, match_mode: str, target_value: str, fieldid: str, input_el) -> bool:
        """使用 JS 事件链选择树形选项（span[title]）"""
        for i in range(count):
            span = spans.nth(i)
            try:
                title = await span.get_attribute('title') or ''
                if not title.strip():
                    continue

                should_select = False
                log_msg = ''

                if match_mode == 'first':
                    should_select = True
                    log_msg = f'选择第一个树形选项 "{title}"'
                elif match_mode == 'prefix':
                    parts = title.strip().split()
                    if parts and parts[0].startswith(target_value):
                        should_select = True
                        log_msg = f'找到树形前缀匹配 "{title}"'
                elif match_mode == 'value':
                    if target_value in title:
                        should_select = True
                        log_msg = f'找到树形选项 "{title}"'
                elif match_mode == 'keyword':
                    if target_value in title:
                        should_select = True
                        log_msg = f'找到树形关键字匹配 "{title}"'

                if should_select:
                    print(f'  {fieldid}: {log_msg}')
                    # 使用 JS 触发完整点击事件链
                    await span.evaluate('''el => {
                        const rect = el.getBoundingClientRect();
                        const x = rect.left + rect.width / 2;
                        const y = rect.top + rect.height / 2;

                        el.dispatchEvent(new PointerEvent('pointerdown', {
                            bubbles: true, cancelable: true,
                            clientX: x, clientY: y, pointerType: 'mouse', button: 0
                        }));
                        el.dispatchEvent(new PointerEvent('pointerup', {
                            bubbles: true, cancelable: true,
                            clientX: x, clientY: y, pointerType: 'mouse', button: 0
                        }));
                        el.dispatchEvent(new MouseEvent('mousedown', {
                            bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0
                        }));
                        el.dispatchEvent(new MouseEvent('mouseup', {
                            bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0
                        }));
                        el.dispatchEvent(new MouseEvent('click', {
                            bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0
                        }));
                    }''')

                    await self.page.wait_for_timeout(2000)

                    # 检查是否成功 - 看 selection-item 而不是 input value
                    trigger = self.modal.locator(f'[fieldid="{fieldid}"]').first
                    sel_item = trigger.locator('.wui-select-selection-item')
                    if await sel_item.count() > 0:
                        text = await sel_item.first.inner_text()
                        if text.strip():
                            print(f'  {fieldid}: ✓ 已选择 "{text.strip()}"')
                            await self.page.keyboard.press('Escape')
                            await self.page.wait_for_timeout(300)
                            return True

                    # 如果没成功，尝试检查 input value
                    val = await input_el.evaluate('el => el.value')
                    if val:
                        print(f'  {fieldid}: ✓ 已选择 "{val}"')
                        await self.page.keyboard.press('Escape')
                        await self.page.wait_for_timeout(300)
                        return True

            except Exception:
                continue

        return False

    async def _select_tree_node_js(self, nodes, count: int, match_mode: str, target_value: str, fieldid: str, input_el) -> bool:
        """使用 JS 事件链选择树节点"""
        for i in range(count):
            node = nodes.nth(i)
            try:
                # 获取节点内的 title
                title_span = node.locator('.wui-select-tree-title span[title]')
                if await title_span.count() > 0:
                    title = await title_span.first.get_attribute('title') or ''
                else:
                    title = await node.inner_text()
                    title = title.strip()

                if not title:
                    continue

                should_select = False
                log_msg = ''

                if match_mode == 'first':
                    should_select = True
                    log_msg = f'选择第一个树节点 "{title}"'
                elif match_mode == 'prefix':
                    parts = title.strip().split()
                    if parts and parts[0].startswith(target_value):
                        should_select = True
                        log_msg = f'找到树节点前缀匹配 "{title}"'
                elif match_mode == 'value':
                    if target_value in title:
                        should_select = True
                        log_msg = f'找到树节点 "{title}"'
                elif match_mode == 'keyword':
                    if target_value in title:
                        should_select = True
                        log_msg = f'找到树节点关键字匹配 "{title}"'

                if should_select:
                    print(f'  {fieldid}: {log_msg}')
                    # 尝试 force click
                    try:
                        await node.click(force=True, timeout=2000)
                        await self.page.wait_for_timeout(1500)

                        val = await input_el.evaluate('el => el.value')
                        if val:
                            print(f'  {fieldid}: ✓ 已选择 "{val}"')
                            await self.page.keyboard.press('Escape')
                            await self.page.wait_for_timeout(300)
                            return True
                    except Exception:
                        pass

            except Exception:
                continue

        return False

    async def _click_option(self, opt, fieldid: str) -> bool:
        """点击选项 - 优先使用键盘导航，确保在视口外也能选择"""
        try:
            # 获取选项的 aria-label
            opt_aria = await opt.get_attribute('aria-label') or ''

            # 尝试获取父级和同级选项来计算索引
            try:
                parent = opt.locator('xpath=..')
                siblings = parent.locator('[aria-label]:not([aria-label=""])')
                total_count = await siblings.count()

                # 找到当前选项的索引
                target_idx = -1
                for i in range(total_count):
                    sibling = siblings.nth(i)
                    aria = await sibling.get_attribute('aria-label') or ''
                    if aria == opt_aria:
                        target_idx = i
                        break

                if target_idx >= 0:
                    # 使用键盘导航：按向下键导航到目标选项，然后按 Enter
                    for _ in range(target_idx + 1):
                        await self.page.keyboard.press('ArrowDown')
                        await self.page.wait_for_timeout(150)

                    await self.page.wait_for_timeout(500)
                    await self.page.keyboard.press('Enter')
                    await self.page.wait_for_timeout(2000)  # 等待值生效
                    await self.page.keyboard.press('Escape')
                    await self.page.wait_for_timeout(800)
                    return True
            except Exception:
                pass

            # 键盘导航失败，尝试直接点击
            try:
                await opt.click(force=True, timeout=2000)
                await self.page.wait_for_timeout(800)
                await self.page.keyboard.press('Escape')
                return True
            except Exception:
                # 最后尝试 JS 点击
                try:
                    await opt.evaluate('el => el.click()')
                    await self.page.wait_for_timeout(800)
                    await self.page.keyboard.press('Escape')
                    return True
                except Exception:
                    await self.page.keyboard.press('Escape')
                    return False

        except Exception as e:
            print(f'  {fieldid}: 点击失败 - {str(e)[:50]}')
            await self.page.keyboard.press('Escape')
            return False

    async def _select_from_tree_options(self, options, count: int, match_mode: str, target_value: str, fieldid: str) -> bool:
        """从树形选项中选择"""
        for i in range(count):
            opt = options.nth(i)
            title = await opt.get_attribute('title') or ''

            should_select = False
            log_msg = ''

            if match_mode == 'first':
                # 选择第一个有效选项（跳过空标题）
                if title.strip():
                    should_select = True
                    log_msg = f'选择第一个树形选项 "{title}"'

            elif match_mode == 'prefix':
                # 按编码前缀匹配（如 '002' 匹配 '002 综合处'）
                parts = title.strip().split()
                if parts and parts[0].startswith(target_value):
                    should_select = True
                    log_msg = f'找到前缀匹配 "{title}"'
                elif title.startswith(target_value):
                    should_select = True
                    log_msg = f'找到前缀匹配 "{title}"'

            elif match_mode == 'value':
                # 按固定值匹配
                if target_value in title:
                    should_select = True
                    log_msg = f'找到树形选项 "{title}"'

            elif match_mode == 'keyword':
                # 关键字搜索后选择第一个匹配
                if target_value in title:
                    should_select = True
                    log_msg = f'找到关键字匹配 "{title}"'

            if should_select:
                print(f'  {fieldid}: {log_msg}')
                return await self._click_option(opt, fieldid)

        return False

    async def _select_from_normal_options(self, options, count: int, match_mode: str, target_value: str, fieldid: str) -> bool:
        """从普通选项中选择（通过 aria-label）"""
        for i in range(count):
            opt = options.nth(i)
            try:
                aria_label = await opt.get_attribute('aria-label') or ''
                if not aria_label.strip():
                    continue

                should_select = False
                log_msg = ''

                if match_mode == 'first':
                    should_select = True
                    log_msg = f'选择第一个普通选项 "{aria_label}"'
                elif match_mode == 'prefix':
                    parts = aria_label.strip().split()
                    if parts and parts[0].startswith(target_value):
                        should_select = True
                        log_msg = f'找到前缀匹配 "{aria_label}"'
                elif match_mode == 'value':
                    if target_value in aria_label:
                        should_select = True
                        log_msg = f'找到普通选项 "{aria_label}"'
                elif match_mode == 'keyword':
                    if target_value in aria_label:
                        should_select = True
                        log_msg = f'找到关键字匹配 "{aria_label}"'

                if should_select:
                    print(f'  {fieldid}: {log_msg}')
                    return await self._click_option(opt, fieldid)

            except Exception:
                continue

        return False

    async def select_simple_dropdown(self, index: int, target_value: str = None) -> bool:
        """处理普通下拉框（非搜索型）"""
        await self.dismiss_messages()

        selects = self.modal.locator('.wui-select-selector:visible')
        count = await selects.count()
        if index >= count:
            return False

        sel = selects.nth(index)
        await self.force_click(sel)
        await self.page.wait_for_timeout(800)

        # 查找选项
        dropdown = self.page.locator('.wui-select-dropdown:not(.wui-select-dropdown-hidden)')
        if await dropdown.is_visible(timeout=2000):
            if target_value:
                # 查找特定值
                target_item = dropdown.locator(f'li:has-text("{target_value}"), [role="option"]:has-text("{target_value}")')
                if await target_item.count() > 0:
                    await self.force_click(target_item.first)
                    return True
            else:
                # 选择第一个
                items = dropdown.locator('li:visible, [role="option"]:visible')
                if await items.count() > 0:
                    await self.force_click(items.first)
                    return True

        await self.page.keyboard.press('Escape')
        return False

    async def fill_all_dropdowns(self, dropdown_values: Dict[str, str] = None):
        """填充所有下拉框

        Args:
            dropdown_values: 下拉框字段名到策略的映射
                如 {'internalDepCode': 'prefix:002', 'proManager': 'first'}
                支持的策略:
                - 'first': 选择第一个可用选项
                - 'prefix:X': 按编码前缀匹配
                - 'value:X': 按固定值匹配
                - 'keyword:X': 搜索关键字后选择第一个匹配
        """
        dropdown_values = dropdown_values or {}

        # 合并默认策略和用户指定策略
        final_strategies = {}
        for fieldid, strategy in self.dropdown_order:
            # 用户指定值优先
            if fieldid in dropdown_values:
                final_strategies[fieldid] = dropdown_values[fieldid]
            else:
                final_strategies[fieldid] = strategy

        # 按顺序填充下拉框
        for fieldid, strategy in final_strategies.items():
            # 每次选择前重新获取 modal（因为页面可能刷新）
            self.modal = self.page.locator('.yy-modal-holder[id^="modalNew"]:visible').first

            # 等待上一个操作的 loading 完成
            await self.wait_for_loading_done()
            await self.dismiss_messages()

            # 检查是否已填写（可能被前面的选择自动带出）
            try:
                sel = self.modal.locator(f'[fieldid="{fieldid}"]').first
                if await sel.is_visible(timeout=500):
                    # 查看是否已有值
                    value_display = sel.locator('.wui-select-selection-item')
                    if await value_display.count() > 0:
                        text = await value_display.first.inner_text()
                        if text.strip():
                            print(f'  {fieldid}: 已有值 "{text.strip()}"，跳过')
                            continue
            except Exception:
                pass

            # 填充下拉框
            result = await self.select_dropdown_by_value(fieldid, strategy)
            # 确保下拉框关闭
            await self.page.keyboard.press('Escape')
            await self.page.wait_for_timeout(300)
            # 等待联动加载
            await self.page.wait_for_timeout(500)

    async def fill_all_inputs(self, key_fields: Dict[str, str] = None):
        """填充指定的文本输入框和文本域

        Args:
            key_fields: 用户指定的字段值，如 {'proTotalAmt': '3500', 'proDesc': 'ai 测试'}
                       只填充这些指定的字段，其他字段不自动填充
        """
        key_fields = key_fields or {}

        # 处理普通文本输入框 - 只填充用户指定的字段
        inputs = self.modal.locator('input[type="text"]:not([disabled]):visible')
        count = await inputs.count()

        for i in range(count):
            inp = inputs.nth(i)
            fieldid = await inp.get_attribute('fieldid') or ''
            name = fieldid.replace('_input', '')

            # 只填充用户指定的字段
            if name in key_fields:
                value = key_fields[name]
                await self.fill_field(name, value)
            # 其他字段不自动填充

        # 处理文本域（textarea，如项目概述）- 只填充用户指定的字段
        textareas = self.modal.locator('textarea:not([disabled]):visible')
        textarea_count = await textareas.count()

        for i in range(textarea_count):
            textarea = textareas.nth(i)
            fieldid = await textarea.get_attribute('fieldid') or ''
            name = fieldid.replace('_input', '')

            # 只填充用户指定的字段
            if name in key_fields:
                value = key_fields[name]
                await self.fill_field(name, value)

    async def fill_dates(self, custom_dates: Dict[str, str] = None):
        """填充日期字段

        Args:
            custom_dates: 用户指定的日期值，如 {'proStartTime_input': '2026-04-01'}
                       只填充这些指定的字段，其他字段不自动填充
        """
        custom_dates = custom_dates or {}

        # 只填充用户指定的日期字段
        for fieldid, value in custom_dates.items():
            await self.fill_field(fieldid, value)

    async def fill_form(self, key_fields: Dict[str, str] = None, dropdown_values: Dict[str, str] = None):
        """自动填充整个表单

        Args:
            key_fields: 关键字段值，如 {'proTotalAmt': '3000', 'proName': '特定名称'}
            dropdown_values: 下拉框具体值，如 {'internalDepCode': '1001 综合处'}
        """
        key_fields = key_fields or {}
        dropdown_values = dropdown_values or {}

        print('=== 自动填充表单 ===')
        print(f'关键字段: {key_fields}')
        print(f'下拉框值: {dropdown_values}')

        print('1. 填充下拉框...')
        await self.fill_all_dropdowns(dropdown_values)

        print('2. 填充文本框...')
        await self.fill_all_inputs(key_fields)

        print('3. 填充日期...')
        await self.fill_dates(key_fields)

        print('4. 保存...')
        await self.save()

    async def save(self, button_name: str = '保存', button_div_code: Optional[str] = None) -> bool:
        """点击保存按钮"""
        await self.dismiss_messages()

        semantic_result = await self._semantic_click_action(
            button_name,
            button_div_code=button_div_code,
        )
        if semantic_result is not None:
            return semantic_result

        save_btn = self.modal.locator(f'button:has-text("{button_name}")').first
        if button_div_code:
            div_button = self.modal.locator(f'[fieldid="{button_div_code}"]').first
            try:
                if await div_button.is_visible(timeout=1000):
                    save_btn = div_button
            except Exception:
                pass
        try:
            await self.force_click(save_btn)
            await self.page.wait_for_timeout(5000)
            return True
        except Exception:
            return False


async def auto_fill_and_save(page, key_fields: Dict[str, str] = None, dropdown_values: Dict[str, str] = None):
    """快捷函数：自动填充并保存

    Args:
        page: Playwright page对象
        key_fields: 关键字段，如 {'项目总额': '3000'}
        dropdown_values: 下拉框值，如 {'项目申报部门': '1001 综合处'}

    Usage:
        await auto_fill_and_save(page,
            key_fields={'项目总额': '3000'},
            dropdown_values={'项目申报部门': '1001 综合处'}
        )
    """
    modal = page.locator('.yy-modal-holder[id^="modalNew"]:visible').first

    if not await modal.is_visible(timeout=3000):
        print('未找到新增弹窗')
        return False

    filler = FormAutoFiller(page, modal)

    # 映射中文名到字段名
    field_mapping = {
        '项目总额': 'proTotalAmt',
        '项目名称': 'proName',
        '设立年度': 'setupYear',
        '项目负责人电话': 'proManagerTel',
        '项目起始时间': 'proStartTime_input',
        '项目结束时间': 'proEndTime_input',
        '项目概述': 'proDesc',
    }

    dropdown_mapping = {
        '项目申报部门': 'internalDepCode_search_input',
        '执行项目分类': 'proCatalogCode_search_input',
        '预算项目分类': 'bgtProCatalogCode_search_input',
        '预算模板': 'bgtTemplateCode_search_input',
        '存续状态': 'proPeriod_search_input',
        '项目负责人': 'proManager_search_input',
        '项目归口部门': 'mInternalDepCode_search_input',
        '是否个人项目': 'isPersonalPro_search_input',
        '是否科研项目': 'isScientific_search_input',
        '是否内转项目': 'isInnerPro_search_input',
        '基建项目类型': 'captialConsProTypeCode_search_input',
        '是否允许报销': 'enableAr_search_input',
    }

    # 默认下拉框策略（如果用户未指定）
    # 注意：执行项目分类选择后会自动带出预算项目分类和项目归口部门，所以这两个不需要单独配置
    default_dropdown_values = {
        'internalDepCode_search_input': 'prefix:002',           # 项目申报部门 - 按编码前缀
        'proCatalogCode_search_input': 'prefix:901',            # 执行项目分类（选择后自动带出预算项目分类和项目归口部门）
        'bgtTemplateCode_search_input': 'prefix:0320',          # 预算模板 - 按编码前缀
        'proPeriod_search_input': 'value:经常性',               # 存续状态 - 固定值
        'proManager_search_input': 'first',                     # 项目负责人 - 选择第一个可用人员
        'isPersonalPro_search_input': 'value:否',               # 是否个人项目 - 固定值
        'isScientific_search_input': 'value:否',                # 是否科研项目 - 固定值
        'isInnerPro_search_input': 'value:否',                  # 是否内转项目 - 固定值
        'captialConsProTypeCode_search_input': 'value:非基建项目',  # 基建项目类型 - 固定值
        'enableAr_search_input': 'value:是',                    # 是否允许报销 - 固定值
    }

    mapped_key_fields = {}
    for cn_name, value in (key_fields or {}).items():
        field_name = field_mapping.get(cn_name, cn_name)
        mapped_key_fields[field_name] = value

    mapped_dropdown_values = {}
    # 先应用默认值
    for cn_name, value in default_dropdown_values.items():
        field_name = dropdown_mapping.get(cn_name, cn_name)
        mapped_dropdown_values[field_name] = value

    # 再应用用户指定的值（覆盖默认）
    for cn_name, value in (dropdown_values or {}).items():
        field_name = dropdown_mapping.get(cn_name, cn_name)
        mapped_dropdown_values[field_name] = value

    await filler.fill_form(mapped_key_fields, mapped_dropdown_values)
    return True
