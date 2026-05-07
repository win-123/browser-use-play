"""browser-use 封装模块"""

import asyncio
import os
import re
from datetime import datetime
from typing import Any, Optional

import yaml

from .config_utils import load_yaml_config
from .form_blueprint import build_form_blueprint
from .generic_form_engine import GenericFormEngine
from .matchtemplate_profile import build_matchtemplate_profile, get_action_profile, get_field_profile
from .smart_page import MappingError, SmartPage, SmartPageError

DEFAULT_EDITABLE_REQUIRED_TEXT = "AI测试-默认添加"


class BrowserAgentWrapper:
    """
    封装 browser-use，适配业务审批流程

    功能:
    - 用户登录/Cookie管理
    - 业务录入
    - 业务审核
    - 数据ID提取
    """

    def __init__(self, config_path: str = 'config', env_overrides: Optional[dict] = None):
        self.config_path = config_path
        self.project_root = os.path.dirname(os.path.abspath(config_path))
        self.env_overrides = env_overrides or {}
        self.browser: Optional[Any] = None
        self.playwright = None
        self.playwright_browser = None
        self.playwright_context = None
        self.playwright_page = None
        self.current_user: Optional[str] = None
        self._page_template: Optional[dict] = None
        self._page_profile: Optional[dict] = None
        self._current_service_code: Optional[str] = None
        self._current_detail_code: Optional[str] = None
        self.smart_page: Optional[SmartPage] = None
        self._connected_over_cdp = False
        self._headless = False
        self._load_dotenv_if_available()
        self._load_configs()

    def _load_configs(self):
        """加载配置文件"""
        self.env_config = load_yaml_config(f"{self.config_path}/env.yaml")
        self.env_config.update(self.env_overrides)
        self.users = load_yaml_config(f"{self.config_path}/users.yaml")['users']
        templates = load_yaml_config(f"{self.config_path}/business_templates.yaml")
        self.business_types = templates['business_types']
        self.business_aliases = templates.get('business_aliases', {})

    def _load_dotenv_if_available(self):
        """优先加载项目根目录下的 .env，但缺少 python-dotenv 时不阻塞。"""
        try:
            from dotenv import load_dotenv
        except ImportError:
            return

        load_dotenv(os.path.join(self.project_root, '.env'))

    async def init_browser(self, headless: bool = False, cdp_url: str = None):
        """
        初始化浏览器（使用Playwright直接控制）

        Args:
            headless: 是否无头模式
            cdp_url: 连接已有Chrome的CDP地址
        """
        from playwright.async_api import async_playwright

        self.playwright = await async_playwright().start()
        self._headless = headless or self.env_config.get('headless', False)

        # 优先连接已有浏览器（CDP）
        effective_cdp = cdp_url or self.env_config.get('cdp_url')
        if effective_cdp:
            try:
                self.playwright_browser = await self.playwright.chromium.connect_over_cdp(effective_cdp)
                self._connected_over_cdp = True

                # 复用已有 context（CDP 连接时浏览器可能已有登录态）
                existing_contexts = self.playwright_browser.contexts
                if existing_contexts:
                    self.playwright_context = existing_contexts[0]
                    existing_pages = self.playwright_context.pages
                    if existing_pages:
                        self.playwright_page = existing_pages[0]
                    else:
                        self.playwright_page = await self.playwright_context.new_page()
                else:
                    self.playwright_context = await self.playwright_browser.new_context()
                    self.playwright_page = await self.playwright_context.new_page()
                self._ensure_smart_page()
                return
            except Exception as exc:
                print(f"CDP 连接失败，回退本地 Chromium: {exc}")

        self.playwright_browser = await self.playwright.chromium.launch(
            headless=self._headless
        )
        await self._ensure_browser_context()

    async def switch_user(self, user_id: str) -> bool:
        """切换用户；同账号角色切换时复用当前会话。"""
        if user_id == self.current_user and self._page_is_alive():
            return True

        if self.current_user and self._same_login_identity(self.current_user, user_id):
            self.current_user = user_id
            return True

        if self.current_user:
            await self.logout()

        return await self.login_as_user(user_id)

    async def login_as_user(self, user_id: str) -> bool:
        """
        以指定用户身份登录（智能处理遮罩层）

        流程:
        1. 先检查当前页面是否已登录
        2. 未登录则尝试注入已有Cookie
        3. Cookie无效则执行登录
        4. 保存新Cookie

        Args:
            user_id: 用户标识 (A/B/C)

        Returns:
            是否登录成功
        """
        user_config = self.users.get(user_id)
        if not user_config:
            raise ValueError(f"用户 {user_id} 不存在")

        await self._ensure_browser_context()

        if self.current_user and self._same_login_identity(self.current_user, user_id):
            self.current_user = user_id
            return True

        base_url = self.env_config['base_url']
        current_url = self.playwright_page.url

        # 先检查当前页面是否已登录，优先复用当前页，不急着跳首页
        if not current_url.startswith(('chrome://', 'about:blank')):
            if await self._check_is_logged_in():
                self.current_user = user_id
                return True

        # 尝试Cookie注入
        cookie_file = f"{self.config_path}/cookies/user_{user_id}.yaml"
        if os.path.exists(cookie_file):
            cookies = yaml.safe_load(open(cookie_file, 'r'))
            if await self._inject_and_verify_cookies(
                cookies.get('cookies', []),
                base_url
            ):
                self.current_user = user_id
                return True

        # Cookie无效，执行登录
        try:
            # cookie 校验失败后通常已经落在登录页，这里避免再额外跳一次首页
            if not self._is_same_base_page(self.playwright_page.url, base_url):
                await self.playwright_page.goto(base_url, wait_until='domcontentloaded', timeout=30000)
                await self.playwright_page.wait_for_timeout(5000)
            else:
                await self.playwright_page.wait_for_timeout(2000)

            # 智能处理遮罩层/弹窗
            await self._handle_overlay_if_exists()

            login_root = await self._get_login_root()
            print(f"登录根对象类型: {type(login_root).__name__}")

            # 检查页面上可见的输入框
            visible_inputs = login_root.locator('input:visible')
            count = await visible_inputs.count()
            print(f"可见输入框数量: {count}")
            for i in range(min(count, 10)):
                inp = visible_inputs.nth(i)
                try:
                    inp_type = await inp.get_attribute('type') or 'text'
                    inp_name = await inp.get_attribute('name') or ''
                    inp_id = await inp.get_attribute('id') or ''
                    inp_placeholder = await inp.get_attribute('placeholder') or ''
                    print(f"  input[{i}]: type={inp_type}, name={inp_name}, id={inp_id}, placeholder={inp_placeholder}")
                except Exception:
                    pass

            # 定位并填充账号/密码
            account_input = await self._find_login_input(
                login_root,
                field_name='账号',
                selectors=[
                    '#username',
                    'input[placeholder*="邮箱"]',
                    'input[placeholder*="账号"]',
                    'input[placeholder*="手机号"]',
                    'input[name="username"]',
                    'input[id="username"]',
                    'input[name*="account" i]',
                    'input[id*="account" i]',
                    'input[name*="user" i]',
                    'input[id*="user" i]',
                    'input[type="text"]',
                    'input[type="tel"]',
                    'input:not([type])',
                ],
                placeholders=['邮箱/账号/用户手机号', '邮箱/账号', '账号', '用户名', '手机号'],
                labels=['邮箱/账号/用户手机号', '账号', '用户名', '手机号']
            )
            await self._fill_input_with_fallback(account_input, user_config['account'], '账号')
            await self.playwright_page.wait_for_timeout(500)

            password_input = await self._find_login_input(
                login_root,
                field_name='密码',
                selectors=[
                    '#password',
                    'input[type="password"]',
                    'input[placeholder*="密码"]',
                    'input[id="password"]',
                    'input[name*="password" i]',
                    'input[id*="password" i]',
                    'input[name*="pwd" i]',
                    'input[id*="pwd" i]',
                ],
                placeholders=['密码', '请输入密码'],
                labels=['密码']
            )
            await self._fill_input_with_fallback(password_input, user_config['password'], '密码')
            await self.playwright_page.wait_for_timeout(500)

            # 提交登录
            await self._submit_login(login_root, password_input)
            await self.playwright_page.wait_for_timeout(3000)

            # 智能处理登录后弹窗
            await self._handle_post_login_popup_if_exists(login_root)
            await self.playwright_page.wait_for_timeout(1500)
            await self._handle_post_login_popup_if_exists(login_root)

            # 等待页面稳定
            await self.playwright_page.wait_for_timeout(2000)

            # 验证登录成功（通过页面元素判断）
            if await self._check_is_logged_in():
                # 保存Cookie
                await self._save_cookies(user_id)
                self.current_user = user_id
                return True

            return False

        except Exception as e:
            print(f"登录失败: {e}")
            return False

    async def _handle_overlay_if_exists(self):
        """智能处理登录页遮罩层，优先关闭 Cookie 隐私层。"""
        page = self.playwright_page
        overlay_selectors = [
            '.workbench-overlay',
            '[class*="cookie"][class*="overlay"]',
            '[class*="privacy"][class*="overlay"]',
            '[class*="overlay"]',
            '[class*="mask"]',
        ]

        if not await self._has_visible_overlay(overlay_selectors):
            return

        specific_buttons = [
            '.workbench-overlay .button_accept',
            '.workbench-overlay button.button_accept',
            '.workbench-overlay button:has-text("接受")',
            '.workbench-overlay button:has-text("同意")',
            '.workbench-overlay button:has-text("Accept")',
        ]

        for selector in specific_buttons:
            button = page.locator(selector).first
            try:
                await button.wait_for(state='visible', timeout=2500)
                await button.click()
                if await self._wait_for_overlay_hidden(overlay_selectors, timeout_ms=5000):
                    return
            except Exception:
                continue

        overlay_buttons = [
            ("接受", "button"),
            ("确定", "button"),
            ("同意", "button"),
            ("确认", "button"),
            ("知道了", "button"),
            ("Accept", "button"),
            ("OK", "button"),
        ]

        for name, role in overlay_buttons:
            button = page.get_by_role(role, name=name).first
            try:
                await button.wait_for(state='visible', timeout=2000)
                await button.click()
                if await self._wait_for_overlay_hidden(overlay_selectors, timeout_ms=5000):
                    return
            except Exception:
                continue

        # 某些登录页 Cookie 遮罩点击后仍残留，此处只对已知遮罩做定向兜底。
        try:
            await page.evaluate(
                """() => {
                    const overlays = document.querySelectorAll('.workbench-overlay');
                    overlays.forEach((overlay) => {
                        overlay.style.display = 'none';
                        overlay.style.visibility = 'hidden';
                        overlay.style.pointerEvents = 'none';
                    });
                    document.documentElement.style.overflow = '';
                    document.body.style.overflow = '';
                }"""
            )
            await self._wait_for_overlay_hidden(['.workbench-overlay'], timeout_ms=1500)
        except Exception:
            pass

    async def _handle_post_login_popup_if_exists(self, login_root):
        """智能处理登录后弹窗（如果存在）"""
        targets = []
        seen = set()

        for candidate in [self.playwright_page, login_root]:
            key = id(candidate)
            if candidate is not None and key not in seen:
                targets.append(candidate)
                seen.add(key)

        for frame in self.playwright_page.frames:
            key = id(frame)
            if key not in seen:
                targets.append(frame)
                seen.add(key)

        specific_selectors = [
            '#after-modify',
            'button#after-modify',
            '#sure-btn',
            '#no-tip',
        ]

        for target in targets:
            for selector in specific_selectors:
                button = await self._first_visible_locator(target.locator(selector))
                if button is None:
                    continue
                try:
                    await self._click_locator_with_fallback(button)
                    await self.playwright_page.wait_for_timeout(1000)
                    return
                except Exception:
                    continue

        popup_buttons = [
            ("以后修改", "button"),
            ("立即修改", "button"),
            ("不再提示", "button"),
            ("确定", "button"),
            ("知道了", "button"),
            ("跳过", "button"),
        ]

        for name, role in popup_buttons:
            for target in targets:
                try:
                    btn = await self._first_visible_locator(
                        target.get_by_role(role, name=name)
                    )
                    if btn is None:
                        continue
                    await self._click_locator_with_fallback(btn)
                    await self.playwright_page.wait_for_timeout(1000)
                    return
                except Exception:
                    continue

    async def create_business(
        self,
        business_type: str,
        elements: dict = None
    ) -> dict:
        """
        录入业务

        Args:
            business_type: 业务类型（普通转账、直接支付等）
            elements: 要素值字典 {'金额': 50000, '收款人': '张三'}

        Returns:
            {'success': bool, 'data_id': str, 'message': str}
        """
        # 使用browser-use Agent来处理业务录入
        template = self.business_types.get(business_type)
        if not template:
            for biz_id, aliases in self.business_aliases.items():
                if business_type in aliases:
                    template = self.business_types[biz_id]
                    business_type = biz_id
                    break

        if not template:
            raise ValueError(f"业务类型 {business_type} 不存在")

        if business_type == '普通转账':
            return await self._create_payment_transfer(template, elements or {})

        if business_type == '二级项目(财政)':
            return await self._create_secondary_project(template, elements or {})

        if business_type == '其他拨款申请录入(单位)':
            return await self._create_other_appropriation_unit(template, elements or {})

        if self._supports_template_driven_form(template):
            return await self._create_template_driven_business(
                business_type,
                template,
                elements or {},
            )

        await self._open_menu_with_fallback(self._get_business_menu_target(template))

        # 构建任务描述
        task = self._build_create_task(template, elements or {})

        # 使用browser-use Agent
        from browser_use import Agent

        agent = Agent(
            task=task,
            llm=self._get_llm(),
            browser=self.browser if self.browser else None
        )

        result = await agent.run()

        data_id = self._extract_data_id(result)

        return {
            'success': result.is_done,
            'data_id': data_id,
            'business_type': business_type,
            'message': str(result.final_result) if hasattr(result, 'final_result') else ''
        }

    async def approve_business(
        self,
        data_ref: dict,
        action: str = 'approve'
    ) -> dict:
        """
        审核业务

        Args:
            data_ref: 数据引用 {
                'data_id': str,
                'created_by': str,
                'business_type': str
            }
            action: 'approve' 或 'reject'
        """
        user_config = self.users.get(self.current_user)

        if not user_config:
            raise RuntimeError('当前无活动用户，无法执行审核')

        if data_ref.get('business_type') == '普通转账':
            return await self._approve_payment_transfer(user_config, data_ref, action)

        await self._open_menu_with_fallback(self._get_user_menu_target(user_config))

        task = self._build_approve_task(user_config, data_ref, action)

        from browser_use import Agent

        agent = Agent(
            task=task,
            llm=self._get_llm(),
            browser=self.browser if self.browser else None
        )

        result = await agent.run()

        return {
            'success': result.is_done,
            'action': action,
            'message': str(result.final_result) if hasattr(result, 'final_result') else ''
        }

    async def logout(self):
        """退出当前用户"""
        if self.playwright_context and not self._connected_over_cdp:
            await self.playwright_context.close()
            self.playwright_context = None
            self.playwright_page = None
        if self.smart_page:
            self.smart_page.capture.detach()
            self.smart_page = None
        self.current_user = None

    async def close(self):
        """关闭浏览器"""
        if self.smart_page:
            self.smart_page.capture.detach()
            self.smart_page = None
        if self.playwright_browser:
            await self.playwright_browser.close()
            self.playwright_browser = None
        self.playwright_context = None
        self.playwright_page = None
        self._reset_matchtemplate_context()
        if self.playwright:
            await self.playwright.stop()
            self.playwright = None

    # ─────────────────────────────────────────────────────────────
    # 私有方法
    # ─────────────────────────────────────────────────────────────

    def _get_llm(self):
        """按配置获取 LLM 实例，支持多 provider 切换。"""
        provider = str(self.env_config.get('llm_provider', 'anthropic')).strip().lower()
        model = self.env_config.get('llm_model')
        if not model:
            raise ValueError('缺少 llm_model 配置')

        provider_aliases = {
            'glm': 'zai',
            'zhipu': 'zai',
            'zhipuai': 'zai',
            'kimi': 'moonshot',
            'compat': 'openai_compatible',
            'custom_openai': 'openai_compatible',
        }
        provider = provider_aliases.get(provider, provider)

        common = self._build_common_llm_kwargs(provider, model)

        if provider == 'anthropic':
            if self.env_config.get('llm_disable_thinking'):
                from .llm_compat import ChatAnthropicThinkingDisabled as ChatAnthropic
            else:
                from browser_use.llm.anthropic.chat import ChatAnthropic

            return ChatAnthropic(**common)

        if provider in [
            'openai',
            'openai_compatible',
            'zai',
            'deepseek',
            'qwen',
            'moonshot',
        ]:
            from browser_use.llm.openai.chat import ChatOpenAI

            return ChatOpenAI(
                **common,
                reasoning_effort=self.env_config.get('llm_reasoning_effort', 'low'),
                max_completion_tokens=self.env_config.get('llm_max_tokens'),
            )

        if provider in ['google', 'gemini']:
            from browser_use.llm.google.chat import ChatGoogle

            return ChatGoogle(
                **common,
                max_output_tokens=self.env_config.get('llm_max_tokens'),
                thinking_level=self.env_config.get('llm_reasoning_effort'),
                vertexai=self.env_config.get('llm_google_vertexai'),
                project=self.env_config.get('llm_google_project'),
                location=self.env_config.get('llm_google_location'),
            )

        if provider in ['azure', 'azure_openai']:
            from browser_use.llm.azure.chat import ChatAzureOpenAI

            return ChatAzureOpenAI(
                **common,
                reasoning_effort=self.env_config.get('llm_reasoning_effort', 'low'),
                max_completion_tokens=self.env_config.get('llm_max_tokens'),
                api_version=self.env_config.get('llm_api_version'),
                azure_endpoint=self.env_config.get('llm_azure_endpoint'),
                azure_deployment=self.env_config.get('llm_azure_deployment'),
            )

        if provider == 'openrouter':
            from browser_use.llm.openrouter.chat import ChatOpenRouter

            return ChatOpenRouter(
                **common,
                http_referer=self.env_config.get('llm_openrouter_http_referer'),
            )

        if provider == 'ollama':
            from browser_use.llm.ollama.chat import ChatOllama

            return ChatOllama(
                model=model,
                host=self.env_config.get('llm_ollama_host'),
                timeout=self.env_config.get('llm_timeout'),
            )

        if provider == 'litellm':
            from browser_use.llm.litellm.chat import ChatLiteLLM

            return ChatLiteLLM(
                model=model,
                api_key=self._resolve_api_key(provider),
                api_base=self.env_config.get('llm_api_base') or self.env_config.get('llm_base_url'),
                temperature=self.env_config.get('llm_temperature', 0.2),
                max_tokens=self.env_config.get('llm_max_tokens'),
                max_retries=self.env_config.get('llm_max_retries', 5),
            )

        raise ValueError(
            f"不支持的 llm_provider: {provider}，可选值: anthropic/openai/openai_compatible/zai(glm)/deepseek/qwen/moonshot/google/azure/openrouter/ollama/litellm"
        )

    def _build_common_llm_kwargs(self, provider: str, model: str) -> dict:
        """构建通用 LLM 配置。"""
        kwargs = {
            'model': model,
            'api_key': self._resolve_api_key(provider),
            'temperature': self.env_config.get('llm_temperature', 0.2),
            'top_p': self.env_config.get('llm_top_p'),
            'max_retries': self.env_config.get('llm_max_retries', 5),
        }

        if provider in [
            'anthropic',
            'openai',
            'openai_compatible',
            'azure',
            'azure_openai',
            'openrouter',
            'zai',
            'deepseek',
            'qwen',
            'moonshot',
        ]:
            kwargs['base_url'] = self._resolve_base_url(provider)
            kwargs['timeout'] = self.env_config.get('llm_timeout')

        if provider == 'anthropic':
            kwargs['max_tokens'] = self.env_config.get('llm_max_tokens')

        return {key: value for key, value in kwargs.items() if value is not None}

    def _resolve_api_key(self, provider: str) -> Optional[str]:
        """按 provider 或显式配置解析 API Key。"""
        explicit_env = self.env_config.get('llm_api_key_env')
        if explicit_env:
            return os.environ.get(explicit_env)

        fallback_envs = {
            'anthropic': ['ANTHROPIC_API_KEY'],
            'openai': ['OPENAI_API_KEY'],
            'openai_compatible': ['OPENAI_API_KEY'],
            'zai': ['ZAI_API_KEY'],
            'deepseek': ['DEEPSEEK_API_KEY'],
            'qwen': ['DASHSCOPE_API_KEY'],
            'moonshot': ['MOONSHOT_API_KEY'],
            'google': ['GEMINI_API_KEY', 'GOOGLE_API_KEY'],
            'gemini': ['GEMINI_API_KEY', 'GOOGLE_API_KEY'],
            'azure': ['AZURE_OPENAI_API_KEY'],
            'azure_openai': ['AZURE_OPENAI_API_KEY'],
            'openrouter': ['OPENROUTER_API_KEY'],
            'litellm': ['LITELLM_API_KEY', 'OPENAI_API_KEY'],
        }

        for env_name in fallback_envs.get(provider, []):
            value = os.environ.get(env_name)
            if value:
                return value

        return None

    def _resolve_base_url(self, provider: str) -> Optional[str]:
        """解析 provider 对应的 base_url。"""
        configured = self.env_config.get('llm_base_url')
        if configured:
            return configured

        if provider == 'zai':
            return 'https://open.bigmodel.cn/api/paas/v4/'

        if provider == 'deepseek':
            return 'https://api.deepseek.com'

        if provider == 'qwen':
            return 'https://dashscope.aliyuncs.com/compatible-mode/v1'

        if provider == 'moonshot':
            return 'https://api.moonshot.cn/v1'

        return None

    def _page_is_alive(self) -> bool:
        return self.playwright_page is not None and not self.playwright_page.is_closed()

    def _context_kwargs(self) -> dict:
        if self._headless:
            return {'viewport': {'width': 1440, 'height': 900}}
        return {'no_viewport': True}

    async def _ensure_browser_context(self):
        """确保 browser/context/page 都可用。"""
        if not self.playwright_browser:
            raise RuntimeError('浏览器尚未初始化')

        if self.playwright_context and self._page_is_alive():
            return

        if self._connected_over_cdp:
            for context in self.playwright_browser.contexts:
                pages = context.pages
                if pages:
                    self.playwright_context = context
                    self.playwright_page = pages[0]
                    self._ensure_smart_page()
                    return

            self.playwright_context = await self.playwright_browser.new_context()
            self.playwright_page = await self.playwright_context.new_page()
            self._ensure_smart_page()
            return

        self.playwright_context = await self.playwright_browser.new_context(**self._context_kwargs())
        self.playwright_page = await self.playwright_context.new_page()
        self._ensure_smart_page()

    def _ensure_smart_page(self) -> Optional[SmartPage]:
        """确保当前 Playwright page 绑定了 SmartPage。"""
        if self.playwright_page is None:
            return None

        if self.smart_page is not None and self.smart_page.page is self.playwright_page:
            return self.smart_page

        if self.smart_page is not None:
            self.smart_page.capture.detach()

        self.smart_page = SmartPage(self.playwright_page)
        return self.smart_page

    def _current_smart_page(self) -> Optional[SmartPage]:
        """获取当前 page 上可用的 SmartPage，兼容测试桩对象。"""
        smart_page = self.smart_page
        if smart_page is not None and getattr(smart_page, 'page', self.playwright_page) is self.playwright_page:
            return smart_page
        return self._ensure_smart_page()

    async def _try_sync_smart_page(self) -> bool:
        """尽力同步 SmartPage，不影响历史链路。"""
        smart_page = self._ensure_smart_page()
        if smart_page is None:
            return False

        if not smart_page.capture.get_entries():
            return False

        try:
            await smart_page.sync()
            return True
        except Exception as exc:
            print(f"SmartPage sync skipped: {exc}")
            return False

    def _same_login_identity(self, source_user: Optional[str], target_user: Optional[str]) -> bool:
        if not source_user or not target_user:
            return False

        source = self.users.get(source_user, {})
        target = self.users.get(target_user, {})
        return (
            source.get('account') == target.get('account')
            and source.get('password') == target.get('password')
        )

    def _is_same_base_page(self, current_url: Optional[str], base_url: Optional[str]) -> bool:
        """粗略判断当前页是否已处于目标站点首页上下文。"""
        current = str(current_url or '').rstrip('/')
        base = str(base_url or '').rstrip('/')
        if not current or not base:
            return False
        return current == base or current.startswith(base + '/')

    async def _inject_and_verify_cookies(
        self,
        cookies: list,
        base_url: str
    ) -> bool:
        """注入Cookie并验证登录态（通过页面元素判断）"""
        try:
            await self.playwright_context.add_cookies(cookies)
            if self._is_same_base_page(self.playwright_page.url, base_url):
                await self.playwright_page.reload(wait_until='domcontentloaded', timeout=30000)
            else:
                await self.playwright_page.goto(base_url, wait_until='domcontentloaded', timeout=30000)
            await self.playwright_page.wait_for_timeout(2000)

            # 通过页面元素判断是否已登录
            return await self._check_is_logged_in()

        except Exception as e:
            print(f"Cookie验证失败: {e}")
            return False

    async def _check_is_logged_in(self) -> bool:
        """检查页面元素判断是否已登录"""
        page = self.playwright_page

        # 优先检查未登录的标志元素（更明确）
        login_indicators = [
            'input[type="password"]',
            'input[placeholder*="密码"]',
            'button:has-text("登录")',
            'button:has-text("登 录")',
            '#username',
            'input[placeholder*="账号"]',
            'input[placeholder*="邮箱"]',
        ]

        for selector in login_indicators:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=1000):
                    return False
            except Exception:
                continue

        # 检查 iframe 内的登录表单
        login_root = await self._get_login_root()
        if login_root != page:
            try:
                password_input = login_root.locator('input[type="password"]').first
                if await password_input.is_visible(timeout=1000):
                    return False
                login_button = login_root.get_by_role("button", name="登录").first
                if await login_button.is_visible(timeout=1000):
                    return False
            except Exception:
                pass

        # 没有明确的未登录标志，再检查已登录指标
        logged_in_indicators = [
            '[fieldid="menu_img"]',
            '.workbench-sidebar',
            '[class*="menu-panel"]',
            '.user-dropdown',
            '[fieldid*="user"]',
        ]

        for selector in logged_in_indicators:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=1000):
                    return True
            except Exception:
                continue

        # 无法确定，默认认为未登录（需要走登录流程）
        return False

    async def _save_cookies(self, user_id: str):
        """保存当前用户的Cookie"""
        if self.playwright_context:
            cookies = await self.playwright_context.cookies()
            yaml.dump(
                {
                    'cookies': cookies,
                    'saved_at': datetime.now().isoformat(),
                    'user': user_id
                },
                open(f"{self.config_path}/cookies/user_{user_id}.yaml", 'w')
            )

    async def _open_menu_with_fallback(self, menu_target: str):
        """三层回退策略打开菜单：全局导航 → 搜索 → API 直接导航。"""
        menu_nodes = self._normalize_menu_path(menu_target)
        leaf_menu = menu_nodes[-1]
        first_menu = menu_nodes[0] if menu_nodes else leaf_menu

        if await self._is_menu_active(leaf_menu):
            await self._ensure_menu_matchtemplate_context(leaf_menu)
            await self._ensure_menu_page_data_ready(leaf_menu)
            return

        # 方案一：悬浮 menu_img → 点击全局导航。
        # 这里的 8 秒只用于判断“菜单面板是否打开”，而不是整个菜单链路。
        global_menu_opened = False
        try:
            global_menu_opened = await asyncio.wait_for(
                self._ensure_global_menu_open(expected_menu_name=first_menu),
                timeout=10.0,
            )
        except (asyncio.TimeoutError, Exception):
            global_menu_opened = False

        if global_menu_opened:
            try:
                result = await self._open_menu_from_global_nav(
                    menu_nodes,
                    menu_panel_already_open=True,
                )
                if result:
                    await self._ensure_menu_matchtemplate_context(leaf_menu)
                    await self._ensure_menu_page_data_ready(leaf_menu)
                    return
            except Exception:
                pass

            # 菜单面板已确认打开，就不再走搜索，直接用 serviceCode 导航。
            await self._open_menu_by_api(leaf_menu)
            await self._ensure_menu_page_data_ready(leaf_menu)
            return

        try:
            await self.playwright_page.keyboard.press('Escape')
            await self.playwright_page.wait_for_timeout(500)
        except Exception:
            pass

        # 方案二：搜索菜单
        try:
            await self._open_menu_by_search(leaf_menu)
            await self._ensure_menu_matchtemplate_context(leaf_menu)
            await self._ensure_menu_page_data_ready(leaf_menu)
            return
        except Exception:
            try:
                await self.playwright_page.keyboard.press('Escape')
                await self.playwright_page.wait_for_timeout(500)
            except Exception:
                pass

        # 方案三：通过 API 获取 serviceCode 直接导航
        await self._open_menu_by_api(leaf_menu)
        await self._ensure_menu_page_data_ready(leaf_menu)

    async def _ensure_menu_matchtemplate_context(self, menu_name: str) -> None:
        """菜单页已经打开时，补齐 serviceCode 与 matchingTemplate 上下文。"""
        service_code = await self._infer_current_service_code(menu_name)
        await self._activate_menu_tab(menu_name, service_code=service_code)
        if service_code:
            await self._load_matchtemplate_for_menu(menu_name, service_code)

    async def _ensure_global_menu_open(self, expected_menu_name: Optional[str] = None) -> bool:
        """确保点击 menu_img 后全局菜单面板已展开。"""
        page = self.playwright_page

        if await self._is_global_menu_panel_open(expected_menu_name=expected_menu_name):
            return True

        menu_img = page.locator('[fieldid="menu_img"]').first
        await menu_img.wait_for(state='visible', timeout=10000)
        await menu_img.hover()
        await page.wait_for_timeout(1000)
        await self._click_locator_with_fallback(menu_img)

        for _ in range(16):
            if await self._is_global_menu_panel_open(expected_menu_name=expected_menu_name):
                return True
            await page.wait_for_timeout(500)

        return False

    async def _is_global_menu_panel_open(self, expected_menu_name: Optional[str] = None) -> bool:
        """判断全局菜单面板是否已经展开。"""
        page = self.playwright_page
        candidates = [
            page.locator('[fieldid="workbench_smallsidebar_search_input"]').first,
            page.locator('input[placeholder="服务名称"]').last,
            page.locator('input[title="服务名称"]').first,
            page.locator('[class*="smallsidebar"]').first,
            page.locator('[class*="menu-panel"]').first,
            page.locator('[class*="menuPanel"]').first,
        ]

        for locator in candidates:
            try:
                if await locator.is_visible(timeout=300):
                    return True
            except Exception:
                continue

        if expected_menu_name:
            try:
                target = await self._find_clickable_menu_target(expected_menu_name)
                if target is not None:
                    return True
            except Exception:
                pass

        return False

    async def _get_global_menu_panel(self):
        """返回当前可见的全局菜单面板容器。"""
        page = self.playwright_page
        candidates = [
            page.locator('[class*="smallsidebar"]').first,
            page.locator('[class*="menu-panel"]').first,
            page.locator('[class*="menuPanel"]').first,
        ]

        for locator in candidates:
            try:
                if await locator.is_visible(timeout=300):
                    return locator
            except Exception:
                continue
        return page

    async def _open_menu_from_global_nav(
        self,
        menu_nodes: list[str],
        menu_panel_already_open: bool = False,
    ) -> bool:
        """方案一：悬浮菜单图标，点击图标，再进入目标菜单。"""
        page = self.playwright_page
        if not menu_panel_already_open:
            opened = await self._ensure_global_menu_open(expected_menu_name=menu_nodes[0] if menu_nodes else None)
            if not opened:
                return False
        await page.wait_for_timeout(1000)

        for index, menu_name in enumerate(menu_nodes):
            panel_scope = await self._get_global_menu_panel()
            target = await self._wait_for_clickable_menu_target(
                menu_name,
                timeout_ms=6000 if index == 0 else 4000,
                scope=panel_scope,
            )
            if target is None:
                raise RuntimeError(f'未找到菜单节点: {menu_name}')
            await self._click_locator_with_fallback(target)
            await page.wait_for_timeout(2000 if index == len(menu_nodes) - 1 else 1000)
        await self._activate_menu_tab(menu_nodes[-1])
        if not await self._is_menu_active(menu_nodes[-1]):
            return False
        return True

    async def _wait_for_clickable_menu_target(self, menu_name: str, timeout_ms: int = 4000, scope=None):
        """轮询等待菜单节点出现，避免刚展开面板就立刻误判失败。"""
        page = self.playwright_page
        attempts = max(1, timeout_ms // 400)
        for _ in range(attempts):
            target = await self._find_clickable_menu_target(menu_name, scope=scope)
            if target is not None:
                return target
            await page.wait_for_timeout(400)
        return None

    async def _open_menu_by_search(self, menu_name: str):
        """方案二：直接搜索末级菜单。"""
        page = self.playwright_page

        search_box = None
        for trigger in self._get_menu_search_triggers():
            try:
                await trigger.wait_for(state='visible', timeout=3000)
                await self._click_locator_with_fallback(trigger)
                await page.wait_for_timeout(800)
                search_box = await self._get_menu_search_box()
                break
            except Exception:
                continue

        if search_box is None:
            raise RuntimeError("未能展开菜单搜索框")

        await search_box.click()
        await search_box.fill(menu_name)
        await page.wait_for_timeout(1000)

        target = await self._find_clickable_menu_target(menu_name)
        if target is None:
            raise RuntimeError(f"搜索菜单失败，未找到菜单: {menu_name}")

        await self._click_locator_with_fallback(target)
        await page.wait_for_timeout(2000)
        await self._activate_menu_tab(menu_name)
        if not await self._is_menu_active(menu_name):
            raise RuntimeError(f"菜单已打开但未真正激活: {menu_name}")

    async def _find_clickable_menu_target(self, menu_name: str, scope=None):
        """查找最可能可点击的菜单节点，避免命中整页文本容器。"""
        scope = scope or self.playwright_page
        candidates = [
            scope.locator(f'[title="{menu_name}"]'),
            scope.get_by_text(menu_name, exact=True),
        ]

        for locator in candidates:
            try:
                count = await locator.count()
            except Exception:
                count = 0

            for index in range(count - 1, -1, -1):
                candidate = locator.nth(index)
                try:
                    if not await candidate.is_visible(timeout=500):
                        continue
                    box = await candidate.bounding_box()
                    if box and box['width'] > 0 and box['height'] > 0:
                        return candidate
                except Exception:
                    continue

        return None

    async def _open_menu_by_api(
        self,
        menu_name: str,
        service_code: Optional[str] = None,
    ):
        """方案三：通过 API 获取 serviceCode 导航，并加载页面模板字段映射。"""
        page = self.playwright_page
        base_url = self.env_config['base_url'].rstrip('/')

        # 1. 获取 serviceCode
        if not service_code:
            menu_api = f"{base_url}/iuap-apcom-workbench/menubar/getAllLight/v3"
            service_code = await page.evaluate("""
                async ([apiUrl, menuName]) => {
                    function normalizeName(name) {
                        return (name || '')
                            .replace(/[（]/g, '(')
                            .replace(/[）]/g, ')')
                            .replace(/\\s+/g, '')
                            .trim();
                    }
                    function getMenuName(item) {
                        const mlt = item.multiLangText;
                        if (mlt && typeof mlt === 'object') return mlt.zh_CN || mlt.zh_cn || mlt.default || '';
                        return item.name || item.menuName || item.title || item.label || '';
                    }
                    function findMenu(items, name) {
                        if (!items || !Array.isArray(items)) return null;
                        const expected = normalizeName(name);
                        for (const item of items) {
                            if (normalizeName(getMenuName(item)) === expected && item.serviceCode) return item;
                            const children = item.children || item.childMenus || item.subMenus
                                           || item.items || item.menuItems || [];
                            const found = findMenu(children, name);
                            if (found) return found;
                        }
                        return null;
                    }
                    try {
                        const resp = await fetch(apiUrl, {
                            method: 'GET',
                            headers: { 'Accept': 'application/json, text/plain, */*', 'isAjax': '1' },
                            credentials: 'include',
                        });
                        if (!resp.ok) return null;
                        const json = await resp.json();
                        const root = json.data || json;
                        const menu = findMenu(Array.isArray(root) ? root : [root], menuName);
                        return menu ? (menu.serviceCode || null) : null;
                    } catch (e) { return null; }
                }
            """, [menu_api, menu_name])

        if not service_code:
            raise RuntimeError(f"API 未找到菜单 '{menu_name}' 的 serviceCode")

        # 2. 导航到目标页面
        target_url = f"{base_url}/#/service/{service_code}"
        await page.goto(target_url, wait_until='domcontentloaded', timeout=15000)
        await page.wait_for_timeout(2000)
        await self._activate_menu_tab(menu_name, service_code=service_code)

        await self._load_matchtemplate_for_menu(menu_name, service_code)

    async def _ensure_menu_page_data_ready(self, menu_name: str) -> None:
        """菜单真正打开后，先确保页面已有可选数据。"""
        page = self.playwright_page
        try:
            await self._wait_for_loading_done(max_wait_ms=8000)
        except Exception:
            pass
        await page.wait_for_timeout(800)

        if await self._page_has_selectable_data():
            return

        clicked = await self._click_menu_primary_query_icon()
        if clicked:
            try:
                await self._wait_for_loading_done(max_wait_ms=8000)
            except Exception:
                pass
            await page.wait_for_timeout(1500)
            if await self._page_has_selectable_data():
                return

        screenshot_path = await self._capture_debug_screenshot(f"menu-data-missing-{menu_name}")
        raise RuntimeError(
            f"菜单 '{menu_name}' 打开后未检测到可选数据，且未能通过页面查询放大镜加载数据；已截图: {screenshot_path}"
        )

    async def _page_has_selectable_data(self) -> bool:
        """判断页面是否已有可供后续步骤选择的数据。"""
        visible_rows = await self._count_visible_rows(limit=50)
        if visible_rows > 0:
            return True

        page = self.playwright_page
        try:
            return bool(await page.evaluate(
                """() => {
                    const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                    const textOf = (el) => ((el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim());
                    const candidates = Array.from(document.querySelectorAll(
                        '.wui-tree li, .ant-tree-treenode, [role="treeitem"], .ztree li'
                    )).filter(visible);
                    return candidates.some((node) => textOf(node));
                }"""
            ))
        except Exception:
            return False

    async def _click_menu_primary_query_icon(self) -> bool:
        """点击业务页面查询放大镜，触发数据加载。"""
        page = self.playwright_page

        selector_groups = [
            [
                'button:has-text("查询")',
                '[role="button"]:has-text("查询")',
                'button:has-text("搜索")',
                '[role="button"]:has-text("搜索")',
            ],
            [
                'button:has(i[class*="search"])',
                'button:has(span[class*="search"])',
                '[role="button"]:has(i[class*="search"])',
                '[role="button"]:has(span[class*="search"])',
                'button:has(i[class*="icon-search"])',
                '[role="button"]:has(i[class*="icon-search"])',
                'button:has([class*="search"])',
                '[role="button"]:has([class*="search"])',
            ],
        ]

        for selectors in selector_groups:
            for selector in selectors:
                try:
                    locator = page.locator(selector).first
                    if not await locator.is_visible(timeout=400):
                        continue
                    await self._click_locator_with_fallback(locator)
                    await page.wait_for_timeout(1000)
                    return True
                except Exception:
                    continue

        try:
            clicked = await page.evaluate(
                """() => {
                    const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                    const textOf = (el) => ((el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim());
                    const isButtonish = (el) => {
                        if (!visible(el)) return false;
                        const tag = (el.tagName || '').toLowerCase();
                        const role = (el.getAttribute && el.getAttribute('role')) || '';
                        return tag === 'button' || role === 'button' || !!el.onclick || /button|btn/i.test(el.className || '');
                    };
                    const rectOf = (el) => el.getBoundingClientRect();
                    const refs = Array.from(document.querySelectorAll('button, [role="button"], a, span, div'))
                        .filter(visible)
                        .filter((el) => ['重置', '更多'].includes(textOf(el)));
                    const candidates = Array.from(document.querySelectorAll('button, [role="button"], a, span, div'))
                        .filter(isButtonish)
                        .map((el) => ({ el, rect: rectOf(el), text: textOf(el) }))
                        .filter(({ rect, text }) => rect.width > 20 && rect.height > 20 && rect.width < 80 && rect.height < 80 && text.length <= 4);

                    let best = null;
                    for (const ref of refs) {
                        const refRect = rectOf(ref);
                        for (const candidate of candidates) {
                            const { rect } = candidate;
                            const sameRow = Math.abs(rect.top - refRect.top) < 40 || Math.abs(rect.bottom - refRect.bottom) < 40;
                            const leftOfRef = rect.right <= refRect.left + 24;
                            if (!sameRow || !leftOfRef) continue;
                            const score = (refRect.left - rect.right) + Math.abs(refRect.top - rect.top);
                            if (!best || score < best.score) {
                                best = { score, el: candidate.el };
                            }
                        }
                    }

                    if (!best || !best.el) return false;
                    best.el.click();
                    return true;
                }"""
            )
            if clicked:
                await page.wait_for_timeout(1000)
                return True
        except Exception:
            pass

        return False

    async def _fetch_matching_template_payload(self, service_code: str, code: str) -> Optional[dict]:
        """通过当前页面上下文抓取 matchingTemplate 原始 JSON。"""
        if not service_code or not code:
            return None

        page = self.playwright_page
        base_url = self.env_config['base_url'].rstrip('/')
        template_api = f"{base_url}/yondif-ams-be/ytemplate/assign/matchingTemplate?serviceCode={service_code}"

        return await page.evaluate("""
            async ([apiUrl, serviceCode, code]) => {
                try {
                    const xsrfMatch = document.cookie.match(/XSRF-TOKEN=([^;]+)/);
                    const xsrfToken = xsrfMatch ? decodeURIComponent(xsrfMatch[1]) : '';
                    const resp = await fetch(apiUrl, {
                        method: 'POST',
                        headers: {
                            'Accept': 'application/json, text/plain, */*',
                            'Content-Type': 'application/json;charset=UTF-8',
                            'X-XSRF-TOKEN': xsrfToken,
                            'X-Requested-With': 'XMLHttpRequest',
                            'isYdf': 'YDF',
                        },
                        credentials: 'include',
                        body: JSON.stringify({
                            serviceCode, code, transtypeCode: '', businessStep: '', type: 'pc'
                        }),
                    });
                    if (!resp.ok) return null;
                    return await resp.json();
                } catch (e) {
                    return null;
                }
            }
        """, [template_api, service_code, code])

    async def _load_matchtemplate_profile(
        self,
        *,
        service_code: str,
        code: str,
        slot: str,
        announce_name: str,
    ) -> Optional[dict]:
        """抓取并归一化某个 code 对应的模板画像。"""
        payload = await self._fetch_matching_template_payload(service_code, code)
        if not payload:
            print(f"  {announce_name}模板加载失败: code={code}")
            return None

        smart_page = self._ensure_smart_page()
        if smart_page is not None:
            smart_page.ingest_payload(
                payload,
                source=f"matchingTemplate:{announce_name}",
                url=f"matchingTemplate://{service_code}/{code}",
            )

        profile = build_matchtemplate_profile(payload)
        profile['__service_code__'] = service_code
        profile['__code__'] = code

        fields = profile.get('formItems', [])
        buttons = profile.get('buttons', [])
        dependencies = profile.get('dependencies', [])

        if slot == 'root':
            self._page_template = profile
            self._page_profile = profile
        else:
            if self._page_template is None:
                self._page_template = {}
            self._page_template[slot] = profile
            if self._page_profile is None:
                self._page_profile = self._page_template
            self._page_profile[slot] = profile

        dynamic_forms = (self._page_template or {}).setdefault('dynamicForms', {})
        dynamic_forms[code] = profile
        if self._page_profile is not None:
            self._page_profile.setdefault('dynamicForms', {})[code] = profile

        if fields:
            print(f"  {announce_name}模板加载完成: {len(fields)} 个字段, {len(buttons)} 个按钮, {len(dependencies)} 条依赖 (code={code})")
        else:
            print(f"  {announce_name}模板加载完成: 未找到表单字段 (code={code})")
        return profile

    async def _load_matchtemplate_for_menu(self, menu_name: str, service_code: str) -> None:
        """菜单进入后加载列表模板，并预加载详情模板。"""
        self._reset_matchtemplate_context()
        self._current_service_code = service_code
        self._current_detail_code = self._resolve_detail_code(menu_name)

        root_code = service_code.replace('global00_-1_', '')
        root_profile = await self._load_matchtemplate_profile(
            service_code=service_code,
            code=root_code,
            slot='root',
            announce_name='列表',
        )
        if root_profile is None:
            self._page_template = None
            self._page_profile = None
            return

        if self._current_detail_code:
            await self._load_matchtemplate_profile(
                service_code=service_code,
                code=self._current_detail_code,
                slot='detailForm',
                announce_name='详情',
            )
        await self._try_sync_smart_page()

    async def _discover_visible_page_codes(self) -> list[str]:
        """从可见 iframe / modal 中提取可能的新页面 code。"""
        page = self.playwright_page
        raw_codes = await page.evaluate(
            """() => {
                const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                const codes = new Set();
                const selectors = ['iframe', '.yy-modal-holder', '[id]', '[fieldid]'];
                for (const selector of selectors) {
                    for (const node of document.querySelectorAll(selector)) {
                        if (!visible(node)) continue;
                        const values = [
                            node.getAttribute && node.getAttribute('id'),
                            node.getAttribute && node.getAttribute('fieldid'),
                            node.getAttribute && node.getAttribute('name'),
                            node.getAttribute && node.getAttribute('src'),
                        ];
                        for (const value of values) {
                            const text = String(value || '');
                            const codeMatch = text.match(/([0-9A-Za-z]+_-1_[0-9A-Za-z_]+)/);
                            if (codeMatch) codes.add(codeMatch[1]);
                            const svcMatch = text.match(/service\/([0-9A-Za-z_-]+)/);
                            if (svcMatch) codes.add(svcMatch[1]);
                        }
                    }
                }
                return Array.from(codes);
            }"""
        )
        return list(dict.fromkeys(raw_codes or []))

    async def _refresh_matchtemplate_for_current_page(self) -> None:
        """每次新页面/新弹窗出现时，默认尝试刷新 matchingTemplate。"""
        service_code = self._current_service_code
        if not service_code:
            return

        candidates: list[tuple[str, str, str]] = []
        if self._current_detail_code:
            candidates.append((self._current_detail_code, 'detailForm', '详情'))

        for code in await self._discover_visible_page_codes():
            slot = 'detailForm' if code == self._current_detail_code else 'activeForm'
            announce = '详情' if code == self._current_detail_code else '动态'
            candidates.append((code, slot, announce))

        seen: set[str] = set()
        for code, slot, announce in candidates:
            normalized = str(code or '').strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            await self._load_matchtemplate_profile(
                service_code=service_code,
                code=normalized,
                slot=slot,
                announce_name=announce,
            )

    def _reset_matchtemplate_context(self) -> None:
        """清理旧页面残留的模板画像和动态缓存。"""
        self._page_template = None
        self._page_profile = None
        self._current_service_code = None
        self._current_detail_code = None

    def _resolve_detail_code(self, menu_name: str) -> Optional[str]:
        """从业务模板配置中获取 detail_code。"""
        for biz_id, template in self.business_types.items():
            menu_config = template.get('menu', {})
            if menu_config.get('name') == menu_name:
                return template.get('detail_code')
        return None

    def _get_page_profile(self, detail: bool = False) -> Optional[dict]:
        """获取当前列表页或详情页画像。"""
        if not self._page_template:
            return None

        if detail:
            active_form = (self._page_template.get('activeForm') or {})
            if active_form:
                return active_form
            detail_form = (self._page_template.get('detailForm') or {})
            return detail_form or self._page_template

        active_form = (self._page_template.get('activeForm') or {})
        if active_form:
            return active_form
        return self._page_template

    def _iter_page_profiles(self, detail: bool = False) -> list[dict]:
        """枚举当前可用于字段/动作匹配的画像候选。"""
        if not self._page_template:
            return []

        candidates: list[dict] = []
        seen: set[int] = set()

        def push(profile: Optional[dict]) -> None:
            if not isinstance(profile, dict) or not profile:
                return
            marker = id(profile)
            if marker in seen:
                return
            seen.add(marker)
            candidates.append(profile)

        if detail:
            push(self._page_template.get('activeForm'))
            push(self._page_template.get('detailForm'))
            dynamic_forms = self._page_template.get('dynamicForms') or {}
            for profile in dynamic_forms.values():
                push(profile)
            push(self._page_template)
            return candidates

        push(self._page_template.get('activeForm'))
        push(self._page_template)
        dynamic_forms = self._page_template.get('dynamicForms') or {}
        for profile in dynamic_forms.values():
            push(profile)
        return candidates

    def _require_matchtemplate_profile(
        self,
        *,
        detail: bool = False,
        business_type: Optional[str] = None,
    ) -> dict:
        """模板驱动主链路必须先拿到 matchingTemplate 画像，避免退回无模板探索。"""
        profile = self._get_page_profile(detail=detail)
        if profile:
            return profile

        scope = '详情页' if detail else '当前页面'
        business_label = business_type or '当前业务'
        raise RuntimeError(
            f"{business_label} 未加载到 {scope} 的 matchingTemplate 画像，已停止执行以避免无模板盲猜。"
        )

    def _get_field_profile(self, aliases: list[str], detail: bool = False) -> Optional[dict]:
        """按多个别名匹配字段画像。"""
        for page_profile in self._iter_page_profiles(detail=detail):
            profile = get_field_profile(page_profile, *aliases)
            if profile:
                return profile
        return None

    def _get_action_profile(self, aliases: list[str], detail: bool = False) -> Optional[dict]:
        """按多个候选文案/编码匹配动作画像。"""
        for page_profile in self._iter_page_profiles(detail=detail):
            profile = get_action_profile(page_profile, *aliases)
            if profile:
                return profile
        return None

    def _is_profile_derived_or_locked(self, aliases: list[str], detail: bool = False) -> bool:
        """字段是否由其他字段回填或已锁定。"""
        field_profile = self._get_field_profile(aliases, detail=detail)
        if not field_profile:
            return False

        if field_profile.get('locked'):
            return True

        return bool(field_profile.get('incomingDependencies'))

    async def _click_locator_with_fallback(self, locator):
        """优先正常点击，失败后回退强制点击和 JS 点击。"""
        try:
            await locator.click(timeout=5000)
            return
        except Exception:
            pass

        try:
            await locator.click(timeout=5000, force=True)
            return
        except Exception:
            pass

        handle = await locator.element_handle()
        if not handle:
            raise RuntimeError("点击失败：未找到元素句柄")

        await handle.evaluate(
            """(el) => {
                el.scrollIntoView({ block: 'center', inline: 'center' });
                el.click();
            }"""
        )

    async def _activate_menu_tab(self, menu_name: str, service_code: Optional[str] = None):
        """部分菜单会先打开 tab，但默认仍停留在工作台；这里显式激活目标 tab。"""
        page = self.playwright_page

        if service_code:
            direct_tab = page.locator(f'[fieldid="{service_code}-tabs-area"]').first
            try:
                if await direct_tab.is_visible(timeout=2000):
                    await self._click_locator_with_fallback(direct_tab)
                    await page.wait_for_timeout(3000)
                    return
            except Exception:
                pass

        tabs = page.locator('[fieldid$="-tabs-area"]')
        try:
            count = await tabs.count()
        except Exception:
            count = 0

        for index in range(count):
            tab = tabs.nth(index)
            try:
                if not await tab.is_visible(timeout=500):
                    continue
                text = (await tab.inner_text()).strip()
                if self._menu_names_match(menu_name, text) or self._normalize_menu_text(menu_name) in self._normalize_menu_text(text):
                    await self._click_locator_with_fallback(tab)
                    await page.wait_for_timeout(3000)
                    return
            except Exception:
                continue

    async def _get_menu_search_box(self):
        """获取菜单搜索输入框，优先使用稳定 fieldid。"""
        page = self.playwright_page
        candidates = [
            page.locator('[fieldid="workbench_smallsidebar_search_input_input"] input').first,
            page.locator('input[fieldid="workbench_smallsidebar_search_input_input"]').first,
            page.locator('[fieldid="workbench_smallsidebar_search_input_input"]').first,
            page.locator('[fieldid="workbench_smallsidebar_search_input"]').first,
            page.locator('[fieldid="workbench_smallsidebar_search_input"] input').first,
            page.locator('input[placeholder="服务名称"]').last,
            page.locator('input[title="服务名称"]').first,
        ]

        last_error = None
        for locator in candidates:
            try:
                await locator.wait_for(state='visible', timeout=3000)
                return locator
            except Exception as exc:
                last_error = exc
                continue

        raise RuntimeError(f"未找到菜单搜索输入框: {last_error}")

    def _get_menu_search_triggers(self):
        """获取菜单搜索入口候选。"""
        page = self.playwright_page
        return [
            page.get_by_role("button", name=re.compile("搜索")).first,
            page.locator(".wui-icon").first,
        ]

    async def _is_menu_active(self, menu_name: str) -> bool:
        """通过活动 tab 判断当前页面是否已经进入目标菜单。"""
        page = self.playwright_page
        tabs = page.locator('[fieldid$="-tabs-area"]')
        try:
            count = await tabs.count()
        except Exception:
            count = 0

        for index in range(count):
            tab = tabs.nth(index)
            try:
                if not await tab.is_visible(timeout=300):
                    continue
                text = (await tab.inner_text()).strip()
                class_name = await tab.get_attribute('class') or ''
            except Exception:
                continue
            is_active = 'active' in class_name.lower() or 'selected' in class_name.lower()
            if is_active and self._menu_names_match(menu_name, text):
                return True

        return False

    async def _infer_current_service_code(self, menu_name: str) -> Optional[str]:
        """从当前 URL 或已激活的菜单 tab 推断 serviceCode。"""
        page = self.playwright_page
        current_url = page.url or ''
        url_match = re.search(r'#/service/([0-9A-Za-z_-]+)', current_url)
        if url_match:
            return url_match.group(1)

        tabs = page.locator('[fieldid$="-tabs-area"]')
        try:
            count = await tabs.count()
        except Exception:
            count = 0

        for index in range(count):
            tab = tabs.nth(index)
            try:
                if not await tab.is_visible(timeout=300):
                    continue
                text = (await tab.inner_text()).strip()
                fieldid = await tab.get_attribute('fieldid') or ''
                class_name = await tab.get_attribute('class') or ''
            except Exception:
                continue

            is_active = 'active' in class_name.lower() or 'selected' in class_name.lower()
            if not is_active or not self._menu_names_match(menu_name, text):
                continue

            fieldid_match = re.match(r'([0-9A-Za-z_-]+)-tabs-area$', fieldid)
            if fieldid_match:
                return fieldid_match.group(1)

        return None

    def _get_business_menu_target(self, template: dict) -> str:
        menu_config = template.get('menu', {})
        return menu_config.get('path') or menu_config.get('name')

    def _get_user_menu_target(self, user_config: dict) -> str:
        return user_config.get('default_menu_path') or user_config.get('default_menu')

    def _normalize_menu_text(self, text: str) -> str:
        return re.sub(r'\s+', '', str(text or '').replace('（', '(').replace('）', ')')).strip()

    def _menu_names_match(self, expected: str, actual: str) -> bool:
        normalized_expected = self._normalize_menu_text(expected)
        normalized_actual = self._normalize_menu_text(actual)
        return bool(normalized_expected) and normalized_expected == normalized_actual

    def _normalize_menu_path(self, menu_target: str) -> list[str]:
        if not menu_target:
            raise ValueError('缺少菜单配置')

        normalized = str(menu_target)
        for separator in ['>>', '->', '＞', '>']:
            normalized = normalized.replace(separator, '>>')

        nodes = [node.strip() for node in normalized.split('>>') if node.strip()]
        if not nodes:
            raise ValueError(f'无效菜单配置: {menu_target}')

        return nodes

    def _build_create_task(self, template: dict, elements: dict) -> str:
        """构建录入任务描述"""
        task_lines = [
            f"录入 {template['display_name']} 业务:",
            f"1. 点击菜单 '{template['menu']['name']}'"
        ]

        if template.get('select', {}).get('required'):
            condition = template['select']['default_condition']
            task_lines.append(
                f"2. 在列表中找到并点击资金性质编码为 '{condition['资金性质编码']}' 的行"
            )

        entry_button = template['entry']['button']['name']
        task_lines.append(f"3. 点击 '{entry_button}' 按钮")

        step_num = 4
        for element in template['elements']:
            value = elements.get(element['name']) or element.get('default_value')
            if value:
                if value == 'current_month':
                    value = datetime.now().strftime('%Y-%m')
                task_lines.append(
                    f"{step_num}. 在 '{element['name']}' 输入框填入 '{value}'"
                )
                step_num += 1

        save_button = template['actions']['save']['button_name']
        submit_button = template['actions']['submit']['button_name']
        task_lines.append(f"{step_num}. 点击 '{save_button}' 按钮")
        task_lines.append(f"{step_num+1}. 点击 '{submit_button}' 按钮")
        task_lines.append(f"{step_num+2}. 等待提交成功提示，记录凭证编号")

        return "\n".join(task_lines)

    def _supports_template_driven_form(self, template: dict) -> bool:
        """判断模板是否可走通用确定性表单引擎。"""
        elements = template.get('elements', [])
        if not elements:
            return False

        supported_types = {'text', 'number', 'textarea', 'select', 'tree_select', 'date', 'month'}
        for element in elements:
            if not element.get('data_field'):
                return False
            if element.get('input_type', 'text') not in supported_types:
                return False

        return 'save' in template.get('actions', {})

    def _build_approve_task(
        self,
        user_config: dict,
        data_ref: dict,
        action: str
    ) -> str:
        """构建审核任务描述"""
        action_text = '审核通过' if action == 'approve' else '驳回'

        task_lines = [
            f"审核{action_text}业务:",
            f"1. 点击菜单 '{user_config['default_menu']}'"
        ]

        if data_ref.get('created_by'):
            task_lines.append(
                f"2. 在列表中找到申请人 '{data_ref['created_by']}' 提交的数据"
            )
        elif data_ref.get('data_id'):
            task_lines.append(
                f"2. 在列表中找到凭证编号 '{data_ref['data_id']}' 的数据"
            )
        else:
            task_lines.append(
                f"2. 在列表中点击第一条待审核数据"
            )

        task_lines.append(f"3. 点击该数据进入详情页")
        task_lines.append(f"4. 点击 '{action_text}' 按钮")

        if action == 'reject':
            task_lines.append(f"5. 填写驳回原因: 数据有误")

        task_lines.append(f"{'6' if action == 'reject' else '5'}. 确认操作成功")

        return "\n".join(task_lines)

    def _extract_data_id(self, result) -> Optional[str]:
        """从结果中提取数据ID"""
        if hasattr(result, 'final_result'):
            text = str(result.final_result)

            patterns = [
                r'凭证编号[：:]\s*([A-Z0-9-]+)',
                r'编号[：:]\s*([A-Z0-9-]+)',
                r'单号[：:]\s*([A-Z0-9-]+)',
                r'PAY-\d+-\d+',
                r'[A-Z]+-\d{8}-\d+'
            ]

            for pattern in patterns:
                match = re.search(pattern, text)
                if match:
                    return match.group(1) if '(' in pattern else match.group(0)

        return None

    async def _create_payment_transfer(self, template: dict, elements: dict) -> dict:
        """使用确定性 Playwright 逻辑录入普通转账。"""
        page = self.playwright_page
        await self._open_menu_with_fallback(self._get_business_menu_target(template))
        await self._dismiss_transient_ui()

        fund_code = str(
            template.get('select', {})
            .get('default_condition', {})
            .get('资金性质编码', '111')
        )
        await self._select_payment_fund_row(fund_code)
        await self._open_dropdown_entry(template['entry']['button']['name'])

        modal = await self._wait_for_active_modal()

        await self._handle_popup_or_dropdown_select(
            modal,
            ['payeeAcctName_input'],
            elements.get('收款人名称'),
            fallback_first=True,
        )
        if not self._is_profile_derived_or_locked(
            ['mb_form_1_payeeAcctBankName_input', 'mb_form_1_payeeAcctBankName', 'payeeAcctBankName'],
            detail=True,
        ):
            await self._handle_popup_or_dropdown_select(
                modal,
                ['mb_form_1_payeeAcctBankName_input'],
                None,
                fallback_first=True,
            )
        summary_value = (
            elements.get('摘要')
            or elements.get('申请摘要')
            or elements.get('用途')
            or DEFAULT_EDITABLE_REQUIRED_TEXT
        )
        if summary_value:
            await self._fill_select_search_value(
                modal,
                ['useDesSelect_input'],
                str(summary_value),
                required=False,
            )
        else:
            await self._handle_popup_or_dropdown_select(
                modal,
                ['useDesSelect_input'],
                None,
                fallback_first=True,
            )
        await self._handle_popup_or_dropdown_select(
            modal,
            ['mb_form_1_fundTraobjTypeCode_input'],
            None,
            fallback_first=True,
        )
        await self._handle_popup_or_dropdown_select(
            modal,
            ['mb_form_1_internalDepCode_input'],
            None,
            fallback_first=True,
        )

        payee_account = elements.get('收款人账号')
        if payee_account or not self._is_profile_derived_or_locked(
            ['mb_form_1_payeeAcctNo', 'payeeAcctNo'],
            detail=True,
        ):
            await self._fill_field_value(
                modal,
                ['mb_form_1_payeeAcctNo', 'payeeAcctNo'],
                str(payee_account or ''),
                required=bool(payee_account),
            )
        await self._fill_field_value(
            modal,
            ['mb_form_1_payAppAmt', 'payAppAmt'],
            str(elements.get('金额', '')),
        )

        if summary_value:
            await self._fill_field_value(
                modal,
                [
                    'useDesSelect_input_search_input',
                    'useDesSelect_input',
                    'mb_form_1_useDes',
                    'useDes',
                    'paySummary',
                    'summary',
                    'memo',
                    'remark',
                ],
                str(summary_value),
                required=False,
            )

        await self._click_button_by_text(['保存'], scope=modal)
        await page.wait_for_timeout(2000)

        save_messages = await self._collect_messages()
        save_failed = any(word in msg for msg in save_messages for word in ['失败', '错误', '必填'])
        if save_failed:
            return {
                'success': False,
                'business_type': '普通转账',
                'elements': elements,
                'error': '保存失败: ' + ' | '.join(save_messages),
            }

        await self._click_button_by_text(['提交', '报送'], scope=modal)
        await page.wait_for_timeout(1500)
        await self._confirm_if_needed()
        await page.wait_for_timeout(3000)

        messages = await self._collect_messages()
        final_text = ' | '.join(messages)
        data_id = self._extract_data_id_from_text(final_text)

        submit_failed = any(word in msg for msg in messages for word in ['失败', '错误'])
        return {
            'success': not submit_failed,
            'data_id': data_id,
            'business_type': '普通转账',
            'elements': elements,
            'message': final_text,
            'error': None if not submit_failed else final_text or '提交失败',
        }

    async def _create_template_driven_business(
        self,
        business_type: str,
        template: dict,
        elements: dict,
    ) -> dict:
        """使用通用表单引擎录入模板驱动业务。"""
        menu_target = self._get_business_menu_target(template)

        try:
            await self._open_business_menu(template)
        except Exception:
            await self._open_menu_with_fallback(menu_target)

        await self._dismiss_transient_ui()
        await self._open_entry_for_template(template)
        modal = await self._wait_for_active_modal()
        self._require_matchtemplate_profile(detail=True, business_type=business_type)

        blueprint = build_form_blueprint(
            business_type,
            template,
            page_template=self._page_template,
        )
        engine = GenericFormEngine(self.playwright_page, modal, blueprint)
        engine_result = await engine.fill_and_save(elements)

        messages = await self._collect_messages()
        message_text = ' | '.join(messages)
        failed = any(word in msg for msg in messages for word in ['失败', '错误', '必填'])

        return {
            'success': engine_result.get('success', False) and not failed,
            'business_type': business_type,
            'elements': elements,
            'message': message_text,
            'data_id': self._extract_data_id_from_text(message_text),
            'error': None if engine_result.get('success', False) and not failed else message_text or '保存失败',
            'engine': 'template_driven',
        }

    async def _create_secondary_project(self, template: dict, elements: dict) -> dict:
        """二级项目(财政) 专项流程：新增 -> 选一级项目 -> 多页签填写 -> 保存。"""
        menu_target = self._get_business_menu_target(template)

        try:
            await self._open_business_menu(template)
        except Exception:
            await self._open_menu_with_fallback(menu_target)

        await self._dismiss_transient_ui()
        await self._apply_preconditions(template)

        if not await self._open_entry_for_template(template):
            raise RuntimeError('未找到二级项目新增入口')

        await self._select_secondary_parent_project(template)
        modal = await self._wait_for_active_modal()
        self._require_matchtemplate_profile(detail=True, business_type='二级项目(财政)')

        merged_elements = self._build_secondary_project_defaults(template, elements)
        blueprint = build_form_blueprint(
            '二级项目(财政)',
            template,
            page_template=self._page_template,
        )
        engine = GenericFormEngine(self.playwright_page, modal, blueprint)
        engine_result = await engine.fill_and_save(merged_elements)

        messages = await self._collect_messages()
        message_text = ' | '.join(messages)
        failed = any(word in msg for msg in messages for word in ['失败', '错误', '必填'])

        return {
            'success': engine_result.get('success', False) and not failed,
            'business_type': '二级项目(财政)',
            'elements': merged_elements,
            'message': message_text,
            'data_id': self._extract_data_id_from_text(message_text),
            'error': None if engine_result.get('success', False) and not failed else message_text or '保存失败',
            'engine': 'secondary_project',
        }

    def _build_secondary_project_defaults(self, template: dict, overrides: dict) -> dict:
        values = dict(overrides)
        default_values = {
            '项目名称': 'AI测试项目',
            '项目总额': 10000,
            '设立年度': '2026',
            '项目起始年度': '2026',
            '存续状态': '经常性',
            '负责人电话': '13800138000',
            '是否政策兑现': '否',
            '项目类型': '其他运转类',
            '项目主要内容': 'AI自动化测试生成的二级项目示例，覆盖基础信息、绩效目标与评审说明。',
            '绩效目标': '完成 AI 测试项目建设并按计划形成可复用自动化资产。',
            '职能职责': 'first',
            '编报模板': 'first',
            '资金管理处室': 'first',
        }

        for element in template.get('elements', []):
            name = element.get('name')
            if name and name not in values and name in default_values:
                values[name] = default_values[name]

        return values

    async def _create_other_appropriation_unit(self, template: dict, elements: dict) -> dict:
        """单位其他拨款申请录入专项流程。"""
        menu_target = self._get_business_menu_target(template)

        try:
            await self._open_business_menu(template)
        except Exception:
            await self._open_menu_with_fallback(menu_target)

        await self._dismiss_transient_ui()
        entry_fieldid = ((template.get('entry') or {}).get('button') or {}).get('fieldid', '')
        entry = self.playwright_page.locator(f'[fieldid="{entry_fieldid}"]').first
        if not entry_fieldid or not await entry.is_visible(timeout=5000):
            raise RuntimeError('未找到其他拨款录入（单位）入口')
        await self._click_locator_with_fallback(entry)
        await self.playwright_page.wait_for_timeout(3500)

        modal = await self._wait_for_active_modal()
        values = self._build_other_appropriation_defaults(template, elements)

        await self._close_extra_modals(keep=1)
        await self._select_tree_modal_value(
            '202308071113447311250917753960',
            exact_code=str(values['预算单位']),
            expand_codes=['049'],
        )
        await self._select_tree_modal_first_leaf('fundTypeInp')
        await self._select_tree_modal_first_leaf('expFuncInp')
        await self._fill_field_value(modal, ['SQJE'], str(values['申请金额']))
        await self._fill_field_value(modal, ['useDesSelect_input_search_input', 'useDesSelect'], str(values['用途']))
        await self._select_tree_modal_first_leaf('202507011039287465536932160031')
        await self._select_iframe_popup_first_row('payeeAcctName')
        await self._select_popup_table_first_row('202308071348105602976052491644')

        await self._wait_for_loading_done()
        save_button = (template.get('actions', {}).get('save', {}) or {}).get('button_name', '保存')
        await self._click_button_by_text([save_button], scope=modal)
        await self.playwright_page.wait_for_timeout(3000)

        messages = await self._collect_messages()
        message_text = ' | '.join(messages)
        failed = any(word in msg for msg in messages for word in ['失败', '错误', '必填', '不能为空', '未通过'])

        return {
            'success': not failed,
            'business_type': '其他拨款申请录入(单位)',
            'elements': values,
            'message': message_text,
            'data_id': self._extract_data_id_from_text(message_text),
            'error': None if not failed else message_text or '保存失败',
            'engine': 'other_appropriation_unit',
        }

    def _build_other_appropriation_defaults(self, template: dict, overrides: dict) -> dict:
        values = dict(overrides)
        default_values = {
            '预算单位': '049002',
            '申请金额': 100,
            '用途': 'AI测试拨款用途',
        }
        if '金额' in values and '申请金额' not in values:
            values['申请金额'] = values['金额']

        for element in template.get('elements', []):
            name = element.get('name')
            if name and name not in values and name in default_values:
                values[name] = default_values[name]

        return values

    async def _open_business_menu(self, template: dict) -> None:
        """按约定优先走 UI 打开菜单，API 仅作为最后回退。"""
        menu_target = self._get_business_menu_target(template)
        leaf_menu = self._normalize_menu_path(menu_target)[-1]
        service_code = (template.get('service_code') or '').strip()

        try:
            await self._open_menu_with_fallback(menu_target)
            if await self._is_menu_active(leaf_menu):
                return
        except Exception:
            if not service_code:
                raise

        if service_code:
            await self._open_menu_by_api(leaf_menu, service_code=service_code)
            return

        await self._open_menu_with_fallback(menu_target)

    async def _apply_preconditions(self, template: dict) -> None:
        """执行进入录入前的页面前置条件。"""
        for rule in template.get('preconditions', []):
            rule_type = (rule.get('type') or '').strip()
            if rule_type == 'popup_select':
                success = await self._apply_popup_select_precondition(rule)
            elif rule_type == 'page_tree_select':
                success = await self._apply_page_tree_select_precondition(rule)
            else:
                success = False
            if not success:
                label = rule.get('label') or rule.get('value') or rule_type
                raise RuntimeError(f'前置条件未满足: {label}')

    async def _apply_popup_select_precondition(self, rule: dict) -> bool:
        """在列表页通过参照/下拉选择前置条件。"""
        value = str(rule.get('value') or '').strip()
        search_term = str(rule.get('search_term') or value).strip()
        label = str(rule.get('label') or '').strip()
        aliases = self._expand_field_aliases(rule.get('aliases', []))

        if label:
            aliases.extend(await self._discover_field_aliases_by_label(label))
            aliases = self._expand_field_aliases(aliases)

        if aliases and await self._handle_popup_or_dropdown_select(
            self.playwright_page,
            aliases,
            value=value,
            fallback_first=False,
        ):
            return True

        return await self._select_popup_value_via_icon(aliases, label=label, value=value, search_term=search_term)

    async def _apply_page_tree_select_precondition(self, rule: dict) -> bool:
        """在列表页左侧树上选择节点。"""
        page = self.playwright_page
        value = str(rule.get('value') or '').strip()
        parent_code = str(rule.get('parent_code') or '').strip()
        search_term = str(rule.get('search_term') or value).strip()
        aliases = self._expand_field_aliases(rule.get('aliases', []))

        search_input = await self._find_visible_input(page, aliases)
        if search_input is not None and search_term:
            try:
                await search_input.click(force=True, timeout=2000)
                await search_input.fill('')
                await search_input.type(search_term, delay=50)
                await page.wait_for_timeout(1500)
            except Exception:
                pass

        target = await self._find_page_tree_node(value)
        if target is None and parent_code:
            parent = await self._find_page_tree_node(parent_code)
            if parent is not None:
                await self._click_locator_with_fallback(parent)
                await page.wait_for_timeout(800)
                target = await self._find_page_tree_node(value)

        if target is None:
            return False

        await self._click_locator_with_fallback(target)
        await page.wait_for_timeout(1200)
        return True

    async def _find_page_tree_node(self, text: str):
        """在页面树控件中查找节点。"""
        if not text:
            return None

        page = self.playwright_page
        selectors = [
            '[fieldid^="tree_top_tree_content_"]',
            '[fieldid^="tree_top_tree_title_"]',
            '[fieldid^="tree_top_tree_title_"]',
            '[fieldid^="tree_top_option_"]',
            '.wui-tree-title:visible',
            '.wui-tree-node-content-wrapper:visible',
        ]

        exact_candidate = None

        for selector in selectors:
            nodes = page.locator(selector)
            try:
                count = await nodes.count()
            except Exception:
                count = 0

            for index in range(count):
                node = nodes.nth(index)
                try:
                    if not await node.is_visible(timeout=200):
                        continue
                    content = (await node.text_content() or '').strip()
                    fieldid = await node.get_attribute('fieldid') or ''
                except Exception:
                    continue
                normalized = content.replace('\n', ' ').strip()
                if fieldid.endswith(f'_{text}') or normalized == text or normalized.startswith(f'{text} '):
                    return node
                if exact_candidate is None and text in normalized:
                    exact_candidate = node

        if exact_candidate is not None:
            return exact_candidate

        for selector in selectors:
            nodes = page.locator(selector)
            try:
                count = await nodes.count()
            except Exception:
                count = 0

            for index in range(count):
                node = nodes.nth(index)
                try:
                    if not await node.is_visible(timeout=200):
                        continue
                    content = (await node.text_content() or '').strip()
                except Exception:
                    continue
                if text in content:
                    return node

        return None

    def _expand_field_aliases(self, aliases: list[str]) -> list[str]:
        expanded: list[str] = []
        seen: set[str] = set()

        for alias in aliases:
            text = str(alias or '').strip()
            if not text:
                continue

            candidates = [text]
            if text.endswith('_search_input'):
                candidates.append(text[:-13])
            if text.endswith('_input'):
                candidates.append(text[:-6])
            if not text.endswith('_input'):
                candidates.append(f'{text}_input')
            if not text.endswith('_search_input'):
                candidates.append(f'{text}_search_input')

            for candidate in candidates:
                if candidate and candidate not in seen:
                    expanded.append(candidate)
                    seen.add(candidate)

        return expanded

    def _resolve_base_fieldid(self, aliases: list[str]) -> str:
        """把运行时别名收敛成字段基础键。"""
        for alias in self._expand_field_aliases(aliases):
            base_alias = str(alias or '').strip()
            if not base_alias:
                continue

            changed = True
            while changed and base_alias:
                changed = False
                for suffix in ('_search_input', '_input_search', '_input', '_btn', '_search'):
                    if base_alias.endswith(suffix):
                        base_alias = base_alias[: -len(suffix)]
                        changed = True
                        break

            if base_alias:
                return base_alias
        return ''

    async def _discover_field_aliases_by_label(self, label: str) -> list[str]:
        """根据页面标签文本推断相关 fieldid，减少对固定字段编码的依赖。"""
        label = (label or '').strip()
        if not label:
            return []

        raw_aliases = await self.playwright_page.evaluate(
            """(targetLabel) => {
                const normalize = (text) =>
                    (text || '')
                        .replace(/[\\s\\n\\r]+/g, '')
                        .replace(/[：:*]/g, '')
                        .trim();

                const wanted = normalize(targetLabel);
                const holders = Array.from(
                    document.querySelectorAll('label, span, div, td, th')
                );
                const found = [];

                const pushFieldId = (node) => {
                    if (!node) return;
                    const fieldid = node.getAttribute && node.getAttribute('fieldid');
                    if (fieldid) found.push(fieldid);
                };

                for (const holder of holders) {
                    const text = normalize(holder.textContent || '');
                    if (!text || (!text.includes(wanted) && !wanted.includes(text))) {
                        continue;
                    }

                    const containers = [
                        holder.closest('.wui-form-item'),
                        holder.closest('[class*="form-item"]'),
                        holder.closest('[class*="formItem"]'),
                        holder.closest('td'),
                        holder.parentElement,
                    ].filter(Boolean);

                    for (const container of containers) {
                        pushFieldId(container);

                        const related = container.querySelectorAll(
                            '[fieldid], input[fieldid], textarea[fieldid], i[fieldid]'
                        );
                        related.forEach(pushFieldId);
                    }
                }

                return [...new Set(found)];
            }""",
            label,
        )

        return self._expand_field_aliases(raw_aliases or [])

    async def _select_popup_value_via_icon(
        self,
        aliases: list[str],
        *,
        label: str,
        value: str,
        search_term: str,
    ) -> bool:
        """通过字段图标打开弹窗并按值选择。"""
        page = self.playwright_page
        popup = None

        for alias in self._expand_field_aliases(aliases):
            base_alias = alias.removesuffix('_search_input').removesuffix('_input')
            icon_selectors = [
                f'i[fieldid="{alias}_btn_icon"]',
                f'i[fieldid="{base_alias}_btn_icon"]',
                f'[fieldid="{alias}_btn_icon"]',
                f'[fieldid="{base_alias}_btn_icon"]',
            ]
            for selector in icon_selectors:
                icon = page.locator(selector).first
                try:
                    if not await icon.is_visible(timeout=500):
                        continue
                    await self._click_locator_with_fallback(icon)
                    await page.wait_for_timeout(1500)
                    popup = page.locator('.yy-modal-holder:visible').last
                    if await popup.is_visible(timeout=1500):
                        break
                except Exception:
                    continue
            if popup is not None:
                break

        if popup is None and label:
            popup = await self._open_popup_by_label(label)

        if popup is None:
            return False

        if search_term:
            search_inputs = popup.locator('input[type="text"]:visible, input[type="search"]:visible')
            count = await search_inputs.count()
            for i in range(count):
                search_input = search_inputs.nth(i)
                try:
                    await search_input.click(force=True, timeout=1500)
                    await search_input.fill('')
                    await search_input.type(search_term, delay=60)
                    await page.wait_for_timeout(1800)
                    break
                except Exception:
                    continue

        row = await self._find_popup_option(popup, value or search_term, fallback_first=False)
        if row is None:
            return False

        await self._click_locator_with_fallback(row)
        await page.wait_for_timeout(800)
        await self._confirm_if_needed(scope=popup)
        await page.wait_for_timeout(1200)

        if aliases:
            input_el = await self._find_visible_input(page, aliases)
            if input_el is not None:
                try:
                    current_value = await input_el.evaluate('el => el.value || ""')
                except Exception:
                    current_value = ''
                if current_value and (value in current_value or search_term in current_value):
                    return True

        return True

    async def _open_popup_by_label(self, label: str):
        """按标签文本尝试打开字段的参照弹窗。"""
        page = self.playwright_page
        targets = [
            page.locator(f'text="{label}"'),
            page.get_by_text(label, exact=True),
        ]

        for target in targets:
            try:
                count = await target.count()
            except Exception:
                count = 0
            for i in range(count):
                label_node = target.nth(i)
                try:
                    if not await label_node.is_visible(timeout=300):
                        continue
                except Exception:
                    continue

                try:
                    container = label_node.locator(
                        'xpath=ancestor::*[contains(@class,"form-item") or contains(@class,"formItem") or self::td][1]'
                    ).first
                    icon = container.locator('i[fieldid$="_btn_icon"], [fieldid$="_btn_icon"]').first
                    if await icon.is_visible(timeout=500):
                        await self._click_locator_with_fallback(icon)
                        await page.wait_for_timeout(1500)
                        popup = page.locator('.yy-modal-holder:visible').last
                        if await popup.is_visible(timeout=1500):
                            return popup
                except Exception:
                    continue

        return None

    async def _select_secondary_parent_project(self, template: dict) -> bool:
        """在新增后的一级项目选择弹窗中按规则筛选并确认。"""
        page = self.playwright_page
        popup = page.locator('.yy-modal-holder:visible').last
        await popup.wait_for(state='visible', timeout=10000)

        from .form_auto_filler import FormAutoFiller

        filler = FormAutoFiller(page, popup)
        picker = template.get('parent_project_picker', {})
        filters = picker.get('filters', {})

        for fieldid, strategy in filters.items():
            await filler.select_dropdown_by_value(fieldid, strategy)
            await page.keyboard.press('Escape')
            await page.wait_for_timeout(300)

        rows = popup.locator('tbody tr, .wui-table-tbody tr')
        row_count = await rows.count()
        if row_count == 0:
            raise RuntimeError('一级项目选择弹窗中未找到数据行')

        target_row = rows.first
        for i in range(row_count):
            row = rows.nth(i)
            try:
                text = (await row.text_content() or '').strip()
            except Exception:
                continue
            if not text:
                continue
            if '特定目标类' in text and '008' in text:
                target_row = row
                break

        await self._activate_table_row(target_row)
        await self._confirm_if_needed(scope=popup)
        await page.wait_for_timeout(2000)
        return True

    async def _approve_payment_transfer(self, user_config: dict, data_ref: dict, action: str) -> dict:
        """使用确定性 Playwright 逻辑审核普通转账。"""
        page = self.playwright_page
        await self._open_menu_with_fallback(self._get_user_menu_target(user_config))
        await self._dismiss_transient_ui()

        match_texts = []
        if data_ref.get('data_id'):
            match_texts.append(str(data_ref['data_id']))

        elements = data_ref.get('elements') or {}
        for key in ['摘要', '金额', '收款人账号']:
            value = elements.get(key)
            if value is not None and value != '':
                match_texts.append(str(value))

        row = await self._find_table_row(match_texts)
        if row is None:
            row = await self._find_table_row([])
        if row is None:
            return {'success': False, 'action': action, 'error': '未找到待审核数据'}

        await self._activate_table_row(row)

        action_texts = ['审核', '审核通过', '通过', '同意'] if action == 'approve' else ['驳回', '退回']
        clicked = await self._click_button_by_text(action_texts)

        if not clicked:
            try:
                await row.dblclick(timeout=3000)
                await page.wait_for_timeout(1500)
            except Exception:
                pass
            clicked = await self._click_button_by_text(action_texts)

        if not clicked:
            return {'success': False, 'action': action, 'error': '未找到审核按钮'}

        await page.wait_for_timeout(1000)
        if action == 'reject':
            await self._fill_field_value(
                page.locator('body'),
                ['remark', 'memo', 'reason'],
                '数据有误，请修改',
                required=False,
            )
        await self._confirm_if_needed()
        await page.wait_for_timeout(3000)

        messages = await self._collect_messages()
        message_text = ' | '.join(messages)
        failed = any(word in msg for msg in messages for word in ['失败', '错误'])
        return {
            'success': not failed,
            'action': action,
            'message': message_text,
            'error': None if not failed else message_text or '审核失败',
        }

    async def _dismiss_transient_ui(self):
        page = self.playwright_page
        try:
            await page.keyboard.press('Escape')
            await page.wait_for_timeout(200)
            await page.evaluate('document.body && document.body.click()')
            await page.wait_for_timeout(200)
            await page.keyboard.press('Escape')
            await page.wait_for_timeout(200)
        except Exception:
            pass

    async def _wait_for_loading_done(self, max_wait_ms: int = 10000):
        for _ in range(max_wait_ms // 500):
            backdrop = self.playwright_page.locator('.wui-spin-backdrop:visible')
            if await backdrop.count() == 0:
                return True
            await self.playwright_page.wait_for_timeout(500)
        return False

    async def _select_payment_fund_row(self, fund_code: str) -> bool:
        page = self.playwright_page
        await self._wait_for_loading_done()
        await page.wait_for_timeout(1000)

        fund_input = page.locator('input[fieldid="queryFirst_fundTypeCode_input_search_input"]').first
        try:
            if await fund_input.is_visible(timeout=3000):
                await fund_input.click()
                await page.wait_for_timeout(500)

                clear_btn = page.locator('[fieldid="queryFirst_fundTypeCode_input"] .wui-select-clear').first
                try:
                    if await clear_btn.is_visible(timeout=500):
                        await clear_btn.click(force=True)
                        await page.wait_for_timeout(300)
                except Exception:
                    pass

                await fund_input.fill(fund_code)
                await page.wait_for_timeout(1200)

                dropdown = page.locator('.wui-select-dropdown:not(.wui-select-dropdown-hidden)').last
                if await dropdown.is_visible(timeout=2000):
                    opts = dropdown.locator('[aria-label]:not([aria-label=""])')
                    count = await opts.count()
                    for i in range(count):
                        opt = opts.nth(i)
                        aria = await opt.get_attribute('aria-label') or ''
                        if fund_code in aria:
                            await self._click_locator_with_fallback(opt)
                            break
                    else:
                        await page.keyboard.press('Enter')
                else:
                    await page.keyboard.press('Enter')
                await page.keyboard.press('Escape')
                await page.wait_for_timeout(300)
        except Exception:
            pass

        row = await self._find_table_row([fund_code])
        if row is None:
            return False
        await self._activate_table_row(row)
        return True

    async def _open_dropdown_entry(self, entry_name: str) -> bool:
        page = self.playwright_page
        await self._wait_for_loading_done()
        add_candidates = [
            page.get_by_role("button", name="新增"),
            page.locator('button[fieldid="xz"]'),
            page.locator('[fieldid="xz"]'),
            page.locator('button:has-text("新增")'),
        ]

        async def modal_opened() -> bool:
            general_transfer = page.locator('#generalTransfer:visible').last
            try:
                if await general_transfer.is_visible(timeout=800):
                    return True
            except Exception:
                pass

            holders = page.locator('.yy-modal-holder:visible')
            try:
                return await holders.count() > 0
            except Exception:
                return False

        async def click_entry_from_menu() -> bool:
            dropdown_selectors = [
                '.wui-dropdown-menu:visible',
                '.ant-dropdown-menu:visible',
                '.wui-select-dropdown:not(.wui-select-dropdown-hidden)',
                '[role="menu"]:visible',
            ]
            item_selector = '.wui-dropdown-menu-item:visible, .ant-dropdown-menu-item:visible, [role="menuitem"]:visible, li:visible'

            any_dropdown_visible = False

            for selector in dropdown_selectors:
                dropdown = page.locator(selector).last
                try:
                    if not await dropdown.is_visible(timeout=1200):
                        continue
                except Exception:
                    continue
                any_dropdown_visible = True

                try:
                    await page.get_by_role("menuitem", name=entry_name).click(timeout=3000)
                    await page.wait_for_timeout(2500)
                    return True
                except Exception:
                    pass

                items = dropdown.locator(item_selector)
                try:
                    count = await items.count()
                except Exception:
                    count = 0
                for i in range(count):
                    item = items.nth(i)
                    try:
                        text = ' '.join((await item.text_content() or '').split())
                    except Exception:
                        continue
                    if entry_name not in text:
                        continue
                    try:
                        await self._click_locator_with_fallback(item)
                        await page.wait_for_timeout(2000)
                        return True
                    except Exception:
                        continue

            if any_dropdown_visible:
                exact_target = page.get_by_text(entry_name, exact=True)
                try:
                    await exact_target.last.click(timeout=3000)
                    await page.wait_for_timeout(2500)
                    return True
                except Exception:
                    pass

            entry_target = await self._first_visible_locator(page.get_by_role("menuitem", name=entry_name))
            if entry_target is None:
                return False
            try:
                await self._click_locator_with_fallback(entry_target)
                await page.wait_for_timeout(2000)
                return True
            except Exception:
                return False

        async def click_add_button() -> bool:
            for _ in range(20):
                for candidate in add_candidates:
                    btn = await self._first_visible_locator(candidate)
                    if btn is None:
                        continue
                    try:
                        await self._click_locator_with_fallback(btn)
                        await page.wait_for_timeout(1500)
                        return True
                    except Exception:
                        continue
                await page.wait_for_timeout(500)

            fallback_add_candidates = [
                page.locator('button[fieldid="xz"]').first,
                page.locator('[fieldid="xz"]').first,
                page.locator('button:has-text("新增")').first,
            ]
            for candidate in fallback_add_candidates:
                try:
                    handle = await candidate.element_handle()
                    if not handle:
                        continue
                    await handle.evaluate(
                        """(el) => {
                            el.scrollIntoView({ block: 'center', inline: 'center' });
                            el.click();
                        }"""
                    )
                    await page.wait_for_timeout(1500)
                    return True
                except Exception:
                    continue

            return False

        for attempt in range(2):
            clicked_add = await click_add_button()
            if not clicked_add:
                break
            if await modal_opened():
                return True
            if await click_entry_from_menu():
                return True
            if await modal_opened():
                return True
            try:
                await page.keyboard.press('Escape')
                await page.wait_for_timeout(500)
            except Exception:
                pass
            if attempt == 0:
                await self._dismiss_transient_ui()

        raise RuntimeError('未找到普通转账入口')

    async def _open_entry_for_template(self, template: dict) -> bool:
        """按模板配置打开录入入口。"""
        button_config = (template.get('entry') or {}).get('button') or {}
        entry_name = (button_config.get('name') or '').strip()
        entry_fieldid = (button_config.get('fieldid') or '').strip()
        if not entry_name:
            raise RuntimeError('缺少业务入口按钮配置')

        page = self.playwright_page
        holders_before = await self._count_visible_modal_holders()

        direct_locators = [
            page.get_by_role("button", name=entry_name),
            page.locator(f'button:has-text("{entry_name}")'),
            page.locator(f'[fieldid="{entry_name}"]'),
        ]
        if entry_fieldid:
            direct_locators.insert(0, page.locator(f'[fieldid="{entry_fieldid}"]'))

        for locator in direct_locators:
            target = await self._first_visible_locator(locator)
            if target is None:
                continue
            try:
                await self._click_locator_with_fallback(target)
                await page.wait_for_timeout(2500)
                general_transfer = page.locator('#generalTransfer:visible').last
                if await general_transfer.is_visible(timeout=800):
                    return True
                holders_after = await self._count_visible_modal_holders()
                if holders_after > holders_before:
                    modal = page.locator('.yy-modal-holder:visible').last
                    if await modal.is_visible(timeout=1200):
                        return True
            except Exception:
                continue

        return await self._open_dropdown_entry(entry_name)

    async def _count_visible_modal_holders(self) -> int:
        holders = self.playwright_page.locator('.yy-modal-holder:visible')
        try:
            return await holders.count()
        except Exception:
            return 0

    async def _wait_for_active_modal(
        self,
        *,
        allow_page_form: bool = False,
        required_field_aliases: Optional[list[str]] = None,
    ):
        page = self.playwright_page
        await page.wait_for_timeout(1500)

        if allow_page_form and required_field_aliases:
            page_field = await self._find_visible_input(page, required_field_aliases)
            if page_field is not None:
                try:
                    await self._refresh_matchtemplate_for_current_page()
                except Exception:
                    pass
                await self._try_sync_smart_page()
                return page

        modal = None
        selectors = [
            '#generalTransfer:visible',
            '.yy-modal-holder:visible',
            '.wui-modal-content:visible',
            '.ant-modal-content:visible',
            '.wui-modal:visible',
            '.ant-modal:visible',
            "[role='dialog']:visible",
            '.modal-content:visible',
            '.modal:visible',
            '.wui-dialog:visible',
            '.ant-dialog:visible',
        ]
        for selector in selectors:
            candidate = page.locator(selector).last
            try:
                await candidate.wait_for(state='visible', timeout=2000 if selector != '.yy-modal-holder:visible' else 4000)
                if selector != '#generalTransfer:visible':
                    box = await candidate.bounding_box()
                    if box and box['width'] < 100 and box['height'] < 100:
                        continue
                modal = candidate
                break
            except Exception:
                continue
        if modal is None:
            modal = page.locator('.yy-modal-holder:visible').last
            await modal.wait_for(state='visible', timeout=10000)
        try:
            await self._refresh_matchtemplate_for_current_page()
        except Exception:
            pass
        await self._try_sync_smart_page()
        return modal

    async def _find_visible_input(self, container, aliases: list[str]):
        selectors = []
        field_profile = self._get_field_profile(aliases, detail=True)
        if field_profile:
            selectors.extend((field_profile.get('locatorPlan') or {}).get('valueSelectors', []))

        for alias in aliases:
            selectors.extend([
                f'input[fieldid="{alias}"]',
                f'textarea[fieldid="{alias}"]',
                f'input[fieldid="{alias}_search_input"]',
                f'[fieldid="{alias}"] input',
                f'[fieldid="{alias}"] textarea',
            ])

        seen: set[str] = set()
        for selector in selectors:
            if not selector or selector in seen:
                continue
            seen.add(selector)
            locator = container.locator(selector).first
            try:
                if await locator.is_visible(timeout=500):
                    return locator
            except Exception:
                continue
        return None

    async def _fill_field_value(self, container, aliases: list[str], value: str, required: bool = True) -> bool:
        if value is None or value == '':
            return not required

        semantic_result = await self._semantic_fill_field_value(aliases, str(value))
        if semantic_result is not None:
            return semantic_result

        field = await self._find_visible_input(container, aliases)
        if field is None:
            return not required

        value = str(value)
        try:
            await field.scroll_into_view_if_needed()
        except Exception:
            pass

        methods = [
            lambda: field.fill(value),
            lambda: field.press('Meta+a'),
            lambda: field.type(value, delay=30),
        ]

        try:
            await field.click()
        except Exception:
            pass

        try:
            await field.fill('')
        except Exception:
            pass

        try:
            await methods[0]()
        except Exception:
            try:
                await field.click()
                await methods[1]()
                await field.press('Backspace')
                await methods[2]()
            except Exception:
                try:
                    await field.evaluate(
                        """(el, val) => {
                            const setter = Object.getOwnPropertyDescriptor(
                                el.tagName === 'TEXTAREA'
                                    ? window.HTMLTextAreaElement.prototype
                                    : window.HTMLInputElement.prototype,
                                'value'
                            ).set;
                            setter.call(el, val);
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                        }""",
                        value,
                    )
                except Exception:
                    return False

        try:
            current = await field.input_value()
        except Exception:
            current = await field.evaluate('el => el.value')
        return value in str(current) or str(current).replace(',', '') == value

    async def _fill_select_search_value(
        self,
        container,
        aliases: list[str],
        value: str,
        required: bool = True,
    ) -> bool:
        """为可搜索下拉/可自定义输入的字段直接写入文本值。"""
        if value is None or value == '':
            return not required

        semantic_result = await self._semantic_fill_field_value(aliases, str(value))
        if semantic_result is not None:
            return semantic_result

        field = await self._find_visible_input(container, aliases)
        if field is None:
            return not required

        try:
            await field.scroll_into_view_if_needed()
        except Exception:
            pass

        try:
            await field.click(force=True, timeout=2000)
        except Exception:
            try:
                await field.click()
            except Exception:
                return False

        try:
            await field.fill(str(value))
        except Exception:
            try:
                await field.press('Meta+a')
                await field.press('Backspace')
                await field.type(str(value), delay=20)
            except Exception:
                return False

        try:
            await field.evaluate(
                """(el) => {
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    el.dispatchEvent(new Event('blur', { bubbles: true }));
                }"""
            )
        except Exception:
            pass

        await self.playwright_page.wait_for_timeout(300)
        try:
            current = await field.evaluate('el => el.value || ""')
        except Exception:
            current = ''
        return str(value) in str(current)

    async def _read_locator_value_like_text(self, locator) -> str:
        """读取输入框或其近邻容器里真正展示的值。"""
        try:
            return await locator.evaluate(
                """(el) => {
                    function pick(node) {
                        if (!node) return '';
                        const values = [
                            node.value,
                            node.getAttribute && node.getAttribute('title'),
                            node.getAttribute && node.getAttribute('data-value'),
                            node.innerText,
                            node.textContent,
                        ];
                        for (const value of values) {
                            if (value && String(value).trim()) return String(value).trim();
                        }
                        return '';
                    }
                    let node = el;
                    for (let i = 0; node && i < 4; i += 1) {
                        const text = pick(node);
                        if (text) return text;
                        node = node.parentElement;
                    }
                    return '';
                }"""
            )
        except Exception:
            return ''

    async def _handle_popup_or_dropdown_select(
        self,
        container,
        aliases: list[str],
        value: Optional[str] = None,
        fallback_first: bool = False,
    ) -> bool:
        await self._wait_for_loading_done()
        await self._dismiss_transient_ui()

        input_el = await self._find_visible_input(container, aliases)
        if input_el is None:
            return False

        base_fieldid = self._resolve_base_fieldid(aliases)
        field_profile = self._get_field_profile(aliases, detail=True)
        operation_profile = (field_profile or {}).get('operationProfile') or {}
        open_mode = str(operation_profile.get('openMode', '') or '').strip()
        strict_popup_mode = open_mode == 'trigger_first'
        previous_value = ''
        if base_fieldid:
            try:
                previous_value = await self._get_field_input_value(base_fieldid)
            except Exception:
                previous_value = ''

        try:
            current_value = await input_el.evaluate('el => el.value || ""')
            if current_value and (value is None or value in current_value):
                return True
        except Exception:
            pass

        popup_modal = None
        popup_visible = False

        if base_fieldid:
            popup_modal = await self._open_popup_via_field_trigger(container, aliases, base_fieldid)
            if popup_modal is not None:
                popup_visible = True

        if not popup_visible and open_mode == 'trigger_first':
            return False

        if not popup_visible:
            try:
                await input_el.click(force=True, timeout=3000)
            except Exception:
                try:
                    await input_el.evaluate('el => el.click()')
                except Exception:
                    return False

            await self.playwright_page.wait_for_timeout(1500)

            popup_modal = self.playwright_page.locator('.yy-modal-holder:visible').last
            try:
                popup_visible = await popup_modal.is_visible(timeout=1500)
            except Exception:
                popup_visible = False

        if popup_visible:
            await self._trigger_popup_result_load(popup_modal)
            iframe_selected = await self._select_popup_iframe_row(
                popup_modal,
                base_fieldid=base_fieldid,
                previous_value=previous_value,
                value=value,
                fallback_first=fallback_first,
            )
            if iframe_selected:
                return True

            row = await self._find_popup_option(popup_modal, value, fallback_first=fallback_first)
            if row is not None:
                await self._click_locator_with_fallback(row)
                await self.playwright_page.wait_for_timeout(1200)
                committed = await self._finalize_popup_selection(
                    popup_modal,
                    base_fieldid=base_fieldid,
                    previous_value=previous_value,
                    strict=strict_popup_mode,
                )
                if not committed:
                    return False

            elif strict_popup_mode:
                return False

        dropdown = self.playwright_page.locator('.wui-select-dropdown:not(.wui-select-dropdown-hidden)').last
        try:
            dropdown_visible = await dropdown.is_visible(timeout=1000)
        except Exception:
            dropdown_visible = False
        if dropdown_visible:
            option = await self._find_dropdown_option(dropdown, value, fallback_first=fallback_first)
            if option is not None:
                await self._click_locator_with_fallback(option)
                await self.playwright_page.wait_for_timeout(800)
                try:
                    await dropdown.wait_for(state='hidden', timeout=1200)
                except Exception:
                    try:
                        await self.playwright_page.keyboard.press('Escape')
                        await self.playwright_page.wait_for_timeout(300)
                    except Exception:
                        pass

        selected = await self._read_locator_value_like_text(input_el)
        if not selected and base_fieldid:
            try:
                selected = await self._get_field_input_value(base_fieldid)
            except Exception:
                selected = ''

        if value is None:
            return bool(selected)

        return (not value) or (value in selected) or (fallback_first and bool(selected))

    async def _open_popup_via_field_trigger(self, container, aliases: list[str], base_fieldid: str):
        """优先点击字段右侧按钮/图标打开参照弹窗。"""
        page = self.playwright_page
        holders_before = page.locator('.yy-modal-holder:visible')
        try:
            count_before = await holders_before.count()
        except Exception:
            count_before = 0

        expanded_aliases = self._expand_field_aliases(aliases)
        candidates = [base_fieldid] + expanded_aliases
        seen: set[str] = set()
        trigger_selectors: list[str] = []
        field_profile = self._get_field_profile(aliases, detail=True)
        if field_profile:
            trigger_selectors.extend((field_profile.get('locatorPlan') or {}).get('triggerSelectors', []))
        for candidate in candidates:
            name = str(candidate or '').strip()
            if not name or name in seen:
                continue
            seen.add(name)
            trigger_selectors.extend([
                f'i[fieldid="{name}_btn_icon"]',
                f'[fieldid="{name}_btn_icon"]',
                f'[fieldid="{name}_btn"]',
            ])

        emitted: set[str] = set()
        for selector in trigger_selectors:
            if not selector or selector in emitted:
                continue
            emitted.add(selector)
            trigger = container.locator(selector).first
            try:
                if not await trigger.is_visible(timeout=400):
                    continue
                await self._click_locator_with_fallback(trigger)
                await page.wait_for_timeout(1500)
                holders_after = page.locator('.yy-modal-holder:visible')
                count_after = await holders_after.count()
                if count_after > count_before:
                    popup = holders_after.last
                    if await popup.is_visible(timeout=1000):
                        try:
                            await self._refresh_matchtemplate_for_current_page()
                        except Exception:
                            pass
                        return popup
            except Exception:
                continue

        return None

    async def _trigger_popup_result_load(self, popup) -> None:
        """弹窗打开后主动触发一次查询/回车，加载可选结果。"""
        page = self.playwright_page
        await self._wait_for_loading_done()
        await page.wait_for_timeout(500)

        button_selectors = [
            'button:has-text("查询")',
            '[role="button"]:has-text("查询")',
            'button:has-text("搜索")',
            '[role="button"]:has-text("搜索")',
        ]
        for selector in button_selectors:
            try:
                button = popup.locator(selector).first
                if not await button.is_visible(timeout=300):
                    continue
                await self._click_locator_with_fallback(button)
                await page.wait_for_timeout(1200)
                await self._wait_for_loading_done()
                return
            except Exception:
                continue

        search_inputs = popup.locator('input[type="text"]:visible, input[type="search"]:visible')
        try:
            count = await search_inputs.count()
        except Exception:
            count = 0
        for index in range(min(count, 3)):
            search_input = search_inputs.nth(index)
            try:
                box = await search_input.bounding_box()
                if not box or box['width'] < 50:
                    continue
                await search_input.click(force=True, timeout=1000)
                await page.wait_for_timeout(300)
                await page.keyboard.press('Enter')
                await page.wait_for_timeout(1200)
                await self._wait_for_loading_done()
                return
            except Exception:
                continue

    async def _select_popup_iframe_row(
        self,
        popup,
        *,
        base_fieldid: str,
        previous_value: str,
        value: Optional[str] = None,
        fallback_first: bool = False,
    ) -> bool:
        """处理 iframe 参照弹窗。"""
        page = self.playwright_page
        iframe = popup.locator('iframe').first
        try:
            if not await iframe.is_visible(timeout=500):
                return False
        except Exception:
            return False

        handle = await iframe.element_handle()
        frame = await handle.content_frame() if handle else None
        if frame is None:
            return False

        await page.wait_for_timeout(1200)

        try:
            search_inputs = frame.locator('input[type="text"]:visible, input[type="search"]:visible')
            count = await search_inputs.count()
        except Exception:
            count = 0
        for index in range(min(count, 3)):
            search_input = search_inputs.nth(index)
            try:
                await search_input.click(force=True, timeout=1000)
                await page.wait_for_timeout(200)
                await page.keyboard.press('Enter')
                await page.wait_for_timeout(1200)
                break
            except Exception:
                continue

        rows = frame.locator('tbody tr, .wui-table-tbody tr, tr.u-table-row')
        try:
            row_count = await rows.count()
        except Exception:
            row_count = 0
        if row_count == 0:
            return False

        target_row = None
        first_visible = None
        for index in range(row_count):
            row = rows.nth(index)
            try:
                if not await row.is_visible(timeout=200):
                    continue
                text = (await row.text_content() or '').strip()
            except Exception:
                continue
            if not text:
                continue
            if first_visible is None:
                first_visible = row
            if value and value in text:
                target_row = row
                break

        if target_row is None:
            if not fallback_first or first_visible is None:
                return False
            target_row = first_visible

        await self._click_locator_with_fallback(target_row)
        await page.wait_for_timeout(800)
        committed = await self._finalize_popup_selection(
            popup,
            base_fieldid=base_fieldid,
            previous_value=previous_value,
        )
        return committed

    async def _finalize_popup_selection(
        self,
        popup,
        *,
        base_fieldid: str = '',
        previous_value: str = '',
        strict: bool = False,
    ) -> bool:
        """确认参照弹窗的选择已真正提交到主表单。"""
        page = self.playwright_page

        async def field_ready() -> bool:
            if not base_fieldid:
                return False
            try:
                current = await self._get_field_input_value(base_fieldid)
            except Exception:
                return False
            if not current:
                return False
            return (not previous_value) or current != previous_value

        async def popup_hidden() -> bool:
            try:
                await popup.wait_for(state='hidden', timeout=1200)
                return True
            except Exception:
                return False

        async def click_popup_confirm() -> bool:
            candidates = [
                popup.locator('button:has-text("确定")'),
                popup.locator('button:has-text("确认")'),
                popup.locator('[role="button"]:has-text("确定")'),
                popup.locator('[role="button"]:has-text("确认")'),
                popup.locator('.wui-modal-footer button'),
                popup.locator('.ant-modal-footer button'),
                popup.locator('.yy-modal-footer button'),
            ]
            if hasattr(popup, 'get_by_role'):
                candidates.extend([
                    popup.get_by_role('button', name='确定'),
                    popup.get_by_role('button', name='确认'),
                ])

            for locator in candidates:
                btn = await self._last_visible_locator(locator)
                if btn is None:
                    continue
                try:
                    text = ' '.join((await btn.inner_text() or '').split())
                except Exception:
                    text = ''
                if text and text not in {'确定', '确认'} and '确定' not in text and '确认' not in text:
                    continue
                try:
                    await self._click_locator_with_fallback(btn)
                    await page.wait_for_timeout(600)
                    return True
                except Exception:
                    continue
            return False

        if await popup_hidden():
            return (await field_ready()) or not base_fieldid

        clicked_confirm = await click_popup_confirm()
        if not clicked_confirm and not strict:
            await self._confirm_if_needed(scope=popup)
            await page.wait_for_timeout(600)

        if await popup_hidden():
            return (await field_ready()) or not base_fieldid

        if strict:
            return False

        for _ in range(2):
            if await field_ready():
                break

            await self._confirm_if_needed(scope=popup)
            await page.wait_for_timeout(600)

            if await popup_hidden():
                return (await field_ready()) or not base_fieldid

        if await field_ready():
            close_button = await self._first_visible_locator(
                popup.locator('[fieldid$="_modal_close"], .yy-modal-toolbar-close, .yy-modal-close')
            )
            if close_button is not None:
                try:
                    await self._click_locator_with_fallback(close_button)
                    await page.wait_for_timeout(400)
                except Exception:
                    pass

            if not await popup_hidden():
                try:
                    await page.keyboard.press('Escape')
                    await page.wait_for_timeout(300)
                except Exception:
                    pass

            return (await field_ready()) and (await popup_hidden())

        return False

    async def _close_extra_modals(self, keep: int = 1):
        """关闭多余弹窗，只保留前 keep 个可见 modal。"""
        page = self.playwright_page
        holders = page.locator('.yy-modal-holder:visible')
        try:
            count = await holders.count()
        except Exception:
            count = 0

        if count <= keep:
            return

        for index in range(count - 1, keep - 1, -1):
            popup = holders.nth(index)
            close_targets = [
                popup.locator('[fieldid$="_modal_close"]').first,
                popup.locator('.yy-modal-toolbar-close').first,
                popup.locator('.yy-modal-close').first,
            ]
            closed = False
            for target in close_targets:
                try:
                    if await target.is_visible(timeout=300):
                        await self._click_locator_with_fallback(target)
                        await page.wait_for_timeout(300)
                        closed = True
                        break
                except Exception:
                    continue
            if not closed:
                try:
                    await popup.evaluate('el => el.remove()')
                except Exception:
                    pass
                await page.wait_for_timeout(200)

    async def _open_field_popup(self, base_fieldid: str):
        await self._close_extra_modals(keep=1)
        button = self.playwright_page.locator(f'[fieldid="{base_fieldid}_btn"]').first
        if not await button.is_visible(timeout=1500):
            raise RuntimeError(f'未找到字段按钮: {base_fieldid}_btn')

        await self._click_locator_with_fallback(button)
        await self.playwright_page.wait_for_timeout(1200)
        popup = self.playwright_page.locator('.yy-modal-holder:visible').last
        await popup.wait_for(state='visible', timeout=5000)
        try:
            await self._refresh_matchtemplate_for_current_page()
        except Exception:
            pass
        return popup

    async def _get_field_input_value(self, base_fieldid: str) -> str:
        locators = [
            self.playwright_page.locator(f'input[fieldid="{base_fieldid}_input_search_input"]').first,
            self.playwright_page.locator(f'input[fieldid="{base_fieldid}_input"]').first,
            self.playwright_page.locator(f'input[fieldid="{base_fieldid}"]').first,
        ]
        for locator in locators:
            try:
                if await locator.is_visible(timeout=300):
                    return await locator.input_value()
            except Exception:
                continue
        return ''

    async def _select_tree_modal_value(
        self,
        base_fieldid: str,
        *,
        exact_code: Optional[str] = None,
        expand_codes: Optional[list[str]] = None,
    ) -> bool:
        page = self.playwright_page
        popup = await self._open_field_popup(base_fieldid)

        for code in expand_codes or []:
            switcher = popup.locator(f'[fieldid="{base_fieldid}_tree_switcher_{code}"]').first
            try:
                if await switcher.is_visible(timeout=500):
                    await self._click_locator_with_fallback(switcher)
                    await page.wait_for_timeout(500)
            except Exception:
                continue

        if exact_code:
            node = popup.locator(f'[fieldid="{base_fieldid}_tree_content_{exact_code}"]').first
            if not await node.is_visible(timeout=2000):
                for _ in range(6):
                    expand_action = await popup.evaluate(
                        """(popupEl, fieldid) => {
                            const switcher = Array.from(
                                popupEl.querySelectorAll(`[fieldid^="${fieldid}_tree_switcher_"]`)
                            ).find((el) => el.offsetParent !== null && /close/.test(el.className || ''));
                            if (!switcher) return false;
                            switcher.click();
                            return true;
                        }""",
                        base_fieldid,
                    )
                    if not expand_action:
                        break
                    await page.wait_for_timeout(500)
                    if await node.is_visible(timeout=500):
                        break
            await self._click_locator_with_fallback(node)
            await page.wait_for_timeout(300)
            await self._confirm_if_needed(scope=popup)
            await page.wait_for_timeout(1200)
            return exact_code in await self._get_field_input_value(base_fieldid)

        return False

    async def _select_tree_modal_first_leaf(self, base_fieldid: str) -> bool:
        page = self.playwright_page
        popup = await self._open_field_popup(base_fieldid)

        for _ in range(10):
            action = await popup.evaluate(
                """(popupEl, fieldid) => {
                    const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                    const leafSelectors = [
                        `.wui-tree-treenode-leaf [fieldid^="${fieldid}_tree_content_"]`,
                        `.wui-tree-treenode-leaf .wui-tree-node-content-wrapper`,
                        `.wui-tree-treenode-leaf .wui-select-tree-node-content-wrapper`,
                    ];
                    for (const selector of leafSelectors) {
                        const leaf = Array.from(popupEl.querySelectorAll(selector)).find(visible);
                        if (leaf) {
                            leaf.click();
                            return {done: true, text: (leaf.textContent || '').trim()};
                        }
                    }
                    const switcher = Array.from(
                        popupEl.querySelectorAll(`[fieldid^="${fieldid}_tree_switcher_"]`)
                    ).find((el) => visible(el) && /close/.test(el.className || ''));
                    if (switcher) {
                        switcher.click();
                        return {expand: true};
                    }
                    return {done: false};
                }""",
                base_fieldid,
            )
            if action.get('done'):
                await page.wait_for_timeout(300)
                await self._confirm_if_needed(scope=popup)
                await page.wait_for_timeout(1200)
                return bool(await self._get_field_input_value(base_fieldid))
            if not action.get('expand'):
                break
            await page.wait_for_timeout(500)

        return False

    async def _select_iframe_popup_first_row(self, base_fieldid: str) -> bool:
        page = self.playwright_page
        popup = await self._open_field_popup(base_fieldid)
        iframe = popup.locator('iframe').first
        if not await iframe.is_visible(timeout=3000):
            return False

        handle = await iframe.element_handle()
        frame = await handle.content_frame() if handle else None
        if frame is None:
            return False

        await page.wait_for_timeout(2000)
        rows = frame.locator('tbody tr, .wui-table-tbody tr')
        await rows.first.wait_for(state='visible', timeout=10000)
        await self._click_locator_with_fallback(rows.first)
        await page.wait_for_timeout(500)
        await self._confirm_if_needed(scope=popup)
        await page.wait_for_timeout(1500)
        return bool(await self._get_field_input_value(base_fieldid))

    async def _select_popup_table_first_row(self, base_fieldid: str) -> bool:
        page = self.playwright_page
        popup = await self._open_field_popup(base_fieldid)
        rows = popup.locator('tbody tr, .wui-table-tbody tr')
        await rows.first.wait_for(state='visible', timeout=10000)
        await self._click_locator_with_fallback(rows.first)
        await page.wait_for_timeout(500)
        await self._confirm_if_needed(scope=popup)
        await page.wait_for_timeout(1500)
        return bool(await self._get_field_input_value(base_fieldid))

    async def _find_popup_option(self, popup_modal, value: Optional[str], fallback_first: bool = False):
        selectors = [
            '.wui-tree-title:visible',
            '.wui-select-tree-title span[title]:visible',
            '.wui-select-tree-title:visible',
            'tr:visible',
            '.wui-list-item:visible',
            '[role="option"]:visible',
        ]
        for selector in selectors:
            options = popup_modal.locator(selector)
            count = await options.count()
            if count == 0:
                continue
            first_visible = None
            for i in range(count):
                option = options.nth(i)
                try:
                    text = (await option.text_content() or '').strip()
                except Exception:
                    continue
                if not text:
                    continue
                if first_visible is None:
                    first_visible = option
                if value and value in text:
                    return option
            if fallback_first and first_visible is not None:
                return first_visible
        return None

    async def _find_dropdown_option(self, dropdown, value: Optional[str], fallback_first: bool = False):
        selectors = [
            '[aria-label]:not([aria-label=""])',
            'li[role="option"]',
            'li:visible',
            '.wui-select-tree-title span[title]',
        ]
        for selector in selectors:
            options = dropdown.locator(selector)
            count = await options.count()
            if count == 0:
                continue
            first_visible = None
            for i in range(count):
                option = options.nth(i)
                try:
                    label = await option.get_attribute('aria-label') or ''
                except Exception:
                    label = ''
                try:
                    text = (await option.text_content() or '').strip()
                except Exception:
                    text = label
                text = text or label
                if not text:
                    continue
                if first_visible is None:
                    first_visible = option
                if value and value in text:
                    return option
            if fallback_first and first_visible is not None:
                return first_visible
        return None

    async def _find_table_row(self, snippets: list[str]):
        rows = self.playwright_page.locator('.wui-table-tbody tr, table tbody tr')
        count = await rows.count()
        required = [snippet for snippet in snippets if snippet]
        for i in range(count):
            row = rows.nth(i)
            try:
                text = (await row.text_content() or '').strip()
            except Exception:
                continue
            if not text:
                continue
            if not required or all(snippet in text for snippet in required):
                return row
        return None

    async def _find_table_rows(self, snippets: list[str], *, limit: Optional[int] = None) -> list[Any]:
        rows = self.playwright_page.locator('.wui-table-tbody tr, table tbody tr')
        count = await rows.count()
        required = [snippet for snippet in snippets if snippet]
        matched: list[Any] = []
        for i in range(count):
            row = rows.nth(i)
            try:
                text = (await row.text_content() or '').strip()
            except Exception:
                continue
            if not text:
                continue
            if not required or all(snippet in text for snippet in required):
                matched.append(row)
                if limit is not None and len(matched) >= limit:
                    break
        return matched

    async def _count_visible_rows(self, *, limit: int = 200) -> int:
        return len(await self._collect_visible_row_texts(limit=limit))

    async def _collect_visible_row_texts(self, *, limit: int = 20) -> list[str]:
        rows = self.playwright_page.locator('.wui-table-tbody tr, table tbody tr')
        count = await rows.count()
        texts: list[str] = []
        for index in range(min(count, limit)):
            row = rows.nth(index)
            try:
                if not await row.is_visible(timeout=200):
                    continue
                text = (await row.text_content() or '').strip()
            except Exception:
                continue
            if text:
                texts.append(text)
        return texts

    async def _get_selected_row_count(self) -> Optional[int]:
        page = self.playwright_page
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

    async def _row_is_selected(self, row) -> bool:
        try:
            class_name = await row.get_attribute("class") or ""
        except Exception:
            class_name = ""
        if any(token in class_name.lower() for token in ("selected", "checked", "active")):
            return True

        checkbox = row.locator(
            '.wui-checkbox-checked, .wui-checkbox-wrapper-checked, .ant-checkbox-checked, input[type="checkbox"]:checked'
        ).first
        try:
            return await checkbox.is_visible(timeout=200)
        except Exception:
            return False

    async def _select_single_table_row(self, row, *, multi: bool = False) -> bool:
        before_count = await self._get_selected_row_count()

        checkbox_selectors = [
            'input[type="checkbox"]',
            '.wui-checkbox-input',
            '.ant-checkbox-input',
            '[role="checkbox"]',
            '.wui-checkbox-wrapper',
            '.wui-checkbox',
            '.ant-checkbox-wrapper',
            '.ant-checkbox',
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
                    await self._click_locator_with_fallback(checkbox)
                await self.playwright_page.wait_for_timeout(500)
                if await self._selection_took_effect(row, before_count):
                    return True
            except Exception:
                continue

        cells = row.locator('td')
        try:
            cell_count = await cells.count()
        except Exception:
            cell_count = 0

        for index in range(1, cell_count):
            cell = cells.nth(index)
            try:
                text = (await cell.text_content() or '').strip()
                if not text:
                    continue
                await self._click_locator_with_fallback(cell)
                await self.playwright_page.wait_for_timeout(500)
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
                    await self.playwright_page.wait_for_timeout(500)
                    if await self._selection_took_effect(row, before_count):
                        return True
                except Exception:
                    continue

        return False

    async def _selection_took_effect(self, row, before_count: Optional[int]) -> bool:
        after_count = await self._get_selected_row_count()
        if before_count is not None and after_count is not None and after_count > before_count:
            return True
        return await self._row_is_selected(row)

    async def _clear_all_selected_rows(self):
        page = self.playwright_page
        checkboxes = page.locator('.wui-checkbox-checked, .wui-checkbox-wrapper-checked, .ant-checkbox-checked')
        try:
            checked_count = await checkboxes.count()
        except Exception:
            checked_count = 0

        for index in range(checked_count):
            try:
                await self._click_locator_with_fallback(checkboxes.nth(index))
                await page.wait_for_timeout(200)
            except Exception:
                continue

    async def _switch_step_bar(self, target: str) -> bool:
        semantic_result = await self._semantic_switch_step_or_tab(target)
        if semantic_result is not None:
            return semantic_result

        page = self.playwright_page
        selectors = [
            f'.ant-steps-item:has-text("{target}")',
            f'.wui-steps-item:has-text("{target}")',
            f'[class*="step"]:has-text("{target}")',
            f'[class*="tab"]:has-text("{target}")',
            f'[role="tab"]:has-text("{target}")',
        ]

        for selector in selectors:
            locator = await self._first_visible_locator(page.locator(selector))
            if locator is None:
                continue
            try:
                await self._click_locator_with_fallback(locator)
                await page.wait_for_timeout(1500)
                return True
            except Exception:
                continue

        locator = await self._first_visible_locator(page.get_by_text(target, exact=True))
        if locator is None:
            return False

        await self._click_locator_with_fallback(locator)
        await page.wait_for_timeout(1500)
        return True

    async def _activate_table_row(self, row) -> bool:
        # 业务页需要点击数据单元格才能真正选中“指标数据”，仅勾选 checkbox 不够。
        cells = row.locator('td')
        try:
            cell_count = await cells.count()
        except Exception:
            cell_count = 0

        for index in range(1, cell_count):
            cell = cells.nth(index)
            try:
                text = (await cell.text_content() or '').strip()
                if not text:
                    continue
                await self._click_locator_with_fallback(cell)
                await self.playwright_page.wait_for_timeout(500)
                return True
            except Exception:
                continue

        checkbox = row.locator('input[type="checkbox"]').first
        try:
            if await checkbox.is_visible(timeout=800):
                await checkbox.check(force=True)
                await self.playwright_page.wait_for_timeout(500)
                return True
        except Exception:
            pass

        try:
            await self._click_locator_with_fallback(row)
            await self.playwright_page.wait_for_timeout(500)
            return True
        except Exception:
            return False

    async def _click_button_by_text(self, button_texts: list[str], scope=None) -> bool:
        scope = scope or self.playwright_page

        semantic_result = await self._semantic_click_by_text(button_texts)
        if semantic_result is not None:
            return semantic_result

        action_profile = self._get_action_profile(button_texts, detail=True)
        if action_profile:
            for selector in action_profile.get('fieldidSelectors', []):
                locator = scope.locator(selector)
                btn = await self._first_visible_locator(locator)
                if btn is None:
                    continue
                try:
                    await self._click_locator_with_fallback(btn)
                    return True
                except Exception:
                    continue

            for text in action_profile.get('buttonTexts', []):
                if not text:
                    continue
                locator = scope.locator(f'button:has-text("{text}")')
                btn = await self._first_visible_locator(locator)
                if btn is None:
                    continue
                try:
                    await self._click_locator_with_fallback(btn)
                    return True
                except Exception:
                    continue

        for text in button_texts:
            locator = scope.locator(f'button:has-text("{text}")')
            btn = await self._first_visible_locator(locator)
            if btn is None:
                continue
            try:
                await self._click_locator_with_fallback(btn)
                return True
            except Exception:
                continue
        return False

    async def _semantic_click_by_text(self, button_texts: list[str]) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None:
            return None

        if getattr(smart_page, 'mapping', None) is None:
            synced = await self._try_sync_smart_page()
            if not synced or getattr(smart_page, 'mapping', None) is None:
                return None

        for text in button_texts:
            if not text:
                continue
            try:
                smart_page.explain_action(text)
            except MappingError:
                continue
            decision = await smart_page.click_by_label(text)
            self._emit_execution_trace(decision)
            return True

        return None

    async def _semantic_fill_field_value(self, aliases: list[str], value: str) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None:
            return None

        if getattr(smart_page, 'mapping', None) is None:
            synced = await self._try_sync_smart_page()
            if not synced or getattr(smart_page, 'mapping', None) is None:
                return None

        seen: set[str] = set()
        for alias in aliases:
            name = str(alias or '').strip()
            if not name or name in seen:
                continue
            seen.add(name)
            try:
                smart_page.explain_field(name)
            except MappingError:
                continue
            decision = await smart_page.fill(name, value)
            self._emit_execution_trace(decision)
            return True

        return None

    async def _semantic_switch_step_or_tab(self, target: str) -> Optional[bool]:
        smart_page = self._current_smart_page()
        if smart_page is None:
            return None

        if getattr(smart_page, 'mapping', None) is None:
            synced = await self._try_sync_smart_page()
            if not synced or getattr(smart_page, 'mapping', None) is None:
                return None

        try:
            smart_page.explain_step(target)
            decision = await smart_page.switch_step(target)
            self._emit_execution_trace(decision)
            return True
        except MappingError:
            pass

        try:
            smart_page.explain_tab(target)
            decision = await smart_page.switch_tab(target)
            self._emit_execution_trace(decision)
            return True
        except MappingError:
            return None
        except SmartPageError:
            return None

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

    async def _confirm_if_needed(self, scope=None):
        scope = scope or self.playwright_page
        button_texts = ['确定', '确认', '是', '继续']
        if await self._click_button_by_text(button_texts, scope=scope):
            return True

        fallback_locators = []
        for text in button_texts:
            fallback_locators.extend([
                scope.get_by_role('button', name=text),
                scope.locator(f'[role="button"]:has-text("{text}")'),
                scope.locator(f'.ant-btn:has-text("{text}")'),
                scope.locator(f'.wui-btn:has-text("{text}")'),
                scope.locator(f'span:has-text("{text}")'),
            ])

        for locator in fallback_locators:
            btn = await self._first_visible_locator(locator)
            if btn is None:
                continue
            try:
                await self._click_locator_with_fallback(btn)
                return True
            except Exception:
                continue
        return False

    async def _collect_messages(self) -> list[str]:
        page = self.playwright_page
        raw_messages = await page.evaluate(
            """() => {
                const selectors = [
                    '.wui-message',
                    '.wui-notification',
                    '.yy-message',
                    '[class*="message"]:not([id^="message_center"]):not([class*="message-center"])',
                    '[class*="notification"]:not([id^="message_center"]):not([class*="message-center"])'
                ];
                const messages = [];
                selectors.forEach((selector) => {
                    document.querySelectorAll(selector).forEach((node) => {
                        const id = node.id || '';
                        const className = typeof node.className === 'string' ? node.className : '';
                        if (
                            id.startsWith('message_center')
                            || className.includes('message-center')
                            || className.includes('messageCenter')
                        ) {
                            return;
                        }

                        const rect = node.getBoundingClientRect();
                        if (!rect.width || !rect.height) {
                            return;
                        }

                        const text = (node.textContent || '').trim();
                        if (!text || text.length > 300) {
                            return;
                        }

                        messages.push(text);
                    });
                });
                return [...new Set(messages)];
            }"""
        )
        return [msg for msg in raw_messages if msg]

    async def _capture_debug_screenshot(self, name: str) -> str:
        page = self.playwright_page
        safe_name = re.sub(r'[^0-9A-Za-z._-]+', '-', str(name or 'debug')).strip('-') or 'debug'
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_dir = os.path.join(self.project_root, 'artifacts', 'debug')
        os.makedirs(output_dir, exist_ok=True)
        output_path = os.path.join(output_dir, f"{safe_name}_{timestamp}.png")
        await page.screenshot(path=output_path, full_page=True)
        return output_path

    def _extract_data_id_from_text(self, text: str) -> Optional[str]:
        if not text:
            return None
        patterns = [
            r'凭证编号[：:]\s*([A-Z0-9-]+)',
            r'编号[：:]\s*([A-Z0-9-]+)',
            r'单号[：:]\s*([A-Z0-9-]+)',
            r'PAY-\d+-\d+',
            r'[A-Z]+-\d{8}-\d+',
        ]
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1) if match.groups() else match.group(0)
        return None

    async def _get_login_root(self):
        """获取登录页根对象，优先返回 iframe 内的 Frame。"""
        iframe_selectors = [
            'iframe[title="yonbip_login"]',
            'iframe#yonbip_login_id',
            'iframe[src*="cas/login"]',
        ]

        for selector in iframe_selectors:
            locator = self.playwright_page.locator(selector).first
            try:
                await locator.wait_for(state='attached', timeout=5000)
                iframe_handle = await locator.element_handle()
                if not iframe_handle:
                    continue
                frame = await iframe_handle.content_frame()
                if frame:
                    try:
                        await frame.wait_for_load_state('domcontentloaded', timeout=10000)
                    except Exception:
                        pass
                    return frame
            except Exception:
                continue

        for frame in self.playwright_page.frames:
            frame_url = frame.url or ''
            if 'cas/login' in frame_url or ('login' in frame_url and frame != self.playwright_page.main_frame):
                return frame

        return self.playwright_page

    async def _find_login_input(
        self,
        root,
        field_name: str,
        selectors: list[str],
        placeholders: list[str],
        labels: list[str]
    ):
        """通过多组选择器回退定位登录输入框。"""
        for label in labels:
            locator = root.get_by_label(label, exact=False)
            found = await self._first_visible_locator(locator)
            if found is not None:
                return found

        for placeholder in placeholders:
            locator = root.get_by_placeholder(placeholder, exact=False)
            found = await self._first_visible_locator(locator)
            if found is not None:
                return found

        for selector in selectors:
            locator = root.locator(selector)
            found = await self._first_visible_locator(locator)
            if found is not None:
                return found

        raise RuntimeError(f"未找到{field_name}输入框")

    async def _fill_input_with_fallback(self, locator, value: str, field_name: str):
        """使用 fill/type/js 三层回退保证输入值真正写入。"""
        value = str(value)
        methods = [
            self._fill_input_directly,
            self._type_input_value,
            self._set_input_value_via_js,
        ]
        last_error = None

        for method in methods:
            try:
                await method(locator, value)
                current_value = await locator.input_value()
                if current_value == value:
                    return
                last_error = RuntimeError(
                    f"{field_name}填充值校验失败，期望 '{value}'，实际 '{current_value}'"
                )
            except Exception as exc:
                last_error = exc

        raise RuntimeError(f"{field_name}无法填充: {last_error}")

    async def _fill_input_directly(self, locator, value: str):
        await locator.scroll_into_view_if_needed()
        await locator.click()
        await locator.fill('')
        await locator.fill(value)

    async def _type_input_value(self, locator, value: str):
        await locator.click()
        await locator.evaluate(
            """(el) => {
                const prototype = el.tagName === 'TEXTAREA'
                    ? window.HTMLTextAreaElement.prototype
                    : window.HTMLInputElement.prototype;
                const descriptor = Object.getOwnPropertyDescriptor(prototype, 'value');
                if (descriptor && descriptor.set) {
                    descriptor.set.call(el, '');
                } else {
                    el.value = '';
                }
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        await locator.type(value, delay=80)

    async def _set_input_value_via_js(self, locator, value: str):
        await locator.evaluate(
            """(el, nextValue) => {
                const prototype = el.tagName === 'TEXTAREA'
                    ? window.HTMLTextAreaElement.prototype
                    : window.HTMLInputElement.prototype;
                const descriptor = Object.getOwnPropertyDescriptor(prototype, 'value');
                if (descriptor && descriptor.set) {
                    descriptor.set.call(el, nextValue);
                } else {
                    el.value = nextValue;
                }
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
            }""",
            value
        )

    async def _submit_login(self, root, password_input):
        """优先回车提交，失败后回退点击登录按钮。"""
        try:
            await password_input.press('Enter')
            await self.playwright_page.wait_for_timeout(1500)
            current_url = self.playwright_page.url.lower()
            if 'login' not in current_url and 'cas' not in current_url:
                return
        except Exception:
            pass

        submit_selectors = [
            '#loginBtn',
            '#submit_btn_login',
            'input[id="submit_btn_login"]',
            'input[id*="login" i]',
            'input[name*="login" i]',
            'input[type="button"][value*="登录"]',
            'input[type="button"][value*="登 录"]',
            'input[value*="登录"]',
            'input[value*="登 录"]',
            'button[id*="login" i]',
            'button[name*="login" i]',
            'button:has-text("登录")',
            'button:has-text("登 录")',
            'button[type="submit"]',
            'input[type="submit"]',
            '[class*="login"][class*="btn"]',
            '[class*="submit"][class*="btn"]',
            '[onclick*="doLogin" i]',
            '[onclick*="login" i]',
        ]

        for selector in submit_selectors:
            button = await self._first_visible_locator(root.locator(selector))
            if button is None:
                continue
            try:
                await button.click()
                return
            except Exception:
                continue

        raise RuntimeError('未找到登录提交按钮')

    async def _first_visible_locator(self, locator):
        """返回 locator 中第一个可见元素。"""
        try:
            count = await locator.count()
        except Exception:
            return None

        for index in range(count):
            candidate = locator.nth(index)
            try:
                if await candidate.is_visible(timeout=1000):
                    return candidate
            except Exception:
                continue
        return None

    async def _last_visible_locator(self, locator):
        """返回 locator 中最后一个可见元素。"""
        try:
            count = await locator.count()
        except Exception:
            return None

        for index in range(count - 1, -1, -1):
            candidate = locator.nth(index)
            try:
                if await candidate.is_visible(timeout=1000):
                    return candidate
            except Exception:
                continue
        return None

    async def _has_visible_overlay(self, selectors: list[str]) -> bool:
        """判断页面上是否存在可见遮罩层。"""
        for selector in selectors:
            locator = self.playwright_page.locator(selector).first
            try:
                if await locator.is_visible(timeout=1000):
                    return True
            except Exception:
                continue
        return False

    async def _wait_for_overlay_hidden(self, selectors: list[str], timeout_ms: int = 5000) -> bool:
        """等待指定遮罩层消失。"""
        deadline = timeout_ms
        for selector in selectors:
            locator = self.playwright_page.locator(selector).first
            try:
                await locator.wait_for(state='hidden', timeout=deadline)
            except Exception:
                try:
                    if await locator.count() > 0 and await locator.is_visible(timeout=500):
                        return False
                except Exception:
                    continue
        return True
