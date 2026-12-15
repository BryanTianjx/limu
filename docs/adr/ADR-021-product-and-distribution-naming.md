# ADR-021 — Product and Distribution Naming

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-007 / MA-012
- **关联任务**：R11-T07、R11-T12

## Context

产品品牌、工程仓库、CLI 和不同生态包名属于不同命名空间。混用会造成身份不一致和分发冲突。

## Decision

候选命名层次：
- 产品品牌：MemAssure；中文名：忆验（均待核验）。
- 工程仓库：`memassure`（仓库根固定为该名称）。
- CLI：`memassure`。
- Core 分发物：`memassure-core`（首期为 Python 实现；Rust crate 名在 ADR-007 修订后另行确定）。
- Python distribution/import：`memassure`。
- MCP distribution：优先候选 `memassure-mcp`；如选择 npm scope，应另行确定唯一 canonical 名称。
- Skills 集合：`memassure-skills`。
- Host Plugin：`memassure-plugin-<host>`。

所有名称在发布前核验商标、域名、包管理器占用和宿主分发规范。Skill 必须遵循宿主原生格式。

## Negative Acceptance Tests

- 未完成冲突核验不得标记品牌或包名 Final。
- 同一发布物出现冲突 canonical 名称时发布检查失败。
- 不支持自定义 metadata 的宿主不得因额外字段导致 Skill 无法加载。

## Consequences

需要维护命名注册表和发布前核验记录；本 ADR 不构成法律意见或商标可用性保证。
