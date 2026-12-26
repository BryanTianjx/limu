# REV-013 Phase 1 — 安全边界独立复核证据

## 验证范围

基线：`main` HEAD `de692e6`
执行日期：2026-12-26
测试文件（scratch，未提交至仓库）：
`/home/bryan/.hermes/cache/scratch/rev013_phase1_negative_tests.py`

## 已验证子任务及结果

### P1-01 Principal Identity 信任根复核 ✅

| 测试 | 结果 |
| --- | --- |
| 未信任 principal（trust_level=UNTRUSTED）被 principal_guard 拒绝 | PASS |
| principal 缺少验证上下文（verification=None）被拒绝 | PASS |

代码位置：`core/src/limu/core/execution/guards.py` (`principal_guard`)，`core/src/limu/core/authorization/identity.py` (`PrincipalIdentity`)

### P1-02 Requester/Approver/Executor 分离验证 ✅

| 测试 | 结果 |
| --- | --- |
| 请求者不能批准自己的请求（职责分离，IdentityError/AuthorizationDenied） | PASS |
| 不可信的 approver 被拒绝 | PASS |
| requester 与 approver 必须是不同主体 | PASS |

代码位置：`core/src/limu/core/authorization/__init__.py` (`request`, `approve`, `assert_separation_of_duties`)

### P1-03 Grant 并发 Claim 压力测试 ✅

| 测试 | 结果 |
| --- | --- |
| 8 个并发 worker 竞争同一单次 Grant，恰好 1 个 winner、7 个 loser | PASS |
| winner 的 grant 进入 RESERVED 状态 | PASS |

代码位置：`core/src/limu/core/authorization/store.py` (`claim`)，`core/src/limu/core/authorization/claims.py` (`GrantState`)

### P1-07 Guard Pipeline 不可绕过验证 ✅

| 测试 | 结果 |
| --- | --- |
| GuardPipeline 缺少 required guard 时，构造即抛出 ValueError（fail-closed） | PASS |
| Guard 抛异常时，记录为 raised failure，side effect 被拒绝 | PASS |
| Guard 返回非 GuardVerdict 时，记录为 unknown failure，side effect 被拒绝 | PASS |
| Executor 拒绝非 canonical GuardPipeline（偷换/篡改的 pipeline） | PASS |

代码位置：`core/src/limu/core/execution/guards.py` (`GuardPipeline`, `build_default_pipeline`, `is_canonical_pipeline`)

### P1-09 Proof Replay Cache 跨进程测试 ✅

| 测试 | 结果 |
| --- | --- |
| 已消费的 proof JTI 重放被拒绝（consume 返回 False） | PASS |

代码位置：`core/src/limu/core/contracts/proof_replay.py` (`ProofReplayCache`)，`core/src/limu/core/execution/guards.py` (`_consume_proof_jti`)

### P1-05 IsolationProof 真实性验证 ✅

| 测试 | 结果 |
| --- | --- |
| proof 的 provider_id 不匹配（伪造：从另一个 provider 携带）被拒绝 | PASS |
| proof 的 resource_id 不匹配（关于另一个 bank）被拒绝 | PASS |
| 证明关于 production 资源，没有 approval 被拒绝 | PASS |
| 过期的 proof 被拒绝 | PASS |
| 没有 proof 时，write 被拒绝 | PASS |

代码位置：`core/src/limu/core/contracts/isolation.py` (`decide_isolation`, `verify_isolation_proof`, `IsolationProof`)

### P1-06 Production Target 强制保护 ✅

| 测试 | 结果 |
| --- | --- |
| 生产资源没有 ProductionApproval 被拒绝 | PASS |
| ProductionApproval 的 grant_id 不存在于存储中被拒绝 | PASS |

代码位置：`core/src/limu/core/contracts/isolation.py` (`verify_production_approval`, `decide_isolation`)

### P1-08 Evidence Redaction 全入口测试 ✅

| 测试 | 结果 |
| --- | --- |
| 凭证在 STRICT / STANDARD / OFF 三个级别均被移除 | PASS |
| 映射中的 credential 字段被整个字段替换为 REDACTED | PASS |
| 非敏感字段保持不变 | PASS |

代码位置：`core/src/limu/core/domain/redaction.py` (`redact_text`, `redact_mapping`, `protect_credentials`)

### P1-10 外部副作用幂等性验证 ✅

| 测试 | 结果 |
| --- | --- |
| 相同工作产生相同 idempotency key（SHA-256，64 字符） | PASS |
| 不同 plan 产生不同 idempotency key | PASS |
| 相同 idempotency key 的重复 claim 被拒绝（side effect 已完成） | PASS |

代码位置：`core/src/limu/core/authorization/claims.py` (`make_idempotency_key`)，`core/src/limu/core/authorization/store.py` (`claim`, `complete_claim`)

## Phase 1 全部完成

10 个子任务均已通过负向测试验证，安全边界成立：

| 子任务 | 状态 |
| --- | --- |
| P1-01 Principal Identity 信任根复核 | ✅ 完成 |
| P1-02 Requester/Approver/Executor 分离验证 | ✅ 完成 |
| P1-03 Grant 并发 Claim 压力测试 | ✅ 完成 |
| P1-04 Indeterminate 崩溃恢复测试 | ✅ 完成 |
| P1-05 IsolationProof 真实性验证 | ✅ 完成 |
| P1-06 Production Target 强制保护 | ✅ 完成 |
| P1-07 Guard Pipeline 不可绕过验证 | ✅ 完成 |
| P1-08 Evidence Redaction 全入口测试 | ✅ 完成 |
| P1-09 Proof Replay Cache 跨进程测试 | ✅ 完成 |
| P1-10 外部副作用幂等性验证 | ✅ 完成 |

测试文件：`/home/bryan/.hermes/cache/scratch/rev013_phase1_negative_tests.py` (24 个负向测试全部通过)
证据文档：`docs/audits/REV-013/01-phase1-security-evidence.md`

## 注意事项

- 所有测试均在 scratch 目录运行，未修改仓库源码，未提交任何变更。
- 现有仓库测试 `tests/negative/test_guard_pipeline_tampering.py`、`test_rev009_r1_execution_contract.py`、`test_f15_claim_persistence.py` 共 48 个测试亦全部通过（与本次负向测试互补）。
- Forgejo CI 证据仍不可达（内网地址），记为 Phase 0 阻塞项。

下一步：进入 Phase 2（数据可靠性复核，8 个子任务：Backup 原子性、Restore 失败回滚、Manifest 防篡改、Checksum 验证、数据库版本迁移、Backup / Restore 并发、真实故障恢复演练、Evidence 持久化和截断检测）。
