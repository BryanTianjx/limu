# ADR-001 — 产品定位

| 属性 | 内容 |
|---|---|
| 状态 | Proposed |
| 决策日期 | 2026-12-14 |
| 相关文档 | PRD-001、SAD-001 |

## 背景

MemAssure 需要建立可长期演进的 Agent Memory 工程平台。该决策用于明确一个具体架构方向，并约束后续实现，避免不同模块采用互相冲突的方案。

## 决策

将产品定位为 Agent Memory 专业工程平台，而不是 Hindsight 部署脚本集合或通用 Agent 平台。

## 设计约束

聚焦 Agent Memory 的部署、集成、诊断、验证、运维和交付。

## 决策理由

范围清晰，能继承现有 Hindsight 工程资产；限制了向通用 Agent Infrastructure 扩张。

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

产品类别调整为 **Agent Memory Engineering & Production Assurance Platform**；市场主张为 **Production Assurance for Agent Memory**。前者界定产品能力边界，后者表达商业价值，不构成将产品缩窄为监控工具。不得暗示 Hindsight 官方关系或官方认证。品牌 MemAssure/忆验仍待冲突核验。
