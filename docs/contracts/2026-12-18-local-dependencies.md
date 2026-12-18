# Sprint Contract — 本地项目依赖更新

状态 Accepted · 基线 6b52a2f 加已验收工作台补丁。主上下文更新，独立 Evaluator 复核。
范围为前后端依赖清单、锁文件、项目安装环境、直接兼容适配、测试与本契约。新文件少于 150 行，热点不增长。不升级全局工具，不改资金算法、用户数据或授权。保留 Python 3.11 支持和现有构建方式。

- D1 升级可兼容的直接与传递依赖，重建本地环境，核对锁文件及依赖树。记录兼容性保留项。
- D2 按 scripts/verify.ps1 -WithE2E 验证后端、Jest、生产构建和 Chromium。不能以放松业务断言绕过兼容性问题。

## 升级范围与复核

- 后端保留 Python 3.11 起的解析分支，本机在 Python 3.13.12 实测。uv.lock 中 60 个原包版本变化。pandas 沿用 2.3 系列，python-dateutil 沿用 2.9 系列，避免在本次依赖维护中同时迁移日期和时间序列语义。tenacity 遵循 google-genai 上限。uv lock --check 和 uv pip check 均通过。
- npm outdated 无待更新直接包。补齐 ECharts 与 PostCSS 的 YAML 依赖，npm ls --all 与 npm ci --dry-run 通过。web-vitals 更新为 on 系列接口，仍须显式提供回调。开发服务器实际编译成功并收到热更新连接消息，SockJS 回环收发通过。webpack 开发模式仍提示输出路径与弃用警告。
- 使用 websocket-driver 0.8.3 覆盖旧开发依赖。npm audit 最后报告 61 项（高 12、中 45、低 4），均沿 react-scripts 依赖树引入。保留当前构建框架，没有强制安装 npm 建议的 react-scripts 0.0.0。
- 更新 FastAPI 校验错误的 OpenAPI 可选字段 ctx、input。API 漂移测试按新版路由上下文定位处理函数，浏览器夹具保留没有 path 属性的嵌套路由。普通基金测试改为检查未调用项目实际的货基历史读取入口。独立复核未发现断言削弱。

## 验收证据

最初联合门禁因新版 FastAPI 嵌套路由没有 path 属性而未能启动 E2E。修复夹具后分开复跑，scripts/verify.ps1 退出 0，后端 513 项、前端 158 项及生产构建通过。相同门禁的 Chromium 命令退出 0，13 项通过。两次构建间有并行的历史核对界面改动，浏览器验证使用本轮依赖升级后已部署的构建。后端仍有 NumPy 时间单位弃用和时区转换警告。

本机 127.0.0.1 的 8666 服务已切换。Chromium 160 读取新主包并进入基金池，核对 OpenAPI 新增校验错误字段。没有使用真实账户调用外部模型或验证在线行情。
