# LIMU 项目实施路线图与行动清单（基于 `main@54103bf` 核定）

- **执行基线**：Hindsight-first、多 Agent 共享记忆管理设施
- **核心目标**：让 Hermes Agent、OpenAI Codex、Cursor 能够通过 LIMU 安全地共同使用 Hindsight，跨工具读取、更新和延续同一项目记忆
- **治理原则**：采用阶段门禁管理；未通过前一阶段验收，不进入依赖该阶段的后续工作；不以文档立项或旧基线记忆替代当前实测证据
- **锚定基线**：`main` HEAD `54103bfd384a8127f5028d45efbafe06fb71025b`（2026-12-29）

---

## 一、与现有 `docs/roadmap/` 路线的真实状态对齐

在启动新行动清单前，先将仓库已有两份路线图核定到当前 `main@54103bf` 的真实状态：

### 1.1 `LIMU-R1.1-remediation-roadmap.md`（R11-T01 ~ R11-T14）

| 任务 | 代码/测试真实状态 | 说明 |
|---|---|---|
| `R11-T01`..`T05`（P0 安全与接口核心） | **代码与负向测试已落地** | `NEG-001`..`021` 已纳入 `tests/negative/` 与 `tests/test_entrypoint_consistency.py`；但相关 ADR 仍标为 `Proposed`，路线图文档自身仍标 `Proposed` |
| `R11-T06`..`T10`、`T14`（P1 工程与存储） | **代码与测试已基本落地** | 含 `NEG-022`..`037`、`NEG-044`..`047`、`test_compatibility_matrix.py`、`test_rev011_storage_and_replay_boundaries.py` |
| `R11-T11`..`T13`（P2 品牌与命名） | **代码已收敛（`5ede914`）** | CLI/SDK/MCP/Skills 已统一为 `LIMU`；少数历史审计编号与 PRD 标题按溯源保留 |

### 1.2 `LIMU-M1-use-case-runtime-matrix.md`（M1-01 ~ M1-08）

| 任务 | 真实状态 | 依据 |
|---|---|---|
| `M1-01`（workflow 只读操作声明） | **已完成** | `core/src/limu/core/contracts/operation_types.py`、`tests/negative/test_m101_workflow_operation_types.py` |
| `M1-08`（信任根防重定向） | **已完成** | `core/src/limu/core/execution/deployment_mode.py`、`tests/negative/test_m108_trust_root_redirection.py` |
| `M1-02`（16 Use Case 数据驱动运行时矩阵） | **仅文档立项** | 仓库无 `tests/architecture/use_case_matrix.py` 或 `test_use_case_runtime_matrix.py` |
| `M1-03`（Core 组合根工厂 `build_core_context`） | **仅文档立项** | CLI `composition.py` 与 SDK `LIMU.__init__` 仍各自装配 |
| `M1-04`（原生 Plugin 授权证明） | **仅文档立项（暂缓）** | 原生 Host Plugin（`ADR-014`）仍为 Planned，无实现代码 |
| `M1-05`（`operations.py` 死代码清理与完备性守卫） | **仅文档立项** | `is_read_only()` / `is_pure()` / `spec()` 仍在 `operations.py` 且未清理 |
| `M1-06`（Plugin 能力到 Use Case 注册表） | **仅文档立项（暂缓）** | 依赖原生 Plugin 形态落地 |
| `M1-07`（跨进程白名单子进程启动器） | **仅文档立项（暂缓）** | 当前无跨进程 Plugin 宿主拉起实现 |

---

## 二、总体行动路线（R1 – R6）与阶段门禁

| 阶段 | 优先级 | 目标 | 当前状态 | 阶段准出条件（Gate） |
|---|---|---|---|---|
| **R1：工程基线收敛** | P0 | 确认代码、测试、安全与审计基线 | **进行中（审计已完成，存在未闭环门禁项）** | `R1-01`..`R1-08` 全部 PASS 或形成明确裁决与补齐；无 P0 阻塞项 |
| **R2：Hindsight 统一管理** | P0 | 建立统一连接、Bank 与操作管理 | 待进入（受 R1 门禁约束） | Provider/五包能力矩阵核定、`deploy/` 打包与 live Hindsight 连接打通 |
| **R3：身份、Namespace、授权** | P0 | 建立可信身份与多 Agent 安全隔离 | 待进入（受 R2 门禁约束） | Personal / Project / Agent 三层 Namespace 规范与可信 Agent 映射落地并经负向测试 |
| **R4：三工具集成** | P0 | 完成 Hermes、Codex、Cursor 跨工具共享 | 待进入（受 R3 门禁约束） | 按 Hermes → Codex → Cursor 顺序通过端到端共享记忆验收流程（6 步） |
| **R5：运维和可靠性** | P1 | 备份、恢复、迁移、诊断闭环 | 待进入（部分基础能力已实现，缺 live 验收） | 真实 Hindsight 环境下备份/恢复演练与诊断闭环通过 |
| **R6：能力增强** | Later | Memory Assurance、多后端、企业能力 | 暂缓 | R1–R5 稳定运行后立项 |

---

## 三、第一轮六个连续任务清单

| 顺序 | 任务 | 交付物 | 状态 | 备注 |
|---|---|---|---|---|
| **1** | 冻结 `main` SHA，审计 `R1-01` 至 `R1-08`（不改产品代码） | [`R1-ENGINEERING-BASELINE-REPORT.md`](R1-ENGINEERING-BASELINE-REPORT.md) | **已完成（待过门禁）** | 见本轮基线报告，识别出 `R1-02`/`R1-04`/`R1-05`/`R1-06`/`R1-07` 遗留项 |
| **2** | 盘点现有 Hindsight Provider 和五个包 | `R2` 能力矩阵报告 | **未开始（待 R1 门禁放行）** | 含 `apply_deployment`、Bank/Manifest、`deploy/` wheel 打包边界、Host Adapter 真实能力 |
| **3** | 复核 MCP 授权和副作用边界 | 安全差距清单 | **未开始（待任务 2 完成）** | 聚焦 `run_memory_e2e_test` Schema（`F02`）、`create_backup`/`verify_restore` `operation_id` 暴露、常驻 MCP 进程授权同步 |
| **4** | 定义 Project / Personal / Agent Namespace 与 Agent 身份映射 | 身份与 Namespace 设计文档 | **未开始（待任务 3 完成）** | 验证 Hindsight Bank 实际隔离语义，禁止信任客户端自报 `agent_id` |
| **5** | 完成 Hermes 接入验证 | Hermes E2E 测试报告 | **未开始（依赖 Docker + Hindsight + `~/.hermes` 环境）** | 验证 Profile、现有 Hindsight 环境与 LIMU 授权联动 |
| **6** | 开展 Codex、Cursor PoC | Host 兼容性报告 | **未开始（依赖任务 5 与对应宿主环境）** | 先 Codex MCP 配置/调用，再 Cursor MCP/扩展能力验证 |

---

## 四、R1 行动进度跟踪（`R1-01` ~ `R1-08` 核定）

> 说明：进度基于 `main@54103bf` 的实测证据，不虚报 PASS。

- [x] **R1-01（P0）— 冻结 main SHA、依赖版本和运行环境**：已冻结至 `54103bf`，并完成 Python/uv/Docker/Forgejo/宿主环境盘点（见基线报告 §1）。
- [ ] **R1-02（P0）— 复核 MCP `grant_id`、`operation_id` 授权契约**：已完成代码级盘点，发现 `F02` 与 `NEG-018` 存在设计冲突及部分写工具缺少显式 `operation_id` 字段，待产品/架构裁决后补齐代码与测试。
- [ ] **R1-03（P0）— 补齐未授权、过期授权、重放和越权负向测试**：Core/SDK 已有大量负向测试，但 MCP 传输层尚缺“过期授权 / 重放 / 跨主体越权”的专门端到端负向测试。
- [ ] **R1-04（P1）— 五个发行包独立构建、安装和导入验证**：离线构建、5 个独立 venv 安装、导入及 PEP 420 正反序已实测通过；但 `tests/negative/test_package_matrix.py` 在无网络环境因 `uv build` 请求 PyPI 失败 4 项，且 wheel 模式下需设置 `LIMU_DEPLOY_DIR`。
- [ ] **R1-05（P0）— 执行全量测试、静态检查和架构测试**：`ruff`、架构测试、安全/工作流脚本均通过；全量 `pytest` 为 `712 passed, 2 skipped, 4 failed`（4 项均为离线 PyPI 联网失败，2 项因缺少 `mypy` 和 `bandit` 跳过），需在完整工具链环境补齐 `mypy` 与 `bandit` 实测。
- [ ] **R1-06（P1）— 统一 Finding Register、REV-013 和 Evidence**：发现 `docs/audits/REV-013/05`、`08` 与当前代码/清理后 `ci-evidence/` 存在口径漂移（如 `F02` 实未修改、`08` 仍引用旧 `de692e6` 基线与 subset evidence），待统一更新。
- [ ] **R1-07（P1）— 验证 Forgejo CI 与关键质量门禁**：当前环境无法连接 `forgejo.lan:2223`，受环境阻塞，尚未取得 Forgejo runner 证据。
- [x] **R1-08（P1）— 输出工程基线报告和遗留风险清单**：已输出 [`R1-ENGINEERING-BASELINE-REPORT.md`](R1-ENGINEERING-BASELINE-REPORT.md)。

**当前 R1 实测完成度**：`2/8` 项完全闭合，`5/8` 项存在待补齐/待裁决/工具缺失项，`1/8` 项受内网环境阻塞；**R1 阶段门禁尚未全部通过，后续轮次应优先关闭 R1 遗留 P0 阻塞项（R1-02、R1-03、R1-05）后再进入 R2。**

---

## 五、端到端总体验收标准（R4 出口基准）

1. **写入决策**：Hermes 写入固定非敏感测试项目的技术决策。
2. **补充记录**：Codex 读取该决策并补充实现记录。
3. **更新进度**：Cursor 读取实现记录并更新开发进度。
4. **跨会话延续**：Hermes 在新会话中读取更新后的项目状态。
5. **权限撤销**：撤销其中一个 Agent 的写入权限，验证后续写入被 LIMU 授权层拒绝。
6. **审计追溯**：核验事件链（`JsonlEventStore`）、证据（`EvidenceStore`）与 Hindsight 实际副作用一致。

---

## 六、暂缓事项（Scope Guard）

以下事项在 R1–R5 稳定闭环前保持暂缓：
- Mem0、Zep、Cognee 等第二后端适配；
- 自研记忆引擎或复杂记忆评分系统；
- 通用 Agent 编排框架或大型 Web 控制台；
- 企业级计费与复杂多租户隔离；
- 原生 Host Plugin 发行包实现（`ADR-014` 保持 Planned，优先通过现有 CLI / SDK / MCP / Skills 路径落地三工具集成）。
