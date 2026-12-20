# MEMASSURE-REV-009 — 整改审计结论（R1–R4 已实施）

审计日期：2026-12-19
对象：`BryanTianjx/memassure`（main，提交 `1a67b5c`）
审计方法：独立工程复审。以代码实现、调用链、负向测试与实际 CI/本地验证结果为据，不以提交说明或测试数量认定缺陷关闭。

> 安全敏感环境变量（`MEMASSURE_APPROVAL_CONFIRMATION`、`MEMASSURE_HUMAN_PRESENT`、`MEMASSURE_APPROVAL_KEY`、`MEMASSURE_DEPLOYMENT_MODE`）仅在本文提及名称，其值不记录。

---

## 0. 结论摘要

| 维度 | 修复前 | 修复后（实证） |
|---|---|---|
| PLAN/READ_ONLY 授权旁路（F-001） | 存在，body 会执行 | 已封堵，负向测试验证 |
| 部署模式信任来源（F-002） | 仅环境变量 | 可信配置根（0600），环境只能升级不能降级 |
| 审批信任提升（F-003） | MAC 可把 UNTRUSTED 提为 TRUSTED_SESSION | 须 `confirmed AND session_trusted` |
| 事件链损坏后继续追加（F-004） | 会继续追加 | 追加前验证链 + 外部 Checkpoint |
| Store 迁移无锁（F-005） | 迁移在无锁读路径 | 迁移与读写同锁 |
| Evidence 单 Hash 误称防伪（F-006） | 文档未区分能力 | 文档显式：tamper-evidence ≠ authenticity |
| SDK 装配边界（F-011） | 隐式 | 测试约束 + 端到端可见 |
| fcntl 原生 Windows（F-009） | 直接导入 → Windows 失败 | 跨平台锁 + 原子创建回退 |

**状态：R1–R4 已实施并验证。远端 CI 需重新运行（本机无法代表 GitHub Actions）。**

---

## 1. R1 — Execution 安全（F-001 / F-004 / F-007）

### 1.1 问题复现与修复

修复前 `Executor._requires_grant` 对 `ExecutionMode.PLAN` 无条件返回 `False`，且 `run()` 无论 grant 与否都执行 `body(context)`。因此：

```
executor.run(operation_type="memory.write", mode=ExecutionMode.PLAN, body=lambda c: provider.write(...))
```

会实际写入，却不需要 grant。

修复（`core/execution/__init__.py` + 新 `core/contracts/mode_contract.py`）：

- `mode_contract.py` 把副作用绑定到**受信注册表**的操作类型（调用者不能声明 `memory.deploy` 为 pure）；
- 执行前 `_mode_contract_violation` 检查模式 × 副作用，不符即 `refused=True`、事件 `mode_contract_violation`、证据 FAIL；
- 执行后 `assert_body_is_plannable(result)` 检查计划输出是否报告 mutation；
- `WRITE` 在**任意模式**均需 grant（模式不得降级）；
- F-004：`require_audit_trail` 跟随部署模式——PRODUCTION 无 EventStore 拒绝副作用操作（执行前，body 未运行）；
- F-007：`completed`/拒绝事件携带 `evidence_ids` + 证据 `record_hash`，链覆盖"状态 + 证据内容"。

### 1.2 负向测试（实证）

| 测试 | 断言 | 修复前预期 |
|---|---|---|
| `NEG-EXEC-PLAN-001` `test_neg_exec_plan_001_plan_refuses_a_write_operation` | `refused is True`, `calls == 0` | refused=False, calls=1 → 失败 |
| `NEG-EXEC-PLAN-002` `test_neg_exec_plan_001_refusal_leaves_evidence` | 证据存在，`status == "FAIL"` | 无证据 → 失败 |
| `NEG-EXEC-READONLY-001` `test_neg_exec_readonly_001_readonly_refuses_a_write_operation` | 拒绝，0 调用 | 不拒绝 → 失败 |

实证（修复后）：

```
PLAN+write -> refused: True | calls: 0
```

并验证：修复前逻辑将返回 `refused=False, calls=1`，上述断言会失败 → 测试确实捕获缺陷。

### 1.3 合法性保持（防"修复即拒一切"）

- `test_plan_needs_no_grant`（旧测试改造）：纯 plan 操作 `provider.deploy.plan` + PLAN → 允许执行（`refused is False`, `calls == 1`）。
- `test_a_write_operation_needs_a_grant_in_every_mode`：WRITE 需 grant 覆盖 READ_ONLY/PLAN/APPLY。

---

## 2. R2 — Trust 与授权（F-002 / F-003）

### 2.1 F-002：部署模式信任来源

修复前 `Executor`/CLI/SDK 三处 `os.environ.get("MEMASSURE_DEPLOYMENT_MODE", "basic")`。R2.1 已让三者**一致**，但来源仍是环境变量——子进程可降级。

新增 `core/execution/deployment_mode.py`：

- 信任根：`~/.config/memassure/deployment.json`（默认 0600），可 `MEMASSURE_DEPLOYMENT_CONFIG` 覆盖；
- 规则：信任根优先；环境只能**升级**（production 无视 basic）；无配置则 basic；
- 信任根存在但不可读/不可解析/权限过宽 → 抛 `DeploymentConfigError`（不静默降级）；
- 解析结果记录 `source`（trusted_config/environment/default）与 `detail`，降级尝试可见。

> **2026-12-20 更正（实测）**：本条当时写"`MEMASSURE_DEPLOYMENT_CONFIG` 覆盖"未被视为降级路径。实测证明它是：`MEMASSURE_DEPLOYMENT_MODE` 确实只影响级别方向，但 `MEMASSURE_DEPLOYMENT_CONFIG` 走的是**替换信任根**的路子——形式上没降低级别，是**换了一个更弱的主张者**。实测：信任根声明 `production` 时，把该环境变量指向另一个 0600 的 `basic` 文件 → 解析结果变为 `basic`。
>
> 这与 REV-009-F002 "环境不是信任根" 的主张冲突，且**不依赖 O2**——任何能影响进程环境的调用方都能利用。已立为 **M1-08（P0，独立缺陷）**，见 `docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md`。修复方案 A（移除该环境变量）的代价已核实：仅 1 处测试依赖它，且 `resolve_deployment_mode(config_path=..., environ={})` 的参数注入路径已被现有测试广泛使用。
>
> **2026-12-20 已修复（M1-08）**：该变量降级为 **fallback only**——只在默认信任根不存在时被consulted，且此时 `source=environment`（审计可见）；默认信任根存在时被忽略，重定向尝试记入 audit detail。fallback 无法替换一个已存在的信任根。新增 10 项负向测试，回退修复后 6 项失败（反向验证）。

`Executor`、`apps/cli/.../composition.py`、`interfaces/sdk-python/.../sdk/__init__.py` 改用同一解析，Executor 单次解析。

### 2.2 F-003：审批信任提升

修复前 `trusted = bool(confirmation)`，故 `UNTRUSTED + 有效 MAC` → `TRUSTED_SESSION`。

修复（`core/authorization/approval.py`）：`confirmed and session_trusted` 才为 TRUSTED_SESSION；否则降为 TRUSTED_LOCAL（含 `confirmed=True, session_trusted=False`）。审计细节新增 `confirmed`/`session_trusted`/`original_trust_level`。

### 2.3 负向测试（`tests/negative/test_rev009_r2_r3_trust_and_persistence.py`，20 例）

- `test_f002_the_environment_cannot_lower_a_trusted_production_mode`：环境 basic + 配置 production → production，detail 含 "ignored"
- `test_f002_a_world_readable_configuration_is_refused`：0644 配置 → `DeploymentConfigError`
- `test_f002_an_unreadable_configuration_fails_loudly`：非法模式 → `DeploymentConfigError`
- `test_f003_untrusted_plus_a_valid_mac_is_still_refused`：UNTRUSTED + 有效 MAC → `trust_level is UNTRUSTED`, `can_approve is False`
- `test_f003_a_trusted_session_with_a_valid_mac_may_approve`：合法性保持
- `test_f003_a_trusted_local_principal_is_not_elevated`：TRUSTED_LOCAL 不升级

---

## 3. R3 — 持久化（F-004 / F-005 / F-008 / F-009）

### 3.1 F-004：事件链 + 外部 Checkpoint

修复前 `append` 遇到损坏/篡改仍继续追加（`pass`）。

新增 `core/contracts/event_checkpoint.py`（0600，原子写）：每次 append 后记录 `(tail_digest, sequence)`。追加前：

1. `_verify_chain`：损坏/链断 → 拒绝（原 F-004 修复）；
2. 比对 Checkpoint：日志尾与 Checkpoint 不符（被截断/重写）→ 拒绝。

**关键认识**：哈希链是自指的，链本身**看不到尾部删除**（剩余记录自洽）。Checkpoint 才是外部锚点，解决审计要求第 6 项。两者互补：链防编辑，Checkpoint 防尾部删除。

测试：

- `test_f004_appending_after_a_corrupt_line_is_refused` → `EventStoreError`（含 "REV-009-F004"）
- `test_f004_appending_after_a_tampered_digest_is_refused` → "broken hash chain"
- `test_f004_a_truncated_tail_is_refused` → 含 "checkpoint"/"truncated"（**依赖 Checkpoint，不是链**）
- `test_f004_an_intact_log_still_appends`：合法性保持
- `test_f004_the_integrity_report_agrees_with_the_refusal`

### 3.2 F-005：Store 迁移加锁

修复前 `_load()` 在 1.0→1.1 迁移并写盘，而 `load_request/list_requests/load_grant/list_grants` 无跨进程锁。

修复：拆 `_load_unlocked()`（仅在持锁上下文）+ 加锁公开 `_load()`；`_transaction` 内部改 `_load_unlocked()` 防重入；公开读方法走 `_load()`。

测试（`test_f005_*`）：

- 迁移保留 grant（`grant_old` 仍在，version 1.1）
- 4 线程并发读不报错、单次迁移（无重复/丢失）
- 迁移后新 grant 可见（`grant_old`+`grant_new`），未覆盖他进程写入

### 3.3 F-008：`read()` 跳过不可解析行

修复前 `read()` 静默跳过损坏行，消费者须自觉调 `integrity()`。

修复：`read()` 返回损坏行（`corrupt: True` 条目，含行号/错误），`read_events()` 为严格形式（损坏则抛 `EventStoreError`）。

### 3.4 F-009：跨平台文件锁

`fcntl` 仅 POSIX。新增 `core/contracts/file_lock.py`（POSIX `flock` / 非 POSIX 原子 `O_CREAT|O_EXCL` 回退，30s 超时）。claims 与 event store 改用它；`providers/.../banks.py` 改为检测 `HAS_FCNTL`，Windows 回退原子创建（crash 后可能残留，属安全方向失败，已文档化）。

---

## 4. R4 — SDK 装配边界（F-011）

SDK 把 authorization/evidence/events/executor 组装在一个类中。单入口客户端可接受，但边界需显式并可验证。

新增 `tests/negative/test_rev009_r4_sdk_composition_boundary.py`（2 例）：

- 测试 SDK Executor 由注入 port 构建、与 use case 共用同一审计/证据/事件（组合是参数而非隐式单例）；
- 测试 SDK 入口的 Executor 继承审计要求：PRODUCTION + 无 EventStore 拒绝 WRITE（body 未运行）。

---

## 5. 修复前/修复后的验证（实证）

| 检查 | 命令 | 结果 |
|---|---|---|
| 全部测试 | `uv run pytest -q` | **464 passed, 2 skipped** |
| Ruff | `uv run ruff check .` | All checks passed |
| mypy | `uv run --with mypy mypy core apps providers interfaces --ignore-missing-imports` | no issues in 73 source files |
| core 覆盖率（CI 门槛 75%） | `coverage report --include="*/memassure/core/*" --fail-under=75` | **81%**（3827 stmts, 741 miss） |
| CLI help/version | `uv run memassure --help` / `version --output json` | 通过 |
| compileall | `python -m compileall -q core apps providers interfaces` | OK |
| entrypoint 一致性 | `pytest tests/test_entrypoint_consistency.py` | 9 passed |
| plugin capability guard | `pytest tests/architecture/test_plugin_capability_status.py` | 4 passed |

Bandit：HIGH 0（CI 门槛 `--severity-level high`）。MEDIUM/LOW 共 61 条，均为已审查的设计决策（`/tmp` 受信容器路径、loopback 白名单、subprocess 列表参数无 shell=True），CI 报告为 artifact 不阻断。

---

## 6. 仍未能证明/需远端验证的项（honest limits）

1. **远端 CI 本地无法代表**：本机测试/ruff/mypy/coverage 全部绿 ≠ GitHub Actions 全绿。Run #28 的失败（两个 Job 无实际步骤、Runner ID 0）更像 runner/账户资源分配，不能据此认定代码错误；需用新 commit 重新触发 CI 取证（O3，需 push 授权）。
2. **Checkpoint 签名的残余**（R6）：anchor 密钥与外部锚点都放在日志目录外，能阻止"只改日志+Checkpoint"的伪造与截断；但**同一主体同时能读密钥并写外部锚点时仍可抵消**。真正防需 OS 隔离（另一账号）或远端只追加服务——本轮实现本地分离密钥/锚点 + 接口，未声称已实现远端防。
3. **证据 MAC 的残余**（R5）：MAC 密钥不在 Store 内，能证明"未持密钥者改过"；但持有密钥的生产者本身可造假——这超出 MAC 能覆盖的范围（需可信时间/外部公证）。
4. **F-011 运行时**：入口点的"无 grant 即拒绝"**已覆盖**——NEG-002（apply 无 grant 拒绝并留证据）、NEG-003（非 CLI 路径也拒）、NEG-018（MCP 无 grant 拒）、`test_rev009_r1`（APPLY 无 grant 拒）。R7 已补完整依赖矩阵（11 包/5 顶层、动态导入检测）。"每个内部 Use Case 都走同一 Executor/审计"的**逐用例运行时矩阵**仍待做。

   > **2026-12-20 更正（实测）**：本条原写"矩阵是覆盖广度非缺口"。逐用例实测证明**这一推断过于乐观**——矩阵立项（`docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md`）立即暴露了一个真实缺陷：`workflow.audit` / `workflow.launch` / `workflow.reliability` 从未在受信操作注册表声明为 READ，自 `b6502dc`（REV-007 引入注册表）起**三个 workflow 命令全部无法运行**（实测 `status=FAILED`、`refused=true`、exit_code=3），且测试套件对这三个 Use Case **零覆盖**。入口点抽样覆盖看不到它——这正是矩阵的必要性。
   >
   > **2026-12-20 已修复（M1-01）**：operation type 改为 `memassure.core.contracts.operation_types` 的具名常量（调用点与注册表共用，无法漂移），三个 workflow 类型已声明为 READ。实测三个命令 `refused=false`；两个依赖它们的 Skill（`memory-acceptance-report` / `memory-reliability-audit`）链路实测跑通。新增 9 项负向测试，回退修复后 4 项失败（反向验证）。
5. **F-010（Secret 创建）**：源码已为 `O_EXCL|O_NOFOLLOW`（此前已修），复核确认无需改动——审计报告中部分发现已存在，本次以实际代码核验而非信任报告。

---

## 7. Git 状态

- 分支：main
- R1–R4：`1a67b5c`（代码）+ `01ce176`（报告）
- R5/R6/R7/O1：`ab6d689`
- 工作区：clean（488 passed, 2 skipped；ruff 0；mypy 0，75 files；core 覆盖率 81%，门槛 75%）
- 未执行：push / PR / merge（需用户授权）

---

## 8. 剩余 P1 整改立项（R5–R7 + 其他问题）

已立项，见 [`MEMASSURE-REV-009-P1-backlog.md`](MEMASSURE-REV-009-P1-backlog.md) 与
[`DELIVERY-CAPABILITY-STATUS.md`](../architecture/DELIVERY-CAPABILITY-STATUS.md)。

| 项 | 内容 | 状态 |
|---|---|---|
| R5 | 证据 MAC（HMAC，密钥不在 Store 内） | **已实施** `ab6d689`：16 负向测试，legit/篡改重算/重编码/密钥放置/权限全覆盖 |
| R6 | Checkpoint 签名 + 外部锚点（密钥与锚点在日志目录外） | **已实施** `ab6d689`：截断/伪造/无 MAC/外部锚点不一致/无密钥回退全覆盖 |
| R7 | 完整架构依赖矩阵（数据驱动、含动态导入） | **已实施** `ab6d689`：8 测试（正向 + 静态/importlib/__import__ 负向 + composition 例外 + 合法性），实树 0 违规 |
| O1 | `read_for_operation` 改严格 `read_events()` | **已实施** `ab6d689` |
| O2 | F-012 Host Plugin 文档纠正（Planned 分级 + 交付状态页） | **已实施**（README + `DELIVERY-CAPABILITY-STATUS.md`）；不强行实现原生 Plugin，需产品取舍 |
| O3 | 远端 CI 取证 | 待 push 授权（本机绿不等于远端绿） |

剩余真实缺口（未做，原因见 backlog 台账）：远端锚定需 OS/远端隔离（非单机可证）；证据 MAC 无法防止持密钥生产者造假；O2 原生 Plugin 的**接口**已定（`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`，Proposed），实现待立项，且依赖组合根工厂等前置缺口。

**F-011 修正（2026-12-20 实测）**：入口点拒绝已由 NEG-002/003/018 + r1 覆盖，这一条成立；但"逐内部 Use Case 运行时矩阵"**不是纯覆盖广度**——立项实测发现 `workflow.audit`/`workflow.launch`/`workflow.reliability` 从 REV-007 起即无法运行（受信注册表未声明为 READ），测试零覆盖。矩阵立项见 `docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md`（M1-01 缺陷 + M1-02 矩阵 + M1-05 清理 + M1-03/04/06 前置缺口）。

---

## 9. 下一步

1. **请求 push 授权**以触发远端 CI（O3，阻断级验收）——本机 488/ruff/mypy/coverage 已绿。
2. 若 CI 全绿：逐项建立"原始发现/代码位置/修复提交/负向测试/远端证据"后关闭 Issue（不批量）。
3. **M1-01 缺陷修复**（三个 workflow 无法运行，见 `docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md`）——P0，已立项。
4. O2 原生 Host Plugin：接口已定（`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`，Proposed）；实现待用户决策，且依赖 M1-03（组合根工厂）/M1-04/M1-06。
