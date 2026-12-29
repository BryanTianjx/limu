# R2 能力矩阵：五个发行包与 Hindsight Provider 真实盘点

- **任务编号**：任务 2（R2 前置盘点）
- **基线状态**：`main`（`f510565` 之后，含 `banks.py` 独立路径加固）
- **盘点原则**：严格区分“离线可测已验证”、“依赖 live Hindsight/Docker 运行时”、“底层 client 已有但未接入 Application/MCP”与“占位/不完整实现”。

---

## 一、五个发行包独立构建与安装能力矩阵

| 发行包 | 目录 | 声明依赖 | 独立 Wheel 边界 | 独立安装路径与资产依赖现状 |
|---|---|---|---|---|
| `limu-core` | `core/` | `httpx>=0.27` | 仅含 `limu.core.*` | 默认状态目录统一通过 [`default_layout()`](../../core/src/limu/core/contracts/store.py) 解析 `XDG_CONFIG_HOME` / `~/.config/limu`。 |
| `limu-cli` | `apps/cli/` | `limu-core>=0.1,<0.2`, `typer>=0.12`, `click>=8.1` | 仅含 `limu.apps.*` | 通过 [`composition.py`](../../apps/cli/src/limu/apps/cli/composition.py) 装配 `HindsightProvider`（缺失时降级注册通用 Host）。 |
| `limu-provider-hindsight` | `providers/hindsight/` | `limu-core>=0.1,<0.2`, `httpx>=0.27`, `pyyaml>=6.0`, `jsonschema>=4.20` | 仅含 `limu.providers.*` | **关键核定**：wheel 不包含仓库级 `deploy/` 与 `memory-bank/`。源码检出下通过 `parents[6]` 自动定位；独立 wheel 安装需设置 `LIMU_DEPLOY_DIR`（[`settings.py`](../../providers/hindsight/src/limu/providers/hindsight/settings.py)）与 `LIMU_MEMORY_BANK_DIR`（[`banks.py`](../../providers/hindsight/src/limu/providers/hindsight/banks.py)）。 |
| `LIMU`（Python SDK） | `interfaces/sdk-python/` | `limu-core>=0.1,<0.2` | 仅含 `limu.sdk.*` | `provider` 为可选运行时依赖，未安装时抛出带包名指引的 `ImportError`（`NEG-PKG-002`）。 |
| `LIMU-MCP` | `interfaces/mcp-server/` | `limu-core>=0.1,<0.2`, `limu>=0.1,<0.2` | 仅含 `limu.mcp.*` | 暴露 11 个工具与 `limu-mcp` stdio JSON-RPC 进程入口（[`server.py`](../../interfaces/mcp-server/src/limu/mcp/server.py)）。 |

### 1.1 `settings.py` 与 `banks.py` 独立安装路径核定详情

1. **[`settings.py`](../../providers/hindsight/src/limu/providers/hindsight/settings.py)**：
   * 默认 `COMPOSE_ROOT = REPO_ROOT / "deploy" / "compose"`（`parents[6]`）；
   * 已支持 `LIMU_DEPLOY_DIR` 覆盖 `compose_root()`，用于脱离源码树的 wheel 安装部署；
   * `HindsightProvider` 与 `HindsightOperations` 已改为实例级配置，不再篡改模块全局 `settings` 单例；`save_env_file()` 已使用 `atomic_write_text(..., mode=0o600)`。
2. **[`banks.py`](../../providers/hindsight/src/limu/providers/hindsight/banks.py)**：
   * 默认 `MANIFEST_ROOT = ROOT / "memory-bank"`（`parents[6]`）；
   * 已新增 `LIMU_MEMORY_BANK_DIR`（`MEMORY_BANK_DIR_ENV`）覆盖 `manifest_root()` / `schema_file()` / `routing_file()`，使 `load_manifests()`、`validate()`、`routed_bank_ids()` 及 `HindsightProvider.isolation_proof()` 在独立 wheel 环境下均可显式定位配置树。
   * 残留项：`banks.py` 中的 `STATE = Path.home() / ".hindsight/state/provisioning-state.json"` 仍为模块常量（可在 R2/R5 接入 `default_layout()` 或状态目录参数化）。

---

## 二、Hindsight Provider 分层能力盘点

### 2.1 `ProviderPort` / `ProviderOperationsPort` 已暴露能力

| 能力域 | 实现位置 | 当前状态 | 真实覆盖与限制 |
|---|---|---|---|
| 身份与版本探测（`identity`） | [`adapter.py`](../../providers/hindsight/src/limu/providers/hindsight/adapter.py) | 已实现 / 离线单测 | 探测 `/health` 与 `/version`，不可达时返回 `status="unreachable"`，不伪造成功。 |
| 部署健康检查（`health`） | [`adapter.py`](../../providers/hindsight/src/limu/providers/hindsight/adapter.py)、[`diagnostics.py`](../../providers/hindsight/src/limu/providers/hindsight/diagnostics.py) | 已实现 / 依赖 Docker & API | Compose 服务级发现（`hindsight` / `db`），禁止名称子串误匹配 `llama` sidecar；含可选 `--check-llm`。 |
| 错误分类诊断（`diagnose` / `diagnose_status`） | [`provider_errors.py`](../../providers/hindsight/src/limu/providers/hindsight/provider_errors.py) | 已实现 / 离线契约通过 | 状态码与分类表同文档 [`provider-error-taxonomy.md`](../delivery/provider-error-taxonomy.md) 双向绑定验证。 |
| Bank 列举（`list_banks`） | [`adapter.py`](../../providers/hindsight/src/limu/providers/hindsight/adapter.py) | 已实现 / 离线契约通过 | 从 `/v1/{tenant}/banks` 映射 `MemoryBank`。 |
| 隔离证明签发（`isolation_proof`） | [`adapter.py`](../../providers/hindsight/src/limu/providers/hindsight/adapter.py) | 已实现 / 离线契约通过 | 联合校验实况存在性 + 本地 Manifest `isolation.disposable` + `ROUTING.md` 排除；`production` 模式强制签名 MAC（`LIMU_ISOLATION_PROOF_KEY*`）。 |
| 部署规划与启动（`plan_deployment` / `apply_deployment`） | [`operations.py`](../../providers/hindsight/src/limu/providers/hindsight/operations.py) | 已实现 / `apply` 依赖 Docker | `plan_deployment` 解析 Compose；`apply_deployment` 参数 Bug 已修复，需 live Docker 实测。 |
| 备份创建与完整性校验（`create_backup` / `verify_backup`） | [`backup.py`](../../providers/hindsight/src/limu/providers/hindsight/backup.py)、[`restore.py`](../../providers/hindsight/src/limu/providers/hindsight/restore.py) | 已实现 / `create` 依赖 Docker | 写前严格门禁（单一工件 + `.sha256` + `manifest.json` 核验）；明确区分“完整性”与“可恢复性”。 |
| 隔离恢复演练（`test_restore`） | [`restore.py`](../../providers/hindsight/src/limu/providers/hindsight/restore.py) | 已实现 / 依赖 Docker | 在一次性容器内执行恢复校验，仅成功时置 `restore_verified=True`。 |
| 合成 E2E 闭环（`run_e2e`） | [`e2e.py`](../../providers/hindsight/src/limu/providers/hindsight/e2e.py) | 已实现 / 依赖 live Hindsight | 走 `health -> retain -> write_visible -> recall -> cleanup`，清理结果独立报告，禁止吞错。 |

### 2.2 底层 `HindsightClient` 已有但尚未接入 LIMU 共享应用层的能力（**R2–R4 核心缺口**）

核对 [`client.py`](../../providers/hindsight/src/limu/providers/hindsight/client.py) 与 [`core/application/`](../../core/src/limu/core/application/__init__.py)：

| 能力 | 底层实现 | 当前 Application / CLI / SDK / MCP 状态 | 对多 Agent 共享目标的影响 |
|---|---|---|---|
| `retain`（写入记忆） | `HindsightClient.retain()`（`POST /v1/{tenant}/banks/{bank_id}/memories`） | **未接入**（仅 `e2e.py` 内部探测使用） | 三工具无法通过 LIMU 受控写入项目共享记忆。 |
| `recall`（检索记忆） | `HindsightClient.recall()` / `recall_timed()` | **未接入**（仅 `e2e.py` 内部探测使用） | 三工具无法通过 LIMU 受控读取与延续记忆。 |
| `update_memory` / `list_memories` | `HindsightClient.update_memory()` / `list_memories()` | **未接入** | 无法经 LIMU 更新或失效过时记忆条目。 |
| `create_bank` / `update_bank` / `load_manifests` | `HindsightClient` + `banks.py` | **未接入**（仅 Manifest 校验存在） | LIMU 尚无统一的 `bank.provision` 用例，无法按 Namespace 自动建库与对账。 |
| `token_usage` / `recall_latency` / `metrics` | `client.py` + `metrics.py` | **未接入** | 可作为后续可观测性与 R5 诊断增强来源。 |

> **关键实测事实**：Hindsight 1.3.0 的 `CreateBankRequest` 与 `BankListItem` **不保存 `purpose` 与 `tags`**（`banks.py:163-173`、`client.py:210-247`）。因此所有权限归属（`ownership`）、Namespace 类型、录制策略（`recording_policy`）与隔离边界都必须由 **LIMU 本地治理由服务端强制执行**，而不能依赖 Hindsight 服务端元数据。

---

## 三、Host Adapter 能力与接入现状盘点

检查 [`host_adapters.py`](../../providers/hindsight/src/limu/providers/hindsight/host_adapters.py) 与 [`hosts.py`](../../providers/hindsight/src/limu/providers/hindsight/hosts.py)：

| Host | 配置文件路径 | 当前 `configure()` / `verify()` 实际行为 | 真实问题（进入 R4 前必须修正） |
|---|---|---|---|
| **Hermes** | `~/.hermes/hindsight/config.json` 与 `~/.hermes/profiles/<profile>/hindsight/config.json` | 写入 `mode=local_external`、`api_url`、`apiUrl`、`bank_id` | 直连 Hindsight REST API + 单 profile 单 `bank_id`；尚未绑定 LIMU 授权/MCP 网关与三层 Namespace 路由策略。 |
| **Codex** | `~/.codex/config.toml` | 写入 `[mcp_servers.<name>]`，含 `command = "npx"`、`args = ["-y", "@modelcontextprotocol/server-everything"]`、`url = "{api_url}/mcp/"` | **严重缺陷**：既混合了 stdio 占位包 `@modelcontextprotocol/server-everything`，又将 URL 指向 Hindsight 原生 `/mcp/`，**完全绕过 LIMU**。 |
| **Cursor** | `~/.cursor/mcp.json` | 写入 `mcpServers.<name>.url = "{api_url}/mcp/"` | 直接指向 Hindsight 原生 `/mcp/` 端点，**完全绕过 LIMU 授权、隔离与审计**。 |
| **Generic MCP** | 显式 URL | 只读执行 `mcp_handshake` + `mcp_tools` | 仅探测 Hindsight Streamable HTTP，未探测 `limu-mcp` stdio 服务。 |

---

## 四、R2 盘点结论

1. **运维基座已成形，共享记忆工作流尚未接线**：LIMU 当前已具备部署、健康诊断、备份恢复与合成 E2E 的高强度安全骨架；但要支撑“Hermes / Codex / Cursor 共同使用 Hindsight 读写同一项目记忆”，需要在 R2/R3 阶段将 `retain`、`recall`、`update_memory`、`bank.provision` 正式纳入 `core/contracts/operation_types.py`、`OperationRegistry`、`core/application` 与 `LIMUMCPServer`，并修正 `CodexAdapter`/`CursorAdapter` 改为接入 `limu-mcp`（而非直连 Hindsight `/mcp/`）。
2. **独立包路径已闭合**：`settings.py`（`LIMU_DEPLOY_DIR`）与 `banks.py`（`LIMU_MEMORY_BANK_DIR`）均已支持独立 wheel 安装的显式路径覆盖，并通过单元测试验证。
