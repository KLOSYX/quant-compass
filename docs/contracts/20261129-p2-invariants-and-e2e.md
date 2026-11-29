# Sprint Contract — P2 财务不变量属性测试与离线浏览器 E2E 闭环

- 状态：`Accepted`
- 基线提交：`e5c1bd6` · 负责人：`Planner (Coordinator)` / `Generator (property-engineer + e2e-engineer)` / `Evaluator (verifier)`
- 验收记录：主工作区零跳过 `pwsh -NoProfile -File scripts/verify.ps1 -WithE2E` 退出码 `0`（卫生 5/5、Ruff 68 文件、后端 338 项含 `hypothesis==6.170.24` 9 项属性测试、前端 Jest 38 项、生产构建、Chromium E2E 4/4 PASS）；过程中 E1/E4 真实暴露并经方案 A 补齐前端总交易费用展示、双语 HTML 总费用与 `fund_advice[].executable_weight` 权威权重字段。
- 关联规范与量表：[AGENTS.md](../../AGENTS.md)、[ALGORITHM_DESIGN.md](../../ALGORITHM_DESIGN.md)、[Harness README](../harness/README.md)、[Evaluator Rubric](../harness/EVALUATOR_RUBRIC.md)

## 目标与范围

- 目标：将 [EVALUATOR_RUBRIC.md](../harness/EVALUATOR_RUBRIC.md) 的 **Layer B（财务与量化不变量）** 与 **Layer C（真实运行态浏览器 Golden Journeys）** 升级为可自动复现、可进门禁与 CI 的可执行测试资产：
  1. **P2-A（`property-engineer`）**：新增基于 `hypothesis` 的属性测试套件，在随机合法账户与受限场景下自动验证财务不变量并支持最小反例收缩；
  2. **P2-B（`e2e-engineer`）**：新增不依赖线上网络的离线确定性 E2E 服务夹具与 Playwright 浏览器验收套件，覆盖 4 条 Golden Journeys 与零 Console/Page/HTTP 异常断言，并接入 `scripts/verify.ps1/.sh` 可选开关与 CI 并行 job。
- 允许路径：
  - `property-engineer`：`backend/tests/test_financial_invariants_property.py`（若需极简共享夹具可增加 `backend/tests/property_strategies.py`，均须严格遵守 600 行上限，不碰既有热点测试文件）
  - `e2e-engineer`：`e2e/**`、`scripts/verify.ps1`、`scripts/verify.sh`、`.github/workflows/ci.yml`
- Out-of-Scope：
  - 不修改任何生产算法、交易规划或 UI 业务代码（`backend/core/`、`backend/api/`、`frontend/src/`）；若属性测试或 E2E 发现真实生产 Bug，立即记录最小反例并在报告中标红，不得在测试中放宽不变量掩盖缺陷；
  - 不依赖实时 AkShare/外网行情；
  - 不修改 `AGENTS.md`、`CLAUDE.md`、`scripts/ratchet_limits.json`。

## 受影响的金融不变量

- [x] **B1 三桶隔离**：Risk / RiskFree / Cash 分离，Cash 零收益，RiskFree 不抵充 `minimum_cash_reserve`，超出资产集合的权重或持仓显式报错（场景 `P1`）。
- [x] **B2 资金守恒**：固定价格无分红下，期初持仓 + 可用 Cash + 期初应收 + 新增投入 = 执行后持仓 + 执行后 Cash + 执行后应收 + 总费用（残差 `<= 1e-6`）；逐笔买入毛额 = 净入仓 + 买费，卖出资产减少 = 净回款 + 卖费（场景 `P2`）。
- [x] **B3 结算与现金底线**：未到账卖款不可用于当期买入，执行后 `Cash >= 0`，常规交易不扩大现金底线缺口，已有在途卖单不重复卖出（场景 `P3`）。
- [x] **B4 固定目标**：已确认目标经重分析与页面刷新不被静默覆盖，仅在明确确认后变更（场景 `E3`）。
- [x] **B5 零暴露资产隔离**：已退出且目标权重/持仓/交易均为零的资产，其历史日期或质量变化不污染其余账户风险与建议数值（场景 `P4`）。
- [x] **B6 单基金限购隔离**：仅改变单只基金的日/月限额，不串扰其他基金的限额状态标志与独立诊断（场景 `P5`）。
- [x] **B7 在线与回测同源**：对齐同一输入时，实时建议与回测首期经 `plan_month` 生成的交易、费用、Cash、应收和缺口严格一致（场景 `P6`）。
- [x] **B8 降级仍有安排**：全限购、现金缺口、零预算或数据不足时，给出明确可核实的备用安排或字段错误提示，不静默清空（场景 `P3`、`E2`）。

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| 全部后端 API（`/api/*`） | 无契约变更（只读验收与离线夹具注入） | OpenAPI 快照保持零漂移 | `A0` |
| 前端 `localStorage`（已确认目标、编辑态持仓、语言） | 无契约变更，新增真实浏览器持久化与刷新验收 | `page.reload()` 后目标与编辑态保持一致 | `E3`、`E4` |
| `scripts/verify.ps1` / `scripts/verify.sh` | 新增可选 `-WithE2E` / `--with-e2e` 参数，默认路径保持不变 | 默认调用耗时与退出语义完全兼容现有流程 | `A0`、`E1–E4` |

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `backend/tests/test_financial_invariants_property.py` | 新增 | `<= 600` 行 | 如策略构造较长，拆出 `backend/tests/property_strategies.py` |
| `e2e/server_fixture.py`、`e2e/test_golden_journeys.py` | 新增 | 单文件 `<= 600` 行 | 按夹具与测试拆文件，受 Ruff 检查 |
| `scripts/verify.ps1` / `scripts/verify.sh` | 既有脚本 | 仅增量接入可选 E2E 开关 | 不影响 `scripts/check_repo_hygiene.py` 全绿 |
| 既有热点文件（`routes.py`、`PortfolioOptimizer.js` 等） | 基线锁定 | `0` | 禁止修改 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| `A0` | 默认全量门禁 | 合并后的工作区 | `pwsh -NoProfile -File scripts/verify.ps1` 与 `bash scripts/verify.sh` | 零跳过退出 `0`，自动包含新增的 `hypothesis` 属性测试，且总时长可控 |
| `P1–P6` | 财务不变量属性测试 | Hypothesis 确定性 profile（固定示例数、关闭 flaky deadline） | `cd backend && uv run --extra test python -m pytest tests/test_financial_invariants_property.py` | B1/B2/B3/B5/B6/B7 全部属性通过；对至少 1 个不变量注入定向突变可立即触发失败并输出收缩反例 |
| `E1` | Golden Journey 1：正常定投 | 离线确定性多基金数据（含 Risk + RiskFree） | 启动真实 FastAPI + `frontend/build`，Playwright 完整走完加载 → 选点确认 → 填持仓/Cash/新增资金 → 生成建议 | 页面展示买入金额、费用、剩余 Cash 与后端接口响应一致；Console/Page/HTTP 异常均为 `0` |
| `E2` | Golden Journey 2：限购与现金底线缺口 | 离线夹具 + 触发限购与不足 Cash | Playwright 录入限购和低 Cash 并生成建议 | 展示缺口提示、条件买入或备用去向且无排版/渲染报错；异常为 `0` |
| `E3` | Golden Journey 3：重分析与页面刷新 | 已确认目标 + 修改持仓输入 | Playwright 确认目标、改输入、重跑分析并 `page.reload()` | 已确认目标不被新前沿静默替换，编辑态持仓按契约保留；异常为 `0` |
| `E4` | Golden Journey 4：导出报告与中英文切换 | 已生成月度建议状态 | Playwright 切换中/英并触发导出 HTML 报告 | 无裸 i18n key 泄漏，导出文件内容包含与页面一致的语言、金额、费用与权重；异常为 `0` |

## Pass/Fail 红线和交接

- **Pass**：`A0`、`P1–P6`、`E1–E4` 以及 `-WithE2E` / `--with-e2e` 均由独立 Evaluator 实测通过；且 Evaluator 对属性测试与 E2E 各完成至少一次负向突变探针，证明并非空壳通过。
- **Fail**：越界修改生产代码或既有热点文件、E2E 依赖外网导致不可离线复现、任何 Console/Page error 未拦截、属性测试存在跳过/放宽容差掩盖真实 Bug、两路文件产生重叠冲突。
- 交接需包含：worktree 路径、修改文件清单、精确验证命令与实际输出、以及任何发现的基线异常。
