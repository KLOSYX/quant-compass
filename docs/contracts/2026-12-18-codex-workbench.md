# Sprint Contract — Codex 工作台助手

状态 Accepted · 基线 6b52a2f · Planner / Generator 为主上下文，Evaluator 独立验收。
取代双云助手契约中的聊天供应商与执行方式。用户选定方案 B。

## 目标与范围

保留双语网页抽屉、主动简报、流式文本、本机工具卡片和会话操作。仅支持本机 Codex App Server，使用 stdio JSON-RPC 与隔离的只读 MCP。删除自研模型循环和 Python 沙箱。涉及 backend/agent、backend/api/agent*、相关测试及 OpenAPI、frontend/src 助手组件与翻译、e2e 和文档。持仓导入仍独立使用原配置。无其他 harness、自动交易或金融核心改动。新模块各不超过 350 行，已有热点只减不增，按统一门禁检查。

## API 与不变量

A1 /agent/status 与 send 仅 codex，旧供应商不得路由。删除聊天设置与探测，导入配置独立。每次发送须同意，绑定当前页面深拷贝。重启后不能串用旧会话。更新 OpenAPI 快照。
A2 六项工具沿用原实现和投影，不开放任意代码、文件或写入。既有对账和试算测试验证 Risk/RiskFree/Cash、费用、到账、限购、底线、目标与降级。零暴露采样和回测算法不变，沿用全量回归。
A3 合成 App Server 验证 SSE、恢复、取消、清除、拒绝越权、故障和多轮隔离。真实 CLI 验证握手及 MCP 发现，不提交真实账本。
A4 Jest 和浏览器抽屉验证单入口、授权、状态更新和简报。scripts/verify.ps1 门禁，独立验收记录结果。失败或缺证不得标为 Accepted。

## 用户补充的 Codex 界面适配

A5 暖白抽屉展示实际模型、推理强度和最近请求 token 数（有值时）、只读状态，支持复制回复与编辑重试。SSE v1 增加 codex 事件，恢复重放最新元数据。允许调整助手样式。Jest、真实 CLI 配合本机模拟 Responses 和浏览器验证。禁止输出隐藏推理、凭据或原始协议。

## 验收证据

独立 Evaluator 复验 A1–A5 通过。设置 QC_TEST_CODEX=1 后从根目录运行 scripts/verify.ps1 -WithE2E，退出 0。后端 506 项（既有时区警告两条）、Jest 132 项、Chromium 10 项通过，生产构建成功。首次 E2E 构建首页缺失导致 404，重新构建后全量复跑通过。

- A1–A2 见 test_agent_session_and_routes、test_openapi_contract、test_agent_tools、test_agent_review_regressions 及独立持仓导入测试。
- A3、A5 补强后运行 test_codex_mcp 和 test_agent_session_and_routes 共 5 项通过。Codex CLI 0.179.0 通过本机模拟 Responses 完成函数调用、结果回传与追问。只使用合成数据，未验证云端账户或真实回答质量。
- A4–A5 见 AgentDrawer.test.js、ProactiveAgent.test.js、test_golden_journeys.py。独立复核 390px 中文合成预览，未发现横向溢出。新标签页会话冲突与容量错误的反例见 Evaluator Rubric。
