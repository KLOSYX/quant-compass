# Quant Compass 前端

使用 React、Vite 和 Vitest。建议 Node.js 24.15 以上的 24.x 版本。支持的版本范围见 package.json 的 engines。

在 frontend 目录运行 npm ci，按 package-lock.json 安装依赖。旧版工作区首次迁移也使用此命令。

| 命令 | 用途 |
| --- | --- |
| npm start 或 npm run dev | 在 http://127.0.0.1:3000 启动本地开发服务器，支持 React 热更新 |
| npm test | 运行完整 Vitest 测试后退出 |
| npm run test:watch | 监听修改并重跑相关用例 |
| npm run lint | 使用 Oxlint 检查未定义变量、JSX 及 React Hooks |
| npm run build | 先检查代码，再从根入口 index.html 生成 build 目录，带哈希的资源位于 build/static |
| npm run preview | 在同一开发端口预览已经构建的前端 |
| npm audit | 审计包括开发工具在内的锁定依赖 |

开发和预览时，/api 请求转发到本机 8666 端口。需要真实数据时，在另一个终端的 backend 目录运行以下命令。

```sh
uv run uvicorn main:app --host 127.0.0.1 --port 8666
```

日常使用可从仓库根目录运行 start.ps1 或 start.sh，统一由 FastAPI 提供页面和 API。开发端口和统一服务端口使用各自的浏览器存储。

新组件可使用 .jsx。已有 .js 组件和测试由 vite.config.mjs 中的 Oxc 转换处理。测试环境使用 jsdom 与 Testing Library。单独验证一个文件可以运行 npm test -- src/HistoryReview.test.js。
