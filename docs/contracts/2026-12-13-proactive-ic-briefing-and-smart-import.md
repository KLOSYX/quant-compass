# Sprint Contract — 主动现状雷达、月度投委会（IC）简报官与 AI 智能持仓录入

- 状态 `Accepted`
- 基线提交 `4d9a8f8`（`KLOSYX/ling`）
- 验收记录：
  - `python scripts/check_repo_hygiene.py`：退出码 `0`（Line limits / Core imports / i18n parity / Artifacts / Instruction source 5/5 PASS；`routes.py`、`translations.js` 0 增量，`useWorkbenchState.js` `<= 600` 行，全部新文件 `<= 600` 行）。
  - `ruff check` & `ruff format --check`：退出码 `0`（121 文件零告警）。
  - 后端 pytest：`497 passed`（含新增 `test_portfolio_diagnostics.py`、`test_holdings_import.py` 与重构后的本地 Runtime 测试 `test_agent_providers.py`、`test_agent_session_and_routes.py`、`test_openapi_contract.py`）。
  - 前端 Jest：`13 passed, 13 total`（`106 passed`，含 `ProactiveAgent.test.js`、`HoldingsImportModal.test.js` 及 `agentTranslations`/`importTranslations` 中英键 100% 对等校验）。
  - 前端生产构建：`CI=true npm run build` 退出码 `0`（零 ESLint 告警，已同步至 `backend/static/`）。
  - Playwright Chromium E2E（`e2e/test_golden_journeys.py`）：`10 passed`（含本地 Runtime `test_cloud_provider_drawer[zh/en]`、E1–E6、全局抽屉键盘与 `test_e8_smart_holdings_import_and_one_click_cio_brief`，零横向溢出、零 Console/Page 报错、零裸翻译键）。
  - 真实家庭多月资产明细 CSV 离线解析核验：32 行（11 个月份列、3 个家庭角色）0 警告，四桶金额加总精确对账（分毫不差）。
- 关联 [AGENTS.md](../../AGENTS.md)、[Harness](../harness/README.md)、[Evaluator Rubric](../harness/EVALUATOR_RUBRIC.md)、[全工作台 AI Agent 契约](2026-11-29-workbench-ai-agent.md)、[极简家庭定投账本契约](2026-12-05-minimalist-ledger-ui-redesign.md)

## 目标与范围

1. **主动现状雷达 + 月度投委会（IC）简报官**：
   - 本地确定性现状雷达（零静默云端调用、前端零财务重算）：在首页（`HomeLedger`）、月度清单页（`MonthlyRecommendation`）、悬浮球角标（`.agent-fab`）与抽屉顶部呈现状态洞察与一键「生成本月 CIO 复盘简报」入口。
   - 后端补齐纯领域模块 `backend/core/portfolio_diagnostics.py` 与第 6 个只读工具 `get_portfolio_diagnostics`，支持跨月配置漂移变化（收窄 / 扩大 / 持平 / 首次 / 目标变更提示）与组合级隐性风险扫描（高相关性重叠、单一/大类集中度、风险加权回撤/波动热点、现金底线缺口、滞留现金明细、数据质量短板）。
   - 向后兼容地增强 `explain_plan_reconciliation`、`get_decision_history`、OpenAI/Gemini 首轮脱敏状态头（`context_summary.py`）与 `instructions.py`（`workbench-agent-v2`），在右侧抽屉以纯文本安全方式渲染 ①②③④ 4 段结构化简报卡片与衍生追问芯片。
2. **AI 智能持仓录入 + 强制人工二次确认**：
   - 后端新增 `backend/core/holdings_import.py`、`backend/agent/holdings_import_ai.py`、`backend/api/import_models.py`、`backend/api/import_routes.py`，支持多月家庭资产明细 CSV（UTF-8/UTF-8-BOM/GBK/GB18030）上传与粘贴自由文本/表格解析。
   - 严禁 LLM 凭记忆编造 6 位基金代码：所有基金代码均严格核验自工作台基金池或 `core.data._get_fund_list()` 官方目录；截断名与缺失份额后缀行标为 `needs_review` 并返回候选代码；CSV 模糊项 AI 消歧不传金额。
   - 前端新增 `HoldingsImportModal.js` 与 `HoldingsImportReviewList.js`，提供月份列切换、家庭角色筛选、跨渠道同名汇总与展开核对、四桶分类调整、未解决模糊行写入阻断、已有未出现持仓防误清零保护、以及新基金可选同步加入基金池（绝不静默覆盖已确认长期目标）。
3. **本地 Agent Runtime 重构（去云端托管会话）**：
   - 彻底移除对 OpenAI Managed Agents Beta（`client.beta.agents.sessions`）与 Google 实验性 Interactions API（`client.aio.interactions`）的依赖，改为纯本机进程内 `LocalAgentRuntime`（本地多轮历史、本地工具循环、本地即时取消与会话清理）。
   - 仅通过薄适配层 `backend/agent/model_adapters.py` 调用标准 OpenAI-compatible `/chat/completions` 流式接口与标准 Gemini `generate_content_stream` 接口，用户只需配置官方或任意兼容 API Key / Base URL 即可稳定运行；`AgentStatus.retention` 诚实更新为 `"local_session"`。
- 允许路径：`docs/contracts/**`、`backend/core/{portfolio_diagnostics.py,holdings_import.py,audit_store.py}`、`backend/agent/**`、`backend/api/{import_models.py,import_routes.py}`、`backend/main.py`、`backend/tests/**`、`frontend/src/**`、`e2e/test_golden_journeys.py`、`backend/static/**`。
- Out-of-Scope：修改现有投资策略算法、`backend/api/routes.py`、`/api/current_recommendation` / `/api/analyze` / `/api/backtest_strategies` 响应结构、`current_recommendation_replay.json`、`scripts/ratchet_limits.json`、`frontend/src/i18n/translations.js`、自动下单或静默云端调用。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash / PendingCash 四桶严格分离，Cash 零收益；智能录入准确区分风险基金、`RiskFree`、现金 `Cash` 与排除项（公积金/历史零余额）。
- [x] 实际持仓、独立 Cash 与新增资金分别入账；所有对账、跨月漂移与风险诊断均由 `backend/core/` 从 SQLite 只读审计账本（`?mode=ro`）确定性计算，前端禁止重算资金/费用/漂移。
- [x] 历史回撤、波动率与相关性均显式标注为历史估计（`is_historical_estimate`），绝不冒充未来收益或回撤保证；未核验观测序列不编造指标。
- [x] 已确认长期目标需经原显式确认流程才可替换；智能录入加入新基金或更新持仓/Cash 时，仅使旧月度建议变为 `stale`，绝不覆盖 `confirmedTarget`。
- [x] 零静默云端调用与最小隐私暴露：`WorkbenchContext.status_signals` 仅发枚举标签；CSV 模糊项 AI 消歧不传金额；所有智能录入结果必须经过人工二次确认后才写入本地状态。

## API 与契约变更

| 接口或状态 | 变更内容 | 兼容性与安全边界 | 验收场景 |
| --- | --- | --- | --- |
| `WorkbenchContext.status_signals` | 新增可选 `list[SignalCode] \| None = None` | 保持 `version: 1` 向后兼容；仅静态枚举标签；更新 `openapi_contract.json` | A0, A1, A2 |
| `WORKBENCH_TOOLS` | 新增第 6 个只读工具 `get_portfolio_diagnostics`；增强 `explain_plan_reconciliation` 与 `get_decision_history` | 只读 SQLite `?mode=ro`；严守 48 KiB 卡片与 8 KiB 模型投影上限；OpenAI & Gemini 双云兼容 | A1, A2 |
| `POST /api/holdings/parse_import` | 本地解析 CSV / 粘贴文本并输出四桶聚合草稿、候选代码、差额与可选 AI 辅助建议 | 独立 `import_routes.py`；localhost Origin 校验与 256 KiB 上限；无写账本副作用 | A0, A3, E8 |
| `GET /api/holdings/search_funds` | 本地按代码/名称检索官方基金目录返回真实 Top-K 候选 | 只读；零编造代码 | A3, E8 |

## 文件行数棘轮预算

| 文件 | 约束 | 计数门禁与提取策略 |
| --- | --- | --- |
| `backend/api/routes.py` | 0 增量（保持 `<= 1443`） | 导入路由独立置于 `backend/api/import_routes.py` |
| `frontend/src/i18n/translations.js` | 0 增量（保持 `<= 790`） | 新增文案分置于 `agentTranslations.js` 与 `importTranslations.js` |
| `frontend/src/hooks/useWorkbenchState.js` | 保持 `<= 600`（基线 593） | 原子写入纯函数抽离至 `frontend/src/hooks/holdingsImportApply.js` |
| 全部新增与修改源文件 | 每文件 `<= 600` | `scripts/check_repo_hygiene.py` 强制门禁 |

## 可执行验收场景

| ID | 场景 | 运行命令或操作 | 期望结果 |
| --- | --- | --- | --- |
| A0 | 统一门禁 | `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1` | 退出码 `0`（卫生检查、Ruff、pytest、Jest、构建全过） |
| A1 | 组合诊断与跨月漂移 | `cd backend && uv run pytest tests/test_portfolio_diagnostics.py tests/test_agent_tools.py` | 跨月收窄/扩大/首次/目标变更、相关性/集中度/回撤/缺口/滞留/未核验降级与 `?mode=ro` 全通过 |
| A2 | 双云协议与 OpenAPI | `cd backend && uv run pytest tests/test_agent_providers.py tests/test_agent_session_and_routes.py tests/test_gemini_sdk_contract.py tests/test_openapi_contract.py` | 6 工具双云协议通过，OpenAPI 快照仅含预期新增契约 |
| A3 | 智能持仓录入引擎与接口 | `cd backend && uv run pytest tests/test_holdings_import.py` | 样例结构 CSV（多月/多角色/跨渠道合并/截断名/黄金/活期/货基/公积金/0元/GBK）、AI 脱敏消歧与白名单防护全通过 |
| A4 | 前端单测与 i18n 对等 | `cd frontend && npm test -- --watchAll=false` | `ProactiveAgent.test.js`、`HoldingsImportModal.test.js`、`AgentDrawer.test.js` 及全量回归通过，中英键 100% 对等 |
| E7/E8 | Playwright E2E 与视觉巡检 | `uv run pytest e2e/test_golden_journeys.py` + `1440×900` / `390×844` | 一键 CIO 简报与 CSV 智能录入二次确认端到端通过，零横向溢出、零 Console 报错、零裸翻译键 |

## Pass/Fail 红线

- **Pass**：统一门禁、全部后端/前端新增与既有测试、生产构建与 E2E 验收全部通过。
- **Fail**：越界改动 `routes.py`/`translations.js`/核心算法、超出行数棘轮、前端重算财务、LLM 编造基金代码、静默覆盖已确认目标或静默发云端请求、出现裸翻译键或 XSS 风险。
