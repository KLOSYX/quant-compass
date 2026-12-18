# Sprint Contract — 工作台浏览器登录

状态 Accepted · 基线 6b52a2f 加已验收的 Codex 工作台补丁 · 主上下文规划及实现，独立 Evaluator 验收。

## 目标与边界

移除首次使用的终端操作。仅在用户点击后向专用 Codex App Server 请求 ChatGPT 浏览器登录，展示等待、重开、取消、失败重试和成功返回。工作台不接收密码、授权码或令牌。不引入其他供应商、自动安装、交易或账户写操作。沿用原独立目录，不读取开发用凭据。范围为 backend/agent、backend/api/agent*、助手 UI 与翻译、OpenAPI、相关测试、README 和本契约。新文件各不超过 250 行，热点遵守门禁。所有金融不变量不变，登录进程不连接 MCP、不发送账本或启动对话，原回归继续运行。

## API 与验收

- L1 新增 POST /api/agent/login，GET、DELETE /api/agent/login/{id}。仅本机、已签名 owner、单一登录、仅官方地址，拒绝越权，无缓存。独立进程由成功、取消、超时、关闭回收。更新 OpenAPI 快照。
- L2 双语抽屉直接发起，拦截弹窗时可手动打开。刷新恢复等待，成功刷新状态，仍须聊天授权。CLI 缺失时提示安装，原已登录用户继续可用。
- L3 pytest 模拟完整授权事件并用本机 CLI 验证启动和取消，不使用真实账户。Jest 验证状态及异常，Chromium 验证生产抽屉。scripts/verify.ps1 与独立评审通过才可 Accepted。

## 验收记录

独立 Evaluator 对 L1–L3 定向复验通过。设置 QC_TEST_CODEX=1 后运行 scripts/verify.ps1 -WithE2E，退出 0。后端 512 项、Jest 136 项、Chromium 11 项通过，生产构建成功。登录与 OpenAPI 测试首次运行出现 Windows 访问冲突诊断，单独重跑 12 项及全量门禁均通过，未复现。

test_codex_login 验证本机 CLI 授权链接及取消、模拟回调与隔离。AgentDrawer.test.js 覆盖拦截弹窗、刷新、切换设置与聊天。test_browser_login_drawer 模拟授权完成。另以真实本机 CLI 及 390px Chromium 验证生产构建的打开、切换、刷新与取消，浏览器在本机拦截授权页，未使用真实账户。
