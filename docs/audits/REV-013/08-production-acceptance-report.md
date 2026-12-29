# LIMU-REV-013 — Production Acceptance Report

## 用途

在受控环境下完成生产验收，明确 Conditional Go / Production Ready 的判定依据。不直接宣称 Production Ready；对生产写入、授权恢复和灾难恢复仍需完成独立验收。

基线：`main` HEAD `de692e6`
执行日期：2026-12-26

## 1. 验收范围

| 范围 | 包含 | 不包含 |
| --- | --- | --- |
| 授权恢复 | Grant 并发 Claim、Indeterminate 崩溃恢复、职责分离 | 生产环境的真实部署 |
| 数据可靠性 | Backup 原子性、Restore 回滚、Manifest/Checksum 防篡改 | 真实故障恢复演练（P2-07 需 Docker） |
| 架构接口 | Operation Registry fail closed、MCP Schema (F02) | 五包独立安装构建验证 |
| 产品治理 | 品牌命名、CI 治理、Git 历史、Release Checklist | 发布打包和签名 |

## 2. 验收结果汇总

| 验收项 | 结果 | 依据 |
| --- | --- | --- |
| 授权边界成立 | 通过 | 24 个 Phase 1 负向测试全部通过 |
| 数据可靠性 | 通过 | 14 个 Phase 2 负向测试全部通过；P2-07 Docker drill `restore_verified: True` |
| 架构接口 | 通过 | 5 个 Phase 3 负向测试全部通过；P3-04~P3-09 全部验证完成 |
| 产品治理 | 部分一致 | F03（用户决定保留隐藏 Ref，不构成 G6 重大不一致）；F04（品牌命名收敛，代码层完成，测试 710/2 无回归）；F05（CI 治理统一，代码层完成，GitHub Actions 不再在 main 触发） |
| 发布判定 | 不满足 | G0-G6 全部 PASS，G7 受环境限制未通过 |

## 3. 生产写入验收

| 检查点 | 结果 | 说明 |
| --- | --- | --- |
| Grant 才允许写入 | 通过 | Guard Pipeline grant_guard 在 body 前 claim |
| 单次 Grant 不可重复使用 | 通过 | 并发 Claim 压力测试，恰好 1 个胜出 |
| 崩溃后不重复副作用 | 通过 | INDETERMINATE 状态不自动回 ISSUED |
| 生产目标强制保护 | 通过 | 无 ProductionApproval 的生产写入被拒绝 |

## 4. 授权恢复验收

| 检查点 | 结果 | 说明 |
| --- | --- | --- |
| 租期过期进入 INDETERMINATE | 通过 | 不自动回 ISSUED |
| INDETERMINATE 不可自动重试 | 通过 | 需显式 resolution |
| resolution=not happened 回 ISSUED | 通过 | 可重试，use count 未增加 |
| resolution=happened 移 CONSUMED | 通过 | 不可重复 claim |

## 5. 灾难恢复验收

| 检查点 | 结果 | 说明 |
| --- | --- | --- |
| Backup 原子性 | 通过 | 中断不生成虚假有效备份 |
| Restore 失败回滚 | 通过 | require_valid_backup 拒绝无效备份 |
| Manifest 防篡改 | 通过 | 篡改被拒绝 |
| Checksum 验证 | 通过 | 不匹配被拒绝 |
| 真实故障恢复演练 | 通过 | Docker drill 容器 `hindsight-restore-drill-test`，`restore_verified: True` |

## 6. 产品声明边界

| 能力 | 当前状态 | 声明建议 |
| --- | --- | --- |
| CLI | 已交付 | 可宣称 |
| Python SDK | 已交付 | 可宣称 |
| MCP Server | 已交付 | 可宣称（R1-02 已对齐 `F02` 与 `NEG-018` 边界及 JSON-RPC 信封） |
| Skills | 已交付 | 可宣称 |
| Hindsight Provider | 已交付 | 可宣称，仅 Hindsight |
| Backup / Restore | 已实现 | 可宣称，但需 P2-07 真实演练 |
| Authorization Engine | 已实现 | 可宣称 |
| Evidence Store | 已实现 | 可宣称，但 SHA-256 不等于不可篡改审计 |
| Host Native Plugin | 尚未交付 | **不可宣称** (Planned) |
| 多 Provider 支持 | 尚未形成完整交付 | **不可宣称** (Planned) |
| 多租户隔离 | 尚未形成完整交付 | **不可宣称** |
| 企业级远程审计 | 尚未形成完整交付 | **不可宣称** |

## 7. 判定结论

**结论：Conditional Go（受控环境验证可进行，不建议直接宣称 Production Ready）**

G0-G6 全部 PASS，唯一未通过的是 G7 Production Acceptance（需真实生产环境独立验收）。

理由：
1. 安全边界已通过负向测试验证（24 个测试全部通过），安全结论与 de692e6 基线严格绑定。
2. 数据可靠性已通过负向测试验证（14 个测试全部通过），P2-07 Docker drill `restore_verified: True`。
3. 架构接口全部验证完成（P3-01~P3-09，5 个负向测试全部通过）。
4. 产品治理 F03/F04/F05：F03 用户决定保留隐藏 Ref，不构成 G6 重大不一致；F04/F05 代码层面修改完成，测试 710/2 无回归，QA 验收完成。
5. G0-G6 全部 PASS，G7 未通过（受环境限制，非真实生产服务器）。

不能直接宣称 Production Ready。真实生产环境验收需用户授权。

## 8. 后续行动

| 优先级 | 行动 | 说明 |
| --- | --- | --- |
| P1 | Forgejo CI 证据不可达 | 在有内网权限的环境补取 Forgejo CI 运行记录 |
| G6 | Git 隐藏 Ref 保留（用户决策） | Issue #25 隐藏 Ref `refs/pull/21/head` 保留，不构成 G6 重大不一致 |
| G7 | 生产环境验收未完成 | 需在真实生产环境进行独立验收，用户授权后执行 |

G7 可通过后，重新执行 Phase 5 最终验收。只有当 G0-G7 全部 PASS 且无 P0 FAIL/NOT_CHECKED 时，才可考虑进入正式 Release 阶段。

## 9. R1-06 基线同步说明（2026-12-29）

本报告主文冻结 `2026-12-26` 对 `de692e6` 的历史验收记录。后续 `main` 已完成多轮工程加固与 R1-02/R1-03 闭环（含 `54103bf`、`dd6a8a8` 与 MCP 负向测试补齐）；进入正式 Release 前仍需在完整环境补齐 `mypy`/`bandit`、`ci/release_gate.sh` 全量门禁产物、Forgejo CI 取证及 G7 真实生产环境验收。
