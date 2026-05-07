# biz-flow-automation

面向 SaaS/ERP 审批页面的浏览器自动化执行引擎。

当前主线是：

- 抓取 `matchingTemplate` / `uidata` / `btnSource` 等接口模板
- 结合运行时 DOM 建立字段、按钮、页签、步骤条映射
- 基于 `fieldid` 做确定性执行

仓库里仍保留旧的 `browser-use + LLM` 路径，作为历史兼容和回退能力，但不再作为新页面、新弹窗、新单据的默认实现方向。

## 当前策略

项目目前并行维护两条执行线：

1. 新主线：接口模板 + DOM 映射 + 确定性执行
2. 兼容线：`browser-use + LLM`

当前约束：

- 新页面、新弹窗、新单据，优先接入新主线
- 历史专项逻辑继续保留，不主动删除
- 旧路线只作为兼容分支和必要时的兜底，不再当作默认建模方式

## 仓库内容

仓库包含：

- `src/`：Python 主实现
- `config/*.example.yaml`：示例配置
- `docs/`：设计说明、模板说明、测试用例说明
- `scripts/`：配置校验、YAML 用例执行、调试脚本
- `tests/`：解析、映射、蓝图、用例执行器和部分 E2E 测试
- `automation/`：SmartPage 的 JS/Playwright 演示实现

公开仓不包含真实环境配置、真实账号密码、真实 cookie 和真实系统测试资产。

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

然后按环境补齐：

- `.env`：LLM API Key、账号密码等敏感值
- `config/env.yaml`：目标系统地址、浏览器、CDP、模型参数
- `config/users.yaml`：测试用户、角色、默认菜单
- `config/business_templates.yaml`：业务模板、字段定义、动作定义
- `config/workflows.yaml`：流程节点和默认审批流

## LLM Provider

项目仍保留 LLM 配置能力，主要用于兼容旧路线和个别回退场景。

`config/env.yaml` 中通过 `llm_provider` 切换模型提供方，常见字段如下：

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

示例：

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

## 常用命令

配置校验：

```bash
python3 scripts/validate_config.py
```

解析自然语言指令：

```bash
python3 -m src.cli.main --parse "用户A 录入普通转账 用户B审核"
```

执行完整流程：

```bash
python3 -m src.cli.main "用户A 录入普通转账 用户B审核"
```

运行自然语言业务场景：

```bash
python3 -m src.cli.main --natural-case "用户A打开“集中支付>>集中支付全景”菜单，录入一条普通转账..."
```

运行测试：

```bash
python3 -m pytest -q
```

通过 `scripts/run.sh` 执行带前置检查的入口：

```bash
bash scripts/run.sh --parse "录入审核通过"
bash scripts/run.sh "用户A 录入普通转账 金额50000 用户B审核"
```

## 核心架构

### 1. 指令层

- [src/parser/instruction_parser.py](src/parser/instruction_parser.py)：把自然语言拆成 `Instruction`
- [src/core/flow_orchestrator.py](src/core/flow_orchestrator.py)：多用户切换、上下文传递、流程串联
- [src/cli/main.py](src/cli/main.py)：CLI 入口

### 2. 页面语义采集与映射

这是当前主线的核心：

- [src/core/capture.py](src/core/capture.py)：采集 `matchingTemplate` / `btnSource` 等运行时 payload
- [src/core/mapping.py](src/core/mapping.py)：把 schema 和 DOM 绑定成运行时映射
- [src/core/executor.py](src/core/executor.py)：只通过 `fieldid` 执行点击和填值
- [src/core/smart_page.py](src/core/smart_page.py)：对外提供高层语义页面接口
- [src/core/matchtemplate_profile.py](src/core/matchtemplate_profile.py)：从模板接口提取字段、动作、依赖画像

### 3. 通用单据引擎

面向模板化单据的确定性录入主路径：

- [src/core/form_blueprint.py](src/core/form_blueprint.py)：合并业务模板和页面模板，生成蓝图
- [src/core/generic_form_engine.py](src/core/generic_form_engine.py)：按蓝图执行字段填充和保存
- [src/core/form_auto_filler.py](src/core/form_auto_filler.py)：底层 Playwright 表单控件操作

### 4. 执行层与兼容层

- [src/core/browser_agent.py](src/core/browser_agent.py)：浏览器生命周期、登录、菜单打开、专项业务流程和兼容回退
- [src/core/llm_compat.py](src/core/llm_compat.py)：兼容不同 LLM provider

## 当前接入状态

业务模板定义在 [config/business_templates.yaml](config/business_templates.yaml)。

当前大致分为三类：

1. 专项确定性逻辑
   - `普通转账`
   - `二级项目(财政)`
   - `其他拨款申请录入(单位)`

2. 模板驱动通用单据引擎
   - `执行项目立项`

3. 历史兼容 / 仍可能走旧回退路径
   - `直接支付`
   - `工资发放`

新增业务时，优先目标是补齐：

- 菜单定义
- `data_field`
- 字段输入类型
- 页面模板画像
- 按钮动作画像

而不是继续扩张无结构的页面探索逻辑。

## 项目结构

```text
biz-flow-automation/
├── config/
├── docs/
├── scripts/
├── skills/
│   └── biz-flow-private/
├── src/
│   ├── cli/
│   ├── core/
│   │   ├── browser_agent.py
│   │   ├── capture.py
│   │   ├── executor.py
│   │   ├── form_auto_filler.py
│   │   ├── form_blueprint.py
│   │   ├── generic_form_engine.py
│   │   ├── mapping.py
│   │   ├── matchtemplate_profile.py
│   │   ├── smart_page.py
│   │   └── yaml_case_runner.py
│   ├── parser/
│   └── quick_entry.py
├── tests/
└── automation/
```

## 工程入口

- `pyproject.toml`：依赖、打包声明、测试入口
- `Makefile`：安装、校验、测试、解析、执行命令
- `scripts/run.sh`：运行前健康检查和 CLI 启动
- `scripts/run_yaml_case.py`：运行 YAML 用例

## 私有 Skill

仓库里带了一个薄封装私有 skill：

- [skills/biz-flow-private/SKILL.md](skills/biz-flow-private/SKILL.md)
- [skills/biz-flow-private/scripts/biz_flow_skill.py](skills/biz-flow-private/scripts/biz_flow_skill.py)

这个 skill 不重写业务逻辑，只调用当前项目入口：

```bash
python3 skills/biz-flow-private/scripts/biz_flow_skill.py validate
python3 skills/biz-flow-private/scripts/biz_flow_skill.py parse "录入审核通过"
python3 skills/biz-flow-private/scripts/biz_flow_skill.py run "用户A 录入普通转账 金额50000 用户B审核"
python3 skills/biz-flow-private/scripts/biz_flow_skill.py users
python3 skills/biz-flow-private/scripts/biz_flow_skill.py templates 普通转账
```

## 设计文档

建议优先阅读：

- [docs/smartpage-spec.md](docs/smartpage-spec.md)
- [docs/generic-form-engine.md](docs/generic-form-engine.md)
- [docs/matchtemplate-locator-catalog.md](docs/matchtemplate-locator-catalog.md)
- [docs/excel-case-template-v3.md](docs/excel-case-template-v3.md)

## 扩展新业务类型

在 `config/business_templates.yaml` 中补充业务模板，优先按模板驱动方式描述字段和动作，例如：

```yaml
business_types:
  新业务:
    display_name: 新业务名称
    menu:
      name: 菜单名称
    entry:
      button:
        name: 新增
    elements:
      - name: 要素1
        required: true
        input_type: text
        data_field: fieldCode1
      - name: 要素2
        required: false
        input_type: select
        data_field: fieldCode2
    actions:
      save:
        button_name: 保存
```

如果页面已经能稳定拿到 `matchingTemplate`，优先补 `data_field`、动作按钮和模板画像，不优先写新的 LLM 探索逻辑。

## 注意事项

1. 真实运行依赖目标 ERP 环境可达
2. 真实登录依赖本地 `.env` 和 `config/*.yaml`
3. 如果配置了 `cdp_url`，项目会优先复用已有 Chromium 会话
4. 当前测试建议使用 `python3 -m pytest`，避免直接 `pytest` 时的导入路径问题
5. 仓库中保留了较多手工调试脚本，它们服务于排障，不代表默认执行主路径
