# R3 前置审计：MCP 授权与副作用边界安全差距清单

- **任务编号**：任务 3（安全差距清单）
- **审计基线**：`main`（`f510565` 之后）
- **审计对象**：[`interfaces/mcp-server/src/limu/mcp/__init__.py`](../../interfaces/mcp-server/src/limu/mcp/__init__.py)、[`server.py`](../../interfaces/mcp-server/src/limu/mcp/server.py)、[`core/src/limu/core/authorization/`](../../core/src/limu/core/authorization/__init__.py)、[`core/src/limu/core/execution/`](../../core/src/limu/core/execution/__init__.py)、[`providers/hindsight/src/limu/providers/hindsight/host_adapters.py`](../../providers/hindsight/src/limu/providers/hindsight/host_adapters.py)

---

## 一、当前已确认成立的安全边界（无需重做）

1. **Schema 前置校验**：[`_validate_input()`](../../interfaces/mcp-server/src/limu/mcp/__init__.py#L140) 递归校验类型、枚举、必填字段与 `additionalProperties`，未知 Schema 类型 Fail-Closed（`ToolError`），不进入应用层。
2. **Stdio JSON-RPC 信封校验**：[`StdioServer.handle()`](../../interfaces/mcp-server/src/limu/mcp/server.py#L40) 在解析字段前严格校验 `jsonrpc == "2.0"`、`id` 类型、`method` 非空与 `params` 形状，并将 `UseCaseResult` 正确包装在 `result` 中。
3. **单一执行门禁与不可变注册表**：全部 MCP 工具通过 `LIMU` SDK 进入 `Executor.run()`，受 [`OperationImplementationRegistry`](../../core/src/limu/core/execution/implementations.py) 与六步 [`GuardPipeline`](../../core/src/limu/core/execution/guards.py) 约束（`principal -> target -> isolation -> scope -> grant -> idempotency`）。
4. **授权生命周期与跨进程一致性**：原子 Claim（`flock` + CAS）、租期超时转 `INDETERMINATE`、请求-确认challenge MAC、分离职责（`requester != approver != claimed_by`）及常驻 MCP 服务跨进程刷新均已落地并有负向测试覆盖（含 [`test_r1_mcp_authorization.py`](../../tests/negative/test_r1_mcp_authorization.py)）。
5. **出口脱敏**：[`_result_to_payload()`](../../interfaces/mcp-server/src/limu/mcp/__init__.py#L516) 与 `UseCaseResult.to_dict()` 强制执行 `RedactionLevel.STRICT`。

---

## 二、安全差距清单（针对多 Agent 共享 Hindsight 目标）

| 编号 | 级别 | 差距描述 | 代码位置 | 风险说明 | 整改要求（R3 落地门禁） |
|---|---|---|---|---|---|
| **GAP-S1** | **P0** | **多 Agent 身份汇聚为单一 `client:mcp`** | [`LIMUMCPServer.__init__`](../../interfaces/mcp-server/src/limu/mcp/__init__.py#L244)、[`resolve_client_principal`](../../core/src/limu/core/authorization/identity.py#L571) | 所有通过 MCP 接入的客户端（Hermes / Codex / Cursor）都共享同一主体 `client:mcp`，无法按具体 Agent 实施细粒度授权、撤销或审计归因；若直接允许请求参数传 `agent_id` 会重新引入身份伪造（回归 `F01`）。 | 由服务端启动配置/受保护通道绑定 `host_id` 与 `profile_id`，派生不可由工具参数篡改的 `PrincipalIdentity`（见任务 4 设计）。 |
| **GAP-S2** | **P0** | **Codex / Cursor 适配器直连上游 Hindsight `/mcp/`** | [`CursorAdapter.configure`](../../providers/hindsight/src/limu/providers/hindsight/host_adapters.py#L204)、[`CodexAdapter.configure`](../../providers/hindsight/src/limu/providers/hindsight/host_adapters.py#L257) | 当前适配代码把 Cursor 与 Codex 指向 `{api_url}/mcp/`（Hindsight 原生 MCP），且 Codex 仍含 `@modelcontextprotocol/server-everything` 占位命令。一旦按此配置接入，Agent 将**完全绕过 LIMU** 读写任意 Bank。 | 重写 `CursorAdapter` 与 `CodexAdapter` 使其接入 `limu-mcp`（带绑定身份上下文的 stdio 命令），严禁默认直连上游 `/mcp/`。 |
| **GAP-S3** | **P0** | **缺失受控共享记忆读写 MCP 工具与只读/写入分级门禁** | [`interfaces/mcp-server/src/limu/mcp/__init__.py`](../../interfaces/mcp-server/src/limu/mcp/__init__.py)、[`core/execution/operations.py`](../../core/src/limu/core/execution/operations.py) | 当前 MCP 仅暴露运维/诊断/E2E 工具，尚无受控的 `memory_recall`（只读）、`memory_retain` / `memory_update`（写副作用）工具；且一旦开放写能力，必须校验目标 Bank 属于已授权的 `Project`/`Personal`/`Agent` Namespace。 | 在 `OperationRegistry` 注册 `memory.recall`（`READ`）与 `memory.retain`/`memory.update`（`WRITE`），在 `GuardPipeline` 中强制执行 Namespace 策略解析与按次/按作用域授权。 |
| **GAP-S4** | **P1** | **授权与撤销尚未绑定 Namespace 策略与读权限撤销** | [`AuthorizationService`](../../core/src/limu/core/authorization/__init__.py)、[`AuthorizationStore`](../../core/src/limu/core/authorization/store.py) | 当前 Grant 机制仅拦截 `WRITE` 类操作（`READ_ONLY` 不走 Grant）。但在多 Agent 共享记忆场景下，撤销某个 Agent 对 `Project` 或 `Personal` Namespace 的访问权限时，需同时拦截后续**写入**（甚至可选拦截跨边界**读取**），且需要明确“长期可复用策略授权 vs 单次高危操作 Grant”的边界。 | 引入独立的 Namespace Policy / Agent Binding 注册表（由操作员受控变更），对写入实施 Grant/Capability 校验，并支持即时撤销某 Agent 的写（及指定范围读）权限。 |
| **GAP-S5** | **P1** | **MCP 部分工具 Schema 缺少 `additionalProperties: false` 与参数边界校验** | [`interfaces/mcp-server/src/limu/mcp/__init__.py`](../../interfaces/mcp-server/src/limu/mcp/__init__.py#L254-L455)、[`core/application/backup.py`](../../core/src/limu/core/application/backup.py#L211) | 1. 当前 11 个工具的 Schema 均未声明 `additionalProperties: false`，多余未声明字段会被静默忽略；<br>2. `test_restore` 将用户传入的 `target` 直接拼接进 `Path.home() / ".hindsight" / "backups" / target`，若 `target` 含 `..` 存在路径穿越风险；<br>3. `container_name` 与 `isolation_proof("container:...")` 未校验容器名格式与保留名冲突。 | 为所有 MCP 工具 Schema 启用 `additionalProperties: false`；对 `target` / `bank_id` / `container_name` 增加严格单段标识符校验与路径锚定检查。 |
| **GAP-S6** | **P2** | **工具描述与授权操作流程在跨会话 MCP 调用下可操作性不足** | [`interfaces/mcp-server/src/limu/mcp/__init__.py`](../../interfaces/mcp-server/src/limu/mcp/__init__.py) | Agent 通过 MCP 可调用 `apply_deployment` / `create_backup` / `verify_restore`，但缺少“发起授权请求（`request_authorization`）”与“查询待批准请求/已有 Grant”的只读查询工具（审批本身仍严格限定在本地交互式 `limu auth confirm/approve`，永不暴露给 MCP）。 | 可选在 `LIMUMCPServer` 补充只读的 `request_authorization` 与 `inspect_authorization`（严格只返 `request_id`/`challenge`/`state`，严禁提供 `approve` 工具）。 |

---

## 三、R3 安全改造准入/准出检查项

在启动 R3 代码实现与 R4 三工具集成前，必须满足以下硬约束：
1. **不可绕过性**：`Cursor`、`Codex`、`Hermes` 均不得以默认直连 Hindsight 原生端口/MCP 的方式完成集成验收（必须经过 LIMU）。
2. **不可自批性**：MCP 通道（任何 `client:*` 或 `agent:*`）的 `TrustLevel` 最高为 `IDENTIFIED`，永远无法获得 `APPROVER` 权限；任何由同一主体发起并试图自我批准或自我执行的调用必须被拒绝。
3. **跨边界负向测试**：每个新增的 Namespace 与记忆读写 MCP 工具都必须配备对应负向测试（跨 Agent 越权写 `Personal`、未授权写 `Project`、权限撤销后立即拒绝写入、路径穿越参数拒绝）。
