# ADR-022 — Version Fingerprint and Compatibility Evidence

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-008 / MA-009
- **关联任务**：R11-T08、R11-T09

## Context

仅声明版本范围不能证明兼容。客户验收需要知道实际测试的组件、服务端、宿主和运行环境版本。

## Decision

组件版本与 Contract Version 独立。Compatibility Matrix 至少使用 Declared、Tested、Unsupported、Not Checked 四种状态。报告尽可能记录 Engine/CLI、Contract、Provider Adapter、Provider Server、Host、MCP/Plugin、OS、Docker、部署拓扑、测试时间、Operation ID 和 Evidence ID。不可获取字段标记 Not Checked，不得推断。

## Negative Acceptance Tests

- 未实测的兼容组合不得标记 Tested。
- Contract Major 不兼容不得静默加载。
- 缺失必需版本指纹时不得声称完整兼容验证。
- 无法获取镜像 Digest 时不得伪造值。
- 报告不得包含密钥或敏感凭据。

## Consequences

需要版本指纹 Schema、兼容矩阵生成器和可重复的契约测试矩阵。
