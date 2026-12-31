# R3 架构设计：三层 Namespace 与可信 Agent 身份映射

- **任务编号**：任务 4（身份与 Namespace 设计）
- **设计目标**：在不假设 Hindsight 服务端具备多租户权限的前提下，由 LIMU 服务端统一完成 **Agent 身份校验 → Namespace 解析 → 授权决策 → 受控读写 Hindsight Bank**，支持 Hermes、Codex、Cursor 在同一项目记忆空间内安全协作。

---

## 一、Hindsight 1.3.0 物理隔离边界事实核定

根据 [`client.py`](../../providers/hindsight/src/limu/providers/hindsight/client.py) 与 [`banks.py`](../../providers/hindsight/src/limu/providers/hindsight/banks.py) 的实测契约：

1. **物理隔离单位**：Hindsight REST API 的一级隔离容器是 `/v1/{tenant}/banks/{bank_id}`。
2. **服务端实际持久化字段**：`CreateBankRequest` / `PATCH /banks/{id}` 仅支持 `bank_id`、`name`、`mission`、`background`（`disposition`）；`purpose`、`tags`、`ownership`、`scope`、`exclusions`、`recording_policy` **不会被 Hindsight 服务端保存或校验**。
3. **架构推论**：
   * Hindsight Bank 负责**物理存储与向量召回隔离**；
   * `Personal` / `Project` / `Agent` 三层逻辑 Namespace 及读写授权必须由 **LIMU 服务端控制平面** 强制执行，且绝不能依赖调用方传入的标签或自报身份。

---

## 二、三层逻辑 Namespace 规范与 Bank 映射

### 2.1 Namespace 模型（+ 合成测试保留域）

| 逻辑 Namespace | `ownership.type` | Canonical Bank ID 命名规范 | 默认访问规则 | 典型用途 |
|---|---|---|---|---|
| **Personal** | `personal` | `personal-<principal_slug>`（实际部署：`personal-memo`） | 仅归属个人用户（或经显式授权的指定主 Agent）可读写；严禁项目或其它 Agent 越权写入 | 用户偏好、跨项目个人经验 |
| **Project** | `project` | `proj-<project_id>` | **默认只读或无权限**；仅经操作员显式授权的指定 Agent（Hermes / Codex / Cursor）可 `recall` 与受控 `retain/update` | 跨工具共享的技术决策、实现记录、开发进度 |
| **Agent** | `agent` | `agent-<host>-<profile_or_agent>`（实际部署：Hermes profile 直接映射到既有 Hindsight Bank，见下表） | **默认严格隔离**：仅对应已验证 Agent 主体自身可读写；其他 Agent 不可读不可写 | Agent 私有工作笔记、会话草稿、工具内部记忆 |
| **Synthetic（保留）** | `synthetic`（`isolation.disposable: true`） | 如 `limu-e2e-test` | 仅限 `ISOLATED_TEST` 合成探针使用；严禁进入常规 Agent 路由表 | 端到端健康与清理探针（`ADR-020` / `ADR-032`） |

### 2.2.1 Hermes Profile → Hindsight Bank 直接映射（实际部署，2026-12-31）

为避免引入不存在的 `agent-hermes-<profile>` Bank，实际部署采用 LIMU `canonical_bank_id` 覆盖机制（`core/contracts/namespace.py` 已修改，允许策略文件显式指定 `canonical_bank_id`），将 Hermes 四个 Profile 直接映射到既有 Hindsight Bank：

| Hermes Profile | LIMU Namespace | Canonical Bank ID | Hindsight Bank | 读写权限 |
|---|---|---|---|---|
| `default` | `personal:bryan` | `personal-memo` | `personal-memo` | read + write |
| `architect` | `agent:hermes:architect` | `architect` | `architect` | read + write |
| `engineer` | `agent:hermes:engineer` | `engineer` | `engineer` | read + write |
| `verifier` | `agent:hermes:verifier` | `verifier` | `verifier` | read（原则上只读） |

策略文件：`~/.config/limu/namespaces.json`（已持久化，包含 4 个 profile 的 `readers`/`writers` 授权映射）。

### 2.2 Manifest 与路由规则扩展（向后兼容 `manifest.schema.json` 1.0）

建议在进入 R3 实施时对 [`memory-bank/manifest.schema.json`](../../memory-bank/manifest.schema.json) 做向后兼容的 `1.1` 扩展：
1. `ownership.type` 枚举由 `["personal", "project", "shared"]` 扩展为 `["personal", "project", "agent", "shared", "synthetic"]`（保留 `shared` 兼容已有示例，新项目一律用 `project` / `agent`）。
2. 增加可选 `namespace` 字段（如 `"project:limu"`、`"personal:bryan"`、`"agent:hermes:dev"`），由 [`banks.py`](../../providers/hindsight/src/limu/providers/hindsight/banks.py) 校验其前缀与 `ownership.type`、`bank_id` 一致性，防止配置自相矛盾。
3. 路由表（`ROUTING.md` 及其私有配置扩展）明确每个已验证 Agent 的：
   * `primary_bank`（唯一默认写入库，通常为该项目的 `proj-<id>` 或私有 `agent-*` 库）
   * `read_only_banks`（允许 `recall` 的副库）
   * 强约束：**任何 Agent 的默认写入与召回列表不得包含其它用户的 `personal-*`、未授权项目的 `proj-*`、其它 Agent 的 `agent-*`，以及任何 `isolation.disposable=true` 的合成库**。

---

## 三、Agent 可信身份映射架构

### 3.1 核心安全不变量

> **严禁直接信任客户端参数传入的 `agent_id`、`host` 或 `bank_id`。**
> 身份必须来自**宿主进程启动时由可信装配层绑定的通道凭证/配置**，而不是工具调用参数。

### 3.2 身份与权限链路设计

```
  [本地操作员 (TRUSTED_SESSION)]
        │  通过 `limu auth request/confirm/approve` 或受保护策略配置
        ▼
  [Agent Policy & Grant Store]  (受保护本地配置 + AuthorizationStore)
        ▲
        │ 校验 (principal_id, namespace, capability)
        │
  [Hermes / Codex / Cursor]
        │  通过各自受控通道启动 `limu-mcp --host <host> --profile <profile>`
        │  （或受保护环境/本地 socket 凭证；不接受调用参数自称身份）
        ▼
  [LIMU Server-Side Identity Resolver]
        │  派生不可篡改主体：
        │    principal_id = "agent:<host>:<verified_profile>"
        │    trust_level  = TrustLevel.IDENTIFIED
        │    roles        = (REQUESTER, EXECUTOR)  # 永不包含 APPROVER
        ▼
  [GuardPipeline]
        ├─ 1. principal_guard   : 校验主体已识别且非 UNTRUSTED
        ├─ 2. namespace_guard   : 将逻辑 namespace 解析为 canonical bank_id，
        │                         校验该 principal 对该 namespace 具备对应 read/write 策略
        ├─ 3. target_guard      : 锁定解析后的 canonical bank_id
        ├─ 4. isolation_guard   : 区分普通受控业务库 vs 合成隔离测试库（禁止业务写入误触合成库，
        │                         也禁止 E2E 探针写入 Project/Personal 业务库）
        ├─ 5. scope_guard       : 校验 memory.read / memory.write / memory.update
        ├─ 6. grant_guard       : 高危变更或显式按次授权走原子 Claim；常规受控共享读写走
        │                         绑定主体+Namespace+有效期的策略授权（可即时吊销）
        └─ 7. idempotency_guard : 防止重复写入
        ▼
  [HindsightClient] ──▶ /v1/{tenant}/banks/{canonical_bank_id}/memories*
```

### 3.3 三类宿主的身份映射与接入方式

| 宿主 | 接入方式（不强求形态相同，统一 LIMU 语义） | 服务端主体标识（示例） | 身份绑定机制 |
|---|---|---|---|
| **Hermes Agent** | Hermes Profile 配置指向 LIMU 网关（CLI/SDK/MCP） | `agent:hermes:<profile>` | 由本地 Hermes Profile 注册配置与启动参数确定 `<profile>`，不接受对话参数切换 Profile |
| **Antigravity Pro** | `limu-mcp` stdio server（CLI `--dangerously-skip-permissions --print` 调用 `memory_recall` 等工具） | `agent:mcp:default` | 由 `limu-mcp` 启动参数绑定 `--host mcp --profile default` |
| **OpenAI Codex** | `~/.codex/config.toml` 配置 `limu-mcp` stdio server | `agent:codex:default`（或显式配置实例名） | 本次计划外，不执行 |
| **Cursor** | `~/.cursor/mcp.json` 配置 `limu-mcp` stdio server | `agent:cursor:default` | 本次计划外，不执行（配置文件已替换为 limu-mcp stdio，待 GUI 端到端，推迟） |

### 3.4 权限模型与即时撤销（对应 R4 验收第 5 步）

为了兼顾**多 Agent 日常协作流畅性**与**可随时撤销写入权限**（端到端验收第 5 步）：

1. **读操作（`memory.recall` / `memory.list`）**：
   * `operation_type = memory.recall`（`SideEffect.READ`）；
   * 不要求每次召回都由人工交互敲一次 Challenge MAC，但**必须**通过 `principal_guard` + `namespace_guard`（确认该 `principal_id` 在目标 Namespace 的 `readers` 集合中且未被吊销）。
2. **受控共享写操作（`memory.retain` / `memory.update`）**：
   * `operation_type = memory.retain` / `memory.update`（`SideEffect.WRITE`）；
   * **方案定位**：在 LIMU 现有单次 Grant 之外，为 `Project`/`Agent` 日常协作支持**可撤销、作用域受限的 Agent Workspace Grant / Policy Binding**（绑定 `principal_id` + `namespace` + `allowed_scope=["memory.retain", "memory.update"]` + `expires_at` + `state`）：
     * **颁发**：仍必须由本地交互式操作员（`TRUSTED_SESSION` + Challenge MAC）批准颁发，Agent 无法自批；
     * **吊销**：操作员执行 `limu auth revoke --grant-id <id>`（或撤销对应 Agent 的 Namespace 策略）后，`AuthorizationService` 经跨进程刷新立即感知 `REVOKED`，该 Agent 的下一次 `memory.retain`/`memory.update` 调用直接返回 `refused=True, exit_code=3` 并落盘 `authorization_denied` 审计事件；
     * **高危运维写操作**（`provider.deploy`、`backup.create`、`restore.drill`、`memory.e2e`）：严格维持单次一次性 Grant（`max_uses=1` + `plan_digest` + `operation_id` 强绑定），不降级。

---

## 四、演进落地顺序（衔接 R3 与 R4）

1. **R3-Step 1（Identity & Namespace Kernel）**：在 `core/` 实现 `NamespaceRef` 解析器、`AgentIdentity` 绑定、`namespace_guard` 与可撤销的 Agent 作用域校验。
2. **R3-Step 2（Shared Memory Use Cases & MCP Tools）**：新增 `memory.recall`、`memory.retain`、`memory.update`、`bank.provision` 用例与 MCP 工具，对接 `HindsightClient`。
3. **R3-Step 3（Host Adapter 改造）**：更新 `HermesAdapter` / `AntigravityAdapter` 全部指向 `limu-mcp` 网关并消除占位包（CodexAdapter / CursorAdapter 推迟至后续单独立项）。
4. **R4（两工具实测验收）**：在启动 Docker + Hindsight 后，按 `Hermes -> Antigravity -> 权限撤销 -> 审计核验` 完成端到端验收。
