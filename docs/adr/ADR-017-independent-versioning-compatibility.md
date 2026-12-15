# ADR-017 — 独立版本与兼容性

| 属性 | 内容 |
|---|---|
| 状态 | Proposed |
| 决策日期 | 2026-12-14 |
| 相关文档 | PRD-001、SAD-001 |

## 背景

MemAssure 需要建立可长期演进的 Agent Memory 工程平台。该决策用于明确一个具体架构方向，并约束后续实现，避免不同模块采用互相冲突的方案。

## 决策

Core、Provider Adapter、Skill、MCP Interface、Plugin 和 SDK 分别声明版本及兼容范围。

## 设计约束

通过契约测试和兼容矩阵验证组合；不以单一版本号替代兼容性证据。

## 决策理由

允许独立分发与升级，同时降低宿主和 Provider 版本漂移风险。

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

Component SemVer 与 Contract Version 独立。Provider Adapter、Provider Server、Host Adapter、Host Runtime 和 MCP 可独立版本化。Compatibility Matrix 区分 Declared、Tested、Unsupported、Not Checked；报告记录实际测试版本指纹。不得以声明范围替代实测证据。
