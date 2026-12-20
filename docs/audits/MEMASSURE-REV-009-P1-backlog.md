# MEMASSURE-REV-009 剩余 P1 整改立项（R5–R7 + 其他问题）

审计日期：2026-12-19
对象：`BryanTianjx/memassure`（main，`01ce176` 之后）
依据：《REV-009 整改审计结论》（R1–R4 已实施，`1a67b5c` + `01ce176`）
方法：独立工程复审；以代码、调用链、负向测试、实际运行为据；不以提交说明认定关闭。

> 本文件是**立项**（backlog + 每项的修法/层/测试形状/验收标准），不是已完成声明。
> 完成标准是"负向测试在修复前失败、修复后通过，且合法输入仍通过"——见 security-finding-remediation 的三件套。

---

## 0. 范围与优先级

| 项 | 发现 | 优先 | 状态 |
|---|---|---|---|
| R5 | 证据 MAC（F-006 防伪缺口） | P1 | **已实施** `ab6d689` + 密钥路由修 `b970b43`：16 负向测试 |
| R6 | Checkpoint 外部签名/外部锚定（F-004 尾部删除防绕过） | P1 | **已实施** `ab6d689`：截断/伪造/无 MAC/外部锚点不一致/回退全覆盖 |
| R7 | 完整架构依赖矩阵（F-011 边界 + #7 原始范围） | P1 | **已实施** `ab6d689`：8 测试，实树 0 违规 |
| O1 | `read_for_operation` 用宽松 `read()`（F-008 调用点未同步） | P1（小） | **已实施** `ab6d689`（改严格 `read_events()`） |
| O2 | F-012 Host Plugin：README 展示但无独立 Distribution | P2 | **接口已定**（`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`，Proposed）；原生 Plugin 未实现。前置缺口 M1-03/M1-04/M1-05 已立项 |
| O3 | 远端 CI 以新 commit 重新取证 | 阻断级验收 | 已 push（见 §8）；远端 Run 结果待取证 |

R5/R6 共享密钥根与 HMAC 模式（已有 `MEMASSURE_ISOLATION_PROOF_KEY` 既成范式），合并一个补丁面、一次测试运行。
R7 纯测试/架构约束，不碰运行时安全路径，可独立验证。

---

## 1. R5 — 证据 MAC（把 tamper-evidence 升到可选 authenticity）

**根因**：`EvidenceStore.record_hash` 只是 SHA-256。谁能写 store 就能改记录并重算 hash，`verify` 仍过——审计已明确这不是防伪。

**修法（在拥有决策的层：evidence 写/验证路径）**
- 新 `core/contracts/keyring.py`：复用 isolation 既成范式——32 字节密钥，从 0600 文件（`MEMASSURE_EVIDENCE_MAC_KEY_FILE`）或环境变量（`MEMASSURE_EVIDENCE_MAC_KEY`）加载；拒绝组/世界可读的密钥文件；base64/hex；指纹（key id，便于轮换）。
- 新 `core/evidence/mac.py`：`HMAC-SHA256( key , canonical(record  minus {mac, mac_key_id}) )`；写入时在记录中加 `mac` 与 `mac_key_id`；验证时若配置了密钥则**必须**存在且匹配，缺失/不符 → authenticity 失败（仍报告 record_hash 结果，两者分开返回）。
- `EvidenceStore` 增可选 `mac_key_path`/配置：配置即启用 MAC；未配置 → 保持 integrity-only，`verify` 显式返回 `authenticity="integrity-only"`（不伪装成防伪）。
- **密钥不得与 store 同目录**（否则 store 写入者也能拿密钥）：代码校验密钥路径不在 evidence 目录下，否则拒绝。
- 生产部署模式下若期望 MAC 但未配置 → 按部署策略告警/拒绝（与 F-004 审计强制一致），具体由 R5 文档化策略。

**测试形状（三件套）**
- 恶意：改 payload 后重算 record_hash 但不重算 mac → verify 报 authenticity 失败。
- 等价不同编码：重写 JSON 键序/缩进但内容不变 → mac 覆盖 canonical，应仍通过（证明不是字节级比较）。
- 合法：配置密钥后写入→verify 通过；不配置→ integrity-only 标签明确。
- 密钥：0644 密钥文件 → 拒绝；密钥在 evidence 目录内 → 拒绝。

**验收**：上述测试全过；`verify_all` 对每条记录给出 `{integrity, authenticity, mac_key_id}`；core 覆盖率不低于 75%（门槛）。

---

## 2. R6 — Checkpoint 外部签名 / 外部锚定（防"重写日志+Checkpoint"）

**根因**：Checkpoint 与日志同目录、同写入者。能写日志的攻击者通常也能写 Checkpoint → 仅抬高成本，非不可能。审计要求"外部可信 Checkpoint"。

**修法（在持有"锚定信任"的层：event checkpoint）**
- 复用 `keyring.py`：Checkpoint 增加 `anchor_mac = HMAC(anchor_key, canonical(log_path, sequence, tail_digest))` + `anchor_key_id`；anchor 密钥用独立密钥根（`MEMASSURE_ANCHOR_KEY_FILE`/ENV），**且必须不在日志目录下**（代码拒绝）。
- 追加时写 anchor_mac；验证时：配置了 anchor 密钥则**必须**校验通过，缺失/不符 → 拒绝追加（fail-closed）。
- **外部锚点接口**（`ExternalAnchor`）：可选的只追加外部接收器（例如另一挂载/远端/只追加文件），记录 `(sequence, tail_digest, anchor_mac)`；验证时交叉比对——即使 Checkpoint 被伪造，外部锚点仍持有真实尾部。代码支持"外部锚点路径不在日志目录"的配置；文档明确：**同一用户能同时写密钥与锚点时仍可抵消**，真正防需 OS 隔离（另一账号）或远端/只追加服务——本轮实现本地分离密钥/锚点 + 接口，不声称已实现远端防。
- 保留无密钥的回退（开发）：不配置 anchor 时行为不变（但 `verify` 标签标明 `anchored="none"`）。

**测试形状**
- 恶意：重写日志尾部 + 重写 Checkpoint 但不重算 anchor_mac（或用错误密钥）→ 追加被拒。
- 等价不同编码：改日志文件换行/格式但链与 anchor 正确 → 应通过（证明 anchor 覆盖语义字段而非字节）。
- 合法：配置 anchor 密钥后正常追加/验证通过；外部锚点比对一致通过、不一致拒绝。
- 密钥位置：anchor 密钥在日志目录内 → 拒绝；0644 → 拒绝。

**验收**：上述全过；`integrity()` 报告增加 `anchored`/`anchor_key_id`；不引入新增依赖（stdlib hmac/hashlib）。

---

## 3. R7 — 完整架构依赖矩阵（F-011 + Issue #7 原始范围）

**根因**：当前 `test_layer_dependencies.py` 是硬编码 forbidden 列表的散落规则（rule 1–9），覆盖 domain/contracts/application/cli/core/execution/provider，但未系统覆盖 SDK/MCP、authorization/policy/evidence 内部方向，也未以"矩阵数据"统一；且缺少"架构检查器本身能否发现禁止边"的负向矩阵（有 checker 自测，但未覆盖全部包）。

**修法（测试/架构层，不碰运行时）**
- 新 `tests/architecture/dependency_matrix.py`：数据驱动矩阵——`{package: {allowed_internal_prefixes, forbidden_prefixes, allowed_exception_files}}`，覆盖：core.domain、core.contracts、core.application、core.execution、core.authorization、core.policy、core.evidence、providers.hindsight、apps.cli、interfaces.sdk、interfaces.mcp。
- 通用断言器：对矩阵每一行扫描该包所有 `.py`（含 importlib/__import__ 动态形式，复用现有 `_imports`），违规即列出。
- 负向矩阵（检查器自测）：对每个"关键禁止边"构造合成文件（静态 import、`importlib.import_module`、`__import__`），断言通用断言器**能**报出；以及合法包不报。
- 保留现有 9 条规则（避免回归），新增矩阵作为加固；文档说明矩阵与规则的关系（规则=历史断言，矩阵=完整清单）。

**验收**：全量 `pytest tests/architecture/` 通过；矩阵覆盖全部 11 个包；负向用例证明检测器有效；无新增运行时代码。

---

## 4. O1 — `read_for_operation` 严格化（F-008 调用点）

**根因**：`read_for_operation` 仍用宽松 `read()`；若查询的操作自身有损坏行，corrupt entry（operation_id 为空）被过滤，静默返回"看似完整"的结果，违反 F-008 fail-closed。
**修法**：改为调用严格 `read_events()`（损坏/链断则抛 `EventStoreError`）。现有 3 条断言（健康日志、计数、缺操作返回空）应不受影响（健康日志严格读结果同宽松读）。此项在 R5/R6 补丁面内一并改动与测试。

---

## 5. O2 — F-012 Host Plugin（产品取舍）

README 展示 Host Plugin，但五个 Distribution 无独立 Plugin Distribution。**不在本轮强行实现**（可能超出首期范围，且需宿主侧接口定义）。处理方式：在架构/交付文档中明确"已实现能力 / 通过 Skills 实现的宿主集成 / 未完成的原生 Plugin Adapter"三分，不把规划写成交付；若用户要实现，另立项（需先定宿主插件接口）。本轮只做文档纠正与一个"不过声"的文档测试（可选）。

> **2026-12-20 更新**：宿主插件**接口已定**——`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`（Proposed）定义了内部 Manifest 契约、调用契约、三层权限模型、生命周期、兼容矩阵与 8 项验证测试形状，并基于本机 Hermes 的真实插件契约（`plugin.yaml` / `register(ctx)` / capability 授予模型）而非假设。
>
> 原生 Plugin **仍未实现**，且实现依赖三个已立项的前置缺口（见 `docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md`）：
> - **M1-03** 核心层缺与入口无关的组合根工厂（CLI/SDK 各自装配，插件需要第三处复用入口）；
> - **M1-04** 插件路径的授权证明（第四条入口路径，当前无覆盖）；
> - **M1-06** 能力 → Use Case 的受信注册表（Manifest 的 `provides[].use_case` 需要受信事实源校验）。

---

## 6. O3 — 远端 CI 取证（阻断级）

本机 464 passed / ruff 0 / mypy 0 / core 81% 已实证；但 GitHub Actions 需用新 commit 重新运行才能当作远端验收。**push 需用户授权**（技能与约束：不自动 push）。待用户确认后：push → 查看 Run → 逐 job 取证（test/ruff/mypy/coverage/bandit-gate/plugin guard/compose/pep420）。

---

## 7. 完成台账（每批结束按此三段式）

1. **修了什么**：根因 → 修法 → 为什么选该层（不选更直觉修法的理由）。
2. **验证证据**：真实命令与计数（pytest 数、ruff、mypy、core 覆盖率）；标出只有语法证据的层。
3. **明确没做什么 + 原因**：需改端口签名的、目标层本机不可验证的、需用户取舍的（O2 产品范围、O3 push 授权、远端锚定残余）。

---

## 8. 执行顺序

R5+R6+O1（一个补丁面：密钥根 + MAC/签名 + 严格读）→ 测试 → R7（矩阵）→ 测试 → O2 文档 → 汇总台账 → 请求 push 授权做 CI 取证。

---

## 9. 覆盖项（非缺陷）：逐内部 Use Case 的运行时矩阵（M1-02）

**类型**：覆盖面补齐，不是缺陷修复。优先级 P1。依赖 M1-01（已完成，否则矩阵会红）。

**原因**：现有测试对 Use Case 的覆盖是**入口点抽样**（CLI 测 doctor、MCP 测 inspect_provider、SDK 测 doctor）。没有任何测试枚举全部内部 Use Case 并断言其运行时行为——这个抽样盲区正是 M1-01 藏身之处（三个 workflow 无人调用，于是无人发现它被拒绝）。

**立项内容**（完整设计见 `docs/roadmap/MEMASSURE-M1-use-case-runtime-matrix.md` §M1-02，摘要）：

- 新建数据驱动矩阵 `tests/architecture/use_case_matrix.py` + 断言测试 `tests/negative/test_use_case_runtime_matrix.py`。
- 清单 16 个（实测）：13 个入口级 Use Case + 3 个 workflow；`build_report` 不走 Executor，单列。
- 逐行断言：声明的 `operation_type` 与实际 `executor.run` 一致；副作用型无 grant 必须 `refused` 且留 evidence；非副作用型不因缺 grant 被拒；`produces_evidence` 行须留下对应 `operation_id` 的证据；结果键集合与 `tests/test_entrypoint_consistency.py` 共用 `REQUIRED_KEYS`。
- 断言器自身反向自测：合成未声明 operation_type → 必须被拒；合成"声明无副作用但申请 grant" → 断言器必须报错（证明不是空转）。
- 验收：覆盖 ≥ 16；每行至少有一条独立负向测试（不止矩阵一行）；断言器可自检。

**与 M1-05 的协同（重要）**：M1-05 的 `T-M1-05c`（注册表完整性守卫）与本矩阵**共用同一份 Use Case 清单**，应一起落地，否则"清单"会有两份事实源。两者都要求"新增 Use Case 时同步清单，否则测试失败"——这是矩阵的价值所在，也是它能防止 M1-01 类缺陷复发的机制。
