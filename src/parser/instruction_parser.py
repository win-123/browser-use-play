"""指令解析模块"""

import re
from typing import List, Dict, Optional
from datetime import datetime

from ..core.config_utils import load_yaml_config


class Instruction:
    """指令数据结构"""

    def __init__(
        self,
        user: str = None,
        action: str = None,
        business: str = None,
        elements: dict = None,
        data_ref: dict = None
    ):
        self.user = user
        self.action = action
        self.business = business
        self.elements = elements or {}
        self.data_ref = data_ref or {}

    def to_dict(self) -> dict:
        return {
            'user': self.user,
            'action': self.action,
            'business': self.business,
            'elements': self.elements,
            'data_ref': self.data_ref
        }


class InstructionParser:
    """
    解析自然语言指令

    示例输入:
    - "用户A 录入普通转账 金额50000 用户B审核"
    - "录入审核"（最简）
    - "A录入工资 B审核 C审批"

    输出: List[Instruction]
    """

    def __init__(self, config_path: str = 'config'):
        self.config_path = config_path
        self._load_configs()

    def _load_configs(self):
        """加载配置文件"""
        users_config = load_yaml_config(f"{self.config_path}/users.yaml")
        self.users = users_config['users']
        self.default_user_mapping = users_config.get('default_user_mapping', {})
        self.user_aliases = users_config.get('user_aliases', {})

        templates = load_yaml_config(f"{self.config_path}/business_templates.yaml")
        self.business_types = templates['business_types']
        self.business_aliases = templates.get('business_aliases', {})
        self.default_business = templates.get('default_business', '普通转账')
        self.element_names = self._build_element_names()

        workflow_config = load_yaml_config(f"{self.config_path}/workflows.yaml")
        self.workflows = workflow_config.get('workflows', {})
        self.default_workflow = workflow_config.get('default_workflow')

    def _build_element_names(self) -> list[str]:
        names = {
            '金额',
            '申请金额',
            '收款人',
            '用途',
            '摘要',
            '收款人名称',
            '收款人账号',
        }
        for template in self.business_types.values():
            for element in template.get('elements', []):
                name = (element.get('name') or '').strip()
                if name:
                    names.add(name)
        return sorted(names, key=len, reverse=True)

    def parse(self, command: str) -> List[Instruction]:
        """
        解析指令

        Args:
            command: 自然语言指令

        Returns:
            指令列表
        """
        # 1. 预处理
        command = self._preprocess(command)

        # 2. 分割指令
        parts = self._split_instructions(command)

        # 3. 解析每个部分
        instructions = []
        for part in parts:
            inst = self._parse_single_instruction(part)
            instructions.append(inst)

        # 4. 补全缺失信息
        instructions = self._complete_instructions(instructions)

        # 5. 关联数据引用
        instructions = self._link_data_refs(instructions)

        return instructions

    def _preprocess(self, command: str) -> str:
        """预处理指令"""
        # 去除多余空格
        command = command.strip()

        # 统一分隔符
        separators = ['→', '然后', '接着', '->', '，', ',']
        for sep in separators:
            command = command.replace(sep, ' ')

        # 规范化用词
        synonyms = {
            '录入': ['录入', '填写', '登记', '新增', '创建'],
            '审核': ['审核', '审批', '复核'],
            '通过': ['通过', '同意', '批准'],
            '驳回': ['驳回', '退回', '拒绝'],
            '金额': ['申请金额', '支付金额'],
            '摘要': ['支付摘要', '收款摘要'],
            '用途': ['支付用途'],
        }

        for standard, variants in synonyms.items():
            for variant in variants:
                if variant != standard and variant in command:
                    command = command.replace(variant, standard)

        return command

    def _split_instructions(self, command: str) -> List[str]:
        """分割为独立指令"""
        # 首先分离组合token
        command = self._separate_combined_tokens(command)

        tokens = command.split()
        parts = []
        current = []
        has_action = False
        has_user = False

        for i, token in enumerate(tokens):
            # 用户标识
            if self._is_user_token(token):
                # 遇到新用户时，如果当前指令有内容，分割
                if current:
                    parts.append(' '.join(current))
                    current = [token]
                    has_action = False
                    has_user = True
                else:
                    current.append(token)
                    has_user = True

            # 操作词
            elif self._is_action_token(token):
                # 如果当前已有操作且没有用户，分割（连续操作词）
                if has_action and not has_user:
                    parts.append(' '.join(current))
                    current = [token]
                    has_action = True
                else:
                    current.append(token)
                    has_action = True

            # 业务类型或要素
            else:
                current.append(token)

        if current:
            parts.append(' '.join(current))

        return parts

    def _parse_single_instruction(self, part: str) -> Instruction:
        """解析单个指令"""
        # 首先将组合词分开，如 "A录入" -> "A 录入", "B审核" -> "B 审核"
        part = self._separate_combined_tokens(part)

        tokens = part.split()
        inst = Instruction()

        pending_element_name = None

        for token in tokens:
            # 用户
            if self._is_user_token(token):
                inst.user = self._extract_user(token)

            # 操作
            elif self._is_action_token(token):
                inst.action = self._extract_action(token)

            # 业务类型
            elif self._is_business_token(token):
                inst.business = self._extract_business(token)

            elif self._try_parse_embedded_element(token, inst):
                continue

            # 要素名或要素值
            elif ':' in token:
                name, value = token.split(':', 1)
                inst.elements[name] = value

            elif pending_element_name:
                if re.match(r'^\d+(?:\.\d+)?(?:元)?$', token) and '金额' in pending_element_name:
                    numeric = token[:-1] if token.endswith('元') else token
                    amount = float(numeric)
                    inst.elements[pending_element_name] = int(amount) if amount.is_integer() else amount
                else:
                    inst.elements[pending_element_name] = token
                pending_element_name = None

            elif self._is_element_name_token(token):
                pending_element_name = token

            # 数字值（可能紧跟在要素名后）
            elif re.match(r'^\d+(?:\.\d+)?$', token) and pending_element_name:
                amount = float(token)
                inst.elements[pending_element_name] = int(amount) if amount.is_integer() else amount
                pending_element_name = None

        return inst

    def _separate_combined_tokens(self, part: str) -> str:
        """分离组合的token"""
        action_words = ['录入', '审核', '通过', '驳回', '修改', '确认']
        element_names = self.element_names

        result = part

        # 分离用户+操作组合（如 "A录入" -> "A 录入"）
        for action in action_words:
            patterns = [
                f'([A-Z])({action})',      # A录入
                f'(用户[A-Z])({action})',  # 用户A录入
            ]
            for pattern in patterns:
                result = re.sub(pattern, f'\\1 \\2', result)

        # 分离操作+操作组合（如 "录入审核" -> "录入 审核"）
        for i, action1 in enumerate(action_words):
            for action2 in action_words:
                if action1 != action2:
                    pattern = f'({action1})({action2})'
                    result = re.sub(pattern, f'\\1 \\2', result)

        # 分离操作+业务组合（如 "录入普通转账" -> "录入 普通转账"）
        business_types_list = list(self.business_types.keys()) + \
                              [alias for aliases in self.business_aliases.values() for alias in aliases]

        for action in action_words:
            for business in business_types_list:
                pattern = f'({action})({business})'
                result = re.sub(pattern, f'\\1 \\2', result)

        # 分离业务+要素组合（如 "普通转账金额300元" -> "普通转账 金额 300元"）
        for business in business_types_list:
            for element_name in element_names:
                pattern = f'({business})({element_name})'
                result = re.sub(pattern, f'\\1 \\2', result)

        # 分离要素名+取值组合（如 "金额300元" -> "金额 300元"）
        for element_name in element_names:
            pattern = f'({element_name})([^\\s]+)'
            result = re.sub(pattern, f'\\1 \\2', result)

        return result

    def _is_user_token(self, token: str) -> bool:
        """判断是否是用户标识"""
        # 直接用户名: A, B, C
        if token.upper() in self.users:
            return True

        # 带"用户"前缀
        if token.startswith('用户') or token.startswith('user'):
            return True

        # 别名查找
        for user_id, aliases in self.user_aliases.items():
            if token in aliases:
                return True

        return False

    def _extract_user(self, token: str) -> str:
        """提取用户标识"""
        if token.upper() in self.users:
            return token.upper()

        if token.startswith('用户'):
            return token[2:].upper()

        if token.startswith('user'):
            return token[4:].upper()

        for user_id, aliases in self.user_aliases.items():
            if token in aliases:
                return user_id

        return token.upper()

    def _is_action_token(self, token: str) -> bool:
        """判断是否是操作词"""
        action_map = {
            '录入': 'CREATE',
            '审核': 'APPROVE',
            '通过': 'APPROVE',
            '驳回': 'REJECT',
            '修改': 'MODIFY',
            '确认': 'CONFIRM',
        }
        return token in action_map

    def _extract_action(self, token: str) -> str:
        """提取操作类型"""
        action_map = {
            '录入': 'CREATE',
            '审核': 'APPROVE',
            '通过': 'APPROVE',
            '驳回': 'REJECT',
            '修改': 'MODIFY',
            '确认': 'CONFIRM',
        }
        return action_map.get(token, token.upper())

    def _is_business_token(self, token: str) -> bool:
        """判断是否是业务类型"""
        if token in self.business_types:
            return True

        for biz_id, aliases in self.business_aliases.items():
            if token in aliases:
                return True

        return False

    def _extract_business(self, token: str) -> str:
        """提取业务类型"""
        if token in self.business_types:
            return token

        for biz_id, aliases in self.business_aliases.items():
            if token in aliases:
                return biz_id

        return token

    def _is_element_name_token(self, token: str) -> bool:
        """判断是否是要素名"""
        return token in self.element_names

    def _try_parse_embedded_element(self, token: str, inst: Instruction) -> bool:
        """解析嵌入在同一 token 中的要素值，例如 '金额300元'。"""
        compact_token = token.replace('：', ':')
        patterns = [
            (r'^金额[:：]?(\d+(?:\.\d+)?)(?:元)?$', '金额', lambda v: int(float(v)) if float(v).is_integer() else float(v)),
            (r'^申请金额[:：]?(\d+(?:\.\d+)?)(?:元)?$', '申请金额', lambda v: int(float(v)) if float(v).is_integer() else float(v)),
            (r'^收款人名称[:：]?(.+)$', '收款人名称', lambda v: v),
            (r'^收款人账号[:：]?([A-Za-z0-9]+)$', '收款人账号', lambda v: v),
            (r'^用途[:：]?(.+)$', '用途', lambda v: v),
            (r'^摘要[:：]?(.+)$', '摘要', lambda v: v),
        ]

        for pattern, element_name, formatter in patterns:
            match = re.match(pattern, compact_token)
            if match:
                inst.elements[element_name] = formatter(match.group(1))
                return True

        return False

    def _complete_instructions(self, instructions: List[Instruction]) -> List[Instruction]:
        """补全缺失信息"""
        current_business = None
        current_workflow = None
        next_node_id = None

        for inst in instructions:
            # 补全业务类型
            if inst.action == 'CREATE' and not inst.business:
                inst.business = self.default_business

            if inst.business:
                current_business = inst.business
                current_workflow = self._resolve_workflow_name(inst.business)
                if inst.action == 'CREATE':
                    next_node_id = None
            elif not current_business and inst.action in ['APPROVE', 'REJECT', 'MODIFY', 'CONFIRM']:
                current_business = self.default_business
                current_workflow = self._resolve_workflow_name(current_business)

            workflow_node = self._resolve_workflow_node(
                current_workflow,
                inst.action,
                next_node_id,
            )

            # 补全用户
            if not inst.user:
                inst.user = (
                    self._resolve_user_from_workflow_node(workflow_node)
                    or self.default_user_mapping.get(inst.action or 'CREATE', 'A')
                )

            # 补全要素值
            if inst.action == 'CREATE' and inst.business:
                template = self.business_types.get(inst.business)
                if template:
                    if '金额' in inst.elements and '申请金额' not in inst.elements:
                        template_element_names = {
                            (element.get('name') or '').strip()
                            for element in template.get('elements', [])
                        }
                        if '申请金额' in template_element_names:
                            inst.elements['申请金额'] = inst.elements['金额']

                    for element in template.get('elements', []):
                        name = element['name']
                        if name not in inst.elements:
                            default = element.get('default_value')
                            if default == 'current_month':
                                default = datetime.now().strftime('%Y-%m')
                            if default:
                                inst.elements[name] = default

            next_node_id = self._get_next_workflow_node_id(
                workflow_node,
                inst.action,
                next_node_id,
            )

        return instructions

    def _resolve_workflow_name(self, business_type: Optional[str]) -> Optional[str]:
        """从业务模板解析 workflow 名称。"""
        if business_type:
            template = self.business_types.get(business_type, {})
            workflow_name = template.get('workflow')
            if workflow_name in self.workflows:
                return workflow_name

        if self.default_workflow in self.workflows:
            return self.default_workflow

        return None

    def _resolve_workflow_node(
        self,
        workflow_name: Optional[str],
        action: Optional[str],
        preferred_node_id: Optional[str],
    ) -> Optional[dict]:
        """根据当前 workflow 游标定位节点。"""
        if not workflow_name or not action:
            return None

        nodes = self.workflows.get(workflow_name, {}).get('nodes', [])
        if not nodes:
            return None

        if preferred_node_id:
            preferred = self._get_workflow_node_by_id(nodes, preferred_node_id)
            if preferred and action in preferred.get('actions', []):
                return preferred
            if preferred_node_id.startswith('end_'):
                return None

        for node in nodes:
            if action in node.get('actions', []):
                return node

        return None

    def _get_workflow_node_by_id(
        self,
        nodes: List[dict],
        node_id: str,
    ) -> Optional[dict]:
        for node in nodes:
            if node.get('id') == node_id:
                return node
        return None

    def _resolve_user_from_workflow_node(self, workflow_node: Optional[dict]) -> Optional[str]:
        if not workflow_node:
            return None

        user_alias = workflow_node.get('user_alias')
        if user_alias in self.users:
            return user_alias

        role = workflow_node.get('role')
        if not role:
            return None

        for user_id, user in self.users.items():
            if user.get('role') == role:
                return user_id

        return None

    def _get_next_workflow_node_id(
        self,
        workflow_node: Optional[dict],
        action: Optional[str],
        current_next_node_id: Optional[str],
    ) -> Optional[str]:
        if not workflow_node or not action:
            return current_next_node_id

        if action in ['APPROVE', 'CONFIRM']:
            return workflow_node.get('approve_next') or workflow_node.get('next')

        if action == 'REJECT':
            return workflow_node.get('reject_next') or workflow_node.get('next')

        if action in ['CREATE', 'MODIFY']:
            return workflow_node.get('next')

        return current_next_node_id

    def _link_data_refs(self, instructions: List[Instruction]) -> List[Instruction]:
        """关联数据引用"""
        last_created_by = None

        for i, inst in enumerate(instructions):
            if inst.action == 'CREATE':
                last_created_by = inst.user

            elif inst.action in ['APPROVE', 'REJECT', 'CONFIRM']:
                if last_created_by:
                    inst.data_ref = {'created_by': last_created_by}

        return instructions

    def parse_to_debug(self, command: str) -> dict:
        """解析并返回中间结果（调试用）"""
        normalized = self._preprocess(command)
        parts = self._split_instructions(normalized)
        raw_instructions = [self._parse_single_instruction(p) for p in parts]
        completed = self._complete_instructions(raw_instructions)
        final = self._link_data_refs(completed)

        return {
            'original': command,
            'normalized': normalized,
            'parts': parts,
            'raw_instructions': [i.to_dict() for i in raw_instructions],
            'completed': [i.to_dict() for i in completed],
            'final': [i.to_dict() for i in final]
        }
