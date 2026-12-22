# Brand: LIMU (formerly LIMU) — 迁移中


# PRD-001 — LIMU 产品需求文档

| 属性 | 内容 |
|---|---|
| 文档编号 | PRD-001 |
| 版本 | R1.0 |
| 状态 | Proposed |
| 产品 | LIMU（工程项目名暂定） |
| 产品品牌 | 待定 |
| 产品类别 | Agent Memory Engineering Platform |

## 1. 概述

### 1.1 产品愿景

为 AI Agent 和工程团队提供专业的 Agent Memory 工程能力，使记忆基础设施的部署、集成、诊断、验证、运维和交付具备标准化、自动化、可审计和可复现能力。

### 1.2 产品使命

降低 Agent Memory 基础设施的实施与运维成本，帮助开发者和工程团队建立可靠、可验证、可维护的长期记忆系统。

### 1.3 产品定位

LIMU (原 LIMU) 是面向 Agent Memory 的专业工程平台，位于 Agent 应用与 Memory Infrastructure 之间，提供工程控制、集成验证和可靠性交付能力。

产品不实现新的 Agent Framework、Memory Database 或记忆检索算法，也不要求代理 Agent 的日常记忆读写流量。

## 2. 用户与使用场景

### 2.1 目标用户

| 用户群 | 主要诉求 | 首期优先级 |
|---|---|---|
| 独立 Agent 开发者 | 部署、配置和排查 Memory Provider | P0 |
| AI 应用开发团队 | Agent 集成、E2E 验证和环境一致性 | P0 |
| Agent 平台工程团队 | 可靠性、审计、恢复和标准化交付 | P1 |
| 技术服务商 | 可复制的实施流程和客户验收证据 | P1 |

### 2.2 核心问题

1. Memory Provider 部署和配置过程复杂且不一致。
2. 模型 Provider 的连接、鉴权、推理和超时故障难以定位。
3. Agent 与 Memory 后端的真实读写缺少端到端验证。
4. 备份存在不代表可以成功恢复。
5. 自动化操作缺乏明确授权和审计。
6. 兼容性声明缺少版本、拓扑和测试证据。
7. 交付结果缺乏标准化、脱敏的验收报告。

### 2.3 典型用户旅程

用户要求检查一个 Hindsight 环境及其 Hermes 集成：

1. Agent 加载环境审计或可靠性审计 Skill。
2. Skill 指导 Agent 识别环境、确认范围和风险。
3. Agent 通过 MCP 或 CLI 调用只读检查能力。
4. 需要变更时先生成计划，再请求明确授权。
5. Core 调用 Hindsight Provider Adapter 执行检查或操作。
6. 平台验证结果并记录证据。
7. Agent 汇总结果，生成脱敏报告。
8. 报告区分 PASS、WARN、FAIL、NOT_CHECKED。

## 3. 产品形态与需求

### 3.1 CLI

**目标：** 为工程师提供稳定、可脚本化的本地操作入口。

需求：
- FR-CLI-001：提供环境检查命令。
- FR-CLI-002：提供 Provider 状态和诊断命令。
- FR-CLI-003：提供 Agent 集成验证命令。
- FR-CLI-004：提供 Plan 与 Apply 分离的操作模式。
- FR-CLI-005：支持 JSON 机器可读输出。
- FR-CLI-006：定义稳定退出码和错误分类。
- FR-CLI-007：支持报告生成与证据查询。

### 3.2 Agent Skills

**目标：** 向 Agent 分发任务知识、工作步骤、前置条件、风险约束和验收规则。

首批 Skills：
- `memory-environment-audit`
- `memory-deployment`
- `memory-provider-diagnostics`
- `memory-agent-integration`
- `memory-e2e-validation`
- `memory-backup-restore`
- `memory-reliability-audit`
- `memory-acceptance-report`

需求：
- FR-SKILL-001：每个 Skill 使用目标宿主原生支持的 Skill 格式。
- FR-SKILL-002：Skill 应明确输入、前置条件、步骤、风险和验收条件。
- FR-SKILL-003：Skill 不得复制核心业务实现或绕过授权。
- FR-SKILL-004：Skill 应能通过 CLI 或 MCP 调用平台能力。
- FR-SKILL-005：对不同宿主执行兼容性测试，不强制采用未经验证的自定义元数据 Schema。

### 3.3 MCP Server

**目标：** 向 Agent 提供结构化、可发现、可调用的工程工具。

首批工具候选：
- `inspect_environment`
- `inspect_provider`
- `diagnose_provider`
- `inspect_memory_banks`
- `validate_agent_connection`
- `run_memory_e2e_test`
- `plan_deployment`
- `apply_deployment`
- `create_backup`
- `verify_restore`
- `generate_audit_report`

需求：
- FR-MCP-001：MCP Tool 映射到 Application Use Case。
- FR-MCP-002：Tool 输入必须经过 Schema 验证。
- FR-MCP-003：MCP 不得绕过统一授权策略。
- FR-MCP-004：Tool 输出应包含机器可读状态和必要证据引用。
- FR-MCP-005：高风险工具必须支持计划、授权和执行分离。
- FR-MCP-006：MCP Server 应支持本地运行；远程模式另行评审安全模型。

### 3.4 Agent Host Plugins

**目标：** 为 Agent 宿主提供原生安装、配置、发现和调用体验。

首期宿主方向：
- Hermes
- Cursor
- Codex

需求：
- FR-PLUGIN-001：定义内部 Plugin Manifest。
- FR-PLUGIN-002：按宿主实现独立 Host Adapter。
- FR-PLUGIN-003：Plugin 可组合 Skills、MCP 配置、CLI/SDK 适配和宿主专用配置。
- FR-PLUGIN-004：Plugin 不得重复实现 Core 业务逻辑。
- FR-PLUGIN-005：插件安装、升级和卸载必须遵循宿主实际支持的机制。
- FR-PLUGIN-006：每个宿主分别声明版本兼容范围。
- FR-PLUGIN-007：首期优先完成 Hermes 集成验证；Cursor 和 Codex 的具体交付范围以宿主能力调研为准。

### 3.5 SDK / API

**目标：** 支持第三方程序和自动化流程调用。

需求：
- FR-SDK-001：首期提供 Python SDK。
- FR-SDK-002：SDK 调用稳定的 Application API/Use Cases。
- FR-SDK-003：SDK 不得绕过授权和执行模型。
- FR-SDK-004：对外契约应独立于某个 SDK 语言实现。
- FR-SDK-005：提供版本和兼容性说明。

## 4. 核心功能需求

### 4.1 环境与 Provider 管理

- FR-PROV-001：识别受支持环境中的 Hindsight 服务。
- FR-PROV-002：检查 Provider 版本、可达性和关键配置。
- FR-PROV-003：执行 Provider 连接和推理诊断。
- FR-PROV-004：管理 Bank 相关生命周期操作。
- FR-PROV-005：记录 Provider、模型、部署拓扑和测试版本。
- FR-PROV-006：对未验证的 Provider/版本组合明确标记为未验证。

### 4.2 Agent 集成与验证

- FR-INT-001：检查 Agent Host 集成配置。
- FR-INT-002：验证 Agent 到 Memory Provider 的连接。
- FR-INT-003：提供受控的合成数据探针。
- FR-INT-004：验证真实写入和读取闭环。
- FR-INT-005：报告必须区分连接成功与记忆读写成功。
- FR-INT-006：不得默认读取或输出用户的真实记忆内容。

### 4.3 部署与运维

- FR-OPS-001：支持部署前检查。
- FR-OPS-002：支持生成部署计划。
- FR-OPS-003：支持经过授权的部署变更。
- FR-OPS-004：支持 Health 和诊断检查。
- FR-OPS-005：支持备份状态检查。
- FR-OPS-006：支持隔离环境恢复验证。
- FR-OPS-007：不得强制客户迁移数据库或创建新的 PostgreSQL 服务。

### 4.4 执行与授权

- FR-SEC-001：每项操作具有唯一 operation_id。
- FR-SEC-002：操作分为 Read-only、Plan、Apply。
- FR-SEC-003：有副作用的操作必须有明确授权。
- FR-SEC-004：授权应绑定操作类型、目标和有效范围。
- FR-SEC-005：未授权的 Apply 必须拒绝执行。
- FR-SEC-006：操作结果、失败和授权决定均应留痕。
- FR-SEC-007：日志、报告和 MCP 输出必须脱敏。

### 4.5 证据与报告

- FR-EVD-001：支持 JSON 结构化证据。
- FR-EVD-002：支持 Markdown 人类可读报告。
- FR-EVD-003：统一状态为 PASS、WARN、FAIL、NOT_CHECKED。
- FR-EVD-004：报告记录环境、版本、检查项、时间、结果和证据引用。
- FR-EVD-005：报告包含残余风险和未检查项目。
- FR-EVD-006：NOT_CHECKED 不得被解释为 PASS。

## 5. 非功能需求

### 5.1 安全性
- 默认最小权限。
- 默认只读检查。
- Secrets 不得明文写入日志或报告。
- 高风险操作必须显式授权。
- 外部命令执行必须限制参数和目标范围。
- 不得默认向外部服务上传客户诊断数据。

### 5.2 可维护性
- Provider 与 Host 适配器应可独立测试。
- 核心用例不得依赖具体 CLI、MCP 或宿主 SDK。
- 跨语言契约应有自动化一致性测试。
- 重要行为应有负向测试。

### 5.3 可移植性
- 首期以本地 CLI/MCP 运行和客户自主管理环境为主。
- 操作系统支持范围必须通过 CI 和真实环境测试确定。
- 不得仅依据理论可移植性宣称兼容。

### 5.4 可观测性
- 结构化错误分类。
- 执行状态和阶段记录。
- 关联 operation_id。
- 证据引用可追踪。
- 敏感字段默认脱敏。

## 6. 首期范围与非目标

### In Scope
- Hindsight Provider。
- Hermes 集成。
- CLI。
- 官方 Skills。
- 本地 MCP Server。
- Agent Host Plugin 的基础机制与 Hermes 优先适配。
- Python SDK。
- 环境诊断、E2E、授权和报告。
- 备份与隔离恢复验证。

### Out of Scope
- 自研 Memory Database。
- 通用 Agent Framework。
- 代理所有日常 Memory 请求。
- 首期 SaaS 多租户平台。
- 首期 Web 控制台。
- 未经验证的多 Provider 正式兼容承诺。
- 自动执行未经授权的生产环境变更。

## 7. 验收标准

MVP 通过条件：

1. 干净环境可以按文档完成受支持的 Hindsight 部署或接入。
2. 能够完成 Hindsight Provider 的真实连接和推理验证。
3. Hermes 能完成受控的真实 Memory 写入和读取验证。
4. CLI 与 MCP 调用同一 Use Case 时产生语义一致的结果。
5. 至少一组官方 Skills 能指导 Agent 完成完整审计任务。
6. 首期 Plugin 在明确声明的宿主版本范围内完成安装和调用验证。
7. Python SDK 能调用稳定的 Application API。
8. 未授权 Apply 操作被拒绝。
9. 报告正确区分四种结果状态。
10. 报告和日志不泄露密钥。
11. 备份恢复验证在隔离目标中完成，不破坏源环境。
12. 兼容性报告包含 Provider、Agent、模型、部署拓扑和测试日期。

## 8. 产品成功指标

技术指标：
- 核心 Use Case 自动化测试覆盖。
- CLI/MCP/SDK 一致性测试通过率。
- 未授权操作负向测试通过率。
- E2E 验证成功率。
- 证据完整性和脱敏测试通过率。

交付指标：
- 至少三次独立干净或重置环境演练。
- 每次演练保留版本、拓扑和脱敏证据。
- 能够重复执行核心交付流程。

商业指标：
- 至少两个真实付费客户，以实际到账为准。
- 记录售前、实施、验收、返工和售后工时。
- 形成可复制的服务交付流程。

以上为目标，不代表当前已经达成。

## 9. 依赖与待决事项

- 品牌名称及商标/域名/包名冲突核验。
- 旧仓库代码与依赖审计。
- Rust/Python 边界 PoC。
- Hermes、Cursor、Codex 宿主扩展机制和版本兼容性核验。
- Hindsight 支持版本与部署拓扑矩阵。
- MCP 本地运行安全边界。
- Skill 分发和宿主兼容性测试策略。

# PRD-001 R1.1 修订附录 — LIMU 产品定义与接口契约

> 本附录补充 R1.0，不删除历史决策。状态：Proposed。

## A. 产品类别与市场定位

- 产品类别：**Agent Memory Engineering & Production Assurance Platform**。
- 市场主张：**Production Assurance for Agent Memory.**
- 产品品牌候选：LIMU（中文名：忆验，待商标、域名和包名核验）。
- 工程仓库：`memassure`。
- 本产品不是 Hindsight 官方产品、官方部署工具替代品或官方认证项目。

## B. 首期接口和命名

首期接口：CLI、Skills、MCP Server、Agent Host Plugin、Python SDK。所有入口共享稳定 Application Use Cases；入口不得重复实现核心业务规则。

| 载体 | 标识 | 约束 |
|---|---|---|
| 仓库根 | `memassure/` | 固定，不使用其他名称 |
| CLI | `memassure` | console script，入口 `memassure.apps.cli:main` |
| Core | `memassure-core` | Domain / Contracts / Application / Execution / Authorization / Policy / Evidence |
| Provider Adapter | `memassure-provider-hindsight` | Hindsight Provider Adapter |
| Python SDK | `memassure` | 稳定 Application API |
| MCP | `memassure-mcp` | 暴露高内聚 Use Case |
| Skills | `memassure-skills` | 遵循宿主原生 SKILL.md 格式 |
| Host Plugin | `memassure-plugin-<host>` | 遵循宿主原生 Manifest |

**R1.1 修订（2026-12-14）**：仓库根定名为 `memassure/`；Rust Core 候选名 `memassure-core`
改为 Python 实现的首期 Core 分发物名 `memassure-core`（ADR-007 的 Rust 边界仍为 Proposed）。
包名发布前仍须核验注册占用和宿主分发规范。

## C. CLI 产品需求

1. 命令结构采用 `<主命令> <资源域/工作流> <动作> [参数]`。
2. 统一机器输出参数为 `--output json`；不得同时维护含义重复的 `--json`。
3. JSON 输出必须包含 Schema Version、Operation ID（适用时）、结果摘要和 Evidence 引用。
4. stdout 输出机器可读结果；stderr 输出进度、诊断和交互提示。
5. strict redaction 为默认值；密钥、Token、密码和私有凭据不可通过降低脱敏等级输出。
6. Read-only 命令不要求 `--plan`；Plan 与 Apply 互斥。
7. 所有 Apply 入口都必须经过统一授权策略。

### C.1 核心命令

```text
memassure version
memassure doctor
memassure env audit
memassure provider inspect
memassure provider diagnose
memassure provider deploy
memassure agent check
memassure agent validate
memassure backup verify
memassure restore test
memassure workflow audit
memassure workflow launch
memassure workflow reliability
memassure operation inspect
memassure operation list
memassure auth request
memassure auth approve
memassure auth inspect
memassure report generate
```

Workflow 组合 Use Case，不复制业务逻辑。Report 只消费已有 Operation/Evidence，不隐式触发检查。

### C.2 执行模式

| 模式 | 语义 | 副作用 |
|---|---|---|
| Read-only | 查询和检查 | 禁止 |
| Plan | 计算变更并生成计划 | 禁止 |
| Apply | 执行批准的计划 | 允许，必须有匹配授权 |
| Isolated Test | 在已验证隔离目标执行合成验证 | 仅限隔离资源，需授权 |

## D. 授权需求

Authorization Grant 至少绑定：
`operation_id`、`target_id`、`plan_digest`、`allowed_scope`、`expires_at`、`max_uses`、`approved_by`、`approval_source`。

- 申请与审批必须分离。
- 普通 Agent 不得自行批准自身申请。
- 计划、目标或范围变化使授权失效。
- 过期、撤销或已消费的一次性授权不得重放。
- 所有拒绝和批准事件均进入审计证据。

## E. Agent E2E 与恢复验证

- 默认使用专用测试 Bank 或经过验证的隔离命名空间。
- 使用合成数据、唯一标记和明确 TTL。
- 测试结束执行清理，并将清理结果作为独立 Evidence。
- 隔离能力无法验证时不得宣称 Sandbox。
- 对生产目标执行写入必须单独审批并显式披露风险。
- 备份完整性检查与恢复可用性验证必须分别报告。

## F. CLI 退出码需求

| Code | 含义 |
|---:|---|
| 0 | 所有要求检查 PASS，或执行成功且验证通过 |
| 1 | 执行异常或检查 FAIL |
| 2 | 无 FAIL，但存在 WARN 或 NOT_CHECKED |
| 3 | Preflight 阻断或授权拒绝 |

参数/Usage Error 应独立分类。退出码只是摘要，完整结果以 JSON/Evidence 为准。多个错误并存时按 ADR-018 的优先级规则处理。

## G. 报告与版本指纹

报告必须尽可能记录 CLI/Engine、Contract、Provider Adapter、Provider Server、Host、MCP（如适用）、OS、Docker、部署拓扑、测试时间、Operation ID 和 Evidence ID。不可获取字段标记 NOT_CHECKED，不得推断。

兼容性声明必须区分 Declared、Tested、Unsupported、Not Checked。

## H. Slogan 修订

- 主标：**LIMU — Production Assurance for Agent Memory.**
- 中文：**LIMU（忆验）——让 Agent 长期记忆从跑得通走向可交付、可验证、可恢复。**
- 恢复支柱：**A backup is only proven by restore.**
- 中文：**备份是否可靠，必须通过恢复演练验证。**

## I. R1.1 验收要求

PRD 的 R1.1 验收至少覆盖 MEMASSURE-AUD-001 的 R11-T01 至 R11-T14。P0 任务未完成前，不得将产品安全和核心接口设计标记为 Accepted。
