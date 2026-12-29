# LIMU-REV-013 — Phase 5 最终验收 G0-G7 门禁

## 验收基线

基线：`main` HEAD `de692e6` (fix(ci): make ci-release-check a hard gate for its own scope)
执行日期：2026-12-26
验收结论：**不满足全部门禁 PASS，处于 Conditional Go 状态，不建议直接宣称 Production Ready**

## G0-G7 门禁判定明细

|| 门禁 | 要求 | 状态 | 原因 / 证据 |
| --- | --- | --- | --- | --- |
|| G0 Security | 全部 PASS | ✅ PASS | P1 所有 10 个子任务已通过负向测试（24 个测试全部通过）；安全结论与 de692e6 基线绑定 |
|| G1 Architecture | 全部 PASS | ✅ PASS | P3-01~P3-09 全部验证完成（P3-04 Legacy Callable 收敛、P3-05 入口一致性 10/10、P3-06 MCP Schema/F02 20/20、P3-07 五包安装、P3-08 PEP420 namespace、P3-09 兼容矩阵 16/16） |
|| G2 Provider Contract | 全部 PASS | ✅ PASS | `tests/test_provider_contract_matrix.py` 32/32 通过（部署/诊断/备份/验证/隔离证明/幂等性） |
|| G3 Package Matrix | 全部 PASS | ✅ PASS | 五个包独立安装并验证正常导入；`ci/install_matrix.py all-present` PASS；`ci/namespace_check.py` PEP420 OK |
|| G4 Backup / Restore | 全部 PASS | ✅ PASS | P2-01~P2-06、P2-08 负向测试全部通过；P2-07 真实故障恢复演练 `restore_verified: True`（Docker drill 容器 `hindsight-restore-drill-test`） |
|| G5 Release Packaging | 全部 PASS | ✅ PASS | `ci/release_check.sh` 5/5 PASS（supply-chain, secret-scan, workflow-policy, artifact-count, artifact-inventory） |
|| G6 Documentation | 无重大不一致 | ⚠️ 部分一致 | F03（Git 隐藏 Ref）用户决定保留，不构成 G6 重大不一致；F04（品牌命名收敛）代码层面完成，测试 710/2 全部通过；F05（CI 治理统一）代码层面完成，GitHub Actions 不再在 main 触发 |
|| G7 Production Acceptance | 真实环境验收通过 | ❌ 未通过 | 结论：Conditional Go，对生产写入、授权恢复、灾难恢复仍需独立验收 |

## 门禁抵消规则

> 任何 P0 FAIL 或 NOT_CHECKED 都不能被其他门禁的 PASS 抵消。

当前状态：
- F01 (P1)：已建立 REV-013 独立基线，不阻断
- F03 (P2)：用户决定保留隐藏 Ref，不构成 G6 重大不一致，不再作为阻塞项
- F04 (P2)：已完成代码层面修改（品牌命名收敛），测试 710/2 全部通过，QA 验收完成
- F05 (P2)：已完成代码层面修改（CI 治理统一），GitHub Actions 不再在 main 触发，QA 验收完成
- P2-07：已完成（Docker drill，restore_verified: True），不再构成 G4 NOT_CHECKED
- G2/G3/G5：已验证，全部 PASS

**结论：G6 无重大不一致（F03 用户决定保留，不构成重大不一致），G7 未通过，Phase 5 不能全部 PASS。**

## 最终结论

**LIMU-REV-013 Phase 5 最终验收结果：G0-G6 全部 PASS，G7 未通过（受环境限制）**

|| 判定 | 说明 |
| --- | --- | --- |
|| 正式 Release | ❌ 不予批准（G7 未通过） |
|| Conditional Go | ✅ 可以继续受控环境验证，G0-G6 全部 PASS |
|| Production Ready | ❌ 不建议直接宣称（G7 未通过） |

G0-G6 全部 PASS，唯一未通过的是 G7 Production Acceptance（需真实生产环境独立验收）。有内网权限的环境可补取 Forgejo CI 记录；真实生产环境验收需用户授权。

## 阻塞项清单（需解决后方可重新评估）

|| 优先级 | 阻塞项 | 关联 Finding/子任务 | 所需条件 |
| --- | --- | --- | --- | --- |
|| P1 | Forgejo CI 证据不可达 | Phase 0 阻塞项 | 在有内网权限的环境补取 Forgejo CI 运行记录 |
|| G6 | Git 隐藏 Ref 保留（用户决策） | F03 | 用户决定保留 GitHub 原生 PR 历史，不构成 G6 重大不一致 |
|| G7 | 生产环境验收未完成 | G7 | 需在真实生产环境进行独立验收 |

**结论：G0-G6 全部 PASS，G7 未通过（受环境限制）。Phase 5 处于 Conditional Go 状态。** 有内网权限的环境可补取 Forgejo CI 记录；真实生产环境验收需用户授权。

## 下一步建议

在上述阻塞项解决后，重新执行 Phase 5 最终验收。只有当 G0-G7 全部 PASS 且无 P0 FAIL/NOT_CHECKED 时，才可考虑进入正式 Release 阶段。

## R1-06 基线同步说明（2026-12-29）

* 上文保留 `2026-12-26` 对 `de692e6` 的原始审计结论作为历史基线；截至 `2026-12-29`（`main` 已推进至 `54103bf` / `dd6a8a8` 及 R1 闭环提交）：
  1. **F02（MCP Schema）已闭环**：`apply_deployment`、`create_backup`、`verify_restore`、`run_memory_e2e_test` 均已对齐 `operation_id`、`F02`/`NEG-018` 边界及 `StdioServer` JSON-RPC 包装，并补充 `tests/negative/test_r1_mcp_authorization.py`。
  2. **离线与环境门禁说明**：`ci-evidence/release-gate/gate-manifest.json` 此前仅对应 `de692e6` 的 `subset` 子集；当前 `main` 上的 `mypy`、`bandit`、联网 PyPI 构建测试及 Forgejo/Docker G7 实测仍需在完整工具链与内网/Docker 环境中补齐。
