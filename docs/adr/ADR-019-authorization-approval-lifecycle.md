# ADR-019 — Authorization Approval Lifecycle

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-002
- **关联任务**：R11-T02

## Context

仅凭 `--apply` 或可由 Agent 自行调用的 `auth grant` 无法建立可信审批边界。

## Decision

授权生命周期分为 Request、Approval、Grant、Validation、Execution、Consumption/Revocation。Grant 绑定 Operation ID、Target ID、Plan Digest、Allowed Scope、Expiry、Use Limit、Approver 和 Approval Source。审批主体必须来自可信身份边界。计划摘要、目标或范围变化使 Grant 失效；支持撤销、过期和防重放。

## Negative Acceptance Tests

- 普通 Agent 批准自身请求必须拒绝。
- Plan Digest 变化后 Apply 必须拒绝。
- Target 或 Scope 不匹配必须拒绝。
- 过期、撤销或已消费的一次性 Grant 必须拒绝。
- 授权拒绝不得被记录为执行成功。

## R1.1 修订（ADR-024, 2026-12-15）

「审批主体必须来自可信身份边界」由 ADR-024 落地：审批主体是**已验证的
`PrincipalIdentity`**，不是调用方传入的字符串；`approve()` 不再接受
`approved_by` 参数。Requester / Approver / Executor 以主体身份表达分离。

## R1.1 修订（ADR-025, 2026-12-15）

「支持撤销、过期和防重放」由 ADR-025 落地：防重放发生在**副作用之前**，
以跨进程文件锁保护的**原子 Claim** 实现。Grant 状态为显式状态机，
`ISSUED` 之外的状态一律不可执行；Operation ID 绑定默认严格。

## Consequences

需要定义本地管理员身份、审批凭据存储和外部审批 Provider 的扩展点。不得把密钥写入普通 Evidence。
