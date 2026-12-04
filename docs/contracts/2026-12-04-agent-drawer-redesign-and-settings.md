# Sprint Contract — 智能助理界面暗色主题重构、移除逐次授权勾选与本机 Gemini 默认设置

- 状态：`Accepted`
- 基线工作区：Sprint 2 验收完成态（本地基线提交 `ae355b3` + 尚未提交的 Sprint 2 变更）
- 负责人：Antigravity（Design / Implementation / Verification）

## 目标与范围

- 目标：
  1. **视觉体系彻底融入主工作台（Redesign - Preserve）**：清除 [agent.css](../../frontend/src/styles/agent.css) 中的浅色青绿硬编码，100% 复用 [index.css](../../frontend/src/index.css) 暖暗橄榄黑 + 米白 + 琥珀金设计令牌；支持桌面端「标准 480px / 宽屏 720px」一键切换并持久化；修复状态获取失败或未配置时的错位排版与空下拉框。
  2. **本机供应商与 API Key 配置（默认 Google Gemini）**：支持在抽屉内「设置」页直接选择默认供应商（默认 `gemini`，预填 `gemini-2.5-flash` 可编辑，保留 `openai` 切换）、填写/清除 API Key、配置可选自定义 `base_url` 与跟随系统代理（`use_system_proxy`）、在线测试连通性（`POST /api/agent/test`），并将配置安全落盘至本机 `backend/data/agent_settings.json`（加入 `.gitignore`）。
  3. **移除逐次发送前的强制同意勾选**：在「设置」中保存并启用云端供应商配置即视为明确授权；对话输入框移除每次发送都要勾选的复选框，仅在底部保留一行极简可展开的云端留存提示；支持 `Enter` 发送 / `Shift+Enter` 换行。
- 允许路径：
  - `.gitignore`
  - `backend/agent/`（新增 `settings_store.py`；修改 `config.py`、`gemini_interactions.py`、`service.py`）
  - `backend/api/`（修改 `agent_models.py`、`agent_routes.py`）
  - `backend/tests/`（新增 `test_agent_settings.py`；修改 `conftest.py`、`test_agent_providers.py`、`test_agent_session_and_routes.py`、`test_openapi_contract.py`、`snapshots/openapi_contract.json`）
  - `frontend/src/components/agent/`（新增 `AgentSettingsPanel.js`；修改 `AgentDrawer.js`、`AgentDrawer.test.js`）
  - `frontend/src/styles/agent.css`、`frontend/src/i18n/agentTranslations.js`
  - `e2e/server_fixture.py`、`e2e/test_golden_journeys.py`、`docs/contracts/2026-12-04-agent-drawer-redesign-and-settings.md`
- Out-of-Scope：
  - 不触碰 3 份原有根目录未暂存删除文档（`ALGORITHM_DESIGN.md`、`EXPERT_REVIEW_BRIEF.md`、`EXPERT_REVIEW_RESPONSE.md`）。
  - 不修改 `frontend/src/i18n/translations.js`（维持 `788 / 790` 行棘轮）。
  - 不改变 `backend/core/` 任何领域计算或投资决策逻辑。

## 安全与隐私不变量

- [x] 本机设置接口永不回传明文 API Key，仅返回掩码预览与 `key_source`（`local` / `env` / `none`）。
- [x] `PUT /api/agent/settings` 与 `POST /api/agent/test` 走同一套 `LocalAgentRoute` 同源校验（`LOCAL_ORIGINS`、`application/json`、64 KiB 体积上限与 `Cache-Control: no-store`），并且不传/更新 Key 时保留既有本机 Key。
- [x] `backend/data/agent_settings.json` 已加入 `.gitignore`，测试环境通过 `QUANT_COMPASS_AGENT_SETTINGS_PATH` 彻底隔离，绝不读写用户真实配置文件。
- [x] 对存在进行中轮次时切换设置，通过 `TURN_ACTIVE`（409）拒绝重置运行中的桥接客户端，保证会话状态一致。
- [x] 后端 `/api/agent/chat` 仍保留 `cloud_consent` 校验边界；前端只在用户主动配置并启用云端服务后随发送提交 `cloud_consent: true`。

## API 与前端状态契约

| 接口或状态 | 当前行为 → 预期行为 | 兼容性、失败路径与验收场景 | 场景 |
| --- | --- | --- | --- |
| `backend/agent/settings_store.py` | 新增本机 JSON 设置存储（原子的临时文件替换写入）、密钥脱敏 `mask_api_key`、`base_url` HTTP(S) 校验与 `clear_api_key` | 支持 `QUANT_COMPASS_AGENT_SETTINGS_PATH` 环境变量覆盖；损坏 JSON 或非法字段安全报错 | G1, G2 |
| `AgentConfig` & `provider_status()` | 默认偏好从 `openai` 改为 **`gemini`**（默认模型 `gemini-2.5-flash`，OpenAI `gpt-4.1-mini`），支持 `base_url` 与 `use_system_proxy` 传给 OpenAI/Gemini 客户端 | 未设本机文件时兼容环境变量回退；`GET /api/agent/status` 返回脱敏 `api_key_masked`、`key_source`、`base_url`、`use_system_proxy`、`default_model` | G1, G2 |
| `PUT /api/agent/settings` & `POST /api/agent/test` | 新增同源设置保存与连通性探针接口；保存成功后关闭并清理缓存桥接器 | `reset_bridges()` 遇活跃轮次返回 409 `TURN_ACTIVE`；更新 `openapi_contract.json` | G2, G5 |
| `AgentDrawer.js` + `AgentSettingsPanel.js` + `agent.css` | 统一暖暗橄榄黑 + 琥珀金主题；支持 `480px / 720px` 宽窄切换；顶部「对话 / 设置」切换；移除每次发送前的强制勾选项；`Enter` 发送、`Shift+Enter` 换行 | 中英双语键 100% 对等（`agentTranslations.js`）；无硬编码浅色/青绿遗留；状态报错时也可打开设置 | G3, G4, G5 |

## 文件行数预算

| 文件 | 基线 / 新增 | 上限 |
| --- | --- | --- |
| `backend/agent/settings_store.py` | 新增 | ≤ 250 |
| `backend/agent/config.py` | 63 | ≤ 160 |
| `backend/agent/service.py` | 214 | ≤ 290 |
| `backend/api/agent_models.py` | 84 | ≤ 150 |
| `backend/api/agent_routes.py` | 238 | ≤ 290 |
| `frontend/src/components/agent/AgentSettingsPanel.js` | 新增 | ≤ 260 |
| `frontend/src/components/agent/AgentDrawer.js` | 144 | ≤ 260 |
| `frontend/src/styles/agent.css` | 261 | ≤ 400 |
| `frontend/src/i18n/translations.js` | 788 | ≤ 790（零改动） |

## 可执行验收场景（G1–G5）

- **G1（Gemini 默认 & 本机持久化 + 掩码）**：无环境变量时未配置默认状态清晰，写入 `gemini` 本机设置后重启/重查状态 `default_provider == "gemini"`，响应仅含掩码 `api_key_masked` 且无明文密钥。
- **G2（设置保存 + Base URL + 代理 + 连通性测试 + 409 保护）**：通过 `PUT /api/agent/settings` 配置 `base_url`、`use_system_proxy` 并保留/清除密钥；`POST /api/agent/test` 在模拟上游 200/401 下分别返回 `{ok: true}` 与 `{ok: false}`；进行中轮次改设置返回 409。
- **G3（移除逐次同意勾选 + 键盘送信）**：前端对话表单不含必填 checkbox，配置好即直接可 `Enter` 发送（发送体携带 `cloud_consent: true`），`Shift+Enter` 换行不提交。
- **G4（暗色主题融合 + 宽窄切换 + 未配置引导）**：全抽屉采用工作台深色 CSS 变量、零浅色残留、`480px / 720px` 可切换并持久化、状态报错或未配置时均可一键直达设置面板。
- **G5（门禁与双语）**：`scripts/verify.ps1 -WithE2E` 退出码 `0`（hygiene 5/5、ruff、backend pytest、Jest、production build、Chromium E2E 全过，0 console error，0 裸 i18n 键）。

## 最终验收证据（Sprint 3）

- 统一门禁：`powershell -ExecutionPolicy Bypass -File scripts/verify.ps1 -WithE2E` -> 退出码 `0`
  - Repository hygiene：`PASS [Line limits]`、`PASS [Core imports]`、`PASS [i18n parity]`、`PASS [Artifacts]`、`PASS [Instruction source]`（5/5 PASS）
  - Ruff lint & format：`All checks passed!`、`112 files already formatted`
  - Backend pytest：`503 passed, 3 warnings in 165.03s`（覆盖 `test_agent_settings.py`、`test_agent_providers.py`、`test_agent_session_and_routes.py`、`test_openapi_contract.py` 等 G1/G2 与回环同源校验）
  - Frontend Jest：`9 passed, 9 total` suites / `85 passed, 85 total` tests
  - Frontend production build：`Compiled successfully.`
  - Chromium E2E：`e2e/test_golden_journeys.py` `9 passed, 1 warning in 134.33s`（覆盖 G3/G4/G5：深色背景 `rgb(23, 25, 22)`、宽窄模式切换、设置页保存/掩码/清除密钥、无逐次同意勾选、0 console error、0 裸 `agent_` i18n 键）
- 关键实现与行数基线（均在棘轮上限内）：
  - `backend/agent/settings_store.py`：119 行
  - `backend/agent/config.py`：101 行
  - `backend/agent/service.py`：278 行
  - `backend/api/agent_models.py`：83 行
  - `backend/api/agent_routes.py`：255 行
  - `frontend/src/components/agent/AgentSettingsPanel.js`：210 行
  - `frontend/src/components/agent/AgentDrawer.js`：277 行
  - `frontend/src/styles/agent.css`：130 行
  - `frontend/src/i18n/translations.js`：788 行（未改动）
