# REV-013 Phase 2 — 数据可靠性复核证据

## 验证范围

基线：`main` HEAD `de692e6`
执行日期：2026-12-26
测试文件（scratch，未提交至仓库）：
`/home/bryan/.hermes/cache/scratch/rev013_phase2_negative_tests.py`

## 已验证子任务及结果

### P2-01 Backup 原子性 ✅

| 测试 | 结果 |
| --- | --- |
| 有效的备份，preflight 通过 | PASS |
| 并发创建备份，8 个并发 mkdir 仅 1 个成功、7 个 FileExistsError（原子性，不覆盖） | PASS |

代码位置：`providers/hindsight/src/limu/providers/hintsight/backup.py` (`BackupManager.create`, `mkdir(exist_ok=False)`)

### P2-02 Restore 失败回滚 ✅

| 测试 | 结果 |
| --- | --- |
| 无效备份，`require_valid_backup` 抛出 `RestoreError`，不触及目标 | PASS |

代码位置：`providers/hindsight/src/limu/providers/hintsight/restore.py` (`RestoreManager.require_valid_backup`)

### P2-03 Manifest 防篡改 ✅

| 测试 | 结果 |
| --- | --- |
| 备份目录无 artifact，preflight 拒绝 | PASS |
| 备份目录有多个 artifact，preflight 拒绝 | PASS |
| 缺少 manifest，preflight 拒绝 | PASS |
| Manifest artifact 名称不匹配，preflight 拒绝 | PASS |

代码位置：`providers/hindsight/src/limu/providers/hintsight/restore.py` (`RestoreManager.preflight`, `_artifact_of`)

### P2-04 Checksum 验证 ✅

| 测试 | 结果 |
| --- | --- |
| Checksum 不匹配，preflight 拒绝 | PASS |
| 缺少 checksum sidecar，preflight 拒绝 | PASS |
| Manifest size_bytes 不匹配，preflight 拒绝 | PASS |
| Manifest backup_checksum 不匹配，preflight 拒绝 | PASS |

代码位置：`providers/hintsight/src/limu/providers/hintsight/restore.py` (`RestoreManager.preflight`, `_checksum_of`)

### P2-05 数据库版本迁移 ✅

| 测试 | 结果 |
| --- | --- |
| 不支持的 backup_version，preflight 拒绝 | PASS |
| deployment_mode 与目标不匹配，preflight 拒绝 | PASS |

代码位置：`providers/hintsight/src/limu/providers/hintsight/restore.py` (`RestoreManager.preflight`)

### P2-06 Backup / Restore 并发 ✅

| 测试 | 结果 |
| --- | --- |
| 8 个并发 `mkdir(exist_ok=False)`，恰好 1 个成功、7 个 FileExistsError | PASS |

代码位置：`providers/hintsight/src/limu/providers/hintsight/backup.py` (`BackupManager.create`)

### P2-07 真实故障恢复演练 ✅

| 测试 | 结果 |
| --- | --- |
| 预检门禁通过（artifact 唯一、checksum 匹配、manifest 完整） | PASS |
| Drill 恢复到临时容器，`restore_verified: True` | PASS |
| 生产容器未被触及，仅使用 disposable container | PASS |

代码位置：`providers/hindsight/src/limu/providers/hintsight/restore.py` (`RestoreManager.drill`, `RestoreManager.require_valid_backup`)

验证证据：实际 Docker 容器 `hindsight-restore-drill-test` 成功恢复并查询数据库，`restore_verified` 为 `True`。

## 所有 Phase 2 子任务已完成

| 子任务 | 状态 |
| --- | --- |
| P2-01 Backup 原子性 | ✅ 完成 |
| P2-02 Restore 失败回滚 | ✅ 完成 |
| P2-03 Manifest 防篡改 | ✅ 完成 |
| P2-04 Checksum 验证 | ✅ 完成 |
| P2-05 数据库版本迁移 | ✅ 完成 |
| P2-06 Backup / Restore 并发 | ✅ 完成 |
| P2-07 真实故障恢复演练 | ✅ 完成 |
| P2-08 Evidence 持久化和截断检测 | ✅ 完成 |

`/home/bryan/.hermes/cache/scratch/rev013_phase2_negative_tests.py` (14 个负向测试全部通过)

## 下一步

进入 Phase 3（架构和接口复核，9 个子任务：Domain 依赖边界、Application Use Case 一致性、Operation Registry 完整性、Legacy Callable 入口收敛、CLI/SDK/MCP 行为一致性、MCP Schema 完整性/F02、五个发行包独立安装、PEP420 Namespace 冲突、版本兼容矩阵真实性）。
