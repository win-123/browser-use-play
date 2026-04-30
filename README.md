# biz-flow-automation

面向 SaaS/ERP 审批页面的浏览器自动化核心实现。仓库只保留核心代码和示例配置，不包含真实环境配置、调试脚本和测试资产。

## 包含内容

- `src/`：核心实现
- `config/*.example.yaml`：示例配置
- `.env.example`：环境变量示例
- `requirements.txt` / `pyproject.toml`：依赖与打包声明

## 安装

```bash
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium
```

或者：

```bash
python3 -m pip install -e .
python3 -m playwright install chromium
```

## 配置

先复制示例配置：

```bash
cp .env.example .env
cp config/env.example.yaml config/env.yaml
cp config/users.example.yaml config/users.yaml
cp config/business_templates.example.yaml config/business_templates.yaml
cp config/workflows.example.yaml config/workflows.yaml
```

然后按你的系统环境补齐：

- `.env`：LLM API Key、用户密码等敏感值
- `config/env.yaml`：目标系统地址、浏览器和模型参数
- `config/users.yaml`：测试用户账号与默认菜单
- `config/business_templates.yaml`：业务模板
- `config/workflows.yaml`：流程节点定义

## LLM Provider

`config/env.yaml` 里通过 `llm_provider` 切换模型提供方。

通用字段：

```yaml
llm_provider: anthropic
llm_model: claude-sonnet-4-6
llm_api_key_env: ANTHROPIC_API_KEY
llm_base_url: null
llm_api_base: null
llm_temperature: 0.2
llm_top_p: null
llm_timeout: 60
llm_max_retries: 5
llm_max_tokens: 4096
llm_reasoning_effort: low
```

常见示例：

```yaml
llm_provider: openai
llm_model: gpt-4o-mini
llm_api_key_env: OPENAI_API_KEY
```

```yaml
llm_provider: zai
llm_model: glm-5.1
llm_api_key_env: ZAI_API_KEY
```

```yaml
llm_provider: openai_compatible
llm_model: your-model-name
llm_api_key_env: YOUR_VENDOR_API_KEY
llm_base_url: https://your-vendor-compatible-endpoint/v1
```

## 运行

解析自然语言指令：

```bash
python3 -m src.cli.main --parse "用户A 录入普通转账 用户B审核"
```

执行完整流程：

```bash
python3 -m src.cli.main "用户A 录入普通转账 用户B审核"
```

## 说明

- 这个公开仓只提交了核心实现。
- 真实 `config/*.yaml`、cookie、测试脚本、调试脚本和测试资产未包含在内。

# 查看用户列表
/biz-user list

# 查看业务模板
/biz-template show 普通转账
```

## 项目结构

```
biz-flow-automation/
├── config/
│   ├── env.yaml              # 环境配置
│   ├── users.yaml            # 用户配置
│   ├── business_templates.yaml # 业务模板
│   ├── workflows.yaml        # 流程配置
│   └── cookies/              # Cookie缓存
│
├── src/
│   ├── core/
│   │   ├── browser_agent.py  # browser-use封装
│   │   └ flow_orchestrator.py # 流程编排
│   │
│   ├── parser/
│   │   └ instruction_parser.py # 指令解析
│   │
│   └ skills/
│   │   └ biz_flow.py         # Skill入口
│   │
│   └ cli/
│   │   └ main.py             # CLI入口
│
└── tests/
    └── test_flow.py          # 测试文件
```

## 工程入口

- `pyproject.toml`：统一项目依赖和测试入口
- `Makefile`：统一安装、校验、测试、解析和执行命令
- `scripts/run.sh`：运行前健康检查和 CLI 启动

## 私有 Skill

项目内已提供一个薄封装私有 skill：

- [skills/biz-flow-private/SKILL.md](/Users/ztl/Downloads/WebProject/biz-flow-automation/skills/biz-flow-private/SKILL.md:1)
- [skills/biz-flow-private/scripts/biz_flow_skill.py](/Users/ztl/Downloads/WebProject/biz-flow-automation/skills/biz-flow-private/scripts/biz_flow_skill.py:1)

这个 skill 不重写业务逻辑，只调用当前项目：

```bash
python3 skills/biz-flow-private/scripts/biz_flow_skill.py validate
python3 skills/biz-flow-private/scripts/biz_flow_skill.py parse "录入审核通过"
python3 skills/biz-flow-private/scripts/biz_flow_skill.py run "用户A 录入普通转账 金额50000 用户B审核"
python3 skills/biz-flow-private/scripts/biz_flow_skill.py users
python3 skills/biz-flow-private/scripts/biz_flow_skill.py templates 普通转账
```

## 通用单据引擎

项目里已经新增一版通用单据录入骨架，核心文件：

- [src/core/form_blueprint.py](/Users/ztl/Downloads/WebProject/biz-flow-automation/src/core/form_blueprint.py:1)
- [src/core/generic_form_engine.py](/Users/ztl/Downloads/WebProject/biz-flow-automation/src/core/generic_form_engine.py:1)
- [docs/generic-form-engine.md](/Users/ztl/Downloads/WebProject/biz-flow-automation/docs/generic-form-engine.md:1)

当前策略是：

- `普通转账` 继续走专项确定性逻辑
- `执行项目立项` 优先走模板驱动的通用表单引擎
- 其他业务继续保留 `browser-use + LLM` 回退路径

## 核心模块说明

### BrowserAgentWrapper

封装 browser-use，提供:
- `login_as_user()` - 用户登录/Cookie管理
- `create_business()` - 录入业务
- `approve_business()` - 审核业务

### FlowOrchestrator

流程编排器:
- 解析自然语言指令
- 管理多用户切换
- 传递上下文（data_id）
- 串联执行各节点

### InstructionParser

指令解析器:
- 分割指令单元
- 提取用户、操作、业务、要素
- 补全缺失信息

## 扩展新业务类型

在 `config/business_templates.yaml` 中添加:

```yaml
业务类型:
  新业务:
    display_name: 新业务名称
    menu:
      name: 菜单名称
    elements:
      - name: 要素1
        required: true
        default_value: 默认值
      - name: 要素2
        required: false
```

## 注意事项

1. **API Key**: 需要配置与 `llm_provider` 对应的 API Key
2. **用户密码**: 建议使用环境变量存储
3. **业务模板**: 根据实际系统调整菜单名和要素
4. **数据定位**: 审核时依赖申请人或数据编号定位

## 开发计划

- [ ] 支持更多业务类型
- [ ] 录制功能（自动生成模板）
- [ ] 执行报告生成
- [ ] 失败重试机制
- [ ] 并行流程支持
