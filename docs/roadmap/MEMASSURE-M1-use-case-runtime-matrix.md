# MEMASSURE-M1 立项 — 逐内部 Use Case 运行时矩阵

| 属性 | 内容 |
|---|---|
| 立项日期 | 2026-12-20 |
| 状态 | **部分已实施**：M1-01、M1-08 已修复（2026-12-20，实测证据见各节）；其余仍为立项 |
| 依据 | 《MEMASSURE-REV-009 整改审计结论》§6.4（F-011 运行时）遗留项；本轮 O2 接口设计暴露的 T-P1/T-P2/T-P3 |
| 关联 | `docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`（§10 缺口表） |
| 方法 | 独立工程复审；以**实际运行**的逐用例探测为据，不以提交说明或测试总数认定覆盖 |

> 本文件是**立项**。完成标准是"负向测试在修复前失败、修复后通过，且合法输入仍通过"——见 `security-finding-remediation` 的三件套。

---

## 0. 一句话

REV-009 结论 §6.4 已明确：F-011 入口点的"无 grant 即拒绝"**已覆盖**（NEG-002/003/018 + `test_rev009_r1`），真正未做的是"**每个内部 Use Case 都走同一 Executor/审计**"的逐用例运行时矩阵。

**本轮实测证明：这不是"覆盖广度"问题，而是一个已经存在的真实缺陷。** 三个 workflow 命令当前**全部无法运行**。

---

## 1. 实测基线（2026-12-20）

### 1.1 环境

```
commit: b250a87 (main)
Python: 3.12.14 (项目 venv)
pytest: 9.0.3
基线: 488 passed, 2 skipped
```

> **环境注记**：本次运行前 `PYTHONPATH` 被外部 venv（`~/.hermes/installs/.../python3.14/site-packages`）污染，导致 `pydantic_core` 与 `rpds` 导入失败、pytest 收集期 2 个 error。`unset PYTHONPATH PYTHONHOME` 后基线恢复正常（488 passed）。**这不是 memassure 的缺陷**，但它污染了取证，必须先隔离再测——记录在此以免后续复核误判。

### 1.2 逐用例探测结果

探测方式：对每个内部 Use Case，用**真实** `Executor` + `AuthorizationService` + `EvidenceStore` + `JsonlEventStore` 驱动，Provider 侧用会拒绝的桩（保证不写真实 Provider），记录 `status` / `refused` / `error` / evidence 数。

| # | Use Case | operation_type | mode | status | refused | evidence | 判定 |
|---|---|---|---|---|---|---|---|
| 1 | `doctor` | `environment.doctor` | read_only | SUCCEEDED | false | 1 | ✅ |
| 2 | `inspect_environment` | `environment.inspect` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 3 | `inspect_provider` | `provider.inspect` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 4 | `diagnose_provider` | `provider.diagnose` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 5 | `inspect_memory_banks` | `provider.banks.inspect` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 6 | `validate_agent_connection` | `agent.validate_connection` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 7 | `verify_backup` | `backup.verify` | read_only | FAILED | false | 1 | ⚠️ provider 桩拒绝（非缺陷） |
| 8 | `create_backup` | `backup.create` | apply | FAILED | **true** | 1 | ✅ 正确拒绝（无 grant） |
| 9 | `test_restore` | `restore.drill` | isolated_test | FAILED | **true** | 1 | ✅ 正确拒绝（无 grant + 无隔离证明） |
| 10 | `plan_deployment(plan)` | `provider.deploy.plan` | plan | **SUCCEEDED** | false | 1 | ✅ |
| 11 | `plan_deployment(apply)` | `provider.deploy` | apply | FAILED | **true** | 1 | ✅ 正确拒绝（无 grant） |
| 12 | `run_memory_e2e_test` | `memory.e2e` | isolated_test | FAILED | **true** | 1 | ✅ 正确拒绝 |
| 13 | **`audit_workflow`** | `workflow.audit` | read_only | **FAILED** | **true** | 1 | ⚠️ M1-01 已修复；本实测因 `llama` 未运行（环境健康检查）而 FAIL，**非**授权/注册表拒绝；stack 就绪后需复跑 T-M1-01a |
| 14 | **`launch_workflow`** | `workflow.launch` | read_only | **FAILED** | **true** | 1 | ⚠️ M1-01 已修复；同上，环境健康检查 FAIL |
| 15 | **`reliability_workflow`** | `workflow.reliability` | read_only | **SUCCEEDED** | false | 1 | ✅ M1-01 已修复，本实测通过 |

> 2026-12-20 复测（栈未就绪，llama 未运行）：`workflow audit`/`workflow launch` 输出
> `fail: environment.provider.health` / `fail: environment.provider.containers`（1/2 服务健康），
> 即越过注册表与 mode contract 后卡在**环境**检查，`workflow reliability` 返回
> `SUCCEEDED`。上表 §1.2 的 mode-contract 拒绝是**修复前**证据，不再复现；本轮不把
> 环境 FAIL 记作 M1-01 缺陷。T-M1-01a 须在 stack 就绪后重新执行。

**实测拒绝原因（三个 workflow 完全相同）**：

```
the operation 'workflow.audit' declares the side effect 'write', which the
'read_only' mode does not permit (permitted: pure, read); refusing to run the
body (REV-009-F001)
```

CLI 侧同源验证（`uv run memassure workflow <name> --output json`）：

| 命令 | status | refused | exit_code |
|---|---|---|---|
| `memassure workflow audit` | FAILED | true | 3 |
| `memassure workflow launch` | FAILED | true | 3 |
| `memassure workflow reliability` | FAILED | true | 3 |

### 1.3 回归溯源

| 提交 | 行为 | 说明 |
|---|---|---|
| `128f39e`（设计基线重建） | workflow **可运行** | 当时 `policy.requires_grant(mode)` 只看模式；READ_ONLY 不需 grant，workflow 正常 |
| `b6502dc`（REV-007） | workflow **静默失效** | 引入 `OperationRegistry` + `DEFAULT_READ_ONLY_OPERATIONS`，但该集合**不含** `workflow.*`；未声明者默认 `WRITE` → 需 grant → 拒绝 |
| `1a67b5c`（REV-009 R1） | 拒绝**变得可见** | 引入 mode contract 检查，失败从"需要 grant"变成"明确的 mode.contract 拒绝"，并留下 evidence |
| `b250a87`（当前 main） | 仍然失效 | 未修复 |

**测试覆盖**：`grep -rn 'audit_workflow\|launch_workflow\|reliability_workflow' tests/` → **0 命中**。三个 Use Case 从未被任何测试驱动过。

### 1.4 为什么 REV-009 结论说"仅覆盖广度"

REV-009 §6.4 的判断针对的是 **F-011 的原始诉求**（"SDK 入口的装配边界"），结论正确——入口点级别的授权拒绝确实已覆盖。

但 REV-009 的取证方式是**入口点驱动**（CLI/SDK/MCP 的代表性用例），没有**逐内部 Use Case 枚举**。因此"workflow.* 静默失效"这个缺陷落在两次审计的缝隙里。**这正是本立项的必要性**：矩阵的价值不是形式，而是它系统性地暴露了入口点抽样覆盖不到的用例。

---

## 2. 立项项

### M1-01 — 三个 workflow 操作类型未在受信注册表声明（**P0，真实缺陷**）— **已修复**（2026-12-20）

**根因**：`core/src/memassure/core/execution/operations.py::DEFAULT_READ_ONLY_OPERATIONS` 列出了 8 个只读操作类型，**不含** `workflow.audit` / `workflow.launch` / `workflow.reliability`。`OperationRegistry.side_effect()` 对未声明者返回 `SideEffect.WRITE`（安全默认），于是 READ_ONLY 模式下这三个 workflow 被 mode contract 拒绝。

**为什么它此前不报**：在 REV-009 之前，拒绝的原因是"需要 grant"，与"workflow 应该是只读的"这件事看起来无关；REV-009 之后拒绝更明确，但仍无测试驱动这三个 Use Case，因此没人看到"workflow 命令根本跑不起来"。

**修法（在持有决策的层：受信操作注册表）**：

- 把 `workflow.audit` / `workflow.launch` / `workflow.reliability` 加入 `DEFAULT_READ_ONLY_OPERATIONS`。
- **同时**在 `core/src/memassure/core/application/workflow.py` 中把这些操作类型**提取为具名常量**（如 `WORKFLOW_AUDIT_OPERATION = "workflow.audit"`），注册表与调用点引用同一常量——避免"注册表写字符串、调用点写字符串"这种会漂移的重复。
- 确认 workflow 的**聚合体**本身不产生副作用：`_aggregate()` 只调用各 Use Case 并合并结果，它自己的 `executor.run(mode=READ_ONLY)` 不写任何东西。**这一点必须由测试证明，不能由注释断言**（见 T-M1-02）。

**为什么选这一层**：注册表是"这个操作类型允许有什么副作用"的**受信**事实源（`core/src/memassure/core/execution/operations.py` 文件头："A composition root that needs a new read-only operation adds it here in trusted code, not at the Executor call site"）。把只读声明加在 Executor 调用点会重蹈"调用方可声明"的覆辙。

**测试形状（三件套）**：

| 测试 | 断言 | 修复前预期 |
|---|---|---|
| `T-M1-01a` 三个 workflow 经真实 Executor 驱动 | `status != FAILED` 且 `refused is False` | refused=True → 失败 |
| `T-M1-01b` 副作用型 Use Case 仍被拒 | `create_backup` / `plan_deployment(apply)` / `run_memory_e2e_test` 无 grant → `refused is True` | 已通过（防"修复即放行一切"） |
| `T-M1-01c` CLI 命令端到端 | `memassure workflow audit --output json` → `status == "SUCCEEDED"`（或至少非 refused） | status=FAILED → 失败 |

**验收**：三个 workflow 在真实 Executor 下可运行；副作用用例仍被拒；CLI 三个命令退出码不再是 3。

**实施记录（2026-12-20）**

*修了什么*：
- **根因**：operation type 是裸字符串字面量，出现在两处必须一致的地方——调用点（`executor.run(operation_type=...)`）与受信注册表。没有任何机制检查二者一致。
- **修法（两层）**：
  1. **结构性**：新建 `core/src/memassure/core/contracts/operation_types.py`，把全部 16 个 operation type 命名为常量。放在 contracts 层是因为它是 application 层（调用 `executor.run`）与 execution 层（持有注册表）**共同**可依赖的唯一层——放在任一层都会倒置依赖箭头。
  2. **声明层**：注册表 `DEFAULT_READ_ONLY_OPERATIONS` 从常量派生，并加入三个 workflow 类型。
- **为什么选这一层**：注册表是"这个操作类型允许有什么副作用"的受信事实源；把只读声明加在 Executor 调用点会重蹈"调用方可声明"的覆辙（`operations.py` 文件头的原话）。而把常量放进 contracts 层，则让调用点与注册表**物理上无法**用不同的字符串。

*验证证据*：
- 新增 `tests/negative/test_m101_workflow_operation_types.py`（7 项）；**反向验证**：移除注册表里的 `WORKFLOW_AUDIT` 后 4 项失败（含护卫与 CLI 端到端），恢复后 7 项全过。护卫对`_aggregate`的参数化有盲点，故补了"入口点必须传已声明 id"的第二道检查——否则移除声明时护卫仍会绿。
- 修复前：三个 workflow 命令实测 `status=FAILED` / `refused=true` / `exit_code=3`；修复后：`refused=false`，`reliability` 为 `SUCCEEDED`，`audit`/`launch` 为 `FAILED` 但 `refused=false`——那是 provider 不可达的真实检查失败，不是授权拒绝。
- 两个 Skill 的完整链路实测跑通：`memassure workflow reliability` → `memassure report generate --output json` 产出完整报告；`memassure workflow audit` → `memassure report generate --out` 产出 `report.json` + `report.md`。
- 全量：`pytest` 488 → **507 passed**（+19）；`ruff` 0；`mypy` 0（76 files）。

*没有做什么*：
- **没有**把"每个 Use Case 都跑一遍"的完整矩阵做出来——那是 M1-02，仍是立项。本轮只修了 M1-01 这个具体缺陷。
- **没有**给 `OperationRegistry` 加完整性守卫（M1-05 的 `T-M1-05c`，含写操作的完整清单）——M1-02 与 M1-05 一起做才有共用清单，否则会出现两份事实源。
- **已加**的只是面向 M1-01 的窄护卫：`core/application` 里任何 `READ_ONLY` 的 `executor.run` 必须使用已声明为只读/纯的操作类型，并检查三个工作流入口点传给聚合体的 id 已声明。它不涵盖写操作，也不替代 M1-05 的完整性守卫。
- **环境缺陷（已修复，2026-12-20，与 M1-01 无关）**：`deploy/compose/basic/hindsight.yaml` 原来把 `${HERMES_AUTH_JSON_HOST:-}` 直接做成 bind 挂载源，默认为空，导致 `docker compose config` 报 `empty section between colons`（基础文件本身就非法），hindsight/llama 探针全部 FAIL，`memassure workflow audit --output json` 退出 1（status=FAILED，9 项环境检查 FAIL，无授权拒绝）。修法：基础文件移除该挂载，改为可选覆盖 `hindsight.auth-mount.yaml`（用 `:?` 要求变量，缺失时在配置阶段明确报错而不是等到容器创建才报），`deploy/scripts/deploy.sh` 与 `deploy/scripts/systemd-install.sh` 在变量非空时都自动带上该覆盖（并在生成/校验时设置但为空即拒绝），CI 也校验"基础单独可用 / 覆盖带路径可用 / 覆盖无变量失败闭合"。回归测试：`tests/negative/test_compose_credential_mount.py`（4 项，含真实 docker 三场景）。注意：运行中的 stack 需重新 deploy 才会从环境 FAIL 恢复（本轮只改了仓库配置，未重启服务）。

**下游影响（同一缺陷的可见后果，必须一并修好）**：两个已分发的 Skill 把这些命令当作**唯一**的执行入口，当前会直接失败：

| Skill | 依赖的命令 | 当前行为 |
|---|---|---|
| `skills/memory-acceptance-report/SKILL.md` | `memassure workflow audit --output json` | 命令 exit 3 → 交付物 `acceptance/report.json` 无法生成 |
| `skills/memory-reliability-audit/SKILL.md` | `memassure workflow reliability --output json` | 命令 exit 3 → 报告无法生成 |

这不是"Skill 文档写错了"——命令本身坏了，Skill 只是忠实地报告了失败。修复 M1-01 即同时修好两个 Skill 的可执行性。

**因此 `T-M1-01c` 必须覆盖两个 Skill 实际使用的命令**（`workflow audit` 与 `workflow reliability`），且验收应包含"两个 Skill 的步骤 1 能跑通"，否则缺陷修一半。

---

### M1-02 — 逐内部 Use Case 的运行时矩阵**本身**（**P1，覆盖面**）

**根因**：当前测试对 Use Case 的覆盖是**入口点抽样**：CLI 测 doctor、MCP 测 inspect_provider、SDK 测 doctor。没有任何一个测试**枚举**全部内部 Use Case 并断言它们的运行时行为。抽样覆盖的盲区就是 M1-01 藏身之处。

**修法（测试层，不碰运行时）**：

新建 `tests/architecture/use_case_matrix.py`（数据驱动）+ `tests/negative/test_use_case_runtime_matrix.py`：

**矩阵数据结构**：

```python
@dataclass(frozen=True)
class UseCaseSpec:
    use_case: str                  # 稳定标识
    callable: str                 # "module:function"
    operation_type: str           # 必须与 executor.run 传入的一致
    mode: str                     # read_only | plan | apply | isolated_test
    side_effecting: bool          # 期望的副作用等级
    requires_grant: bool          # 无 grant 时是否必须被拒
    produces_evidence: bool       # 是否必须留下 evidence
```

**矩阵必须覆盖全部内部 Use Case**。本轮实测识别出的清单（13 个入口级 + 3 个 workflow = 16）：

| use_case | callable | operation_type | mode | 副作用 | 需 grant | 留证据 |
|---|---|---|---|---|---|---|
| `doctor` | `doctor:doctor` | `environment.doctor` | read_only | 否 | 否 | 是 |
| `inspect_environment` | `provider:inspect_environment` | `environment.inspect` | read_only | 否 | 否 | 是 |
| `inspect_provider` | `provider:inspect_provider` | `provider.inspect` | read_only | 否 | 否 | 是 |
| `diagnose_provider` | `provider:diagnose_provider` | `provider.diagnose` | read_only | 否 | 否 | 是 |
| `inspect_memory_banks` | `provider:inspect_memory_banks` | `provider.banks.inspect` | read_only | 否 | 否 | 是 |
| `validate_agent_connection` | `integration:validate_agent_connection` | `agent.validate_connection` | read_only | 否 | 否 | 是 |
| `verify_backup` | `backup:verify_backup` | `backup.verify` | read_only | 否 | 否 | 是 |
| `create_backup` | `backup:create_backup` | `backup.create` | apply | **是** | **是** | 是 |
| `test_restore` | `backup:test_restore` | `restore.drill` | isolated_test | **是** | **是** | 是 |
| `plan_deployment(plan)` | `deployment:plan_deployment` | `provider.deploy.plan` | plan | 否 | 否 | 是 |
| `plan_deployment(apply)` | `deployment:plan_deployment` | `provider.deploy` | apply | **是** | **是** | 是 |
| `run_memory_e2e_test` | `integration:run_memory_e2e_test` | `memory.e2e` | isolated_test | **是** | **是** | 是 |
| `audit_workflow` | `workflow:audit_workflow` | `workflow.audit` | read_only | 否 | 否 | 是 |
| `launch_workflow` | `workflow:launch_workflow` | `workflow.launch` | read_only | 否 | 否 | 是 |
| `reliability_workflow` | `workflow:reliability_workflow` | `workflow.reliability` | read_only | 否 | 否 | 是 |
| `build_report` | `report:build_report` | —（不跑 Executor） | — | 否 | 否 | 否（只读证据） |

**通用断言器**（对矩阵每一行）：

1. 该 Use Case 声明的 `operation_type` 与实际 `executor.run` 传入的一致（防止注册表与调用点漂移）；
2. `side_effecting=True` 的行：无 grant → `refused is True` 且 **evidence 非空**；
3. `side_effecting=False` 的行：不因缺 grant 被拒（`refused is False`，除非因 provider 不可达等其他原因）；
4. `produces_evidence=True` 的行：执行后 evidence store 中有对应 `operation_id` 的记录；
5. 所有行：产出的 `UseCaseResult` 键集合满足 `REQUIRED_KEYS`（与 `tests/test_entrypoint_consistency.py` 共用同一常量）。

**反向矩阵（检查器自测）**：
- 构造一个合成 Use Case，其 `operation_type` 不在受信注册表 → 断言被 mode contract 拒绝（证明断言器能检出"未声明即 WRITE"）；
- 构造一个合成 Use Case，声明 `side_effecting=False` 但实际申请了 grant → 断言断言器报错（证明断言器不是空转）。

**验收**：
- 矩阵覆盖 ≥ 16 个内部 Use Case（新增用例时**必须**同步矩阵，否则有一条测试失败——这就是矩阵的价值）；
- 每个 Use Case 至少有一条对应的**独立**负向测试（无 grant 拒绝 / 证据留存），而不是只有矩阵一行；
- 断言器自身有反向自测。

---

### M1-03 — 核心层缺与入口无关的组合根工厂（**P1，O2 前置**）

**根因**：`apps/cli/composition.py::build_context` 与 `interfaces/sdk-python/.../sdk/__init__.py::MemAssure.__init__` **各自装配** Executor / AuthorizationService / EvidenceStore / EventStore。REV-009-R4 已验证二者等价，但等价性由**测试断言**保证，不是由**同一份代码**保证——两份装配代码可以各自漂移。

插件需要第三个入口。若插件自己写第三份，三个入口的漂移风险从 2 变 3。

**修法（核心层，contracts 或 application）**：

- 新 `core/src/memassure/core/composition.py`（或等价位置）：`build_core_context(...)`，参数化 provider/operations 工厂、channel、mode、部署模式、store 路径。
- CLI 的 `apps/cli/src/memassure/apps/cli/composition.py` 与 SDK 的 `interfaces/sdk-python/src/memassure/sdk/__init__.py` **改为调用它**，不再各自装配。
- 插件（同进程）**也调用它**。

**为什么这一层**：组合根是"选择实现"的地方，核心层已有 `UseCaseContext`（`core/src/memassure/core/application/__init__.py`）作为形态定义；把装配逻辑放在入口层导致每个入口一份，是当前的结构性缺陷。

**注意**：这**不是**把具体 Provider 名字放进核心。Provider 仍由调用方以工厂注入——`core` 命名一个 adapter 就违反 `tests/architecture/dependency_matrix.py`。

**测试形状**：

| 测试 | 断言 |
|---|---|
| `T-M1-03a` 三入口装配等价 | CLI / SDK / 核心工厂产出的 Executor 在同样输入下产生同样的 guard 集合、同样的 deployment_mode |
| `T-M1-03b` 核心层不命名 adapter | 核心新模块不 import 任何 `memassure.providers.*`（依赖矩阵扩展断言） |
| `T-M1-03c` 部署模式一致 | 三入口的 `deployment_mode` 来自同一信任根解析（REV-009-F002 语义保持） |

**验收**：CLI 与 SDK 改为复用核心工厂；现有 488 个测试仍全绿；依赖矩阵扩展到覆盖新模块。

---

### M1-04 — 插件路径的授权证明（**P1，O2 前置，随插件实现）**

**根因**：入口点级的"无 grant 即拒绝"已覆盖（NEG-002 CLI / NEG-003 非 CLI / NEG-018 MCP / `test_rev009_r1`）。插件是**第四条新路径**，当前不存在，因此无证明。

**修法（随插件实现落地）**：
- 插件发起的副作用操作必须与 CLI 完全同构：同样的 grant 要求、同样的 plan digest 绑定、同样的 operation_id 绑定、同样的 evidence 记录。
- 新增 `tests/negative/test_plugin_authorization.py`：插件调用 `run_memory_e2e_test` 无 grant → `refused=True` 且 evidence 非空；用 CLI 的 grant → 行为与 CLI 一致。

**验收**：插件路径的负向测试存在并通过；反向验证（移除拒绝 → 测试失败）。

---

### M1-05 — 受信注册表的死代码与重复事实源（**P2，清理**）

**根因**：REV-009 把 Executor 的授权判定从 `is_read_only(operation_type)` 改为 `side_effect(operation_type)`（后者同时承载 PURE/READ/WRITE 三态）。改造后，`core/src/memassure/core/execution/operations.py` 中三个方法**已无任何调用方**：

| 死代码 | 行 | 状态 |
|---|---|---|
| `OperationSpec.is_read_only`（属性） | 71 | 无调用方 |
| `OperationRegistry.is_read_only()` | 114 | 无调用方 |
| `OperationRegistry.is_pure()` | 118 | 无调用方 |
| `OperationRegistry.spec()` | 134 | 无调用方 |

实测：`grep -rn "is_read_only\|is_pure\b\|\.spec(" --include='*.py' core apps providers interfaces tests` → 除定义处外**零命中**。对应覆盖率空洞：`operations.py` 87%（缺 62/71/114/118/134 行）。

**为什么值得单列**：死代码不是风格问题——它保留了"只读 vs 写"这一**过时的二元模型**。新模型是三态（PURE/READ/WRITE），且 `side_effect()` 是唯一权威。留着 `is_read_only()` 会让下一个维护者以为它仍然决定授权，从而写出绕过 `side_effect()` 的调用。

**修法**：
- 删除无调用方的四个方法（或若保留 `is_read_only()`，必须让它委托 `side_effect()` 而不是读旧的 `_read_only` 集合——后者在 `OperationRegistry` 里已成冗余状态）。
- `OperationRegistry` 的 `_read_only` / `_pure` 两个集合与 `side_effect()` 的映射逻辑应收敛为**单一事实源**（当前 `_read_only` 与 `_pure` 各自独立判断，`side_effect()` 是第三个判断点）。
- 删除后 `operations.py` 覆盖率应回到 100% 附近（该文件仅 39 条语句）。

**测试形状**：
- `T-M1-06a` 受信注册表对**每个**已声明操作类型的 `side_effect()` 取值正确（对 `DEFAULT_READ_ONLY_OPERATIONS` / `DEFAULT_PURE_OPERATIONS` 的每个元素断言 `READ` / `PURE`）；
- `T-M1-06b` 未声明的操作类型 → `WRITE`（安全默认）；
- `T-M1-06c` **矩阵完整性**：每个在 `core/application/` 下调用 `executor.run()` 的 Use Case，其 `operation_type` **必须**在受信注册表中被声明（显式 READ 或 PURE）——否则该 Use Case 在只读模式下必然被拒。

> `T-M1-06c` 是矩阵的**完备性守卫**：它让"新增一个 Use Case 却忘了声明副作用等级"在测试期就失败，而不是等到有人跑那个命令时才发现。这正是 M1-01 逃过所有测试的机制。

**验收**：死代码清除；注册表成为单一事实源；新增 Use Case 未声明即测试失败。

---

### M1-06 — 能力 → Use Case 的受信注册表（**P1，O2 前置**）

**根因**：`core/src/memassure/core/execution/operations.py` 的注册表管的是"操作类型 → 副作用等级"，**没有**"插件能力 → Use Case"的映射。ADR-014-R1.2 §3.1 的 Manifest 里 `provides[].use_case` 需要一个受信事实源来校验，否则插件 Manifest 里的 Use Case 路径无人验证——插件可以声称自己暴露 `inspect_provider` 实际绑定到别的函数。

**修法**：
- 核心新增"插件能力注册表"：能力 id → (Use Case 可调用对象, 副作用等级, 是否需 grant)。
- Manifest 校验时对照该注册表；不一致 → **拒绝加载**（fail closed）。
- 注册表在受信代码里，与 `DEFAULT_READ_ONLY_OPERATIONS` 同一层。

**验收**：Manifest 声明未注册的能力 → 拒绝加载；声明的副作用等级与注册表不符 → 拒绝加载。

---

### M1-07 — 跨进程子进程的环境构造入口缺失（**P1，O2 前置**）

**来源**：ADR-014-R1.2 D4 裁决（2026-12-20）——跨进程形态允许，但**必须由核心直接拉起子进程并清空继承环境**。

**根因**：核心目前没有"以白名单环境拉起子进程"的入口。`core/src/memassure/core/execution/deployment_mode.py::resolve_deployment_mode()` 只能解析**当前进程**的环境与信任根，没有"把已解析的模式传递给子进程"的机制。跨进程插件若自己拉起子进程（D4 禁止），或即使核心拉起却继承完整环境，D4 的约束就落空。

**修法（核心层）**：
- 新增一个"受控子进程"构造入口：以**白名单**构造环境（不是"继承后删除"），核心显式传递已解析的 `ResolvedDeploymentMode` 与 `channel=plugin:<host>`；
- 子进程不得看到 `MEMASSURE_APPROVAL_CONFIRMATION`、`MEMASSURE_HUMAN_PRESENT`、`MEMASSURE_APPROVAL_CHALLENGE`（ADR-014-R1.2 §3.4 的凭据/信任标记类）；
- 插件不得控制子进程的环境变量、命令行或工作目录。

**测试形状**：
- `T-M1-07a` 白名单环境：核心拉起的子进程环境中，不含插件进程设置的任何 `MEMASSURE_*`（除核心显式传递的项）；
- `T-M1-07b` 模式显式传递：父进程为 `production` 时，子进程解析出的模式**仍为** `production`，且不依赖子进程自己的环境；
- `T-M1-07c` channel 由核心设定：插件无法让子进程冒充 `cli` / `sdk`。

**验收**：跨进程形态的环境约束可测；子进程无法继承提权变量。

---

### M1-08 — 信任根可被环境变量重定向（**P0，独立缺陷**）— **已修复**（2026-12-20）

**根因（实测，2026-12-20）**：`MEMASSURE_DEPLOYMENT_CONFIG` 可把部署信任根**重定向**到另一个 0600 文件，从而把 `production` 降级为 `basic`：

```
trusted root says production -> production
after env redirect           -> basic | source: trusted_config
```

这与 REV-009-F002 的设计意图（"环境变量只能升级不能降级"）不符：`MEMASSURE_DEPLOYMENT_MODE` 确实只影响级别方向，但 `MEMASSURE_DEPLOYMENT_CONFIG` 走的是**替换信任根**的路子——形式上没降低级别，是**换了一个更弱的主张者**。

**影响范围**：任何能影响进程环境的调用方（跨进程插件、Agent 派生的子进程、包装脚本）都能在生产部署里把强制等级降到 `basic`。而 `basic` 模式接受未签名的隔离证明、接受 BASIC guard 流水线、不要求写操作留审计轨迹——这正是 REV-009-F002/F003/F004 想防的那一组降级。

**优先级说明**：此项**不依赖 O2 是否落地**。它不是插件引入的，是当前核心就存在的可利用降级路径，只是被 D4 的跨进程裁决暴露出来。因此独立于插件工作排期。

**修法（在持有信任根的层：`core/execution/deployment_mode.py`）**：

可选方案（需评审选定其一）：

| 方案 | 做法 | 代价 |
|---|---|---|
| A | **移除** `MEMASSURE_DEPLOYMENT_CONFIG` 环境变量，只保留默认路径（`~/.config/memassure/deployment.json`） | 测试与 CI 需要改用默认路径或直接调用 `config_path=` 参数 |
| B | 保留环境变量，但**只允许指向与默认路径同一信任根**的候选（如同目录同 inode），重定向到别处 → 拒绝 | 部署灵活性受限（不能自定义路径） |
| C | 保留环境变量，但把它的作用降为**仅在没有默认路径文件时**生效（fallback），且默认路径存在时环境变量**被忽略并记录为降级尝试** | 需要定义"默认路径存在但不可读"时的行为 |

**倾向 A**：REV-009-F002 的核心主张是"环境不是信任根"。保留一条能换掉信任根的环境变量，与该主张直接冲突。代价（测试改用参数注入）已被 `resolve_deployment_mode(config_path=...)` 的现有签名覆盖——现有测试 `tests/negative/test_rev009_r4_sdk_composition_boundary.py` 已在用环境变量，改成参数注入成本很低。

**测试形状（三件套）**：
- `T-M1-08a` 恶意：信任根声明 `production`，环境指向另一个 0600 的 `basic` 文件 → 解析结果必须仍为 `production`（或按选定方案明确拒绝并 fail loud）；
- `T-M1-08b` 等价：同一信任根、同一内容，仅路径不同 → 解析结果一致；
- `T-M1-08c` 合法：默认路径的生产信任根 → 正常解析为 `production`，`source=trusted_config`。

**验收**：环境变量无法把生产部署降级为 basic；负向测试证明该路径已封堵；现有 488 测试仍全绿（改用参数注入后）。

**实施记录（2026-12-20）**

*修了什么*：
- **根因**：`MEMASSURE_DEPLOYMENT_CONFIG` **替换**了信任根本身。形式上环境变量没有"降低"级别，是换了一个更弱的主张者——但结果一样。
- **修法（方案 A 的变体）**：`MEMASSURE_DEPLOYMENT_CONFIG` 降级为 **fallback only**——只在默认信任根**不存在**时被consulted，且此时 `source` 记为 `environment`（审计可见"当时没有信任根在位"）。默认信任根存在时，该变量被忽略，且**重定向尝试被记录进 audit detail**。
- **为什么是这个修法而不是直接删掉变量**：直接删会破坏"信任根不在默认位置"的部署能力。降级为 fallback 保留了这项能力，同时消除了降级路径——**fallback 无法替换一个已存在的信任根**。而且审计里能看见"有人试过重定向"。
- **额外修的连带问题**：`tests/negative/test_rev009_r4_sdk_composition_boundary.py` 原用该环境变量注入生产信任根。修复后它依赖 fallback 路径——**测试的含义会随机器上是否装了默认信任根而漂移**。改为用既有的 `require_audit_trail=True` 参数显式表达生产要求。

*验证证据*：
- 新增 `tests/negative/test_m108_trust_root_redirection.py`（10 项）；**反向验证**：回退修复后 6 项失败（含 JSON 编码变体、fallback 语义、fail-loud），恢复后 10 项全过。
- 恶意用例覆盖：production → basic 重定向被拒；**反向**（basic → production）同样被拒（信任根是"单方决定"，环境在任何方向都无投票权）；JSON 编码变体同样被拒；重定向尝试出现在 audit detail 中。
- 合法用例保持：`MEMASSURE_DEPLOYMENT_MODE=production` 仍能升级等级；默认信任根仍正常生效；默认路径缺失时环境 fallback 仍可用但 `source=environment`。
- 全量：`pytest` 488 → **507 passed**（+19，含 M1-01 的 9 项）；`ruff` 0；`mypy` 0。

*没有做什么*：
- **没有**给 Executor 增加"显式注入 deployment mode"的参数。这本是 T-P4 / M1-07 的缺口（`Executor` 内部调 `resolve_deployment_mode()` 不带参数），本轮用既有的 `require_audit_trail` 参数绕过了测试对它的依赖，**但 Executor 仍无法在非默认路径上使用信任根**。M1-07 未动。

---

## 3. 执行顺序

| 序 | 项 | 依赖 | 性质 | 可独立验证 |
|---|---|---|---|---|
| 1 | **M1-08** | 无 | **缺陷修复（独立于 O2）** — ✅ **已完成** | 是（负向测试三件套） |
| 2 | **M1-01** | 无 | 缺陷修复 — ✅ **已完成** | 是（负向测试三件套） |
| 3 | **M1-02** | M1-01（否则矩阵会红） | 测试/覆盖面 | 是 |
| 4 | **M1-05** | 无（与 M1-01 同文件，但逻辑独立） | 清理 + 完备性守卫 | 是 |
| 5 | **M1-03** | 无 | 重构（核心装配） | 是（三入口等价测试） |
| 6 | **M1-07** | 无（O2 D4 裁决已定） | 核心新增 | 是 |
| 7 | **M1-06** | 无（O2 设计已定） | 核心新增 | 是 |
| 8 | **M1-04** | 插件实现存在 | 随插件 | 否（依赖 O2 实现轮） |

M1-01、M1-03、M1-05 可并行（不同层 / 不同关注点）。M1-04 必须等插件实现。

> **M1-08 排第一的理由**：它是一个**当前可利用的降级路径**（生产部署可被环境变量降为 basic），不依赖 O2 也不依赖任何前置项。修复它只需要改 `core/execution/deployment_mode.py` 一个文件 + 一条负向测试，收益与风险比最高。
>
> **M1-01 紧随其后**：三个 workflow 命令当前不可运行，两个已分发的 Skill 因此跑不通。

> **注意 M1-05 的 `T-M1-05c`**（矩阵完备性守卫）与 M1-02 的矩阵共用同一份 Use Case 清单：两者应当一起落地，否则"清单"会有两份事实源。

> **注意 M1-08 与现有测试的耦合**：`tests/negative/test_rev009_r4_sdk_composition_boundary.py` 目前用 `MEMASSURE_DEPLOYMENT_CONFIG` 环境变量注入信任根。若采纳方案 A（移除该环境变量），该测试需改为直接调用 `resolve_deployment_mode(config_path=...)` 或走组合根参数注入。改动前需确认没有其他测试依赖该环境变量（`grep -rn "MEMASSURE_DEPLOYMENT_CONFIG" tests/` 当前 1 处命中）。

## 4. 门禁

每批完成后必须全绿，且**测试数不应无故变化**：

```
uv run pytest -q                        # 基线 488 passed, 2 skipped
uv run ruff check .
uv run --with mypy mypy core apps providers interfaces --ignore-missing-imports
coverage report --include="*/memassure/core/*" --fail-under=75
```

新增矩阵测试会**增加**测试数（预期 +20 以上）；若测试数减少或既有测试被改弱，门禁失败。

## 5. 与 REV-009 台账的同步

| 项 | REV-009-P1-backlog 现状 | 本立项后 |
|---|---|---|
| O2 | 文档纠正已实施；原生 Plugin 未实现，ADR-014 仍 Proposed | 接口已定（ADR-014-R1.2 提案）；实现待立项；前置缺口 M1-03/M1-04/M1-06 已在本文件立项 |
| F-011 运行时 | 入口点拒绝已覆盖；"逐内部 Use Case 运行时矩阵"为覆盖广度非缺口 | **修正**：矩阵立项；且矩阵立即暴露 M1-01 真实缺陷 |

**诚实边界**：M1-01 的发现说明 REV-009 §6.4 的"非缺口"判断**不准确**——那个判断本身没错（入口点覆盖确实成立），但它对"矩阵是覆盖广度"的推断**过于乐观**。矩阵必须做，且它有实际产出。

## 6. 未决与不做的事

1. **本轮不实现插件本体**。M1-04 需要插件实现存在；插件实现属 O2 的下一轮，需用户先决策（见 ADR-014-R1.2 §13）。
2. **本轮不修 M1-03 的重构**（影响 CLI/SDK 装配层，风险高于 M1-01）。本文件只立项。
3. **矩阵不含 `report` 层的 `build_report` / `render_markdown`** 的 Executor 行为——它们**不跑 Executor**（报告是证据的消费者，NEG-022），矩阵只覆盖"跑 Executor 的 Use Case"和"只读证据的 Use Case"两类。
4. **矩阵不覆盖 Provider 适配器内部**——那是 `tests/test_adapter_contracts.py` 的职责。两套测试互补，不重叠。
5. **不声称本机绿 = 远端 CI 绿**。O3（远端 CI 取证）仍未完成，push 需用户授权。

---

**文档结束**。本文件是立项，不是完成声明。
