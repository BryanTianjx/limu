# LIMU-REV-013 — Release Checklist

## 用途

基于 G0-G7 发布判定门禁制定的发布检查清单。任何 P0 FAIL 或 NOT_CHECKED 都不能被其他门禁的 PASS 抵消。只有全部门禁 PASS 后，才可考虑进入正式 Release 阶段。

基线：`main` HEAD `de692e6`
执行日期：2026-12-26

## G0 Security（安全门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G0-01 Principal Identity 信任根复核 | 未信任/未验证 principal 被拒绝 | 待验证 | REV-013-P1-01 |
| G0-02 Requester/Approver/Executor 职责分离 | 请求者不可自行批准 | 待验证 | REV-013-P1-02 |
| G0-03 Grant 并发 Claim | 单次 Grant 仅 1 个 claim 胜出 | 待验证 | REV-013-P1-03 |
| G0-04 Indeterminate 崩溃恢复 | 崩溃后进入 INDETERMINATE，不自动回 ISSUED | 待验证 | REV-013-P1-04 |
| G0-05 IsolationProof 真实性 | 伪造/过期/重放 Proof 被拒绝 | 待验证 | REV-013-P1-05 |
| G0-06 Production Target 强制保护 | 无 ProductionApproval 的生产写入被拒绝 | 待验证 | REV-013-P1-06 |
| G0-07 Guard Pipeline 不可绕过 | 缺失/抛出/未知 verdict Guard 被拒绝 | 待验证 | REV-013-P1-07 |
| G0-08 Evidence Redaction 全入口 | 凭证在所有脱敏级别被移除 | 待验证 | REV-013-P1-08 |
| G0-09 Proof Replay Cache 跨进程 | 已消费 JTI 重放被拒绝 | 待验证 | REV-013-P1-09 |
| G0-10 外部副作用幂等性 | 相同 idempotency key 重复 claim 被拒绝 | 待验证 | REV-013-P1-10 |

**G0 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G1 Architecture（架构门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G1-01 Domain 依赖边界 | domain 导入 limu.* 之外的内容 | 待验证 | REV-013-P3-01 |
| G1-02 Application Use Case 一致性 | CLI/SDK/MCP 不同入口产生相同契约 | 待验证 | REV-013-P3-02 |
| G1-03 Operation Registry 完整性 | 缺失 implementation_id fail closed | 已验证 | REV-013-P3-03 |
| G1-04 Legacy Callable 入口收敛 | 无未标记的旧 Callable 入口 | 待验证 | REV-013-P3-04 |
| G1-05 CLI/SDK/MCP 行为一致性 | 三个入口对相同授权/操作行为一致 | 待验证 | REV-013-P3-05 |
| G1-06 MCP Schema 完整性 (F02) | grant_id/operation_id 纳入必填 Schema | 待验证 | REV-013-P3-06 |
| G1-07 五个发行包独立安装 | 各包可独立安装，无符号碰撞 | 待验证 | REV-013-P3-07 |
| G1-08 PEP420 Namespace 冲突 | 混合安装后 limu.* 导入正常 | 待验证 | REV-013-P3-08 |
| G1-09 版本兼容矩阵真实性 | 声明支持的组合真实通过测试 | 待验证 | REV-013-P3-09 |

**G1 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G2 Provider Contract（Provider 契约门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G2-01 Hindsight Provider 适配完整 | 部署/诊断/备份/验证/隔离证明/幂等性 | 待验证 | — |
| G2-02 Provider 契约测试覆盖 | 负向测试能发现缺陷 | 待验证 | — |

**G2 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G3 Package Matrix（包矩阵门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G3-01 五个发行包独立安装 | limu-core/cli/provider-hindsight/sdk/mcp | 待验证 | REV-013-P3-07 |
| G3-02 PEP420 Namespace 无冲突 | 混合安装 limu.* 导入正常 | 待验证 | REV-013-P3-08 |
| G3-03 安装顺序矩阵 | PEP420 两种安装顺序均通过 | 待验证 | — |

**G3 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G4 Backup / Restore（备份/恢复门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G4-01 Backup 原子性 | 中途断电不生成虚假有效备份 | 已验证 | REV-013-P2-01 |
| G4-02 Restore 失败回滚 | 失败不污染生产数据库 | 已验证 | REV-013-P2-02 |
| G4-03 Manifest 防篡改 | Manifest 被修改必须拒绝 | 已验证 | REV-013-P2-03 |
| G4-04 Checksum 验证 | Checksum 被替换必须拒绝 | 已验证 | REV-013-P2-04 |
| G4-05 数据库版本迁移 | 不兼容版本在 Restore 前被拒绝 | 已验证 | REV-013-P2-05 |
| G4-06 Backup / Restore 并发 | 无目标竞争 | 已验证 | REV-013-P2-06 |
| G4-07 真实故障恢复演练 | 整个服务可恢复 | 受环境限制 | REV-013-P2-07 |
| G4-08 Evidence 持久化和截断检测 | 截断的证据文件被检测 | 已验证 | REV-013-P2-08 |

**G4 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G5 Release Packaging（发布打包门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G5-01 Release Gate Manifest 完整 | 缺失/未分类命令不被当成 PASS | 待验证 | — |
| G5-02 Package Builds | 五个包构建成功 | 待验证 | — |
| G5-03 CI 门禁 | 10/10 Check Runs 均 PASS | 待验证 | GitHub Run #51823461144 |

**G5 门禁判定**：☐ 全部 PASS / ☐ 有 FAIL / ☐ 有 NOT_CHECKED

## G6 Documentation（文档门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G6-01 历史审计报告更新 | AUD-002/SEC-001 与 de692e6 对应 | 待验证 | REV-013-P4-04 |
| G6-02 品牌命名收敛 | README/MCP/claims.py 无 MemAssure 残留 | 待验证 | REV-013-P4-03 (F04) |
| G6-03 CI 平台治理 | Forgejo 唯一正式 CI，GitHub 仅代码托管 | 待验证 | REV-013-P4-05 (F05) |
|| G6-04 Git 历史清理 | Issue #25 隐藏 Ref 保留，不构成阻塞项 | 已决策 | REV-013-P4-06 (F03) |

**G6 门禁判定**：☐ 无重大不一致 / ☐ 有重大不一致

## G7 Production Acceptance（生产验收门禁）

| 检查项 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| G7-01 真实环境验收 | 生产写入、授权恢复、灾难恢复独立验收 | 待验证 | REV-013-P4-08 |
| G7-02 Production Ready 声明 | 不直接宣称 Production Ready | 待验证 | REV-013-P4-08 |

**G7 门禁判定**：☐ 真实环境验收通过 / ☐ 未通过

## 最终发布判定

| 条件 | 要求 |
| --- | --- |
| G0-G7 全部 PASS | 必须全部满足 |
| 无 P0 FAIL | 任何 P0 FAIL 不可被其他门禁 PASS 抵消 |
| 无 NOT_CHECKED | 任何 NOT_CHECKED 不可被其他门禁 PASS 抵消 |

**发布决策**：☐ Conditional Go（受控环境验证）/ ☐ 不建议 Production Ready / ☐ 进入正式 Release

填写人：___________  日期：___________  审核人：___________  日期：___________
