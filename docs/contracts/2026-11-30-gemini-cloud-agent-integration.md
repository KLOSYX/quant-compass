# Sprint Contract — Quant Compass 双云端工作台助手

- 状态 `Ready`，2026-11-30。P0 锁定设计和离线 SDK 证据；功能验收由独立 Evaluator 执行。OpenAI 与 Gemini 实服各有一个 A7 结果。
- 实现基线 `d5a8012b54b660cc51d02deff14ebd35702b8a34`，分支 `swarm-pi/coder-codex_mx1zgtla_a86e35`。主仓 P0 工作树 HEAD 为 `e68c0e92b3ed8c3abac1524367118cf446a26012`。开工先将主仓 #49 的 [OpenAI 工作台契约](2026-11-29-workbench-ai-agent.md) 同步至实现分支，核对含 #35、#41 及截点空行情联合验收。P0 读取的主仓文档 SHA-256 为 `a38b293e608644109bfac6e7e4eaf87af471ff775e0a04be23943bbfb48f521f`。
- @planner 负责契约，@coordinator 派发，@coder 实施，@verifier 独立验收。本文扩展前契约的单供应商范围，其余财务语义、五份工具 Schema、故障边界和原验收继续适用。
- 已读插件导出的完整参考稿。选用其“方式二”：后端用 AI Studio 项目的 Gemini API key 调 Interactions，模型提出函数请求，本机执行函数，回传投影并链接上一条 interaction。文档另述托管沙盒、远程 MCP、云部署和个人订阅抵扣，本期仅采用模型加自定义函数的链路。个人会员或抵扣金不能证明 API 项目的模型权限、账单层级或剩余额度。[参考原文](https://docs.google.com/document/d/1tlGswY96ZT8OZVX7degjKaTxefe5f-4lHpQadfqCDX4/edit)

## 目标、允许路径与金融边界

用户在同一个工作台抽屉选择供应商、查看接收方与留存说明、主动同意，再提问。两家均可解释、对账、试算和查阅同一份本地资料。只配一家也可使用。配置检查、切换、刷新或任何一家报错都不会把消息转交另一家。

P1/P2 允许修改 `backend/{pyproject.toml,uv.lock}`、`backend/agent/` 内提供商配置、桥接、共享执行与会话生命周期、`backend/api/{agent_models.py,agent_routes.py}`、`frontend/src/components/agent/`、`frontend/src/i18n/agentTranslations.js`、`frontend/src/styles/agent.css`，以及针对本次功能的 `backend/tests/`（含 OpenAPI 快照）、`e2e/`、部署说明与契约。沿用现有抽屉挂载点及四条本地路由。P0 仅写本文。工具数据模型、审计库格式、核心决策、推荐/回测、全站翻译和全局样式均沿用基线。范围外包括自动换云重发、跨云记忆转移、自动下单、修改目标、财务库写入、Vertex/ADK 部署、云沙盒、搜索、URL 工具、远程 MCP、上传文件及云端凭据管理。

| 本地不变量 | 实施约束 | 验收 |
| --- | --- | --- |
| Risk、RiskFree、Cash 与在途款分别记账，Cash 零收益，未到账款不投入。现金底线、费用、额度、资格及到账限制约束交易。 | 共享确定性工具；模型仅叙述。只从同一工具结果分别生成本机卡片和云端投影。 | G2、G3、原 A2–A4 |
| 用户确认的目标、理论权重、本月受约束的交易和执行后结果分别呈现。实际成交独立，已有订单不重复卖出。 | 两家沿用 `WorkbenchContext` 的快照、过期/目标不符判断及恢复时的旧轮标识。 | G2、G3、G6 |
| 同截点、同输入的试算复用既有回放、`decide` 与共享推荐汇总。受限和降级时说明每笔资金去向。 | 还原顺序、哈希、时区、质量与截点，继承 #35/#41。历史读只读数据库；不同提供商不能改变样本、回测或会计结果。 | G2、G3、原 A3–A5 |

## SDK 与依赖实测

在 Windows 临时目录复制基线的 `backend/pyproject.toml` 和 `uv.lock`，使用与已验工作树相同的 CPython 3.13.12 和 uv 0.7.20。先 `uv add --no-sync google-genai`，再精确固定 `uv add --no-sync google-genai==2.8.0`。通用锁从 75 个包名增至 83 个，逐包比较原有 75 项版本全相等。新增如下：

| 直接依赖 | 新增纯传递依赖 |
| --- | --- |
| `google-genai==2.8.0` | `cryptography==45.0.7`、`distro==1.9.0`、`google-auth==2.63.1`、`pyasn1==0.6.5`、`pyasn1-modules==0.4.2`、`tenacity==9.1.4`、`websockets==16.1.1` |

保留 `openai==3.60.0`、`idna==3.18`、`httpx==0.28.1`、`httpx2==2.16.2`、`pydantic==2.11.7`、`fastapi==0.116.1`、`numpy==2.3.2`、`pandas==2.3.1`、`scipy==1.16.1`、`akshare==1.17.19`、`requests==2.32.4` 等原锁版本。另用原锁副本试算当日 PyPI 版 `google-genai==3.6.1`，uv 明确报其要求 `pydantic>=2.12.5,<3`，与项目固定项冲突。锁解析仍有基线 akracer extra 警告。`uv lock --check`、`uv sync --locked --extra test --no-install-project`、`uv pip check` 均通过，测试环境安装 79 项。两 SDK 在同进程可导入并取得目标资源。Windows 3.13.12 为实测运行环境，其余平台仅有通用锁解析证据。

以真实 SDK 的 sync/async 资源和 HTTPX MockTransport、合成 key、基线五份工具声明核对。13 次请求覆盖 sync 流式 create，async 后台建链、GET 流及快照、带游标续读、函数回传、追问、取消后 GET、三个 ID 分别 DELETE 和 503 单发。逐条断言方法、目标主机、路径、父 ID、调用 ID、投影及反序列化事件。只使用合成数据，未调用云服务。组合环境额外运行 `tests/test_agent_tools.py`、`tests/test_unquoted_exit.py`、`tests/test_agent_review_regressions.py`，37 passed，两个既有时区转 Period 警告。另跑基线 OpenAI 的 `tests/test_agent_sdk_contract.py` 和 `tests/test_agent_session_and_routes.py`，8 passed。组合环境合计 45 项定向回归通过。此处为 P0 证据。

**SDK 调用约定。** `client.interactions` 同步；`client.aio.interactions` 的四个方法均 await，返回流后再 `async for`。两者均无独立 `.stream()`。固定 Developer API 主机 `https://generativelanguage.googleapis.com`、`vertexai=False`、`api_version="v1beta"`，探针实际请求带 `Api-Revision: 2026-05-20`。版本锁定是必要的，该 SDK 自身仍提示 Interactions 用法 experimental。参数/返回类型的签名见文末。

| 实际调用 | 实际 HTTP | 适配语义 |
| --- | --- | --- |
| `create(input=...,model=...,background=True,store=True,...)` | `POST /v1beta/interactions` | 使用显式 model、system_instruction、同一注册表的五个 function tools，每次 create 重带。省略 agent、environment、内置工具与 webhook。生产首选建后台对象先拿 ID，再 GET 流；`create(stream=True)` 亦能解码。 |
| `get(id)`、`get(id,stream=True,last_event_id=cursor)` | `GET /v1beta/interactions/{id}`，后者查询串有 `stream=true` 和已知的 `last_event_id` | 每个 interaction 独立保存 ID、状态、可选游标。流可见 `interaction.created`、`step.start/delta/stop`、`interaction.status_update`、`interaction.completed` 或错误。读取判别字段 `event_type`；模型文本仅接收模型输出步骤的 text delta。 |
| `create(previous_interaction_id=parent,input=[...],...)` | 新的 `POST /v1beta/interactions` | 从已绑定父对象的 `steps` 读 `{type:"function_call",id,name,arguments}`。收到 requires_action 后 GET 完整函数步骤，按顺序一次回传同批所有 `{type:"function_result",name,call_id:step.id,result:[{type:"text",text:投影JSON}]}`；失败可带 `is_error:true` 和安全错误码。新建子对象，父 ID 指发出这些调用的 interaction；下一条用户追问链接上一轮最后成功的子 ID。 |
| `cancel(id)`、`delete(id)` | `POST /v1beta/interactions/{id}/cancel`、`DELETE /v1beta/interactions/{id}` | 取消返回 Interaction，DELETE 的标注返回类型为 object，204 可无正文。取消以匹配 ID 的状态核实。删除以该 ID 的成功 HTTP 响应作证。 |

**重复提交反例。** 2.8.0 的 `http_options.retry_options.attempts=0` 在测试中对同一 503 发出 **两次 POST**。固定版本的隔离适配器可取 `client.aio.interactions._client.with_options(max_retries=0).interactions`，同一故障实测只发一次。该入口含 SDK 私有属性，限在 Gemini 工厂内封装，升级须重跑 G1/G4。不得依据配置值推断零重试，也不得将内部生成的键当作服务端已承诺的幂等令牌。关闭客户端时释放共享 HTTP 资源。[官方交互与留存](https://aistudio.google.com/docs/interactions-overview) · [函数回传](https://aistudio.google.com/docs/function-calling) · [后台执行](https://aistudio.google.com/docs/background-execution)

## 配置、切换与云端留存

| 本机环境变量 | 含义 |
| --- | --- |
| `OPENAI_API_KEY`、`QUANT_COMPASS_AGENT_MODEL` | 原 OpenAI 配置，沿用 `client.beta.agents.sessions` 和 `environment={"type":"none"}`。 |
| `GEMINI_API_KEY`、`QUANT_COMPASS_GEMINI_MODEL` | Gemini 专用后端配置；生产使用显式模型，需支持后台运行、流、函数调用。探针模型字符串 `gemini-3.8-flash` 只作为夹具。忽略其他供应商凭据及自定义目标 URL，避免环境变量改变接收方。 |
| `QUANT_COMPASS_AGENT_DEFAULT_PROVIDER` | 可选 `openai\|gemini`，供新版抽屉首次选择。未设置时优先已配置 OpenAI，其次 Gemini，均缺则为 null。显式值非法或指向未配置方时为 null，展示配置提示，用户仍可主动选可用方。 |

状态检查只读后端配置，不联网。key/model 齐全仅说明已配置。新版 UI 始终显式发送所选 provider。切换只切本机视图：每个 owner、每家最多一条本地会话，按该方恢复已有会话或展示空对话，各有独立消息、同意与请求 ID。切换时复核接收方、模型及留存，清空未发送的跨方问题或由用户重新输入，绝不迁移历史、上下文、工具结果或 consent。活动、取消中、提交未确认、删除中或部分删除须先处理，锁内拒绝竞态发起第二轮；工作台其余入口可用。上游无 ID 的不确定提交见下节。

- OpenAI 提示由 OpenAI 托管会话，美国数据驻留，Agents API 不支持 ZDR；`none` 约束执行环境。删除确认针对该托管会话。[OpenAI Agents API](https://developers.openai.com/api/docs/guides/agents-api/overview)
- Gemini 提示由 Google 接收并保存交互以支持续聊与恢复，本实现使用 `store=true`。官方默认免费层 1 天、付费层 55 天，付费项目可设 7/14/28/55 天，提早清理会影响续聊。免费服务的数据可能用于改进产品并经人工审阅，遵守相应地区条款，勿提交敏感信息。付费服务一般不以提示与响应改进产品，安全与合规日志另行适用；逐 ID 删除的确认仅指项目中的交互对象。UI 展示两类规则，不能从 key 推定层级、数据驻留地或承诺零留存。[Google 留存](https://aistudio.google.com/docs/interactions-overview#data-storage-retention) · [Google 服务条款](https://aistudio.google.com/docs/terms)
- 真实家庭财务数据启用前须确认项目及用途符合 Google 服务条款、项目关联有效 Cloud Billing，按实际项目设置告知用户；未知层级仅用合成夹具核验。不同模型的免费访问、额度及后台权限以项目为准。仅在官方支持地区使用，名单含新加坡、美国等，当前未列中国大陆；不从时区推断部署地。条款将 API 用途限定为专业或业务开发，并对 EEA、英国、瑞士规定付费服务条件。该家庭工作台的实际部署用途应单独核对；P0 未确认其服务资格。A7 记录部署地区、项目层级及是否实际获准，拒绝时原样报告。[支持地区](https://aistudio.google.com/docs/available-regions) · [模型计费](https://ai.google.dev/gemini-api/docs/pricing) · [服务条款](https://aistudio.google.com/docs/terms)

## HTTP、SSE 与本地会话

| 端点 | 冻结的增量与兼容性 |
| --- | --- |
| `GET /api/agent/status` | 保留四个原顶层字段 `enabled,configured,model,retention` 及其 OpenAI 口径，避免旧 UI 在 Gemini-only 模式下展示 OpenAI 同意文案却转发给 Google。追加 `default_provider:"openai"\|"gemini"\|null` 与 `providers:{openai:{configured,model,retention},gemini:{configured,model,retention}}`；configured 为布尔、model 可空，retention 分别固定为 `openai_hosted_session`、`gemini_stored_interactions`。新 UI 按 providers 渲染。保留 owner cookie 签发和 no-store。 |
| `POST /api/agent/chat` | `mode=send` 增加可省略的 `provider:"openai"\|"gemini"`，省略固定解释为 openai，显式 null/其他值 422。与 UI 默认分开：前者保护老客户端，后者只管新客户端的初选。仍须 `cloud_consent:true`。绑定后 provider 不可变；owner 正确但会话与所选 provider 不符返回 `409 PROVIDER_MISMATCH`，不触发任一上游。未配置返回 `503 AGENT_UNAVAILABLE`。recover 正文保持 `{mode,session_id,request_id}`，只按所有者和原轮绑定查找。 |
| `POST /api/agent/sessions/{session_id}/cancel` | 正文仍是 `{request_id}`，服务端决定 provider 和原轮。保留 200 终态、202 cancelling、409 TURN_MISMATCH。禁止将延迟取消打到下一轮或另一方。 |
| `DELETE /api/agent/sessions/{session_id}` | 仍无正文。仅当该会话全部需要删除的上游资源已有确认时返回 `200 {session_id,deleted:true}`。活动轮 409，超时或上游失败沿用 502/504 安全错误，保留本机映射、卡片和待删进度。 |

SSE v1 沿用前契约六个事件 `session,text_delta,tool_start,tool_result,error,done`、公共四字段、seq 与 heartbeat。仅首条 session 追加 `provider`（旧客户端可忽略）；新版客户端发现与当前订阅不符就停止渲染，旧服务缺此字段只可按 OpenAI 兼容。所有流仍以本地 UUID 关联。模型步骤索引在 Gemini 每个子对象内重新计数，适配器须给每条本地轮次分配稳定且互不覆盖的 part/index。丢包后从已确认快照以 replace 重建，排除思考内容、签名、工具参数及供应商原始事件。

OpenAPI 仅允许状态模型、send 模型及上述错误说明的增量；recover/cancel/delete 输入与既有成功体保持兼容，非 Agent 路由不得漂移。更新 `backend/tests/snapshots/openapi_contract.json` 并审查规范化 diff，另用运行态断言 SSE 的新增字段及 Content-Type。继续执行同源检查、严格 JSON 校验、owner 隔离、64 KiB 请求、4,000 码点、15 秒 heartbeat、8 次不同工具调用/轮、15 秒/工具、90 秒/整轮、10 秒/取消或删除请求、本机卡片 48 KiB、模型投影 8 KiB、文本 32 KiB 和**两家合计**最多 2 个本地工具工作单元。

### 云端生命周期与不确定状态

1. 先在服务端原子保留本地 `(owner,provider,session_id,request_id)`，同 owner 只准一个活动轮；相同 request_id 跨方重放也不得二次发送。签发 session 事件，记住原快照和后台任务。后端为 Gemini 按父子顺序记录**每个**已获知的 interaction ID、提交阶段、最后成功的会话头、该轮当前子 ID、游标、工具结果及删除确认，仅在进程内保存。上游 ID 不作客户端权限凭证。
2. `requires_action` 是本地执行的中间态。用父 ID 加函数 step.id 去重；在本地原始 Schema 上重新验证，拒绝未知工具、池外代码及模型指定 DB/URL。完整步骤封存前不执行；缺 ID、同 ID 不同参数或错父链均报错。对同一 interaction 的多个工具结果只建一个子节点。批次检查取消、锁、余量，禁止一个已提交的 continuation 在重连后再次 create。若取回的模型完成快照仍含本轮未回答的函数步骤，应按完整步骤集合处理后才结束本地轮次；历史步骤与已消费步骤不得再执行。
3. 刷新用原 `session_id/request_id` 订阅。Gemini 有上游 ID 时 GET 状态/步骤，必要时用最后可信 event_id 续流；无游标则重建快照并按本地 part、tool_id 去重。只在已确认完成的完整链上推进下一轮头。已核实 failed/incomplete/budget_exceeded 映射 failed 并给安全错误，已核实 cancelled 映射 cancelled。竞态完成按实际完成报告。SSE EOF、网络异常、浏览器 abort、HTTP 202 或本地任务退出均不足以确认终态。
4. 未真正发出前可在锁内撤销本地提交。POST 可能已发出但没有返回新 ID（含子调用）时记 `unconfirmed`，保留锁，禁止重发、从父状态猜子终态或声称清空。可恢复本地现有证据；若永远没有 ID，界面明确无法核实、提示在 AI Studio 项目日志检查。进程重启丢失本地绑定，返回原有 404，用户可明确开始新的本地对话，旧云记录仍需在项目侧处理。
5. Stop 将意图绑定原轮，停止发起工具及后续 create，待已提交的当前 ID 到达后只取消它。已知活动 ID 调 cancel，核对响应 ID/状态，必要时 GET；requires_action 下若服务端不支持取消，保留待确认状态及实际错误，没有可归属的云端终态就不报 cancelled。停止与子提交共用锁，若提交已过发送边界先等待子 ID。后台任务与浏览器挂断分离，实际运行时间仍受原 deadline 约束。
6. Gemini 清空按从叶到根对所有已知 ID 逐个 DELETE，登记每条成功应答，可分次在 10 秒预算内完成；部分成功锁住该会话，仅续删剩余项。超时、首次 404、权限错误、未知子 ID 均不足以声明整链已删除。无未知提交且从未发过云请求的空会话可本地释放。只清当前方；跨方已有会话可独立恢复。OpenAI 继续原 session 删除协议。
7. 浏览器仅在 sessionStorage 分方存本地 UUID、待恢复 request_id 和选中的 provider；旧 `quantCompass.agent.session/pending` 仅迁移进 OpenAI 槽。接受新指针后再清旧键。刷新/切换后重置同意，恢复只订阅，不发新问题。财务表单、未提交编辑、确认目标和主方案沿用工作台入口。权限失败、会话过期和部分删除须显示原因与可执行下一步。

## 复用与实施拆分

- **P1（双云纵切）** 先同步 #49。按上表锁依赖，在 `AgentService` 把单一 bridge 改为按 provider 创建，把按 owner 唯一会话改为 owner 下的提供商槽及共享活动锁。保留 OpenAI `AgentBridge/SessionLifecycle`；增加独立 Gemini 适配器。共享 `ManagedTurn`、事件投递、预算、限流、去重及安全错误；供应商只负责请求/事件转换和生命周期。共享 SDK 客户端按服务生命周期关闭。先用一条 `simulate_what_if` 打通状态、会话、工具结果和静态 UI。
- **P2（完整行为）** 两家从同一 `registry.WORKBENCH_TOOLS` 取 `get_workbench_snapshot`、`explain_plan_reconciliation`、`simulate_what_if`、`inspect_asset`、`get_decision_history` 的定义、参数及执行入口，复用 `execute_bounded`、`ToolOutcome.model_data` 与只读 `replay_decision`。限流器移到服务级共用，超时的线程占用槽位直至真正退出。传云仅安全投影或错误码。前端复用 `AgentContextBuilder`、现有工具卡、过期检测和 SSE parser，增加供应商选择、留存文案、同意重置及分方恢复，再补停止、删除、错误和双语 E2E。
- **行数预算** 用 UTF-8-sig `splitlines()` 计物理行。工作树实测 `backend/api/routes.py` 1165，零反弹、实效上限 1165（任务硬上限 1170）；`frontend/src/PortfolioOptimizer.js` 570，上限 578（+8）；`frontend/src/App.css` 91，上限 91；`frontend/src/i18n/translations.js` 788，上限 788。所有本期新增和变更的其他源码/测试模块逐文件 ≤600 行。现有 `bridge.py` 345、`service.py` 149、`lifecycle.py` 164、`turn.py` 116、`tools.py` 101、`agent_routes.py` 227、`agent_models.py` 70、`AgentDrawer.js` 116、`useAgentConversation.js` 152、`agentTransport.js` 105。独立测量所有双云工作台模块，尤其是 `backend/agent/` 和测试目录，原 hygiene 扫描不完整。无关的基线历史超限文件沿用原棘轮，锁文件及 OpenAPI JSON 是生成数据。不得放宽仓库门禁。

## 独立验收与交付证据

| ID | 运行场景及证据 | Pass / Fail 判据 |
| --- | --- | --- |
| G1 锁与传输 | 从基线副本按上文锁定并比较包版本；在实际新锁运行 `uv sync --locked --extra test`、`uv pip check` 和两家真实 SDK 假传输测试。逐条记录脱敏方法、路径、revision、请求次数，注入超时及 HTTP 503。 | 原 75 个版本恒等；创建/续接遇到不确定提交时物理 POST 各仅一次；断言无凭据、原始快照、托管沙盒或其他工具出现在请求载荷。 |
| G2 原 OpenAI 回归 | 再跑前契约 A1–A6、#35/#41、真实 SDK 假传输、Golden Journeys。分别运行无 key、仅 OpenAI、仅 Gemini、两者均配置及显式默认不可用。用未升级客户端省略 provider 发起首轮/追问。 | 原 OpenAI 独立可用，原请求/事件、状态字段、财务结果和恢复/清空语义通过。旧客户端在 Gemini-only 部署不发送至 Google。状态查询与选择不出网；错 owner 返回 404。 |
| G3 单工具与双云数值 | 同一合成审计库、同一 decision_hash，按前契约 A3 试算新增预算 +2000；其余四工具逐项在两家重放。加入过期、目标不符、限购/费用、在途与现金底线、只读历史、#41 空行情。 | 同一工具执行器，结构化数据、来源、缺失原因、金额和原契约残差一致。逐表/目标/表单前后相等；云端记录只有五项 function 声明与最小投影，本地卡片保留完整允许字段。 |
| G4 多步与恢复 | Gemini 有函数步骤、重复事件、同批两个函数、未知函数、续接和下一轮追问；断开于创建前、已提交未获 ID、已知 ID、函数中、结果提交未获 ID。注入错父 ID、游标缺失、拆包 UTF-8 和旧流晚到。 | 核对父链与 call_id、一批一次续接、重放零重复；旧流无法覆盖新方或新轮。无证据输出 unconfirmed，未确认期间锁生效；同轮工具 ≤8，跨供应商全局工作单元 ≤2，全部原资源上限通过。 |
| G5 停止与清空 | 在取 ID 前、运行中、requires_action 及子提交竞态停止。故意让取消落在自然完成之后。建三节点链，注入单项 403/404/超时、部分删除与重试，另保留另一方会话。 | 每次只针对原轮的 ID，202 与已核实终态可区分；实际终态与 UI 一致。清空按节点核对，部分成功保留本机视图；只有全链可确认才 `deleted:true`。另一方调用与记录均不受影响。 |
| G6 前端及契约 | 真实浏览器在 8666 测双语、键盘、窄屏、选择/切回、同意、拒绝、刷新、旧键迁移、跨 tab 及并发。比对非 Agent OpenAPI，审查 Agent diff，并实测 v1、行数、日志和完整统一门禁。 | 无跨方文本、账本、ID、同意复用或后台重发；403/409/503 清晰显示。保留未提交财务编辑；过期方案不能试算。任一未记录 API 漂移、超预算文件或财务副作用为 Fail。 |
| A7-O / A7-G 实服分列 | 在各自受支持地区及获授权项目，从真实 UI 用合成夹具完成一次工具调用、同会话追问，另轮实际取消再清空。Gemini 核对多节点逐条删除；OpenAI 核对托管 session 删除。 | 每家分别记录模型、SDK、地区、层级/授权、脱敏事件序列、取消终态及删除确认。费用、权限、地区或网络条件不具备，逐家标 Blocked 并记录原因。P0 两项均为「真实联调未验」。不得从另一家或假传输继承 Pass。 |

在实现分支由 @verifier 从根目录执行 `scripts/verify.ps1` 或 `scripts/verify.sh`。定向入口见下列命令（前两条从 `backend/`，第三条从 `frontend/` 执行；Gemini 测试文件由 P1/P2 落盘）：

```sh
uv run --locked --extra test pytest -q tests/test_agent_sdk_contract.py tests/test_agent_session_and_routes.py tests/test_decision_replay.py tests/test_agent_tools.py tests/test_agent_review_regressions.py tests/test_unquoted_exit.py tests/test_openapi_contract.py
uv run --locked --extra test pytest -q tests/test_gemini_sdk_contract.py tests/test_agent_providers.py
npm test -- --watchAll=false --runInBand
```

复核实际生产构建与离线浏览器结果，再核 A7-O/G。交付附工作树、SHA、命令、退出码、OpenAPI diff、各模块行数和逐项证据。离线与实服结论分列；无法核实的删除、跨方发送、伪造已取消、未授权工具、财务不一致或放宽任一门禁均为 Fail。全部适用项有独立通过证据后方可标 Accepted。

## #62 契约修订：首月计划与回测账本的精确相等

修订锚点为双云候选 `942f3e4f37e75fef32dd37ca7dc577e8c6a08161`。对保存的 `d5a8012` 基线和该候选分别原样运行 `repro_p6.py`，均为 `Failures 2`、退出码 1，与 `financial-baseline.log`、`financial-current.log` 一致。这两个版本的执行、账本、回测及 P6 属性测试文件无差异。证据目录为 `C:\Users\klosy\Documents\QuantCompass-Verification\gemini-integration-d5a8012\`。

**不变量。** 在同一截点、同一组已规划交易和相同估值价格下，本月推荐与首期回测须以同一金额记账。卖出应收的分账应保全总额；执行后持仓在计划和账本中应对同一笔近清仓交易采用一致的表示。原 P6 中计划、执行与归因的逐字段 `==` 是本项验收依据。

两例的资产顺序均为 A、B、RiskFree，目标各为 1/3，净值均为 1，期初 Cash、可用已有现金、买卖费率均为 0，规划买入天数为 1。`exit_b=False`、`settle_exit=False`。下表金额单位为元。

| 固定反例 | 已定位的数值路径 | 修复后必须满足 |
| --- | --- | --- |
| ① 期初持仓 (0.01, 0.01, 2.0)，新增 0，现金底线 2.02 | `execution.execute_monthly_plan` 按“风险资产净卖出合计加 RiskFree”得到总应收 2.02；补储备卖款先累计 RiskFree 再累计风险资产，得到 2.0199999999999996。`ledger.AccountUnitLedger.apply_execution` 分桶后把余量 4.440892098500626e-16 按现有阈值移除，仅记下较小的储备修复桶。 | 本例的卖款全用于补储备。推荐和回测的 `pending_sale_proceeds`、归因的 `PendingCash` 三者精确等于 2.02，修复储备的卖款仍为应收，可用 Cash 不因此增加。含真实可再投资卖款或分红应收时仍分账。 |
| ② 期初持仓 (0, 0.01, 0)，新增 2，现金底线 2.01 | 计划对 B 计算卖出 0.009999999999999787，卖后剩余 `0.01 - gross_sell = 2.1337098754514727e-16`，零买入使该值进入 `FundExecution.executable_holding`。账本在 `apply_execution` 按既有近零判断将 B 份额记为 0，回测归因按份额得到 0.0。 | 推荐行、回测执行行、账本归因的 B 期末持仓均精确等于 0.0；卖出毛额、费用、净回款和剩余持仓相互对账，不得以统一舍入截去真实的小额持仓。 |

**书面允许范围。** 仅为上述两项对齐，允许在 `backend/core/execution.py` 的 `execute_monthly_plan` 及必要时在 `backend/core/ledger.py` 的 `AccountUnitLedger.apply_execution` 修正尾差。按来源一致地计算最终持仓及应收分桶；现金底线、交易决策、结算时点、费用及 RiskFree/Cash 分离继续按原规则执行。禁止全局调整 epsilon、统一按分取整，或用展示层覆盖数字。对原“核心决策、推荐/回测沿用基线”和 600 行预算的例外仅限本节列明的路径及预算。

| 路径 | 候选实测行数 | #62 预算及用途 |
| --- | ---: | --- |
| `backend/core/execution.py` | 658 | 既有棘轮 658，只减不增。这是本项唯一允许超过 600 行的变更模块。 |
| `backend/core/ledger.py` | 311 | 默认上限 600，仅处理同一笔执行的持仓入账及两类卖出应收。 |
| `backend/core/backtest.py` | 711 | 既有棘轮 711，仅作为独立读出端核对执行历史与归因。 |
| `backend/tests/test_financial_invariants_property.py` | 589 | 原样运行 P6，保留全部精确相等断言、生成策略和覆盖范围。 |
| `backend/tests/test_plan_ledger_precision.py`、`docs/harness/EVALUATOR_RUBRIC.md` | 新测试；Rubric 53 | 新测试 ≤600 行，固定上表两组输入，复用已有夹具走推荐和首期回测；Rubric 追加不变量、反例及测试入口。 |

**G2/P6 验收。** 先让两条固定回归在未修复版本分别命中原字段，再在修复候选验证。禁止改为 `pytest.approx`、`isclose`、断言前舍入或只比较展示字段。保留原 P6 中独立的账本归因，以及其他资金守恒和费用检查。

1. 从候选工作树以其 backend 解释器运行证据目录中的 `repro_p6.py <候选工作树的 backend 路径>`，要求输出 `Failures 0`、退出码 0。
2. 从 `backend/` 运行 `uv run --locked --extra test pytest -q tests/test_plan_ledger_precision.py tests/test_financial_invariants_property.py`，固定反例与原生成属性均须通过。
3. 从仓库根运行 `scripts/verify.ps1 -WithE2E`，要求完整门禁退出 0。由 @verifier 独立记录候选 SHA、两组金额、门禁退出码和 Rubric 入口。双云 A7-O/G 仍按各自实服证据判定。

## 附录：已安装 SDK 的方法签名

下表代码由绑定资源的 `inspect.signature` 取得。省略哨兵对象的内存地址统一记为 `OMIT`；`NOT_GIVEN` 是 SDK 的 timeout 哨兵。同步与异步参数同名、同序、同默认值；仅流容器类型与 await 方式不同。

```text
create(
    *,
    api_version: str | None = None,
    input: interaction_create_params.Input,
    model: ModelParam | Omit = OMIT,
    background: bool | Omit = OMIT,
    environment: interaction_create_params.Environment | Omit = OMIT,
    generation_config: GenerationConfigParam | Omit = OMIT,
    previous_interaction_id: str | Omit = OMIT,
    response_format: interaction_create_params.ResponseFormat | Omit = OMIT,
    response_mime_type: str | Omit = OMIT,
    response_modalities: List[Literal['text', 'image', 'audio', 'video', 'document']] | Omit = OMIT,
    service_tier: Literal['flex', 'standard', 'priority'] | Omit = OMIT,
    store: bool | Omit = OMIT,
    stream: Literal[False] | Literal[True] | Omit = OMIT,
    system_instruction: str | Omit = OMIT,
    tools: Iterable[ToolParam] | Omit = OMIT,
    webhook_config: WebhookConfigParam | Omit = OMIT,
    agent: Union[Literal['deep-research-pro-preview-12-2025', 'deep-research-preview-04-2026', 'deep-research-max-preview-04-2026'], str] | Omit = OMIT,
    agent_config: interaction_create_params.AgentConfig | Omit = OMIT,
    extra_headers: Headers | None = None,
    extra_query: Query | None = None,
    extra_body: Body | None = None,
    timeout: float | httpx.Timeout | None | NotGiven = NOT_GIVEN,
) -> Interaction | Stream[InteractionSSEEvent]
# async -> Interaction | AsyncStream[InteractionSSEEvent]

get(
    id: str,
    *,
    api_version: str | None = None,
    include_input: bool | Omit = OMIT,
    last_event_id: str | Omit = OMIT,
    stream: Literal[False] | Literal[True] | Omit = OMIT,
    extra_headers: Headers | None = None,
    extra_query: Query | None = None,
    extra_body: Body | None = None,
    timeout: float | httpx.Timeout | None | NotGiven = NOT_GIVEN,
) -> Interaction | Stream[InteractionSSEEvent]
# async -> Interaction | AsyncStream[InteractionSSEEvent]

cancel(
    id: str,
    *,
    api_version: str | None = None,
    extra_headers: Headers | None = None,
    extra_query: Query | None = None,
    extra_body: Body | None = None,
    timeout: float | httpx.Timeout | None | NotGiven = NOT_GIVEN,
) -> Interaction
# async -> Interaction

delete(
    id: str,
    *,
    api_version: str | None = None,
    extra_headers: Headers | None = None,
    extra_query: Query | None = None,
    extra_body: Body | None = None,
    timeout: float | httpx.Timeout | None | NotGiven = NOT_GIVEN,
) -> object
# async -> object
```
