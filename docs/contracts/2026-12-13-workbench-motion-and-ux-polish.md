# Sprint Contract — Quant Compass 工作台前端过渡与交互体验升级

- 状态 `Accepted`
- 基线提交 `c48d151`（初版起点 `042f5dd`） · 负责人 `Planner / Generator / Independent Reviewer`
- 关联 [AGENTS.md](../../AGENTS.md)、[极简暖白账本契约](2026-12-05-minimalist-ledger-ui-redesign.md)、[Harness](../harness/README.md)

## 目标与范围

- 目标：在不破坏暖白账本设计语言、金融不变量、可访问性及现有 E2E 契约的前提下，消除工作台各视图与交互层之间的生硬跳转，建立统一、克制、有空间方向感的过渡与微交互体系：
  1. **顶层视图方向性过渡（`home` ↔ `monthly` ↔ `goal` ↔ `research`）**：通过封装的 View Transitions API（`document.startViewTransition` + `flushSync` + `data-vt` 方向标记）与渐进降级 CSS 入场动画，实现前进/后退/平级切换的平滑过渡；固定顶栏 `.app-header` 与悬浮助手 `.agent-fab` 保持稳定不闪烁；切换后自动滚动归位并路由焦点至目标视图容器或主标题。
  2. **多步向导步骤过渡（`MonthlyWizard` 1↔2↔3、`GoalWizard` 1↔2）**：追踪步骤方向，为步骤切换面板添加前进/后退平滑位移与淡入过渡，优化步骤条激活与完成状态动效。
  3. **抽屉、弹窗与原生折叠面板过渡**：
     - `AgentDrawer` 打开与关闭均采用作用域 View Transition（`drawer-open` / `drawer-close`）实现平滑滑入与滑出，同时保持同步 DOM 挂载/卸载且避免动画中 `translate3d` 造成布局边界浮点精度误差；内部 `chat` / `settings` 切换与新对话气泡平滑进入。
     - `HoldingsImportModal` 打开采用上浮微缩放渐显（`@keyframes` 入场动效），关闭采用作用域 View Transition 平滑退场，输入/核对阶段平滑切换。
     - 原生 `<details>` 折叠面板（`.workbench-drawer`、`.methodology-notes`、`.plain-weights-disclosure`、`.settings-disclosure`、`.import-sources-details`）在 `prefers-reduced-motion: no-preference` 下启用 `::details-content` + `interpolate-size: allow-keywords` 平滑展开/收起；React 条件展开面板（`.settings-panel`、`.fund-card-drawer`、`.target-change-preview`、`.backtest-note-popover`）增加 `@starting-style` / 入场过渡。
  4. **微交互、比例条插值与减弱动态偏好合规**：
     - 资产比例条（`.category-bar-track > span`、`.target-weight-track > span`、`.exposure-track > span`）在拖动 `AllocationPathSlider` 或更新目标时平滑过渡宽度。
     - 按钮、卡片、勾选框、加载骨架屏（暖纸张扫光）增加触感与克制错峰入场，全部空间位移动画严格包裹在 `@media (prefers-reduced-motion: no-preference)` 中，移除 `index.css` 中可能造成闪烁的全局 `0.01ms` 覆盖，改为分级尊重 `prefers-reduced-motion: reduce`。
- 允许路径：`docs/contracts/**`、`frontend/src/**`、`backend/static/**`（生产构建产物）。
- Out-of-Scope：后端 Python 代码、API 契约、财务算术、`frontend/src/i18n/translations.js` 词条逻辑、ECharts 核心配置计算。

## 受影响的金融不变量

本轮仅涉及前端视图过渡、CSS 动画与焦点/滚动体验升级，不修改任何金额、费用、权重、限额、回测或交易规划逻辑：
- [x] Risk / RiskFree / Cash 分离、资金守恒、结算与现金底线、固定目标保护、零暴露资产隔离、限购隔离、在线与回测同源、降级安排：全部保持原样，不改动 `useWorkbenchState` 业务计算与 API 载荷（由既有 `MinimalistLedger.test.js`、`PortfolioOptimizer.regression.test.js` 及 `e2e/test_golden_journeys.py` 验证）。

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、刷新恢复与失败路径 | 验收场景 |
| --- | --- | --- | --- |
| `useWorkbenchState` 视图切换 (`openHome` / `openMonthly` / `openGoal` / `openResearch`) | 直接同步 `setActiveView` → 通过 `runViewTransition` 包装状态更新并附带方向标记 | 不支持 `startViewTransition` 或 `prefers-reduced-motion: reduce` 时直接同步更新并走 CSS 降级；并发快速点击不会产生未捕获 Promise 拒绝 | A1、A2、E1 |
| `AgentDrawer` / `HoldingsImportModal` 开关 | 瞬间挂载/卸载 → 入场 `@starting-style` 动效 + 关闭作用域 View Transition + 同步 `flushSync` 卸载 | 保持 `queryByRole('dialog') === null` 同步语义与 `Escape` 焦点回退不变 | A1、A2、E7 |
| 现有表单、持久化、API 请求 | 无变化 | 全部 `localStorage` 键、翻译键与选择器保持兼容 | A0、E1–E7 |

## 文件行数棘轮预算

| 文件 | 基线行数或新增文件 | 最大允许增量 | 计数门禁与提取计划 |
| --- | --- | --- | --- |
| `frontend/src/PortfolioOptimizer.js` | 193（上限 1544） | `<= 250` | 仅增视图过渡舞台包装与焦点/方向传递 |
| `frontend/src/App.css` | 91（上限 1542） | `<= 150` | 仅增加 `@import './styles/motion.css'`，新动效独立放 `styles/motion.css` |
| `frontend/src/i18n/translations.js` | 790（上限 790） | 0 | 不新增文案键 |
| `frontend/src/styles/motion.css` | 新增文件 | `<= 450` | 统一承载 View Transitions、向导步骤动画、`<details>` 展开与卡片微交互 |
| `frontend/src/utils/viewTransition.js` | 新增文件 | `<= 160` | 统一封装 `startViewTransition`、`data-vt` 状态、`useStepDirection`/`useStepScrollReset` 与 `prefers-reduced-motion` 检测 |

## 可执行验收场景

| ID | 场景 | 固定数据或初始状态 | 运行命令或实际操作 | 期望结果与证据 |
| --- | --- | --- | --- | --- |
| A0 | 统一门禁 | 仓库根目录 | `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1` | 退出码 `0`：卫生检查、Ruff、后端 pytest、前端 Jest 与生产构建全过 |
| A1 | 过渡与减动效单测 | `frontend/src/utils/viewTransition.test.js`（新增）及全量 Jest | `cd frontend && npm test -- --watchAll=false` | 覆盖 `startViewTransition` 正常路径、缺失 API 降级、`prefers-reduced-motion: reduce` 跳过过渡、并发/异常兜底及既有全量套件通过 |
| A2 | E2E 黄金旅程 | Chromium Playwright | `uv run --project backend --locked --extra test --extra e2e python -m pytest e2e/test_golden_journeys.py` | 既有全量 E2E 通过，无焦点丢失、无遮挡点击失败 |
| V1 | 桌面与手机视觉与过渡验收 | 生产构建服务 `http://localhost:8666` | 真实浏览器验证首页→向导→步骤切换→研究→AI 抽屉→导入弹窗→Reduced Motion | 过渡流畅自然、无闪烁/横向溢出、零 Console/Page 错误 |

## Pass/Fail 红线和交接

- **Pass** 要求 `scripts/verify.ps1` 退出码 `0`、新增过渡单测通过、全量 E2E 通过，且真实浏览器巡检无视觉瑕疵与控制台错误。
- **Fail** 包括突破行数棘轮上限、破坏现有 Jest/E2E 语义（如弹窗异步卸载导致测试失败或焦点丢失）、出现横向滚动条溢出、或忽视 `prefers-reduced-motion`。
- 交接与独立复审记录：
  - 独立 PR 评审（`da39634f`）对 `1c3a122` 给出 `APPROVE`（确认 `P1`/`P2`/`Nit` 全部解决；`check_repo_hygiene.py` 5/5 PASS；前端 Jest `15 suites, 123 passed`）。
  - 针对 CI E2E 中 `390px` 移动端抽屉入场动画期间的浮点边界精度误差（`390.00001525878906`），将 `AgentDrawer` 入场改为作用域 View Transition（`drawer-open`），实机复测 `drawer_width=390` 且 `test_agent_drawer_global_access_stale_plan_and_keyboard` 通过。
  - `python scripts/check_repo_hygiene.py`：退出码 `0`（5/5 PASS）。
  - `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1`：退出码 `0`（Ruff 122 文件、后端 pytest `504 passed`、前端 Jest 全量通过、生产构建编译成功）。
  - `uv run --project backend --locked --extra test --extra e2e python -m pytest e2e/test_golden_journeys.py`：全部通过，随后待 GitHub Actions PR 检查全绿后合并至 `master`。
