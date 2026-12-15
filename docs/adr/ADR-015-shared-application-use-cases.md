# ADR-015 — 共享 Application Use Cases

| 属性 | 内容 |
|---|---|
| 状态 | Proposed |
| 决策日期 | 2026-12-14 |
| 相关文档 | PRD-001、SAD-001 |

## 背景

MemAssure 需要建立可长期演进的 Agent Memory 工程平台。该决策用于明确一个具体架构方向，并约束后续实现，避免不同模块采用互相冲突的方案。

## 决策

CLI、MCP、Plugin 和 SDK 调用相同 Application Use Cases。

## 设计约束

入口层负责协议和交互适配；业务规则、授权和执行集中在 Application/Core。

## 决策理由

保证不同入口行为一致，便于测试和审计。

## 影响

### 正向影响
- 为后续模块实现提供明确约束。
- 降低跨入口、跨 Provider 或跨宿主的耦合风险。

### 成本与风险
- 需要通过自动化测试验证边界是否真正落实。
- 若实际代码资产或宿主能力与假设不符，应通过 ADR 修订，而不是强行实现。

## 验证要求

- 将决策转化为可执行的测试、静态检查或兼容性验证。
- 在实现评审中检查是否存在绕过路径。
- 记录实际验证环境、版本和结果。

## 后续状态

当前为 Proposed。完成架构评审并确认实现成本、约束和验证方式后，方可改为 Accepted。

## R1.1 审计修订提案（Proposed）

所有入口调用共享 Use Cases。Workflow 只组合 Use Case，不重复业务逻辑；Report 只消费已生成 Evidence，不隐式触发诊断。相同 Use Case 经不同入口执行时，Operation 和 Evidence 语义必须一致。
