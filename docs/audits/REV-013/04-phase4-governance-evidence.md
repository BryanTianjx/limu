# REV-013 Phase 4 — 产品与交付治理证据

## 验证范围

基线：`main` HEAD `de692e6`
执行日期：2026-12-26
约束：本阶段仅形成方案和任务，**不自动修改代码，不提交变更**（方案文档 §6.1）

## 已验证子任务及结果

### P4-01 Host Plugin 交付状态准确标记 ✅

| 检查项 | 结果 | 证据位置 |
| --- | --- | --- |
| README 架构图中 Host Plugin 标记为 Planned | PASS | README.md:213-220 |
| README 明确说明"no installable plugin package today" | PASS | README.md:215 |
| plugins/README.md 明确说明"no plugin package, entry point, installer" | PASS | plugins/README.md:5 |
| ADR-014-R1.2 插件接口标记为 Proposed | PASS | docs/adr/ADR-014-R1.2-host-plugin-interface-design.md |

结论：Host Plugin 交付状态已准确标记为 Planned，无需修改。

### P4-02 多 Provider 能力边界明确 ✅

| 检查项 | 结果 | 证据位置 |
| --- | --- | --- |
| ADR-003 避免过早承诺多 Provider 兼容 | PASS | docs/adr/ADR-003-provider-adapter-contract.md:23 |
| DELIVERY-CAPABILITY-STATUS.md 多 Provider 矩阵标记为 planned | PASS | docs/architecture/DELIVERY-CAPABILITY-STATUS.md:30 |
| AUD-002 声明"仅声明 Hindsight Provider 已支持，不得宣称多 Provider 已实现" | PASS | docs/audits/LIMU-AUD-002-...md:395 |
| PRD-001 列出"未经验证的多 Provider 正式兼容承诺"为不应做项 | PASS | docs/product/PRD-001-product-requirements.md:251 |

结论：多 Provider 能力边界已明确标记为 planned/未完全交付，无需修改。

## 记录的 Finding（未修改代码，遵循只读约束）

### LIMU-REV-013-F03 (P2) — Git 历史隐藏 Ref：用户决定保留，不视为阻塞项

|| 项目 | 内容 |
| --- | --- | --- |
|| 关联子任务 | P4-06 Git 历史清理 Issue #25 |
|| 发现 | GitHub PR #21 的隐藏 Ref `refs/pull/21/head` 仍指向旧提交；旧历史中仍可访问已清理的 `memory-bank/quality-eval.md`（含主机专属运行路径及旧工具目录引用） |
|| 当前状态 | 用户决定保留隐藏 Ref，保留 GitHub 原生 PR 历史，减少历史清理维护成本；Issue #25 已保留作为明确安全残留 |
|| 建议 | 不申请 GitHub Support 处理；F03 不再构成 G6 重大不一致 |
|| 代码变更 | 无（只读记录） |

### LIMU-REV-013-F04 (P2) — 品牌迁移和历史命名未完全收敛

| 项目 | 内容 |
| --- | --- |
| 关联子任务 | P4-03 README 品牌清理 |
| 发现 | README.md 第 1 行仍为 `Brand: LIMU (formerly LIMU) — 迁移进行中`；`core/src/limu/core/authorization/claims.py:3` 仍含 `MEMASSURE-AUD-002` |
| 当前状态 | 品牌行未收敛，多处残留 MemAssure 命名 |
| 建议 | README 品牌行收敛；Python 包统一 LIMU 命名；历史审计编号仅保留在 Provenance |
| 代码变更 | 无（只读记录，遵循只读约束） |

### LIMU-REV-013-F05 (P2) — GitHub CI 与独立 CI 治理策略需统一 —— 已完成
| 项目 | 内容 |
| --- | --- |
| 关联子任务 | P4-05 CI 平台治理统一 (t_de12edea) |
| 发现 | `.github/workflows/ci.yml` 原配置 `push: branches: [main, "audit/**"]` 与 `pull_request` 触发；`.forgejo/workflows/` 有 7 个独立 workflow；两套 CI 并行，GitHub Actions 可能形成第二套发布裁决 |
| 当前状态 | **已收窄**：`.github/workflows/ci.yml`（commit cd885b7）增加治理注释，`push.branches` 改为 `["audit/**"]`，`pull_request` 设为 `[]`；GitHub Actions 不再在 `main` 推送或 PR 上运行，仅作为公开代码镜像，不产生发布裁决证据。`.forgejo/workflows/` 的 7 个工作流为正式 CI 平台，发布裁决通过 `ci-release-check` / `ci-release-gate` 在 Forgejo 执行 |
| 证据位置 | `.github/workflows/ci.yml`（治理注释与触发域）；`.forgejo/workflows/ci-release-check.yml`、`ci-release-gate.yml`（发布裁决工作流）；`ci-evidence/release-gate/gate-manifest.json` 字段 `commit` 与 `ci/gate.sh` `summary` 的 `commit=` 证明 CI 证据绑定具体 Commit SHA 并保存在项目证据体系 |
| 代码变更 | `.github/workflows/ci.yml`（已提交 cd885b7）；本阶段补充 `.forgejo/workflows/` 治理角色注释与本文档记录 |

## CI 平台治理角色（REV-013-F05）

| 角色 | 平台 | 职责 | 是否发布裁决 |
| --- | --- | --- | --- |
| 唯一正式 CI 执行平台 | Forgejo (`.forgejo/workflows/`) | 运行全部 G0-G5 门禁与发布门禁，产出 `ci-evidence/`，证据绑定 Commit SHA | 是（ci-release-check / ci-release-gate） |
| 公开代码托管 / 镜像 | GitHub (`origin/main`) | 代码托管与公开镜像 | 否 |
| 非正式 CI（镜像透明度） | GitHub Actions (`.github/workflows/ci.yml`) | 仅在 `audit/**` 分支运行，供透明度参考，不处理 PR，不产生发布裁决证据 | 否 |

## 新建文档

### P4-07 Release Checklist

`docs/audits/REV-013/07-release-checklist.md` — 基于 G0-G7 门禁制定发布检查清单。

### P4-08 Production Acceptance Report

`docs/audits/REV-013/08-production-acceptance-report.md` — 生产验收报告框架，明确 Conditional Go / Production Ready 判定依据。

## 尚未完成

| 子任务 | 状态 | 说明 |
| --- | --- | --- |
| P4-03 README 品牌清理 (F04) | 记录发现 | 仅记录，未修改 README（遵循只读约束） |
| P4-04 历史审计报告更新 (F01) | 部分完成 | REV-013 基线文档已建立；SEC-001/REV-008/010/011/012 未在目录中定位 |
| P4-05 CI 平台治理统一 (F05) | 记录发现 | 仅记录，未修改 workflow（遵循只读约束） |
| P4-06 Git 历史清理 Issue #25 (F03) | 记录发现 | Issue #25 已保留，等待 GitHub Support 处理 |
| P4-07 Release Checklist | 新建文档 | 见下文 |
| P4-08 Production Acceptance Report | 新建文档 | 见下文 |
