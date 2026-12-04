# Sprint Contract — 显式短样本/截断告警、次新基金选择与双通道离线 ETF + 母 ETF 净值历史代理回填

- 状态：`Accepted`
- 基线提交：`a736a3351c77fb0e520f08e9c643e6b5bb80c165` · 负责人：Planner & Coordinator (Antigravity) / Generators (`backend-coder`, `frontend-coder` via Pi Swarm Codex) / Evaluator (`verifier` via Pi Swarm Round 1 + Coordinator 终验闭合)
- 关联方案：工作台短样本定位诊断与用户确认的两项原则（双通道智能择优代理同时用于长期候选与历史回测，全程显式标注代理区间，与真实月度执行完全隔离）

## 目标与范围

- 目标：
  1. **显式短样本与共同起始日截断告警（默认可见、不折叠）**：当共同起始日被少数次新基金显著截断或实际共同样本 `< 36` 个月（3 年）时，在 `FrontierSection` 与 `BacktestSection` 顶部直接弹出默认展开的警告横幅，点名列出拖短区间的基金（代码、名称、最早净值日），并给出解决后的可恢复起始日与可恢复月数。
  2. **给次新基金保留 3 个清晰选择**：用户可在界面中选择（a）一键绑定/搜索绑定历史代理 ETF 回填成立前历史，（b）将其关联为已有老标的的替代标的（同指数/同敞口份额不参与公共起始日截断），（c）显式保留纯真实净值短窗继续分析/定投，不因历史不足 3 年强行阻断每月定投执行。
  3. **双通道离线 ETF + 母 ETF 净值历史代理与质检隔离**：
     - 盘活 `backend/data/purchased_etf.sqlite3`（及 `data/eft_2020_2026/*.zip` 同步工具）实现 1,753 只场内 ETF 本地匹配、模糊搜索接口 `GET /api/offline_etfs` 与零延迟后复权收盘价加载（`close * vendor_factor`）。
     - 自动重叠期质检（`overlap_months >= 6`、`monthly_correlation >= 0.90`、`monthly_tracking_error <= 0.025`）：A 股/商品低溢价 ETF（如 `012643 → 515080.SH`）直接采用离线复权价；QDII 等高溢价 ETF（如 `021189 → 159687.SZ`，二级市场收盘价因最高 `+38.65%` 溢价导致月相关系数仅 `0.575`）被质量门禁拒绝静默拼接，`auto` 模式自动切换并优先采用母 ETF 官方净值总收益（`etf_nav`，`159687` 相关系数 `0.986`）。
     - 严格保真向后链式拼接（只回填 `t < fund_real_start_date`，`t >= fund_real_start_date` 逐日保持真实基金总收益不动），作用于 `/api/analyze`（目标候选与风险审计）和 `/api/backtest_strategies`（含 walk-forward），**绝不**用于 `/api/current_recommendation` 真实账户持仓估值、买卖费率、限购或下单标的计算。
- 允许路径：
  - `backend/core/`（新增 `offline_etf.py`、`history_proxy.py`；修改 `data.py`）
  - `backend/api/`（修改 `models.py`、`routes.py`）
  - `backend/tests/`（新增 `test_offline_etf.py`、`test_history_proxy.py`；更新 `snapshots/openapi_contract.json` 等受影响回归测试）
  - `frontend/src/`（新增 `components/HistoryWindowBanner.js`、`HistoryWindowBanner.test.js`；修改 `PortfolioOptimizer.js`、`components/AssetSetupSection.js`、`components/FrontierSection.js`、`components/BacktestSection.js`、`exportPortfolioReport.js`、`i18n/strategyTranslations.js`、`styles/analysis.css`、受影响回归测试）
  - `e2e/test_golden_journeys.py`、`docs/contracts/2026-12-02-history-window-warnings-and-proxy-backfill.md`
- Out-of-Scope：
  - 不改动用户工作区已有未暂存删除的三份根目录草稿文档（`ALGORITHM_DESIGN.md`、`EXPERT_REVIEW_BRIEF.md`、`EXPERT_REVIEW_RESPONSE.md`）。
  - 不编造或覆盖次新基金成立日之后的任何真实净值；不把代理自动静音注入，也不改变 `/api/current_recommendation` 的真实月度资金、费用和下单标的计算。
  - 不修改 `frontend/src/i18n/translations.js`（维持 `788 / 790` 行棘轮）。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash 分离，Cash 零收益，超出资产集合的权重或持仓显式报错。（`history_proxies` 键超出 `fund_codes` 时 `/api/analyze` 与 `/api/backtest_strategies` 显式 400 拒绝，且实时推荐不受代理污染；验收场景：H5）
- [ ] 实际持仓、独立 Cash 和新增资金分别入账。不适用：本 Sprint 不改交易规划记账原语。
- [ ] 现金底线、申购/赎回许可、日/月限额和结算时间均约束执行。不适用：保持原执行规划逻辑，且不将历史代理传入实盘执行规划。
- [x] 已确认目标需经明确操作才可替换；研究代理与实盘标的一一分离可核查。（绑定/切换代理仅影响研究与回测口径，并完整展示来源、重叠期相关系数、月跟踪误差及拼接区间；验收场景：H2, H4, H5）
- [x] 降级或短样本场景不阻断月度定投执行，只如实警告。（不足 36 个月或保留纯真实净值短窗时仅警示风险，月度执行保持可用；验收场景：H1, H2）
- [x] 已退出且零暴露的资产（以及替代标的）不改变活跃战略标的的采样窗口或假冒瓶颈。（仅统计活跃战略主标的对共同起始日的限制；验收场景：H1, H2）
- [x] `/api/analyze` 与 `/api/backtest_strategies` 使用一致的 `history_proxies` 拼接逻辑与 `history_window` 口径；`t >= inception` 逐日保真，零跳变接缝。（验收场景：H3, H4, H5）

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| `PortfolioSettings.history_proxies` (`models.py`) | 新增可选字段 `history_proxies: Dict[str, HistoryProxySpec] = {}`，其中 `HistoryProxySpec = { proxy_code: str, source: Literal["auto", "etf_nav", "offline_etf_price"] = "auto" }` | 向后兼容，缺省 `{}`；未知键由 Pydantic 拒绝；`proxy` 键不在 `fund_codes` 时 `/api/analyze` 与 `/api/backtest_strategies` 返回 HTTP 400；`/api/current_recommendation` 忽略代理，始终使用纯真实基金净值 | H4, H5 |
| `GET /api/offline_etfs` (`routes.py`) | 新增查询接口：参数 `q: str = ""`、`limit: int = 20`（1..100），返回 `{ catalog: { available, first_price_date, latest_price_date, codes, mapping_codes, zip_updates_detected }, items: [{ etf_code, base_code, name, ipo_date, first_price_date, latest_price_date, price_days, is_qdii }] }` | 当离线 SQLite 不存在时返回 `catalog.available = false` 与 `items = []`，不崩溃；更新 `openapi_contract.json` | H3 |
| `POST /api/analyze` 与 `POST /api/backtest_strategies` 新增 `history_window` | 两接口均返回结构化 `history_window`（含 `/api/analyze` 的 `target_only_fallback` 分支），字段：`requested_start_date`, `requested_end_date`, `actual_start_date`, `actual_end_date`, `common_months`, `truncated_months`, `is_truncated`, `short_sample_level` (`"critical"`/`"warning"`/`"caution"`/`"adequate"`), `needs_attention`, `limiting_funds`, `fund_real_starts`, `replay_start_date`, `replay_end_date`, `replay_months`, `replay_truncated`, `replay_limiting_funds`, `proxy_splices`, `has_proxied_history`, `offline_etf_catalog` | 旧警告 `"注意：部分基金在您选择的开始日期 ..."` 文本原样保留在 `warnings` 中；省略 `start_date` 时按战略主标的最早基线识别 `limiting_funds`；回测出现晚成立持仓/可执行替代基金裁剪时，保留研究窗口并通过 `replay_*` 披露实际回放短窗，且按实际参与资产和实际起点重新判定 `has_proxied_history` | H1, H3, H4, H5 |
| 前端 `fundHistoryProxies` 与 `HistoryWindowBanner.js` (`PortfolioOptimizer.js`, `FrontierSection.js`, `BacktestSection.js`, `AssetSetupSection.js`, `exportPortfolioReport.js`) | `fundHistoryProxies` 持久化至 `localStorage.getItem('fundHistoryProxies')`，删基金时清理；绑定/切换/清除代理直接触发重新分析；`HistoryWindowBanner` 在 `FrontierSection` 与 `BacktestSection` 顶部默认可见展开，展示受限基金、3 项次新基金选择、离线 ETF 搜索与代理来源/相关性证明，并写入 HTML 导出报告 | 仅透传 `history_proxies` 至 `/api/analyze` 和 `/api/backtest_strategies`，绝不让代理污染 `/api/current_recommendation` 的月度实盘建议；拒绝的渠道显示失败指标与一键切换建议渠道（如 `etf_nav`） | H1, H2, H4, H6 |
| 前端 i18n (`i18n/strategyTranslations.js`) | 全部新增中英双语键放入 `strategyTranslations.js`，保持 `zh` 与 `en` 键 100% 对等 | 禁止新增键进入 `translations.js`（维持 788/790 行） | H6 |

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 / 上限 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `backend/core/offline_etf.py` | 新增 | ≤ 450 | 离线 SQLite 读取、zip 同步、名称/指数匹配与搜索 |
| `backend/core/history_proxy.py` | 新增 | ≤ 550 | 重叠质检、向后链式拼接、双通道求解与 `history_window` 构建 |
| `backend/core/data.py` | 1078 | ≤ 1081（净增 ≤ 3） | 仅调用 `apply_history_proxies_to_loaded_data` 钩子并记录 `attrs["history_window_raw"]` |
| `backend/api/models.py` | 140 | ≤ 220 | 增加 `HistoryProxySpec` 与 `PortfolioSettings.history_proxies` |
| `backend/api/routes.py` | 1243 | ≤ 1443 | 增加 `GET /api/offline_etfs` 与组装 `history_window`（尽量用小 helper） |
| `frontend/src/components/HistoryWindowBanner.js` | 新增 | ≤ 350 | 默认可见短样本/截断告警、三选一操作、离线搜索与代理质检展示 |
| `frontend/src/PortfolioOptimizer.js` | 619 | ≤ 1544 | `fundHistoryProxies` 持久化与传入分析/回测 |
| `frontend/src/components/AssetSetupSection.js` | 175 | ≤ 240 | 资产行展示已绑定历史代理标签及一键解除 |
| `frontend/src/components/FrontierSection.js` | 322 | ≤ 360 | 顶部挂载 `HistoryWindowBanner` |
| `frontend/src/components/BacktestSection.js` | 313 | ≤ 350 | 顶部挂载 `HistoryWindowBanner` |
| `frontend/src/exportPortfolioReport.js` | 114 | ≤ 170 | HTML 报告导出包含回测窗口口径与代理来源/质量详情 |
| `frontend/src/i18n/strategyTranslations.js` | 175 | ≤ 600 | 中英双语告警与代理交互词条 |
| `frontend/src/i18n/translations.js` | 788 | ≤ 790（净增 = 0） | 保持不动 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| H1 | 短样本与截断显式告警（默认展开） | 池内包含 `021189`（2024-05-21）及 11 只老基金，请求 5 年起始 `2021-12-02` | 运行 `/api/analyze` 与 `/api/backtest_strategies`；浏览器/RTL/E2E 渲染 | `history_window.is_truncated == True`、`common_months < 36`、`short_sample_level == "warning"`、`limiting_funds` 点名 `021189`（`earliest_daily_date = "2024-05-21"`、`recovered_months_if_resolved`）；前沿与回测顶部默认可见红色/琥珀色告警横幅 |
| H2 | 次新基金 3 个清晰选择 | 同 H1 含次新基金，同时存在更早成立的同类别/主基金与匹配代理 | 前端组件单测 + E2E 点击代理绑定 / 切换替代 / 保留短窗说明 | 可一键绑定建议代理或通过 `/api/offline_etfs` 搜索绑定，可关联已有老基金替代，亦可保留纯真实净值短窗而不阻塞月度定投执行 |
| H3 | 离线 ETF 目录检索、zip 同步与低溢价 A 股直用 | `backend/data/purchased_etf.sqlite3`、`data/eft_2020_2026/*.zip`、`012643 → 515080.SH` | 运行 `test_offline_etf.py` + 实库验证脚本 | `suggest_etf_proxies_for_fund` 与 `/api/offline_etfs` 命中 `515080.SH` / `159687.SZ` / `510310.SH` / `159937.SZ`；`012643` 用 `515080.SH` 离线 `close * vendor_factor` 通过门禁（`corr >= 0.99`），同步与搜索准确可用 |
| H4 | QDII 溢价陷阱拒绝与 `auto` 切换 `etf_nav` | `021189 → 159687.SZ`，对比 `source="offline_etf_price"` 与 `source="auto"` | `test_history_proxy.py` + 真实 12 基金实库回归 | 强制 `offline_etf_price` 时因二级市场溢价失真（`corr < 0.90` / `TE > 2.5%`）返回 `status="rejected_quality"`、`recommended_alternative_source="etf_nav"`，绝不静默拼接；`auto` 自动选 `etf_nav`（`corr ~ 0.986`）通过门禁，12 基金公共历史从 32 个月延至 48 个月（2022-12-31 起） |
| H5 | 链式拼接保真性与实时定投完全隔离 | 合成与真实序列，`t >= t0` 为真实基金，`/api/current_recommendation` | `test_history_proxy.py` + API 契约测试 | `t >= t0` 逐日净值完全等于原基金净值；接缝处零跳变；`t < t0` 日收益严格等于代理日收益；`/api/current_recommendation` 对是否传 `history_proxies` 返回完全一致的下单与估值；非池内 `history_proxies` 键返回 400 |
| H6 | 双语、快照、棘轮与全门禁 | 全量仓库 | `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E` | 退出码 `0`：hygiene（含 `data.py <= 1081`, `translations.js <= 790`）、ruff、backend pytest、Jest、build、Chromium E2E 全绿，0 console error，0 raw i18n keys |

## Pass/Fail 红线和交接

- **Pass** 要求统一门禁 `verify.ps1 -WithE2E` 退出码 `0`、实库（`purchased_etf.sqlite3` + `021189` / `012643`）实测与合成单测全过、H1–H6 全部有独立通过证据。
- **Fail** 包括任一行数棘轮突破（尤其是 `data.py > 1081` 或 `translations.js > 790`）、`backend/core` 出现 HTTP 依赖、高溢价 QDII 二级市场收盘价未经门禁就被静默拼接、成立日后真实净值被修改、或 `/api/current_recommendation` 实盘执行被代理数据改动。

## 最终验收与实测证据（2026-12-04）

- **全量统一门禁**：`powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E` 退出码 **`0`**：
  - `scripts/check_repo_hygiene.py`：5/5 PASS（`offline_etf.py` `350/450`、`history_proxy.py` `374/550`、`data.py` `1080/1081`、`models.py` `157/220`、`routes.py` `1331/1443`、`HistoryWindowBanner.js` `187/350`、`PortfolioOptimizer.js` `675/1544`、`AssetSetupSection.js` `180/240`、`FrontierSection.js` `324/360`、`BacktestSection.js` `318/350`、`exportPortfolioReport.js` `157/170`、`strategyTranslations.js` `281/600`、`translations.js` `788/790` 零修改）
  - `ruff check` & `ruff format --check`：109 个 Python 文件全部通过
  - 后端 `pytest`：**500 passed**（含 `test_history_proxy.py` 10 项、`test_offline_etf.py` 2 项、`test_openapi_contract.py` 6 项）
  - 前端 Jest：**9 suites, 84 passed**（含 `HistoryWindowBanner.test.js`、`DecisionWorkbench.test.js`、`PortfolioOptimizer.regression.test.js`）
  - 前端生产构建：`npm run build` 编译成功
  - Chromium E2E（`e2e/test_golden_journeys.py`）：**9 passed**（含 `test_e6_history_window_warning_and_proxy_backfill`，0 console error，0 裸 i18n 键）
- **实库与独立反例闭合核验**：
  - 独立 `@verifier` 首轮（面板 `8d7545bb-bb5d-4806-89bc-2e466aa23d41` `#14`）已独立确认 H3/H4/H5/H6 PASS 与 12 只实盘基金（截至 `2026-12-02`）实测结果：`012643 → 515080.SH` 离线复权价 54 个重叠月相关系数 `0.9974`、月 TE `0.39%`；`021189 → 159687.SZ` 离线二级市场价格相关系数 `0.5705`、月 TE `6.38%` 被门禁拒绝（新增 0 行并建议 `etf_nav`），`auto`/`etf_nav` 采用母 ETF 净值通过门禁（相关系数 `0.9875`、月 TE `0.78%`），12 基金公共样本由 `2024-05-31`（31 个已完成月末）延至 `2022-12-31`（48 个月），walk-forward 返回 `ok`，`/api/current_recommendation` 响应零字段差异。
  - 首轮 4 项反例及回放裁剪 `has_proxied_history` 边角全部修复并经回归测试及 `@verifier` 复现脚本（`clipped.py`、`b5.py`、`choices.py`）实跑通过：
    1. H1：`clipped.py` 与 `test_clipped_replay_after_fund_inception_clears_has_proxied_history` / `test_omitted_start_date_still_identifies_limiting_fund` 验证双窗口展示、省略 `start_date` 瓶颈识别及回放起点裁剪后 `has_proxied_history = False`。
    2. H2：`choices.py` 与 `HistoryWindowBanner.test.js` 验证同月成立新基金均可看到较早老主基金 `990001`。
    3. B5：`b5.py` 与 `test_exited_zero_exposure_proxy_does_not_taint_account_history` 验证已退出零暴露资产不污染账户级 `has_proxied_history`。
    4. Layer A：`choices.py` 与 `HistoryWindowBanner.test.js` 验证 `overlap_quality_failed` 在中/英文页面与 HTML 导出全本地化，滚动回测区显式披露事后重叠期验证前提。
  - 3 份原有未暂存根目录草稿删除（`ALGORITHM_DESIGN.md`、`EXPERT_REVIEW_BRIEF.md`、`EXPERT_REVIEW_RESPONSE.md`）全程保持未改动、未恢复。
