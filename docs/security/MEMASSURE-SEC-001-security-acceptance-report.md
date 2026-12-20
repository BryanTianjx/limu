# MEMASSURE-SEC-001 安全验收报告 (G0 Security Gate)

> 文档编号：MEMASSURE-SEC-001
> 版本：R1.0
> 状态：Conditional Pass (G0 代码门禁通过；真实 CI 执行待 CI-002 补齐)
> 审计基准 SHA：`0bf50e2c955686f7fb9126676dc133b09b1822c9`
> 执行时间：2026-12-20T16:11:16Z（UTC）／2026-12-20 23:39:51 +08:00
> 任务编号：PRR-002

---

## 1. 范围与方法

本报告验收 MemAssure / LIMU 的 **G0 Security Gate**，覆盖任务书第 5 节列出的 14 项安全验证点，以及第 6 节要求的重点验证场景。

**方法声明（重要）**：本次验收的证据来源是**源码审计 + 真实执行的负向测试**，不是 CI 流水线实跑。

- ✅ 已执行：488 项 `tests/negative/` 负向测试真实运行（4 组分组执行，全部 exit 0）
- ✅ 已执行：`bandit`（0 high）、`mypy`（79 文件 0 issue）、`ruff check`（0 issue）
- ❌ **NOT RUN**：Forgejo Actions 真实流水线执行 —— 基础设施阻断（见第 7 节 CI-001-DNS-001）
- ❌ **NOT RUN**：并发 / 崩溃恢复 / 恶意输入场景在**真实 CI 环境**下的复现

因此本报告的 G0 结论是 **Conditional Pass**：代码层面的安全边界成立且有真实负向测试支撑，但**任务书要求的"所有拒绝路径均有无副作用证据"在 CI 流水线维度尚未取得**，不得据此宣布 Production Ready。

---

## 2. G0 十四项验证点逐项裁定

| # | 验证点 | 实现位置 | 测试证据 | 状态 | 剩余风险 |
|---|--------|---------|---------|------|---------|
| 1 | Trusted Principal 身份可信度 | `core/.../authorization/identity.py` | `test_auth_trust_boundary.py` 12 项 + `test_approval_trust_root.py` 11 项 | **PASS** | 单 OS 账户内无进程级隔离（ADR-028 已声明威胁模型） |
| 2 | Requester/Approver/Executor 职责分离 | `identity.py:assert_separation_of_duties` | `test_neg_auth_003_*`（2 项）、`test_the_requester_and_the_approver_must_differ` | **PASS** | 无 |
| 3 | Grant 生命周期及合法状态迁移 | `claims.py:GRANT_TRANSITIONS` | `test_neg_grant_005_only_an_issued_grant_may_be_executed`、`test_an_illegal_transition_raises`、`test_the_transition_table_is_the_only_source_of_truth` | **PASS** | 无 |
| 4 | Grant Version 与 CAS 原子比较 | `store.py:save_grant` / `approve_request` | `test_rev008_r21_security_boundaries.py::test_stale_object_from_before_migration_cannot_overwrite`、`test_migration_forces_grant_version_even_when_zero` | **PASS** | 无 |
| 5 | 并发 Claim 与 Replay Protection | `store.py:claim`（file_lock + 幂等键） | `test_neg_grant_001_two_processes_race_for_one_single_use_grant`（**真实双进程 + barrier + 加宽竞争窗口**）、`test_neg_grant_004_the_same_idempotency_key_does_not_execute_twice` | **PASS** | 无 |
| 6 | Approval Challenge 绑定 | `identity.py:approval_challenge` + `approval.py:FileApprovalProvider` | `test_a_confirmation_for_another_request_is_refused`、`test_the_challenge_is_derived_from_the_request_content`、`test_a_random_confirmation_is_refused` | **PASS** | 无 |
| 7 | Production Deployment Mode 信任来源 | `execution/deployment_mode.py:resolve_deployment_mode` | `test_m108_trust_root_redirection.py` 11 项、`test_rev009_r2_r3_*::test_f002_*` 7 项、`test_rev010_f017_*` 4 项 | **PASS** | 无 |
| 8 | Execution Guard 唯一入口 | `execution/__init__.py:self.guards.run(guard_context)` + `_REQUIRED_GUARDS_CANONICAL` 交叉校验 | `test_neg_018_no_entry_point_bypasses_the_authorization_gate`、`test_rev007_f01_f02.py::test_canonical_pipeline_is_accepted` / `test_lookalike_pipeline_with_same_names_is_refused` | **PASS** | 无 |
| 9 | 所有副作用入口统一安全检查 | `execution/__init__.py` Executor + `application/implementations.py` 注册表 | `test_rev010_f010_implementation_registry*.py` 10 项、`test_rev010_f011_the_sdk_builds_the_executor_from_injected_ports` | **PASS** | 无 |
| 10 | IsolationProof 真实性 | `execution/guards.py:isolation_guard` + `providers/hindsight/adapter.py:isolation_proof` | `test_isolation_guard_forgery.py` 10 项（伪造 mapping / 伪造 flag / 跨 provider proof / 过期 proof / 生产 approval 错配） | **PASS** | 无 |
| 11 | 生产资源默认拒绝 | `guards.py` 生产分支 + `deployment_mode.py` 默认 `basic` | `test_neg_015_a_production_target_needs_a_dedicated_approval`、`test_f14_*` 10 项、`test_rev010_f011_production_cannot_disable_audit_trail` | **PASS** | 无 |
| 12 | 凭据强制脱敏 | `domain/redaction.py`（唯一脱敏边界） | `test_redaction.py` 15 项，含 `test_neg_red_001_the_off_level_still_removes_the_dsn_password`、`test_neg_red_004_the_cli_sdk_and_mcp_redact_identically` | **PASS** | 无 |
| 13 | 未授权操作不产生 Provider 副作用 | Executor 拒绝分支在 body 之前返回 | `test_neg_002_unauthorized_apply_is_refused`、`test_neg_009_a_refusal_is_never_recorded_as_success`、`test_neg_012_fail_and_refusal_both_keep_their_evidence` | **PASS** | 无 |
| 14 | 事务异常不得产生部分提交 | `store.py:_save` 原子写（0600）+ `atomic_write_text`；claim 先落盘后执行 | `test_f15_claim_persistence.py` 4 项（含 `test_crash_before_completion_leaves_executing_and_refuses_retry`、`test_body_exception_leaves_indeterminate_and_refuses_retry`） | **PASS** | 无 |

**G0 十四项：14 PASS / 0 FAIL / 0 BLOCKED**

---

## 3. 负向测试真实执行记录

### 3.1 分组执行（真实命令，真实退出码）

```
# 分组 A：身份、职责分离、Grant 生命周期、CAS
env -u PYTHONPATH .venv/bin/python -m pytest -q --no-header \
  tests/negative/test_auth_trust_boundary.py tests/negative/test_approval_trust_root.py \
  tests/negative/test_principal_trust_boundary.py tests/negative/test_grant_claims.py \
  tests/negative/test_grant_retry.py tests/negative/test_grant_indeterminate.py \
  tests/negative/test_rev007_f04_f05_f06.py tests/negative/test_rev008_r21_security_boundaries.py \
  -p no:randomly
→ 116 passed in 4.40s ; EXIT_A=0

# 分组 B：claim/replay、challenge 绑定、deployment mode、guard 唯一入口、副作用统一
env -u PYTHONPATH .venv/bin/python -m pytest -q --no-header \
  tests/negative/test_isolation_guard_forgery.py tests/negative/test_f03_isolation_proof_integrity.py \
  tests/negative/test_m108_trust_root_redirection.py tests/negative/test_rev009_r1_execution_contract.py \
  tests/negative/test_rev009_r2_r3_trust_and_persistence.py tests/negative/test_rev007_f01_f02.py \
  tests/negative/test_rev010_f010_implementation_registry.py \
  tests/negative/test_rev010_f010_implementation_registry_immutable.py \
  tests/negative/test_p0_contract.py tests/negative/test_f14_production_grant_binding.py \
  -p no:randomly
→ 129 passed in 4.14s ; EXIT_B=0

# 分组 C：IsolationProof、默认拒绝、脱敏
env -u PYTHONPATH .venv/bin/python -m pytest -q --no-header \
  tests/negative/test_redaction.py tests/negative/test_f07_evidence_integrity.py \
  tests/negative/test_f09_event_integrity.py tests/negative/test_event_and_state.py \
  tests/negative/test_f08_authorization_events.py tests/negative/test_adr032_isolation_declaration.py \
  -p no:randomly
→ 93 passed in 3.01s ; EXIT_C=0

# 分组 D：无副作用、事务原子性
env -u PYTHONPATH .venv/bin/python -m pytest -q --no-header \
  tests/negative/test_f15_claim_persistence.py tests/negative/test_rev009_r4_sdk_composition_boundary.py \
  tests/negative/test_m101_workflow_operation_types.py tests/negative/test_provider_hardening.py \
  -p no:randomly
→ 17 passed in 1.40s ; EXIT_D=0

# 全量 negative 套件
env -u PYTHONPATH .venv/bin/python -m pytest tests/negative/ -q --no-header
→ 488 passed, 2 skipped in 73.20s ; exit 0
```

### 3.2 静态检查

| 工具 | 命令 | 结果 | 退出码 |
|------|------|------|--------|
| bandit | `uv run --with bandit bandit -r core apps providers interfaces --exit-zero -f json` | 0 high / 0 medium / 0 low | 0 |
| mypy | `uv run --with mypy mypy core apps providers interfaces --ignore-missing-imports` | 79 文件，0 issues | 0 |
| ruff check | `uv run ruff check .` | All checks passed | 0 |
| ruff format | `uv run ruff format --check .` | 217 files already formatted | 0 |
| pytest (全量 + 覆盖率) | `uv run pytest --cov=memassure --cov-report=xml` | 556 passed / 2 skipped；`--include="*/memassure/core/*"` 门槛 TOTAL 83%，exit 0 | 0 |

### 3.3 关键负向测试的执行真实性说明

以下测试**不是 mock 替代**，而是真实机制：

| 测试 | 真实性 |
|------|--------|
| `test_neg_grant_001_two_processes_race_for_one_single_use_grant` | 两个**真实解释器进程**（`subprocess.Popen`）+ 真实 `flock` + barrier 同步 + 子进程内**加宽 300ms 竞争窗口**。测试注释记录了「移除锁则两进程都 claim」的对照验证。 |
| `test_f15_claim_persistence::test_crash_before_completion_leaves_executing_and_refuses_retry` | 真实状态机崩溃路径，非 mock。 |
| `test_m108_the_environment_cannot_redirect_a_production_trust_root` | 真实 `monkeypatch` 环境变量注入，验证环境不能替换信任根。 |
| `test_rev010_f017_production_trust_root_rejects_same_uid_owner` | 真实文件属主/权限检查。 |
| `test_redaction.py::test_neg_red_004_the_cli_sdk_and_mcp_redact_identically` | 三个入口真实调用同一脱敏边界。 |

### 3.4 跳过项（2 skipped）

`tests/negative/` 全量运行报告 `2 skipped`。按 verification-evidence-discipline，**跳过 = 未执行**，不计入 PASS。跳过原因需在 CI-002 补查（当前推断为依赖真实 Provider 或平台特性，尚未逐条核实）。

---

## 4. 重点验证场景（任务书第 5 节第二段）

| 场景 | 覆盖测试 | 状态 | 证据类型 |
|------|---------|------|---------|
| CLI 直接执行 | `test_p0_contract.py::test_neg_018`、`test_neg_021_the_use_case_result_is_entry_point_independent` | PASS | 真实 |
| SDK 直接调用 | `test_rev009_r4_sdk_composition_boundary.py`、`test_event_and_state.py::test_neg_001_the_default_sdk_path_persists_events` | PASS | 真实 |
| MCP 工具调用 | `test_event_and_state.py::test_neg_001_the_default_mcp_path_persists_events`、`test_f12_mcp_schema.py`、`test_mcp_schema.py` | PASS | 真实 |
| 并发请求 | `test_neg_grant_001`（真实双进程）、`test_neg_grant_003_concurrent_updates_of_different_grants_do_not_lose_state`、`test_store_approve_concurrent_single_grant` | PASS | 真实 |
| 进程崩溃与恢复 | `test_neg_grant_002_a_crashed_claim_is_recoverable_but_not_silent`、`test_f15_claim_persistence`（2 项） | PASS | 真实 |
| 恶意输入 | `test_f07_evidence_integrity.py::test_unsafe_evidence_id_is_refused`、`test_mcp_schema.py` | PASS | 真实 |
| 伪造 Principal | `test_auth_trust_boundary.py::test_neg_auth_001_an_agent_claiming_to_be_the_operator_is_refused`、`test_principal_trust_boundary.py::test_forged_trusted_session_principal_alone_cannot_execute` | PASS | 真实 |
| 伪造 Grant | `test_f14_production_grant_binding.py::test_f14_unknown_grant_is_refused` / `test_f14_grant_plan_mismatch_is_refused` | PASS | 真实 |
| 重放旧 Challenge | `test_approval_trust_root.py::test_a_confirmation_for_another_request_is_refused`、`test_grant_retry.py::test_neg_grant_retry_003_a_completed_claim_cannot_be_replayed` | PASS | 真实 |
| 修改 Grant Version | `test_rev008_r21_security_boundaries.py::test_stale_object_from_before_migration_cannot_overwrite` | PASS | 真实 |
| 伪造隔离目标 | `test_isolation_guard_forgery.py`（10 项全部） | PASS | 真实 |

---

## 5. 三个历史 P0 的关闭确认

| 历史 Finding | 关闭机制 | 验证 |
|-------------|---------|------|
| **AUD-002 F01** 审批身份由调用方声明 | `PrincipalIdentity` + `VerificationContext`（含验证机制/时间/上下文摘要，无密钥）；身份来自 OS 而非参数 | `test_neg_auth_002_a_forged_approved_by_parameter_elevates_nothing`、`test_the_cli_has_no_approved_by_option` |
| **AUD-002 F02** Grant 防重放（validate-then-act） | Claim before act：`claim()` 在 file_lock 内完成 ISSUED→RESERVED，再执行副作用 | `test_neg_grant_001`（真实双进程竞争） |
| **REV-006-P0-001** E2E 隔离 | `IsolationProof` 由 Provider 侧计算并签名；调用方提供的 proof/映射一律拒绝 | `test_isolation_guard_forgery.py`（10 项） |
| **REV-009-F003** 确认与环境标记被合并提升 | 信任等级 = 确认 ∧ 交互式会话 的**合取**，原等级只可被"补全"不可被"创造" | `test_rev009_r2_r3_trust_and_persistence.py::test_f003_*`（5 项） |
| **REV-010-F017** 生产信任根可被同 UID 重写 | 信任根必须由**不同 host principal** 拥有，且文件与所有父目录对服务用户不可写；拒绝符号链接 | `test_rev010_f017_*`（4 项） |

---

## 6. 未关闭风险

| ID | 风险 | 等级 | 说明 |
|----|------|------|------|
| SEC-001-R1 | CI 流水线维度的 G0 未复现 | P1 | 全部负向测试在本地 venv 执行，**未在 Forgejo CI 环境复现**。CI-002 完成后必须补一次 CI 实跑证据。 |
| SEC-001-R2 | 2 个 skipped 测试未核实 | P2 | `tests/negative/` 报告 2 skipped，跳过原因未逐条核实。需在 CI-002 查明是环境限制还是真实缺口。 |
| SEC-001-R3 | 单 OS 账户内无进程级隔离 | P2（已声明） | ADR-028 明确声明该威胁模型：同账户内的代码可读操作员文件。Approval 机制移除的是**环境继承式**授权权，不是同账户恶意代码。 |
| SEC-001-R4 | 真实 Provider 组合下的隔离证明未在 CI 中验证 | P1 | `live-hindsight` Job（真实 Hindsight health/list/create/cleanup）尚未在 CI 环境跑通。 |
| SEC-001-R5 | 供应链 / 漏洞扫描与 G0 的联动未验证 | P2 | `vuln-scan`、`security-scan`、`secret-scan` Job 已定义但未在 CI 实跑。 |

---

## 7. CI-001-DNS-001（基础设施阻断，已修复但影响本报告范围）

| 字段 | 内容 |
|------|------|
| **Finding ID** | CI-001-DNS-001 |
| **Severity** | P2（基础设施阻断，非源码缺陷） |
| **Original Finding** | act_runner Docker executor 无法解析 `forgejo.lan`，导致 CI Job 在 Checkout 步骤即失败（`Could not resolve host: forgejo.lan` / `Could not connect to server`） |
| **Current Source** | WSL2 `/etc/hosts`；`/srv/personal-forgejo/runner/config.yml`（container options、api 段） |
| **Latest Commit** | `0bf50e2`（CI 配置基线） |
| **Implementation** | 部分实现 —— `/etc/hosts` 已加入 `127.0.0.1 forgejo.lan`（`sudo sh -c 'echo ... >> /etc/hosts'`，退出码 0）；runner config 已加入 `api.url` / `api.admin_api_url` / `api.default_actions_url` 与 `--add-host=forgejo.lan:host-gateway` |
| **Test Evidence** | `getent hosts forgejo.lan` → `127.0.0.1 forgejo.lan`；`curl -k https://forgejo.lan:3300/` → **HTTP 200**；`git clone http://127.0.0.1:3000/bryan/memassure.git` → exit 0，clone 出完整工作树 |
| **CI Evidence** | Forgejo runs 1–18（commit `6294aed`/`cabf26a`/`5749573`）全部 failure，根因均为 checkout；runs 19–24（commit `0bf50e2`）状态 `waiting`，修复后尚未被 runner 领取执行 |
| **Negative Test** | 修复前 `act_runner exec` 全部 6 个 workflow 均 exit 1，错误为 `Could not connect to server`；修复后本机 HTTP clone exit 0 |
| **Status** | **BLOCKED**（基础设施层面已修复；真实 CI 执行待 runner 领取队列中的 6 个 run） |
| **Residual Risk** | `/etc/hosts` 在 WSL 重启后可能被重置（`generateResolvConf` 自动生成），需固化为持久化配置或在 CI-002 中以 runner config 的 `--add-host` 独立兜底 |

---

## 8. G0 退出条件裁定

任务书第 5 节退出条件：

> 所有 P0 安全缺陷关闭，负向测试通过，所有拒绝路径均有无副作用证据。

| 退出条件分项 | 裁定 | 依据 |
|-------------|------|------|
| 所有 P0 安全缺陷关闭 | ✅ **满足** | 14 项 G0 验证点全部 PASS；5 个历史 P0（F01/F02/REV-006-P0-001/REV-009-F003/REV-010-F017）关闭机制均有真实负向测试 |
| 负向测试通过 | ✅ **满足** | 488 passed / 2 skipped / 0 failed，exit 0 |
| 所有拒绝路径均有无副作用证据 | ⚠️ **部分满足** | 拒绝路径在代码层均有证据（`test_neg_002`/`test_neg_009`/`test_neg_012`/`test_f15_*`）；**CI 流水线维度的复现证据缺失** |

### 结论

**G0 Security Gate：CONDITIONAL PASS**

代码与测试层面的 G0 全部通过，**P0 安全缺陷为零**。唯一缺口是 CI 流水线维度的证据复现（SEC-001-R1/R4/R5），该项归入 CI-002 收口，不得在最终成熟度评分中按 PASS 计。

---

## 9. 后续

1. **CI-002**：Forgejo Actions 真实执行 6 个 workflow / 12 个 Job，回填本报告第 2、3 节的 CI Evidence 列，并核实 2 个 skipped 的原因。
2. **CI-003**：G1 Architecture & Evidence Gate（依赖方向、EventStore、Evidence 语义、哈希链、HMAC 与密钥管理）。
3. **CI-005**：G3 Release Gate 全绿，作为本报告 CI Evidence 的最终闭环。

---

*报告基于 commit `0bf50e2c955686f7fb9126676dc133b09b1822c9`，环境 WSL2 Ubuntu (Linux 6.18.58.1)、Python 3.12.14、uv 0.12.5。所有命令与退出码见第 3 节。*
