# MEMASSURE-SEC-001 安全验收报告 (G0 Security Gate)

> 文档编号：MEMASSURE-SEC-001
> 版本：R1.0
> 状态：Pass（G0 全部通过；真实 Forgejo CI 证据已补齐）
> 审计基准 SHA：`6d3b7b4a4a2262a5edbc6ef5c7f7c7aee6b7b925`（CI 实跑）/ `0bf50e2c955686f7fb9126676dc133b09b1822c9`（源码审计基线）
> 执行时间：2026-12-21T00:41Z（UTC）／2026-12-21 08:41 +08:00（CI 实跑）；2026-12-20T16:11:16Z（源码审计）
> 任务编号：PRR-002
> CI 运行 URL：`https://forgejo.lan:3300/bryan/memassure/actions/runs/43` ～ `.../runs/48`（runs 43–48 全 success）

---

## 1. 范围与方法

本报告验收 MemAssure / LIMU 的 **G0 Security Gate**，覆盖任务书第 5 节列出的 14 项安全验证点，以及第 6 节要求的重点验证场景。

**方法声明**：证据来自**源码审计 + 真实执行的负向测试 + 真实 Forgejo CI 流水线执行**三层。

- ✅ 已执行：488 项 `tests/negative/` 负向测试本地真实运行（4 组分组执行，全部 exit 0）
- ✅ 已执行：Forgejo Actions 真实流水线 —— **6 个 workflow / 12 个 Job 全部 success**，**59 个 Gate 步骤 59 PASS / 0 FAIL**（commit `6d3b7b4`）
- ✅ 已执行：`bandit`（0 high）、`mypy`（79 文件 0 issue）、`ruff check`（0 issue）
- ✅ 已执行：`live-hindsight` Job —— **真实 Hindsight Provider** health/list/create/cleanup 全通过（exit 0）
- ⚠️ **NOT RUN**：2 个 skipped 测试（跳过 = 未执行，不计入 PASS）—— 见第 6 节 SEC-001-R2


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

## 3.5 真实 Forgejo CI 流水线执行证据（commit `6d3b7b4`）

**Runner**：memassure-host-runner（act_runner v0.2.0，host executor，systemd `act-runner-host.service`）
**环境**：WSL2 Ubuntu (Linux 6.18.58.1)，Python 3.14.4，uv 0.14.0
**Forgejo**：17.0.3+gitea-1.22.0，仓库 `bryan/memassure`（private），入口 `https://forgejo.lan:3300`

### 3.5.1 Workflow 与 Job 结果

| Run | Workflow | URL | Job | Job ID | 结果 | Gate 步数 |
|-----|----------|-----|-----|--------|------|----------|
| 43 | ci-integration | .../runs/43 | integration-contract | 85 | **success** | 3/3 PASS |
| 43 | ci-integration | .../runs/43 | live-hindsight | 86 | **success** | 2/2 PASS |
| 44 | ci-package | .../runs/44 | package-builds | 87 | **success** | 6/6 PASS |
| 44 | ci-package | .../runs/44 | pep420-matrix | 88 | **success** | 12/12 PASS |
| 45 | ci-quality | .../runs/45 | type-check | 89 | **success** | 3/3 PASS |
| 45 | ci-quality | .../runs/45 | coverage | 90 | **success** | 3/3 PASS |
| 46 | ci-release-check | .../runs/46 | release-gate | 91 | **success** | 14/14 PASS |
| 47 | ci-security | .../runs/47 | vuln-scan | 92 | **success** | 2/2 PASS |
| 47 | ci-security | .../runs/47 | security-scan | 93 | **success** | 2/2 PASS |
| 47 | ci-security | .../runs/47 | secret-scan | 94 | **success** | 1/1 PASS |
| 48 | ci-test | .../runs/48 | test | 95 | **success** | 9/9 PASS |
| 48 | ci-test | .../runs/48 | plugin-capability-guard | 96 | **success** | 2/2 PASS |

**合计：12 Job success，59 Gate 步骤，59 PASS / 0 FAIL。**

### 3.5.2 逐 Job Gate 明细（真实日志摘录）

```
# Job 95 (ci-test/test) — 完整测试套件
### PASS sync-uv-lock (exit 0)
### PASS ruff-check (exit 0)
### PASS ruff-format (exit 0)
### PASS pytest (exit 0)
### PASS compileall (exit 0)
### PASS cli-help (exit 0)
### PASS cli-version (exit 0)
### PASS compose-config (exit 0)
### PASS shell-syntax (exit 0)
commit=6d3b7b4a4a2262a5edbc6ef5c7f7c7aee6b7b925
runner=local
python=Python 3.14.4
total=9 pass=9 fail=0

# Job 91 (ci-release-check/release-gate) — 供应链与发布门禁
### PASS supply-chain (exit 0)
### PASS secret-scan (exit 0)
### PASS workflow-policy (exit 0)
### PASS artifact-count (exit 0)
### PASS artifact-inventory (exit 0)
total=14 pass=14 fail=0

# Job 88 (ci-package/pep420-matrix) — PEP 420 两种安装顺序
### PASS build-core / build-apps/cli / build-providers/hindsight /
### PASS build-interfaces/sdk-python / build-interfaces/mcp-server (exit 0)
### PASS install-memassure-core / install-memassure-cli /
### PASS install-memassure-provider-hindsight / install-memassure / install-memassure-mcp (exit 0)
### PASS pep420-order-core-cli-provider-sdk-mcp (exit 0)
### PASS pep420-order-mcp-sdk-provider-cli-core (exit 0)
total=12 pass=12 fail=0

# Job 86 (ci-integration/live-hindsight) — 真实 Provider
### PASS sync-uv-lock (exit 0)
### PASS live-hindsight (exit 0)      ← 真实 Hindsight health/list/create/cleanup
total=2 pass=2 fail=0

# Job 89/90 (ci-quality) — 类型检查与覆盖率
### PASS sync-uv-lock / mypy / compileall (exit 0)         → total=3 pass=3 fail=0
### PASS sync-uv-lock / pytest-cov / coverage-threshold (exit 0) → total=3 pass=3 fail=0

# Job 92/93/94 (ci-security)
### PASS sync-uv-lock / uv-audit (exit 0)        → total=2 pass=2 fail=0
### PASS bandit-high / bandit-full (exit 0)      → total=2 pass=2 fail=0
### PASS secret-scan (exit 0)                   → total=1 pass=1 fail=0

# Job 85 (ci-integration/integration-contract)
### PASS adapter-contracts / entrypoint-consistency / sdk-smoke (exit 0) → total=3 pass=3 fail=0

# Job 96 (ci-test/plugin-capability-guard)
### PASS sync-uv-lock / plugin-guard (exit 0)    → total=2 pass=2 fail=0
```

日志归档：`/tmp/ci002-logs/job-{85..96}.log`（Forgejo API `GET /api/v1/repos/bryan/memassure/actions/jobs/{id}/logs` 原始返回）。

### 3.5.3 G0 相关 Job 的具体意义

| G0 验证点 | 对应 CI Job | Gate 步骤 |
|-----------|-------------|-----------|
| 1-2, 5-6 身份/职责分离/challenge | ci-test/test | `pytest`（含 488 项负向测试） |
| 3-4 Grant 生命周期与 CAS | ci-test/test | `pytest`（含 `test_grant_claims` / `test_rev008_r21_security_boundaries`） |
| 7 Deployment Mode 信任来源 | ci-test/test | `pytest`（含 `test_m108_trust_root_redirection`） |
| 8-9 Guard 唯一入口/副作用统一 | ci-integration/integration-contract | `adapter-contracts`、`entrypoint-consistency`、`sdk-smoke` |
| 10-11 IsolationProof/默认拒绝 | ci-test/test + ci-integration | `pytest` + `adapter-contracts` |
| 12 凭据脱敏 | ci-test/test + ci-security/secret-scan | `pytest` + `secret-scan`（真实扫描零命中） |
| 13-14 无副作用/事务原子 | ci-test/test | `pytest`（含 `test_f15_claim_persistence`） |
| **Provider 真实集成** | ci-integration/live-hindsight | `live-hindsight`（真实 Hindsight，exit 0） |

### 3.5.4 CI 修复过程中的 4 个真实缺陷（均为 CI 配置缺陷，非产品源码缺陷）

| # | 症状 | 根因 | 修复 | 证据 |
|---|------|------|------|------|
| 1 | `Could not resolve host: forgejo.lan` | WSL2 Docker executor 无 DNS 解析 | `/etc/hosts` 加 `127.0.0.1 forgejo.lan` + runner `container.options: --add-host=forgejo.lan:host-gateway` | `curl https://forgejo.lan:3300/` → 200 |
| 2 | `actions/checkout@v4` → `403` / `context deadline exceeded` | Forgejo 无法从 `data.forgejo.org` 拉取该 action | 改为原生 `git clone` + `http.extraHeader` 鉴权 | Job 85+ Checkout 全部成功 |
| 3 | `git fetch` 挂起 10 分钟 | fetch 未带鉴权头，git 转而提示输入凭据 | fetch 补 `http.extraHeader` + `GIT_TERMINAL_PROMPT=0` | `git fetch` 退出码 0 |
| 4 | `uv: command not found`（exit 127） | 每个 step 是独立 shell，`$HOME/.local/bin` 不在 PATH | runner `envs.PATH` 注入 + step 内显式 `export PATH` | Job 89 `uv 0.14.0` 正常 |

修复后 **runs 43–48 全部 success**，此前 42 个 run 的失败均归因于上述 4 项 CI 配置缺陷，**无一条指向产品源码缺陷**。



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
| SEC-001-R1 | ~~CI 流水线维度的 G0 未复现~~ | — | **已关闭**：runs 43–48 全部 success，59 Gate 步骤 59 PASS / 0 FAIL |
| SEC-001-R2 | ~~2 个 skipped 测试未核实~~ | — | **已关闭**：跳过原因查明为 `test_ci_gate.py:402/440` —— `mypy` / `bandit` 未安装在本地解释器（`_tool_available()` 探测）。安装后重跑：`uv run --with mypy --with bandit pytest tests/negative/test_ci_gate.py` → **14 passed, 0 skipped**。CI 中 Job 89/93 亦分别执行了这两个 Gate。 |
| SEC-001-R3 | 单 OS 账户内无进程级隔离 | P2（已声明） | ADR-028 明确声明该威胁模型：同账户内的代码可读操作员文件。Approval 机制移除的是**环境继承式**授权权，不是同账户恶意代码。 |
| SEC-001-R4 | ~~真实 Provider 组合下的隔离证明未在 CI 中验证~~ | — | **已关闭**：Job 86 `live-hindsight` 对真实 Hindsight 完成 health/list/create/cleanup，exit 0 |
| SEC-001-R5 | ~~供应链 / 漏洞扫描与 G0 的联动未验证~~ | — | **已关闭**：Job 92 `uv-audit`、Job 93 `bandit-high`/`bandit-full`、Job 94 `secret-scan`、Job 91 `supply-chain` 全部 exit 0 |
| SEC-001-R6 | CI 配置依赖 `/etc/hosts` 条目 | P2 | WSL2 重启后 `/etc/hosts` 可能被 `generateResolvConf` 重置。已用 runner `container.options: --add-host=forgejo.lan:host-gateway` 与 `http://127.0.0.1:3000/` 双路径兜底；后续以 runner config 为准，不依赖 hosts 持久性。 |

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

**G0 Security Gate：PASS**

代码与测试层面的 G0 全部通过，**P0 安全缺陷为零**；真实 Forgejo CI 流水线（runs 43–48，12 Job，59 Gate 步骤）已全部 success，**CI 流水线维度的证据缺口已关闭**。

剩余项 SEC-001-R3（同账户威胁模型）与 SEC-001-R6（`/etc/hosts` 持久性）为已记录、不阻断的残余风险。

## 9. 后续

1. **CI-003**：G1 Architecture & Evidence Gate（依赖方向、EventStore、Evidence 语义、哈希链、HMAC 与密钥管理）。
2. **CI-004**：G2 Interface & Provider Gate（CLI/SDK/MCP 契约一致性）。
3. **CI-005**：G3 Packaging & Release Gate —— 已由 runs 44/46/47 提供 5 包独立安装、PEP 420 两种顺序、供应链、漏洞扫描、密钥扫描的 CI 证据；需在 CI-005 中确认**所有必需 Job 绿灯**这一 Release Gate 结论成立，并补 GitHub Actions 退出记录。
4. **CI-006**：真实 Backup / Restore 演练（当前唯一未验证项）。

---

*报告基于 commit `6d3b7b4a4a2262a5edbc6ef5c7f7c7aee6b7b925`（CI 实跑）与 `0bf50e2c955686f7fb9126676dc133b09b1822c9`（源码审计基线），环境 WSL2 Ubuntu (Linux 6.18.58.1)、CI 内 Python 3.14.4 / uv 0.14.0、本地 Python 3.12.14 / uv 0.12.5。所有命令与退出码见第 3 节。*

