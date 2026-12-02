# Sprint Contract — 定投工作台解耦、分层相关性候选与可控再平衡

- 状态：`Accepted`
- 基线提交：`f72430e` · 负责人：Planner & Coordinator (Antigravity) / Generators (`backend-coder`, `frontend-coder` via Pi Swarm Codex) / Evaluator (`verifier` via Pi Swarm `#28` + Coordinator 独立终验)
- 关联方案：实施计划 `implementation_plan.md` 与 [MODEL.md](../../analysis/zero_baseline/MODEL.md)

## 目标与范围

- 目标：
  1. **解耦战略目标制定与月度定投执行**：已有兼容 `confirmedTarget` 时，打开/刷新页面无需重跑 `/api/analyze`，直接进入「持仓与预算」生成本月定投建议；增删基金导致目标不兼容时保留原目标并引导局部编辑或复盘，不静默清空。
  2. **可控再平衡与取整收敛修复**：前端提供持久化「允许必要卖出（默认）」/「仅新增资金（不主动卖出）」执行模式切换及 `to_band`（默认）/ `to_target` 回落口径；普通单标的统一改为逐敞口越线触发 + `to_band` 缓冲回落；修复多标的 `amount_step` 向下取整零头与 `math.ceil` 回修导致的 `rounded_sale_search_limit_reached` 假死归零问题；前后端清晰区分 `policy_hold` 与 `planner_unexecutable`。
  3. **去重分层相关性候选与透明风险审计**：战略候选以 `substitute_for` 为权威去重边界，并对未绑定但月收益相关性 $\ge 0.98$ 的标的给出预警与一键关联；默认首次候选采用大类层 + 类内层收缩相关矩阵上的相关空间 ERC（`money_market` + `cash_equivalent` 合并为统一 `liquidity` 大类，附 KKT 误差界证明），保留 MVO 有效前沿与标准 ERC（全池 / 仅风险资产两口径）作对照；并排展示资金权重 vs 样本方差贡献占比（$>50\%$ 标黄预警）及历史最差月份 / 确定性联合下跌压力情景；提供可选手动微调目标入口（仍须经 `TargetChangePreview` 确认）。
- 允许路径：
  - `backend/core/`（新增 `target_candidates.py`、`rebalance_rounding.py`；修改 `rebalancing.py`、`decision.py`、`decision_replay.py`、`execution.py`、`backtest.py`、`recommendation_summary.py`）
  - `backend/api/`（修改 `models.py`、`routes.py`、`presentation.py`）
  - `backend/agent/`（如 `simulation.py` 需透传 `rebalance_trim_mode`）
  - `backend/tests/`（新增 `test_target_candidates.py`、`test_rebalance_rounding.py`；更新 `test_advice_presentation.py`、`test_rebalance_policy.py`、`test_financial_invariants_property.py`、`test_openapi_contract.py`、`snapshots/openapi_contract.json`、`snapshots/current_recommendation_replay.json` 等受影响回归测试）
  - `frontend/src/`（新增 `components/TargetAuditCard.js`、`components/ManualTargetEditor.js`、`i18n/strategyTranslations.js`、`TargetAuditCard.test.js`；修改 `App.js`、`PortfolioOptimizer.js`、`MonthlyRecommendation.js`、`exportPortfolioReport.js`、`LanguageContext.js`、`components/FrontierSection.js`、`components/HoldingsBudgetSection.js`、`i18n/translations.js`、`styles/*.css`、`*.test.js`）
  - `e2e/test_golden_journeys.py`、`analysis/zero_baseline/MODEL.md`、`docs/harness/EVALUATOR_RUBRIC.md`、`docs/contracts/2026-12-01-dca-workflow-and-target-candidates.md`
- Out-of-Scope：
  - 不改动用户工作区已有未暂存删除的三份根目录草稿文档（`ALGORITHM_DESIGN.md`、`EXPERT_REVIEW_BRIEF.md`、`EXPERT_REVIEW_RESPONSE.md`）。
  - 不引入全市场选品、自动下单、收益预测模型、Black-Litterman 或硬编码仓位上下限默认值。
  - 不改变 `backend/agent/` 的 LLM 供应商接入逻辑（仅保持兼容并透传新增字段）。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash 分离，Cash 零收益，超出资产集合的权重或持仓显式报错。（验收场景：A1, A6）
- [x] 实际持仓、独立 Cash 和新增资金分别入账。成交净额、费用、现金余款和待到账部分可对账。（验收场景：A1, A2, A4）
- [x] 现金底线、申购/赎回许可、日/月限额和结算时间均约束执行。已有缺口和未到账款可追踪。（验收场景：A2, A4）
- [x] 已确认目标需经明确操作才可替换。理论目标、本月可执行交易、执行后状态及偏差可区分。（验收场景：A3, A5）
- [x] 现有订单不重复卖出。研究或求解降级时给出可核实的备用资金安排。（验收场景：A2, A4）
- [x] 已退出且零暴露的资产不改变活跃资产的采样窗口、收益或风险可用性。（验收场景：回归门禁 B5）
- [x] 月度建议与回测共享交易规划和记账语义。回测从真实持仓、独立 Cash 和逐期新增资金出发。（验收场景：A2, A4）

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| `PortfolioSettings.rebalance_trim_mode` (`models.py`) | 新增可选字段 `Literal["to_band", "to_target"] = "to_band"` | 向后兼容，缺省为 `"to_band"`；非法值由 Pydantic `extra="forbid"` 显式拒绝（422）；透传至 `ExecutionContext`、`plan_month`、`decision_replay` 与 `backtest_fixed_target` | A2, A4 |
| `POST /api/analyze` 响应新增 `target_candidates` 与 `duplicate_exposure_warnings` | 正常分析返回 `target_candidates: { default_candidate_id: "hierarchical_correlation", candidates: { hierarchical_correlation, mvo_minimum_variance, erc_full_universe, erc_risky_only } }` 与 `duplicate_exposure_warnings: [{ code_a, code_b, name_a, name_b, correlation, suggested_action }]`；`target_only_fallback` 时 `target_candidates` 为 `null`、`duplicate_exposure_warnings` 为 `[]`；质量门禁仅阻断活跃战略标的（同时校验 `status` 与 `corporate_action_coverage_complete`），已绑定替代份额降级不阻断 4 个战略候选 | 保留原 `efficient_frontier`、`recommended_point_index`、`recommended_point_selection` 字段语义兼容；每个候选及每个前沿点均包含统一 `risk_audit`；数据不足/零方差时 `variance_contribution` 标 `unavailable` 不填 0；更新 `openapi_contract.json` | A5, A6 |
| `POST /api/current_recommendation` 响应 `rebalancing` 与 `fund_advice[].reason_code` | `rebalancing` 新增 `policy_decision`（`"policy_hold"` / `"deferred_by_priority"` / `"rebalance_planned"` / `"planner_unexecutable"`）、`trim_mode`、`triggered_exposures`；`fund_advice[]` 新增 `reason_code`（覆盖 `hold_*` / `rebalance_*` 枚举，其他行可为 `null`）供前端表格与 HTML 导出双语本地化 | 明确区分策略决定持有与规划器因限购/取整/无改进未生成卖单；`presentation.py` 保留中文后备 `reason`，UI 与 `exportPortfolioReport.js` 优先按 `reason_code` 翻译；更新 `openapi_contract.json` 与 `current_recommendation_replay.json` | A2, A4 |
| 前端 `confirmedTarget` 兼容与直达执行 (`PortfolioOptimizer.js`, `App.js`, `ManualTargetEditor.js`) | `hasTarget` 不再依赖 `analysisResult`，只要 `confirmedPoint` 与当前 `fundCodes` 兼容（且不含正权重的已绑定替代基金或未启用已归零的合成 `RiskFree`）即直达「持仓与预算」；删除/绑定冲突时不静默清空，提示局部调整或复盘 | 刷新页面直接恢复 `confirmedTarget`、持仓、现金、预算、`rebalanceEnabled`（默认 `true`）与 `rebalanceTrimMode`（默认 `'to_band'`）；手动编辑校验和 = 100% 且须经 `TargetChangePreview` 确认才写入 `confirmedTarget` | A1, A3, A5 |
| 前端 i18n (`i18n/strategyTranslations.js`, `i18n/translations.js`, `LanguageContext.js`) | 新增中英双语键放入独立模块并在 `LanguageContext.js` 合并；补齐 `rebalance_rounded_sale_search_limit_reached`、`rebalance_no_post_fee_tracking_improvement` 与 `advice_reason_*`，并修正 `rebalance_within_band` 文案口径 | 严守 `translations.js <= 790` 行棘轮（实测 `788` 行）及中英键 100% 对等 | A1-A6 |

### 共享 JSON 结构详情（`target_candidates` & `risk_audit`）

每个候选对象（`hierarchical_correlation` / `mvo_minimum_variance` / `erc_full_universe` / `erc_risky_only`）字段结构：
- `id: str`, `method: str`, `weights: dict[str, float]`, `category_weights: dict[str, float]`
- `risk: float | None`, `return: float | None`
- `optimality_verified: bool`, `max_kkt_residual: float | None`
- `macro_bucket_map: dict[str, str]`, `warnings: list[str]`
- `risk_audit: { status: "ok" | "unavailable", portfolio_annualized_volatility: float | None, asset_contributions: [{ code, name, category, capital_weight, variance_contribution, high_concentration }], category_contributions: [{ category, capital_weight, variance_contribution, high_concentration }], concentration_warnings: list[str], worst_historical_months: [{ month, portfolio_return, category_impacts }], deterministic_stress_scenarios: [{ id, shocks, portfolio_return_impact, loss_per_100k }] }`

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 / 上限 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `backend/core/decision.py` | 753 | ≤ 755（净减少） | 抽离两阶段取整循环至 `rebalance_rounding.py` |
| `backend/core/execution.py` | 658 | ≤ 658（净增 ≤ 0） | 复用 `rebalance_rounding.py` 步长余数分配原语 |
| `backend/core/rebalancing.py` | 301 | ≤ 600 | 推广逐敞口触发与 `to_band` 缓冲 |
| `backend/core/backtest.py` | 711 | ≤ 711（净增 ≤ 0） | 仅透传 `rebalance_trim_mode` 保持行数不超限 |
| `backend/core/target_candidates.py` | 新增 | ≤ 600 | 承载去重检测、相关空间 ERC、分层相关性、ERC 对照、风险归因与压力情景 |
| `backend/core/rebalance_rounding.py` | 新增 | ≤ 600 | 承载步长余数分配与单调两阶段卖出取整求解 |
| `backend/api/routes.py` | 1165 | ≤ 1443 | 轻量组装调用 `target_candidates` |
| `frontend/src/PortfolioOptimizer.js` | 570 | ≤ 1544 | 解耦直达执行与模式持久化，视图组件拆至 `components/` |
| `frontend/src/components/TargetAuditCard.js` | 新增 | ≤ 600 | 候选对比、资金 vs 方差贡献表、压力情景、重复敞口一键关联 |
| `frontend/src/components/ManualTargetEditor.js` | 新增 | ≤ 600 | 可选手动微调目标权重面板 |
| `frontend/src/i18n/translations.js` | 788 | ≤ 790 | 新增文案统一放入 `frontend/src/i18n/strategyTranslations.js` |
| `frontend/src/i18n/strategyTranslations.js` | 新增 | ≤ 600 | 独立中英双语词典并在 `LanguageContext.js` 合并 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| A1 | 已有目标直达月度执行 | `localStorage` 预置 `fundCodes` 与兼容 `confirmedTarget` | 刷新页面不点「1. 寻找最优策略」，直接填持仓/现金/预算提交 | 仅发 `POST /api/current_recommendation`（0 次 `/api/analyze`），账目守恒误差 $\le 10^{-6}$ |
| A2 | 仅增量 vs 允许卖出 & 逐敞口 `to_band` | 12 基金账户，敞口 A 超配 +12%、敞口 B 超配 +1%，`band=5%` | 分别以 `rebalance_enabled=false`、`true + to_band`、`true + to_target` 运行 | `false` 时普通卖出 = 0（现金底线修复/退出仍生效）；`true + to_band` 仅卖 A 至 `target + 0.5*band`，B 卖出 = 0；在线与回测首期一致 |
| A3 | 刷新、局部编辑与目标保护 | 已有 `confirmedTarget`，重跑分析或移除基金/手动微调 | 修改权重并取消预览 vs 确认切换；刷新页面 | 取消后目标不变；手动编辑校验和 = 100% 且须确认才写入；刷新后 `rebalanceEnabled` / `rebalanceTrimMode` 与目标均恢复 |
| A4 | 多标的取整收敛与诊断区分 | 12 只基金接收 Stage 2 条件买入，`amount_step=0.01`，含赎回费与申购费 | 运行 `plan_month` 与前端渲染 | 稳定收敛产出合法卖单，不误触发 `rounded_sale_search_limit_reached`；人为制造限购阻塞时 `policy_decision="planner_unexecutable"` 且 UI 明确区分“策略持有”与“规划器未生成卖单” |
| A5 | 去重分层相关性候选与风险审计 | 含货基、同业存单、债基、多只权益（含 1 对复制份额）和黄金 | 运行 `/api/analyze` 及单元测试 | 绑定 `substitute_for` 后复制份额使主敞口权重漂移 `0.00%`；未绑定时报 `duplicate_exposure_warnings`；货基与同业存单合并为 `liquidity`；KKT 残差 $\le 10^{-8}$；方差贡献和 = `100%` 且高集中度（>50%）标黄；MVO/ERC 对照与压力情景准确 |
| A6 | 权益大跌逆周期验证与全量门禁 | 模拟权益单月大跌 10% + 仓库统一门禁 | `pytest` + `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E` | 固定目标下月度建议对大跌权益净买入；`verify.ps1 -WithE2E` 退出码 0，0 Console error |

## Pass/Fail 红线和交接

- **Pass**：`scripts/verify.ps1 -WithE2E` 全绿（含 `check_repo_hygiene.py`、`ruff`、`pytest`、OpenAPI 快照、`Jest`、前端生产构建、Playwright Golden Journeys）、A1–A6 全部具备独立复现证据且未触碰用户未暂存的 3 个草稿删除文件。
- **Fail**：越过允许路径或行数棘轮、破坏任一财务不变量、未解释的 OpenAPI/回放快照漂移、中英 i18n 缺键、或任一场景缺少独立证据。
- **最终交接与验收证据（2026-12-02，Accepted）**：
  - 待验版本：基线 `f72430e` + 合入 `backend-coder` (`5ac4fdd` + `048b57a`) + `frontend-coder` (`63aa112` + `ce7d434` + `ee8a559` + `0faadb9`) + `e2e/test_golden_journeys.py` 与 `docs/harness/EVALUATOR_RUBRIC.md`。
  - 全量统一门禁 `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E`：退出码 `0`（仓库卫生检查 PASS、`ruff check/format` 105 文件通过、后端 `pytest` **488 passed**、前端 `Jest` **8 suites / 71 passed**、前端生产构建成功、Chromium E2E **8 passed**）。
  - 独立验收员 `verifier` 复验（Pi Swarm Board `d1301a4d-671f-4330-90b8-6d3d5424733b` 帖子 `#28`/`#29`）：Layer A PASS、Layer B **8/8 PASS**、Contract Scenarios A1–A6 **6/6 PASS**，此前识别的 3 项 P1 与 1 项 P2 均已闭环复验通过。
  - 实测行数：`decision.py` 491/755、`execution.py` 647/658、`backtest.py` 711/711、`rebalancing.py` 317/600、`rebalance_rounding.py` 358/600、`target_candidates.py` 379/600、`routes.py` 1243/1443、`PortfolioOptimizer.js` 619/1544、`TargetAuditCard.js` 110/600、`ManualTargetEditor.js` 57/600、`translations.js` 788/790、`strategyTranslations.js` 175/600。
