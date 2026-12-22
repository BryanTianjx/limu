# Provider 能力矩阵（REV-011）

> 文档编号：HD-DELIVERY-004
> 状态：Implemented
> 实现位置：`providers/hindsight/src/memassure/providers/hindsight/adapter.py`
> 契约测试：`tests/test_provider_contract_matrix.py`

## 1. 为什么有能力矩阵

SAD-001 §13 要求：Provider 声明的每一个能力，都必须由一个**可执行的契约测试**
支撑。声明不等于实现，实现不等于被验证过——三者之间必须有证据相连。

本矩阵把 Hindsight 适配器声明的六个能力逐条列出，并给出状态与证据。
`tests/test_provider_contract_matrix.py` 把本表与代码里的
`ProviderCapabilities` 逐字段比对：代码里的声明变了而本表没变，测试就失败。
同样地，本表引用的每个证据都必须是一个真实存在的测试函数。

## 2. 状态词汇（ADR-022）

| 状态 | 含义 |
|---|---|
| `tested` | 有可执行的契约测试覆盖该能力 |
| `declared` | 代码声明了，但完整证据依赖运行环境（此处的实时部署） |
| `unsupported` | 明确不支持 |
| `not_checked` | 无人确认过 |

## 3. 能力矩阵

| 能力 | Hindsight | 状态 | 证据 |
|---|---|---|---|
| `banks` | yes | tested | `test_the_banks_capability_lists_banks` |
| `isolated_namespaces` | yes | tested | `test_the_isolation_capability_issues_a_proof` |
| `synthetic_e2e` | yes | tested | `test_the_synthetic_e2e_capability_is_declared` |
| `backup` | yes | declared | `test_the_backup_capability_verifies_an_artifact` |
| `isolated_restore` | yes | declared | `test_the_restore_capability_refuses_a_broken_artifact` |
| `diagnostics` | yes | tested | `test_the_diagnostics_capability_classifies_a_failure` |

### 3.1 逐条说明

- **`banks`** — 部署有第一等的 Bank 容器。适配器把 Provider 返回的 bank 对象
  映射成核心的 `MemoryBank` 词汇；Provider 不可达时返回空列表而不是编造。

- **`isolated_namespaces`** — Bank 就是隔离单元。`memassure-e2e-test` 是清单里
  唯一声明为可销毁的 bank（`isolation_disposable: true`，且带原因），并且不在
  路由表里。适配器只为这样的 bank 出具 `PROVEN` 证明，其余一律
  `NOT_VERIFIABLE`——证明不了就是拒绝写入，不是放行。

- **`synthetic_e2e`** — 支持合成数据的端到端验证。该能力对应的操作类型在
  核心的可信操作注册表里声明为隔离测试模式。

- **`backup`** — 状态是 `declared`，不是 `tested`，而且这个区分是刻意的：
  **产出**一份备份并**验证**它的校验和与清单是离线的、可测的（见证据测试）；
  而把备份真正落成一份可恢复的工件，需要一次活的部署。声明能力时把两者
  混为一谈，正是审计要防的事。

- **`isolated_restore`** — 同上。恢复的前置门（校验和、清单、隔离目标）
  是离线的、可测的；真正恢复到隔离容器需要活的部署。

- **`diagnostics`** — 能被问为什么不可用。适配器把 Provider 的失败按
  `docs/delivery/provider-error-taxonomy.md` 的分类表归类，并给出可重试标志
  与处置建议。

## 4. 与错误分类表的关系

能力矩阵回答"能做什么"，错误分类表回答"失败了怎么归因"。
两者共用同一条边界：适配器是唯一知道 Provider 细节的地方，
核心只知道分类、摘要、可重试标志与处置建议。

分类表本身也在测试里与代码比对：文档里的类别集合、可重试标志必须与
`provider_errors.taxonomy()` 一致，否则测试失败。
