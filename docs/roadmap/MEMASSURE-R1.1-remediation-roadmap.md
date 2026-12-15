# MemAssure R1.1 审计整改路线图

- 状态：Proposed
- 输入：MEMASSURE-AUD-001
- 目标：完成产品定义、接口、安全和兼容性设计整改；不代表实施已完成。

| Task | Priority | Scope | Dependencies | Acceptance |
|---|---|---|---|---|
| R11-T01 | P0 | 统一 Read-only/Plan/Apply 语义和跨入口策略 | 无 | NEG-001..004 |
| R11-T02 | P0 | 授权申请、审批、Grant 生命周期 | T01 | NEG-005..009 |
| R11-T03 | P0 | Operation/Check/Exit Code 三层模型 | T01 | NEG-010..013 |
| R11-T04 | P0 | E2E 隔离、合成数据、清理 | T01/T02 | NEG-014..017 |
| R11-T05 | P0 | 多入口共享 Use Case 和安全策略 | T01/T02/T03 | NEG-018..021 |
| R11-T06 | P1 | Workflow/Use Case/Report 职责边界 | T05 | NEG-022..024 |
| R11-T07 | P1 | 包名和 Skill 原生格式核验 | T05 | NEG-025..027 |
| R11-T08 | P1 | 兼容矩阵和独立版本关系 | T03 | NEG-028..030 |
| R11-T09 | P1 | 报告版本指纹 Schema | T03/T08 | NEG-031..033 |
| R11-T10 | P1 | 文件存储、权限和并发 | T03 | NEG-034..037 |
| R11-T11 | P2 | 产品类别与市场定位统一 | 无 | NEG-038..039 |
| R11-T12 | P2 | 品牌、仓库、CLI、包命名治理 | T11 | NEG-040..041 |
| R11-T13 | P2 | Slogan 恢复表述修订 | T11 | NEG-042..043 |
| R11-T14 | P1 | CLI JSON、错误、脱敏契约 | T03 | NEG-044..047 |

## Gate

- **Design Gate**：PRD/SAD/ADR 评审通过，P0 设计缺口关闭。
- **Security Gate**：T01-T05 的负向测试设计和实现均通过。
- **Interface Gate**：T06/T07/T14 通过契约和宿主原生校验。
- **Compatibility Gate**：T08/T09 有可复现矩阵和版本指纹。
- **Storage Gate**：T10 通过权限、并发和生命周期测试。

不得将文档任务完成等同于代码 Gate 通过。GitHub Issue、负责人和目标日期应在正式启动实施时另行确定；本路线图不虚构负责人或 Issue 编号。
