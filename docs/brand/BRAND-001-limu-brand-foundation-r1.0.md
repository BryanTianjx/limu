# BRAND-001 — LIMU（櫔木）品牌基础规范

| 属性 | 内容 |
|---|---|
| 文档编号 | BRAND-001 |
| 文档版本 | R1.0 |
| 文档状态 | Proposed |
| 品牌决策状态 | 产品品牌名称已确认；法律与资产可用性待核查 |
| 适用项目 | LIMU（原 MemAssure） |
| 维护范围 | 品牌定位、命名、语言、产品表达与迁移原则 |

---

## 1. 目的与范围

本文档确立 LIMU 的品牌基础定义，作为产品文档、代码仓库、开发者入口、对外介绍和后续品牌迁移工作的统一依据。

本次品牌决策为：

- 原产品名称：MemAssure
- 新产品品牌：LIMU
- 中文名称：櫔木
- 英文品牌名称：LIMU
- 品牌架构：独立产品品牌，LIMU 直接承接原 MemAssure 产品，不另设母品牌。

本文件只确立品牌与产品表达基线，不代表已经完成 GitHub 仓库、Python Distribution、CLI、Import Namespace、域名或商标的变更。

## 2. 品牌定义

### 2.1 品牌名称

- 英文品牌：**LIMU**
- 中文名称：**櫔木**
- 中文首次出现形式：**櫔木（LIMU）**
- 后续技术文档优先使用：**LIMU**

国际技术交流、代码、命令、包名和仓库命名优先使用 ASCII 名称 LIMU。中文名称用于中文品牌介绍和文化表达。

### 2.2 品牌标语

主标语：

> **Memory with Assurance.**

技术定位语：

> **Engineering Reliable Agent Memory.**

中文传播语：

> **让 Agent 记得住，让记忆可信赖。**

标语用于表达产品愿景，不构成对记忆准确率、永久保存、零故障或特定服务等级的保证。

### 2.3 品牌文化说明

「櫔木」取自古典植物名称的文化意象，可围绕「不忘」构建品牌叙事：记忆不只是数据存储，更是一种需要被设计、管理、验证和持续维护的工程能力。

引用古籍时，应在正式对外发布前核对原文、版本、字形和训诂来源。品牌故事属于文化表达，不应将古籍记载表述为现代科学功效或产品性能证据。

## 3. 产品定位

### 3.1 一句话定位

**LIMU 是面向 AI Agent 工程团队的 Agent Memory Engineering Platform，围绕记忆基础设施提供部署、检查、诊断、验证、备份恢复和交付证据等工程保障能力。**

### 3.2 核心价值

LIMU 的核心价值不是重新实现底层记忆算法，而是将 Agent Memory 基础设施周边的工程工作变得可执行、可验证、可审计和可交付。

产品应坚持以下边界：

1. LIMU 不是通用 Agent Framework。
2. LIMU 不是 Memory Database。
3. LIMU 不替代底层 Provider 的记忆算法。
4. LIMU 负责 Provider 周边的工程化管理、集成、诊断、验证、可靠性和交付证据。
5. LIMU 不应宣称获得 Hindsight、Mem0 或其他 Provider 官方背书，除非取得明确授权。

### 3.3 当前能力表达基线

对外介绍当前实现时，以仓库实际实现和测试证据为准。现有项目说明涵盖：

- Environment：部署环境、Provider 和 Memory Bank 检查。
- Provider：身份、健康状态、配置检查与故障分类。
- Deployment：部署计划、显式授权和执行。
- Integration：Agent Host 与 Provider 集成验证。
- Validation：隔离目标中的端到端 Agent-to-Memory 验证。
- Reliability：备份完整性检查和隔离恢复演练。
- Delivery：生成脱敏、可复现并包含版本指纹的报告。

不得将规划中、设计中或尚未通过验收的能力描述为已交付能力。

## 4. 品牌与技术命名规范

| 对象 | 当前规范 | 说明 |
|---|---|---|
| 产品品牌 | LIMU | 已确认 |
| 中文名称 | 櫔木 | 已确认 |
| 旧产品名称 | MemAssure | 仅用于历史记录和迁移说明 |
| 仓库名称 | memassure | 迁移完成前保持现状 |
| Python Distribution | memassure-* | 迁移前保持现状 |
| Python Namespace | memassure.* | 迁移前保持现状 |
| CLI | memassure | 迁移前保持现状 |
| 新 CLI 名称 | limu | 候选方案，需单独决策和兼容性评估 |
| GitHub Organization / Repository | limu / LIMU | 可用性待核查 |
| 域名 | limu.ai / limu.dev 等 | 可用性与权利状态待核查 |

### 4.1 使用规则

- 新撰写的品牌介绍使用 LIMU。
- 历史文档不应机械替换后破坏历史语境、审计结论或原始记录。
- 迁移期可使用“LIMU (formerly MemAssure)”说明项目沿革。
- 代码符号、配置键、API 字段和命令只有在迁移方案批准后才能更名。
- 不应仅为品牌一致性而破坏现有用户配置、自动化脚本和集成接口。

## 5. 产品能力架构表达

品牌层面可使用以下能力域组织产品叙事：

| 能力域 | 关注点 |
|---|---|
| Memory Infrastructure Operations | 部署、检查、诊断和日常工程操作 |
| Provider Integration | Provider 与 Agent Host 集成 |
| Memory Validation | 端到端流程和验收验证 |
| Reliability Engineering | 备份、恢复与可靠性演练 |
| Evidence & Delivery | 脱敏报告、版本指纹和交付证据 |

这些能力域是产品表达与文档组织方式，不自动代表已经存在同名独立模块、发行包或 API。

## 6. 技术与架构原则

品牌更名不改变已经确立的工程路线：

1. Python-first：首期保持 Python 技术路线，不因品牌升级引入额外语言。
2. Provider Isolation：通过明确的 Provider Adapter 契约隔离底层记忆系统。
3. Evidence First：操作结果应提供可验证、可追溯的证据。
4. Explicit Authorization：具有副作用的操作必须经过显式、绑定范围的授权。
5. Fail-Closed：未执行、未验证或证据不足的检查不得报告为 PASS。
6. Compatibility Conscious：CLI、SDK、配置和 Agent 集成迁移必须考虑向后兼容。
7. No Unsupported Claims：品牌和产品宣传不得超出实现、测试及验收证据。

Hindsight 是当前项目的 Provider 集成基线。Mem0 或其他 Provider 的支持属于后续适配方向，只有在实现并通过相应验收后才能列为已支持能力。

## 7. 视觉与设计方向

### 7.1 设计关键词

- Engineering-first
- Minimal
- Reliable
- Structured
- Calm
- Developer-oriented

### 7.2 建议方向

- 以 LIMU 英文字标为主要识别元素。
- 「櫔木」作为中文辅助标识。
- 图形可探索年轮、记忆层次、节点关系和结构化数据等抽象意象。
- 采用克制的深色中性色、暖白和低饱和辅助色。
- 优先保证终端、文档、代码托管平台和小尺寸图标中的可读性。

### 7.3 避免方向

- 不采用容易被误认为木材、家具或园林企业的具象树木标志。
- 不使用过度国风化的书法字形作为主 Logo。
- 避免过度使用渐变、发光和泛化的 AI 科技装饰。
- 不在正式 Logo 尚未批准前将概念图当作最终商标或品牌资产。

## 8. 商标、域名与命名风险

本文件不构成商标可注册性或域名可用性的结论。正式商业发布前应完成：

1. 中国及目标市场的「櫔木」文字商标检索。
2. 中国及目标市场的「LIMU」文字商标检索。
3. 软件商品、计算机服务及相关类别的近似商标检索。
4. 域名注册状态、历史使用和争议情况核查。
5. GitHub Organization、仓库名、PyPI Distribution、包导入命名空间及相关开发者平台名称冲突核查。
6. 必要时由商标专业人士进行近似判断和注册策略评估。

在核查完成前，LIMU 是已确认的产品命名决策，但不应对外宣称商标已注册、名称具有排他权或相关域名已取得。

## 9. 品牌迁移原则

品牌迁移应独立于功能开发和架构重构进行规划，按资产盘点、兼容性设计、分阶段实施和验证的顺序推进。

### 9.1 迁移资产范围

- GitHub Repository 与组织名称
- README、文档、架构图和 ADR
- Python Distribution 名称
- Python Import Namespace
- CLI 命令及帮助信息
- MCP Server 标识与客户端配置
- Skills 名称、目录和说明
- Host Plugin 标识
- SDK 文档和示例
- CI/CD、发布流程、容器镜像和部署脚本
- 配置文件、环境变量、日志、报告和诊断输出
- 测试、审计规则、依赖扫描与供应链配置

### 9.2 兼容性要求

- 对旧 CLI 命令提供明确的迁移路径；是否提供兼容入口需经设计和测试确认。
- 对旧 Python Import Namespace 评估兼容层和弃用周期。
- 对既有配置提供检测、迁移或明确的人工迁移说明。
- 更新 Agent Host、MCP Client 和 Skill 使用说明。
- 保留原有审计记录、Issue、PR、版本历史和许可证信息。
- 不将品牌迁移与未经批准的架构重写、功能扩张或 Provider 替换绑定。

### 9.3 建议阶段

| 阶段 | 工作 | 退出条件 |
|---|---|---|
| R0.1 Brand Foundation | 确认品牌规范与决策记录 | 品牌基线评审完成 |
| R0.2 Naming & Asset Audit | 盘点代码、文档、包、命令和外部资产 | 迁移清单与风险清单完成 |
| R0.3 Migration Design | 制定命名、兼容、版本和回滚方案 | 迁移设计评审通过 |
| R0.4 Implementation | 分批实施品牌与命名迁移 | 变更完成且无未批准破坏性变更 |
| R0.5 Verification | 测试安装、升级、导入、CLI、MCP、Skills、Plugin 和 CI | 验收标准全部通过 |
| R1.0 LIMU Release | 正式对外使用 LIMU 品牌 | 发布审批通过 |

本文件本身不授权自动执行以上迁移阶段。

## 10. 对外品牌介绍

### 中文

**LIMU（櫔木）是一款面向 AI Agent 工程团队的记忆工程平台。**

LIMU 围绕 Agent Memory 基础设施提供部署、检查、诊断、集成验证、备份恢复和交付证据等工程能力，让记忆系统从“能够运行”走向“可验证、可恢复、可交付”。

LIMU 不替代底层记忆引擎，而是专注于记忆基础设施周边的工程化保障。

### English

**LIMU is an Agent Memory Engineering Platform for AI engineering teams.**

LIMU provides engineering capabilities around agent memory infrastructure, including deployment, inspection, diagnosis, integration validation, backup and recovery verification, and evidence-based delivery.

LIMU does not replace the underlying memory provider or its memory algorithms. It focuses on making the engineering around agent memory manageable, verifiable, recoverable, and deliverable.

## 11. 决策记录

| 决策项 | 结论 | 状态 |
|---|---|---|
| 产品品牌由 MemAssure 更名为 LIMU | 确认 | Approved |
| 中文名称使用「櫔木」 | 确认 | Approved |
| 英文品牌使用 LIMU | 确认 | Approved |
| 品牌架构为独立产品品牌 | 确认 | Approved |
| 主标语使用 Memory with Assurance. | 建议基线 | Proposed |
| 技术定位语使用 Engineering Reliable Agent Memory. | 建议基线 | Proposed |
| CLI 命令改为 limu | 待兼容性评估 | Pending |
| Python Distribution / Namespace 改名 | 待迁移设计 | Pending |
| GitHub Repository / Organization 改名 | 待资产核查 | Pending |
| 域名与商标 | 待法律及可用性核查 | Pending |
| 品牌视觉与最终 Logo | 待设计评审 | Pending |

---

## 12. 维护要求

- 本文档是 LIMU 品牌定义的单一项目内参考基线。
- 产品能力和技术事实以实现、测试、验收报告及架构文档为准。
- 任何命名、兼容性或品牌架构变更应更新本文档及相关 ADR。
- 品牌迁移不得覆盖或改写历史审计材料中的原始项目名称。
