# ADR-020 — E2E Sandbox and Restore Isolation

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-004
- **关联任务**：R11-T04

## Context

真实记忆写入和恢复演练具有副作用。Sandbox 标签本身不能证明数据隔离。

## Decision

E2E 默认使用专用测试 Bank 或经验证的隔离命名空间；只使用合成数据和唯一标记；定义 TTL、清理和清理确认。Restore Test 使用独立目标，不覆盖生产资源。若无法证明隔离，则拒绝写入或降级只读预检。清理结果作为独立 Evidence。

## Negative Acceptance Tests

- 未指定隔离目标时不得执行写入。
- 生产 Bank 未经专门审批不得作为 E2E 写入目标。
- 清理失败不得报告完整 PASS。
- Provider 不支持隔离时不得宣称 Sandbox。
- Restore Test 不得覆盖源备份或生产目标。

## Consequences

Provider Adapter 必须声明隔离能力；能力声明需要可执行契约测试，不得只靠文档配置。
