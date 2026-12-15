# MemAssure / MemAssure — Design Baseline R1.1

- **产品品牌（候选）**：MemAssure（中文名：忆验，待商标/域名/包名核验）
- **工程仓库名**：`memassure`
- **文档版本**：R1.1
- **文档状态**：Proposed / Awaiting Architecture Review
- **前序基线**：R1.0（保留在本次修订的历史上下文中）

## 本版本内容

| 文档 | 说明 |
|---|---|
| `docs/audits/MEMASSURE-AUD-001-product-and-interface-architecture-audit.md` | 正式产品定义与接口架构审计报告 |
| `docs/product/PRD-001-product-requirements.md` | PRD-001 原文及 R1.1 修订附录 |
| `docs/architecture/SAD-001-system-architecture.md` | SAD-001 原文及 R1.1 修订附录 |
| `docs/adr/ADR-001` 至 `ADR-017` | 原 ADR 保留，并追加本次审计相关修订提案 |
| `docs/adr/ADR-018` 至 `ADR-022` | 新增 CLI、授权生命周期、沙箱、命名和版本指纹 ADR |

## R1.1 核心修订

1. 产品类别定义为 **Agent Memory Engineering & Production Assurance Platform**；市场主张为 **Production Assurance for Agent Memory**。
2. 明确 Operation Status、Check Result、CLI Exit Code 三层语义。
3. 将授权申请、审批、签发和执行分离；授权绑定 Operation、Target、Plan Digest、Scope 与有效期。
4. 将 Agent E2E 验证和隔离恢复定义为受控副作用操作，要求隔离目标、合成数据和清理证据。
5. 所有入口共享 Application Use Cases 和统一安全策略；MCP/CLI 是适配器，不是业务内核。
6. 明确组件版本、契约版本、Provider 版本和 Host 版本相互独立，并在报告中记录实际测试指纹。

## 状态与边界

- 所有 ADR 均为 `Proposed`；本包不代表已完成架构批准。
- 审计发现是设计审查结论，不代表代码中已存在或已修复对应实现。
- 兼容版本范围示例是声明格式示例，不是已验证兼容性承诺。
- MemAssure 品牌、中文名、CLI 命令、包名和仓库名均需在正式发布前完成冲突核验。
- 本包不执行仓库创建、代码迁移、Issue 创建、提交、推送、合并、发布或旧仓库归档。

## 建议评审顺序

1. 审查 `MEMASSURE-AUD-001` 的 P0/P1 发现与整改任务。
2. 评审 PRD-001、SAD-001 的 R1.1 修订附录。
3. 逐项裁决 ADR-001、004、005、006、011、012、014、015、016、017。
4. 新增 ADR-018 至 ADR-022，逐项评审并通过负向测试。
5. 再建立实现 Roadmap 和 GitHub Issues；未经批准不得将 Proposed ADR 标记为 Accepted。
