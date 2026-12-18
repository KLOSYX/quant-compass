# Independent Evaluator Rubric

从待验版本、[仓库指令](../../AGENTS.md) 和 Sprint Contract 开始，复跑实际入口并主动改变一个输入以尝试推翻预期。对照修复前反例时固定其余输入、估值日和数据口径。

逐项打分 `1` 为独立证据支持通过，`0` 为出现反例。`Blocked` 表示缺少必需证据，`N/A` 需记录契约依据。逐层记录 `通过项 / 适用项` 及证据。所有适用硬项均为 `1` 才能签收。保留版本、检查项、复现步骤、预期、实际结果和证据位置。

## Layer A — 确定性门禁

- 在仓库根目录运行 `scripts/verify.ps1` 或 `scripts/verify.sh`。记录命令、退出码和失败子检查，核对改动路径与契约。
- 从实际应用生成 OpenAPI 并与版本化快照比对。逐项核查字段、语义、兼容性与契约，意外差异判失败。
- 按基线和门禁口径检查文件预算与热点增量。检查 `backend/core/` 的 HTTP 依赖方向、API 的计算职责和前端的金额、费用、偏差计算源头。
- 检查中英 i18n 键、插值参数和受影响的界面与报告文案。记录遗失键、错误参数和意外的回退语言。

## Layer B — 财务与量化不变量

| 检查项 | 证伪操作与必须观察到的结果 |
| --- | --- |
| B1 三桶隔离 | 同时输入 Risk、RiskFree 和 Cash。核对 RiskFree 可交易并单独计收益，Cash 独立记账且收益为零。提交池外资产权重，须得到明确错误。 |
| B2 资金守恒 | 固定价格并排除分红等其他外部现金流。期初持仓、可用 Cash、期初应收和新增投入之和，须等于执行后持仓、可用 Cash、应收和费用之和。逐笔核对买入毛额＝净入仓＋买费、卖出资产减少额＝净回款＋卖费，并检查舍入后残差。 |
| B3 结算与现金底线 | 令本期买入依赖未到账卖款，验证到账前无法支用。由低于现金底线的期初状态运行，核对可行修复、剩余缺口和暂存金额。已有在途订单时核查无重复卖出。 |
| B4 固定目标 | 确认目标后，使用可产生不同候选的输入重跑分析并比较已保存目标及推荐使用的权重。目标仅在明确确认后变化。 |
| B5 零暴露资产隔离 | 保持已退出资产的目标权重、持仓及计划交易为零，分别只改变其历史日期或质量标记。对比纯 RiskFree 和混合账户的估值窗口、收益样本、风险数值及可用性。该资产自身的质量警告可单独出现。 |
| B6 单基金限购隔离 | 只更改一只基金的限购，核对其他基金自己的限购状态和诊断。资金重新分配可改变其他基金的建议交易金额，逐笔核对其实际限制。 |
| B7 在线与回测同源 | 对齐日期、期初状态、目标、费用、额度和成交假设，核对实时建议与回测首期经由同一规划规则得到的资金、成交、费用、结算和缺口。用可解释的固定数据区分执行假设差异。 |
| B8 降级仍有安排 | 分别制造数据不足、全限购、无研究候选或求解失败。核对诊断、可行交易、暂存金额及下次评估条件。对非法输入检查明确拒绝和字段提示。 |

## Layer C — 浏览器 Golden Journeys

按 [启动说明](../../AGENTS.md#build-test-and-development-commands) 用待验版本启动统一服务，访问 `http://localhost:8666`。从隔离的浏览器配置和可复现的数据开始，通过实际页面操作。记录数据版本与估值日、页面证据、相关 API 响应及 Console 日志。每条旅程要求 `0` 条 Console error。

1. **正常定投**。加载行情、确认目标、填入真实持仓、单列 Cash 与本月新增资金。生成建议，核对具体交易、总费用、执行后权重、Cash 和未投入金额。
2. **限购与现金底线缺口**。录入限购和不足的 Cash，生成建议。核对费用、额度、资金可用性、剩余现金缺口及备用安排。
3. **重分析与刷新**。保存目标，修改持仓或费用输入，重跑分析并刷新。按契约逐项核对已确认目标、编辑态及对应建议。用可产生不同候选的数据确认保存目标的写入时机。
4. **导出和中英文**。分别在中文和英文下浏览并导出报告。打开产物核对语言、金额、费用、结算状态及目标和执行后权重。

## Failure Mode Catalog

| 失效模式 | 回归反例和验证入口 |
| --- | --- |
| 已退出基金的短历史或不完整数据污染回测或账户风险 | 按 B5 成对比较。先只缩短历史并改变日历覆盖，再单独改变数据质量。跨月度建议、固定目标与适用的滚动回测核对逐期结果。回测入口见 `backend/tests/test_batch2_audit_regressions.py`。 |
| 池外期初持仓被剔除但仍计入投入本金 | 在回测中加入一笔池外持仓，检查固定目标和适用的滚动路径的字段拒绝及本金口径。按 B1、B2、B7 核对。 |
| 限购后的授权新增资金长期闲置或与既有 Cash 混用 | 固定多期投入，先触发限购再恢复可购。按 B2、B3、B7 核对逐期结转、交易和保留资金归属。 |
| 单标的限制串扰或整体无建议 | 对照只有一个基金额度变化、所有基金均限购两组输入，分别按 B6、B8 验证。 |
| 重分析覆盖已确认目标，刷新丢失编辑或报告重算金额 | 复跑 B4 与 Layer C 的重分析、刷新及导出旅程，对照请求、页面、保存状态和导出值。 |
| 规范哈希相同的审计载荷失去计算顺序 | 固定截点，改动原持仓插入顺序并复用相同决策哈希，核对歧义永久阻止试算。另核对有序协方差和行情资产复原，以及基准、假设结果与三张审计表的完整性。复现入口为 [审计回放测试](../../backend/tests/test_decision_replay.py) 和 [试算对账测试](../../backend/tests/test_agent_tools.py)。 |
| 多标的步长向下取整残差导致合法再平衡卖单误触发搜索上限归零，或界面混淆策略持有与规划器受限 | 固定 12 基金多接收方场景（`amount_step=0.01`，含买卖费率）核对步长余数分配与单调向下卖单裁剪正常收敛；人为制造限购/起购阻塞时核对 `policy_decision="planner_unexecutable"` 与界面警示区分。复现入口为 [取整回归测试](../../backend/tests/test_rebalance_rounding.py) 与 [再平衡政策测试](../../backend/tests/test_rebalance_policy.py)。 |
| 重复敞口未去重在矩阵收缩下导致权重膨胀，或跨类波动率 ERC 使货基吞噬权益本金 | 复制相同收益路径基金并绑定 `substitute_for`，核对分层相关性主敞口权重漂移为 `0.00%`；未绑定时报 `duplicate_exposure_warnings`；货基与同业存单归入统一 `liquidity` 大类且 KKT 残差 $\le 10^{-8}$。复现入口为 [目标候选测试](../../backend/tests/test_target_candidates.py)。 |

### 工作台助手回归证据

- 同截点回放逐观察保留时间与 UTC 偏移，并通过原快照和决策哈希核验。覆盖纽约一小时和豪勋爵岛半小时的夏令时切换。见 `backend/tests/test_agent_review_regressions.py`。
- 对账的云端行只投影任务所需字段，完整持仓在本地工具卡核对。波动率及相关性只使用已观测的单日区间。历史成交按实际成交时间排序，兼容日期在旧载荷或审计列中的记录。见同一测试文件。
- 备用分配的原因随基线和试算同时返回。排队停止绑定触发时的请求，提交、失败和后续轮次中 Esc 均可关闭抽屉并返回焦点。见 `backend/tests/test_agent_tools.py` 和 `frontend/src/components/agent/AgentDrawer.test.js`。
- 固定一只基金的原始净值，仅改变同伴报价频率，正常推荐归档及回放须保留该基金的原始日期、指标和最后观察日。历史 Eastmoney 快照缺少原始日期证据时，指标标为不可用。见 `test_archived_quotes_are_independent_of_peer_quote_dates` 和 `test_unversioned_eastmoney_archive_cannot_establish_observation_dates`。
- 仅把已退出且零暴露基金的首个报价移到行情截点之后，核对逐期回测、推荐就绪状态、账户风险及活跃基金波动率保持一致。回放中的退出基金须保留代码、空行情及缺失原因。见 [截点回归测试](../../backend/tests/test_unquoted_exit.py)。

### 首月执行与账本精度（G2/P6）

- 固定同一截点及单位净值，核对推荐、首期回测执行和独立账本归因的金额逐字段精确相等。以 A、B、RiskFree 各持 0.01、0.01、2.00 元补足 2.02 元现金底线时，三笔净卖款应全额记入补储备应收，Cash 仍为零。
- 仅持有 B 0.01 元、新增 2 元、现金底线为 2.01 元时，三处 B 的期末持仓均为零，卖款 0.01 元仍待到账。将底线改为 2.00999 元，核对真实的不足一分的剩余持仓也完整入账。见[固定反例](../../backend/tests/test_plan_ledger_precision.py)及[原 P6 属性测试](../../backend/tests/test_financial_invariants_property.py)。

### Gemini 链、快照与停止确认（G4/G5）

- 对已绑定父节点的子对象，分别返回缺省、正确、显式 null 与空字符串父 ID，核对 SDK 保留的字段存在性。用新的完整快照撤回或改写一个模型步骤，确认客户端收到同一 part 的替换事件，祖先节点的文本仍保留。
- 让运行中的节点持续返回超过 32 KiB 的文本，核对 Stop 发给已知节点且随后 GET 确认终态。同时覆盖取消前已完成的竞态和重复 Stop。见 [Gemini 节点证据测试](../../backend/tests/test_gemini_node_evidence.py)。
- 先收到子节点的后续步骤，再由完整快照补回前面的步骤。按恢复 SSE 的展示坐标读取，祖先文本应在前，子节点按快照顺序排列。把恰好填满本轮 32 KiB 的文本移到较早步骤，核对旧 part 在原坐标撤回，其他 part 保留原坐标和 ID。见同一测试文件。
- 实服曾发送省略 `steps` 的 `interaction.completed` 通知。分别用 `completed` 和 `requires_action` 触发同节点 GET，核对正常连接自动完成、工具结果只回传一次。注入错误 ID、错误父链或不完整的 GET，核对该轮保留未确认状态。见同一测试文件。

- A7-G 首轮曾因额度分支只列 `required`、同层缺少 `properties` 而返回 HTTP 400。检查真实 SDK 序列化的首轮及续接请求，两个分支均声明代码、日限额和月限额。单项、两项及显式 null 分别走本地试算；缺少两种额度或同时指定两种预算应返回 `INVALID_INPUT`。见[出站声明测试](../../backend/tests/test_agent_providers.py)及[本地试算测试](../../backend/tests/test_agent_tools.py)。

### S1 资金与风险反例

- 超配且买方全限购仍可风险减仓，低波动超配只允许独立研究。对照 `backend/tests/test_s1_policy.py`、`test_rebalance_policy.py`。
- 净卖款与未成交挂单分别核对，已到账未授权不能买入或缩小基数导致重复减仓。逐月核查授权对照、期初待收、单位净值、现金缺口及成本，覆盖 `test_frozen_pending_settles_once_and_never_inflates_backtest_nav`、`test_financial_invariants_property.py`。
- 半分费用、负相关极小点、同组共享上限、零持仓退出不冻结其他合资格替代。覆盖 `test_rebalance_rounding.py`、`test_batch2_audit_regressions.py`。浏览器 E4/E5 验证中英文导出没有条件买单、刷新不恢复授权。
- 未确认结转不应被更高优先级状态遮蔽，旧未分类待收按 Q，未成交挂单不永久冻结模拟账户。覆盖 `test_legacy_shadow_pending_is_repair_and_raw_is_immutable`、`test_unconfirmed_carry_warning_independent_of_sell_priority`、`test_simulation_pending_order_expires_without_fill_and_invalid_carry_is_rejected`。
- 回测专用的次期授权开关不能进入本期推荐请求。浏览器曾返回 422，见 `PortfolioOptimizer.regression.test.js` 和 E5。改变开关只作废回测结果。

### 工作台会话冲突

同源标签页共享 owner cookie，独立的 sessionStorage 可能没有会话指针。明确拒绝的请求必须退出 pending，且新标签不能静默继承其他标签的模型上下文。反例为已有会话时新标签首次发送收到 TURN_ACTIVE，清空未触达后端后会反复失败，或容量拒绝被误作待恢复请求。证据见 AgentDrawer.test.js 的 orphan session 与 capacity 场景。

授权进度应绑定工作台抽屉，切换设置与聊天不能丢失取消入口或重复开启登录。反例是两个视图各自持有挂载时的授权状态，切换时丢失轮询。见 AgentDrawer.test.js 的 switching panels 场景。

工具运行状态不能晚于所属轮次结束。反例为收到试算 tool_start 后直接取消或失败，未收到 tool_result 导致摘要和子项持续旋转。见 AgentDrawer.test.js 的 unfinished simulation 场景。

本月明确授权的存量现金在同源、同月重开时必须原额进入请求，清空和跨月不得沿用。反例为填写 80000 后重新挂载，请求值变为 0。见 monthlyCash.test.js 与 test_monthly_cash_survives_reload。

长期目标卡片的使用中状态、预览与撤销必须一致识别方案更新。反例为已确认 80% 增长方案，重算后权重相同但历史区间或年化复利变化，旧版仍禁用选用按钮。见 TargetReselection.test.js 的区间、统计与权重对照场景。

### 在线历史代理

检索按代理生效后的各基金起点判断可延长月数。两只基金各缺 12 和 9 个月时，单补后者增加 0 个月，合补最多增加 12 个月。查找、取消和勾选均不可改写配置。见 ProxySearch.test.js 与 e2e/test_proxy_search.py。

名录缺成立日时，二次资料已能排除的新份额不得占用净值核查名额。收益近似仅用于初筛。重叠期收益放大一倍、早期断月或仅有同期净值均不可拼接。见 test_proxy_search.py。
