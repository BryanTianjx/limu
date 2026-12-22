# Brand: LIMU (formerly LIMU) — 迁移中


# MEMASSURE-AUD-002 — 全面工程审计与整改基线

- **文档编号**：MEMASSURE-AUD-002
- **版本**：R1.0
- **审计日期**：2026-12-15
- **审计对象**：`BryanTianjx/memassure`
- **审计基线**：`main` @ `128f39e79484555dcbfa4249e2f957a89a377edb`
- **审计分支**：`audit/memassure-aud-002-r1.0`
- **审计类型**：静态工程审计（Architecture / Security / Interface / Delivery）
- **总体裁决**：**Conditional Reject — 不满足 Production Release 条件**
- **整改状态**：待实施；本文件是整改基线，不是整改完成证明。

---

## 1. 执行摘要

本次审计针对 LIMU 当前主分支进行代码、架构、接口、存储、安全边界、交付和文档的一致性审查。项目已经建立模块化单体、Ports & Adapters、共享 Application Use Cases、显式授权、Evidence-first 等设计方向，并包含 CLI、SDK、MCP、Hindsight Provider 和 Skills 等交付面。

但静态审查发现，若干核心安全承诺尚未由实现可靠保证。最重要的问题不是功能缺失本身，而是**授权身份、一次性授权消费、E2E 隔离和敏感信息脱敏等安全属性存在可绕过或无法证明的路径**。因此，在 P0 问题关闭并通过负向验收之前，不应将当前实现用于生产环境，也不应宣称其已提供完整的 Memory Assurance 安全闭环。

### 1.1 关键结论

| 领域 | 结论 | 风险 |
|---|---|---|
| Authorization Trust Boundary | 不通过 | 审批主体由调用方字符串声明，无法证明可信身份 |
| Grant 生命周期与防重放 | 不通过 | 验证与消费分离，并发执行可能重复使用单次 Grant |
| E2E 隔离与生产目标保护 | 不通过 | 依赖 Bank 名称启发式，不能证明真实隔离 |
| Secret Redaction | 不通过 | Redaction OFF 路径可保留连接字符串凭据 |
| Execution / Policy | 不通过 | 安全策略没有在所有执行路径形成强制闭环 |
| Evidence / Event | 有条件不通过 | EventStore 未接入默认执行路径；Hash 不是链式防篡改证明 |
| Architecture Boundaries | 有条件不通过 | 实际导入关系与 ADR-023 的依赖规则不完全一致 |
| CLI / SDK / MCP Contracts | 有条件不通过 | MCP 参数校验不完整，入口边界需统一 |
| Provider Compatibility | 有条件不通过 | Hindsight 单 Provider 能力、错误语义和诊断结构需收敛 |
| Packaging / CI | 有条件不通过 | 独立发行包安装、依赖边界和 CI 证据不足 |
| Repository Hygiene | 不通过 | 存在个人环境/旧项目遗留内容及过期文档引用 |
| Host Plugin | 未交付 | 当前目录和 README 不能视为已实现 Host Plugin |

### 1.2 发布裁决

**Conditional Reject**：

- 禁止将当前版本标记为 Production Ready。
- 禁止将基于名称的 E2E 目标判断描述为隔离保证。
- 禁止将调用方传入的 `approved_by` 字符串描述为可信审批身份。
- 禁止将单条 SHA-256 记录描述为 Hash Chain 或不可篡改审计。
- 禁止将未接入默认路径的 EventStore 描述为已持久化完整审计事件。
- 禁止将 Host Plugin、完整兼容矩阵或完整恢复保证描述为已交付能力。
- P0 全部关闭且 Security Gate 通过后，方可重新评估发布资格。

---

## 2. 审计范围、方法与证据边界

### 2.1 审计范围

1. 核心 Domain、Contracts、Application、Execution、Authorization、Policy、Evidence 分层。
2. 授权身份、审批、Grant 生命周期、执行顺序和重放风险。
3. E2E 目标隔离、Provider 能力声明、生产资源保护和清理语义。
4. Evidence 脱敏、文件权限、原子写入、Hash 和 Event 持久化。
5. CLI、SDK、MCP 的调用路径、输入校验和结果契约。
6. Hindsight Provider 的能力声明、错误处理、命令执行和诊断。
7. 多发行包依赖、PEP 420 namespace package、CI/CD 和发布验证。
8. 个人数据、旧项目资产、部署脚本、文档与实际能力的一致性。

### 2.2 审计方法

- 以审计基线 commit 的仓库文件和目录结构为依据。
- 对关键实现路径进行静态代码检查，并与 ADR、README、测试和发行结构交叉核对。
- 将发现归类为 P0 / P1 / P2，并给出对应整改工作包、负向测试和验收 Gate。
- 不把设计文档中的目标描述当作实现证据。
- 不把测试用例存在当作测试已通过的证据。

### 2.3 证据限制

- 本轮为静态审计；**未在本轮本地执行 pytest、Ruff、类型检查或完整安装验证**。
- 基线 CI Workflow Run #1 为失败状态；已尝试读取 Job/Logs，但当前连接未提供可用步骤日志，因此**CI 失败根因未确认**。不得推测为某个具体测试或依赖问题。
- 本报告中的代码路径是审计定位点；整改时应在新代码版本中重新定位并补充行号、测试结果和运行证据。
- 本报告中的负向测试是验收要求，不代表对应测试已经实现或通过。
- 仓库当前没有既有 GitHub Issues；本次整改任务通过本报告关联新建的 Issues 追踪。

---

## 3. 严重性定义与整改原则

| 等级 | 定义 | 处置 |
|---|---|---|
| P0 — Critical | 可绕过安全边界、导致未经授权副作用、生产数据污染或敏感凭据泄漏 | 发布阻断；必须先修复并通过负向测试 |
| P1 — High | 影响架构约束、审计完整性、接口可靠性、安装/升级或交付可复现性 | 发布前关闭，或由明确风险接受记录批准延期 |
| P2 — Medium | 文档、资产治理、能力表述或非核心发布治理问题 | 按发布计划关闭；不得造成能力误报 |

整改必须遵循：

1. **Fail closed**：身份、授权、隔离、脱敏、证据写入等安全前提无法验证时，拒绝副作用或显式返回 NOT_CHECKED/FAIL。
2. **No caller-asserted trust**：调用方提供的字符串、布尔值、路径名和元数据不能自行构成可信身份、审批或隔离证明。
3. **Claim before side effect**：一次性授权必须在执行副作用前原子占用，且有并发与崩溃恢复语义。
4. **One application boundary**：CLI、SDK、MCP、Plugin 必须共享 Application Use Cases 和策略，不得形成旁路。
5. **Evidence is not a slogan**：没有实际持久化、校验和测试证据，不得声称审计完整、不可篡改或已验证恢复。
6. **Declared ≠ Tested**：声明支持不等于已经测试；未知状态必须保留 NOT_CHECKED。
7. **Docs follow implementation**：文档、ADR、README 和能力矩阵必须与可运行实现一致。

---

## 4. 详细审计发现

### AUD-002-F01 — 审批身份由调用方声明，缺少可信身份绑定

- **严重性**：P0
- **定位**：`core/src/memassure/core/authorization/__init__.py`
- **现象**：
  - `approve(..., approved_by: str, approval_source: str = "local-cli")` 接受调用方提供的审批身份字符串。
  - `DEFAULT_TRUSTED_APPROVERS` 使用静态字符串集合（例如 `local-admin`、`operator`）。
  - 自我审批判断依赖字符串比较，不能证明审批者真实身份，也不能证明审批者与 Agent 执行主体是不同的可信主体。
  - CLI / SDK 的调用参数可以携带 `approved_by`，因此参数本身不能构成信任根。
- **风险**：Agent 或非可信调用方可声明为受信任审批人，导致审批流程形同虚设。
- **整改要求**：
  1. 引入不可由普通业务参数伪造的 `PrincipalIdentity` / `ApprovalProvider`。
  2. 审批主体由本地 OS 身份、受信任交互会话或经验证的身份提供者产生。
  3. 将 Requester、Approver、Executor 明确区分，强制 Separation of Duties。
  4. CLI/MCP/SDK 不接受可覆盖可信身份的自由字符串。
  5. 审批身份、来源、时间、认证上下文摘要进入审计事件；敏感认证材料不得进入 Evidence。
- **负向测试**：
  - NEG-AUTH-001：普通 Agent 自称 `operator` 批准请求，必须拒绝。
  - NEG-AUTH-002：调用方伪造 `approved_by=local-admin`，必须拒绝或忽略该字段。
  - NEG-AUTH-003：Requester 与 Approver 为同一 Principal，必须拒绝。
  - NEG-AUTH-004：没有可验证身份上下文时执行审批，必须拒绝。
- **验收标准**：审批主体必须来自可信认证边界；测试证明所有入口无法通过传参伪造审批身份。
- **关联 ADR**：ADR-005、ADR-019。

### AUD-002-F02 — Grant 验证与消费分离，存在并发重放窗口

- **严重性**：P0
- **定位**：`core/src/memassure/core/authorization/__init__.py`；Execution 主执行路径
- **现象**：
  - `AuthorizationService.validate()` 与 `consume()` 分开调用。
  - 当前执行顺序为验证 Grant → 执行副作用 → 写 Evidence → consume Grant。
  - `AuthorizationStore` 使用 JSON 文件读-改-写与原子替换，但没有跨进程事务/锁保证。
- **风险**：两个并发进程可同时通过验证，在 Grant 消费前都执行副作用；并发更新还可能造成状态丢失。
- **整改要求**：
  1. 将 Grant 使用改为原子 Claim/Reserve/Consume 状态转换。
  2. Claim 必须在任何副作用前完成，且由存储层提供跨线程/跨进程互斥或事务保证。
  3. 为 Operation 引入幂等键，定义重复请求、超时和崩溃恢复语义。
  4. 引入 RESERVED / EXECUTING / CONSUMED / FAILED 或等价可恢复状态机。
  5. 对“授权已占用但执行未完成”的恢复流程进行显式设计，禁止简单回滚造成重放。
- **负向测试**：
  - NEG-GRANT-001：两个进程同时消费同一 max_uses=1 Grant，最多一个能获得执行权。
  - NEG-GRANT-002：进程在 Claim 后、执行前崩溃，恢复流程不得允许无审计重放。
  - NEG-GRANT-003：两个进程并发更新不同 Grant，不得丢失任一更新。
  - NEG-GRANT-004：相同幂等键重复 Apply，不得重复产生副作用。
- **验收标准**：多进程并发压力测试证明单次 Grant 至多授权一次副作用；状态恢复可审计、可测试。
- **关联 ADR**：ADR-005、ADR-019。

### AUD-002-F03 — E2E 隔离依赖 Bank 名称启发式，无法证明资源隔离

- **严重性**：P0
- **定位**：`core/src/memassure/core/application/integration.py`；`providers/hindsight/e2e.py`
- **现象**：
  - `_TEST_MARKERS` 通过 `test/probe/e2e/sandbox/tmp/scratch` 等名称片段判断目标是否隔离。
  - `is_isolated_target(bank_id)` 只依据名称，不证明实际资源身份、权限边界或命名空间隔离。
  - `specially_approved_production: bool` 是调用方可传入布尔值，不是可信审批凭证。
  - Provider capability 的 `synthetic_e2e=False` 分支仅执行 `pass`，没有可靠拒绝。
  - Hindsight Provider 静态声明 `isolated_namespaces=True`，但没有证明具体 Bank 的隔离状态。
  - Executor 主路径没有形成对 `ExecutionPolicy.assert_isolation()` / `assert_production_target()` 的强制调用闭环。
- **风险**：E2E 可能向生产 Bank 写入；名称带有 sandbox/test 的生产资源可能被误判为隔离。
- **整改要求**：
  1. 由 Provider 返回实际资源标识及可验证的 `IsolationProof`。
  2. 隔离证明至少绑定 Provider 实例、Bank/Namespace ID、资源类型、权限边界和有效期。
  3. 生产资源排除必须基于可信资源元数据/配置，不得使用名称启发式。
  4. Provider 不支持隔离或无法验证时，必须拒绝写入或明确降级为只读 NOT_CHECKED。
  5. 生产目标例外必须引用 F01 的可信审批凭证，不能使用 bool 参数。
  6. 对合成数据、TTL、清理结果、清理失败和残留数据建立证据。
- **负向测试**：
  - NEG-ISO-001：生产 Bank 命名为 `test-sandbox`，仍必须识别为生产资源并拒绝。
  - NEG-ISO-002：测试 Bank 名称不含 test/sandbox，但 Provider 提供有效隔离证明时允许按策略执行。
  - NEG-ISO-003：Provider 声明不支持隔离，E2E 写入必须拒绝。
  - NEG-ISO-004：伪造 `specially_approved_production=True` 不得绕过审批。
  - NEG-ISO-005：清理失败不得聚合为完整 PASS。
- **验收标准**：任何 E2E 写入必须持有可验证隔离证明；无法证明隔离时 Fail closed。
- **关联 ADR**：ADR-016、ADR-020。

### AUD-002-F04 — Redaction OFF 可泄漏连接字符串凭据

- **严重性**：P0
- **定位**：`core/src/memassure/core/evidence/redaction.py`
- **现象**：
  - `redact_text()` 仅在 redaction level 不是 OFF 时执行连接字符串正则脱敏。
  - `postgresql://user:password@host/db` 等 DSN 中的凭据可能在 OFF 模式保留。
  - 普通字段（例如 `database_url`）未必命中 credential key 名称规则。
  - 模块注释宣称凭据字段在任何等级均不可见，但实现与注释不一致。
- **风险**：Evidence、CLI、SDK、MCP 或异常输出泄漏数据库用户名/密码、Token 等凭据。
- **整改要求**：
  1. 将凭据识别与普通数据清理分层；任何 redaction level 都必须执行凭据级强制脱敏。
  2. OFF 仅允许关闭非敏感内容的清理，不能关闭密钥/凭据保护。
  3. 对 URL/DSN、Bearer、API Key、嵌套 JSON、异常正文和环境变量统一处理。
  4. 在 CLI、SDK、MCP、日志、Evidence、Report 所有输出边界复用同一安全脱敏层。
  5. 对未知/无法解析的敏感连接串采取保守遮蔽。
- **负向测试**：
  - NEG-RED-001：OFF 模式处理 PostgreSQL/MySQL/Redis URL，密码不得出现。
  - NEG-RED-002：嵌套 JSON 中 `database_url` 和 `token` 不得泄漏。
  - NEG-RED-003：Provider HTTP 异常正文包含凭据时，任何接口输出不得泄漏。
  - NEG-RED-004：CLI、SDK、MCP 对同一输入的脱敏结果必须一致。
- **验收标准**：所有 redaction level 下，凭据类数据均不可见；自动化泄漏扫描覆盖全部输出路径。
- **关联 ADR**：ADR-006、ADR-023。

### AUD-002-F05 — Execution 安全策略未形成强制执行闭环

- **严重性**：P0
- **定位**：`core/src/memassure/core/execution/__init__.py`；`core/src/memassure/core/application/integration.py`
- **现象**：
  - Execution 直接依赖具体 AuthorizationService、EvidenceStore、ExecutionPolicy。
  - 主执行流程未能证明所有副作用前都强制执行目标隔离、生产目标保护和可信审批。
  - E2E Application 层的部分检查不足以替代统一 Execution 边界上的强制校验。
- **风险**：不同 Use Case 或入口可能出现安全策略漏调用；策略对象存在但不代表每条执行路径都经过策略。
- **整改要求**：
  1. 建立唯一副作用执行入口，所有写操作必须经过统一 Guard Pipeline。
  2. Guard 顺序至少包含 Principal 验证、授权 Claim、Target 校验、Isolation Proof 校验、Scope 校验、幂等键检查。
  3. Guard 缺失、异常或返回未知状态时拒绝副作用。
  4. 每个拒绝决策写入可追踪 Evidence/Event。
  5. 将策略依赖改为 Ports/Contracts，由 Composition Root 注入实现。
- **负向测试**：
  - NEG-EXEC-001：绕过 CLI 直接调用 SDK/MCP Apply，必须命中相同 Guard Pipeline。
  - NEG-EXEC-002：任一 Guard 未配置或抛错，副作用不得发生。
  - NEG-EXEC-003：目标校验失败时，Provider 写 API 调用次数必须为 0。
- **验收标准**：静态架构测试和运行时负向测试共同证明无旁路副作用执行路径。
- **关联 ADR**：ADR-005、ADR-015、ADR-020、ADR-023。

### AUD-002-F06 — Grant 状态机校验不完整

- **严重性**：P1
- **定位**：`core/src/memassure/core/authorization/__init__.py`
- **现象**：显式 grant_id 解析路径在检查撤销、过期和次数耗尽后，没有统一要求 Grant 必须处于 `ISSUED` 状态。
- **风险**：REQUESTED、APPROVED、REJECTED、CONSUMED 等非可用状态可能进入不完整校验路径。
- **整改要求**：
  1. 明确 Grant 状态机和允许迁移矩阵。
  2. 验证入口采用状态白名单，只有 ISSUED（或状态机明确允许的可执行状态）可以 Claim。
  3. 所有状态变更必须原子化并记录事件。
- **负向测试**：NEG-GRANT-005：逐一提交 REQUESTED/APPROVED/REJECTED/CONSUMED/REVOKED/EXPIRED Grant，均不得执行副作用。
- **验收标准**：状态迁移矩阵覆盖率 100%；所有非法迁移和非可执行状态被拒绝。
- **关联 ADR**：ADR-019。

### AUD-002-F07 — Operation ID 默认未严格绑定 Grant

- **严重性**：P1
- **定位**：`core/src/memassure/core/authorization/__init__.py`
- **现象**：当 Grant 的 operation_id 不匹配时，仅在 metadata 中 `bind_operation_id == "strict"` 才拒绝；默认签发路径未强制 strict。
- **风险**：授权语义与 ADR-019 及 README 中“Grant 绑定 Operation”的承诺不一致。
- **整改要求**：
  1. 定义明确的 `EXACT_OPERATION` 与 `REUSABLE_PLAN` 授权模式。
  2. 默认使用 EXACT_OPERATION；复用计划必须显式配置并明确次数、目标、范围和审批语义。
  3. 授权申请、审批、执行必须展示相同的 Operation/Plan/Target 摘要。
- **负向测试**：NEG-GRANT-006：使用同一 Grant 执行不同 Operation ID，默认必须拒绝；显式可复用模式必须满足专门测试约束。
- **验收标准**：默认 Grant 与 Operation ID 精确绑定，任何复用能力都有独立策略与测试。
- **关联 ADR**：ADR-019。

### AUD-002-F08 — E2E Plan Marker 不稳定，授权计划不可复现

- **严重性**：P1
- **定位**：`core/src/memassure/core/application/integration.py`；`providers/hindsight/e2e.py`
- **现象**：
  - Application 层每次执行内部生成随机 Marker 并将其加入 Plan Digest。
  - Provider E2E 实现又独立生成 Probe Marker，Application Marker 没有传递给 Provider。
  - 缺少公开、稳定的 Plan 生成接口，授权申请阶段无法稳定获得与 Apply 一致的计划摘要。
- **风险**：审批计划与真实执行计划可能不一致；无法实现可复现的“先 Plan、后 Approval、再 Apply”闭环。
- **整改要求**：
  1. 提供 `e2e plan`、`e2e approve`、`e2e apply` 清晰流程。
  2. Plan 生成一次并持久化 Marker、Target、Provider、操作参数和 Digest。
  3. Apply 必须消费同一 Plan，不得重新生成受授权保护的字段。
  4. Provider 只接收 Application 生成的 Marker，不自行另造不一致标记。
- **负向测试**：NEG-E2E-001：Plan 后再次生成随机 Marker 或改变 Target，旧 Grant 必须拒绝；同一 Plan 原样 Apply 应可复现。
- **验收标准**：授权申请和 Apply 的 Plan Digest 一致，且所有执行参数可审计。
- **关联 ADR**：ADR-019、ADR-020。

### AUD-002-F09 — 依赖规则与 ADR-023 声明不一致

- **严重性**：P1
- **定位**：`core/src/memassure/core/execution/__init__.py`；`tests/architecture/test_layer_dependencies.py`
- **现象**：
  - Execution 直接导入具体 AuthorizationService、EvidenceStore、ExecutionPolicy。
  - ADR-023 要求 Execution/Authorization/Policy/Evidence 只依赖 Domain + Contracts。
  - 架构测试对 Provider 导入规则采用过宽豁免：遇到 `memassure.core.*` 导入时跳过，不能证明只依赖 Contracts。
  - CLI 直接导入 AuthorizationService 的路径被豁免，绕过 Application Use Case 的架构约束。
- **风险**：架构约束只是测试表象，模块耦合继续扩大，业务入口可能绕过共享 Use Case。
- **整改要求**：
  1. 为 Authorization、Evidence、Policy、Execution 定义 Port/Contract。
  2. 具体实现只在 Composition Root 组装。
  3. CLI/MCP/SDK 统一调用 Application Use Cases。
  4. 架构测试采用明确白名单，禁止宽泛跳过。
  5. 覆盖相对导入、动态导入和类型注解导入。
- **建议依赖矩阵**：

| Layer | Allowed dependencies |
|---|---|
| Domain | Standard Library |
| Contracts | Domain |
| Application | Domain + Contracts + declared application ports |
| Execution / Authorization / Policy / Evidence | Domain + Contracts |
| Provider Adapter | Contracts + Provider internals |
| CLI | Application + Renderer |
| MCP / SDK | Application API |

- **负向测试**：NEG-ARCH-001：在 Execution/Provider/CLI 中加入越权导入，架构测试必须失败。
- **验收标准**：架构测试对违规导入零豁免；ADR-023 与实际依赖图一致。
- **关联 ADR**：ADR-015、ADR-023。

### AUD-002-F10 — MCP 输入边界未执行完整 Schema 校验

- **严重性**：P1
- **定位**：`interfaces/mcp-server/src/memassure/mcp/__init__.py`
- **现象**：
  - `call_tool()` 主要检查 required 字段，未完整执行 JSON Schema 类型、枚举和 additionalProperties 校验。
  - `bool(args.get("write_probe", True))` 会将字符串 `"false"` 转换为 True。
- **风险**：非预期参数被接受；布尔语义反转可能触发写操作。
- **整改要求**：
  1. 在 MCP 边界对完整 JSON Schema 执行严格校验。
  2. 拒绝错误类型、未知枚举和未允许的额外字段。
  3. 不对字符串执行隐式 bool 转换。
  4. 将 Schema 校验失败映射为稳定的 MCP 错误响应，不进入 Application。
- **负向测试**：
  - NEG-MCP-001：`write_probe="false"` 必须报参数类型错误，不得转换为 True。
  - NEG-MCP-002：缺少必填字段、未知字段、错误枚举、错误嵌套类型均拒绝。
  - NEG-MCP-003：Schema 失败时 Application/Provider 调用次数为 0。
- **验收标准**：工具输入严格遵守声明的 JSON Schema；模糊输入不触发副作用。
- **关联 ADR**：ADR-013、ADR-015、ADR-018。

### AUD-002-F11 — EventStore 未接入默认执行路径

- **严重性**：P1
- **定位**：EventStorePort、`Executor._record_event`、CLI `build_context()`、SDK `LIMU.__init__()`
- **现象**：
  - 存在 EventStorePort Contract，但没有默认可用的持久化 EventStore 实现/组装。
  - CLI/SDK 创建 Executor 时未传入 events。
  - `Executor._record_event` 在 events 为 None 时直接 return。
  - Authorization 相关事件也可能没有持久化路径。
- **风险**：默认 CLI/SDK/MCP 使用场景无法证明操作事件已持久化；审计证据链不完整。
- **整改要求**：
  1. 实现 JsonlEventStore 或等价持久化实现。
  2. 在 Composition Root 默认注入 EventStore。
  3. 定义文件锁、原子追加、Schema Version、损坏恢复和保留策略。
  4. Event 与 Operation/Evidence 双向关联。
  5. 事件写入失败时按安全策略显式失败，不得静默丢弃。
- **负向测试**：NEG-EVENT-001：默认 CLI/SDK/MCP 执行后必须可读取对应事件；EventStore 不可写时不得静默成功。
- **验收标准**：默认运行路径的关键授权、执行、拒绝、失败事件全部持久化且可关联。
- **关联 ADR**：ADR-006、ADR-023。

### AUD-002-F12 — Evidence Hash 不是 Hash Chain，完整性承诺需收敛

- **严重性**：P1
- **定位**：`core/src/memassure/core/evidence/store.py`
- **现象**：
  - 当前 `record_hash` 是单条记录 SHA-256。
  - 未发现前序记录 Hash 链接、HMAC/签名或外部不可变锚定。
  - 拥有文件写权限的主体可以修改记录并重新计算 Hash。
  - 文件权限设置错误可能被静默忽略；临时文件写入后再 chmod 存在短暂权限窗口。
- **风险**：用户可能将内容校验误解为防篡改审计；本地攻击者可重写记录并重算 Hash。
- **整改要求**：
  1. R1 阶段明确将能力表述为单条记录完整性校验，不宣称不可篡改。
  2. 后续版本实现带前序 Hash 的链式记录，并处理并发追加。
  3. 如需抵御本地高权限攻击者，另行设计 HMAC/数字签名、密钥管理和远程锚定。
  4. 文件创建时即使用 0600，目录使用 0700；权限设置失败必须 fail closed。
  5. 增加 fsync、目录 fsync、崩溃恢复和篡改检测测试。
- **负向测试**：NEG-EVID-001：修改历史记录后重算单条 Hash，不得通过链完整性验证；权限设置失败必须显式失败。
- **验收标准**：文案准确区分 checksum、hash chain、tamper evidence 和 immutability；实现与承诺一致。
- **关联 ADR**：ADR-006、ADR-023。

### AUD-002-F13 — OperationContext 缺少严格状态转换约束

- **严重性**：P1
- **定位**：`core/domain/operation.py`
- **现象**：OperationContext 为可变 dataclass，状态更新方法没有完整限制合法状态迁移，终态可被再次改变的风险需要封闭。
- **风险**：操作生命周期证据可能出现不一致或被后续代码覆盖。
- **整改要求**：定义状态迁移表；终态不可逆；非法迁移返回明确错误；所有状态变化记录事件。
- **负向测试**：NEG-OP-001：SUCCEEDED/FAILED/CANCELLED 后再次 mark_running 或转换到其他终态必须拒绝。
- **验收标准**：状态迁移表覆盖所有枚举组合；非法迁移测试全通过。
- **关联 ADR**：ADR-004、ADR-006。

### AUD-002-F14 — Hindsight Provider 错误与命令边界不够稳健

- **严重性**：P1
- **定位**：`providers/hindsight/`，重点关注 `health()`、`list_banks()`、`command.py`、`metrics.py`、`diagnostics.py`
- **现象**：
  - `health()` 通过错误文本包含 fail/error/unhealthy 等词判断状态，错误分类脆弱。
  - `list_banks()` API 出错时可能返回空列表，混淆“无 Bank”和“服务故障”。
  - `ssh_dir_exists_cmd()` 将路径拼接进 SSH Shell 命令字符串，路径转义和参数化不足。
  - HTTP 错误正文进入异常的路径需要统一脱敏。
  - metrics.py / diagnostics.py 文件职责过重，采集、计算、聚合、报告耦合。
- **风险**：诊断误报、错误状态被隐藏、命令注入或凭据进入异常日志。
- **整改要求**：
  1. 使用结构化 Provider Error Taxonomy，不解析自由文本决定健康状态。
  2. 区分空结果、权限拒绝、网络故障、服务故障和 Schema 不兼容。
  3. Shell 命令采用参数化/固定脚本，禁止未经安全处理的用户路径插值。
  4. Provider 异常进入统一脱敏层。
  5. 拆分 metrics / diagnostics 的职责模块。
  6. 当前仅声明 Hindsight Provider 已支持，不得宣称多 Provider 已实现。
- **负向测试**：NEG-HIN-001：恶意路径字符不得改变远端命令语义；NEG-HIN-002：API 故障不得伪装为空 Bank 列表；NEG-HIN-003：错误正文含 Token 时不得泄漏。
- **验收标准**：Provider 故障语义结构化、路径参数安全、错误输出统一脱敏。
- **关联 ADR**：ADR-003、ADR-017、ADR-023。

### AUD-002-F15 — 五个发行包的依赖和独立安装边界不清

- **严重性**：P1
- **定位**：`pyproject.toml`、各发行子项目配置、`interfaces/sdk`、`interfaces/mcp-server`、`providers/hindsight`
- **现象**：
  - SDK 默认工厂会引入 Hindsight Provider，但 SDK 发行依赖边界未充分证明。
  - MCP 依赖 SDK，而独立安装 MCP 时可能没有 Provider 依赖。
  - 五个独立发行包共享 PEP 420 implicit namespace，需要验证安装顺序和文件共存行为。
- **风险**：包安装成功但运行时缺模块；依赖隐式来自开发环境，导致客户环境不可复现。
- **整改要求**：
  1. 明确 core/cli/provider/sdk/mcp 的必需依赖和 optional extras。
  2. 明确 SDK 是否默认包含 Hindsight Provider；若为可选，默认工厂应给出可操作错误。
  3. MCP 的依赖声明必须覆盖其实际运行所需 Provider 或明确插件安装方式。
  4. 在全新虚拟环境逐包构建、安装、导入、运行 smoke test。
  5. 测试不同安装顺序、卸载单包和版本冲突。
- **负向测试**：NEG-PKG-001：独立安装每个发行包后执行其公开入口；NEG-PKG-002：不安装可选 Provider 时必须清晰失败，不得 ImportError 泄漏内部细节；NEG-PKG-003：不同安装顺序不得覆盖/破坏 namespace。
- **验收标准**：五个发行物均有独立安装证据和依赖清单；PEP 420 安装矩阵通过。
- **关联 ADR**：ADR-002、ADR-003、ADR-017、ADR-021。

### AUD-002-F16 — E2E 阶段失败统一降级 WARN，严重性映射不足

- **严重性**：P1
- **定位**：`core/src/memassure/core/application/integration.py`
- **现象**：部分关键 API health / write probe 阶段失败统一转换为 WARN，未按失败性质和安全影响区分 FAIL。
- **风险**：关键验证失败但整体结果仍可能被误读为可接受。
- **整改要求**：定义阶段级 Severity Mapping；身份、隔离、写入验证、清理等关键步骤失败应为 FAIL 或 REFUSED；非关键诊断缺失可为 WARN/NOT_CHECKED。
- **负向测试**：NEG-E2E-002：关键写入探针失败不得聚合为 PASS/WARN-only 的成功结论。
- **验收标准**：所有 E2E 阶段有明确严重性定义及聚合测试。
- **关联 ADR**：ADR-004、ADR-020。

### AUD-002-F17 — Report 版本指纹与兼容性采集不完整

- **严重性**：P1
- **定位**：SDK `generate_report` 及 Compatibility Matrix 相关实现
- **现象**：报告主要固定 `contract_version="1.0"`，其他版本字段默认 NOT_CHECKED；实际采集范围不足以支持完整兼容结论。
- **风险**：报告无法复现运行环境；用户可能误认为兼容矩阵已被实测。
- **整改要求**：
  1. 定义 CLI/Engine、Contract、Provider Adapter、Provider Server、Host、MCP、OS/Runtime 等指纹字段。
  2. 每个字段标记来源、采集时间、是否实测及可信度。
  3. 区分 Declared / Tested / Unsupported / NOT_CHECKED。
  4. 无法获取版本或 Digest 时保留 NOT_CHECKED，不得猜测。
- **负向测试**：NEG-COMP-001：缺失关键版本指纹时报告不得标记完整兼容 PASS；NEG-COMP-002：声明支持但未测试的版本组合不得显示 Tested。
- **验收标准**：报告可追踪版本证据来源，兼容结论可复现。
- **关联 ADR**：ADR-017、ADR-022。

### AUD-002-F18 — 个人数据、旧项目遗留和文档引用需清理

- **严重性**：P1
- **定位**：
  - `memory-bank/personal-bryan/seed.md`
  - `memory-bank/ROUTING.md`
  - `memory-bank/hermes-ops/`
  - `nas24501-codec/`
  - `wifi-codec/`
  - `memory-bank/README.md`
  - `deploy/scripts/deploy.sh`
  - `.gitignore`
- **现象**：
  - 仓库中包含个人上下文、Bank 路由、Agent Profile/运行环境信息及旧协议项目资产。
  - memory-bank README 仍引用旧 `pip install -e .`、`hindsight-memory --help`、`hindsight-memory provision` 等旧命令。
  - deploy 脚本引用不存在的 `toolkit/scripts/hindsight_backup_cron.sh`。
  - .gitignore 对部分环境文件、缓存、覆盖率和日志产物的覆盖需加强。
- **风险**：个人/环境信息进入产品仓库；文档误导用户；部署/升级备份 Gate 引用失效脚本。
- **整改要求**：
  1. 逐项分类个人数据、产品模板、旧项目资产和迁移资料。
  2. 个人运行数据迁移至独立私有配置仓库；产品仓库仅保留脱敏模板。
  3. 删除、归档或隔离与 LIMU 无关的旧项目资产；先保留迁移清单和来源追踪。
  4. 更新 README、memory-bank 文档和部署脚本，移除不存在的命令/路径。
  5. 加强 .gitignore，并增加 Secret/PII 扫描。
- **负向测试**：NEG-REPO-001：产品发布包不得包含个人运行配置、Bank 路由或旧项目私有资产；NEG-REPO-002：文档中的命令和脚本引用必须可解析/可执行。
- **验收标准**：发布树不包含个人运行数据；所有文档命令和部署引用均有验证证据。
- **关联 ADR**：ADR-001、ADR-021、ADR-023。

### AUD-002-F19 — Host Plugin 当前为占位内容，产品能力状态需纠正

- **严重性**：P2
- **定位**：`plugins/README.md`；`integrations/hermes/README.md`
- **现象**：相关目录主要为说明文档，未形成可安装、可运行、可验证的 Host Plugin。
- **风险**：README 或路线图把 planned 能力误报为已交付。
- **整改要求**：将 Host Plugin 明确标记为 Planned；定义宿主适配器 API、权限模型、生命周期和兼容矩阵；实现后再更新能力状态。
- **负向测试**：NEG-PLUGIN-001：能力矩阵不得把只有 README 的 Plugin 标记为 Implemented/Tested。
- **验收标准**：产品能力表严格区分 Implemented / Planned / Tested。
- **关联 ADR**：ADR-011、ADR-014、ADR-015。

### AUD-002-F20 — CI/CD 缺少发行与安全 Gate，当前失败原因未确认

- **严重性**：P1
- **定位**：`.github/workflows/ci.yml`
- **现象**：
  - 当前 CI 包含 Python 3.12、uv、compileall、pytest、Ruff、CLI help/version、Docker Compose config 和 Shell syntax 等检查。
  - 尚缺少独立发行包构建/安装、PEP 420 安装顺序、依赖漏洞扫描、静态安全分析、类型检查、覆盖率门槛、真实 Provider 集成、升级恢复/故障注入和 OS 矩阵。
  - 基线 Run #1 失败，但本轮无法取得可用 Job Logs，根因未知。
- **风险**：发布包可能无法独立安装；安全回归、升级恢复和跨平台问题可能漏检。
- **整改要求**：
  1. 首先重新运行 CI 并获取完整 Job Logs，记录真实失败根因。
  2. 为五个发行包建立 clean environment build/install/import/smoke jobs。
  3. 增加 dependency audit、静态安全检查、类型检查和覆盖率门槛。
  4. 增加 Provider Contract Tests、故障注入、Backup/Restore Drill 和升级回归。
  5. 按支持声明建立 Linux/Windows/macOS 矩阵；未支持平台明确标注。
  6. 将 P0 负向测试作为 required release gate。
- **负向测试**：NEG-CI-001：任一 P0 负向测试失败，Release Gate 必须失败；NEG-CI-002：独立发行包安装失败不得被聚合为 CI PASS。
- **验收标准**：CI 失败有可追踪日志；所有发布 Gate 有可重复执行记录和工件。
- **关联 ADR**：ADR-017、ADR-022、ADR-023。

---

## 5. 整改工作包与 GitHub Issue 映射

本轮将审计发现归并为 12 个可执行工作包。Issue 是整改追踪入口；本报告是统一基线，Issue 不应各自重新定义审计结论。

| Task ID | Priority | GitHub Issue | 覆盖发现 | 主要交付 |
|---|---|---|---|---|
| AUD-002-001 | P0 | [AUD-002-001](https://github.com/BryanTianjx/memassure/issues/1) — Authorization Trust Boundary & Principal Identity | F01 | 可信身份、审批提供者、SoD、负向测试 |
| AUD-002-002 | P0 | [AUD-002-002](https://github.com/BryanTianjx/memassure/issues/2) — Grant Lifecycle, Atomic Claim & Replay Protection | F02/F06/F07 | 原子 Claim、状态机、幂等、防并发重放 |
| AUD-002-003 | P0 | [AUD-002-003](https://github.com/BryanTianjx/memassure/issues/3) — E2E Isolation Proof & Production Target Guard | F03 | IsolationProof、生产目标排除、清理证据 |
| AUD-002-004 | P0 | [AUD-002-004](https://github.com/BryanTianjx/memassure/issues/4) — Credential Redaction Must Be Enforced at Every Level | F04 | 强制凭据脱敏、全入口输出测试 |
| AUD-002-005 | P0 | [AUD-002-005](https://github.com/BryanTianjx/memassure/issues/5) — Unified Execution Guard Pipeline | F05/F16 | 唯一副作用入口、Guard 顺序、失败关闭 |
| AUD-002-006 | P1 | [AUD-002-006](https://github.com/BryanTianjx/memassure/issues/6) — Evidence Integrity & Persistent Event Store | F11/F12/F13 | EventStore、Hash 语义、状态机、文件安全 |
| AUD-002-007 | P1 | [AUD-002-007](https://github.com/BryanTianjx/memassure/issues/7) — Enforce Ports-and-Adapters Dependency Rules | F09 | Port 重构、严格架构测试、依赖矩阵 |
| AUD-002-008 | P1 | [AUD-002-008](https://github.com/BryanTianjx/memassure/issues/8) — CLI / SDK / MCP Contract and Input Validation | F08/F10 | 可复现 Plan、严格 MCP Schema、契约一致性 |
| AUD-002-009 | P1 | [AUD-002-009](https://github.com/BryanTianjx/memassure/issues/9) — Hindsight Provider Error, Command and Capability Audit | F14 | 结构化错误、安全命令、Provider 边界 |
| AUD-002-010 | P1 | [AUD-002-010](https://github.com/BryanTianjx/memassure/issues/10) — Independent Distribution Packaging & Install Matrix | F15 | 五包构建安装矩阵、PEP 420 验证 |
| AUD-002-011 | P1 | [AUD-002-011](https://github.com/BryanTianjx/memassure/issues/11) — Remove Personal Runtime Data and Legacy Repository Artifacts | F18 | 个人数据隔离、旧资产清理、文档脚本修复 |
| AUD-002-012 | P1 | [AUD-002-012](https://github.com/BryanTianjx/memassure/issues/12) — CI/CD Release Gates and Product Capability Accuracy | F17/F19/F20 | CI 根因、Release Gates、版本指纹、能力状态 |

### 5.1 依赖关系

- **M0 — Security Gate**：001 → 002 → 003/004/005。001/002/003/004/005 全部通过前，不得允许生产副作用。
- **M1 — Architecture & Audit Gate**：006/007。确保审计事件、Evidence 和架构边界可信。
- **M2 — Interface & Provider Gate**：008/009/010。确保入口、Provider 和发行包可复现。
- **M3 — Repository & Release Gate**：011/012。确保发布资产干净、CI 和能力声明准确。

建议实施顺序：先完成 M0；M1 与 M2 可在不破坏安全前提下并行；M3 在前述实现稳定后完成。任何 P0 发现都不能通过降低测试覆盖或更改文案来关闭。

---

## 6. 统一验收 Gate

### G0 — Security Gate（发布阻断）

必须全部满足：

- 审批身份来自可信 Principal，不可通过参数伪造。
- Requester / Approver / Executor 的职责分离有可验证策略。
- Grant 原子 Claim 在副作用之前完成；并发和崩溃恢复测试通过。
- Grant 状态和 Operation ID 绑定规则明确且默认严格。
- E2E 写入具有 Provider 返回的隔离证明；生产资源默认拒绝。
- 所有 redaction level 下凭据不可见。
- 所有入口共享唯一 Execution Guard Pipeline。
- Guard 失败、未知或缺失时不发生副作用。

### G1 — Architecture & Evidence Gate

- ADR-023 依赖矩阵由严格架构测试验证，无宽泛豁免。
- EventStore 默认注入并持久化关键事件。
- Evidence 文件权限和原子写入符合安全要求。
- Hash 能力表述与实现一致；如宣称 Hash Chain，必须有前序链接和篡改测试。
- Operation 状态机拒绝非法迁移。

### G2 — Interface & Provider Gate

- MCP 输入严格执行 JSON Schema，类型错误不进入 Application。
- CLI/SDK/MCP 相同 Use Case 的核心结果语义一致。
- E2E Plan / Approval / Apply 使用相同且稳定的 Plan Digest。
- Hindsight Provider 错误结构化、命令参数安全、输出脱敏。
- 未实测的 Provider/Host 组合显示 NOT_CHECKED。

### G3 — Packaging & Release Gate

- 五个发行包均完成 clean environment 构建和安装测试。
- PEP 420 namespace 在不同安装顺序下通过。
- 依赖审计、静态安全、类型、覆盖率和 Provider Contract Gate 通过。
- Backup/Restore Drill 和升级故障注入有真实证据。
- 发布包不包含个人运行数据或无关旧项目资产。
- Host Plugin 等未实现能力明确标记 Planned。
- README、PRD、SAD、ADR、CLI help 和发行元数据一致。

---

## 7. 关闭规则与证据要求

每个 GitHub Issue 关闭前必须提供：

1. **代码定位**：整改文件、关键类/函数和最终 commit SHA。
2. **设计追踪**：关联 ADR/PRD/SAD 的修订记录；若偏离原 ADR，先提交 ADR 变更。
3. **测试证据**：新增负向测试 ID、测试代码路径、命令、环境、结果。
4. **副作用证明**：对拒绝路径，证明 Provider 写 API 未被调用；对授权路径，证明 Grant Claim 唯一。
5. **运行证据**：CI Run URL、Job 名称、完整结果；不得仅贴本地“通过”截图。
6. **风险说明**：未解决项、NOT_CHECKED 项和已接受风险。
7. **文档同步**：README/能力矩阵/用户文档不得保留与实现矛盾的承诺。

Issue 状态建议：

- Open：尚未整改。
- In Progress：有实现，但未通过全部验收。
- Closed：代码、负向测试、CI 证据和文档同步全部完成。
- 不允许仅因“设计文档已更新”而关闭代码安全缺陷。

---

## 8. 当前能力声明边界

基于本次审计基线，能力声明必须遵循：

| 能力 | 当前状态 | 对外表述限制 |
|---|---|---|
| Hindsight Provider | 已有实现，仍需兼容性与安全整改 | 仅声明当前适配器，不宣称多 Provider |
| CLI / SDK / MCP | 已有代码，安全/契约整改未完成 | 不宣称安全闭环已通过 |
| Skills | 已有 8 个任务 Skill | 不等于 Host Plugin |
| Host Plugin | Planned / 文档占位 | 不得标记为已交付 |
| Authorization | 已有基础实现，P0 缺陷 | 不得宣称可信审批和防重放已满足 |
| E2E | 已有流程实现，隔离证明不足 | 不得宣称生产安全沙箱 |
| Evidence | 已有单记录 Hash 实现 | 不得宣称 Hash Chain / 不可篡改 |
| Event Audit | 默认路径未证明持久化 | 不得宣称完整事件审计 |
| Compatibility Matrix | 采集不完整 | 未验证组合必须 NOT_CHECKED |
| Backup / Restore | 有相关流程资产 | 未完成真实恢复演练不得宣称已验证可恢复 |

---

## 9. 审计最终结论

LIMU 已具备可继续工程化的架构基础，但当前实现与其核心安全承诺之间仍存在实质差距。项目定位应继续坚持 Agent Memory Engineering / Assurance 的工程方向；产品价值不能只依赖 Hindsight 部署封装，而应通过可验证的授权、隔离、事件审计、Evidence 完整性、兼容性和恢复演练形成差异化。

**最终裁决：Conditional Reject。**

重新评审的最低条件：

1. AUD-002-001 至 AUD-002-005 全部关闭，G0 Security Gate 通过。
2. AUD-002-006 至 AUD-002-010 完成并通过 G1/G2。
3. AUD-002-011 至 AUD-002-012 完成，G3 Release Gate 通过。
4. 重新执行完整工程审计；不能直接将本报告中的整改声明视为通过证据。

---

## 10. 变更记录

| Version | Date | Changes |
|---|---|---|
| R1.0 | 2026-12-15 | 首次形成全面工程审计与整改基线；基于 main @ `128f39e79484555dcbfa4249e2f957a89a377edb`；建立 20 项发现、12 个整改工作包及 G0-G3 验收 Gate。 |
