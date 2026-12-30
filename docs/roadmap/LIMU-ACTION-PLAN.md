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
| `M1-02`（Use Case 数据驱动运行时矩阵） | **已完成** | `tests/architecture/use_case_matrix.py`、`tests/negative/test_use_case_runtime_matrix.py`（覆盖 19 个 Use Case + AST 完备性护卫 + 反向自测） |
| `M1-03`（Core 组合根工厂 `build_core_context`） | **已完成** | `core/src/limu/core/composition.py`；CLI `composition.py` 与 SDK `LIMU.__init__` 均已改调统一工厂 |
| `M1-04`（原生 Plugin 授权证明） | **仅文档立项（暂缓）** | 原生 Host Plugin（`ADR-014`）仍为 Planned，无实现代码 |
| `M1-05`（`OperationRegistry` 单一事实源与完备性守卫） | **已完成** | `core/src/limu/core/execution/operations.py` 收敛 `_side_effects` 唯一映射；`tests/negative/test_m103_and_m105_architecture.py` 验证完备性 |
| `M1-06`（Plugin 能力到 Use Case 注册表） | **仅文档立项（暂缓）** | 依赖原生 Plugin 形态落地 |
| `M1-07`（跨进程白名单子进程启动器） | **仅文档立项（暂缓）** | 当前无跨进程 Plugin 宿主拉起实现 |

---

## 二、总体行动路线（R1 – R6）与阶段门禁

| 阶段 | 优先级 | 目标 | 当前状态 | 阶段准出条件（Gate） |
|---|---|---|---|---|
| **R1：工程基线收敛** | P0 | 确认代码、测试、安全与审计基线 | **已完成 8/8（含 Forgejo Actions Runner 服务端 7/7 工作流、13/13 Job 全绿取证 `Runs 15–21 @ 9b749f2`）** | `R1-01`..`R1-08` 全部 PASS 或形成明确裁决与补齐；无 P0 阻塞项 |
| **R2：Hindsight 统一管理** | P0 | 建立统一连接、Bank 与操作管理 | 待进入（受 R1 门禁约束） | Provider/五包能力矩阵核定、`deploy/` 打包与 live Hindsight 连接打通 |
| **R3：身份、Namespace、授权** | P0 | 建立可信身份与多 Agent 安全隔离 | **代码与实机联调已验证（Hermes + Hindsight 1.3.0）** | Personal / Project / Agent 三层 Namespace 规范与可信 Agent 映射落地并经负向与实机测试 |
| **R4：三工具集成** | P0 | 完成 Hermes、Codex、Cursor 跨工具共享 | **Hermes 宿主实机已正式接入；Codex / Cursor 实机 PoC 按指令推迟** | 按 Hermes → Codex → Cursor 顺序通过端到端共享记忆验收流程（6 步） |
| **R5：运维和可靠性** | P1 | 备份、恢复、迁移、诊断闭环 | **实机备份校验、隔离容器恢复演练（`restore_verified=true`）与诊断已验证** | 真实 Hindsight 环境下备份/恢复演练与诊断闭环通过 |
| **R6：能力增强** | Later | Memory Assurance、多后端、企业能力 | 暂缓 | R1–R5 稳定运行后立项 |

---

## 三、第一轮六个连续任务清单

| 顺序 | 任务 | 交付物 | 状态 | 备注 |
|---|---|---|---|---|
| **1** | 冻结 `main` SHA，审计 `R1-01` 至 `R1-08`（并闭环 `R1-02`/`R1-03`/`R1-06`） | [`R1-ENGINEERING-BASELINE-REPORT.md`](R1-ENGINEERING-BASELINE-REPORT.md) | **已完成 8/8** | `R1-01`..`R1-08` 全部闭合；Forgejo Actions Runner（`limu-wsl-host` v13.3.0）已验证 7/7 工作流全绿（`Runs 15–21`） |
| **2** | 盘点现有 Hindsight Provider 和五个包 | [`R2-CAPABILITY-MATRIX.md`](R2-CAPABILITY-MATRIX.md) | **已完成（代码级盘点 + `banks.py` 路径加固）** | live Docker/Hindsight 实测需宿主服务就绪；已核定 `retain`/`recall`/Host Adapter 缺口 |
| **3** | 复核 MCP 授权和副作用边界 | [`R3-SECURITY-GAP-ANALYSIS.md`](R3-SECURITY-GAP-ANALYSIS.md) | **已完成** | 识别出 `GAP-S1`~`GAP-S6`（单一 `client:mcp`、Codex/Cursor 直连 `/mcp/` 等） |
| **4** | 定义 Project / Personal / Agent Namespace 与 Agent 身份映射 | [`R3-NAMESPACE-AND-IDENTITY-DESIGN.md`](R3-NAMESPACE-AND-IDENTITY-DESIGN.md) | **已完成（架构设计）** | 完成三层 Namespace、Bank 映射、不可篡改 Agent 身份与可撤销授权设计 |
| **5** | 完成 Hermes 接入验证 | [`R4-HERMES-E2E-REPORT.md`](R4-HERMES-E2E-REPORT.md) | **已完成（宿主 `~/.hermes` 根配置及 6 个 profile 已正式接入并验证）** | 已打通 `HermesAdapter` (`config.yaml`)、Hermes `MCPManager`、`CallToolResult`、`limu-mcp` 与 `limu agent check` |
| **6** | 开展 Codex、Cursor PoC | Host 兼容性报告 | **按计划推迟** | 已备好 `CodexAdapter` / `CursorAdapter` 并通过离线测试；按用户要求延后实机验证 |

---

## 四、R1 行动进度跟踪（`R1-01` ~ `R1-08` 核定）

> 说明：进度基于 `main@54103bf` 的实测证据，不虚报 PASS。

- [x] **R1-01（P0）— 冻结 main SHA、依赖版本和运行环境**：已冻结至 `54103bf`（基线报告位于 `dd6a8a8`），并完成 Python/uv/Docker/Forgejo/宿主环境盘点（见基线报告 §1）。
- [x] **R1-02（P0）— 复核 MCP `grant_id`、`operation_id` 授权契约**：已明确 `F02` vs `NEG-018` 裁决边界，`create_backup`/`verify_restore` 已补齐 `operation_id` 参数与 Schema，`grant_guard` 对齐已验证 `principal_id`，`StdioServer` JSON-RPC 包装缺陷已修复。
- [x] **R1-03（P0）— 补齐未授权、过期授权、重放和越权负向测试**：已新增 `tests/negative/test_r1_mcp_authorization.py`，通过 `LIMUMCPServer.call_tool` 与 `StdioServer.handle` 端到端覆盖未授权、过期、单次重放、跨进程吊销、`approver==executor` 越权与参数绑定不匹配。
- [x] **R1-04（P1）— 五个发行包独立构建、安装和导入验证**：已在完整外网环境跑通 `tests/negative/test_package_matrix.py` 全部 `8/8` 项（含独立 wheel 构建、独立 venv 安装导入、PEP 420 正反序、子包边界校验），并验证 `limu-provider-hindsight` 独立 wheel 配合 `LIMU_DEPLOY_DIR` 解析 `hindsight.yaml` 通过。
- [x] **R1-05（P0）— 执行全量测试、静态检查和架构测试**：已补齐 `mypy`（85 个源文件 `0` 报错）、`bandit --severity-level high`（`0` HIGH 风险）、`uv audit`（31 个包无已知漏洞）、`pytest --with mypy --with bandit`（零跳过全绿）及 `core` 覆盖率门禁（`86%` >= `75%`）。
- [x] **R1-06（P1）— 统一 Finding Register、REV-013 和 Evidence**：已对齐 `REV-013/03`、`05`、`08` 与路线图基线，修正自相矛盾陈述并标明 `F02` 闭环及环境限制范围。
- [x] **R1-07（P1）— 验证 Forgejo CI 与关键质量门禁**：已完成 Forgejo Actions 服务端启用及 WSL2 宿主机 `forgejo-runner`（`v13.3.0`，`limu-wsl-host`，标签 `integration-latest:host`，systemd user service）部署与注册；在提交 `9b749f2` 上实跑全部 7 条工作流 / 13 个 Job 全部通过（`status=1`）：`ci-integration.yml`（Run 15：`integration-contract`、`live-hindsight`）、`ci-package.yml`（Run 16：`package-builds`、`pep420-matrix`）、`ci-quality.yml`（Run 17：`type-check`、`coverage`）、`ci-release-check.yml`（Run 18）、`ci-release-gate.yml`（Run 19）、`ci-security.yml`（Run 20：`vuln-scan`、`security-scan`、`secret-scan`）、`ci-test.yml`（Run 21：`test`、`plugin-capability-guard`）。
- [x] **R1-08（P1）— 输出工程基线报告和遗留风险清单**：已输出 [`R1-ENGINEERING-BASELINE-REPORT.md`](R1-ENGINEERING-BASELINE-REPORT.md)。

**当前 R1 实测完成度**：`8/8` 项已全部实测闭合（`R1-01`..`R1-08`）。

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
