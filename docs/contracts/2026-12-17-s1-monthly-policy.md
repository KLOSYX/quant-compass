# S1 月度决策 v3.4

状态 Accepted · 2026-12-17 Antigravity 第三轮终验 PASS · 基线 d66d6f4051b7efb24b309c5ac8d73726a5ccae6e · Planner/Generator Codex · 独立 Evaluator Antigravity。计划评审会话 958a7d6f-7b13-49dc-acf8-cf423505c33b。实施验收见下方独立评审记录。

## 边界与不变量

用户本轮确认覆盖旧承接规则。固定已确认目标，风险卖出独立于承接，收益不足仅独立提示。全部净卖款本期不可用，不做产品批次管理，默认剩余持仓可卖，手动上限及挂单优先。无日历，无自动交易或目标切换。S2–S7 不在本次。允许 backend/{core,api,agent,tests}、前端 src、e2e、合约、政策与算法/验收文档、受控快照。热点最大增量 0（基线 routes 1368、decision 491、execution 647、backtest 705、walk_forward 991、execution_optimizer 785，其他按 git show 基线实测），新模块依仓库门禁。核心计算，API 适配，UI 只展示。

H 含 RiskFree，C 独立零息 Cash，M 新增，R 保留，A 授权旧现金，L 未授权投资结转含于 C。D=max(0,R-C-M)，U=min(M+A,max(0,C+M-R))。L≤min(C-A,max(0,C+M-R-U))。P、Q 为已成交投资/修复待收，未成交挂单仍在持仓。买入基数 B=max(0,H+U+L+P-max(0,D-Q))。未确认 L 按零入基数且告警。买前基数冻结，非 RF 合格缺口优先，再用 U 余量买 RF，不超目标。现金修复按净需倒推毛款向上取分。实际净值按费用扣减。旧未分类待收作 Q 防重复。D、挂单、P/Q、退出、修复、未确认、禁用时停模型卖出。普通 K=B，K=0 跳过。下期按实持实钱重算，模拟未用授权滚存，普通到账先补底线，默认余款留 L，显式授权对照才可再投。

## 可见与接口

推荐/回测新增 carry_cash、carry_confirmed、pending_investment_proceeds、pending_reserve_proceeds。旧 pending_sale_proceeds 显式键与新键互斥，缺确认默认 false；复用 true 拒绝 422。输出政策版本、投资基数、按原因卖单、风险分析、收益提示、结转/授权，旧条件买单空。4.3 旧原文验哈希只读，冻结输入与行情离线重放。向导只持久化非授权偏好，结转需本期确认；变更失效旧建议。双语 UI、报告、AI 同源。

## 硬验收

1. 目标各半 8/2 万新增 1 万，年波动 20%/0，买 B 1 万；默认半带卖 23900、直接回目标 25000。全限购仍可降波。未授权到账保留基数，平价三期不重复卖 12189。
2. 40/40/20 目标持有 6/2.5/1.5 万，独立 20% 波动，最小达标 9255.55。负相关极小点、替代共享上限、反向删单、24 月门槛。风险用同窗收缩协方差。超配、超目标波动、严格降波三者缺一不可。
3. 6/4 万股与 RF，现金 1 万底线 3 万，修复卖 2 万 RF，实际仍缺 2 万；仅 0.5% 费资产卖 20100.51，限额 1 万余缺 10050。5/3/2 万目标 40/40/20，预算 2 万先 B18000 后 RF2000，B 禁购只买 RF4000。P/Q、L 越界、零预算、旧版兼容、求解与数据降级均有测试。
4. 8/2 万首项零收益，次项 0.8/1.2% 交替 36 月，算术年化差 3.60 个百分点，主卖为零，提示 29000；25 个滚动 12 月终值差均值 3356.31、Bartlett HAC 下界 3351.48 元。至少 35 月，第一月净卖闲置，次月初扣费买入，静态两阶段风险复核。100 档合法篮子反推最小毛卖，29000 上限、0.5% 赎回费、1000 步长反推 28140.70。仅研究，择优偏差明示。
5. 资金逐分守恒、非法输入、历史不足、刷新增量、双语导出及真实 API 由单测/独立 Oracle/E2E 覆盖；本地归档只读影子对比。门禁 scripts/verify.ps1 -WithE2E，OpenAPI 差异、工作树、证据及反例交独立评审，未获证据记 Blocked，失败修复重测后才 Accepted。

## 实施与复核记录

- 决策引擎 `5.0`，政策 `s1-3.4`。资金、费率和历史估算的定义见 [月度执行模型](../../analysis/zero_baseline/MODEL.md)。本次更新仓库政策、README、算法文档与 Evaluator Rubric。原有配置、实际持仓和已确认目标未改动。
- 现金口径由 `core.monthly_cash.capital_for` 统一处理。执行器的 `total_net_sell_proceeds` 为新增净款，`plan_month` 返回的 `pending_sale_proceeds` 是含期初的期末余额。账本覆盖期末两类余额。模拟假设期初未成交挂单本期冻结，期末未成交失效，不扣份额、不造现金。已成交款模拟下期结算。真实使用仍需按实际状态更新。
- `core.rebalancing.choose_sales` 按同一组共用额度，锁定基础买单。反向删单的六资产反例在 D、F 减仓后卖 E 172 元能降波，再卖 A、B、C 后应删除 E。独立因子方差核对见 `test_reverse_deletion_removes_a_previously_useful_sale`。收益提示的模拟买入与费用不入真实订单或账本。
- 4.3 旧记录先以原始内容校验哈希，`recorded_decision` 保留当时结果。未分类待收映射为修复款。新旧引擎不可混作同版本重放。两份本地 4.3 归档经只读连接取出，冻结目标、行情、预算和费用，分别按未确认、已确认及确认后最大非货基持仓市值 ±15% 做八次 5.0 影子计算。旧方案均有卖出，影子方案均无普通卖单。共同历史 29 个月，可估算波动，收益研究样本不足。八次均无卖款复用，买入未超授权，最大对账残差低于 0.000001 元。只改变估值输入，未重估收益历史。未将原始账户、快照、金额或标识交给外部评审。
- OpenAPI 请求在共享设置中增加 `carry_cash`、`carry_confirmed`、`pending_investment_proceeds`、`pending_reserve_proceeds`，分析请求继承字段，不改变目标选择。回测另加 `authorize_settled_next_period`。原有请求字段未删除，旧待收与新字段同时出现或要求当期复用卖款会被拒绝。响应增加政策、结转确认与独立告警、基数、授权、两类待收、风险分析、收益研究及按原因列示的卖单。无条件买单。受控快照已更新。
- 相对基线，受控热点文件行数依次为 routes 1368→1367、decision 491→448、execution 647→641、backtest 705→684、walk_forward 991→966、execution_optimizer 785→785。其余棘轮文件无增长。受影响的测试从旧版条件承接改为实际交易限制、结算和降风险断言。
- 独立评审会话 `e296b209-c15e-4669-897c-a49e2a4effc1`，Antigravity CLI 以只读计划模式审阅所提交的源码、差异及测试。首轮 FAIL。期初待收双计疑点补交账本覆盖写入源码、期初与新增分项及平价三期证据，增加期末总账复核。其余复现项覆盖挂单跨期冻结、旧待收误分类、未确认结转被其他状态遮蔽、越界结转未拒绝及空账户基准确认。新增回归先失败，修复后 104 项专项通过。第二轮代码 PASS，五组问题均关闭。
- 第二轮后，生产构建浏览器验收发现回测授权开关曾随推荐参数提交，导致真实接口拒绝额外字段。已改为独立清除过期回测，请求不携带该开关。新增 Jest 及 E5 请求断言。定向 Jest 29 项、Chromium E1/E2/E4/E5 四条、S1 与 OpenAPI 21 项重新验证通过。完整后端独立重跑 568 项通过。
- `pre-commit run --all-files` 复跑退出 0。其首次修正的两处无关文件尾空行已恢复原样，未纳入本轮修改。新增未跟踪文件另由统一门禁扫描。两项既有 pandas 时区转换警告来自归档时区回归，断言通过。生产构建另有 Node 弃用和浏览器列表更新提示。

### 最终门禁

2026-12-17 在 Windows 仓库根目录运行 `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E`，隔离审计库，退出 0。仓库卫生各项 PASS，Ruff 检查与格式 128 文件通过。后端 pytest 568 通过，前端 Jest 16 套 133 通过，生产构建成功。Chromium 10 条全部通过，耗时 163.75 秒，浏览器夹具断言无 Console error、页面异常及意外外部请求。E2E 使用真实 FastAPI 和生产前端、隔离账户、离线确定性行情，数据截至 2025-12-31，建议时点冻结到下一月。没有验证券商实时可购、真实到账日或未来风险。可复现入口为 `e2e/test_golden_journeys.py` 和 `backend/tests/test_s1_policy.py`。

### 独立签收

评审会话 `e296b209-c15e-4669-897c-a49e2a4effc1`。Antigravity 独立审阅代码和提交的执行证据，门禁由本地工作区执行。以下为终验原文。

> ## 终验结论：**PASS（Accepted）**
>
> ### 复核依据
>
> 1. **新增修复与回归核验**：
>    - `useWorkbenchState.js` 已将回测专用开关 `authorizeNext` 移出推荐入参，改为独立 `useEffect` 仅作废回测状态；`PortfolioOptimizer.regression.test.js` 与 E2E `E5` 均已断言推荐请求不携带 `authorizeNext` / `authorize_settled_next_period`，消除真实接口 422 风险。
>    - `test_reverse_deletion_removes_a_previously_useful_sale` 以六资产双因子+独立残差构造反例，独立验证先卖 D/F 后 E 降波、再卖 A/B/C 后逆序删除冗余 E 且余单均严格降波。
>    - `ledgerTranslations.js` 补齐 `legacy_reserve_pending` 等双语键，与前轮代码复核关闭的 5 项阻断共同构成闭环。
>
> 2. **统一门禁与契约证据**：
>    - `scripts/verify.ps1 -WithE2E` 退出 0：仓库卫生（行数棘轮、核心导入、i18n 一致性、产物、指令源）全 PASS；Ruff 128 文件通过；后端 pytest 568 通过；前端 Jest 16 套 133 通过；生产构建成功；Chromium E2E 10 条全部通过；`pre-commit` 全项通过。
>    - 热点文件行数均不增（routes 1368→1367、decision 491→448、execution 647→641、backtest 705→684、walk_forward 991→966、execution_optimizer 785→785）；工作树变更严格在 S1 允许范围内。
>    - 两份本地 4.3 归档只读脱敏影子对比（8 组）残差 `< 1e-6`、无卖款复用；`AGENTS.md`、`MODEL.md`、`EVALUATOR_RUBRIC.md` 与契约同步更新。
>
> 无剩余阻断项，S1 v3.4 验收通过，签收 **Accepted**。
