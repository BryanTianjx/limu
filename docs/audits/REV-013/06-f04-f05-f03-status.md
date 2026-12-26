# REV-013-F04/F05 处理记录

## F04 (P2) — 品牌命名收敛：已完成

### 修改的文件

| 文件 | 修改内容 |
| --- | --- |
| `README.md` | 第 1 行：`Brand: LIMU (formerly LIMU) — 迁移进行中` → `Brand: LIMU — Production Assurance for Agent Memory` |
| `core/src/limu/core/__init__.py` | 模块 docstring：`MemAssure core` → `LIMU core` |
| `core/src/limu/core/domain/__init__.py` | 模块 docstring：`MemAssure core domain model` → `LIMU core domain model` |
| `interfaces/sdk-python/src/limu/sdk/__init__.py` | 类名 `MemAssure` → `LIMU`，`__all__` 更新，docstring 示例更新 |
| `interfaces/mcp-server/src/limu/mcp/__init__.py` | 类名 `MemAssureMCPServer` → `LIMUMCPServer`，`__all__` 更新 |
| `interfaces/mcp-server/src/limu/mcp/server.py` | docstring 和导入：`memassure-mcp` → `limu-mcp`，`MemAssureMCPServer` → `LIMUMCPServer` |
| `ci/namespace_check.py` | 导入和断言：`MemAssure` → `LIMU`，`MemAssureMCPServer` → `LIMUMCPServer` |
| `ci/install_matrix.py` | DISTRIBUTIONS 元组和多处引用：`MemAssure` → `LIMU`，`MemAssureMCPServer` → `LIMUMCPServer` |
| `ci/sdk_smoke.py` | 导入和构造：`MemAssure` → `LIMU` |
| `ci/wheel_check.py` | 导入和构造：`MemAssure` → `LIMU` |
| `ci/smoke_package.py` | 导入和构造：`MemAssure` → `LIMU`，`MemAssureMCPServer` → `LIMUMCPServer` |
| `ci/live_hindsight_check.py` | mission 字符串：`MemAssure CI smoke` → `LIMU CI smoke` |
| `plugins/README.md` | `memassure-plugin-<host>` → `limu-plugin-<host>` |
| `skills/memory-acceptance-report/SKILL.md` | `memassure workflow` → `limu workflow`，`memassure report` → `limu report` |
| `skills/memory-e2e-validation/SKILL.md` | `memassure auth` → `limu auth`，`memassure agent` → `limu agent`，`memassure-e2e-test` → `limu-e2e-test`，`MEMASSURE_HUMAN_PRESENT` → `LIMU_HUMAN_PRESENT` |
| `skills/memory-reliability-audit/SKILL.md` | `memassure workflow` → `limu workflow`，`memassure report` → `limu report` |
| `skills/memory-agent-integration/SKILL.md` | `memassure agent` → `limu agent` |
| `skills/memory-backup-restore/SKILL.md` | `memassure backup` → `limu backup`，`memassure restore` → `limu restore` |
| `skills/memory-deployment/SKILL.md` | `memassure provider` → `limu provider`，`memassure auth` → `limu auth`，`MEMASSURE_HUMAN_PRESENT` → `LIMU_HUMAN_PRESENT` |
| `skills/memory-environment-audit/SKILL.md` | `memassure env` → `limu env`，`memassure provider` → `limu provider` |
| `skills/memory-provider-diagnostics/SKILL.md` | `memassure provider` → `limu provider` |
| `integrations/hermes/README.md` | `memassure.core.contracts.host` → `limu.core.contracts.host` |
| `integrations/README.md` | `memassure.core.contracts.host/registry` → `limu.core.contracts.host/registry` |
| 所有测试文件 | `MemAssure` → `LIMU`，`MemAssureMCPServer` → `LIMUMCPServer` |

### 未修改（历史保留，按 F04 建议）

| 文件 | 理由 |
| --- | --- |
| `LICENSE` 文件（3 个） | 历史版权声明，保留原文 |
| `CHANGELOG.md` | 历史记录，不应修改 |
| 代码注释中的 `MEMASSURE-AUD-002` | 历史审计编号，允许保留，仅用于 Provenance |
| `docs/product/PRD-001-product-requirements.md` 第 1 行 | 历史文档，品牌声明已在更新中 |
| `docs/audits/LIMU-AUD-001/002` 第 1 行 | 历史审计报告，保留原文 |

### 验证结果

- 本地 pytest：710 passed, 2 skipped（全部通过）
- 无导入错误，无语法错误

## F05 (P2) — CI 治理统一：已完成

### 修改的文件

| 文件 | 修改内容 |
| --- | --- |
| `.github/workflows/ci.yml` | 添加治理说明注释；将 `push.branches` 从 `[main, "audit/**"]` 改为 `["audit/**"]`；将 `pull_request` 设为 `[]`（不再触发） |

### 治理声明

GitHub Actions 现已明确为非正式 CI：
- 不再在 `main` 分支推送时自动执行
- 不再处理 Pull Request
- 仅作为公开镜像，不产生发布裁决证据
- Forgejo 为唯一正式 CI 执行平台

## F03 (P2) — Git 隐藏 Ref：用户决定保留，不视为阻塞项

### 发现

GitHub Issue #25：PR #21 的隐藏 Ref `refs/pull/21/head` 仍指向旧提交，旧历史中仍可访问已清理的 `memory-bank/quality-eval.md`（含主机专属运行路径及旧工具目录引用）。

### 用户决策

**不申请通过 GitHub Support 删除隐藏 Ref。** 保留 GitHub 原生 PR 历史，接受隐藏 Ref 的存在，减少历史清理带来的额外维护成本。

### 处理状态

- 隐藏 Ref `refs/pull/21/head` 保留，不再作为 F03 验收的阻塞条件
- Issue #25 已保留作为明确的安全残留记录
- 在 REV-013 方案文档中标注 F03 为“已记录，用户决定保留，不构成 G6 重大不一致”

### 关联看板任务

- `[FINDING] LIMU-REV-013-F03 (P2) Git 隐藏 Ref 暴露旧对象` (t_8baa4c09)
- `[REV-013-P4-06] Git 历史清理 Issue #25 (F03)` (t_393957ac)
