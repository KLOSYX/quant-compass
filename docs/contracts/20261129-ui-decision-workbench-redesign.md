# Sprint Contract — Quant Compass 月度决策工作台

- 状态 `Superseded`（已由 [2026-12-05-minimalist-ledger-ui-redesign.md](2026-12-05-minimalist-ledger-ui-redesign.md) 替代）
- 基线提交 `326ab2d` · Planner @coordinator · Generator @ui-coder · Evaluator @verifier
- 验收记录：主工作区 `feat/ui-decision-workbench-redesign` 零跳过运行 `pwsh -NoProfile -File scripts/verify.ps1 -WithE2E` 退出码 `0`（卫生 5/5、Ruff 68 文件、后端 338 项含 `hypothesis==6.170.24` 属性测试与 OpenAPI 4/4、前端 Jest 6 套件 43 项、生产构建、Chromium E2E 4/4 PASS）；独立 Evaluator `@verifier` 完成两轮打回修复（修改账户后隐藏旧建议与导出 E5、移动端 390px 冻结首列及英文表头 `0 px` 重叠）与 1440/1280/390 三分辨率视觉截图核对。
- 关联 [AGENTS.md](../../AGENTS.md)、[Harness](../harness/README.md)、[Evaluator Rubric](../harness/EVALUATOR_RUBRIC.md) 与已批准的 Quant Compass UI 优化实施计划

## 目标与范围

- 把资产配置、目标确认、账户录入及本月执行安排串成可跳转的工作流。生成结果后先展示交易和现金去向，再展示历史回测。
- 允许改动本契约、`frontend/public/index.html`、`frontend/src/**`。
- 范围外包括后端 API、策略、财务计算、交易语义、E2E 夹具、门禁、仓库指令与棘轮配置。

## 受影响的金融不变量

- [x] E1/E2/E4 保留风险资产、RiskFree、Cash、PendingCash 的独立名称、金额、配置信息和原因。
- [x] E1/E4 保留持仓、现有 Cash、新增资金、费用、未使用预算及执行后金额和权重的独立字段。
- [x] E2/E4 检查限购、现金缺口、在途资金及结算后条件买入的可见性。
- [x] E3 保持显式预览、确认和撤销目标的持久化边界。E1/E4 分别展示理论目标、可执行交易和预计执行后状态。
- [x] E2 保留备用安排和诊断。已有订单去重、零暴露资产隔离和实时建议与回测记账同源沿用后端统一门禁。

## API 与前端状态契约

| 接口或状态 | 界面变化 | 兼容性与失败路径 | 验收 |
| --- | --- | --- | --- |
| `/api/analyze`、`/api/fund_names` | 全宽资产表、流程导轨、图表与研究抽屉 | 保留表单选择器、请求和加载失败提示 | A1、E1、E3 |
| `confirmedTarget`、`previousConfirmedTarget` | 目标权重条与切换审查 | 确认后写入、取消保留、重分析及刷新恢复。预览为临时状态 | A1、E3 |
| 编辑中账户和执行设置 | 双资金桶与持仓目标权重 | 保留原存储键、金额单位、默认值及池外持仓修正入口 | E1–E3 |
| `/api/current_recommendation` | 决策优先布局、三组类别敞口、执行后权重和诊断抽屉 | 直接展示 API 字段。缺失的可选权重或敞口用缺失态表示。保留交易表列序、双语导出及关键提示 | A1、E1、E2、E4 |
| `/api/backtest_strategies` | 暖色归因图、冻结审计表首列 | 主比较从用户输入的真实持仓和现金开始。第四张卡以空账户作为对照起点，使用同一后端接口、月度预算和交易约束，界面明确标记起点。保留分析降级路径和失败提示 | A1、E1、E4、V1 |

目标预览保留既有的候选与已确认理论权重的百分点比较。月度执行差额、金额、费用和权重使用推荐接口字段。报告的当前资金明细展示金额，类别占比来自接口。

## 文件行数棘轮预算

| 文件 | 基线行数 | 允许上限 | 提取安排 |
| --- | --- | --- | --- |
| `frontend/src/PortfolioOptimizer.js` | 1544 | 1544，目标约 550 | 四个工作流区块独立组件 |
| `frontend/src/App.css` | 1542 | 200 | 模块化布局、控件、建议与分析样式 |
| `frontend/src/i18n/translations.js` | 790 | 790 | 双语静态键及插值一致 |
| `frontend/src/**` 新增文件 | 新增 | 每文件 600 | 仓库卫生检查 |

## 可执行验收场景

| ID | 场景 | 数据与操作 | 预期证据 |
| --- | --- | --- | --- |
| A0 | 确定性门禁 | 根目录运行 `pwsh -NoProfile -File scripts/verify.ps1 -WithE2E` | 退出 0，路径限定，i18n 键一致 |
| A1 | 新增交互回归 | Jest 使用空工作台及固定 API 响应 | 空态、导轨完成状态与跳转、权重与敞口直接展示、默认折叠、建议先于回测 |
| E1 | 正常投入 | `test_e1_normal_monthly_contribution` | 买入、费用和 Cash 与 API 一致，金额显示至分 |
| E2 | 限购和现金缺口 | `test_e2_purchase_limits_and_cash_reserve_shortfall` | 限额原因、现金缺口和余额可见，根页面无横向溢出 |
| E3 | 重分析与刷新 | `test_e3_reanalysis_and_reload_preserve_confirmed_target` | 已确认目标及编辑态恢复，候选需确认 |
| E4 | 双语导出与结算 | `test_e4_bilingual_report_export` | 页面及导出的费用、权重和条件买入正确，零裸翻译键 |
| E5 | 编辑账户后重新生成 | 生成建议，把期初 Cash 从 ¥370.00 改为 ¥371.00。另在建议请求进行中编辑账户 | 旧方案与导出入口不可用；重新生成后，导出的期初账户与建议来自同一次请求 |
| V1 | 独立视觉验收 | 生产构建、离线浏览器夹具，1440×900、1280×800、390×844 | 走完四步、切换中英、导出，核对布局、独立滚动区域、图表、数字对齐和零 Console/Page 错误。手机交易表横向滚动至权重和原因时，首列基金名称保持可见 |

## Pass/Fail 红线和交接

- Pass 要求统一门禁及所有适用场景有独立证据。路径越界、财务重算、选择器破坏、缺少关键金额或门禁失败判 Fail。
- 通过 Swarm 交接工作树路径、提交 SHA、文件行数、门禁输出及待独立验收项。独立浏览器截图与验收由 @verifier 负责。
