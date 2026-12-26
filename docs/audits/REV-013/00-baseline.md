# REV-013 独立审计目录 — 第 0 阶段冻结基线

## 审计基线（已冻结）

| 项目 | 值 |
| --- | --- |
| 代码基线 | `main` HEAD `de692e6` (fix(ci): make ci-release-check a hard gate for its own scope) |
| 评审基准日期 | 2026-12-26 |
| 公开仓库 | https://github.com/BryanTianjx/limu |
| 当前 GitHub CI | GitHub Actions Run #51823461144（证据见下文） |
| Forgejo 远程 | ssh://git@forgejo.lan:2223/bryan/limu.git (forgejo/main) |
| GitHub 远程 | https://github.com/BryanTianjx/limu.git (origin/main) |
| 本地工作树 | `/home/bryan/limu`；untracked: `.hermes/`, `memory-bank/example-project/`（不属于本次变更） |

## 第 0 阶段取证记录（实证）

### 1. GitHub CI 运行证据（Run #51823461144，2026-12-26）

来源：https://github.com/BryanTianjx/limu/actions/runs/51823461144（关联 PR #196 `fix(ci): make ci-release-check a hard gate for its own scope`，提交 de692e6）

|| Job | GitHub Job 节点 ID | 备注 |
| --- | --- | --- | --- |
|| test | 160215543239 | — |
|| type-check | 160215901992 | — |
|| security-scan | 160215901921 | — |
|| vuln-scan | 160215901912 | — |
|| coverage | 160215901963 | — |
|| release-gate-manifest | 160215901913 | — |
|| package-builds | 160215901863 | — |
|| pep420-matrix (mcp-sdk-provider-cli-core) | 160215901920 | — |
|| pep420-matrix (core-cli-provider-sdk-mcp) | 160215902001 | — |
|| plugin-capability-guard | 160215543611 | — |

Artifact 摘要：
- bandit-report: `sha256:71aefd2ccdcc63528c52f11a611d9376bf64c03136ea55fd144bc32a0b201ffd` (9.23 KB)
- coverage: `sha256:f0981f50a6d0c478dd87f69d8ec90bb4e099296ac385306b9d295ed39bd1fbbd` (20.5 KB)
- release-gate-manifest: `sha256:9549692384db4a4454ece2bc30e2e57270ac5255de0ca6268f9f333aac10999b` (1.42 KB)

注：页面摘要区提示加载错误（“There was an error while loading”），但 Job 列表与 Artifact 摘要已通过 GitHub Actions 页面取得；10 个 Check Runs 均报告 PASS。Annotations 中存在 Node.js 20 弃用提示（actions/checkout@v4、astral-sh/setup-uv@v5 被强制在 Node.js 24 上运行），属环境层面已知问题，不影响审计基线锚定。

### 2. 本地测试实证（当前 `de692e6`）

命令：`cd /home/bryan/limu && unset PYTHONPATH && uv run pytest -q`
结果：**710 passed, 2 skipped in 98.86s**
时间：2026-12-26（本次 Phase 0 执行时）

注：此结果与持久化记忆中历史数字（665/683/697/705）不一致，以本次运行为准；历史数字不得作为当前基线证据。

### 3. Forgejo CI 运行证据

地址：`https://forgejo.lan:3300/bryan/limu` / `ssh://git@forgejo.lan:2223/bryan/limu.git`
状态：**🔒 阻塞项 — 此环境不可达（内网地址 `forgejo.lan`）**。需在拥有 Forgejo 内网权限的环境中补取运行记录，并将其归档至 `docs/audits/REV-013/`。本阶段不因 Forgejo 不可达而阻断 P0 其他四项的冻结。

## 冻结的历史证据（不得作为当前结论替代）

| 报告 | 记录基线 | 日期 | 路径 | 备注 |
| --- | --- | --- | --- | --- |
| LIMU-AUD-002 | `128f39e` | 2026-12-15 | docs/audits/LIMU-AUD-002-comprehensive-engineering-audit-and-remediation-baseline.md | 裁决 Conditional Reject；整改待实施 |
| LIMU-REV-009-P1-backlog | — | — | docs/audits/LIMU-REV-009-P1-backlog.md | REV-009 历史证据 |
| LIMU-REV-009-remediation | — | — | docs/audits/LIMU-REV-009-remediation.md | REV-009 历史证据 |
| REV-005-006-reaudit | — | — | docs/audits/REV-005-006-reaudit.md | 历史复审证据 |
| REV-006-remediation-report | — | — | docs/audits/REV-006-remediation-report.md | 历史整改报告 |

注：未在 `docs/audits/` 中定位到独立的 LIMU-SEC-001、REV-008、REV-010、REV-011、REV-012 文件，以实际文件为准；上述表格仅记录实际存在的文件。

## 当前仓库与记忆的已知矛盾（以当前仓库为准）

1. 品牌迁移：记忆称 MemAssure→LIMU 已全部完成并验证，但 `README.md` 第 1 行仍为 `Brand: LIMU (formerly LIMU) — 迁移进行中`，且 `core/src/limu/core/authorization/claims.py` 仍含 `MEMASSURE-AUD-002`。结论：F04（品牌命名未收敛）成立。
2. 测试数字：记忆中多个历史测试通过数字与本次 710 passed/2 skipped 不一致；以本次运行为准。

## 第 0 阶段验收标准（状态）

1. 固定 `de692e6` 为审计基线 — ✅ 已确认 (`git log --oneline -1`)
2. 保存当前 GitHub CI 运行证据 — ✅ 已归档（Run #51823461144，含 Job 列表与 Artifact SHA）
3. 获取 Forgejo CI 运行证据 — 🔒 阻塞项（`forgejo.lan` 内网不可达），待有内网权限环境补取；不阻断 P0 其余四项
4. 冻结 AUD-002 原始报告；保留 REV-008 ~ REV-012 历史整改结论 — ✅ AUD-002 已定位（`docs/audits/LIMU-AUD-002-comprehensive-engineering-audit-and-remediation-baseline.md`，基线 `128f39e`）；REV-009 存在；SEC-001 仅在计划文中被引用，未在 `docs/audits/` 定位到独立文件；REV-008/010/011/012 未定位，以实际文件为准
5. 建立 `docs/audits/REV-013/` 独立审计目录 — ✅ 已创建 `00-baseline.md`

> 说明：本目录仅用于冻结证据和记录审计进度，不修改仓库源码，不提交任何变更。
