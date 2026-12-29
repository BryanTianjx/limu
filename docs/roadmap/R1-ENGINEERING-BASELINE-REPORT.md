# R1 工程基线审计报告（R1-01 ~ R1-08）

- **审计对象**：`/home/bryan/limu`
- **冻结基线 SHA**：`54103bfd384a8127f5028d45efbafe06fb71025b`（`main` 分支，较远端 `origin/main` 与 `forgejo/main` 基线 `c329830` 领先 1 个本地整改提交）
- **审计日期**：2026-12-29
- **工作约束**：本阶段只审计与取证，不修改产品代码

---

## 1. R1-01 — 冻结基线、依赖版本与运行环境

### 1.1 代码与发行包版本基线

| 维度 | 实测值 | 来源 |
|---|---|---|
| Git HEAD | `54103bfd384a8127f5028d45efbafe06fb71025b` | `git rev-parse HEAD` |
| 工作区状态 | `nothing to commit, working tree clean`（仅本地 `.venv/`） | `git status --ignored --short` |
| `limu-workspace` | `0.1.0`（`requires-python = ">=3.12"`） | `pyproject.toml` |
| `limu-core` | `0.1.0`（依赖 `httpx>=0.27`；契约版本 `1.0`） | `core/pyproject.toml`、`version.py` |
| `limu-cli` | `0.1.0`（依赖 `limu-core>=0.1,<0.2`, `typer>=0.12`, `click>=8.1`） | `apps/cli/pyproject.toml` |
| `limu-provider-hindsight` | `0.1.0`（依赖 `limu-core>=0.1,<0.2`, `httpx>=0.27`, `pyyaml>=6.0`, `jsonschema>=4.20`） | `providers/hindsight/pyproject.toml` |
| `LIMU`（Python SDK） | `0.1.0`（依赖 `limu-core>=0.1,<0.2`） | `interfaces/sdk-python/pyproject.toml` |
| `LIMU-MCP` | `0.1.0`（依赖 `limu-core>=0.1,<0.2`, `limu>=0.1,<0.2`） | `interfaces/mcp-server/pyproject.toml` |
| 依赖锁文件 | 存在 `uv.lock` | 仓库根目录 |

### 1.2 运行环境实测状态

| 组件 | 实测结果 | 对后续阶段的影响 |
|---|---|---|
| 宿主机 Python / uv | `Python 3.14.4` / `uv 0.14.0`（`.venv` 为 CPython `3.12.14`） | 本地单元与架构测试可运行 |
| Docker Engine | `/usr/bin/docker` 存在，但 `/var/run/docker.sock` 不可达（未运行） | 阻塞 live Hindsight 容器部署与恢复演练 |
| Hindsight API | `http://127.0.0.1:8888/health` 连接拒绝（未运行） | 阻塞 R2/R4/R5 真实端到端验证 |
| 宿主配置目录 | `~/.hermes`、`~/.codex`、`~/.cursor` 均不存在 | 阻塞 R4 三工具本机实测，仅能做代码与模拟检查 |
| Forgejo 内网 | `ssh://git@forgejo.lan:2223` 不可达 | 阻塞 R1-07 远端 CI 证据拉取 |
| 静态分析工具 | `ruff` 已安装；`mypy`、`bandit` 未安装；外网 PyPI 不可达 | 导致 `test_ci_gate.py` 跳过 2 项及离线构建测试受限 |

---

## 2. R1-02 — MCP `grant_id`、`operation_id` 授权契约复核

对 [`interfaces/mcp-server/src/limu/mcp/__init__.py`](../../interfaces/mcp-server/src/limu/mcp/__init__.py) 与 [`interfaces/mcp-server/src/limu/mcp/server.py`](../../interfaces/mcp-server/src/limu/mcp/server.py) 的逐工具核查结果：

| MCP 工具 | `side_effecting` / `requires_grant` | Schema `properties` | Schema `required` | 真实状态与差距 |
|---|---|---|---|---|
| `run_memory_e2e_test` | `True` / `True` | `bank_id`, `host`, `write_probe`, `cleanup`, `grant_id`, `operation_id` | `["bank_id"]` | **存在未收敛冲突**：`REV-013-F02` 要求将 `grant_id`、`operation_id` 设为 Schema 必填；但当前刻意保持可选，因为 `NEG-018`（`test_an_unauthorized_mcp_apply_is_refused`）与 `test_all_entry_points_refuse_the_same_unauthorized_operation` 依赖不传 `grant_id` 进入执行层返回 `refused=True, exit_code=3`。 |
| `apply_deployment` | `True` / `True` | `grant_id`, `operation_id` | `["grant_id"]` | `operation_id` 为可选（缺失时由 `grant_operation_id` 从 store 反查绑定）。 |
| `create_backup` | `True` / `True` | `label`, `grant_id` | `["grant_id"]` | Schema 未声明 `operation_id` 字段（当前完全依赖服务端反查绑定）。 |
| `verify_restore` | `True` / `True` | `target`, `grant_id` | `["target", "grant_id"]` | Schema 未声明 `operation_id` 字段（当前完全依赖服务端反查绑定）。 |

**结论（R1-02 已裁决并闭环，2026-12-29）**：
- 裁决保持 `run_memory_e2e_test` 的 `required: ["bank_id"]` 边界，以保证 `NEG-018` / `NEG-021` 跨入口一致在执行门禁返回 `refused=True, exit_code=3`（且从不触达 Provider）；
- 为 `create_backup`、`verify_restore` 补齐 `operation_id` 参数与 MCP Schema，并修复 `grant_guard` 传入 `principal_id` 及 `StdioServer.handle()` JSON-RPC 信封包装；
- 已由 `tests/negative/test_r1_mcp_authorization.py` 完成全工具注解与契约核验。

---

## 3. R1-03 — 授权边界与负向测试盘点

| 测试场景 | 已有覆盖位置 | 覆盖充分性 | 缺口 |
|---|---|---|---|
| 未授权调用（缺 grant） | `test_p0_contract.py`、`test_entrypoint_consistency.py`、`test_grant_claims.py` | **充分**（覆盖 CLI/SDK/MCP） | — |
| 过期授权（`EXPIRED`） | `test_grant_claims.py`、`test_rev007_f04_f05_f06.py` | **Core 层充分** | 缺少通过 `LIMUMCPServer.call_tool` 触发过期 grant 的端到端断言 |
| 授权重放 / 并发抢占 | `test_grant_claims.py`、`test_grant_retry.py`、`test_f07_proof_replay.py` | **Core/并发层充分** | 缺少通过 MCP 入口连续两次调用同一 single-use grant 的负向测试 |
| 职责分离与越权（self-approve / approver-execute / forged pipeline / trust-root） | `test_auth_trust_boundary.py`、`test_principal_trust_boundary.py`、`test_guard_pipeline_tampering.py`、`test_m108_trust_root_redirection.py`、`core/authorization/store.py` | **Core 层充分** | MCP/SDK 入口对“请求者与批准者同主体”及“批准者充当执行者”的直接集成负向测试可进一步补强 |
| 跨进程常驻服务状态同步 | `test_review_remediations.py` | **已覆盖** | — |

---

## 4. R1-04 — 五个发行包独立构建、安装与导入验证

### 4.1 离线实测（2026-12-29，使用 `uv --offline` 与本地缓存）

| 发行包 | `uv build --offline` | Wheel 仅含自身子包 | 独立 venv 安装与导入 | 备注 |
|---|---|---|---|---|
| `limu-core` | PASS | PASS（`['core']`） | PASS | 依赖解析 8 个包 |
| `limu-cli` | PASS | PASS（`['apps']`） | PASS | — |
| `limu-provider-hindsight` | PASS | PASS（`['providers']`） | PASS | 导入通过；运行时定位 Compose 文件需 `LIMU_DEPLOY_DIR`（`deploy/` 未打入 wheel） |
| `LIMU` | PASS | PASS（`['sdk']`） | PASS | — |
| `LIMU-MCP` | PASS | PASS（`['mcp']`） | PASS | — |
| PEP 420 双顺序安装 | — | — | PASS（`forward` 与 `reverse` 均为 `limu.__file__ is None`） | — |

### 4.2 自动化测试差距

* `uv run pytest tests/negative/test_package_matrix.py` 在当前无外网环境下 **4 项失败**（`test_neg_pkg_001_*`、`test_neg_pkg_004_*`、`test_neg_pkg_005_*`），原因是测试脚本直接调用不带 `--offline` 的 `uv build` 与 `uv pip install --no-cache`，尝试连接 PyPI 获取 `setuptools>=68`。

---

## 5. R1-05 — 全量测试、静态检查与架构测试实测

| 检查命令 | 实测结果 | 备注 |
|---|---|---|
| `uv run pytest -q`（全量） | **712 passed, 2 skipped, 4 failed** | 4 failed 全部来自 `test_package_matrix.py` 离线 PyPI 连接被拒；2 skipped 为 `test_ci_gate.py`（环境缺 `mypy` 与 `bandit`） |
| `uv run pytest --ignore=tests/negative/test_package_matrix.py -q` | **708 passed, 2 skipped** | 包含全部架构、负向、契约、入口一致性与整改回归测试 |
| `uv run ruff check .` | **PASS** | `All checks passed!` |
| `uv run pytest tests/architecture -q` | **PASS** | 包含在全量通过用例中，AST 静态+动态依赖矩阵无违规 |
| `bash ci/secret_scan.sh` & `bash ci/workflow_policy_check.sh` | **PASS** | 均正常通过 |
| `uv run --with mypy ...` / `bandit` | **NOT_CHECKED（环境缺失）** | 当前离线环境未安装 `mypy` 与 `bandit`，无法宣称静态类型与 SAST 门禁已在本机重验 |

---

## 6. R1-06 — Finding Register、REV-013 与 Evidence 一致性核对

1. **基线版本不一致**：`docs/audits/REV-013/` 下文档仍锚定 `de692e6`（`2026-12-26`），尚未包含其后提交（`5ede914`、`cd885b7`、`c329830`、`54103bf`）的增量核验。
2. **F02 状态冲突**：`docs/audits/REV-013/05-phase5-final-acceptance.md` 与 `08-production-acceptance-report.md` 将 P3-06（MCP Schema / F02）列为已验证通过，但源码 `run_memory_e2e_test` 的 `required` 仍只有 `["bank_id"]`。
3. **发布证据缺失**：`ci-evidence/` 已被工作区清理（且清理前 `gate-manifest.json` 仅为 `de692e6` 的 `subset` 模式，仅覆盖 `security` 部分项与 `release_packaging`，`architecture`/`provider_contract`/`package_matrix`/`backup_restore` 均为 `NOT_CHECKED`）。当前 `54103bf` 上没有完整的 `ci/release_gate.sh` 产物。
4. **Roadmap 台账状态**：`LIMU-M1-use-case-runtime-matrix.md` 中 `M1-01`/`M1-08` 已实装，而 `M1-02`/`M1-03`/`M1-05`/`M1-06`/`M1-07` 仍为立项未实现；`LIMU-R1.1` 多数 `NEG-*` 已实装但文档仍标 `Proposed`。

---

## 7. R1-07 — Forgejo CI 与关键质量门禁核查

* **`.forgejo/workflows/`（7 个工作流）**：均已包含 F05 治理注释与门禁脚本调用（`ci-release-check` 调用 `ci/release_check.sh`，`ci-release-gate` 调用 `ci/release_gate.sh`，且 `ci/workflow_policy_check.sh` 验证无 `continue-on-error: true` 与 `pull_request_target`）。
* **阻塞情况**：`forgejo.lan:2223` 在当前环境不可达，**无法获取 Forgejo Runner 对 `c329830` 或 `54103bf` 的实际执行日志与产物清单**。

---

## 8. 遗留风险清单（R1-08 交付物）

| 编号 | 级别 | 风险描述 | 关联项 | 建议处置（进入 R2/R3 前） |
|---|---|---|---|---|
| **RISK-R1-01** | **P0** | MCP `run_memory_e2e_test` 的 `F02` vs `NEG-018` 边界及 `create_backup`/`verify_restore` `operation_id` 字段 | R1-02 / R1-03 | **已关闭（2026-12-29）**：已明确裁决边界、补齐 Schema/透传、修复 `StdioServer` 信封与 `grant_guard` `claimed_by`，并补充 `test_r1_mcp_authorization.py` |
| **RISK-R1-02** | **P0** | `mypy` 与 `bandit` 在本机未运行（2 skipped），`test_package_matrix.py` 在离线环境失败 4 项 | R1-04 / R1-05 | 在完整环境补跑 `mypy`、`bandit` 及完整 `ci/release_gate.sh`，并将 `gate-manifest.json` 绑定 `HEAD` |
| **RISK-R1-03** | **P1** | `limu-provider-hindsight` wheel 未包含 `deploy/` 与 `memory-bank/` 资产，脱离源码仓库安装需显式设置 `LIMU_DEPLOY_DIR`（而 `banks.py` 仍依赖 `parents[6]` 查找 `memory-bank/`） | R1-04 / R2 | 在 R2 盘点中一并解决 `banks.py` 与 `settings.py` 的独立安装路径问题 |
| **RISK-R1-04** | **P1** | `REV-013` 结论与当前真实代码/证据状态存在漂移（`F02` 状态、`ci-evidence` 覆盖度、`54103bf` 新改动） | R1-06 | **已关闭（2026-12-29）**：已同步 `REV-013/03`、`05`、`08` 与路线图基线说明 |
| **RISK-R1-05** | **P1** | `forgejo.lan`、Docker daemon、Hindsight 服务及三工具本机配置均不可达 | R1-07 / R2 / R4 | 需在接入内网 Forgejo 与部署好 Docker/Hindsight 的宿主机上完成 CI 取证与 live 验收 |
| **RISK-R1-06** | **P2** | `LIMU-M1` 中 `M1-02`（16 Use Case 运行时矩阵）、`M1-03`（核心组合根工厂）、`M1-05`（`operations.py` 死代码清理）仍未落地 | R1-05 / R2 | 按优先级纳入 R1 收尾或 R2 前置重构，防止接口继续漂移 |

---

## 9. R1 阶段门禁结论与下一步建议

* **R1 门禁判定**：**有条件未通过（Conditional Hold）** — 核心安全/架构/单元测试在本地表现扎实（非联网用例 `708/708` 通过、`ruff` 0 错），但因存在 `RISK-R1-01`（R1-02 MCP 契约冲突）、`RISK-R1-02`（`mypy`/`bandit`/离线构建缺口）及 `RISK-R1-05`（Forgejo 不可达），尚不能宣称 R1 完全关闭。
* **下一步建议**：
  1. 先对 `RISK-R1-01`（`R1-02` MCP Schema 契约冲突）做出设计裁决并补齐 MCP 越权/过期/重放负向测试（`R1-03`）；
  2. 在有工具链与 Forgejo 权限的环境补跑 `mypy`、`bandit`、`ci/release_gate.sh` 与 Forgejo CI（`R1-04`/`R1-05`/`R1-07`）并更新台账（`R1-06`）；
  3. 或在确认上述 R1 非阻断范围后，按路线图进入 **任务 2（R2：盘点 Hindsight Provider 与五个包的能力矩阵）**。
