"""流程编排模块"""

from typing import List, Dict, Optional
from datetime import datetime

from .browser_agent import BrowserAgentWrapper
from .config_utils import load_yaml_config
from ..parser.instruction_parser import Instruction, InstructionParser


class FlowOrchestrator:
    """
    流程编排器：串联多用户操作

    功能:
    - 解析自然语言指令
    - 管理多用户切换
    - 传递上下文（data_id）
    - 执行完整流程
    """

    def __init__(self, config_path: str = 'config', env_overrides: Optional[dict] = None):
        self.config_path = config_path
        self.env_overrides = env_overrides or {}
        self.browser_agent = BrowserAgentWrapper(config_path, env_overrides=self.env_overrides)
        self.parser = InstructionParser(config_path)
        self.context: Dict = {}  # 流程上下文
        self._load_env_config()

    def _load_env_config(self):
        """加载环境配置"""
        self.env_config = load_yaml_config(f"{self.config_path}/env.yaml")
        self.env_config.update(self.env_overrides)

    async def run_flow(self, command: str) -> dict:
        """
        执行完整流程

        Args:
            command: 自然语言指令

        Returns:
            {
                'success': bool,
                'steps': list,
                'data_id': str,
                'error': str
            }
        """
        # 1. 解析指令
        instructions = self.parser.parse(command)

        if not instructions:
            return {
                'success': False,
                'error': '无法解析指令',
                'steps': []
            }

        # 2. 初始化浏览器
        await self.browser_agent.init_browser(
            headless=self.env_config.get('headless', False),
            cdp_url=self.env_config.get('cdp_url')
        )

        # 3. 执行每个指令
        results = []
        try:
            for inst in instructions:
                result = await self._execute_instruction(inst)
                results.append(result)

                # 更新上下文
                self._update_context(inst, result)

                # 如果失败，停止执行
                if not result.get('success'):
                    break

        except Exception as e:
            results.append({'success': False, 'error': str(e)})

        finally:
            # 4. 关闭浏览器
            await self.browser_agent.close()

        # 5. 返回结果
        success = all(r.get('success') for r in results)

        return {
            'success': success,
            'steps': results,
            'data_id': self.context.get('last_data_id'),
            'flow_id': self.context.get('flow_id'),
            'error': None if success else results[-1].get('error')
        }

    async def _execute_instruction(self, inst: Instruction) -> dict:
        """执行单个指令"""
        # 切换用户
        if inst.user != self.browser_agent.current_user:
            success = await self.browser_agent.switch_user(inst.user)
            if not success:
                return {
                    'success': False,
                    'error': f"用户 {inst.user} 登录失败",
                    'action': 'LOGIN'
                }

        # 执行操作
        if inst.action == 'CREATE':
            return await self.browser_agent.create_business(
                inst.business,
                inst.elements
            )

        elif inst.action == 'APPROVE':
            return await self.browser_agent.approve_business(
                self._get_data_ref(inst),
                'approve'
            )

        elif inst.action == 'REJECT':
            return await self.browser_agent.approve_business(
                self._get_data_ref(inst),
                'reject'
            )

        elif inst.action == 'CONFIRM':
            return await self.browser_agent.approve_business(
                self._get_data_ref(inst),
                'approve'  # 确认等同于通过
            )

        elif inst.action == 'MODIFY':
            # 修改操作，使用现有数据重新录入
            return await self.browser_agent.create_business(
                self.context.get('last_business_type', inst.business),
                inst.elements
            )

        return {
            'success': False,
            'error': f"未知操作: {inst.action}"
        }

    def _get_data_ref(self, inst: Instruction) -> dict:
        """获取数据引用"""
        return {
            'data_id': self.context.get('last_data_id'),
            'created_by': self.context.get('last_created_by'),
            'business_type': self.context.get('last_business_type'),
            'elements': self.context.get('last_elements', {}),
        }

    def _update_context(self, inst: Instruction, result: dict):
        """更新流程上下文"""
        # 初始化flow_id
        if not self.context.get('flow_id'):
            self.context['flow_id'] = f"flow_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        # 更新录入信息
        if inst.action == 'CREATE' and result.get('success'):
            self.context['last_data_id'] = result.get('data_id')
            self.context['last_created_by'] = inst.user
            self.context['last_business_type'] = inst.business
            self.context['last_elements'] = inst.elements.copy()
            self.context['last_created_at'] = datetime.now().isoformat()

        # 更新审核信息
        elif inst.action in ['APPROVE', 'REJECT', 'CONFIRM'] and result.get('success'):
            self.context['last_review_result'] = result.get('action')
            self.context['last_reviewer'] = inst.user
            self.context['last_review_at'] = datetime.now().isoformat()

    async def run_single_user_flow(
        self,
        user_id: str,
        actions: List[dict]
    ) -> dict:
        """
        单用户流程执行

        Args:
            user_id: 用户标识
            actions: 操作列表 [{'action': 'CREATE', 'business': '普通转账', 'elements': {...}}]

        Returns:
            执行结果
        """
        # 初始化浏览器
        await self.browser_agent.init_browser(
            headless=self.env_config.get('headless', False)
        )

        # 登录用户
        success = await self.browser_agent.login_as_user(user_id)
        if not success:
            await self.browser_agent.close()
            return {'success': False, 'error': f"用户 {user_id} 登录失败"}

        results = []
        try:
            for action_def in actions:
                action = action_def.get('action')

                if action == 'CREATE':
                    result = await self.browser_agent.create_business(
                        action_def.get('business'),
                        action_def.get('elements', {})
                    )

                elif action == 'APPROVE':
                    result = await self.browser_agent.approve_business(
                        action_def.get('data_ref', {}),
                        'approve'
                    )

                results.append(result)

                if not result.get('success'):
                    break

        finally:
            await self.browser_agent.close()

        return {
            'success': all(r.get('success') for r in results),
            'steps': results
        }

    def get_context(self) -> dict:
        """获取当前上下文"""
        return self.context.copy()

    def clear_context(self):
        """清除上下文"""
        self.context = {}
