# Sprint Contract — Quant Compass 极简家庭定投账本 UI 重构

- 状态 `Accepted`
- 基线提交 `b5ddd61` · Planner / Generator / Independent Evaluator（`c7892fba-3e79-4b47-a408-404d9c94651d`）
- 验收记录：
  - `python scripts/check_repo_hygiene.py`：退出码 `0`（Line limits / Core imports / i18n parity / Artifacts / Instruction source 5/5 PASS；`PortfolioOptimizer.js` 168 行、`translations.js` 788 行零增量、`App.css` 91 行、全部新文件 `<= 600` 行）。
  - `uv tool run --from ruff==0.14.10 ruff check` & `format --check`：退出码 `0`（112 文件全部通过）。
  - 后端 pytest：`501 passed`（未改动任何后端文件；注：预存 `tests/test_offline_etf.py` 的 2 项 openpyxl/pandas 环境夹具 setup 报错与本次前端变更无关）。
  - 前端 Jest：`10 passed, 10 total`（`89 passed`，含新增 `MinimalistLedger.test.js` 及 `ledgerTranslations.js` 152 对中英键与占位符对称校验）。
  - 前端生产构建：`CI=true npm run build` 退出码 `0`（零警告，已同步至 `backend/static/`）。
  - Chromium Playwright E2E（`e2e/test_golden_journeys.py`）：`9 passed`（`test_cloud_provider_drawer[zh/en]`、E1–E6、`test_agent_drawer_global_access_stale_plan_and_keyboard` 全部通过，零裸翻译键）。
  - 独立契约审计（PASS）与桌面 `1440×900` / 手机 `390×844` 12 视图真机渲染巡检：背景 `#F7F6F2`、0 px 横向溢出、零 Console/Page 错误，并已修复视觉评审提出的 4 项排版与标点细节。
- 关联 [AGENTS.md](../../AGENTS.md)、[Harness](../harness/README.md)、[Evaluator Rubric](../harness/EVALUATOR_RUBRIC.md)、替代 [20261129-ui-decision-workbench-redesign.md](20261129-ui-decision-workbench-redesign.md)

## 目标与范围

- 目标：将现有信息过载的 4 步金融研究工作台重构为面向零金融背景家庭投资者的极简暖白账本界面：
  1. 极简总览首页（`HomeLedger`）：仅展示上次记录的总资产（持仓+现金）、当前长期目标大类占比条，以及「开始本月定投」「调整长期目标」两大任务入口；首次未设目标用户展示 3 步引导卡片。
  2. 每月定投向导（`MonthlyWizard`，可跳转 3 步）：第 1 步输入现有现金、本月新投入、应急底线与直白卖出策略开关（低频例外字段收进「有特殊情况？展开补充」）；第 2 步核对持仓（自动带出上次记录，优先展示有持仓/有目标权重/池外遗留基金，零持仓且零权重折叠）；第 3 步展示渐进式操作清单（顶部 3 项关键数字、条件提示条、可勾选执行的分组行动卡「先卖出→再买入→资金暂存与待到账说明」，以及底部折叠的无需操作基金、大类占比变化、完整 9 列对账单与双语 HTML 导出、风险与口径说明）。
  3. 长期目标向导（`GoalWizard`，2 步）：第 1 步轻卡片式管理基金池（单只基金按需展开「费率与限购」，历史时间范围默认 3 年并折叠）；第 2 步以白话候选卡片翻译后端 4 个目标方案并展示每 10 万元压力估算，保留确认前变更预览（`TargetChangePreview`）与撤销，将有效前沿散点图、风险审计表、完整窗口说明等专业分析收进「专业视图」折叠区。
  4. 历史回测与研究独立（`ResearchHub`）：点击「生成本月操作清单」仅调用 `/api/current_recommendation`，不自动触发 `/api/backtest_strategies`；历史回测、资产诊断与协方差消融移至按需打开的研究中心，并消除重复的 `HistoryWindowBanner`。
  5. 暖白账本视觉、中英文切换与 AI 助手（`AgentDrawer`）：统一暖白纸张色板与浅色 ECharts 主题，同步向导阶段上下文并提供新手快捷提问。
- 允许路径：`docs/contracts/**`、`AGENTS.md`、`frontend/public/index.html`、`frontend/src/**`、`e2e/test_golden_journeys.py`、`backend/static/**`（构建产物）。
- Out-of-Scope：后端路由、算法核心、财务算术、交易约束逻辑、OpenAPI 契约及 `scripts/ratchet_limits.json`。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash 分离，Cash 零收益，超出资产集合的权重或持仓显式报错。（场景：A1、E1、E2、E4）
- [x] 实际持仓、独立 Cash 和新增资金分别入账。成交净额、费用、现金余款和待到账部分可对账。（场景：A1、E1、E2、E4）
- [x] 现金底线、申购/赎回许可、日/月限额和结算时间均约束执行。已有缺口和未到账款可追踪。（场景：E2、E4、E5）
- [x] 已确认目标需经明确操作才可替换。理论目标、本月可执行交易、执行后状态及偏差可区分。（场景：A1、E1、E3）
- [x] 现有订单不重复卖出。研究或求解降级时给出可核实的备用资金安排。（场景：E2、E4；后端计算逻辑零改动）
- [x] 已退出且零暴露的资产不改变活跃资产的采样窗口、收益或风险可用性。（场景：E6；后端采样逻辑零改动）
- [x] 月度建议与回测共享交易规划和记账语义。回测从真实持仓、独立 Cash 和逐期新增资金出发。（场景：A1、R1；回测改为按需调用同一 `/api/backtest_strategies` 接口）

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| `/api/analyze`、`/api/fund_names` | 在长期目标向导中调用，默认展示白话候选卡与条件代理补齐条，专业图表折叠 | 保留原请求体与失败提示，不静默替换 `confirmedTarget` | A1、E3、E6 |
| `confirmedTarget`、`previousConfirmedTarget` | 首页展示已确认目标大类占比；目标向导支持显式预览、确认、撤销 | 沿用现有 `localStorage` 键，刷新恢复，重分析不覆盖 | A1、E3 |
| 账户与持仓状态（`useWorkbenchState`） | 从 `PortfolioOptimizer.js` 抽离状态与视图路由（`home` / `monthly` / `goal` / `research`） | 沿用全部原有 `localStorage` 键、默认值与编辑后失效旧建议保护（`staleRecommendation`） | A1、E1–E5 |
| `/api/current_recommendation` | 月度向导点击生成仅调用此接口，直接展示 API 金额/费用/权重/偏差/原因，前端不重算财务结果 | 保留行动卡与完整 9 列对账单及双语 HTML 导出；编辑账户即失效旧方案与导出 | A1、E1、E2、E4、E5 |
| `/api/backtest_strategies` | 从月度生成解耦，移至 `ResearchHub` 按需点击触发 | 仅展示单份 `HistoryWindowBanner`；失败时在研究中心给出清晰错误提示 | A1、R1 |
| `AgentDrawer` + `AgentContextBuilder` | 暖白视觉重构、新手快捷提问，同步新视图/向导步骤至现有 5 个 `stages` | 保持 `.agent-fab`、`version: 1` 上下文契约及 Gemini/OpenAI 设置恢复不变 | A1、E7 |

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `frontend/src/PortfolioOptimizer.js` | 675 | 只减不增（目标 `< 220`） | 抽离状态至 `hooks/useWorkbenchState.js` 与向导组件 |
| `frontend/src/i18n/translations.js` | 788（上限 790） | 0（不新增键） | 新文案统一写入 `frontend/src/i18n/ledgerTranslations.js` 并加单测校验中英键一致 |
| `frontend/src/App.css` | 140（上限 200） | `<= 200` | 拆分 `styles/tokens.css` 与 `styles/wizard.css` |
| `frontend/src/**` 新增与重构文件 | 新增 / 修改 | 每文件 `<= 600` | `scripts/check_repo_hygiene.py` 强制门禁 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| A0 | 统一门禁 | 仓库根目录 | `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1` | 退出码 `0`：卫生检查、Ruff、后端 pytest、前端 Jest 与构建全部通过 |
| A1 | 极简账本前端单测 | `MinimalistLedger.test.js` 及回归套件 | `cd frontend && npm test -- --watchAll=false` | 覆盖首页空态/已配置态、月度 3 步向导（不自动调回测）、清单勾选与对账折叠、目标白话卡片与专业视图、研究中心按需回测、`ledgerTranslations.js` 中英键一致 |
| E1 | 正常月度投入 | `test_e1_normal_monthly_contribution` | Playwright 走完首页→目标/月度向导 | 行动卡与完整对账单中的买入、费用、Cash 与 API 精确一致 |
| E2 | 限购与现金底线缺口 | `test_e2_purchase_limits_and_cash_reserve_shortfall` | Playwright 配置限购与现金缺口 | 条件预警条、限额原因、缺口与余额可见，无横向溢出 |
| E3 | 重分析与刷新保护 | `test_e3_reanalysis_and_reload_preserve_confirmed_target` | Playwright 重跑分析并刷新 | 已确认目标与未提交编辑完整恢复，候选方案需显式确认 |
| E4 | 双语导出与待到账 | `test_e4_bilingual_report_export` | Playwright 切换英文并导出对账单 | 页面与导出 HTML 费用、权重与条件买入正确，零裸翻译键 |
| E5 | 卖出模式与失效保护 | `test_e5_execution_mode_toggle_contribution_only_vs_rebalance` | Playwright 切换仅新增/允许卖出模式及改现金 | 仅新增模式不产出卖出；修改账户后旧清单失效 |
| E6 | 历史窗口预警与代理补齐 | `test_e6_history_window_warning_and_proxy_backfill` | Playwright 触发窗口偏短预警并一键补齐 | 条件提示条一键应用推荐代理并重新分析 |
| E7 | AI 助手与 420px 移动端 | `test_cloud_provider_drawer`、`test_agent_drawer_global_access_stale_plan_and_keyboard` | Playwright 420px 与桌面抽屉交互 | 快捷入口、全局可达、键盘关闭及供应商设置正常 |
| R1 | 按需历史模拟回测 | 已确认目标且进入 `ResearchHub` | 点击「开始历史模拟回测」 | 按需触发 `/api/backtest_strategies`，展示回测结果且仅有一份历史窗口提示 |
| V1 | 桌面与手机视觉验收 | 生产构建 + 真实浏览器 `1440×900` 与 `390×844` | 浏览首页、月度向导、目标向导、研究中心、AI 抽屉与中英切换 | 暖白账本层级清晰、数字对齐、零横向溢出、零 Console/Page 错误 |

## Pass/Fail 红线和交接

- **Pass** 要求统一门禁、全部 E2E 场景及独立 Evaluator 审查与真实浏览器视觉验收全部通过。
- **Fail** 包括越界改动后端算法/契约、超出文件行数棘轮预算、在前端重算资金/费用/偏差、出现裸翻译键、或任一硬门禁/E2E 场景失败。
- 交接结论：全部适用门禁、9 项 Chromium E2E、独立契约审计与双端视觉巡检均已通过，状态更新为 `Accepted`。
