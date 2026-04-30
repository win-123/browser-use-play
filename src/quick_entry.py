"""快捷入口：一句话完成打开菜单、录入、保存"""

import asyncio
from typing import Dict, Optional


async def quick_create_project(
    page,
    menu_name: str = "执行项目立项",
    key_fields: Optional[Dict[str, str]] = None,
    dropdown_values: Optional[Dict[str, str]] = None,
) -> dict:
    """
    一句话完成：打开菜单 → 点击新增 → 自动填充 → 保存

    Args:
        page: Playwright page对象
        menu_name: 菜单名称，如 "执行项目立项"
        key_fields: 关键字段值，如 {'项目总额': '3000'}
        dropdown_values: 下拉框值覆盖（可选）

    Returns:
        {'success': bool, 'message': str}

    使用示例:
        # 最简单用法
        result = await quick_create_project(page, key_fields={'项目总额': '3000'})

        # 指定菜单
        result = await quick_create_project(page, menu_name="执行项目立项", key_fields={'项目总额': '5000'})
    """
    from src.core.form_auto_filler import FormAutoFiller

    key_fields = key_fields or {}
    dropdown_values = dropdown_values or {}

    print(f"=== 快捷录入：{menu_name} ===")
    print(f"关键字段: {key_fields}")
    print()

    try:
        # 1. 搜索并打开菜单
        print("1. 打开菜单...")
        await _open_menu_by_search(page, menu_name)
        await page.wait_for_timeout(2000)

        # 2. 点击新增按钮
        print("2. 点击新增...")
        await _click_add_button(page)
        await page.wait_for_timeout(3000)

        # 3. 自动填充表单
        print("3. 自动填充...")
        modal = page.locator('.yy-modal-holder[id^="modalNew"]:visible').first
        if not await modal.is_visible(timeout=5000):
            return {'success': False, 'message': '新增弹窗未打开'}

        filler = FormAutoFiller(page, modal)
        await filler.fill_all_dropdowns(dropdown_values)
        await filler.fill_all_inputs(key_fields)
        await filler.fill_dates(key_fields)

        # 4. 保存
        print("4. 保存...")
        await filler.save()
        await page.wait_for_timeout(5000)

        # 5. 检查结果
        modal_after = page.locator('.yy-modal-holder[id^="modalNew"]:visible').first
        if await modal_after.is_visible(timeout=2000):
            return {'success': False, 'message': '保存失败，弹窗仍在'}
        else:
            return {'success': True, 'message': '保存成功'}

    except Exception as e:
        return {'success': False, 'message': str(e)}


async def _open_menu_by_search(page, menu_name: str):
    """通过搜索打开菜单"""
    # 点击搜索图标/按钮
    search_trigger = page.locator('.wui-icon, [class*="search"]').first
    await search_trigger.click(force=True)
    await page.wait_for_timeout(1000)

    # 找搜索输入框
    search_box = page.locator('[fieldid="workbench_smallsidebar_search_input"], input[placeholder*="搜索"]').first
    await search_box.click()
    await search_box.fill(menu_name)
    await page.wait_for_timeout(1500)

    # 点击搜索结果
    result = page.get_by_text(menu_name)
    count = await result.count()
    if count > 0:
        for i in range(count - 1, -1, -1):
            try:
                candidate = result.nth(i)
                if await candidate.is_visible(timeout=1000):
                    await candidate.click(force=True)
                    return
            except Exception:
                continue


async def _click_add_button(page):
    """点击新增按钮"""
    add_selectors = [
        'button:has-text("新增")',
        'button:has-text("新建")',
        '[fieldid*="add"]',
        '[fieldid*="new"]',
    ]

    for selector in add_selectors:
        btn = page.locator(selector).first
        try:
            if await btn.is_visible(timeout=2000):
                await btn.click(force=True)
                return
        except Exception:
            continue


# 快捷函数（供命令行使用）
def run_quick_create(
    menu_name: str = "执行项目立项",
    total_amount: str = "3000",
    extra_fields: Optional[Dict[str, str]] = None,
):
    """
    命令行快捷入口

    使用:
        python -c "from src.quick_entry import run_quick_create; run_quick_create('执行项目立项', '3000')"
    """
    import sys
    sys.path.insert(0, '.')

    from src.core.browser_agent import BrowserAgentWrapper

    async def main():
        agent = BrowserAgentWrapper('config')
        await agent.init_browser(headless=False)
        page = agent.playwright_page
        await page.wait_for_timeout(2000)

        # 先登录
        is_logged = await agent._check_is_logged_in()
        if not is_logged:
            await agent.login_as_user('A')

        key_fields = {'项目总额': total_amount}
        if extra_fields:
            key_fields.update(extra_fields)

        result = await quick_create_project(page, menu_name, key_fields)
        print(f"\n结果: {result}")

        await asyncio.sleep(15)
        await agent.close()

    asyncio.run(main())
