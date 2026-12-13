# Sprint Contract — 工作台 Agent Python 代码执行工具与统计运算包

- 状态 `Ready`
- 基线提交 `df94414`（`KLOSYX/isonade`）
- 关联 [AGENTS.md](../../AGENTS.md)、[Harness](../harness/README.md)、[Evaluator Rubric](../harness/EVALUATOR_RUBRIC.md)、[全工作台 AI Agent 契约](2026-11-29-workbench-ai-agent.md)、[主动现状雷达与本地 Agent Runtime 契约](2026-12-13-proactive-ic-briefing-and-smart-import.md)

## 目标与范围

1. **后端统计运算依赖扩充**：
   - 在保留现有 `numpy==2.3.2`、`pandas==2.3.1`、`scipy==1.16.1`、`fastapi`、`openai`、`google-genai`、`akshare` 等已锁定版本不变的前提下，新增常用统计与计量经济计算包：`statsmodels==0.15.0`、`scikit-learn>=1.9.1,<2.0`、`arch==9.0.0`，并更新 `backend/uv.lock`。
2. **受限本地 Python 分析工具 `run_python_analysis`**：
   - 在 `backend/agent/` 新增第 7 个本地只读工具 `run_python_analysis`（`python_analysis.py` + `python_sandbox_runner.py`），供 OpenAI 与 Gemini 双云模型按需调用，执行复杂统计指标（如夏普/索提诺/卡玛比率、历史 VaR/CVaR、多资产相关性与协方差收缩、PCA 因子分解、OLS 回归、平稳性检验、GARCH/Bootstrap 与蒙特卡洛定投模拟等）。
   - 三层沙箱隔离：静态 AST 白名单校验（禁止危险内置函数、私有/双下划线属性逃逸与非白名单模块导入）、`python -I` 独立子进程 + 精简环境变量（剥离 API 密钥、数据库路径与代理变量）+ 空临时工作目录、禁用 pandas/numpy 文件与网络读写并强制执行超时与输出字节上限（卡片 ≤ 48 KiB、模型投影 ≤ 8 KiB）。
   - 可选注入脱敏只读工作台数据（`include_workbench_data=True`）：复用 `core/portfolio_diagnostics.py` 的净值质量校验门禁加载已核验的 `nav_series`/`daily_returns`/`nav_df`/`returns_df` 及非敏感工作台上下文（`assets`、`confirmed_target_weights`、`budget`、`analysis`、`fees_and_limits`、`risk_free_rate`、`as_of`）；严格禁止暴露 `current_holdings`、`executable_holding`、`executable_weight`、`decision_hash` 或数据库路径。
3. **前端安全渲染与双语支持**：
   - 更新 `frontend/src/components/agent/agentTransport.js`（`knownTools` 白名单）、`AgentToolCard.js`（只读纯文本安全展示代码、stdout 与结构化计算结果）、`agent.css` 与 `agentTranslations.js`（100% 中英键对等）。
- 允许路径：`docs/contracts/**`、`backend/pyproject.toml`、`backend/uv.lock`、`backend/core/portfolio_diagnostics.py`、`backend/agent/**`、`backend/tests/**`、`frontend/src/components/agent/**`、`frontend/src/i18n/agentTranslations.js`、`frontend/src/styles/agent.css`。
- Out-of-Scope：修改现有投资策略与执行算法、`backend/api/routes.py`、`backend/api/agent_routes.py` HTTP 路由或 OpenAPI 契约、`scripts/ratchet_limits.json`、`frontend/src/i18n/translations.js`、云端沙箱或写账本/文件/网络能力。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash 分离，Cash 零收益；`run_python_analysis` 为只读计算工具，不修改持仓、确认目标、现金底线或审计账本（仅通过 `?mode=ro` 读取已核验快照）。
- [x] 隐私与账本隔离：沙箱环境变量与注入数据绝不包含 `current_holdings`、精确 `executable_holding` / `executable_weight`、`decision_hash`、API Key 或 SQLite 路径。
- [x] 行情质量与历史估计边界：未核验或未版本化序列（如未核验 `akshare:eastmoney`、截点无报价、占位 `RiskFree`）不进入 `nav_df` / `returns_df`，而是在 `unavailable_assets` 中明示原因；计算结果不得冒充未来收益或回撤保证。

## 文件行数棘轮预算

| 文件 | 约束 | 计数门禁与提取策略 |
| --- | --- | --- |
| `backend/core/portfolio_diagnostics.py` | 保持 `<= 600`（基线 405） | 仅导出既有的净值校验与邻日收益纯函数 |
| `backend/api/routes.py` & `frontend/src/i18n/translations.js` | 0 增量 | 不触碰 |
| 全部新增与修改源文件 | 每文件 `<= 600` | `scripts/check_repo_hygiene.py` 强制门禁；沙箱入口与运行器拆分为 `python_analysis.py` 与 `python_sandbox_runner.py` |

## 可执行验收场景

| ID | 场景 | 运行命令或操作 | 期望结果 |
| --- | --- | --- | --- |
| A0 | 统一门禁 | `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1` | 退出码 `0`（卫生检查、Ruff、pytest、Jest、构建全过） |
| A1 | 统计包与科学计算 | `cd backend && uv run --extra test python -m pytest tests/test_python_analysis.py` | `numpy`/`pandas`/`scipy`/`statsmodels`/`sklearn`/`arch` 均可执行复杂计算，结果与非有限数处理正确 |
| A2 | 沙箱安全与隐私隔离 | `cd backend && uv run --extra test python -m pytest tests/test_python_analysis.py` | 文件读写、网络/系统模块、dunder 逃逸、环境变量密钥、超时与超大输出均被拦截；`current_holdings` 与 `executable_weight` 不可访问 |
| A3 | 双云协议与工具注册 | `cd backend && uv run --extra test python -m pytest tests/test_agent_providers.py tests/test_agent_session_and_routes.py tests/test_agent_tools.py` | 7 个工作台工具在 OpenAI 与 Gemini 协议下校验通过 |
| A4 | 前端渲染与 i18n 对等 | `cd frontend && npm test -- --watchAll=false` | `AgentDrawer.test.js`、`ProactiveAgent.test.js` 覆盖 `run_python_analysis` 卡片渲染与 XSS 安全，中英键 100% 对等 |

## Pass/Fail 红线

- **Pass**：统一门禁、全部后端/前端新增与既有测试、生产构建通过；无现有锁定核心包版本回退或漂移。
- **Fail**：越界修改核心策略或 API 契约、超出行数棘轮、沙箱可读写本地文件/网络/密钥/原始持仓、出现裸翻译键或 XSS 风险。
