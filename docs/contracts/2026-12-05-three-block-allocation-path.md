# Sprint Contract — 三模块分段线性配置路径与诚实收益-风险展示

- 状态：`Accepted`
- 基线提交：`b5ddd61` · 负责人：Planner（`quant-analyst` & `opus-quant` 跨模型收敛 `#4`–`#8`）/ Backend Generator（`backend-math`）/ Frontend Generator（`frontend-cards`）/ Independent Evaluator（`verifier` `#15`）
- 验收记录：
  - `python scripts/check_repo_hygiene.py`：退出码 `0`（Line limits / Core imports / i18n parity / Artifacts / Instruction source 5/5 PASS）。
  - `ruff check` & `ruff format --check`（116 Python 文件）：退出码 `0`。
  - 后端 pytest（8 个核心套件含 `test_allocation_path`、`test_target_candidates`、`test_openapi_contract`、`test_analyze`、`test_history_proxy`、`test_distribution_provider_schema`、`test_framework_contracts`、`test_monthly_policy`）：**91 passed**。
  - 离线样本外滚动验证（`analysis/zero_baseline/VALIDATION.md`）：增长块 `G` 内扁平 `cov-ERC` 在 15/15 组测试波动率优于 `1/N`；债券块 `B` 内 `cov-ERC` 在 6/6 组全胜；72 个月真实持仓+Cash+费用 DCA 回放中 `path_balanced` 明显优于旧 4 极端基准与等权基线。
  - 前端 Jest（`CI=true npm test -- --watchAll=false`）：**10 套件 / 93 项全通过**。
  - 前端生产构建与静态同步：`CI=true npm run build` 零警告通过，`frontend/build/` 与 `backend/static/` 完全一致。
  - Chromium Playwright E2E（`e2e/test_golden_journeys.py`）：**9/9 项全通过**。
  - 独立浏览器巡检（桌面 `1440×900` & 手机 `390×844`，`zh` & `en`）：零横向溢出、零 Console/Page 错误、零裸翻译键，未回答压力小问题前无默认高亮、回答后精准高亮、滑块 41 点零算术直读后端并正确触发变更预览、专业视图完整展示旧 4 候选及单行局限说明。
- 关联文档：[AGENTS.md](../../AGENTS.md)、[MODEL.md](../../analysis/zero_baseline/MODEL.md)、[VALIDATION.md](../../analysis/zero_baseline/VALIDATION.md)、[2026-12-05-minimalist-ledger-ui-redesign.md](2026-12-05-minimalist-ledger-ui-redesign.md)

## 目标与范围

- 目标：替换在无杠杆中国家庭多资产池（货基+短债+黄金+多只股票）上发生极端/退化的旧 4 候选展示，基于 Tobin (1958) 两基金分离与 Spinu (2013) 尺度不变协方差 ERC 构造三模块连续分段线性路径 $P(s)$，并在同一对齐历史窗口上提供诚实的收益与风险指标（CAGR、最大回撤、最差单月、`growth_down_15` 压力、年化均值 + Newey-West 95% 置信区间、年化波动与历史夏普）：
  1. **三模块划分**：`L`（`money_market`、`cash_equivalent`、`RiskFree`）、`B`（`bond`）、`G`（`equity`、`gold`、`commodity`、`other` 附告警）。独立 `Cash` 始终排除在候选与路径之外。
  2. **模块内求解（离线样本外证据已核验，见 `VALIDATION.md`）**：`w_L` 用相关空间 ERC（支持零方差 `RiskFree`）；`w_B` 用尺度不变 Spinu `cov-ERC`（$C=0.8S+0.2\mathrm{diag}(S)$，$x_C=D^{-1}x_R$）；`w_G` 用扁平（无类目桶分层）尺度不变 Spinu `cov-ERC`。若 `B` 或 `G` 内存在零方差标的，该模块回退至 `corr-ERC`，标 `optimality_verified=false` 并附 `zero_variance_fallback_corr_erc` 告警。
  3. **连续分段线性路径 $P(s)$ 与预计算网格**：$s\in[0,1]$ 在 `L→B` 线性插值；$s\in[1,2]$ 在 `B→G`（`B` 为空时 `L→G`）线性插值，增长仓位 $\alpha=s-1$ 精确无顶层优化器。后端按步长 `0.05` 预计算 $\le 41$ 个已审计路径点（`allocation_path.points`），前端零财务算术。
  4. **主候选卡片与边界池退化**：多资产池展示 `path_conservative` ($\alpha=0.20$)、`path_balanced` ($\alpha=0.50$)、`path_growth` ($\alpha=0.80$)；仅 `G` 池展示 `{path_growth_erc, path_growth_minvar}`（去重）；仅 `D` 池展示 $s\in\{0, 0.5, 1\}$（单模块时去重为 1 卡）；单资产池 1 卡；$T<2$ 回退主标的等权且 `optimality_verified=false`。默认 `default_candidate_id=null`（不预选）。旧 4 候选保留于 `legacy_candidates` 供研究折叠区对照。
  5. **用户已批准的 5 项政策签收**：
     - (i) 替换 `MODEL.md` 原“首次展示 `hierarchical_correlation`”政策，同步落盘本契约与 `MODEL.md`。
     - (ii) 多资产主卡片沿 `B–G` 路由（基于长期久期/信用溢价先验 $\mu_B \ge \mu_L$，历史 NW $t\approx 3\text{–}4$ 但含 2019–24 久期行情且未覆盖赎回冲击，不按样本 $\hat\mu$ 自动切换；滑块仍覆盖 `s∈[0,1]` 货基区间）。
     - (iii) $\alpha\in\{0.20, 0.50, 0.80\}$ 与 `-15%` 增长压力为偏好采样与确定性敏感度展示，非模型校准最优参数。
     - (iv) 扁平 `cov-ERC` 下同类基金数量越多，该大类风险占比越高（卡片详情明示并展示大类风险贡献）。
     - (v) 未回答向导风险损失问题前不设默认推荐（`default_candidate_id=null`），绝不复用未确认的 `max_drawdown_limit=0.20`。
- 允许路径（本阶段后端与模型文档）：
  - `docs/contracts/2026-12-05-three-block-allocation-path.md`
  - `analysis/zero_baseline/MODEL.md`、`analysis/zero_baseline/VALIDATION.md`、`analysis/zero_baseline/validate_allocation_path.py`
  - `backend/core/candidate_metrics.py`（新增）、`backend/core/allocation_path.py`（新增）、`backend/core/target_candidates.py`、`backend/api/routes.py`
  - `backend/tests/test_allocation_path.py`（新增）、`backend/tests/test_target_candidates.py`、`backend/tests/snapshots/openapi_contract.json`
- Out-of-Scope：不修改月度执行/再平衡/会计引擎、不修改有效前沿求解器、不引入未来收益预测模型、不更改 `scripts/ratchet_limits.json`。前端渲染与 E2E 由 `frontend-cards` 在对应路径实现。

## 受影响的金融不变量

- [x] Risk / RiskFree / Cash 分离，Cash 零收益，超出资产集合的权重或持仓显式报错。（验收场景：B1、B3、B5）
- [ ] 实际持仓、独立 Cash 和新增资金分别入账。成交净额、费用、现金余款和待到账部分可对账。（N/A：本变更不修改月度记账与交易规划器，通过回归门禁保证零回归）
- [ ] 现金底线、申购/赎回许可、日/月限额和结算时间均约束执行。已有缺口和未到账款可追踪。（N/A：执行约束逻辑未变动，由 `test_monthly_policy.py` 回归保护）
- [x] 已确认目标需经明确操作才可替换。理论目标、本月可执行交易、执行后状态及偏差可区分。（验收场景：B4、B5；`default_candidate_id=null` 强化不静默预选）
- [x] 现有订单不重复卖出。研究或求解降级时给出可核实的备用资金安排。（验收场景：B2；零方差回退 `corr-ERC` 与 $T<2$ 等权回退均显式标 `optimality_verified=false`）
- [x] 已退出且零暴露的资产不改变活跃资产的采样窗口、收益或风险可用性。（验收场景：B3；`substitute_for` 与零权重资产不改变对齐窗口和模块权重）
- [x] 月度建议与回测共享交易规划和记账语义。回测从真实持仓、独立 Cash 和逐期新增资金出发。（验收场景：离线验证 `VALIDATION.md` §4 DCA 回放）

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| `POST /api/analyze` → `target_candidates` | `default_candidate_id` 由 `"hierarchical_correlation"` 改为 `null`；`candidates` 返回当前池形态的主路径候选（多资产为 `path_conservative`/`path_balanced`/`path_growth`）；新增 `pool_regime`、`pool_notes`、`primary_candidate_ids`、`legacy_candidates`（保留旧 4 候选含新增历史指标）、`allocation_path`（含 `s_min`/`s_max`/`step`/`segments`/`blocks`/`window_months`/`window_start`/`window_end`/`benchmark_rate`/`notes`/`points`） | `target_only_fallback` 时 `target_candidates` 仍为 `null`；每个候选继续保留 `id`/`method`/`weights`/`category_weights`/`risk`/`return`/`optimality_verified`/`max_kkt_residual`/`macro_bucket_map`/`warnings`/`risk_audit` 兼容字段；更新 `openapi_contract.json` | B1–B5 |
| `risk_audit.deterministic_stress_scenarios` | 在原有 `equity_down_15`、`gold_down_15`、`equity_gold_down_15` 后新增第 4 项 `growth_down_15`（全部 `G` 类别含 `equity`/`gold`/`commodity`/`other` 下跌 15%，`loss_per_100k = 15000 * alpha`） | 原有前 3 项 ID、顺序与数值语义不变；任意含 `commodity`/`other` 池上均严格满足线性关系 | B1、B5 |
| 候选与路径点共享字段 | 每点/候选在同一对齐月收益窗口上输出 `s`、`growth_share`、`weights`、`category_weights`、`cagr`、`max_drawdown`、`worst_month`、`annualized_mean`、`mean_ci_low`、`mean_ci_high`（Newey-West SE 滞后 $\lfloor 4(T/100)^{2/9}\rfloor$ 与 $t_{0.975,T-1}$，$T<3$ 为 `null`）、`volatility`、`sharpe`、`window_months`、`window_start`、`window_end`、`growth_down_15`、`optimality_verified`、`max_kkt_residual`、`warnings`、`risk_audit` | 前端直接读取并展示，禁止前端重算权重、波动、CAGR、回撤或压力损失；$T<3$ 时 CI 为 `null`，方差为 0 时 `volatility`/`sharpe` 为 `null` | B1–B4 |

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 / 上限 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `backend/core/candidate_metrics.py` | 新增 | `<= 600` | 承载相关空间 Spinu ERC、Newey-West 95% CI、风险归因与统一历史指标 |
| `backend/core/allocation_path.py` | 新增 | `<= 600` | 承载三模块划分、尺度不变 `cov-ERC`、分段线性路径 $P(s)$ 与主候选生成 |
| `backend/core/target_candidates.py` | 379 | `<= 600` | 在 `_audit` 新增 `growth_down_15`，`build_target_candidates` 委托 `allocation_path.py` 组装主候选与 `legacy_candidates` |
| `backend/api/routes.py` | 1360（上限 1443） | `<= +10`（远低于 1443） | 仅向 `build_target_candidates` 透传 `annual_risk_free_rate=_benchmark_rate(request)` |
| `backend/tests/test_allocation_path.py` | 新增 | `<= 600` | 独立数学证明、恒等式、不变性与全部边界池回归测试 |
| `analysis/zero_baseline/validate_allocation_path.py` | 新增 | `<= 600` | 离线样本外 walk-forward 与 DCA 回放脚本 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| B1 | 数值最优性与代数恒等式 | 含 `L`/`B`/`G` 多资产池（含短债+长债、多只股+金+商品） | `uv run pytest tests/test_allocation_path.py` | 各子问题 KKT $\le 10^{-8}$ 与强凸差距界通过；`B`/`G` 内 $|RC_i/\sum RC - 1/n| \le 10^{-8}$；$w\ge 0, \sum w=1\pm 10^{-12}, |\sum_G w - \alpha|\le 10^{-12}$；$\sigma^2(\alpha)=(1-\alpha)^2\sigma_B^2+2\alpha(1-\alpha)\sigma_{BG}+\alpha^2\sigma_G^2$ 精确成立；`growth_down_15.loss_per_100k == 15000 * alpha`；$s=1$ 连续性；Newey-West CI 独立验算通过 |
| B2 | 全部边界池与降级 | `G`-only、`D`-only（`L+B` / 仅 `L` / 仅 `B`）、`B=∅`（`L+G`）、`L=∅`（`B+G`）、单资产、$T<2$、$T=2$、零方差资产在 `B`/`G`、`other` 类别 | `uv run pytest tests/test_allocation_path.py` | 每种池生成精确卡片集合与去重结果；零方差回退 `corr-ERC` 标 `optimality_verified=False` + `zero_variance_fallback_corr_erc`；$T<3$ 时 `mean_ci_low/high` 为 `None`；$T<2$ 回退主标的等权 `optimality_verified=False` |
| B3 | 不变性与域隔离 | 资产重排、收益率统一缩放、重命名 `G` 子类别（`equity`/`gold`/`commodity`）、绑定 `substitute_for`、包含 `RiskFree` | `uv run pytest tests/test_allocation_path.py` | 排列/尺度/标签不变性精确成立；替代份额零权重且不改对齐窗口；`Cash` 永不出现；`RiskFree` 仅归入 `L` |
| B4 | `/api/analyze` 契约与 OpenAPI 快照 | `test_target_candidates.py`、`test_openapi_contract.py` | `uv run pytest tests/test_target_candidates.py tests/test_openapi_contract.py` | `default_candidate_id is None`，`legacy_candidates` 保留 4 个旧候选，`allocation_path.points` 步长 0.05 且 $\le 41$ 点，OpenAPI 快照零未解释漂移 |
| B5 | 全量后端回归与卫生门禁 | 仓库根目录 | `python scripts/check_repo_hygiene.py` + `ruff` + 后端 pytest 套件 | 卫生检查 5/5 PASS、Ruff 零告警、`test_allocation_path.py`/`test_target_candidates.py`/`test_openapi_contract.py`/`test_analyze.py`/`test_framework_contracts.py`/`test_monthly_policy.py` 全通过 |

## Pass/Fail 红线和交接

- **Pass**：离线 `VALIDATION.md` 证据完备、B1–B5 全部通过、`check_repo_hygiene.py` 5/5 PASS、Ruff 零问题、OpenAPI 快照已同步。
- **Fail**：越过允许路径或行数预算、在 `backend/core/` 引入 FastAPI 依赖、破坏 `Risk`/`RiskFree`/`Cash` 分离、未通过任一数值证明或边界池测试。
- **交接结论**：独立 Evaluator（`verifier` `#15`）判定 **PASS**，全量后端/前端/E2E/双端视觉验收均通过，状态更新为 `Accepted`。
