# ADR-004 — 统一操作模型

| 属性 | 内容 |
|---|---|
| 状态 | Proposed |
| 决策日期 | 2026-12-14 |
| 相关文档 | PRD-001、SAD-001 |

## 背景

MemAssure 需要建立可长期演进的 Agent Memory 工程平台。该决策用于明确一个具体架构方向，并约束后续实现，避免不同模块采用互相冲突的方案。

## 决策

所有重要工程操作采用统一 Operation 上下文和生命周期。

## 设计约束

Operation 关联目标、模式、前置条件、授权、执行状态、验证结果和证据。

## 决策理由

便于跨 CLI/MCP/SDK/Plugin 统一执行、审计和排障。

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

必须分离 Operation Status、Check Result、CLI Exit Code。Operation 描述执行生命周期；Check Result 使用 PASS/WARN/FAIL/NOT_CHECKED；CLI Exit Code 是进程级聚合摘要。未知 Check Result 不得默认 PASS。退出码映射由 ADR-018 定义。
