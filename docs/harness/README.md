# Quant Compass Agent Engineering Harness

仓库级 Agent 指令见 [AGENTS.md](../../AGENTS.md)，算法依据和执行语义见 [ALGORITHM_DESIGN.md](../../ALGORITHM_DESIGN.md)。接口形状从应用生成的 OpenAPI 及受版本控制的快照核对，默认值和门槛以对应实现或门禁配置为准。

## 三阶段工作流

1. **Planner → Sprint Contract**。确认用户可见结果、非目标、受影响的资金不变量、许可路径和最小可复现验收场景。按 [模板](SPRINT_CONTRACT_TEMPLATE.md) 把契约存入 [`docs/contracts/`](../contracts/README.md)，锁定基线提交和可量化的 Pass/Fail 条件。范围或验收条件变化时，先更新契约并记录依据。
2. **Generator**。按契约实现并执行统一门禁与场景自检。交接契约路径、worktree 路径、基线和待验版本、变更清单、复现命令、输出或证据路径及未验证项。未提交的改动需明确交接对应补丁或工作树状态。
3. **Context Reset → Independent Evaluator**。在新上下文从契约、代码和交接材料开始，按 [Evaluator Rubric](EVALUATOR_RUBRIC.md) 独立运行门禁、构造反例并验收实际入口。逐项记录实际结果。失败时将反例交回 Generator，修复后由 Evaluator 复测。

## Ratchet 棘轮

- 基线用契约里的 Git 提交定位，计数口径以门禁脚本为准。现有超限热点在修改后只能持平或缩减，新增文件按门禁预算核验。按职责提取逻辑，避免把体量或耦合转移到另一热点。
- 沿 `frontend/src/` → `backend/api/` → `backend/core/` 的职责边界评审。核心负责计算与交易规划，API 负责协议适配与展示数据，前端消费后端结果。沿实际入口核查金额、费用、配置偏差的计算归属。

## 隐蔽 Bug 固化

1. 提炼与单个样本无关的不变量，记录最小反例及预期结果。
2. 将反例落进属性测试、独立 Oracle 或贯穿实际入口的 E2E，用可重复输入证明旧行为失败、修复后通过。
3. 在 [Evaluator Rubric 的 Failure Mode Catalog](EVALUATOR_RUBRIC.md#failure-mode-catalog) 记录失效条件，链接稳定的测试路径或符号和复现入口。

## Harness Pruning

每完成 5–10 个迭代，下一轮 Planner 在契约中记录剪枝检查。对照近期失败与门禁覆盖，删除失效规则和已由脚本可靠执行的提示词，合并重复项并保留证据入口。逐项调整并重跑对应门禁和反例。影响长期架构约定的决定记录在 [`docs/adr/`](../adr/README.md)。

流程参考 [Anthropic《Harness design for long-running application development》](https://www.anthropic.com/research/harness-design-long-running-apps)。
