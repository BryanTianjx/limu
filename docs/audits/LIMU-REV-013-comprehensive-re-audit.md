# LIMU-REV-013 — Independent Comprehensive Re-audit

## 1. 基线与范围

### 1.1 审计基线（已冻结）

| 项目 | 值 |
| --- | --- |
| 代码基线 | `main` HEAD `de692e6` (fix(ci): make ci-release-check a hard gate for its own scope) |
| 评审基准日期 | 2026-12-26 |
| 公开仓库 | https://github.com/BryanTianjx/limu |
| 当前 CI | GitHub Actions Run #51823461144，10 个 Check Runs 均 PASS |
| Forgejo 远程 | ssh://git@forgejo.lan:2223/bryan/limu.git (forgejo/main) |
| GitHub 远程 | https://github.com/BryanTianjx/limu.git (origin/main) |

### 1.2 冻结的历史证据（不得作为当前结论替代）

| 报告 | 记录基线 | 日期 | 状态 |
| --- | --- | --- | --- |
| LIMU-AUD-002 | `128f39e` | 2026-12-15 | 静态审计，整改尚未形成与 `de692e6` 对应的独立复审 |
| LIMU-SEC-001 | `6d3b7b4` | 2026-12-21 | 安全验收，G0 PASS，基线较旧 |
| REV-008 ~ REV-012 | — | — | 历史整改结论，保留证据 |

### 1.3 审计范围（In Scope）

- 核心域：执行引擎、授权（Requester/Approver/Executor）、策略、证据、操作注册表
- Provider：Hindsight 适配器（备份/恢复、容器定位、隔离证明、幂等性）
- 入口：CLI、Python SDK、MCP Server、Skills
- 治理：CI/Release Gate 门禁、品牌命名、Git 历史残留、文档与代码一致性

### 1.4 非范围（Out of Scope，本次不开展）

- 新功能开发
- 对未纳入 `de692e6` 的分支/提交的审查
- 生产环境的真实部署（仅在受控验证环境中执行）

## 2. 发现（Findings）

### LIMU-REV-013-F01 (P1) — 安全审计报告未跟随最新代码基线更新

- **严重级别**：P1
- **代码位置**：`docs/audits/LIMU-AUD-002-*.md`、`docs/audits/LIMU-SEC-001-*.md`
- **问题**：当前 `main` 已大幅超过 AUD-002/SEC-001 的审计基线，缺少与 `de692e6` 对应的独立安全复审报告。不能只用 Changelog 中的修复描述代替独立验证。
- **负向测试**：以 `de692e6` 为基线，重跑授权并发 Claim、Indeterminate 崩溃恢复、Guard Pipeline 绕过，每项必须留下独立证据。
- **验收标准**：
  1. 冻结 AUD-002 原始审计结论，保留 REV-008 ~ REV-012 历史证据。
  2. 创建 `docs/audits/LIMU-REV-013-comprehensive-re-audit.md` 作为新的独立安全复审基线。
  3. 每项原始 P0/P1 发现建立 Remediation → Test → Evidence → Re-audit 追踪。

### LIMU-REV-013-F02 (P2) — MCP 工具输入契约不完整

- **严重级别**：P2
- **代码位置**：`interfaces/mcp-server/src/limu/mcp/__init__.py`，`run_memory_e2e_test`（第 320-353 行）
- **问题**：`required` 仅 `["bank_id"]`；`grant_id`/`operation_id` 非必填，但工具声明 `requires_grant=True` 且授权绑定 Operation ID。MCP Client 可提交不完整调用，最后才由底层执行层拒绝。
- **负向测试**：缺少 `grant_id`/`operation_id` 的调用不应触达 Provider，应在 Schema/MCP 层拒绝。
- **验收标准**：
  1. `grant_id`、`operation_id` 纳入必填 Schema。
  2. 增加工具级契约测试。
  3. MCP Tool Annotation 与 Operation Registry 一致；`requires_grant` 与实际授权行为一致。
  4. Schema 校验失败不能触达 Provider。

### LIMU-REV-013-F03 (P2) — Git 历史重写后的隐藏 Ref：用户决定保留

- **严重级别**：P2
- **代码位置**：GitHub Issue #25；隐藏 Ref `refs/pull/21/head`
- **问题**：`main` 已清理，Forgejo `main` 已同步，GitHub 正式分支已清理，但 PR #21 的隐藏 Ref 仍指向旧提交；旧历史中仍可访问已清理的 `memory-bank/quality-eval.md`（包含主机专属运行路径及旧工具目录引用）。
- **用户决策**：不申请通过 GitHub Support 删除隐藏 Ref，保留 GitHub 原生 PR 历史，减少历史清理带来的额外维护成本。
- **验收标准**：
  1. 保留 Issue #25 作为明确的安全残留。
  2. 隐藏 Ref `refs/pull/21/head` 保留，不再作为 F03 验收的阻塞条件。
  3. 在 REV-013 方案文档中标注 F03 为“已记录，用户决定保留，不构成 G6 重大不一致”。

### LIMU-REV-013-F04 (P2) — 品牌迁移和历史命名没有完全收敛

- **严重级别**：P2
- **代码位置**：`README.md` 第 1 行 `Brand: LIMU (formerly LIMU) — 迁移进行中`；`core/src/limu/core/authorization/claims.py` 中 `MEMASSURE-AUD-002`；MCP Server 文档
- **问题**：品牌状态与实际不一致，多处模块 Docstring 和历史文档仍出现 MemAssure 命名，影响产品专业度、代码维护性和对外发布质量。
- **验收标准**：
  1. 区分产品正式名称（LIMU）、历史审计编号（保留原编号，仅用于 Provenance）、Python Package（统一 LIMU 命名）、历史项目名称（仅保留在 Provenance 中）。
  2. README 品牌行收敛；清理残留 MemAssure 命名。

### LIMU-REV-013-F05 (P2) — GitHub CI 与独立 CI 治理策略需要统一

- **严重级别**：P2
- **代码位置**：`.github/workflows/ci.yml`、`.forgejo/workflows/`
- **问题**：GitHub Actions 的 Workflow 配置了 `main` Push 和 Pull Request 触发，与 Forgejo 作为唯一正式 CI 的治理目标不一致。
- **验收标准**：
  1. 明确 Forgejo 是唯一正式 CI 执行平台，GitHub 只承担公开代码托管。
  2. GitHub Workflow 不应形成第二套具有发布裁决权的 CI。
  3. CI 证据应关联具体 Commit SHA，且保存在项目自己的证据体系中。

## 3. 阶段计划

### Phase 0 — 冻结当前基线

| 任务 | 内容 |
| --- | --- |
| REV-013-P0 | 固定 `de692e6` 为审计基线；保存当前 GitHub CI 运行证据（Run #51823461144）；获取 Forgejo CI 运行证据；冻结 AUD-002 原始报告；冻结 REV-008 ~ REV-012 历史整改结论；建立 `docs/audits/REV-013` 独立审计目录 |

### Phase 1 — 安全边界独立复核

| 子任务 | 内容 |
| --- | --- |
| REV-013-P1-01 | Principal Identity 信任根复核 |
| REV-013-P1-02 | Requester / Approver / Executor 分离验证 |
| REV-013-P1-03 | Grant 并发 Claim 压力测试 |
| REV-013-P1-04 | Indeterminate 崩溃恢复测试 |
| REV-013-P1-05 | IsolationProof 真实性验证 |
| REV-013-P1-06 | Production Target 强制保护 |
| REV-013-P1-07 | Guard Pipeline 不可绕过验证 |
| REV-013-P1-08 | Evidence Redaction 全入口测试 |
| REV-013-P1-09 | Proof Replay Cache 跨进程测试 |
| REV-013-P1-10 | 外部副作用幂等性验证 |

### Phase 2 — 数据可靠性复核

| 子任务 | 内容 |
| --- | --- |
| REV-013-P2-01 | Backup 原子性（断电不生成虚假有效备份） |
| REV-013-P2-02 | Restore 失败回滚（不污染生产数据库） |
| REV-013-P2-03 | Manifest 防篡改（Manifest 被修改必须拒绝） |
| REV-013-P2-04 | Checksum 验证（Checksum 被替换必须拒绝） |
| REV-013-P2-05 | 数据库版本迁移 |
| REV-013-P2-06 | Backup / Restore 并发（不发生目标竞争） |
| REV-013-P2-07 | 真实故障恢复演练（Disaster Recovery） |
| REV-013-P2-08 | Evidence 持久化和截断检测 |

### Phase 3 — 架构和接口复核

| 子任务 | 内容 |
| --- | --- |
| REV-013-P3-01 | Domain 依赖边界 |
| REV-013-P3-02 | Application Use Case 一致性 |
| REV-013-P3-03 | Operation Registry 完整性 |
| REV-013-P3-04 | Legacy Callable 入口收敛 |
| REV-013-P3-05 | CLI / SDK / MCP 行为一致性 |
| REV-013-P3-06 | MCP Schema 完整性（对应 F02） |
| REV-013-P3-07 | 五个发行包独立安装 |
| REV-013-P3-08 | PEP420 Namespace 冲突 |
| REV-013-P3-09 | 版本兼容矩阵真实性 |

### Phase 4 — 产品与交付治理

| 子任务 | 内容 | 关联 Finding |
| --- | --- | --- |
| REV-013-P4-01 | Host Plugin 交付状态准确标记（仍为 Planned） | — |
| REV-013-P4-02 | 多 Provider 能力边界明确 | — |
| REV-013-P4-03 | README 品牌清理 | F04 |
| REV-013-P4-04 | 历史审计报告更新 | F01 |
| REV-013-P4-05 | CI 平台治理统一 | F05 |
| REV-013-P4-06 | Git 历史清理 Issue #25 处理 | F03 |
| REV-013-P4-07 | Release Checklist | — |
| REV-013-P4-08 | Production Acceptance Report | — |

### Phase 5 — 最终验收

| 子任务 | 内容 |
| --- | --- |
| REV-013-P5-01 | G0-G7 门禁全部 PASS；任何 P0 FAIL 或 NOT_CHECKED 不可被其他门禁 PASS 抵消 |

## 4. 发布判定门禁

| 门禁 | 要求 |
| --- | --- |
| G0 Security | 全部 PASS |
| G1 Architecture | 全部 PASS |
| G2 Provider Contract | 全部 PASS |
| G3 Package Matrix | 全部 PASS |
| G4 Backup / Restore | 全部 PASS |
| G5 Release Packaging | 全部 PASS |
| G6 Documentation | 无重大不一致 |
| G7 Production Acceptance | 真实环境验收通过 |

任何 P0 FAIL 或 NOT_CHECKED 都不能被其他门禁的 PASS 抵消。

## 5. GitHub Issues 映射

| Issue | 关联 Finding | 备注 |
| --- | --- | --- |
| #25 | LIMU-REV-013-F03 | Git 历史隐藏 Ref 仍暴露旧对象 |

## 6. 交付约束

1. 本阶段仅形成方案和任务，**不自动修改代码，不提交变更**。
2. 所有结论需与 `de692e6` 代码基线严格绑定。
3. Evidence 必须逐步具备真正的防篡改和外部验证能力；不可将内容哈希等同于不可篡改审计。
4. 产品声明严格限制在真实交付和验证通过的能力范围内（Host Plugin、多 Provider、多租户隔离、企业级远程审计均尚未完全交付）。
5. 测试文件存在不等于功能已经正确实现；测试通过也不等于安全边界成立。
