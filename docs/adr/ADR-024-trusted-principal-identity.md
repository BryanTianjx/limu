# ADR-024 — Trusted Principal Identity and the Approval Trust Boundary

- **状态**：Proposed
- **日期**：2026-12-15
- **关联审计**：MEMASSURE-AUD-002 / AUD-002-F01 / AUD-002-001
- **修订**：ADR-005、ADR-019
- **实现**：`core/src/memassure/core/authorization/identity.py`

## Context

ADR-019 要求授权的审批人来自「可信身份边界」，但没有规定这个边界是什么形状。
实现最初把它落成了「一个由调用方传入的字符串 + 一个静态的可信名字集合」：

```python
service.approve(request_id, approved_by="local-admin")
```

字符串比较无法证明调用者的身份。任何能传入 `--approved-by local-admin` 的调用方
——包括 Agent 运行时——都会被当作管理员。审批边界因此形同虚设
（MEMASSURE-AUD-002 F01）。

同时，Requester / Approver / Executor 三个角色没有可表达的分离语义：
在单一管理员账户下，Agent 侧与人类侧是同一个主体，SoD 规则无法落地。

## Decision

### 1. 主体是已验证对象，不是字符串

引入 `PrincipalIdentity`：

* `principal_id` —— 稳定标识符（如 `local:administrator`、`client:mcp`）。
* `trust_level` —— 信任等级：`untrusted` / `identified` / `trusted_local` / `trusted_session`。
* `verification` —— `VerificationContext`，记录**验证机制、时间、认证上下文摘要**，
  **不记录认证材料本身**。

`PrincipalIdentity.can_approve` 的判定依据是「是否已验证 + 信任等级 + 是否具备
approver 角色」，**与名字无关**。因此把 `principal_id` 改成 `local-admin` 不产生任何
信任。

### 2. 身份来自环境，不来自参数

`resolve_local_principal()` 从操作系统身份解析出**审批侧**主体；
`resolve_client_principal(channel)` 解析出**客户端侧**（Agent 侧）主体。

CLI、SDK、MCP 各自的 channel 由 Composition Root 固定，调用方无法选择。

`approve()` **不再接受 `approved_by` 参数**。传入即为 `TypeError`——这是有意的：
参数不是信任根。

### 3. 两个信任等级，分离「是谁」与「可信否」

| 等级 | 含义 | 可审批 |
|---|---|---|
| `untrusted` | 未建立身份 | 否 |
| `identified` | 已知是谁（客户端 / Agent 侧） | 否 |
| `trusted_local` | 经操作系统身份验证 | 是 |
| `trusted_session` | 经交互式会话验证 | 是 |

`identified` 是本 ADR 引入的关键区分：「我们知道是谁发起的」与「我们信任他做决定」
是两件事。Agent 侧主体恒为 `identified`，因此**永远不能审批**。

### 4. SoD 以主体身份表达

`assert_separation_of_duties(requester, approver, executor)` 要求三者互不相同。
审批侧的默认主体是本地操作系统用户，客户端侧是 `client:<channel>`，
因此 Agent 请求 + 人工审批的流程天然满足 SoD。

### 5. 非交互式会话不可审批

`resolve_local_principal(require_interactive=True)` 在非交互式会话
（CI runner、cron、Agent harness）下返回 `untrusted`。

### 5a. 伪终端不等于人类在场

控制终端（TTY）只是**必要条件**，不是**充分条件**（REV-003-P0-001）。
CI runner、`script` 调用、以及分配了伪终端的 Agent harness 都满足
`os.isatty`，因此仅凭 TTY 不能证明有人在场。

审批权需要第二个独立信号：操作者显式声明人类在场。

```bash
export MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed
```

该标记的值是特异的：`MEMASSURE_HUMAN_PRESENT=1` 不生效，确保设置它是
操作者的**刻意行为**，而非某个包装脚本的副作用。

| 场景 | `trust_level` | 可审批 |
|---|---|---|
| 无 TTY | `untrusted` | 否 |
| 有 TTY，无在场声明 | `trusted_local` | 否 |
| 有 TTY，有在场声明 | `trusted_session` | 是 |

没有在场声明时降级为 `trusted_local` 而非 `untrusted`，因为该会话
**确实**已被识别为本地操作系统用户——只是不能据此推断人类审批意图。

## Negative Acceptance Tests

- **NEG-AUTH-001**：Agent 自称 `local-admin` 审批必须拒绝。
- **NEG-AUTH-002**：伪造 `approved_by` 参数不能提升权限（参数已不存在）。
- **NEG-AUTH-003**：Requester 与 Approver 同一 Principal 必须拒绝。
- **NEG-AUTH-004**：无可信身份上下文时审批必须拒绝。
- **NEG-AUTH-005**：拥有伪终端但无在场声明的自动化会话不得审批。
- **NEG-AUTH-006**：调用方自行构造的 `TRUSTED_SESSION` 身份对象不得成为
  审批凭据——审批入口只接受环境解析出的身份。

测试位置：`tests/negative/test_auth_trust_boundary.py`。

## Consequences

* `AuthorizationRequest.requested_by` 与 `AuthorizationGrant.approved_by` 保留为
  **审计字段**（主体 id 字符串），另有 `requester` / `approver` 审计记录字段承载
  完整的验证上下文。二者不用于信任判定。
* `AuthorizationStore` 现在往返保存主体（而非仅名字），使跨进程的 SoD 检查有效。
* 旧调用方（`approved_by=`、`requested_by=`）必须迁移；这是有意的破坏性变更。
* ADR-005 / ADR-019 的「可信审批人」表述按本 ADR 收敛。
