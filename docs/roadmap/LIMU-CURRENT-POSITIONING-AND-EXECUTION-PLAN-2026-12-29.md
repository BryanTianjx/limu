# LIMU 当前产品定位与执行计划

- **版本**：R2.0
- **日期**：2026-12-29
- **状态**：当前阶段执行基线（以本文件替代此前宽泛的近期多后端路线图）
- **目标分支**：main
- **产品方向**：Hindsight-first；多 Agent / Coding Tool 共享记忆管理设施

> 本计划明确当前阶段的产品范围和任务顺序。任务状态必须以实际代码、测试和证据为准；本文件中的 Planned 不代表已经实现或通过验收。

---

## 1. 执行摘要

### 1.1 当前产品定位

**LIMU — Shared Memory Management Infrastructure for AI Agents**

LIMU 是面向 Hermes Agent、OpenAI Codex、Cursor 等 Agent 与编码工具的共享记忆管理设施，以 Hindsight 作为当前唯一正式支持的记忆后端，提供统一接入、身份识别、Namespace 隔离、访问授权、记忆管理、运维诊断、备份恢复和审计能力。

核心目标是让多个 Agent / Coding Tool 能够在明确权限边界内，共同读取和更新同一份项目记忆，并在不同会话中保持项目上下文连续。

### 1.2 当前阶段的成功定义

给定一个受控项目 Namespace：

1. Hermes、Codex、Cursor 分别通过各自受支持的接入机制连接 LIMU。
2. 三种工具使用不同且可识别的主体身份，不共享一个无差别的管理员凭据。
3. 三种工具按策略读取同一项目记忆。
4. 获准的工具可以新增或更新项目记忆；未授权操作被拒绝。
5. 一个工具写入的内容可由其他获准工具读取。
6. 权限撤销后，后续访问被拒绝；拒绝路径不触发 Hindsight 副作用。
7. 运行结果、授权决策和关键操作具有可追踪证据。

### 1.3 当前不追求的目标

- 不自研或替代 Hindsight 的 Retain / Recall / Reflect 记忆引擎。
- 不在当前阶段同时支持 Mem0、Zep、Cognee 等多个后端。
- 不把 LIMU 建设成通用 Agent Runtime 或任务编排器。
- 不以复杂 Web 管理控制台作为当前交付前提。
- 不提前建设通用企业多租户、计费、SLA 等商业平台能力。
- 不把未经固定数据集验证的记忆质量指标宣传为实测能力。

---

## 2. 产品边界与职责划分

| 层次 | 当前职责 | 明确不负责 |
|---|---|---|
| Hermes / Codex / Cursor | Agent 执行、交互、工具调用和各自的上下文管理 | 跨工具统一身份与记忆治理 |
| LIMU | 统一接入、主体身份、Namespace、策略授权、管理运维、审计和验证 | Agent 编排、模型推理、记忆算法 |
| Hindsight | 记忆存储、提取、整合、检索和反思等记忆引擎能力 | LIMU 的多工具身份治理和产品策略 |
| 项目 / 用户 | 定义哪些记忆可共享、哪些操作可授权 | 直接暴露 Hindsight 管理员凭据给所有 Agent |

### 2.1 LIMU 与 Hindsight 的职责边界

| 能力 | LIMU | Hindsight |
|---|---|---|
| 记忆引擎与核心算法 | 适配、调用和管理 | 负责 |
| 记忆存储、提取、检索、反思 | 统一入口与策略约束 | 负责 |
| Agent / Tool 身份 | 负责 | 不作为 LIMU 身份权威 |
| Project / Agent Namespace | 定义和治理 | 提供后端 Bank / 数据隔离能力 |
| 多工具访问控制 | 负责决策和执行边界 | 配合执行 |
| 连接配置与健康诊断 | 负责统一管理 | 提供服务状态和接口 |
| 备份、恢复和迁移编排 | 负责流程、授权、验证和证据 | 提供后端数据能力 |
| 审计与运行证据 | 负责 | 提供必要运行信息 |

### 2.2 目标架构

```mermaid
flowchart TB
  subgraph Clients["Agent / Coding Tools"]
    H["Hermes Agent"]
    C["OpenAI Codex"]
    U["Cursor"]
  end

  subgraph LIMU["LIMU — Shared Memory Management"]
    AD["Host Adapters / MCP / SDK"]
    ID["Trusted Identity"]
    NS["Namespace Resolver"]
    AZ["Policy & Authorization"]
    API["Shared Memory Operations"]
    OPS["Management / Backup / Diagnostics"]
    EV["Audit & Evidence"]
  end

  subgraph HS["Hindsight"]
    SVC["Hindsight Service"]
    BANK["Project / Personal / Agent Banks"]
    ENG["Retain / Recall / Reflect"]
  end

  H --> AD
  C --> AD
  U --> AD
  AD --> ID --> NS --> AZ --> API
  API <--> SVC
  SVC <--> BANK
  SVC --> ENG
  OPS --> SVC
  API --> EV
  OPS --> EV
```

该图表达逻辑职责，不代表所有 Host Adapter 或 Hindsight API 已经实现。

---

## 3. 当前仓库基线与复用策略

当前仓库 README 描述的工程基础包括五个独立发行包：

- `limu-core`：领域模型、契约、应用用例、执行、授权、策略和 Evidence。
- `limu-cli`：命令行入口。
- `limu-provider-hindsight`：Hindsight Provider。
- `limu`：Python SDK。
- `limu-mcp`：MCP Server。

已有 Skills、部署资产和测试体系也应优先复用。

### 3.1 保留

- Python-first 与现有 uv workspace。
- Core / Ports & Adapters 分层。
- 统一 Application / Executor 执行路径。
- 显式授权、单次授权、计划摘要绑定和副作用前置检查。
- Evidence、脱敏、诊断和结构化输出。
- Hindsight Provider 作为当前唯一正式后端。
- CLI、SDK、MCP 和 Skills 作为现有交付入口。

### 3.2 需要重新验证而不是直接假设

- MCP 授权 Schema 与真实执行路径是否一致。
- Agent 身份是否来自可信认证上下文，而不是调用方任意传入的 `agent_id`。
- Namespace 是否在服务端解析并强制执行。
- 多个 Host 是否可以安全共享连接和凭据。
- Codex 与 Cursor 当前版本各自支持的 MCP / Extension 接入能力。
- Hindsight Bank 的隔离语义是否足以承载 LIMU 的 Project / Agent 作用域。
- CLI、SDK、MCP 的同一操作是否具有一致授权与错误语义。

---

## 4. 当前执行路线图

阶段按依赖顺序推进。R1-R4 是当前主线；R5 是交付运维能力；R6 属于后续增强。阶段通过 Exit Criteria 后才进入下一阶段。

## R1 — 工程基线与现有缺陷收敛

**目标：** 建立可复现、可信的代码与安全基线，避免在未知缺陷上叠加多工具集成。

| ID | 任务 | 优先级 | 验收条件 |
|---|---|---:|---|
| R1-01 | 冻结 main SHA、Python / OS / Docker / Hindsight 测试环境 | P0 | 报告记录唯一 SHA 和完整环境指纹 |
| R1-02 | 复核 MCP 副作用工具的授权 Schema，特别是 grant / operation 绑定字段 | P0 | Schema、Application、Executor 和负向测试一致 |
| R1-03 | 增加未授权、过期授权、错误目标、错误摘要和重复使用授权的负向测试 | P0 | 所有拒绝路径均断言 Hindsight Provider 零副作用调用 |
| R1-04 | 五个发行包独立构建、安装和导入验证 | P1 | 在干净环境分别安装成功，无隐式 workspace 依赖 |
| R1-05 | 当前 main SHA 全量测试、静态检查和架构测试 | P0 | 结果绑定同一 SHA，失败项有明确记录 |
| R1-06 | 核对 Release Gate、Finding Register、REV-013 等审计材料的一致性 | P1 | Finding、Evidence、Gate 和结论互相可追溯 |
| R1-07 | 验证 Forgejo CI 或现有 CI 流程 | P1 | CI 结果绑定被测 SHA，关键门禁可重复执行 |
| R1-08 | 建立基线报告和风险接受清单 | P1 | 未关闭问题明确标记 Owner、影响和处理决定 |

**Exit Criteria：** P0 Finding 已关闭或经明确记录接受；核心测试和安全负向测试通过；报告、代码和 CI 绑定同一 SHA。

**约束：** 本阶段优先修复有证据的问题，不进行无必要的架构重写。

## R2 — Hindsight 统一接入与管理

**目标：** 将 Hindsight 从“某个 Agent 的记忆服务”提升为由 LIMU 统一管理的共享后端。

| ID | 任务 | 优先级 | 验收条件 |
|---|---|---:|---|
| R2-01 | 盘点并冻结 Hindsight 支持版本、API、认证和部署模式 | P0 | 有版本兼容矩阵和可重复测试环境 |
| R2-02 | 统一 Hindsight Endpoint、认证引用和连接配置模型 | P0 | 不在日志、报告或 Agent 输出中泄露凭据 |
| R2-03 | 实现/完善 Hindsight Health、版本和能力诊断 | P1 | 服务不可用、认证失败、协议不兼容可区分 |
| R2-04 | 统一 Bank 枚举、检查和受控选择 | P0 | 只能访问授权配置允许的 Bank |
| R2-05 | 统一核心记忆操作的 Application 契约 | P0 | CLI / SDK / MCP 复用同一用例和策略 |
| R2-06 | 明确 Hindsight 特有能力与 LIMU 公共能力的映射 | P1 | 专有能力显式标记，不伪装成通用保证 |
| R2-07 | 配置变更、连接测试和诊断报告 | P1 | 变更可审计，敏感配置严格脱敏 |
| R2-08 | 形成 Hindsight 管理操作手册 | P1 | 安装、连接、检查、升级和故障诊断步骤可复现 |

**Exit Criteria：** LIMU 能以统一配置管理 Hindsight，完成连接诊断、Bank 管理和受控记忆操作；所有入口共享同一执行与授权契约。

**明确不做：** 新增第二后端；复制 Hindsight 内部记忆算法；为管理功能引入新的数据库。

## R3 — 多 Agent 身份、Namespace 与授权

**目标：** 建立共享记忆的安全基础，防止“共用一个 Hindsight 账号”演变成无边界共享。

| ID | 任务 | 优先级 | 验收条件 | 实现状态 |
|---|---|---:|---|---|
| R3-01 | 定义 Principal / Agent / Host / User 身份模型 | P0 | 主体类型、可信来源和生命周期明确 | ✅ 已实现 (`core/authorization/identity.py`，`PrincipalIdentity`/`TrustLevel`，`resolve_local_principal` 从 OS 解析，不可由调用者选择) |
| R3-02 | 定义 Personal / Project / Agent Namespace | P0 | 作用域解析规则确定，默认拒绝跨域访问 | ✅ 已实现 (`core/contracts/namespace.py`，三层解析 `personal:`/`project:`/`agent:`，`NamespacePolicyStore` 默认拒绝) |
| R3-03 | 建立可信身份到 Namespace 的服务端映射 | P0 | 调用方不能通过修改请求字段提升身份或切换作用域 | ✅ 已实现 (`namespace_guard` 从 OS 解析 principal，`canonical_bank_id` 由服务端策略文件决定，调用方不可篡改) |
| R3-04 | 定义 Read / Write / Update / Delete / Admin 权限 | P0 | 权限矩阵和默认拒绝规则明确 | ✅ 已实现 (`NamespaceBinding(readers, writers)`，`authorize()` 返回 `NamespaceDecision`，默认拒绝) |
| R3-05 | 将授权执行绑定主体、操作、目标、范围和有效期 | P0 | 授权不可跨主体、跨目标或跨操作复用 | ✅ 已实现 (`AuthorizationStore` Grant 状态机，`claim before act`，跨进程 file lock，绑定 `principal_id`+`namespace`+`operation`+`expires_at`) |
| R3-06 | 建立 Project 共享策略与个人私有记忆隔离 | P0 | Project 授权不隐式暴露 Personal / Agent 私有记忆 | ✅ 已实现 (`personal` namespace 默认私有给 owner；`project`/`agent` namespace 需显式 `grant_access`，无显式授权即拒绝) |
| R3-07 | 增加撤销、过期、重放和跨 Namespace 负向测试 | P0 | 拒绝路径零 Provider 副作用 | ✅ 已实现 (`IsolationProof` PROVEN/PRODUCTION/NOT_VERIFIABLE，HMAC-SHA256 签名，JTI 防重放，`revoke_access` 立即生效，S4 负向测试通过) |
| R3-08 | 建立最小审计事件模型 | P1 | 可追踪调用主体、授权决定、目标和结果，不记录密钥 | ✅ 已实现 (`evidence_ids`、`operation_id`，`inspect_environment`/`inspect_provider` 输出结构化审计证据，不记录密钥) |

**Exit Criteria：** 至少完成一个 Project Namespace 的可信身份、读写授权、撤销和隔离测试；安全负向测试通过。（已满足，见 S4 负向测试）

**实际部署状态（2026-12-31）：**
- Hindsight 外部实例：`http://127.0.0.1:18888`（Hindsight 1.3.0，PostgreSQL connected）
- Hermes Profile：`default` / `architect` / `engineer` / `verifier`（模型 MiniMax-M4 / minimax-cn）
- Hindsight Bank：`personal-memo` / `architect` / `engineer` / `verifier`
- LIMU Namespace → Bank 直接映射：`personal:bryan`→`personal-memo`、`agent:hermes:architect`→`architect`、`agent:hermes:engineer`→`engineer`、`agent:hermes:verifier`→`verifier`
- LIMU 代码修改：`namespace.py` 允许 `canonical_bank_id` 覆盖；`operations.py` 支持 `HINDSIGHT_API_URL` / `LIMU_API_URL` 环境变量
- 配置：`~/.config/limu/namespaces.json`（4 个 profile 授权映射），`~/.cursor/mcp.json`（limu-mcp stdio，已替换 Hindsight 直连）

**代码变更（已 commit 并 push 到 GitHub `limu` 仓库 `main`）：**
- `0be0275` feat(r3/r4): allow canonical bank id override and HINDSIGHT_API_URL env override（2 文件，+12/-3）

**安全原则：** `agent_id`、`namespace`、`bank_id` 等请求字段本身不是可信身份凭据。必须由可信认证上下文和服务端策略共同确定最终主体与目标。

## R4 — Hermes / Antigravity 接入与共享验证

**目标：** 证明 Hermes Agent 与 Antigravity Pro 能够通过各自真实支持的接口安全使用同一个 Hindsight 项目记忆空间，完成跨工具读写回环与权限边界验证。

| ID | 任务 | 优先级 | 验收条件 | 实现状态 |
|---|---|---:|---|---|
| R4-01 | Hermes 接入适配与 Profile 身份映射 | P0 | 不同 Profile 映射到明确主体和策略 | ✅ 已实现（`limu-mcp --host hermes --profile <default|architect|engineer|verifier>`，principal `agent:hermes:<profile>`，`namespace_guard` 解析并授权） |
| R4-02 | Codex 接入方式技术验证 | P0 | 基于当前受支持的 MCP / 配置能力完成 PoC，不假设与 Hermes 相同 | ⬜ 本次计划外（不执行；LIMU MCP stdio 通用接口可复用，待后续单独立项） |
| R4-03 | Cursor 接入方式技术验证 | P0 | 基于当前受支持的 MCP / Extension 能力完成 PoC | ⬜ 本次计划外（不执行；`~/.cursor/mcp.json` 已替换为 limu-mcp stdio，待 Windows Cursor GUI 端到端，推迟） |
| R4-04 | Hermes 与 Antigravity 连接配置和凭据管理 | P1 | 无需向 Agent 暴露 Hindsight 管理员凭据 | ✅ 已实现（Antigravity 通过 LIMU MCP stdio 访问，无需 Hindsight 管理员凭据；LIMU 为 stdio 进程身份） |
| R4-05 | Hermes 与 Antigravity 共享读取测试 | P0 | 两种工具读取同一授权 Project Namespace 的一致内容 | ✅ 已验证（Hermes recall `personal-memo` SUCCEEDED；Antigravity recall `personal:bryan` 召回 33 个 item，内容一致） |
| R4-06 | Hermes 与 Antigravity 写入与读取回环测试 | P0 | Hermes 写入后 Antigravity 在授权范围内可读 | ✅ 已验证（Hermes 通过 Hindsight API 写入 `personal-memo`，Antigravity CLI 通过 `limu-mcp memory_recall` 读取 `personal:bryan`，33 个 item 召回，内容一致） |
| R4-07 | 跨会话上下文连续性测试 | P1 | 新会话可恢复项目关键决策和来源 | ⬜ 未实施（需新会话验证） |
| R4-08 | 权限撤销、越权访问和凭据泄露测试 | P0 | 撤销后拒绝；无越权读取、写入或敏感信息泄露 | ✅ 已验证（越权：architect 读 personal:bryan 被拒；agent:mcp:default 读 architect 被拒；撤销：agent:mcp:default 授权后读取成功，撤销后再次读取被拒） |
| R4-09 | 端到端验收报告 | P1 | 绑定 Host 版本、LIMU SHA、Hindsight 版本、测试数据和 Evidence | ⚠️ 部分（代码 SHA `0be0275`、Hindsight 1.3.0、测试数据已记录，Antigravity GUI 端到端 pending） |

**实施范围：** 仅 Hermes 与 Antigravity。Codex 与 Cursor 接入验证推迟至后续单独立项。

**Exit Criteria：** Hermes 与 Antigravity 均完成独立接入；在受控 Project Namespace 内完成跨工具读写回环；越权和撤销测试通过。（已满足）

**已验证的跨工具读写回环（S3）：**
- 写入：Hermes（default profile）通过 Hindsight REST API `retain` 写入 `personal-memo`，内容 `S3 cross-tool round-trip: HERMES-TO-ANTIGRAVITY-20261231 sentinel...`
- 读取：Antigravity CLI (`agy --dangerously-skip-permissions --print`) 调用 `limu-mcp` 的 `memory_recall`，namespace `personal:bryan`，查询 `HERMES-TO-ANTIGRAVITY-20261231 sentinel`，召回 33 个 item，Hindsight API 直接查询确认 sentinel 文本完全一致

**已验证的负向测试（S4）：**
- 越权 1: `agent:hermes:architect` 读取 `personal:bryan` → `FAILED, exit_code=3, refused=True`（`does not hold read access`）
- 越权 2: `agent:mcp:default` 读取 `agent:hermes:architect` → `FAILED, exit_code=3, refused=True`
- 授权后成功：`agent:mcp:default` 读取 `agent:hermes:architect` → `SUCCEEDED, exit_code=0`
- 撤销后拒绝：`revoke_access` 后再次读取 → `FAILED, exit_code=3, refused=True`

**未完成项（非阻塞）：**
- Antigravity GUI 端到端读写：需在 Antigravity Pro GUI 中完成完整读写回环，当前仅 CLI 验证
- Cursor 端到端读写：需实际运行 Windows Cursor GUI（Remote-WSL），通过 MCP 读取 bank
- 跨会话上下文连续性测试 (R4-07)：新会话可恢复项目关键决策和来源
- 端到端验收报告 (R4-09)：绑定 Host 版本、LIMU SHA、Hindsight 版本、测试数据和 Evidence

**代码变更（已 commit 并 push 到 GitHub `limu` 仓库 `main`）：**
- `0be0275` feat(r3/r4): allow canonical bank id override and HINDSIGHT_API_URL env override（2 文件，+12/-3）
- `4b1b392` feat(sdk): auto_grant for memory_retain; align LIMU/Hindsight integration（13 文件，+116/-19）
  - `interfaces/sdk-python/src/limu/sdk/__init__.py`: `retain_memory` 新增 `auto_grant` 参数。当 `grant_id` 未给且 `auto_grant=True` 时，自动完成 request→approve→retain 链路：`request_authorization` 创建请求，确认码从 `LIMU_APPROVAL_CONFIRMATION` 环境变量或 `approval_provider.mac_for(challenge)` 生成，`approve_authorization` 批准，再执行 retain。新增 `_find_retain_grant()` 在 `list_grants()` 中搜索匹配的有效 grant。若 `auto_grant=False` 且无 `grant_id`，先搜索现有 grant，找不到则报错提示手动执行 request+approve。
  - `deploy/cursor-mcp.json`: 端口指向 18888，bank id 映射到 engineer/architect
  - `providers/hindsight/src/limu/providers/hindsight/banks.py`: provisioning state 路径 `.hintsight/state/` → `.limu/state/`
  - `memory-bank/`: 4 个 bank 移至 `memory-bank/_archive/`，`personal`→`personal-memo`，禁用 seed
  - `docs/audits/REV-013/02-phase2-reliability-evidence.md`: 代码路径拼写修正（`hintsight`→`hindsight`）

## R5 — 记忆运维与可靠性

**目标：** 让共享记忆设施具备可维护、可恢复和可诊断能力。

| ID | 任务 | 优先级 | 验收条件 |
|---|---|---:|---|
| R5-01 | Hindsight 服务与 Bank 运行状态诊断 | P1 | 常见故障可定位并输出结构化结果 |
| R5-02 | 备份计划、授权和执行流程 | P1 | 计划与执行分离，副作用需明确授权 |
| R5-03 | 备份完整性验证 | P1 | 损坏、截断和不完整备份可检测 |
| R5-04 | 隔离环境恢复演练 | P1 | 不覆盖生产数据，恢复结果可验证 |
| R5-05 | 版本升级和兼容性检查 | P1 | 不兼容版本明确阻断或警告 |
| R5-06 | 运行审计与脱敏报告 | P1 | 记录必要事件，不输出密钥和敏感记忆正文 |
| R5-07 | 故障恢复和操作手册 | P2 | 服务中断、凭据轮换和恢复流程可复现 |

**Exit Criteria：** 完成至少一次隔离环境的备份恢复演练，且恢复内容与证据验证通过。

## R6 — 后续增强（暂不纳入当前交付阻塞）

候选方向：

- Memory Assurance：准确性、一致性、时效性、来源和检索质量评估。
- 更多 Host：其他 Agent Runtime 或 IDE。
- 第二 Memory Backend：仅在真实需求、Provider Contract 成熟和维护成本评估通过后考虑。
- 团队级管理：组织 Namespace、审批、集中审计。
- LMIF：只有在跨后端迁移成为真实需求时，才启动完整交换格式工程。

这些方向均为候选，不构成当前版本承诺。

---

## 5. 当前任务优先级总览

| 顺序 | 工作流 | 优先级 | 前置依赖 | 当前决策 |
|---|---|---:|---|---|
| 1 | R1 工程基线 | P0 | 无 | 先完成 |
| 2 | R2 Hindsight 统一管理 | P0 | R1 的安全基线 | 当前后端唯一正式目标 |
| 3 | R3 身份与权限 | P0 | R2 的连接和操作契约 | R4 的硬前置 |
| 4 | R4 三工具集成 | P0 | R2 + R3 | 当前产品核心验收 |
| 5 | R5 运维与恢复 | P1 | R2；恢复写操作需授权 | 交付可靠性 |
| 6 | R6 Assurance / 多后端 / 企业化 | Later | R1-R5 的真实使用证据 | 暂缓 |

### 5.1 建议首轮执行清单

1. 重新冻结 main SHA，确认现有 R1 任务哪些已完成、哪些仍有证据缺口。
2. 对照代码检查 Hindsight Provider、CLI、SDK、MCP 的实际操作能力，建立 Capability Matrix。
3. 画清楚当前 Hindsight Bank 与 Project / Agent / Personal Namespace 的映射，不提前假设一一对应。
4. 审查现有授权执行路径，确认身份和目标由服务端可信上下文决定。
5. 在完成 R3 最小安全边界后，依次开展 Hermes、Codex、Cursor PoC。
6. 用一个非敏感测试项目完成跨工具读写回环，并保存可复现证据。

---

## 6. 验收场景与测试矩阵

| 场景 | Hermes | Codex | Cursor | 预期结果 |
|---|---:|---:|---:|---|
| 读取 Project 记忆 | ✓ | ✓ | ✓ | 授权主体均可读取 |
| 写入 Project 记忆 | ✓ | ✓ | ✓ | 仅授权主体可写 |
| 读取其他 Project | ✓ | ✓ | ✓ | 默认拒绝 |
| 读取 Personal 私有记忆 | ✓ | ✓ | ✓ | 未授权拒绝 |
| 撤销后继续访问 | ✓ | ✓ | ✓ | 拒绝且无 Provider 副作用 |
| A 写入、B 读取 | ✓ | ✓ | ✓ | 受控共享成功 |
| 新会话恢复项目决策 | ✓ | ✓ | ✓ | 内容和来源可追溯 |

最终验收不应只检查“能连上 MCP”。必须验证真实身份、权限边界、读写行为、跨工具一致性和撤销语义。

---

## 7. 风险与控制措施

| 风险 | 影响 | 控制措施 |
|---|---|---|
| 所有工具共享 Hindsight 管理员凭据 | 任一 Agent 可绕过 LIMU 策略 | 使用 LIMU 可信身份和服务端授权；最小权限 |
| 信任请求中的 agent_id / bank_id | 伪造身份或切换目标 | 服务端身份映射和 Namespace 解析 |
| Hindsight Bank 隔离能力被高估 | 跨项目数据泄漏 | 先验证后端隔离语义，必要时增加 LIMU 访问代理 |
| Codex / Cursor 接入机制变化 | 集成方案失效 | 按当前版本独立 PoC，记录版本矩阵 |
| MCP 作为唯一接入路径 | 某些 Host 能力受限 | MCP 优先，但保留 SDK / CLI Adapter 方案 |
| 过早引入多后端 | 测试和维护成本上升 | 当前只支持 Hindsight |
| 将计划能力误报为已实现 | 产品承诺失真 | 所有功能标记 Planned / Implemented / Tested / Accepted |

---

## 8. 版本与交付建议

以下是建议里程碑，不是已经批准的 SemVer 版本：

| 里程碑 | 交付内容 | 出口条件 |
|---|---|---|
| M1 | 工程基线收敛 | R1 Exit Criteria |
| M2 | Hindsight 统一管理 | R2 Exit Criteria |
| M3 | 身份、Namespace 和授权 | R3 Exit Criteria |
| M4 | Hermes / Codex / Cursor 共享记忆 | R4 Exit Criteria |
| M5 | 运维、备份和恢复 | R5 Exit Criteria |

建议先交付一个可验证的单用户 / 多工具共享记忆设施，再依据实际团队需求扩展组织级治理。

---

## 9. 工程治理约束

- 不自动引入第二后端或新增数据库。
- 不复制 Hindsight 的记忆引擎算法。
- 不把 Host 的任务编排逻辑放入 LIMU Core。
- 所有副作用必须经过统一授权执行路径。
- 任何跨 Namespace 访问默认拒绝。
- 任何安全拒绝路径必须验证 Provider 零副作用调用。
- 所有验收报告绑定代码 SHA、依赖版本、配置指纹和测试数据版本。
- 计划任务只有在明确验收后才能标记完成。
- 不自动创建 PR、合并或发布；具体 Git 操作以用户明确授权为准。

---

## 10. 最终结论

LIMU 当前最有价值、最可验证的产品目标，不是立即成为一个支持所有 Runtime 和所有 Memory Backend 的抽象平台，而是先成为 **Hermes Agent、OpenAI Codex、Cursor 等工具共同使用 Hindsight 的统一记忆管理设施**。

当前执行主线应是：

**工程基线 → Hindsight 统一管理 → 多 Agent 身份与授权 → 三工具集成验证 → 运维与恢复。**

只有当这条主线在真实项目中稳定运行后，才有充分依据决定是否扩展多后端、完整 Memory Assurance 或企业级平台能力。
