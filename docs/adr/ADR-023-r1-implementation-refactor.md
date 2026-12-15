# ADR-023 — R1 Implementation Refactor: Repository Root, Packaging and Language

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-001 / MA-005 / MA-008
- **关联任务**：R11-T01 / R11-T05 / R11-T08
- **前置**：ADR-007（Rust + Python 策略）

## Context

HindsightDeploy（`BryanTianjx/HindsightDeploy`）是一个成熟的、已上线的 Python 部署与运维工具包：
11,089 行 Python（32 个模块）、24 个 CLI 命令、10 个测试文件、2 种 Compose 部署模式、备份/恢复闭环、
脱敏、授权、审计、证据、交付报告。它已经解决了 R1.1 审计中大量问题域，但它的架构是
**单包 + CLI 直接调用 ops 模块**的形态，不满足 SAD-001 的分层契约：

| 现状 | 违反 |
|---|---|
| `cli.py` / `delivery_cli.py` 直接 import `ops/*` 业务模块并打印结果 | SAD §5「CLI 不得复制业务逻辑」；ADR-015 共享 Use Case |
| 无统一 Operation 上下文，无 `operation_id` | ADR-004 / FR-SEC-001 |
| Check 只有布尔 `ok`，无 PASS/WARN/FAIL/NOT_CHECKED | ADR-006 / FR-EVD-003 / NEG-010..013 |
| 退出码由 `raise typer.Exit(code=1)` 零散决定 | ADR-018 / NEG-010..011 |
| 授权是「operation + target + impact」三元组，无 plan digest / 过期 / 防重放 | ADR-019 / NEG-005..008 |
| 脱敏无级别，strict 非默认 | PRD-001 §C.5 / NEG-045 |
| `--json` 与 `--output json` 并存；进度输出混在 stdout | ADR-018 / NEG-044 |
| 无 Compatibility Matrix（Declared/Tested/Unsupported/Not Checked） | ADR-022 / NEG-028..030 |
| Provider 逻辑直接写在 `memory/` 与 `ops/` 中，无 Port 契约 | ADR-003 / SAD §5 |
| 配置目录 `~/.hindsight/` 与「项目级 / 用户级 / 系统级 / 临时」未分离 | SAD §H / ADR-010 / NEG-034..037 |

R1.1 审计的裁决是 **Conditional Accept**，P0 整改（R11-T01..T05）未完成前不得 Accepted。
因此重构必须同时完成「结构分层」与「P0 语义补齐」两件事。

同时需要处理三个实现层面的未决项：

1. **仓库根与包名**：ADR-021 给出候选命名层次，但未确定工程仓库名；R1.1 文档中 `memops-foundry`
   与产品品牌 `MemAssure` 不一致，存在品牌漂移风险（NEG-040/041）。
2. **Rust/Python 边界**：ADR-007 提出 Rust + Python 混合，但未做 PoC。SAD §16 未决问题 1 明确
   「Rust/Python 具体边界及 IPC/FFI/子进程通信方式」未决，且「不应在代码审计前承诺全面重写」。
3. **多分发物打包**：ADR-017 要求组件版本独立，ADR-021 要求各生态唯一 canonical package name。
   SAD §12 的目标结构跨越 `core/` `apps/` `providers/` `interfaces/` 多个目录，
   需要验证 PEP 420 命名空间包能否在单仓库内承载多个独立分发物。

## Decision

### 1. 仓库根固定为 `memassure/`

- 工程仓库名 = 产品品牌 = `memassure`。不再使用 `memops-foundry`。
- 中文名「忆验」保持候选状态（商标核验前不作为 Final）。

### 2. 首期单语言：Python 实现完整 Core

- ADR-007 的 Rust Core 保持 **Proposed**，**不在 R1 落地**。
- R1 的 `memassure-core` 用 Python 实现完整 Domain / Contracts / Application /
  Execution / Authorization / Policy / Evidence。
- ADR-007 需要修订：R1 阶段 Rust 候选范围收窄为「仅在需要时对 Execution / Authorization
  的性能或内存安全敏感路径做 PoC」，不得成为 R1 的落地前提。
- 理由：现有 11,089 行 Python 代码是已验证资产；SAD §16 未决问题 1 与 ADR-007 的
  「不应在代码审计前承诺全面重写」共同要求先有可运行的证据边界，再决定是否引入 Rust。

### 3. 分层必须体现在 Import 方向上，而不是目录名

SAD §5 的依赖约束是**架构测试可验证**的，不是纸面约定。落地为可执行规则：

```text
memassure.core.domain        ← 不 import 任何 memassure.* 其他层
memassure.core.contracts     ← 只依赖 domain
memassure.core.application    ← 只依赖 domain + contracts（+ authorization/policy/evidence 的接口）
memassure.core.execution     ← 只依赖 domain + contracts
memassure.core.authorization ← 只依赖 domain + contracts
memassure.core.policy        ← 只依赖 domain + contracts
memassure.core.evidence      ← 只依赖 domain + contracts
memassure.providers.*        ← 只依赖 contracts（实现 Port）
memassure.apps.cli           ← 只依赖 application（+ 渲染层）
```

由 `tests/architecture/test_layer_dependencies.py` 自动断言，违反即测试失败（NEG-019 / NEG-020 / NEG-023）。

### 4. PEP 420 命名空间包 + 多独立分发物

- 各分发物 `src/` 下只放 `memassure/<sub>/<pkg>/`；`memassure/`、`memassure/apps/`、
  `memassure/providers/` 目录**不放 `__init__.py`**（隐式命名空间包）。
- 每个分发物独立 `pyproject.toml`、独立 SemVer、独立构建后端声明：
  `memassure-core` / `memassure-cli` / `memassure-provider-hindsight` /
  `memassure-mcp` / `memassure`（SDK）。
- 仓库根 `pyproject.toml` 为 uv workspace 根，只负责依赖解析与 `tool.uv.sources`。
- 唯一 console script：`memassure` → `memassure.apps.cli:main`。
- 已实测：PEP 420 命名空间下多分发物可同时 editable 安装并正确 import（见
  `docs/architecture/PACKAGING-NOTE.md`）。

### 5. HindsightDeploy 代码按「域」而非「文件」迁移

原仓库按技术关注点组织（`ops/`, `memory/`, `clients/`）。重构后按 SAD §4 的逻辑分层组织：

| 原模块 | 迁移目标 |
|---|---|
| `ops/redaction.py` | `core.evidence.redaction`（升级为分级脱敏，strict 默认） |
| `ops/evidence.py` | `core.evidence.store`（保留 hash 链） |
| `ops/authorization.py` | `core.authorization`（升级为 Grant 生命周期 + plan digest + 防重放） |
| `ops/health.py` | `providers.hindsight.diagnostics` + `core.application.health` |
| `ops/backup.py` / `ops/restore.py` | `providers.hindsight.backup` + `core.application.backup` |
| `memory/api_client.py` | `providers.hindsight.client`（实现 `contracts.provider.ProviderPort`） |
| `memory/lifecycle.py` | `core.application.banks` + `providers.hindsight.banks` |
| `memory/governance.py` | `core.policy.governance` |
| `memory/agent_loop.py` | `core.application.e2e` + `providers.hindsight.e2e` |
| `clients/adapters.py` / `clients/validation.py` | `core.application.integration` + `integrations/<host>/` |
| `ops/report.py` / `ops/acceptance.py` / `ops/workflows.py` | `core.application.report` + `core.application.workflow` |
| `ops/database.py` / `ops/provider_errors.py` / `ops/metrics.py` / `ops/audit.py` | `core.application.*` / `providers.hindsight.*` |
| `cli.py` / `delivery_cli.py` / `memory_cli.py` | `apps/cli/`（仅解析参数 + 调用 Use Case + 渲染） |

### 6. 新增的 P0 语义契约（R1.1 审计直接要求）

| 契约 | 位置 | 满足的 NEG |
|---|---|---|
| `OperationContext`（operation_id / mode / target / status） | `core.domain.operation` | NEG-010..013 |
| `CheckResult` 固定枚举 PASS/WARN/FAIL/NOT_CHECKED | `core.domain.check` | NEG-010..013, NEG-047 |
| `exit_code` 由状态聚合，不与 Check 混用 | `core.domain.check.aggregate_exit_code` | NEG-010..011 |
| `AuthorizationGrant`（plan_digest / expiry / max_uses / approver / source） | `core.authorization` | NEG-005..009 |
| `--output json` 唯一机器输出参数；stdout/stderr 分离 | `apps/cli` | NEG-044..046 |
| strict 脱敏为默认且不可降级 | `core.evidence.redaction` | NEG-045, NEG-033 |
| `CompatibilityMatrix`（Declared/Tested/Unsupported/Not Checked） | `core.domain.compatibility` | NEG-028..030 |
| 版本指纹 `VersionFingerprint` | `core.domain.compatibility` | NEG-031..032 |
| E2E 隔离目标 + 合成数据 + 清理证据 | `core.application.e2e` | NEG-014..017 |
| 多入口共享 Use Case（CLI/MCP/SDK/Plugin 一致性） | `core.application` | NEG-018..021 |

## Negative Acceptance Tests

- `memassure.core.domain` import 任一上层或 adapter → 架构测试失败。
- `memassure.apps.cli` 直接 import `memassure.providers.*` → 架构测试失败（业务逻辑不得在 CLI）。
- CLI 同名参数 `--json` 与 `--output json` 并存 → 发布检查失败。
- Operation=SUCCEEDED 且含 Check=FAIL → 退出码必须非 0。
- 含 WARN/NOT_CHECKED 且无 FAIL → 退出码必须为 2。
- 未知 CheckResult 枚举 → Schema 校验失败，不得默认 PASS。
- Plan digest 变化 / Target 不匹配 / Grant 过期 / Grant 已消费 → Apply 必须拒绝。
- strict 模式下输出含 API Key / Bearer Token / 数据库密码 → 脱敏测试失败。
- 兼容性仅声明未实测 → 不得标记为 Tested。
- 分发物缺少独立 `pyproject.toml` 或版本 → 发布检查失败。

## Consequences

- 现有 HindsightDeploy 的 `hindsight-deploy` / `hindsight-memory` CLI 入口在 R1 中**保留为兼容层**，
  内部改为调用同一 Application Use Case，保证现有运维自动化不被破坏。
- 迁移期允许新旧包并存于同一环境（不同分发物名），但**不允许**新旧包在同一进程内同时加载同一逻辑。
- ADR-007 需按本 ADR §2 修订；修订前 ADR-007 保持 Proposed。
- 本 ADR 不改变任何 ADR 的 Accepted 状态：所有 ADR 仍为 Proposed，需架构评审后逐项裁决。
