# ADR-032: 隔离边界的声明式来源（provider manifest）与 E2E 授权绑定

- 状态：Accepted（R1，2026-12-18）
- 相关：ADR-020（E2E 隔离边界）、ADR-025（原子 grant claim）、ADR-030（REV-006 信任边界）、ADR-031（隔离证明 MAC）、MEMASSURE-AUD-002 F03
- 决策：Hindsight provider 的隔离证据 = **服务端 bank 存在** + **provider 自有 manifest 显式声明 disposable**；bank 名称不参与判断。E2E 授权请求必须构建与运行侧完全相同的 plan，且运行必须使用授权时的 operation_id。

## 背景

两个实测阻塞（均来自真实运行，不是假设）：

**1. 服务端没有 purpose/tags 字段。** REV-006 把隔离证据建立在「服务端 bank 对象自带的 tags + purpose」上。Hindsight 1.3.0 的 REST 契约不满足这个前提（实测）：

- `CreateBankRequest` 的属性集合为 `background / disposition* / enable_* / mission / name / observations_mission / reflect_mission / retain_*`，**没有** `purpose`、**没有** `tags`；
- `BankListItem`（`GET /v1/{tenant}/banks` 的返回项）同样没有 `purpose` / `tags`；
- `PATCH /v1/{tenant}/banks/{bank_id}/config` 对 `purpose` / `tags` 返回 HTTP 400 `Unknown configuration fields`（可配置字段是 `disposition_*`、`mcp_server_instructions`、`observations_mission`、`recall_*`、`store_document_text` 等）；
- `GET /v1/{tenant}/banks/{bank_id}/tags` 只列出**记忆**上出现过的标签，不是 bank 的属性。

因此「把 server-side purpose/tags 设上」在服务端做不到；`banks.py` 里 `SERVER_MANAGED_FIELDS` 也早就把 `tags` 列为本地治理元数据。旧 adapter 的隔离证明因此对**任何** bank 都返回 `NOT_VERIFIABLE`——包括真正的测试 bank。实测 E2E 被 `guard.isolation` 拒绝。

**2. E2E 的授权与运行不绑定。** ADR-025 规定 grant 绑定 operation_id，且 claim 时比较 `plan_digest`。但：

- `memassure auth request` 对 `memory.e2e` 构建的 plan 是 `{operation_type, target, scope}`，与运行侧 `_e2e_plan` 的 `{operation, bank_id, host, write_probe, cleanup}` **结构不同** → digest 必然不等；
- 授权时随机生成 operation_id，运行 `memassure agent validate` 又生成一个新的 → `bind_operation_id` 检查必然失败。

结果：`memassure agent validate --grant <id>` 在设计上就无法使用通过 `memassure auth request` 获得的 grant。实测两次失败（`guard.grant` 拒绝），一次是 digest 不匹配、一次是 operation_id 不匹配。

## 决策

### 1. 隔离证据的来源

provider 的隔离证明由**两个来源共同**构成，缺一不可：

1. **实时服务端**：bank 必须存在，服务端必须可达；服务端 tags 含 `production`/`prod` 时一律判为生产（与名称无关）。
2. **provider 自有 manifest**（`memory-bank/<bank>/manifest.json`，desired-state 事实源）：必须声明 `isolation.disposable = true` 且带 `reason`；`isolation.boundary` 映射到核心的边界词汇（默认 `dedicated_test_bank`）。

manifest 的 `isolation` 块为**可选**（schema 1.0 扩展，未声明即视为非 disposable）。未在 manifest 中声明的 bank 不可被证明为隔离（`NOT_VERIFIABLE`），不是 permit。

### 1b. 路由排除（运行时强制）

即使 manifest 声明 disposable，**路由规则指向的 bank 永远不是可销毁资源**。该判定在运行时生效，且不复制规则：`providers/hindsight/.../banks.py::routed_bank_ids()` 解析 `memory-bank/ROUTING.md` 的路由表（只取「主 Bank（写入）」与「只读副 Bank（recall）」两列、反引号包裹的 bank id；标注「无 Agent 写入」的行不算路由），隔离证明据此拒绝。路由表是版本管理的事实源，解析它而不是硬编码列表，避免文档与实现漂移。

### 2. 服务端契约的诚实边界

`HindsightClient.create_bank` / `update_bank` 现在接受 `purpose` / `tags` 并随请求发送，但**明确记录**服务端会忽略它们（1.3.0 契约如此）。这保留了「契约显式、为未来服务端留门」的意图，同时不制造「服务端已持久化这些字段」的假象。

### 3. E2E 的 plan / operation 绑定

- `build_e2e_plan(...)` 提升为应用层的**公开**函数（`_e2e_plan` 保留为别名）：授权请求与运行侧必须描述同一份工作，否则 digest 不可能相等。
- `memassure auth request --operation-type memory.e2e` 使用该 plan（可用 `--e2e-host` / `--e2e-write-probe` / `--e2e-cleanup` 描述范围）。
- `memassure agent validate` 新增 `--operation-id`：运行必须使用授权时的 operation_id，grant 才能被 claim。
- SDK 的 `run_memory_e2e_test` 同步接受 `operation_id`。
- MCP 的 `run_memory_e2e_test` 工具 schema 同步接受 `operation_id`（第三个入口面；缺它则经 MCP 传入的 grant 永远无法被 claim）。

### 4. 路由不变

路由规则（`memory-bank/ROUTING.md`）不变：`memassure-e2e-test` 不出现在任何 profile 的读写路径上，只有 E2E 验证使用它；它由新增的 `memory-bank/memassure-e2e-test/manifest.json` 声明为 disposable，且不启用 seed。

## 后果

- 隔离证明不再依赖服务端不存在的字段，也不依赖 bank 名称；伪造隔离需要改 provider 的 manifest（受版本管理、可审计），而不是改一个 API 响应。
- manifest 成为隔离判断的关键输入，因此 manifest 的评审等同生产配置评审；新增 bank 不会自动成为可写目标。
- E2E 的授权链路现在端到端可用：request → confirm → approve → validate（同一 operation_id + 同一 plan digest）。
- 残余风险：manifest 与服务端 bank 的对应关系靠 `bank_id` 匹配；若有人在服务端手工创建了同名 bank，provider 会以 manifest 声明为准。缓解是 drift 检查（`banks.drift`）报告服务端存在性与 mission 差异；后续可加入「manifest 声明的 bank 必须是 provider 自己创建的」记录（如创建者标记）。
- 迁移：旧的 5 个正式 bank manifest 无 `isolation` 块 → 全部非 disposable，行为与之前一致（此前它们也拿不到证明）。新增的 `memassure-e2e-test` 是唯一带 `isolation` 块的 manifest。

## 验证

- 服务端契约（实测，Hindsight 1.3.0 @ localhost:8888）：
  - `GET /openapi.json` → `CreateBankRequest`/`BankListItem` 无 `purpose`/`tags`；
  - `PATCH /banks/{id}/config {"updates": {"purpose": ...}}` → HTTP 400 `Unknown configuration fields`；
  - `PATCH /banks/{id}` 带 `purpose`/`tags` → 响应体不含这两个字段；
  - `GET /banks/{id}/tags` → `{"items": [], ...}`（记忆标签，非 bank 属性）。
- 隔离证明（实测）：
  - `memassure-e2e-test` → `proven` / `dedicated_test_bank`；
  - `personal-bryan`、`wifi-codec` → `not_verifiable`（manifest 未声明 disposable）；
  - 不存在的 bank → `not_verifiable`（服务端无此 bank）。
- 端到端 E2E（实测，**最终树**，证据 `ev_b2b26781e0e94a838e2bdfd7b371bf96`，integrity valid，status PASS）：
  - 授权链：request `req_a9f6de1ebcb34dc4b1537b6ce5a5067d` → operation `op_501315a54ce1499a90f92cb98cb7fc36` → grant `grant_24b057f56b2444e6954176b6eb07c685`（approver `trusted_session`，plan digest `027adc9e…` 与运行侧一致）；
  - 8 个 stage 全 PASS：`api_health` / `mcp_handshake` / `tool_discovery` / `bank_access` / `retain` / `write_visible` / `recall` / `cleanup`；
  - 清理后 `fact_count = 0`、`memories total = 0`；
  - 复用同一 grant 再跑一次 → `guard.grant` 拒绝（单次使用语义正确）。
- 路由排除（实测）：`routed_bank_ids()` 解析出恰好 5 个 bank（`personal-bryan`、`hermes-ops`、`nas24501-codec`、`wifi-codec`、`protocol-knowledge`），`memassure-e2e-test` 不在其中；伪造「声明 disposable 的路由 bank」被拒（`NOT_VERIFIABLE`）。
- 负向：授权请求的 plan 与运行侧 plan 不一致时 digest 不匹配；operation_id 不一致时 `bind_operation_id` 拒绝（两次实测均拒绝）。
- 回归：`tests/negative/test_adr032_isolation_declaration.py`（11 项）全 PASS；全量 `399 passed`；`ruff check .` 通过；mypy 与基线逐条一致（168 errors，32 `import-not-found` + 136 `import-untyped`），无新增。
- 探索期残留清理：探测 API 时写入的 `probe` 类 config override 与 `entity_labels` 测试元数据已清除，测试 bank 的 override 只剩 manifest 派生的 `reflect_mission` 与标准 disposition。
