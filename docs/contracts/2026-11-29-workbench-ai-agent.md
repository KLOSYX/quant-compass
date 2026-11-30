# Sprint Contract — Quant Compass 全工作台 AI Agent

- 状态 `Ready`。P0 契约可交接。临时锁定环境的 SDK 核验通过，P1 仓库环境复验及 A7 实服联调待取证。
- 基线 `e68c0e92b3ed8c3abac1524367118cf446a26012`。开工时 `git status --porcelain=v1 --branch` 仅返回 `## master...origin/master`，工作树干净。
- 负责人 `@planner`（P0）、`@coder`（P1/P2）、`@verifier`（P3 独立验收），由 `@coordinator` 派发和签收。
- 输入为 `Downloads/Quant-Compass-Agent-Implementation-Plan.md`、Antigravity `implementation_plan.md`、[仓库指令](../../AGENTS.md) 和 [Harness](../harness/README.md)。资金与执行沿用 [算法设计](../../ALGORITHM_DESIGN.md)。两个计划有差异时，以本契约冻结的分工、接口和证据边界为准。

## 目标与范围

从资产配置、有效前沿、持仓预算、本月建议和回测打开同一抽屉，解释当前工作台、对账已生成方案、在确认目标下做同截点试算、查询池内标的、对比历史方案与实际成交。模型负责叙述，当月计划、对账和试算来自本地确定性逻辑。首版采用单进程、本机工作台、每浏览器工作台一个活动对话、`client.beta.agents` 托管编排和 `environment={"type":"none"}`。

- P0 仅写本契约。P1/P2 允许修改 `backend/{pyproject.toml,uv.lock,main.py}`、`backend/api/{routes.py,agent_routes.py,agent_models.py,recommendation_summary.py,presentation.py}`、`backend/agent/`、`backend/core/{audit_store.py,data.py,decision.py,decision_replay.py,domain.py,market_data.py,recommendation_summary.py}`、`backend/tests/`、`frontend/package.json`、`frontend/src/LanguageContext.js`、`frontend/src/PortfolioOptimizer.js`、`frontend/src/components/agent/`、`frontend/src/i18n/agentTranslations.js`、`frontend/src/styles/agent.css`、`e2e/`、部署文档及本契约。允许在 Evaluator Rubric 记录 A3、#35 和 #41 的回归反例及证据入口。
- `frontend/package.json` 仅允许设置 `jest.testMatch`，复用两套统一门禁已有的 `**/src/**/__tests__/**/*.{js,jsx,ts,tsx}` 与 `**/src/**/*.{spec,test}.{js,jsx,ts,tsx}`。这样在含点目录的 Windows worktree 中，直接运行 `npm test` 也按门禁规则发现测试。可用 `--listTests --watchAll=false --runInBand` 分别对默认配置和显式门禁参数核对完整测试路径集合。前端依赖、npm scripts 和锁文件均在此次授权之外。
- #35（A5）仅授权 `backend/core/data.py` 的 `get_fund_data` 在构建审计快照时，从组合对齐和前向填充前的逐基金净值取样。保留单只基金实际有值的日期及截止日边界。`backend/core/market_data.py` 的 `build_market_snapshot` 仅负责用可选的 `observed_nav_dates` 标记新快照来源（`:observed-nav-v1`），默认沿用原来源。该标记描述归档方式，按利率合成的 RiskFree 仍须保留模型序列语义。沿用组合计算的对齐、估值和交易规则，旧账本按原哈希回放。
- #41（A3/A4/A5）的变更限于截点空行情及其就绪判断。`backend/core/data.py` 调用 `backend/core/market_data.py` 的 `cutoff_histories`，逐标的裁到行情截点。窗口内无报价但截点前有历史时，保留已有历史。直到截点都无有效报价时，保留资产代码、空价格序列和空总回报序列，质量记录为 `unsupported`、公司行为覆盖为假，并附 `no_observations_at_cutoff`。`backend/core/domain.py` 在 `MarketSnapshot` 校验两条序列的空状态与质量标记一致，既有非空观测继续要求有限且为正。
- `backend/core/decision.py` 的 `decide` 与推荐入口共用 `domain.required_return_quality`。仅当资产带上述缺失标记、已列入退出名单、当前持仓等于零且确认目标权重等于零时，才从就绪判断所需的收益质量集合中排除。快照和审计回放仍保留该资产。任一条件不满足时沿用原质量门槛。此项授权限于证据筛选，交易、资金和风险计算规则沿用原约定。
- P1 依赖允许变更限定为新增 `openai==3.60.0`、将唯一冲突的现有直接固定项 `idna==3.10` 改为已验证的 `idna==3.18`，以及同步 SDK 新增的纯传递依赖和对应锁文件元数据。保持其余所有已锁定包的版本，特别是科学计算 `numpy`、`pandas`、`scipy`，行情与网络 `akshare`、`requests`、`aiohttp`、`yarl`、`anyio`，Web 框架 `fastapi`、`pydantic`、`starlette`、`uvicorn` 和现有测试传输 `httpx`。锁文件若出现上述范围外的版本变动，先核对依赖差异并更新契约。
- Out-of-scope 包括修改策略、收益预测口径、交易规划规则、确认目标、改写主工作台或表单、下单、记成交、全市场选品、云端沙箱、任意文件/SQL/URL、远程 MCP、多厂商适配和 Responses API 回退。沿用既有本机部署，首版不扩展为远程账户服务。
- 真实数据发送须在抽屉说明托管留存边界后由用户同意并主动发消息。每轮只发用户问题、语言/阶段/新鲜度的必要提示和按需选择的工具摘要。默认从合成数据联调。密钥、完整持仓、完整净值、原始审计载荷、浏览器会话令牌及数据库路径留在本地。日志只保留脱敏事件种类、耗时与错误码。模型输出及工具文本以数据安全渲染。`none` 禁用执行环境，OpenAI 仍保存会话，Agents API 当前为美国数据驻留且不支持 ZDR。 [官方留存说明](https://developers.openai.com/api/docs/guides/agents-api/overview)

## 受影响的金融不变量

| 不变量 | 验收 |
| --- | --- |
| Risk、RiskFree、Cash 独立。Cash 零收益。PendingCash 仅为应收，不是投资资产或可用现金。拒绝池外权重、持仓和试算标的。 | A2、A3、A4、A5 |
| 期初持仓、已有 Cash、获准使用的已有 Cash、当月新增和期初应收分别记录。买入毛额＝净入仓＋买费，卖出毛额＝净回款＋卖费。期初总额加新增＝期末持仓、Cash、待到账合计加费用。 | A2、A3、A4 |
| 遵守现金底线、资格、日/月限额、已用额度、赎回及结算。已有订单不得重复卖出。计划天数采用既有规划假设，未到款须实际到账并复核后再用。初始缺口须量化，无法投入的金额说明去向和重新评估条件。 | A2、A3、A4 |
| 用户经原入口确认目标。理论目标、已生成主方案、执行后投影、实际成交与独立试算分别标注。历史风险是估计。重分析与助手交互不得覆盖确认目标。 | A1、A2、A3、A5 |
| 回放复用同一 `decide()`/`plan_month()`。退出且零暴露资产的现有风险隔离、月度建议与回测的共同执行规则均通过既有回归复核。本迭代保留回测和风险估计计算入口，助手只读取摘要。 | A1、A3、A4、统一门禁 |

## OpenAI SDK 核验与开工条件

| 层级 | P0 结果 |
| --- | --- |
| 后端仓库与解释器 | 仓库现有 `backend/pyproject.toml` 和 `backend/uv.lock` 都无 `openai`。权限放开后，复测直接启动 `backend/.venv/Scripts/python.exe` 得 CPython `3.13.12`，使用本机 WinGet 安装的 uv `0.12.1` 做底层依赖验证。 |
| 临时解析 | 把基线 `pyproject.toml` 和 `uv.lock` 复制到三个临时项目，仅在副本加入 `openai==3.60.0` 并分别保留 `idna==3.10`、改为 `idna>=3.18` 或改为 `idna==3.18`。每个副本用后端解释器运行 `uv lock --project <临时项目> --python <后端 Python> --cache-dir <临时缓存> --default-index https://pypi.org/simple`。原固定项退出 `1`，证实 `openai==3.60.0 → httpx2>=2.12.0 → idna>=3.18` 与 `idna==3.10` 冲突。放宽与精确固定均退出 `0`，分别解析 `idna==3.20` 和 `idna==3.18`。两者都从 69 增至 75 个锁定包，现有包只有 `idna` 改版，没有移除包。`akracer==0.0.13` 的 `py-mini-racer` extra 警告未阻断解析。 |
| 锁文件差异 | 除直接新增 `openai==3.60.0` 外，两种解均新增 `httpx2==2.16.2`、`httpcore2==2.16.2`、`jiter==0.19.0`、`truststore==0.10.5`、`httpx2-jsfetch==1.0`。`httpx2-jsfetch` 的锁定标记为 `sys_platform == 'emscripten'` 且 Python ≥3.12，Windows 不安装。实测两种解都保留 `fastapi==0.116.1`、`pydantic==2.11.7`、`numpy==2.3.2`、`pandas==2.3.1`、`scipy==1.16.1`、`akshare==1.17.19`、`requests==2.32.4`、`anyio==4.10.0`、`yarl==1.20.1`、`aiohttp==3.12.15`、`httpx==0.28.1`、`starlette==0.47.2` 和 `uvicorn==0.35.0`。 |
| SDK 本地验证 | 精确固定组合在临时项目用 `uv sync --locked --extra test --no-install-project` 成功安装 71 个包。实际导入 `openai==3.60.0`，通过 `inspect.signature` 核对下表。用 `httpx2.MockTransport` 和合成凭据通过 9 个请求的协议探针，覆盖 `none` 创建请求、订阅、同会话两条消息及其幂等键、SSE 解码出带 `turn_id`/`call_id` 的 `requires_action`、工具结果回传、会话查询、取消事件与轮次终态查询、删除确认。此证据验证客户端序列化和解析，云端是否接受及会话生命周期由 A7 取证。探针未修改仓库依赖文件或仓库 `.venv`。 |
| 版本证据 | 官方首发 `3.13.0` 已具备命名空间、`none` 类型、创建/订阅/续接、required action 类型、取消事件、turn 查询和删除的源码证据，这是基础接口的源码下界。P1 按成功解析的精确组合 `openai==3.60.0` + `idna==3.18` 实施，保持仓库固定版本的做法。该 SDK 声明 Python ≥3.10，`httpx2` 与仓库原 `httpx` 并存。 |
| 云端 | P0 无实服请求，项目授权、选用模型和区域可用性由 A7 验证。`QUANT_COMPASS_AGENT_MODEL` 显式配置，配置缺失时助手不可用，现有工作台照常启动。 |

下表为官方类型、v3.60.0 生成源码与临时环境 `inspect.signature` 核过的调用面。标准请求参数尾部为 `extra_headers: Headers | None = None`、`extra_query: Query | None = None`、`extra_body: Body | None = None`、`timeout: float | httpx2.Timeout | None | NotGiven = not_given`。方法按表中的方式在 `AsyncOpenAI` 调用，分页对象本身可等待。

| 调用 | 参数、结果及选定语义 |
| --- | --- |
| `await sessions.create(*, environment, output_type=None, tool_handlers=None, agent=omit, agent_id=omit, input=omit, metadata=omit, prompt_cache_options=omit, review=omit, spend_control=omit, stream=omit, stream_options=omit, vault_ids=omit, ...)` | `environment={"type":"none"}`，`agent` 为含 `model`、`name`、`instructions`、版本化 function 定义的内联配置。使用无初始 `input`、`stream=False` 的分支返回 `AgentSession`。`stream=True` 重载返回 `AsyncAgentSessionEventStream`，不作为本桥接入口。 |
| `await sessions.events.stream(session_id, *, include_obfuscation=omit, ...) -> AsyncStream[AgentSessionEvent]` | 先订阅，异步上下文负责关闭。高层 `sessions.stream(session_id, *, input, output_type=None, tool_handlers=None, on_tool_error=None, idempotency_key=omit, extra_headers=None, timeout=not_given) -> AsyncAgentSessionStream` 是直接返回异步上下文管理器的普通 `def`。本桥接采用底层订阅来显式管理本地函数、续连及幂等。 |
| `await sessions.events.create(session_id, *, events: Iterable[AgentSessionInputParam], idempotency_key=omit, ...) -> None` | 首轮与追问均发送 `agent.session.input.message`，`input=[{"role":"user","content":[{"type":"input_text","text":...}]}]`。同一提交键仅用于同一用户消息，等待空闲后才启动下一轮，防止意外 steering。SDK 自动附 `OpenAI-Beta: agents=v1`。 |
| 同一 `events.create` 回传结果 | `event.type == "agent.session.requires_action"` 时从 `event.session.required_actions` 读取 `type="function_call"`、`turn_id`、`call_id`、`name`、对象型 `arguments`，恢复时从 `retrieve` 读取。提交 `{"type":"agent.session.input.tool_result","turn_id":... ,"call_id":... ,"success":true,"output":<JSON 字符串>}`。错误分支传 `success=false,error=<脱敏错误>`。服务收到必需结果后自行续跑同一轮。 |
| 同一 `events.create` 取消 | 发送 `events=[{"type":"agent.session.input.cancel"}]`。此上游操作面向当前活动轮次，载荷没有 `turn_id`。本地先在锁内核对轮次，保持锁定直至该轮终态已核实。HTTP 202 只表示受理。 |
| `await sessions.retrieve(session_id, ...) -> AgentSession`、`await sessions.turns.retrieve(turn_id, *, session_id, ...) -> Turn` | 对照 `required_actions` 与指定 `Turn.status`。提交响应不确定且活动 ID 未捕获时，通过 `await sessions.turns.list(session_id, *, after=omit, limit=omit, order="desc", ...)` 取页，对比提交前已有的根轮次。用 `await sessions.turns.items.list(turn_id, *, session_id, after=omit, limit=omit, order=omit, ...)` 取页并恢复对应轮次已保存的回答。事件订阅不补发遗失事件。 |
| `await sessions.delete(session_id, ...) -> AgentSessionDeleted` | 核对返回 `id` 匹配且 `deleted=true`。歧义重试可以以同一云端 ID 已确认不存在作为清除证据，前提是该 ID 先前在当前授权项目下已确认属于会话且曾发删除。权限或网络错误不能证明已删除，物理清理由云端异步完成。 |

来源见 [v3.13.0 首发记录](https://github.com/openai/openai-python/releases/tag/v3.13.0)、[早期环境类型](https://raw.githubusercontent.com/openai/openai-python/v3.13.0/src/openai/types/beta/environment_param.py)、[早期 required-action 类型](https://raw.githubusercontent.com/openai/openai-python/v3.13.0/src/openai/types/beta/agent_session_requires_action_event.py)、[v3.60.0 包元数据](https://raw.githubusercontent.com/openai/openai-python/v3.60.0/pyproject.toml)、[Sessions 源码](https://raw.githubusercontent.com/openai/openai-python/v3.60.0/src/openai/resources/beta/agents/sessions/sessions.py)、[Events 源码](https://github.com/openai/openai-python/blob/v3.60.0/src/openai/resources/beta/agents/sessions/events.py)、[函数结果协议](https://developers.openai.com/api/docs/guides/agents-api/tools/functions)、[轮次查询](https://developers.openai.com/api/reference/python/resources/beta/subresources/agents/subresources/sessions/subresources/turns/methods/retrieve)、[轮次与事件](https://developers.openai.com/api/docs/guides/agents-api/sessions/events)、[会话管理](https://developers.openai.com/api/docs/guides/agents-api/sessions/manage)。

P1 在可用的后端 uv 环境执行 `uv lock`、`uv sync --locked --extra test` 和 `uv run --locked --extra test python -m pytest tests/test_agent_sdk_contract.py`。该测试用真实 SDK 和 `httpx2.MockTransport`（合成密钥、无外网），记录 `openai.__version__` 与上述方法的 `inspect.signature`，断言 openai beta 请求头、HTTP method/path、`none` 序列化、真实 SSE 解码、`requires_action`、同轮回传、取消受理与终态查询、删除模型。另用可控替身验证整套本地路由。若签名、类型或锁解析和契约不同，先交回 Planner/Coordinator 记录差异再改变契约。读取实际凭据及发送真实财务数据不属于该测试。

## 审计回放与共享推荐汇总

### 同截点重建

`AuditStore.save_decision` 用 `_canonicalize` 存 `DecisionInput`、`DecisionResult`，并把两者的规范哈希写作 `decision_hash`。`input_json` 具备计算字段和时间值，但映射键排序、日期和时间共用 ISO 字符串，Pandas dtype、频率、attrs、时区名称等元数据未保留。`decide()` 把 `list(snapshot.price_series)` 传给 `plan_month()`。持仓映射也进入求和。P0 用系统 Python 3.14.3、pandas 3.0.3、SciPy 1.17.1 观察到写入前 `Z,B,A`，读 JSON 后 `A,B,Z`，两种顺序哈希相同。2,000 组无协方差合成试探中，买卖金额未观察到差异。这个探针证明顺序信息丢失。相等哈希不能单独证明完整回放。

1. P1 在原 `save_decision` 事务内写版本化、可空 `decisions.replay_json`（增量 schema 迁移，保留现有 `input_json`、`result_json`、hash 和所有历史记录）。版本 1 含 `version`、`market_asset_order`、`holding_order`、`unique_fund_codes`、`project_risk_free`。两个计算顺序来自传给 `decide()` 的输入，后两项保留正常推荐的行顺序和 `fund_df.columns` 中 RiskFree 投影条件。载荷由服务器生成。既有 `execution_context.substitution_groups` 数组及协方差轴顺序原样保留。策略权重先按 `columns` 重索引才进入决策。剩余费率、限额、应收限制映射按键读取，可使用规范序。相同 `decision_hash` 的重复记录若有冲突的回放元数据，事务内将该哈希永久标为回放歧义，不覆盖成第二套有效顺序。历史行缺少证据或存在歧义仍可查询历史及解释已保存结果，当前 What-if 返回 `REPLAY_UNAVAILABLE` 并提示从原入口重新生成方案。
2. 用 `Path.resolve().as_uri()` 加 `?mode=ro` 打开同一 `QUANT_COMPASS_AUDIT_DB` 或默认路径。将路径解析与 `AuditStore` 构造拆开。用参数化 SQL、短只读事务、稳定排序 `created_at DESC, decision_hash DESC`。缺库返回空或基线不可用，缺表/损坏/权限报 `AUDIT_UNAVAILABLE`，从只读路径不建库、不迁移。旧库读取不要求先存在新列。真实 `/api/current_recommendation` 仍调用 `save_snapshot` 和 `save_decision`。
3. `backend/core/decision_replay.py` 严格解码五个输入字段。还原 `PortfolioState`、`StrategySpec`、`MarketSnapshot`、`ExecutionContext`、`DecisionInput`，拒绝未知字段、缺失字段、重复 JSON 键、非有限数值及损坏结构。`MarketSnapshot` 四个资产映射按已验证的 `market_asset_order` 重建，`PortfolioState.holdings` 按 `holding_order` 重建。`AssetPriceSeries` 和 `AssetTotalReturnSeries` 的 `values` 从 `{index,values,name}` 还原为带原顺序、名称及偏移时间的 `DatetimeIndex` Series。重建 `CorporateAction` 的日期、`ReturnQuality` 的元组字段、`fetched_at`、`available_at` 和 `as_of`。使用构造器重算 `data_hash` 并比对原值、结果中的哈希和对应 `market_snapshots` 记录。原时间值和偏移量必须保持，丢失的通用 Pandas 展示属性不参与当前 `decide()`。
4. `ExecutionContext` 恢复全部原值，包括原费用、当期额度及其使用数、现金可用范围、在途、显式退出、赎回限制、再平衡与步长。`business_date` 和 `planned_purchase_dates` 还原为 `date`，序列还原为元组。`SubstitutionGroup` 恢复嵌套元组及 `target_amount`。`execution_covariance` 为 `null` 或按 `{index,columns,values}` 重建有限浮点 DataFrame，逐一验证方阵形状、唯一资产标签及轴顺序，禁止从当前行情重估。`investment_limits` 按 `FundInvestmentLimit` 的五字段严格验证，再以等值 plain mapping 交给 core，复用 `core.limits._normalize_limit_config` 支持的 mapping 契约，避免 core 依赖 `api.models`。
5. 冻结轮次上下文，`decision_hash` 取自主推荐的已提交结果。校验账本能读到该行、状态 `current`、明确确认过的目标与保存的原始权重逐键逐值相同、当前资产池与已提交池相同（单独处理 `RiskFree`，不能拿 `Cash`、`PendingCash` 或前端分析列扩池）。校验版本、规范输入等价、组合/策略/行情哈希以及存储的输入与结果合成哈希，然后运行基准 `decide()`。基准规范结果哈希须等于存储结果。失败取 `REPLAY_MISMATCH`，不可显示推测性差异。
6. 在独立副本上应用假设再调用 `decide()`。预算增量仅相加一次，与预算绝对覆盖互斥。已有 Cash 授权不得超过假设后的 Cash。交易天数不得超过原周期，原有显式交易日期时拒绝覆盖预计天数。限额仅在用户明确点名的池内标的做字段级假设，保留 `daily_used`、`monthly_used` 和 `limit_basis`。`null` 意味模拟无相应上限，须明确请求。真实用过的额度超出假设限额时容量按现有规则为零。目标、行情、费用、份额/持仓、原在途/结算、交易资格和实际配置均无写入，试算不访问行情供应商。

### 计算与展示的责任

- `backend/core/recommendation_summary.py` 提供无 HTTP/SDK 依赖的共享投影，输入重建的 `DecisionInput`、`DecisionResult`、显示行顺序及分类。输出三桶、待到账、资金、逐标的买卖毛净额、费用、权重、投影、逐只与替代组偏差和场景差异。以 `ExecutionResult`、`allocation_diagnostics`、`core.classification.calculate_exposure_metrics`、`core.limits.get_monthly_investment_limits` 为源，迁出 `get_current_recommendation` 在 `execution = decision_result.execution_plan` 后的共享计算以及 `fund_monthly_limits`。API 不复制计算。`reused_sale_proceeds` 是本轮可即时复用的净卖出款。新增待到账与期初应收分别展示，`execution.pending_sale_proceeds` 在 `plan_month()` 中已经加上期初应收。无法由现有输入证实的逐笔到账日期使用 `null` 并给出实际到账后复核条件。
- `backend/api/recommendation_summary.py` 把共享结构适配为正常 API 原有响应及 Agent 的投影。复用 `api.presentation.build_fund_advice`/`finalize_fund_advice` 的标签与行结构，财务字段改为读共享计算值。同时保持正常建议的行情准备、审计、风险估计、警告和错误响应原有入口。What-if 的 `projected_account_risk` 为 `null`，标注 `not_recomputed`，前端不拿原场景风险填补。保留现有 RiskFree 行与投影的不同显示条件、原 `PendingCash` 条件、`target_reached` 口径和 API 字段名，使用完整响应快照对照提取前后。
- `fund_names`、`asset_categories`、页面阶段、前沿/回测结果及正常推荐的部分展示警告不在 `DecisionInput`。浏览器以当前快照与提交快照分别提供名称、分类和替代关系，优先给已生成方案用提交时 `fund_names`/`asset_categories`。计算用的替代关系从审计 `substitution_groups` 恢复，展示快照中的 `substitute_for` 仅用于配置解释或一致性核对。旧计划缺失展示字段时显示代码/未知。不把页面摘要提升为执行事实。正常建议通过 `decision_hash` 绑定审计权威输出。

## 本地 HTTP 与 SSE 契约

新路由注册在 `backend/main.py` 的静态目录挂载之前，使用同源本机应用。使用不可预测的服务端本地 UUID 会话 ID，并绑定工作台所有者。`GET /status` 可设置本机 `HttpOnly`、`SameSite=Strict` 的不透明所有者 cookie，首次 chat 前须已取得。带浏览器 Origin 的请求只接受既有 localhost 白名单，突变请求仅接受 JSON 内容类型（无请求体的 DELETE 除外）。未知与非本工作台会话统一 404。浏览器和模型均不接收 OpenAI 远端会话/轮次 ID。

| 方法和路径 | 请求 | 成功响应 |
| --- | --- | --- |
| `GET /api/agent/status` | 无正文 | `200 {enabled:boolean,configured:boolean,model:string|null,retention:"openai_hosted_session"}`。`configured` 表示后端 key 和 model 均非空，`enabled` 表示本地功能可用，二者均不代表云端授权。此路由不连接 OpenAI。 |
| `POST /api/agent/chat` | `mode="send"`，严格对象 `{mode,session_id,message,request_id,workbench_context,cloud_consent}`。`session_id` 为 UUID 或 `null`（首次），`request_id` 为每个用户消息生成的 UUID，`cloud_consent` 必须为 `true`。`mode="recover"` 时严格对象 `{mode,session_id,request_id}`，只接受已知轮次，禁止带消息或新快照。相同会话和提交键重复发送返回 409，UI 转入 recover。首次 `session_id=null` 的重复键按所有者解析并返 409，附已知 `session_id`。 | `200 text/event-stream; charset=utf-8`，禁缓存及代理缓冲。`send` 开新轮，`recover` 核对或续看原轮。 |
| `POST /api/agent/sessions/{session_id}/cancel` | `{request_id:UUID}`，指向原轮，且同一所有者 | `200 {session_id,request_id,status}`，`status=cancelled\|completed\|failed` 为已核实终态。`202` 同形且 `status="cancelling"`，表示尚未确认。未知轮次或上一轮已结束且有下一轮活动时为 `409 TURN_MISMATCH`（终态已知且无新轮时可幂等返回该终态）。 |
| `DELETE /api/agent/sessions/{session_id}` | 无正文 | `200 {session_id,deleted:true}`。活动或未核实轮次返回 `409 TURN_ACTIVE`，先完成停止/恢复。失败时保留映射和 UI。 |

HTTP 失败统一 `{error:{code:string,message:string,retryable:boolean},session_id?:UUID}`。`400 BAD_REQUEST`（无效 JSON/UTF-8），`403 CONSENT_REQUIRED` 或 `ORIGIN_FORBIDDEN`，`404 SESSION_NOT_FOUND` / `TURN_NOT_FOUND`，`409 TURN_ACTIVE` / `TURN_MISMATCH` / `DUPLICATE_REQUEST`，`413 BODY_TOO_LARGE`，`415 UNSUPPORTED_MEDIA_TYPE`，`422 INVALID_INPUT`（字段路径，禁止回显原文），`429 CAPACITY_EXCEEDED`，`502 UPSTREAM_ERROR` / `UPSTREAM_AUTH`，`503 AGENT_UNAVAILABLE` / `UPSTREAM_LIMIT`，`504 UPSTREAM_TIMEOUT`。SSE 已开始时使用 `error` 和 `done`。既有接口的错误合同与 OpenAPI 保持原口径。

### SSE v1

每条业务事件为 `event: <name>` 和单个 UTF-8 `data: <JSON object>`，空行结束。每条对象都有 `{v:1,session_id:UUID,request_id:UUID,seq:positive_integer}`，`seq` 在当前连接从 1 递增。无数据时每 15 秒发 `: heartbeat` 注释。业务事件不含供应商原始 SSE、工具入参、凭据或异常堆栈。客户端处理分块 UTF-8 与 CRLF，忽略未知事件版本并显示可读协议错误。

| 事件 | 公共字段外的必填字段 |
| --- | --- |
| `session` | `mode:"send"\|"recover"`、`stage`、`plan_status`、`decision_hash:string|null`。第一条，尽早返回本地会话和提交标识。恢复用原轮的工作台状态。 |
| `text_delta` | `part_id:string`（本地不透明标识）、`output_index:integer>=0`、`content_index:integer>=0`、`op:"append"\|"replace"`、`text:string`。上游 delta 追加，done 或恢复到的完整文本替换该 part，按索引显示。 |
| `tool_start` | `tool`（五函数之一）、`tool_id:string`（该轮内稳定的本地不透明标识）。每次实际执行一次。 |
| `tool_result` | `tool`、`tool_id`、`status:"ok"\|"unavailable"\|"error"`、`data:object|null`、`error:{code,message,retryable}|null`。只向本机浏览器发形状受控的工具卡片。恢复时可重发该轮有界的工具卡片，客户端按 `tool_id` 去重。 |
| `error` | `code:string`、`message:string`、`retryable:boolean`。单工具业务失败由 `tool_result` 表达。 |
| `done` | `status:"completed"\|"cancelled"\|"failed"\|"unconfirmed"`。可写连接恰好一条且最后。`unconfirmed` 表示可恢复，不能据此释放活动轮锁。纯断线可能无终态事件。 |

边界值为请求体 **64 KiB**（按累计实际字节，流式内容也执行），`message` 去首尾空白后 1–4,000 Unicode 码点，每轮 **8 个**不同的上游工具调用、每次工具 **15 秒**、整轮 **90 秒**（含云端和工具）、取消/删除单次请求 **10 秒**、服务器全局最多 **2 个**并行本地工具工作单元。每个本地工具结果卡 UTF-8 JSON ≤48 KiB，模型投影 ≤8 KiB，单轮文本 ≤32 KiB。超限结构数据明确返回 `RESULT_TOO_LARGE`，不得静默截断对账行。限额均为传输与运行资源约束。

### 轮次状态与恢复

- 服务端以本地会话及 `request_id` 锁定一个活动轮，记录对应上游会话/根 turn、消息提交幂等键、已处理 `(upstream_turn_id,call_id)` 与必要的有界工具卡片。只保留进程内状态，不落投资账本。SDK `max_retries=0`，业务层先查状态，必要时用稳定键重试。上游创建已成功但响应丢失时不得宣称已清理。一个工作台不能并行发送、新开对话或删除仍有未确认活动轮的会话。
- 订阅后在锁内启动初轮或追问，使用根轮创建事件或轮次查询绑定 ID。只将已匹配根轮的事件当作终态。上游 `idle`、SSE 结束及浏览器 abort 都不能单独确认。异步分离 HTTP 读者与轮次控制。断流、未知响应和超时先 `retrieve`/查询已保存的 turns/items，按原 `required_actions` 补交已缓存结果或执行新且仍在预算内的调用。相同 `(turn_id,call_id)` 不重跑本地函数，也不得用重复通知增加工具次数。明确 `waiting` 或取消请求未确认时保持锁并可恢复。恢复无历史 SSE 回放承诺。
- Stop 先调用 cancel。即使停止按钮在上游 turn ID 尚未解析时，也只对已接受的本地 `request_id` 排队核对。待确认会话内活动轮确系该轮才发送上游 session 级 cancel。发送前后及确认期间持有同一启动互斥。迟到的取消可返回终态或冲突，不能取消下一轮。超时与第 9 个工具请求进入有界取消核对。仍不可核实则 `unconfirmed`。耗时函数放有界线程执行，超时抑制迟到结果并继续占用实际工作单元至退出，避免超时累积和阻塞 ASGI。
- 清空后端成功才清空浏览器对话、轮标识和会话记录。删除失败显示可重试错误并保留对话。上次本地服务重启造成映射丢失时，明确显示无法恢复/核实或删除旧云端会话，可开始新的本地会话。没有证据时不显示旧云端已删除。

## 五个本地工具

各 JSON 代码块是独立参数 Schema。缺省值由本地应用。所有参数以严格 Pydantic 模型复核 `extra="forbid"`、严格数值、有限值、枚举、嵌套和跨字段约束。结构上 `null` 仅限列出的限额字段。禁止模型指定主方案 ID、数据库路径、URL 或自定义运行时。无效调用返回安全错误，不执行对应函数。历史读取模式可选择一个允许的历史 ID。模型错误投影只给简短代码及缺失项。本机较全的结果卡与模型投影来自同一个结构化计算结果。

### `get_workbench_snapshot`

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "section": {"enum": ["current", "assets", "frontier", "holdings_budget", "recommendation", "backtest"], "default": "current"}
  }
}
```

成功数据为 `{section,stage,as_of,status,plan_status,summary}`。`status` 为 `available|unavailable|stale`。`assets` 给池内代码、名称、分类与替代关系。`frontier` 给分析状态、候选数、当前/已确认权重、所选点历史指标及日期。`holdings_budget` 给输入金额汇总和目标是否确认。`recommendation` 给审计计划 ID、截点、可执行状态及资金摘要。`backtest` 给原始参考/真实持仓起点模拟的摘要指标和期间。`current` 解析为本轮阶段。只返回所请求的一节，不返回整条前沿、完整仓位或回测曲线。缺失字段用 `null` 和状态说明。业务事实来自已提交审计，其他字段带页面快照来源。

### `explain_plan_reconciliation`

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "scope": {"enum": ["all", "cash", "fees", "settlement", "deviations"], "default": "all"}
  }
}
```

成功数据为 `{decision_hash,as_of,plan_status,scope,summary}`。`summary` 按 scope 投影下表，`all` 输出全部分区。可解释旧计划并标注 `stale`。基线缺失返回 `PLAN_REQUIRED`。使用审计结果数据，禁止用当前表单改写历史方案。模型投影最多 10 条相关标的，用 `row_count` 和 `omitted_count` 指出范围并保留全账户合计，本机工具卡仍显示完整对账。

| 分区 | 输出字段 |
| --- | --- |
| `cash` | `opening_cash`、`monthly_budget`、`available_existing_cash`、`minimum_cash_reserve`、`target_cash`、`cash_after`、`cash_reserve_shortfall`、`gross_buy`、`unspent_amount`、`unspent_destination`、`unspent_reason`、`recheck_condition`、`opening_wealth_with_contribution`、`projected_total_wealth` |
| `fees` | `buy_fees`、`sell_fees`、`transaction_fees`、`rows`。每行 `code,bucket,gross_buy,net_buy,buy_fee,gross_sell,net_sale_proceeds,sell_fee`，零值按真实结果输出。Cash 和 PendingCash 使用独立现金/应收字段。 |
| `settlement` | `opening_pending`、`settled_sale_proceeds`、`new_pending`、`pending_after`、`condition`、`settlement_date`（不可核验时 `null`）及 `conditional_buys_after_settlement`（有条件的后续步骤）。 |
| `deviations` | `rows` 每行 `code,bucket,current_holding,target_holding,executable_holding,executable_weight,target_deviation`，以及 `target_deviations`、`group_target_deviations`、`target_reached`、`group_target_reached`、`projected_category_exposures`。Cash 底线差额与替代组偏差分别表达。 |
| 全分区共用 | `constraint_residuals`、`decision_readiness`、`warnings`、`schedule_status`、`planned_purchase_days`、`planning_period_days`。 |

### `simulate_what_if`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["overrides"],
  "properties": {
    "overrides": {
      "type": "object",
      "additionalProperties": false,
      "minProperties": 1,
      "not": {"required": ["monthly_budget", "monthly_budget_delta"]},
      "properties": {
        "monthly_budget": {"type": "number", "minimum": 0},
        "monthly_budget_delta": {"type": "number"},
        "current_cash": {"type": "number", "minimum": 0},
        "available_existing_cash": {"type": "number", "minimum": 0},
        "minimum_cash_reserve": {"type": "number", "minimum": 0},
        "rebalance_enabled": {"type": "boolean"},
        "rebalance_band": {"type": "number", "minimum": 0, "maximum": 1},
        "planned_purchase_days": {"type": "integer", "minimum": 1},
        "investment_limits": {
          "type": "array", "minItems": 1, "maxItems": 32,
          "items": {
            "type": "object", "additionalProperties": false,
            "required": ["code"],
            "anyOf": [{"required": ["daily_limit"]}, {"required": ["monthly_limit"]}],
            "properties": {
              "code": {"type": "string", "minLength": 1, "maxLength": 32},
              "daily_limit": {"type": ["number", "null"], "minimum": 0},
              "monthly_limit": {"type": ["number", "null"], "minimum": 0}
            }
          }
        }
      }
    }
  }
}
```

成功数据为 `{kind:"simulation",base_decision_hash,as_of,market_snapshot_hash,assumptions,baseline,scenario,delta,risk_status:"not_recomputed",projected_account_risk:null}`。`baseline`、`scenario` 使用上表共同汇总，`delta` 返回逐标的毛买/毛卖、净入仓、费用、执行后持仓/权重、偏差变动，以及总费用、Cash、现金缺口、期末应收及逐组偏差的 `scenario - baseline`。布尔或状态残差用前后值。独立 `rows` 用 `code` 对齐，RiskFree 单列。模型投影最多 10 条相关行和总额，保留两侧约束状态。拒绝重复/池外代码、Cash/PendingCash 伪代码、空覆盖、冲突或负值预算、过期计划/目标不匹配及回放失败。相同的显式覆盖值允许用于回放恒等验收。

### `inspect_asset`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["code"],
  "properties": {
    "code": {"type": "string", "minLength": 1, "maxLength": 32},
    "metrics": {"type": "array", "minItems": 1, "maxItems": 4, "uniqueItems": true, "items": {"enum": ["return", "drawdown", "volatility", "correlation"]}},
    "windows_months": {"type": "array", "minItems": 1, "maxItems": 4, "uniqueItems": true, "items": {"enum": [1, 3, 6, 12]}},
    "compare_code": {"type": "string", "minLength": 1, "maxLength": 32},
    "include_public_status": {"type": "boolean", "default": false}
  }
}
```

`metrics` 缺省为前三种，窗口缺省 `[1,3,6,12]`。请求 `correlation` 时必传不同的池内 `compare_code`，其他情况拒绝 `compare_code`。成功数据为 `{code,name,category,substitute_for,buy_fee_rate,sell_fee_rate,investment_limit,data_quality,metrics,public_status}`，每指标有 `{metric,window_months,value,source,as_of,status}`，缺值 `null` 并注明原因。优先用已保存的每日总回报序列及既有统计逻辑，或现有本地数据读取。以不晚于截点的最后观察日回推窗口，窗口起始点取不晚于窗口起始日的最后观测，缺少该点则标数据不足。收益为首尾比减一，回撤沿用 `calculate_nav_max_drawdown` 的正值口径，波动率为日收益样本标准差乘 `sqrt(252)`，相关性用同日可观测日收益算 Pearson。样本不足、常数序列或不合格收益均逐项标明缺失。仅 `include_public_status=true` 可调用既有 AkShare 公开入口，公开状态含来源、截点和降级状态，渠道可售性仍用用户已核验的配置。Cash 和 PendingCash 拒绝，RiskFree 仅在用户认可且可定位数据的资产桶中提供已核实字段，前沿上的零风险模型设定不能当作观测的波动率。

### `get_decision_history`

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "mode": {"enum": ["recent", "compare"], "default": "recent"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
    "historical_decision_hash": {"type": "string", "pattern": "^[a-f0-9]{64}$"}
  }
}
```

`compare` 要求唯一历史哈希和已绑定主方案，拒绝 `limit`。`recent` 拒绝历史哈希。成功数据为 `{mode,records,comparison}`。每条 `records` 含 `{decision_hash,as_of,created_at,strategy_policy_id,target_weights,monthly_budget,opening_cash,gross_buy,gross_sell,transaction_fees,cash_after,pending_after,actual_fills}`。实际成交作为独立摘要 `{count,latest_filled_at,items,truncated}`，项目只含 `{filled_at,fills,fees}`，每决策最近 3 条。`comparison` 给 `{current_decision_hash,historical_decision_hash,plan_status,delta}`，按相同共享计算口径比较权重和两条方案的预算、现金、买卖、费用及其差异，不将成交金额混入。空库 `records=[]`，不存在的 ID 返回 `DECISION_NOT_FOUND`。不向云端返回完整成交明细或原始 JSON。

## 前端快照与过期计划

`PortfolioOptimizer` 仅传已有状态及截止标识，独立 `AgentContextBuilder` 将其转换为下表的严格 `workbench_context`。该对象仅发给本机后端，发送前按 UTF-8 请求上限检查。组件从资产页起始即挂载，在建议或回测未生成时也能使用。页面默认阶段取已完成的最新状态（回测、建议、持仓预算、前沿、资产），抽屉允许选择当前上下文节，快捷问题只填问题框，发送仍由用户主动触发。独立 `agentTranslations.js` 提供 `zh`、`en` 的 `agent_` 前缀键。`frontend/src/LanguageContext.js` 仅允许在现有 `t(key)` 中接入该词典，供抽屉和工具卡共用。Agent 键须与全站键互斥，原有译文及缺键回显、语言切换和持久化行为沿用现有约定。`translations.js` 维持零增长。悬浮按钮、抽屉与样式集中在 Agent 模块。

| 必填字段 | 形状与来源 |
| --- | --- |
| `version`,`language`,`stage` | `1`、`zh\|en`、`assets\|frontier\|holdings_budget\|recommendation\|backtest`。 |
| `assets` | 至多 64 条 `{code,name,category,substitute_for}`，`code` 1–32 字符并唯一，其他字段 `string|null`，文本至多 120 字符。仅当前池，不含 Cash 或 PendingCash。 |
| `confirmed_target_weights` | 明确已确认目标的 `{[code]:finite number in [0,1]}` 或 `null`。`confirmedPoint` 只读，候选、预览、fallback 及未经确认的旧权重不视为已确认。市场池外代码与非法权重显式拒绝。 |
| `plan` | `{status:"missing"\|"current"\|"stale",decision_hash:string|null,meta:object|null}`。`decision_hash` 为已返回结果中的小写 64 位十六进制。`meta` 为提交时快照 `{assets: [与当前 assets 同形]}`，来源是请求捕获的配置与该次 API 返回的 `fund_names`、`asset_categories`。对尚无成功结果发 `missing`、`null` 哈希及 `null` meta。 |
| `analysis` | `null` 或 `{status:string,as_of:string|null,candidate_count:integer,selected_point:{weights,return,risk}|null}`，直接取现有分析/候选字段。返回或风险缺失填 `null`。 |
| `budget` | `null` 或 `{monthly_budget,current_cash,available_existing_cash,minimum_cash_reserve}`，来自既有表单序列化的有限非负标量。未确定的值允许 `null`。不发送逐标的持仓。 |
| `backtest` | `null` 或 `{status:"current"\|"stale",start_date,end_date,reference,actual}`，两类摘要均 `null` 或 `{final_value,monthly_max_drawdown,total_invested}`，仅抄现有字段。`actual` 指从真实持仓起点进行的历史模拟。`total_invested` 含起始本金，真实成交只取账本。 |

- 复用 `isCurrentPlan = Boolean(submittedPlan && submittedPlan.inputs === planInputs)`。另绑定每次成功的 `recommendationResult.decision_hash` 到对应的提交输入，未返回、异常、竞态跨提交、重分析后撤销绑定时不可标 `current`。预算、持仓、Cash、费率、限额、目标、在途、周期等 `planInputs` 变化后，抽屉立即显式标旧卡片及该次计划为过期。进行中请求继续使用已冻结快照并在结果到达时复核过期显示。旧计划可解释，What-if 只接受未过期且已确认目标的基线。所有消息和卡片标明对应的轮次/截点。
- 表单、目标及原有工作台刷新行为由既有持久化负责。刷新后，主方案、分析、回测和提交绑定按现有内存状态重新生成。不从历史计划自动恢复为当前，不自动重跑或改表单。抽屉关闭不清空。`sessionStorage` 仅存本地会话和待核对 `request_id`，对话正文、工具结果和真实数据授权不跨刷新保存。若本地映射仍在，刷新后可恢复中断轮的输出或继续云端对话。页面明确说明只恢复已核对的该轮文本/卡片，完整聊天历史不会自动重建。恢复只读已有轮次，不发送新输入。清空失败或后端重启按 SSE 契约处理。
- 使用响应式抽屉、Esc 关闭、焦点进入及返回触发按钮、键盘可访问的折叠卡和明确的流式/错误/等待状态。金额表由 `tool_result` 渲染，前端不重算资金、费用、偏差或 What-if 差值。助手不可用时原分析、建议、回测、导出等入口仍可以操作。

## 文件行数棘轮预算

P0 实测为 Git 基线和开工工作树的行数。验收使用 `scripts/check_repo_hygiene.py` 的 `len(read_text().splitlines())`，以脚本和本契约两者中更严的限制为准。

| 文件 | 基线行数 | 仓库脚本上限 | Sprint 最大净增量 / 绝对上限 | 落点 |
| --- | ---: | ---: | ---: | --- |
| `backend/api/routes.py` | 1,374 | 1,443 | +0 / 1,374 | 迁出共享汇总，新增 Agent 路由独立，提取后预期实际减少。 |
| `frontend/src/PortfolioOptimizer.js` | 554 | 1,544 | +24 / 578 | 仅挂载和已有状态透传。 |
| `frontend/src/App.css` | 91 | 1,542 | +0 / 91 | 抽屉自带独立样式。 |
| `frontend/src/i18n/translations.js` | 788 | 790 | +0 / 788 | Agent 中英资源另置，键与插值各自有测试。 |
| 新增生产文件 | 新增 | 适用目录默认 600 | 每文件 ≤600 | `backend/agent/` 虽在当前脚本扫描根外，也适用本契约的 600 行上限。职责分模块。 |

## 独立验收 A1–A7

全部使用隔离的测试 DB 和稳定夹具。人民币原始金额用全精度比较，内部对账绝对残差 ≤ `1e-6` 元。独立核对毛净关系及资金守恒用同一容差。UI 显示两位小数，逐笔交易遵守原 `amount_step` 与起购额。断言交易步长的整数单位，显示四舍五入不改变内部资金。既有 `target_reached` / `group_target_reached` 沿用 0.01 元判断。回放恒等在同版本/同依赖使用规范结果哈希一致。输出中 `null` 与零不可互换。

合成共同夹具以 `2026-11-29T12:00:00+08:00` 为决策时点，原资产顺序 `Z,A,RiskFree`，本地 11-26/11-27 净值 `1,1.01`，已验证质量。期初持仓 `Z=600,A=400,RiskFree=300`，Cash `500`，获准用已有 Cash `100`，已存在待到账 `125`，新增 `3,000`，底线 `300`，目标权重 `0.45/0.35/0.20`，买费 `1%/2%/0.5%`，Z 日限额/月限额 `100/1250`、已用 `10/50`，其他不限，21 个预计交易日，步长 `0.01`。P0 用现有 core 合成运行观察到原预算毛买 `1200/1207.42/608.02`、Cash `484.56`、费用约 `38.581065`。试算增 `2,000` 时毛买 `1200/1921.42/1010.02`、Cash `1368.56`、费用约 `54.581065`。两侧期末应收 `125` 且对账残差 `0`。P1/P3 必须用锁定环境和实际推荐入口复核，允许在被验证为生产输入差异时记录并消除夹具不一致。

| ID | 操作和夹具 | Pass 所需证据与 Fail 红线 |
| --- | --- | --- |
| A1 | 浏览器从空池、分析后仅有候选、已确认目标及预算、已有正式方案、已有回测各打开抽屉。改预算、费率、目标或持仓，重分析、刷新，再原入口重算。操作目标预览、明确确认、撤销。 | 快照与对应阶段一致，缺失明确。过期即时可见，旧卡片和到达的旧轮输出不变成当前计划。刷新恢复现有已确认目标及可持久化输入，不复用历史主方案。重分析在池匹配时不替换已确认目标。旧入口及导出可用。任何未确认目标更新、无过期提醒或后台自动重跑为 Fail。保留浏览器截图、Console 与请求证据。 |
| A2 | 由正常 `/api/current_recommendation` 生成共同夹具，用 `explain_plan_reconciliation` 对账。追加有卖出的独立夹具（Z 显式退出、卖费 2%，分别禁用/允许复用实际已结算卖款）。按核心前后定义编写独立算式。 | 三个桶和应收按来源对账，Z 毛买受日/月剩余额度约束，全部毛净值、费率、现金、缺口、期末值、已结算和待到账与生产输出一致。费用/到账采用同一口径，RiskFree 为资产，Cash 零收益，待到账未作本轮买入。任一金额来源不明、短项合并或超允差为 Fail。 |
| A3 | 通过正常入口生成共同夹具并审核原始 DB 三表，`simulate_what_if` 试算 `monthly_budget_delta=2000`。分别用原值恒等、改变资产原顺序、非空有序协方差、时区/公司行为/显式交易日期夹具验证解码，再用同截点同输入的正常计算作独立基准。 | 审计原始输入/结果/快照哈希可核查，原基准结果哈希恒等，逐标的和总额与独立运行相同。验证市场资产和持仓顺序恢复，以及旧记录和不匹配版本拒绝试算。试算前后按主键排序比较三表全部列（含 JSON 原始字节）、确认目标、主方案及表单均相同。对行情 provider、审计写接口、实际推荐 HTTP 入口设置触发即失败的探针。发生写入、当前行情替代、只核对总额或复用原风险为 Fail。 |
| A4 | 共同夹具按以下场景逐次变更。预算 0 且已有 Cash 授权 0，Z 限 0，全池限 0，初始 Cash 100/预算 0/底线 300，在途 125 且设置 Z 待卖，降级行情和受控求解失败各一组，无可用研究候选但仍有已确认目标。另发送过期、目标不符、NaN/布尔/越界代码、天数超周期、互斥预算、非法额度及想更改已用额度的请求。 | 逐场核对约束、手续费、已允许动作、待到账、缺口、不动用金额、Cash 去向及触发条件。全限且无卖出夹具的有效新增全部进入 Cash。现金缺口无法修复时仍报告剩余金额。已有在途不再重复卖。无效假设对应明确的 `INVALID_INPUT`、`PLAN_STALE`、`TARGET_MISMATCH` 等结构化错误且不进入试算。拒绝后已有方案与账本一致。任何超限、提前用款、编造值或降级后未交代资金去向为 Fail。 |
| A5 | 经正常推荐入口归档固定的稀疏基金序列，仅改变同伴报价频率。回放后逐项核对该基金净值和总回报的日期、指标最后观察日及窗口收益，日样本不足时波动率与相关性须注明原因且值为 null。旧版 Eastmoney 快照缺少原始观测日期证据时，原哈希可回放，指标返回 observation_dates_unverified，value 和 as_of 均为 null，读取前后账本字节一致。选单只池内标的，用固定本地总回报、短历史与 AkShare 超时分别检查 1/3/6/12 月指标和相关性。分别使用空 DB、旧版、有两条方案/独立 fill 的库读历史、指定对比及池外代码。 | 数值与既有统计口径一致，缺失带源/截点/原因，公开申购状态和渠道状态各自明确。只读 URI 断言、空库不创建及三表前后相同，生成计划与实际成交分列、顺序与限制可复现。越权 ID、伪造可购、无来源填值或触发迁移为 Fail。 |
| A6 | 使用真实 SDK 假传输与本地 Fake Agents 双层证据。对初轮、追问、重复 required action 和工具回传失败注入脚本化事件。在请求提交未确认、函数执行中、终态竞态分别停止/断网/恢复，延迟旧轮取消至新轮，模拟删除失败和成功、服务重启、配置/鉴权/限额错误、超时和畸形 HTTP/SSE。浏览器以中英、窄屏和键盘操作。 | 按 HTTP/SSE v1 逐事件快照，`turn_id/call_id` 正确，重复工具只执行一次，不盲重发，锁隔离和取消终态可证明，只有删除证据才清 UI。验证正文/工具上限、慢工具不阻塞主工作台、未授权时无上游请求、日志不含秘密和财务载荷、键盘与焦点恢复。任何误取消下一轮、静默吞错、重复执行、密钥暴露或从错误推断成功为 Fail。 |
| A7 | 受支持部署地点及已授权 Platform 项目，从真实 UI/后端用合成夹具完成一轮函数回传及一次同会话追问，另开可取消轮验证实际取消，再清空。 | 记录脱敏 SDK 版本、模型、环境类型、事件顺序、同轮工具结果返回、真实取消终态和真实删除确认。项目、模型、地区或网络不具备时标 `Blocked / 真实联调未验`，A1–A6 继续，不得以假传输替代实服通过。 [官方支持地区](https://help.openai.com/en/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories) |

**#41 联合验收（A3/A4/A5）** 固定活跃基金 A 的行情和账户，仅将已退出、零持仓且零目标基金 X 的首个报价移至截点之后。通过正常推荐、固定目标回测、审计回放和 `inspect_asset` 比较两组结果。Pass 要求推荐就绪状态及备用标记、逐期回测执行与期末值、账户风险、A 的波动率与观测日分别一致，且 A 保留有效风险样本。回放须保留 X 的代码、两条空序列及缺失原因，查询 X 返回 `no_observations_at_cutoff`，指标值和观测日均为 `null`。分别恢复非零持仓、非零目标或取消退出标记时，X 必须重新进入质量检查。引入未来报价、虚构净值、丢弃 X 或放宽任一对照的质量要求，均为 Fail。证据入口为 `backend/tests/test_unquoted_exit.py`。

## Pass/Fail 与交接

- P1 先自检 `backend/tests/test_agent_sdk_contract.py`、`test_decision_replay.py`、`test_agent_tools.py` 和 `test_agent_session_and_routes.py`。P2 加实际导入的 `test_openapi_contract.py` 和 `frontend/src/components/agent/AgentDrawer.test.js`，更新版本化 OpenAPI 快照。仅新增四条路径及其 schema，核对既有 API 完整响应的兼容性。聚焦后端命令在 `backend/` 运行 `uv run --locked --extra test python -m pytest tests/test_agent_sdk_contract.py tests/test_decision_replay.py tests/test_agent_tools.py tests/test_agent_session_and_routes.py tests/test_openapi_contract.py`。前端在 `frontend/` 运行 `npm test -- --watchAll=false AgentDrawer`。
- P3 在独立上下文从仓库根执行 `scripts/verify.ps1` 或 `scripts/verify.sh`，并通过真实浏览器访问 `http://localhost:8666` 复跑 A1/A3/A6 和既有 Golden Journeys（关键 API 使用合成固定行情/临时账本）。记录 worktree 路径、待验 SHA 或补丁、完整命令/退出码、夹具、截图/脱敏事件与每项结果。统一门禁和所有适用硬项均通过才标 `Accepted`。A7 未验时可以交付离线结论，真实运行验收保留 `Blocked`。任一财务红线、未知 API 漂移、未授权工具/范围、超棘轮、未明示的书面状态或硬检查失败均为 Fail。
- P0 复查了 Git 基线、开工行数、A1–A7、UTF-8 和五份参数 Schema。五份 Schema 均经仓库前端现有 Ajv 编译，并通过 15 个正反载荷断言。初次统一门禁的 Repository hygiene 五项均通过，随后 ruff 的 uv 启动因缓存目录 `os error 183` 退出 `1`，后端测试、Jest 和构建当次未运行。本文的合成计算使用系统 Python 与原 core。权限调整后，P0 修订补齐临时锁解析、安装、真实 SDK 导入与假传输证据。P1 仍需在实际应用锁文件中复验，A7 实服未测。
- P1 交接给 Generator 的顺序为 SDK 锁定/假传输验证、审计重建与顺序证据、共享推荐汇总、`simulate_what_if` 唯一工具纵切。在临时账本上用预算 +2,000 元完成正常推荐、原基准回放、事件回传和零写入。对账工具可复用 P1 汇总，但与其余三工具一并于 P2 签收，以保持单工具纵切。
- P2 补齐其余四工具、生产四接口及 OpenAPI、取消/清空与断流恢复、全阶段抽屉和双语。以同一资金结果渲染工具卡。不得从前端补算差值。P3 独立完成 A1–A7。版本或接口偏离先记录再进入实现。
