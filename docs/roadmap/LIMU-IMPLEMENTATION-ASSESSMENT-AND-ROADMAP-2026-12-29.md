# LIMU 实现评估与后续建设计划

- **文档类型**：Implementation Assessment & Roadmap
- **评估日期**：2026-12-29
- **评估仓库**：`BryanTianjx/limu`
- **评估分支基线**：`main`（本计划分支创建时从 main 派生）
- **已检查的审计材料基线**：REV-013 历史材料中包含 `de692e6` 等较早基线；最新可见文档提交为 `c3298306fb6b3fdbac13eafbb74cbbd52ab425c9`
- **状态**：评估与计划；不代表任务已执行或验收通过

> 本文是基于仓库代码、README、提交记录和 REV-013 文档进行的工程评估。文中“已实现”表示在所检查的代码/文档中存在对应实现或证据，不自动等同于最新 main 已完成全量回归，更不等同于生产验收通过。所有历史测试数字均须绑定其实际执行的 commit SHA。

## 1. 执行摘要

LIMU 不需要推倒重建。现有 Modular Monolith、Ports & Adapters、统一 Application/Executor、Authorization、Evidence、Hindsight Provider 以及 CLI/SDK/MCP 分层具有较高复用价值。下一阶段应从架构铺设转向基线收敛、真实工作流验证和可量化的 Memory Assurance。

**建议近期定位：Agent Memory Infrastructure Assurance。**

LIMU 负责 Agent Memory 基础设施的集成、配置、授权执行、可靠性、恢复、验证和审计；底层记忆引擎（当前以 Hindsight 为主）负责记忆保留、检索和反思等引擎能力。LIMU 不应重复实现底层记忆算法，也不应在当前阶段扩张为新的 Agent Framework 或数据库。

总体判断：**Conditional Go**。可继续建设，但在完成当前 SHA 的全量验证、MCP 授权契约复核和 REV-013 证据一致性整改之前，不应宣称生产就绪。

## 2. 评估范围与证据规则

### 2.1 检查范围

- 仓库 README、workspace / package 定义及项目结构
- Core、Authorization、Execution、Policy、Evidence 相关实现
- Hindsight Provider
- CLI、Python SDK、MCP Server 与 Skills 接入
- 包边界、安装和发布相关配置
- REV-013 审计、阶段证据、最终验收和发布清单
- 可读取的提交记录与 CI / commit status 信息

### 2.2 证据等级

| 等级 | 含义 | 可支持的结论 |
|---|---|---|
| E0 | 仅有规划或文档描述 | Planned |
| E1 | 代码中存在实现 | Implemented（待验证） |
| E2 | 对应自动化测试通过，且绑定 SHA | Tested |
| E3 | 独立复审并检查证据链 | Independently Reviewed |
| E4 | 目标部署环境完成验收 | Production Accepted |

禁止将 E0/E1 直接表述为已验证能力；禁止将旧 SHA 的 E2/E3 证据自动继承到新 SHA；生产就绪必须具备 E4 证据。

## 3. 当前实现盘点

根据本轮检查，workspace 已形成五个主要发行包/接口边界：

| 发行包 / 接口 | 主要职责 | 本轮判断 |
|---|---|---|
| `limu-core` | Domain、Contracts、Application、Execution、Authorization、Policy、Evidence | 核心架构已建立 |
| `limu-cli` | 工程师命令行入口 | 已实现，需按当前 SHA 回归 |
| `limu-provider-hindsight` | Hindsight Provider 适配 | 已实现单 Provider 路径 |
| `limu` | Python SDK | 已实现，需验证独立安装和 API 契约 |
| `limu-mcp` | MCP Server | 已实现；本轮发现授权输入契约需复核 |

Skills 是 Agent Host 工作流适配资产，不等同于 Native Plugin。原生 Host Plugin 不应计入当前已交付能力。

### 3.1 Core 与执行架构

当前架构的主要优点：

- 统一领域模型和 Contracts，降低接口层与 Provider 的耦合。
- CLI、SDK、MCP 通过共享 Application / Executor 路径调用用例，避免重复实现业务逻辑。
- 执行路径覆盖 Preflight、Plan、Authorization、Execution、Verification、Evidence。
- 具备授权、策略和证据等工程控制点。

**建议：保留现有架构，不进行无明确缺陷驱动的大规模重构。**

### 3.2 Authorization 与安全控制

代码和历史审计材料涉及以下机制：

- Principal Identity 与 Requester / Approver 分离
- Grant 生命周期和原子 Claim
- Operation / Plan Digest 绑定
- 单次授权与 Idempotency
- 崩溃恢复和生产审批约束

这些机制是 LIMU 的重要工程资产。下一阶段重点应是验证它们在当前 SHA、真实并发、进程崩溃和跨平台环境下仍然成立，而不是另起炉灶重写授权系统。

### 3.3 Provider 与 Hindsight

目前可确认的是 Hindsight Provider 实现路径。已有项目材料覆盖健康检查、诊断、Memory Bank 检查、部署/连接验证、E2E、Backup / Restore 等能力。

当前不应把 Provider 抽象等同于多 Provider 生态已经交付。Mem0 等其他 Provider 仍属于后续兼容性验证和扩展候选。

### 3.4 接口与宿主集成

| 接口 | 当前定位 | 后续要求 |
|---|---|---|
| CLI | 工程师管理、诊断和运维 | 稳定命令契约、JSON 输出和退出码 |
| Python SDK | 应用集成 | 独立安装、类型和 API 契约测试 |
| MCP | Agent 工具接入 | Schema、Operation Registry、Authorization 一致性 |
| Skills | 宿主工作流适配 | 保持薄封装，调用统一接口 |
| Native Plugin | 原生宿主集成 | 暂缓，待核心工作流验证后评估 |

## 4. 重点发现与整改项

### F-001：MCP 副作用工具的授权输入 Schema 需收敛

**优先级：P0 / Release Blocker（在复核确认前按阻断项管理）**

本轮检查的 `interfaces/mcp-server/src/limu/mcp/__init__.py` 中，`run_memory_e2e_test` 工具 Schema 声明了 `grant_id`、`operation_id`，但其 `required` 列表仅包含 `bank_id`；同时工具元数据标记为副作用操作并要求 Grant。

潜在问题：MCP Client 可提交缺少授权字段的输入，直到下层执行阶段才失败，导致工具契约与实际授权要求不一致。

整改要求：

1. 明确该操作的只读/副作用边界，尤其是 probe 写入与 cleanup 行为。
2. 对需要授权的执行路径，将 `grant_id`、`operation_id` 纳入 Schema 必填约束。
3. 保证 Schema / Operation Registry / Authorization 三者的操作属性和参数契约一致。
4. 对缺失、空值、格式错误、过期 Grant、错误 Operation ID 分别测试。
5. 验证拒绝发生在 Provider 调用之前，并断言 Provider 调用次数为零。
6. 对只读模式定义独立且最小权限的契约，不通过弱化副作用授权要求来规避问题。

验收：MCP 输入契约测试 100% 通过；所有未授权负向用例均在副作用前拒绝；Provider 零调用断言成立。

### F-002：最新 main SHA 的完整验证证据不足

**优先级：P0 / Release Blocker**

历史材料中存在不同提交的测试数字和 Gate 结果，例如 `de692e6`、`a209d3f` 等基线。它们只能证明相应 SHA 的验证结果，不能自动证明最新 main 已通过相同测试。

整改要求：

1. 冻结执行时的完整 commit SHA。
2. 在干净环境执行全量测试、静态检查和类型检查（以项目实际配置为准）。
3. 构建五个发行包并执行独立安装/导入矩阵。
4. 验证 workspace 源码边界、wheel 内容和依赖声明。
5. 执行安全负向、MCP 契约、Provider Contract、恢复和 E2E 测试。
6. 执行 Release Gate，并保存机器可读结果、日志、环境和 SHA。
7. 补齐正式 Forgejo CI 对同一 SHA 的结果。

验收：每项必需门禁均有可追溯证据，证据与被验收 SHA 完全一致；无“沿用旧 SHA 测试结果”的情况。

### F-003：REV-013 文档状态和结论存在不一致风险

**优先级：P0**

本轮检查的 REV-013 多份材料中，阶段证据、最终验收、发布清单对 Finding / Gate 状态的表述存在不一致风险，包括阶段文件仍显示 pending，而最终结论宣称全部 PASS；部分表格状态与总结文字不一致。

整改要求：

1. 建立单一 Finding Register，记录 ID、严重度、状态、责任人、修复 SHA、测试证据、复审证据。
2. 统一状态枚举：Open、In Progress、Fixed、Verified、Closed、Accepted Risk。
3. 只有在修复提交、回归测试和独立复核均完成后，才能 Closed。
4. Gate 状态必须由具体证据支撑；不允许仅靠总结段落覆盖表格状态。
5. 所有审计报告标注适用 SHA、生成日期、工具/环境和证据链接。
6. 历史报告保留历史结论，不直接覆盖；新增复审报告说明与旧报告的差异。

验收：Finding Register、阶段报告、最终验收和 Release Checklist 的状态一致；所有 PASS 均可追溯到当前 SHA 的证据。

### F-004：生产验收尚未形成完整证据闭环

**优先级：P1 / Production Blocker**

历史 G0-G6 证据不等于生产环境验收。G7 应独立管理。

建议 G7 覆盖：

- 真实部署环境和配置检查
- 生产授权写入与权限边界
- 服务重启、断连和故障恢复
- 真实 Backup / Restore 演练
- Evidence 完整性和审计导出
- 长期运行稳定性
- 发布审批和回滚预案

验收：全部 G7 检查项在目标部署环境执行并形成 E4 证据。未完成前使用 Conditional Go / Not Production Ready 表述。

### F-005：产品定位与交付边界需统一

**优先级：P1**

当前实际能力更适合定位为 **Agent Memory Infrastructure Assurance**，而不是已经完整交付的通用 Memory Management Platform。

建议产品职责：

- LIMU：Provider 集成、基础设施配置、授权执行、可靠性、恢复、验证和审计。
- Hindsight：当前主要记忆引擎，负责其原生记忆保留、检索和反思能力。
- Agent Host（如 Hermes）：任务执行、Profile 编排和 Agent 协作。
- LIMU Memory Assurance：逐步建立跨 Provider 的质量评估与验证能力。

不应重复实现 Hindsight 已提供的记忆算法，也不应将未交付的 Native Plugin、多 Provider、多租户或企业远程审计描述为当前能力。

## 5. 建设路线图

### R1 — 基线与缺陷收敛（最高优先级）

**目标：** 形成可信、可复现、可审计的工程基线。

| ID | 工作项 | 优先级 | 验收标准 |
|---|---|---|---|
| R1-01 | 冻结当前 main SHA 和执行环境 | P0 | 报告绑定 SHA、Python/uv/OS 和依赖锁 |
| R1-02 | 复核并修复 MCP 授权 Schema | P0 | Schema 与授权契约一致 |
| R1-03 | 增加 MCP 负向与零 Provider 调用测试 | P0 | 未授权请求不产生副作用 |
| R1-04 | 五个发行包独立构建和安装验证 | P0 | 安装/导入矩阵通过 |
| R1-05 | 当前 SHA 全量回归 | P0 | 必需测试和静态门禁通过 |
| R1-06 | Release Gate 当前 SHA 验证 | P0 | 所有必需 Gate 有证据 |
| R1-07 | REV-013 Finding / Gate 文档统一 | P0 | 文档状态与证据一致 |
| R1-08 | Forgejo 正式 CI 证据补齐 | P1 | CI 结果与当前 SHA 对应 |

**阶段出口：** 代码、测试、审计和 CI 四者使用同一基线；所有 P0 Finding 已关闭或经过正式风险接受。

### R2 — 核心工程可靠性

**目标：** 证明 LIMU 在持续运行和故障条件下可安全管理 Provider。

| ID | 工作项 | 优先级 | 验收标准 |
|---|---|---|---|
| R2-01 | Provider Contract 全面验证 | P1 | 所有操作满足统一契约 |
| R2-02 | Provider 故障分类 | P1 | 超时、不可用、认证失败、协议错误可区分 |
| R2-03 | 执行恢复与幂等验证 | P1 | 中断后状态明确，不重复执行副作用 |
| R2-04 | Backup 原子性和完整性 | P1 | 中断/损坏可检测，不产生虚假有效备份 |
| R2-05 | Restore 跨版本兼容性 | P1 | 不兼容版本安全拒绝并给出诊断 |
| R2-06 | Evidence 持久化与完整性 | P1 | 截断、损坏、缺失可检测 |
| R2-07 | Windows / Linux 支持矩阵 | P1 | 平台差异和支持边界有测试证据 |
| R2-08 | 重启、断连和长期运行测试 | P1 | 恢复行为和资源状态符合预期 |

**约束：** 不重写已有授权引擎；仅在测试发现明确缺陷时进行针对性修改。

### R3 — Hermes + Hindsight 真实工作流验证

**目标：** 证明 LIMU 在真实多 Profile Agent 工作流中有可量化价值。

参考验证架构：

```text
Hermes Agent
  ├── Research Profile
  ├── Coding Profile
  └── Reviewer Profile
          |
          v
        LIMU
  Integration / Policy / Authorization
  Validation / Evidence / Diagnostics
          |
          v
      Hindsight
  Existing local service and memory banks
```

| ID | 工作项 | 验收标准 |
|---|---|---|
| R3-01 | Hermes 配置和连接检查 | 能识别配置错误、服务不可用和认证失败 |
| R3-02 | Profile 隔离验证 | 未授权跨 Profile 访问全部拒绝 |
| R3-03 | 项目共享记忆验证 | 授权共享成功，未授权共享拒绝 |
| R3-04 | 跨会话恢复验证 | 可恢复有效项目背景和决策 |
| R3-05 | 决策更新与历史来源验证 | 新决策可识别，旧记录来源仍可追溯 |
| R3-06 | 重启后恢复验证 | 服务重启后记忆访问与证据正常 |
| R3-07 | E2E 报告 | 生成绑定环境、数据集和 SHA 的报告 |

建议使用 SUPL 和 ABE 作为两类验证项目：前者验证专业协议知识复用，后者验证软件工程架构与决策连续性。

**约束：** 复用现有 Hindsight 本地部署，不新增数据库，不改变 Hermes 的任务编排职责；所有写入和恢复演练限定在明确授权的测试数据空间。

### R4 — Memory Assurance 差异化能力

**目标：** 从基础设施可用性保障，逐步扩展到记忆质量验证。

| 模块 | 能力范围 | 优先级 |
|---|---|---|
| Accuracy | 记忆内容与已知事实/来源的符合性 | P1 |
| Consistency | 新旧记忆冲突检测 | P1 |
| Freshness | 过期信息和有效期检查 | P1 |
| Provenance | 来源、时间、主体和证据追踪 | P1 |
| Isolation | 跨 Profile / Namespace 泄漏检测 | P1 |
| Retrieval Evaluation | Precision、Recall、失败率评估 | P2 |
| Poisoning / Noise Tests | 错误、噪声和恶意内容影响测试 | P2 |
| Regression Benchmark | 固定数据集与跨版本回归 | P2 |

建议将这些能力纳入独立 Assurance Engine。报告至少包含测试对象、数据集版本、预期结果、实际结果、差异、风险等级和 Evidence ID。

**重要边界：** 质量指标必须通过固定测试集测量，不能将未经实验验证的准确率写成产品承诺。

### R5 — 生态扩展与商业化

**目标：** 在核心可靠性和差异化得到验证后扩展 Provider 与宿主生态。

| ID | 工作项 | 进入条件 |
|---|---|---|
| R5-01 | Mem0 Provider | Provider Contract 稳定且有真实用户需求 |
| R5-02 | Native Host Plugin | Skills/MCP 工作流已验证存在明显能力缺口 |
| R5-03 | 团队级 Namespace / Policy | 单用户和项目级权限模型成熟 |
| R5-04 | 企业审计和远程证据 | 有明确部署、合规和客户需求 |
| R5-05 | 标准化商业部署和升级 | G7 通过并形成运维手册 |
| R5-06 | 商业支持与服务 | 产品边界、SLA 和支持成本明确 |

R5 不作为当前版本阻塞项。特别是 Mem0 Provider，应先证明统一接口能够带来真实的跨后端收益，再投入实现和维护成本。

## 6. 版本与里程碑建议

以下是规划标签，不代表正式版本号已经批准：

| 里程碑 | 交付内容 | 版本建议 | 出口条件 |
|---|---|---|---|
| M1 | 当前基线、P0 缺陷、审计一致性 | R1.0 | 工程基线可信 |
| M2 | Provider、执行恢复、备份和平台可靠性 | R1.1 | 受控环境可靠性通过 |
| M3 | Hermes + Hindsight E2E | R1.2 | 个人多 Profile 工作流验收 |
| M4 | Memory Assurance 基础能力 | R1.3 | 固定数据集评估可重复 |
| M5 | 多 Provider / Plugin / 团队能力 | R2.0 | 生态扩展条件满足 |

## 7. Release 与 Production Gate

### 7.1 R1 工程基线 Gate

- [ ] 当前 SHA 已冻结并写入报告
- [ ] MCP 授权 Schema 与执行策略一致
- [ ] 未授权负向测试及 Provider 零调用断言通过
- [ ] 五个发行包构建、安装、导入验证通过
- [ ] 全量测试和静态门禁通过
- [ ] Release Gate 全部必需项通过
- [ ] REV-013 Finding Register 与报告状态一致
- [ ] Forgejo CI 结果绑定同一 SHA

### 7.2 G7 Production Acceptance

- [ ] 真实目标环境部署验证
- [ ] 生产授权写入和权限边界验证
- [ ] 服务重启、断连和故障恢复
- [ ] 真实备份与恢复演练
- [ ] Evidence 完整性和审计导出
- [ ] 长期运行稳定性
- [ ] 发布审批、回滚和运维预案

G7 未全部通过前，状态保持 **Not Production Ready**。生产写入、数据迁移和恢复演练必须有明确授权和隔离测试数据。

## 8. 建议质量指标

| 指标 | 目标 | 测量方式 |
|---|---:|---|
| 未授权副作用执行成功率 | 0 | 安全负向测试 |
| 未授权跨 Profile 访问成功率 | 0 | Namespace 隔离测试 |
| MCP 授权契约测试通过率 | 100% | MCP Contract Suite |
| 必需 Release Gate 覆盖率 | 100% | Gate Manifest |
| Provider 故障分类准确率 | >=95% | 标注故障注入集 |
| 备份恢复演练成功率 | 100% | 受控恢复测试 |
| Evidence 完整性检查通过率 | 100% | Evidence 验证器 |
| 核心功能回归通过率 | 100% | 固定回归套件 |

以上是建议目标，不是当前已达到的实测结果。Memory Assurance 的 Precision、Recall、冲突检测准确率等指标应在建立并版本化标准数据集后设定和报告。

## 9. 下一轮执行顺序

按依赖关系顺序推进，不建议并行开展所有阶段：

1. **R1-01** 冻结 main SHA 和测试环境。
2. **R1-02 / R1-03** 复核并修复 MCP 授权 Schema，增加负向与零 Provider 调用测试。
3. **R1-04 / R1-05** 完成发行包矩阵和当前 SHA 全量回归。
4. **R1-06 / R1-08** 完成 Release Gate 与 Forgejo CI 证据。
5. **R1-07** 统一 REV-013 Finding、Evidence、Gate 和最终结论。
6. R1 出口评审通过后进入 R2。
7. R2 可靠性通过后进入 R3 真实工作流验证。
8. R3 产生可重复的价值证据后，再进入 R4。
9. R5 根据真实需求和维护成本单独立项。

## 10. 项目治理约束

- 本文只建立评估与计划，不代表授权修改代码或执行生产操作。
- 不自动 commit、push、merge 或 release；每次具体操作以用户明确授权为准。
- 不为追求功能数量而引入新 Provider、数据库或服务。
- 优先复用现有 Hindsight、Hermes 和项目基础设施。
- 所有整改任务必须关联 Finding ID、代码 SHA、测试结果和 Evidence。
- 所有阶段必须设置明确的 Entry Criteria、Exit Criteria 和风险接受机制。
- 对未验证能力使用 Planned / Implemented / Tested / Independently Reviewed / Production Accepted 等准确状态。

## 11. 最终结论

LIMU 当前已有值得保留的工程基础，近期重点不是重建架构，而是完成当前 SHA 的基线验证、收敛 MCP 授权契约、统一审计证据，并在 Hermes + Hindsight 的真实多 Profile 工作流中证明价值。

**近期首要目标：完成 R1 基线收敛。**

**中期差异化目标：建设独立、可重复、可审计的 Memory Assurance。**

**长期产品方向：成为独立于具体记忆引擎的 Agent Memory Engineering & Assurance Platform。**
