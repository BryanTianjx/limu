# SAD-001 — MemAssure 系统架构文档

| 属性 | 内容 |
|---|---|
| 文档编号 | SAD-001 |
| 版本 | R1.0 |
| 状态 | Proposed |
| 对应需求 | PRD-001 |
| 架构风格 | Modular Monolith + Ports and Adapters |

## 1. 架构目标

建立一个可扩展、可验证、安全可控的 Agent Memory 工程平台。

架构必须支持：
- 人类通过 CLI/TUI 操作。
- Agent 通过 Skills + MCP 使用能力。
- Agent 宿主通过 Plugin 原生集成。
- 开发者通过 SDK/API 调用。
- Provider 和 Host Adapter 独立扩展。
- 所有入口共享统一领域模型、授权和执行规则。

## 2. 架构原则

1. Unified Core：多入口共享核心用例。
2. Contract First：稳定契约先于适配器实现。
3. Provider Isolation：业务逻辑不依赖具体 Provider SDK。
4. Host Isolation：宿主差异封装在 Host Adapter。
5. Explicit Authorization：副作用操作显式授权。
6. Evidence First：操作结果可验证、可追溯。
7. Customer Controlled：客户控制环境和数据。
8. Progressive Extensibility：先 Hindsight，后多 Provider。
9. No Premature Microservices：首期采用模块化单体。
10. No Forced Database Migration：不强制迁移客户现有数据库。

## 3. 系统上下文

### 3.1 外部参与者

- Operator：工程师或管理员。
- Agent Host：Hermes、Cursor、Codex。
- Agent Runtime：执行 Skills 并调用工具的 Agent。
- Memory Provider：首期 Hindsight。
- Model Provider：被 Hindsight 使用的模型服务。
- Infrastructure：Docker、PostgreSQL、操作系统和文件系统。

### 3.2 系统边界

平台负责：
- 工程操作编排。
- Provider 和 Host 适配。
- 授权与执行控制。
- 验证和证据生成。

平台不负责：
- Agent 自身推理。
- Memory Provider 内部记忆算法。
- 客户模型服务的可用性承诺。
- 未授权的生产环境变更。

## 4. 逻辑架构

### L1 — Experience & Distribution
- CLI / TUI
- Agent Skills
- MCP Server
- Host Plugins
- Python SDK / API

### L2 — Application
- Application Services
- Use Cases
- Workflow Orchestration
- Command Handlers
- Query Handlers

### L3 — Domain & Contracts
- Provider Model
- Environment Model
- Integration Model
- Operation Model
- Authorization Model
- Evidence Model
- Diagnostic Model

### L4 — Execution Runtime
- Preflight
- Plan
- Authorization Enforcement
- Execution
- Verification
- Event Recording
- Secret Access
- Process Management

### L5 — Adapters
- Hindsight Provider Adapter
- Hermes Host Adapter
- Cursor Host Adapter
- Codex Host Adapter
- Docker Adapter
- PostgreSQL Inspection Adapter
- Model Provider Diagnostic Adapter
- Filesystem Adapter

### L6 — Evidence & Reporting
- Evidence Store
- JSON Renderer
- Markdown Renderer
- Redaction
- Report Assembly

## 5. 依赖结构

```text
CLI / MCP / SDK / Plugin
          |
          v
    Application Layer
          |
          v
    Domain Contracts
          ^
          |
    Adapter Implementations

Skills ----> CLI / MCP / Host Instructions
```

约束：
- Domain 不依赖外部 SDK 和具体 Provider。
- Application 只依赖抽象 Port/Contract。
- Adapter 实现 Port。
- MCP、CLI、SDK 和 Plugin 不得复制业务逻辑。
- Skill 只描述任务流程和约束，不承担安全执行。
- Plugin 不得绕过 Application Service。

## 6. 关键组件

### 6.1 Application Core

包含：
- Environment Use Cases。
- Provider Use Cases。
- Agent Integration Use Cases。
- Deployment Use Cases。
- Diagnostics Use Cases。
- Backup/Restore Use Cases。
- Audit/Launch/Reliability Workflows。
- Report Use Cases。

### 6.2 Provider Adapter

Provider Adapter 应实现统一能力契约，包括：
- Identity / Version Discovery。
- Health Inspection。
- Configuration Inspection。
- Bank Operations（按 Provider 能力声明）。
- Diagnostic Operations。
- Capability Declaration。

不得假设所有 Provider 都具有完全相同的 Bank、记忆或管理模型。

### 6.3 Host Adapter

Host Adapter 负责：
- 宿主能力发现。
- Skill 安装和注册（仅限宿主支持的机制）。
- MCP 配置和连接。
- Plugin 安装、升级和卸载。
- 宿主版本兼容性检查。
- Agent 集成验证。

每个宿主必须有独立的兼容性声明。

### 6.4 MCP Adapter

MCP Server 将稳定 Use Case 暴露为 Tools。

建议初始工具：
- inspect_environment
- inspect_provider
- diagnose_provider
- inspect_memory_banks
- validate_agent_connection
- run_memory_e2e_test
- plan_deployment
- apply_deployment
- create_backup
- verify_restore
- generate_audit_report

Tool 设计要求：
- 输入 Schema 明确。
- 输出结构化。
- 错误可分类。
- 操作有副作用时返回授权要求或拒绝原因。
- 不暴露任意 Shell、任意文件读写等无边界工具。

### 6.5 Skill Distribution

Skill 是可独立分发的任务知识包。
- 每个 Skill 有独立目录和 `SKILL.md`。
- 遵循目标 Agent 宿主支持的原生格式。
- 可引用平台 CLI/MCP 工具。
- 明确前置条件、风险、步骤和验收条件。
- 通过宿主兼容性测试。
- 不复制核心业务代码。

### 6.6 Plugin System

内部 Plugin Manifest 描述：
- plugin_id
- name
- version
- host
- host_version_range
- entrypoints
- required_capabilities
- dependencies
- permissions
- distribution_metadata

该 Manifest 是项目内部契约，不意味着所有宿主都支持同一种 Plugin 安装格式。

宿主适配层将内部 Manifest 转换为宿主原生安装与配置机制。

## 7. 统一 Operation 模型

所有有意义的工程操作使用统一 Operation 上下文。

建议字段：
- operation_id
- operation_type
- target
- requested_by
- execution_mode
- preconditions
- authorization_ref
- status
- started_at
- completed_at
- result_ref
- evidence_refs

执行状态与检查结果必须分离。

执行状态示例：
- PENDING
- PLANNED
- AWAITING_AUTHORIZATION
- RUNNING
- SUCCEEDED
- FAILED
- CANCELLED

检查结果：
- PASS
- WARN
- FAIL
- NOT_CHECKED

## 8. 授权与安全架构

### 8.1 执行模式

Read-only：
- 读取状态、配置和诊断信息。
- 默认允许，但仍受文件、网络和凭据访问策略约束。

Plan：
- 计算预期变更。
- 不产生目标环境副作用。

Apply：
- 执行变更。
- 必须获得明确授权。

### 8.2 授权绑定

授权至少绑定：
- 操作类型。
- 目标环境或资源。
- 允许的变更范围。
- 有效时间或一次性执行上下文。
- 请求来源和审批主体。

不得将一次授权解释为对所有未来操作的永久授权。

### 8.3 Secrets

- 通过 Secret Provider 接口访问。
- 不将明文写入配置快照、日志或报告。
- 输出前进行字段级脱敏。
- 不默认上传诊断数据。
- 不将客户凭据传入 Skill 文本或报告。

### 8.4 外部命令

- 使用受控参数构造命令。
- 避免拼接不可信 Shell 字符串。
- 限制可执行文件、工作目录、环境变量和超时。
- 对危险操作进行目标确认和授权。
- 记录执行摘要，不记录敏感参数。

## 9. 证据架构

### 9.1 证据类型

- Environment Evidence。
- Provider Evidence。
- Integration Evidence。
- Execution Evidence。
- Authorization Evidence。
- Backup/Restore Evidence。
- Validation Evidence。

### 9.2 证据要求

每条证据应具备：
- evidence_id
- operation_id
- evidence_type
- timestamp
- subject
- status
- sanitized_payload
- source/version metadata
- integrity metadata（若启用）

### 9.3 报告

首期：
- JSON 作为机器可读事实源。
- Markdown 作为人类可读交付物。

统一检查结果：
- PASS
- WARN
- FAIL
- NOT_CHECKED

报告必须包含未检查项目和残余风险。

## 10. 存储架构

首期不引入独立业务数据库。

建议：
- 用户配置：文件系统。
- 执行事件：JSONL。
- 证据：结构化 JSON 文件或受控目录。
- 报告：JSON / Markdown。
- Provider 数据：由 Provider 自身管理。
- Secrets：操作系统凭据存储或用户配置的 Secret Provider。

需定义：
- 文件权限。
- 原子写入。
- 并发写入策略。
- 保留与清理策略。
- 备份策略。
- 数据格式版本。

若后续需要并发任务查询、团队协作或强事务审计，再评估嵌入式或外部数据库。

## 11. 技术架构

### 11.1 候选技术栈

- Rust：候选用于核心执行、安全和稳定契约。
- Python：候选用于 Provider、MCP、SDK、集成和报告。
- JSON Schema：跨语言契约。
- JSONL：首期执行事件记录。
- Markdown：报告和文档。

Rust/Python 边界尚需 PoC 验证，不应在代码审计前承诺全面重写。

### 11.2 发布形态

- CLI 可执行程序或 Python 包入口。
- 本地 MCP Server 进程。
- Skills 独立目录/包。
- Host Plugin 独立分发包。
- Python SDK 包。

各分发物应有独立版本和兼容性声明。

## 12. 目标仓库结构

```text
memassure/                                  # 仓库根（本目录）
├── core/                                   # memassure-core 分发物
│   └── src/memassure/core/
│       ├── domain/                         # L3 领域模型
│       ├── contracts/                      # L3 Port 契约（Provider / Host / Store）
│       ├── application/                    # L2 Use Cases（跨入口共享的唯一业务内核）
│       ├── execution/                      # L4 执行运行时
│       ├── authorization/                  # L4 授权 Grant 生命周期
│       ├── policy/                         # L4 统一安全策略
│       └── evidence/                       # L4/L6 证据存储与脱敏
├── apps/
│   ├── cli/                                # memassure-cli 分发物（唯一 console script: memassure）
│   │   └── src/memassure/apps/cli/
│   └── tui/                                # R6 预留，不预建空模块
├── providers/
│   └── hindsight/                          # memassure-provider-hindsight 分发物
│       └── src/memassure/providers/hindsight/
├── integrations/
│   ├── hermes/
│   ├── cursor/
│   └── codex/
├── interfaces/
│   ├── mcp-server/                         # memassure-mcp 分发物
│   ├── sdk-python/                         # memassure 分发物（Python SDK 入口）
│   └── api/
├── skills/                                 # 宿主原生 SKILL.md 格式
├── plugins/
├── workflows/
├── deploy/
├── tests/
└── docs/
```

**R1.1 修订（2026-12-14，仓库根与分发形态定案）**

- 仓库根固定为 `memassure/`（不再使用 `memops-foundry` 名称）。
- 采用 **PEP 420 隐式命名空间包**：各分发物的 `src/` 下只放 `memassure/<sub>/<pkg>/`，
  `memassure/`、`memassure/apps/`、`memassure/providers/` 目录**不放 `__init__.py`**。
- 分发物（各自独立 SemVer，见 ADR-017 / ADR-021）：
  | 分发物 | 目录 | 提供 |
  |---|---|---|
  | `memassure-core` | `core/` | Domain / Contracts / Application / Execution / Authorization / Policy / Evidence |
  | `memassure-cli` | `apps/cli/` | `memassure` console script（ADR-008） |
  | `memassure-provider-hindsight` | `providers/hindsight/` | Hindsight Provider Adapter（ADR-003） |
  | `memassure-mcp` | `interfaces/mcp-server/` | MCP Server（ADR-013） |
  | `memassure` | `interfaces/sdk-python/` | Python SDK / Application API（ADR-011） |
  | `memassure-skills` | `skills/` | Skills 集合（ADR-012） |
  | `memassure-plugin-<host>` | `plugins/<host>/` | Host Plugin（ADR-014） |
- 首期 **Python 单语言实现**：ADR-007 的 Rust 核心保持 Proposed，不在 R1 落地；
  Rust 边界待 PoC 后另立 ADR 修订。

目录是逻辑目标结构。不得为了填满目录而提前创建空模块；最终物理布局可根据语言生态和构建工具调整。

## 13. 关键质量属性与验证

| 质量属性 | 验证方式 |
|---|---|
| 安全性 | 未授权 Apply 负向测试、脱敏测试 |
| 一致性 | CLI/MCP/SDK 同一 Use Case 一致性测试 |
| 可扩展性 | 新 Provider Adapter 契约测试 |
| 可维护性 | Domain 不依赖 Adapter 的静态检查/测试 |
| 可恢复性 | 隔离环境恢复演练 |
| 可移植性 | 明确 OS/版本矩阵的 CI 和实测 |
| 可审计性 | Operation 与 Evidence 关联完整性测试 |
| 兼容性 | Host/Provider 版本组合测试 |

## 14. 部署与信任边界

首期以本地执行和客户自主管理环境为主。

信任边界：
1. Agent Host 与平台接口之间。
2. Application Core 与 Adapter 之间。
3. 平台与客户环境之间。
4. 平台与 Model Provider 之间。
5. 普通日志与敏感凭据之间。

远程 MCP、集中式控制面和多租户服务需要独立威胁建模，不纳入首期默认部署模型。

## 15. 演进路线

- R1：Core Contracts、Operation、Authorization、CLI。
- R2：Hindsight Adapter、Diagnostics、Deployment。
- R3：Hermes Integration、Skills、MCP、Python SDK。
- R4：Reliability、Backup/Restore、Evidence。
- R5：Hermes Plugin 完整交付，随后评估 Cursor/Codex。
- R6：TUI、更多 Provider 和其他产品扩展。

## 16. 未决架构问题

1. Rust/Python 具体边界及 IPC/FFI/子进程通信方式。
2. ~~Plugin Manifest 与宿主原生格式映射。~~ **已有设计草案**（2026-12-20）：`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`（Proposed）给出内部 Manifest 契约、宿主原生映射表、三层权限模型与生命周期；仍待评审签署，且未验证宿主侧运行时行为。
3. 事件和证据的保留、完整性与清理策略。
4. MCP 本地运行的权限与网络策略。
5. CLI、MCP、SDK 的错误码和契约版本策略。
6. Hindsight 支持版本和部署拓扑矩阵。
7. 并发 Operation 的锁和冲突处理策略。

# SAD-001 R1.1 修订附录 — CLI、授权、多入口与证据架构

> 本附录补充 R1.0；状态：Proposed。R1.0 正文作为历史基线保留。

## A. 统一调用拓扑

```text
CLI Adapter ─────────┐
Python SDK Adapter ──┤
MCP Adapter ─────────┼──> Application API / Use Cases
Host Plugin Adapter ─┘             |
                                   v
                      Policy + Authorization
                                   |
                                   v
                       Operation Orchestrator
                                   |
                   +---------------+---------------+
                   |                               |
                   v                               v
            Provider Adapters               Evidence Store
```

- 所有入口必须共享 Application Use Cases。
- MCP、CLI 和 Plugin 是适配器，不是业务内核。
- 同进程 Plugin 可调用受支持 Application API；跨进程 Plugin 可通过本地 MCP/CLI 调用。
- 任何调用路径都不得绕过授权、Operation 和 Evidence 策略。

## B. 三层状态模型

### B.1 Operation Status

建议枚举：`PENDING`、`PLANNED`、`AWAITING_AUTHORIZATION`、`RUNNING`、`SUCCEEDED`、`FAILED`、`CANCELLED`。

### B.2 Check Result

固定枚举：`PASS`、`WARN`、`FAIL`、`NOT_CHECKED`。未知枚举值必须 Schema 校验失败。

### B.3 CLI Exit Code

由 Operation 终态和 Check Result 聚合得到，不与其共用字段。详细映射由 ADR-018 固定。

## C. 授权生命周期

```text
Plan Created
    |
    v
Authorization Requested
    |
    v
Trusted Approval
    |
    v
Grant Issued
    |
    v
Grant Validated (target + scope + plan_digest + expiry)
    |
    v
Apply Execution
    |
    v
Grant Consumed / Audit Evidence
```

Grant 必须防止目标替换、计划篡改、范围扩大、过期使用和重放。授权验证在 Application 执行边界进行，而不是只在 CLI 参数层进行。

## D. E2E Sandbox 与 Restore Isolation

- E2E 目标默认是专用测试 Bank 或已验证隔离命名空间。
- 使用合成数据和唯一测试标识。
- 生命周期包含创建、写入、召回验证、清理和清理确认。
- 清理失败必须留下 Evidence，并使整体结果至少 WARN；若存在污染风险或隔离失效则 FAIL。
- Restore Test 必须使用隔离资源，不得覆盖生产目标。
- 无法证明隔离时，操作必须拒绝或降级为只读预检。

## E. CLI Output Contract

- Canonical 参数：`--output json`。
- stdout：纯机器结果。
- stderr：进度、诊断和交互提示。
- JSON 必须携带 schema version。
- strict redaction 默认开启；不可输出密钥类数据。
- Usage Error 与 Operation Result Error 分开分类。

## F. 组件版本和兼容矩阵

每个组件独立记录自身 SemVer；对外契约单独版本化。兼容矩阵至少区分：

- `Declared`：组件声明支持。
- `Tested`：有对应版本组合和测试证据。
- `Unsupported`：明确不支持。
- `Not Checked`：尚未验证。

不得将声明范围自动转成测试通过范围。Contract Major 不兼容必须拒绝或显式执行受控迁移。

## G. Evidence 与报告版本指纹

建议 Evidence/Report 记录：
- Engine/CLI/SDK 版本（适用时）。
- Contract Schema Version。
- Provider Adapter 和 Provider Server 版本。
- 镜像 Digest（若可获取）。
- Host、MCP、Plugin 版本（适用时）。
- OS、Docker、部署拓扑。
- Operation ID、测试时间、Evidence ID。
- 兼容性状态和未检查字段。

## H. 文件存储与并发

- 项目级 `.memassure/`、用户级配置、系统级 `/var/lib/memassure/` 和临时目录必须分离。
- 明确权限、原子写入、锁策略、保留期限和清理策略。
- JSONL 事件写入必须支持并发安全；Evidence 不得因临时目录清理而丢失。
- 默认不引入独立业务数据库；改变此决策必须单独 ADR。

## I. 架构验证要求

1. 对同一 Use Case，通过 CLI、SDK、MCP、Plugin 执行，验证结果契约一致。
2. 验证未授权 Apply 在所有入口均被拒绝。
3. 验证 Plan Digest 变更、目标替换、授权过期和重放均被拒绝。
4. 验证 E2E 测试数据不会进入生产 Bank。
5. 验证 Evidence 严格脱敏和并发写入完整性。
6. 验证报告版本指纹能区分声明兼容与实测兼容。
