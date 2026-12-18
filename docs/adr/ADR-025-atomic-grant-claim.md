# ADR-025 — Grant Claim: Atomic Reservation Before the Side Effect

- **状态**：Proposed
- **日期**：2026-12-15
- **关联审计**：MEMASSURE-AUD-002 / AUD-002-F02 / F06 / F07 / AUD-002-002
- **修订**：ADR-019
- **实现**：`core/src/memassure/core/authorization/claims.py`

## Context

ADR-019 规定「支持撤销、过期和防重放」，但没有规定**防重放在什么时刻**发生。
实现最初采用「先 validate，副作用后再 consume」：

```python
decision = service.validate(...)   # 两个进程都能通过
result = body()                    # 两个进程都执行了副作用
service.consume(grant_id)          # 事后才记账
```

这是一个典型的 validate-then-act 竞争：两个进程可以同时通过一次性 Grant 的校验，
各自执行一次副作用。MEMASSURE-AUD-002 将其记为 F02。

同时（F06）Grant 状态没有白名单：`REQUESTED` / `REJECTED` 等状态只检查了
「是否过期」，因此一个被拒绝的 Grant 也能通过校验。（F07）Operation ID 的绑定
默认是松的：为一个操作批准的 Grant 可以用于另一个操作。

## Decision

### 1. Claim before act

副作用之前必须**原子占用** Grant。新增 `AuthorizationService.claim()` 取代
`validate()` + `consume()` 的组合。

Claim 的原子性由**跨进程文件锁**（`flock`，`claims.file_lock`）保证：读—改—写
整个过程在锁内完成。两个 CLI 进程是两个进程，因此进程内锁不够。

### 2. 显式状态机

`GRANT_TRANSITIONS` 是合法迁移的唯一事实源：

```text
REQUESTED  → APPROVED | REJECTED
APPROVED   → ISSUED | REJECTED | REVOKED
ISSUED     → RESERVED | REVOKED | EXPIRED
RESERVED   → EXECUTING | CONSUMED | FAILED | ISSUED(租约回收) | REVOKED
EXECUTING  → CONSUMED | FAILED | RESERVED(租约回收)
CONSUMED / FAILED / REVOKED / REJECTED / EXPIRED → 终态
```

Claim 的第一道检查就是**状态白名单**：只有 `ISSUED` 可被 Claim。其余状态
（`REQUESTED`、`APPROVED`、`REJECTED`、`CONSUMED`、`REVOKED`、`EXPIRED`、`FAILED`）
一律拒绝。

### 3. 崩溃恢复

Claim 带**租约**（默认 300 秒）。进程在 Claim 之后、副作用完成之前崩溃时，
Grant 停留在 `RESERVED`：

- 不会被静默复用——另一个执行无法 Claim 它；
- Claim 记录在审计轨迹中（`completed: false`）；
- 释放是**显式动作**（`release_claim`），副作用未发生时 Grant 回到 `ISSUED`；
- 租约过期后由操作者回收，回收本身留痕。

### 4. 严格 Operation 绑定为默认

`AuthorizationGrant.bind_operation_id` 默认为 `True`：Grant 绑定到单一
Operation ID，不同 Operation ID 默认拒绝（F07）。

可复用 Plan 是**显式模式**（`bind_operation_id = False`），有独立策略，不是默认。

### 5. 幂等键

Claim 携带由 `(operation_id, operation_type, target_id, plan_digest)` 派生的
幂等键。同一份工作重复 Apply 时，第二次因幂等键冲突被拒绝，不会产生第二次副作用。

## Negative Acceptance Tests

- **NEG-GRANT-001**：两个进程同时使用 max_uses=1 Grant，最多一个获得执行权。
- **NEG-GRANT-002**：Claim 后崩溃恢复不得产生无审计重放。
- **NEG-GRANT-003**：并发更新不同 Grant 不丢状态。
- **NEG-GRANT-004**：同幂等键重复 Apply 不重复执行副作用。
- **NEG-GRANT-005**：REQUESTED/APPROVED/REJECTED/CONSUMED/REVOKED/EXPIRED 均不能执行。
- **NEG-GRANT-006**：不同 Operation ID 默认拒绝。

测试位置：`tests/negative/test_grant_claims.py`。

**NEG-GRANT-001 是真实的多进程测试**：两个解释器进程、真实文件锁、屏障同步。
测试的有效性经过**反向验证**：把 store 模块中的锁调用替换为无锁版本后重跑，
两个进程同时 Claim 成功（`allowed = 2`），测试以 `assert 2 == 1` 失败。
恢复锁后重新通过。这证明该测试不是偶然通过。

## Consequences

* `AuthorizationService.validate()` 被 `claim()` 取代。校验与占用不再分离。
* `Executor.run` 在执行 body **之前** Claim，在成功/失败后 `complete_claim`，
  异常时 `release_claim`。
* 授权文件新增 `claims` 段与 `.lock` 文件。锁文件用 `flock`，进程死亡时自动释放。
* ADR-019 的「防重放」按本 ADR 收敛为「副作用前原子占用」。
* 破坏性变更：调用 `validate()` 的代码必须改为 `claim()`。
