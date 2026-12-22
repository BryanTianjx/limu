# Brand: LIMU (formerly LIMU) — 迁移中


# MEMASSURE-AUD-001 — 产品定义与接口架构审计报告

- **文档编号**：MEMASSURE-AUD-001
- **版本**：R1.0
- **审计对象**：LIMU 产品定义、CLI 命令规范、多入口分发映射、独立版本体系及 Slogan 体系
- **关联基线**：LIMU Design Baseline R1.0
- **审计状态**：审计完成；整改待评审
- **建议裁决**：Conditional Accept（有条件接受）
- **日期**：2026-12-14

## 1. 执行摘要

本次审计认为，提案在产品定位、工程师优先 CLI、多入口接口统一、独立版本管理和商业价值表达方面方向正确，值得作为 LIMU 产品定义 R1.1 的核心输入。但当前版本不宜直接标记为正式 PRD/SAD Accepted 基线。

主要阻断点集中在五个方面：

1. 执行模式没有形成覆盖 CLI、SDK、MCP 和 Plugin 的统一安全约束。
2. 授权签发主体与执行主体边界不清，存在 Agent 自我授权风险。
3. Operation 状态、检查结果和进程退出码需要独立建模。
4. Agent E2E 验证和恢复演练的隔离、数据污染及清理边界不足。
5. 多入口的调用关系必须收敛到共享 Application Use Cases，不能通过 CLI/MCP/Plugin 形成授权绕行。

本报告逐项给出发现、影响、修订任务、文档映射和负向验收测试。所有任务均为设计整改建议，不代表已实施。

## 2. 审计范围与方法

### 2.1 审计范围

- 产品类别、市场定位和品牌命名关系。
- CLI 命令层级、执行模式、机器输出和退出码。
- Rust Core、Python SDK、MCP Server、Skills、Host Plugins 的命名和调用关系。
- Operation、Authorization、Evidence、Report 核心契约。
- Provider / Host / Contract / Component 独立版本管理。
- E2E 验证、备份检查和隔离恢复的安全边界。
- 中英文 Slogan 的准确性和承诺边界。

### 2.2 不在本次审计范围

- 对现有仓库代码进行实现核验。
- 对 LIMU、忆验及相关包名进行商标、域名或注册可用性法律核验。
- 对 Hindsight 任意版本、Hermes/Cursor/Codex 任意版本作兼容性背书。
- 证明 Rust/Python 混合实现优于单语言实现。
- 证明产品已经达到 Production Ready、企业 SLA 或任何合规认证。

### 2.3 审计判定原则

- **P0**：可能破坏核心安全边界、契约一致性或导致错误的生产操作。
- **P1**：影响可维护性、兼容性、交付可复制性或接口稳定性。
- **P2**：影响表达准确性、可用性或文档完整性。
- 设计通过不等于实现通过；声明兼容不等于测试兼容。
- `NOT_CHECKED` 不得被解释为 `PASS`。

## 3. 总体审计结论

| 维度 | 结论 | 说明 |
|---|---|---|
| 产品定位与价值主张 | 通过 | 工程平台类别与 Production Assurance 市场主张可形成互补 |
| CLI 命令体系 | 有条件通过 | 命令层级合理，执行模式和退出码需形成正式契约 |
| 多入口分发 | 有条件通过 | 入口集合合理，调用路径和包名需明确 |
| 独立版本体系 | 有条件通过 | 原则正确，兼容性声明与实际验证证据需区分 |
| 授权安全 | 不通过，整改阻断 | 授权签发主体、计划绑定和防重放机制缺失 |
| E2E / Restore 隔离 | 不通过，整改阻断 | 沙箱、数据污染、清理失败处理不充分 |
| Slogan 体系 | 通过，局部修订 | 恢复相关表达应避免绝对化 |
| 与 R1.0 架构一致性 | 有条件通过 | 需要更新 PRD/SAD/ADR，不可只增加 CLI 文档 |

## 4. 详细审计发现

### MA-001 — 执行模式与命令语义未形成统一规则

- **严重性**：P0
- **现象**：全局规则称有副作用命令默认 `--plan`，但命令表又将只读、Plan、Apply 和沙箱 Apply 混合定义；部分命令没有明确适用模式。
- **风险**：不同入口可能对同一 Use Case 采用不同授权策略；参数默认值可能被误认为安全边界。
- **整改要求**：
  1. 将 Read-only、Plan、Apply 定义为操作语义，而不是仅定义为 CLI 参数。
  2. `--plan` 与 `--apply` 互斥；只读命令不要求选择模式。
  3. Apply 必须由统一 Application Policy 强制校验授权。
  4. SDK/MCP/Plugin 调用不得绕过同一策略。
- **文档映射**：PRD-001、SAD-001；ADR-004、ADR-005、ADR-016。
- **整改任务**：R11-T01。
- **负向验收**：
  - `--plan --apply` 同时出现必须拒绝，且不产生副作用。
  - 未提供授权调用 Apply 必须拒绝。
  - 通过 MCP/SDK 直接调用同一 Apply Use Case，未授权时必须同样拒绝。
  - Read-only 命令不得因缺少 `--plan` 而失败。

### MA-002 — 授权签发与执行信任边界不明确

- **严重性**：P0
- **现象**：`auth grant --op <op_id>` 未定义谁有权签发，存在 Agent 自我批准风险。
- **风险**：显式授权形同虚设；计划被修改后可能复用旧授权。
- **整改要求**：
  1. 分离 Authorization Request、Approval、Grant、Execution。
  2. Grant 绑定 `operation_id`、`target_id`、`plan_digest`、`allowed_scope`、`expires_at`、`max_uses`、`approved_by` 和 `approval_source`。
  3. 只有可信审批主体可以批准；普通 Agent/MCP Client 不得自我批准。
  4. 计划摘要变化、目标变化、范围变化或过期时授权失效。
  5. 定义撤销、一次性消费、防重放和审计记录。
- **文档映射**：PRD-001、SAD-001；ADR-005；新增 ADR-019。
- **整改任务**：R11-T02。
- **负向验收**：
  - 普通 Agent 身份调用 approve 必须拒绝。
  - 对批准后的计划修改任一受保护字段，再 Apply 必须拒绝。
  - 将 Grant 用于不同 Target 必须拒绝。
  - 过期、撤销或已消费的一次性 Grant 再使用必须拒绝。
  - 授权拒绝事件必须写入审计证据，不得记录为执行成功。

### MA-003 — Operation、Check Result 与 Exit Code 语义混用风险

- **严重性**：P0
- **现象**：提案引入退出码，但没有给出与 Operation 状态、检查结果之间的完整映射。
- **风险**：CI 门禁错误放行；执行成功但检查 WARN 时可能错误返回 0。
- **整改要求**：
  1. Operation Status 独立描述执行生命周期。
  2. Check Result 独立表达 PASS/WARN/FAIL/NOT_CHECKED。
  3. CLI Exit Code 只表达进程级摘要。
  4. 明确多个结果并存时的退出码优先级。
- **文档映射**：PRD-001、SAD-001；ADR-004、ADR-006；新增 ADR-018。
- **整改任务**：R11-T03。
- **负向验收**：
  - Operation=SUCCEEDED 且任一必需 Check=FAIL 时，CLI 不得返回 0。
  - 存在 WARN 或 NOT_CHECKED 且无 FAIL 时，不得返回 0。
  - FAIL 与授权拒绝并存时，完整 Evidence 必须保留两者，退出码按批准的优先级映射。
  - 未知 Check Result 枚举值必须被 Schema 校验拒绝，而不是默认 PASS。

### MA-004 — Agent E2E 沙箱边界不足

- **严重性**：P0
- **现象**：`agent validate` 标注 Apply（沙箱），但没有定义 Bank/命名空间隔离、合成数据、TTL、清理和生产目标防护。
- **风险**：测试数据污染客户真实记忆；清理失败造成长期污染；误对生产目标写入。
- **整改要求**：
  1. 默认使用专用测试 Bank 或经过 Provider 验证的隔离命名空间。
  2. 使用合成数据和可识别测试标记。
  3. 定义 TTL、清理策略和清理失败告警。
  4. 生产目标默认禁止 E2E 写入；例外必须单独审批并显式声明风险。
  5. 隔离能力无法验证时不得宣称 Sandbox 安全。
- **文档映射**：PRD-001、SAD-001；ADR-016；新增 ADR-020。
- **整改任务**：R11-T04。
- **负向验收**：
  - 未指定测试目标时，E2E 写入必须拒绝或进入只读预检。
  - 目标 Bank 与生产 Bank 相同且无专门审批时必须拒绝。
  - 清理失败必须产生 WARN/FAIL 证据，不得报告完整 PASS。
  - Provider 不支持隔离时，不得把普通生产写入伪装成 Sandbox。

### MA-005 — 多入口可能形成授权绕行或重复业务实现

- **严重性**：P0
- **现象**：Plugin 可调用 MCP 或 CLI，但原架构要求所有入口共享 Application Use Cases；缺少规范调用拓扑。
- **风险**：入口之间策略不一致、重复实现、授权绕行和证据格式分裂。
- **整改要求**：
  1. 所有入口调用共享 Application Use Cases。
  2. MCP/CLI/Plugin 是协议或宿主适配器，不是业务内核。
  3. 同进程插件可直接调用受支持 Application API；跨进程插件可使用本地 MCP/CLI。
  4. 所有路径统一执行 Authorization、Operation 和 Evidence 策略。
- **文档映射**：SAD-001；ADR-011、ADR-013、ADR-014、ADR-015。
- **整改任务**：R11-T05。
- **负向验收**：
  - 通过任一入口调用未授权 Apply 均必须拒绝。
  - Plugin 不得自行写 Provider 或绕开 Application API。
  - MCP 工具不得直接调用底层容器命令而跳过策略层。
  - 相同 Use Case 经不同入口执行，核心 Operation/Evidence Schema 必须一致。

### MA-006 — CLI 命令职责存在重叠

- **严重性**：P1
- **现象**：Workflow 与底层命令可能重复实现诊断、验证和报告逻辑。
- **风险**：同一检查逻辑在多个入口出现分叉；Workflow 与单命令结果不一致。
- **整改要求**：
  1. CLI 只解析参数并调用 Use Case。
  2. Workflow 只组合 Use Case，不复制业务实现。
  3. Report 只消费已有 Operation/Evidence，不隐式触发检查。
  4. 明确 `provider inspect` 与 `provider diagnose` 的职责差异。
- **文档映射**：PRD-001、SAD-001；ADR-008、ADR-015。
- **整改任务**：R11-T06。
- **负向验收**：
  - Report Generate 不得隐式启动 Provider 诊断。
  - Workflow Audit 与对应单项 Use Case 的相同检查结果不得出现语义冲突。
  - CLI 命令层不得包含 Provider 业务规则的第二份实现。

### MA-007 — 包名和 Skill 元数据规范未充分核验

- **严重性**：P1
- **现象**：MCP 同时给出 npm scope 与通用包名；Skill 元数据提出 `metadata.provider`，但不保证宿主支持。
- **风险**：分发冲突、安装路径不明确、Skill 被目标宿主拒绝。
- **整改要求**：
  1. 每种包管理生态确定唯一 canonical package name。
  2. 对包名占用和宿主安装机制进行核验。
  3. Skill 以宿主原生格式为准；非标准字段只能作为可选元数据。
  4. 不得以自定义统一 Schema 取代宿主原生校验。
- **文档映射**：PRD-001、SAD-001；ADR-012、ADR-014；新增 ADR-021。
- **整改任务**：R11-T07。
- **负向验收**：
  - 对不支持 `metadata.provider` 的宿主，Skill 仍须通过原生格式校验。
  - 同一分发物不得出现两个互相矛盾的 canonical 包名。
  - 未核验的包名不得在发布文档中标记为已注册或可安装。

### MA-008 — 独立版本体系缺少兼容性证据分层

- **严重性**：P1
- **现象**：CLI/SDK 与 Core 主版本号对齐被写成规则；兼容范围可能被误解为已验证范围。
- **风险**：不必要的同步发版；用户依据宽泛范围做出错误部署决策。
- **整改要求**：
  1. Component Version 与 Contract Version 独立。
  2. Provider Adapter 声明上游兼容范围及实际测试版本。
  3. Host Adapter 声明宿主版本范围及已验证版本。
  4. Compatibility Matrix 区分 Declared、Tested、Unsupported、Not Checked。
- **文档映射**：SAD-001；ADR-017。
- **整改任务**：R11-T08。
- **负向验收**：
  - 仅声明兼容但未执行测试的组合不得显示为 Tested。
  - Contract Major 不兼容时不得静默加载。
  - 未知 Provider/Host 版本必须显示 NOT_CHECKED 或拒绝，不得自动推断 PASS。

### MA-009 — 报告版本指纹不完整

- **严重性**：P1
- **现象**：报告示例只包含 Engine、Contract、Provider Adapter 和 Provider Server。
- **风险**：客户无法复现环境或定位兼容问题。
- **整改要求**：
  1. 记录 CLI/Engine、Contract、Adapter、Host、MCP（如适用）版本。
  2. 记录 Provider 服务端版本、镜像 Digest（若可获取）、部署拓扑。
  3. 记录 OS、Docker、测试时间、Operation ID。
  4. 记录模型和 Provider 标识，但对敏感字段脱敏。
  5. 区分无法获取与未执行检查。
- **文档映射**：PRD-001、SAD-001；ADR-006、ADR-017；新增 ADR-022。
- **整改任务**：R11-T09。
- **负向验收**：
  - 缺少必需版本字段时报告不得标记为完整兼容验证。
  - 镜像 Digest 不可获取时应标记 NOT_CHECKED，而非猜测。
  - 报告不得输出 API Key、Bearer Token 或数据库密码。

### MA-010 — 本地配置、状态和证据目录缺少生命周期规范

- **严重性**：P1
- **现象**：`.memassure/` 与 `/var/lib/memassure/` 并列，但用途、权限、并发和保留策略未定义。
- **风险**：项目数据与系统状态混杂；事件文件竞争、权限泄漏或证据误删。
- **整改要求**：
  1. 分离项目级、用户级、系统级和临时数据。
  2. 定义文件权限、原子写入、文件锁和并发策略。
  3. 定义保留、清理、备份和导出策略。
  4. 不新增业务数据库，除非后续 ADR 明确批准。
- **文档映射**：SAD-001；ADR-010。
- **整改任务**：R11-T10。
- **负向验收**：
  - 非授权用户不得读取包含敏感配置的文件。
  - 并发写入不得造成 JSONL 记录截断或交错。
  - 清理临时目录不得删除正式 Evidence。
  - 路径不可写时必须显式失败，不得静默丢弃审计记录。

### MA-011 — 产品类别与市场定位层级不清

- **严重性**：P2
- **现象**：原产品类别 Agent Memory Engineering Platform 与新主张 Production Assurance for Agent Memory 并列，容易误读为定位替换。
- **风险**：产品范围被误解为仅做上线后监控或运维。
- **整改要求**：将产品类别定义为 Agent Memory Engineering & Production Assurance Platform；Production Assurance 作为市场主张。
- **文档映射**：PRD-001；ADR-001。
- **整改任务**：R11-T11。
- **负向验收**：
  - README/PRD/SAD 不得分别把产品描述为互相冲突的类别。
  - 不得将产品描述为 Hindsight 官方产品或官方认证工具。

### MA-012 — 产品、仓库、CLI 和包命名关系缺少治理规则

- **严重性**：P2
- **现象**：LIMU、忆验、memassure、memassure 之间的关系尚未正式定义。
- **风险**：文档、报告和包元数据品牌不一致；未经核验即对外发布。
- **整改要求**：建立命名层级和发布前冲突核验清单；品牌名称仍为候选。
- **文档映射**：PRD-001、SAD-001；新增 ADR-021。
- **整改任务**：R11-T12。
- **负向验收**：
  - 未完成商标/域名/包名核验不得标记品牌为 Final。
  - 同一发布版本的 CLI、报告和包元数据不得使用互相冲突的产品名称。

### MA-013 — 恢复 Slogan 存在绝对化表述

- **严重性**：P2
- **现象**：`Backup is nothing without isolated restore` 容易被理解为备份本身没有价值。
- **风险**：营销表达不够准确，且容易被客户理解为绝对承诺。
- **整改要求**：改为 `A backup is only proven by restore.`；中文为“备份是否可靠，必须通过恢复演练验证。”
- **文档映射**：PRD-001。
- **整改任务**：R11-T13。
- **负向验收**：
  - 对外文案不得将未执行恢复验证的备份标记为“已验证可恢复”。
  - 不得承诺所有 Provider/存储组合均可恢复。

### MA-014 — CLI 输出、错误和脱敏契约不完整

- **严重性**：P1
- **现象**：`--json` 与 `--output json` 并存；stdout/stderr、Schema Version、错误分类和脱敏等级缺少统一约束。
- **风险**：脚本解析不稳定；敏感信息进入日志或 CI 输出。
- **整改要求**：
  1. 统一使用 `--output json`。
  2. JSON 输出包含稳定 Schema Version。
  3. stdout 输出机器结果；stderr 输出进度和诊断。
  4. strict redaction 为默认值；密钥类字段不可通过降低等级输出。
  5. 定义 CLI Usage Error 与操作结果错误的边界。
- **文档映射**：PRD-001、SAD-001；新增 ADR-018。
- **整改任务**：R11-T14。
- **负向验收**：
  - JSON stdout 中不得混入进度条、彩色日志或非 JSON 文本。
  - strict 模式下不得出现密钥、Token、密码和敏感连接串。
  - 未知输出格式必须以 Usage Error 失败，不得回退到默认文本输出。

## 5. 修订任务与文档映射总表

| Task | 优先级 | 关联发现 | 文档修改 | 交付物 |
|---|---|---|---|---|
| R11-T01 | P0 | MA-001 | PRD/SAD/ADR-004/005/016 | 执行模式规范与跨入口策略测试 |
| R11-T02 | P0 | MA-002 | PRD/SAD/ADR-005/019 | 授权生命周期与防重放测试 |
| R11-T03 | P0 | MA-003 | PRD/SAD/ADR-004/006/018 | 状态模型、退出码矩阵和契约测试 |
| R11-T04 | P0 | MA-004 | PRD/SAD/ADR-016/020 | E2E 隔离规范与污染负向测试 |
| R11-T05 | P0 | MA-005 | SAD/ADR-011/013/014/015 | 统一调用拓扑和入口一致性测试 |
| R11-T06 | P1 | MA-006 | PRD/SAD/ADR-008/015 | Use Case 复用与 Workflow 组合规范 |
| R11-T07 | P1 | MA-007 | PRD/SAD/ADR-012/014/021 | 包名核验记录与 Skill 原生格式测试 |
| R11-T08 | P1 | MA-008 | SAD/ADR-017 | Compatibility Matrix 与兼容性测试 |
| R11-T09 | P1 | MA-009 | PRD/SAD/ADR-006/017/022 | 报告版本指纹 Schema |
| R11-T10 | P1 | MA-010 | SAD/ADR-010 | 文件存储生命周期与并发测试 |
| R11-T11 | P2 | MA-011 | PRD/ADR-001 | 统一产品定义 |
| R11-T12 | P2 | MA-012 | PRD/SAD/ADR-021 | 命名治理和冲突核验清单 |
| R11-T13 | P2 | MA-013 | PRD | Slogan 修订 |
| R11-T14 | P1 | MA-014 | PRD/SAD/ADR-018 | CLI JSON/错误/脱敏契约 |

## 6. 任务依赖与实施顺序

```text
R11-T11 / R11-T12
        |
        v
R11-T01 ---- R11-T02 ---- R11-T03
        |         |           |
        +---------+-----------+
                  |
                  v
             R11-T04
                  |
                  v
             R11-T05
                  |
        +---------+----------+
        |                    |
        v                    v
    R11-T06              R11-T14
        |
        +------ R11-T07 / R11-T08 / R11-T09 / R11-T10
                              |
                              v
                         MVP Gate Review
```

依赖说明：
- T01/T02/T03 是统一执行安全与结果契约的前置工作。
- T04 依赖统一执行模式和授权边界。
- T05 依赖统一 Application API 与策略执行边界。
- T06/T07/T08/T09/T10/T14 可在核心契约稳定后并行推进。
- T11/T12/T13 属于产品定义与文案治理，可提前完成，不应阻塞安全设计。

## 7. 验收 Gate

### Gate A — 产品定义一致性
- PRD、SAD、README 使用一致产品类别和市场主张。
- 产品品牌与工程仓库关系清晰。
- 无未经核验的商标、包名或兼容性声明。

### Gate B — 核心安全契约
- Apply 无授权拒绝。
- 授权绑定计划摘要、目标和范围。
- 计划变更、授权过期、撤销和重放均拒绝。
- 所有入口共享同一授权策略。

### Gate C — E2E 与恢复隔离
- 测试目标隔离策略已定义并可验证。
- 合成数据和清理流程可追踪。
- 清理失败不会被报告为完整 PASS。
- 不支持隔离的 Provider 不得被宣传为安全沙箱。

### Gate D — CLI 与 Evidence 契约
- Exit Code 映射确定并通过测试。
- JSON Schema 有版本且稳定。
- stdout/stderr 分离。
- strict redaction 通过密钥泄漏负向测试。
- 报告记录版本指纹和 NOT_CHECKED 项。

### Gate E — 多入口与兼容性
- CLI、SDK、MCP、Plugin 调用同一 Use Case 时结果语义一致。
- Provider/Host/Contract 兼容矩阵区分声明与实测。
- Skill 在目标宿主原生校验器中通过。
- 入口不得绕过 Operation、Authorization 和 Evidence。

## 8. 商业承诺与兼容性声明边界

以下事项必须保持为未验证或待验证状态，直到有对应证据：

- Hindsight 任意版本兼容。
- Hermes、Cursor、Codex 全面兼容。
- 所有 Provider 都支持隔离 E2E。
- 所有备份都能成功恢复。
- Production Ready、企业 SLA、RPO/RTO 或合规认证。
- 官方认证、官方背书或官方产品关系。

兼容声明至少应绑定组件版本、Contract 版本、Provider/Host 版本、部署拓扑、OS/Docker 版本、测试日期和测试证据。

## 9. 审计裁决与后续治理

**裁决：Conditional Accept。**

- 产品方向与品牌体系：原则认可。
- CLI、多入口和版本体系：有条件认可。
- 授权与 E2E 隔离：P0 整改完成前不得 Accepted。
- PRD/SAD：可以纳入 R1.1 Proposed 修订，不得标记为 Accepted。
- ADR：维持 Proposed，逐项评审后决定是否 Accepted。
- 实现任务：本报告不代表代码实现已完成。

建议下一步先完成 R11-T01 至 R11-T05 的设计评审和负向测试设计，再启动实现 Roadmap。不得以文档已生成替代架构评审或实现验收。
