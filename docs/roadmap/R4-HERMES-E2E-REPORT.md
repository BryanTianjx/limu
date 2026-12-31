# R4 Hermes 实机联调与 E2E 测试报告（Task 5）

> **状态说明**：本文为 **2026-12-29 历史版本**，记录的是旧环境（6 个 Hermes profile、端口 8888、隔离 HERMES_HOME）的联调结果。**当前生产环境已迁移至 WSL2 + 单主机架构**，端口 `18888`，Hermes 四个 Profile（`default`/`architect`/`engineer`/`verifier`），Hintsight Bank 四个（`personal-memo`/`architect`/`engineer`/`verifier`）。当前阶段的实际验证结果已记录在 [`LIMU-CURRENT-POSITIONING-AND-EXECUTION-PLAN-2026-12-29.md`](./LIMU-CURRENT-POSITIONING-AND-EXECUTION-PLAN-2026-12-29.md) 的 R3/R4 章节中，包括代码变更（commit `0be0275`）、配置映射、跨工具读写回环（S3）与负向测试（S4）的完整证据。

- **日期**：2026-12-29
- **目标环境**：
  - Docker Hindsight 实例：`hindsight-app`（`ghcr.io/vectorize-io/hindsight:1.3.0`，`127.0.0.1:8888->8888/tcp`，PostgreSQL `connected`）
  - 宿主 Hermes Agent：`/home/bryan/.local/bin/hermes`（`v1.1.2` / 安装目录 `~/.hermes/hermes-agent`，含 6 个 profile：`devops-engineer`、`knowledge-engineer`、`project-manager`、`qa-reviewer`、`research-analyst`、`software-engineer`）
  - 安全保护：联调全程使用隔离的 `HERMES_HOME` 与 `XDG_CONFIG_HOME` 及临时测试 Bank（`proj-r4_hermes_live` / `proj-r4_hermes_mgr`），未改动宿主运行中守护进程配置与生产库 `PMem`（验证前后均为 `25583` 条记录）。

---

## 一、联调期间发现并修复的真实集成缺陷

通过真机 `limu agent check` 与 Hermes `MCPManager` 联调，实际暴露并闭环了 4 个关键契约差距：

1. **Hermes MCP 配置路径偏差**：Hermes 实际从 `~/.hermes/config.yaml` 及 `profiles/<p>/config.yaml` 的 `mcp_servers:` 读取 MCP 服务，而非 `mcp.json`。已改造 [`HermesAdapter`](../../providers/hindsight/src/limu/providers/hindsight/host_adapters.py) 读写并校验 `config.yaml`（保留现有键并自动备份 `.bak`），且使用真实存在的虚拟环境可执行路径（`_resolve_limu_mcp_command`）避免子进程 `PATH` 找不到 `limu-mcp`。
2. **`HostPort` 发现与连接检查缺失**：`limu agent check --host hermes` 原本报错 `'HermesAdapter' object has no attribute 'discover'`。已为 `ClientAdapter` 与 `HermesAdapter` 实现 `host_id`、`discover()`、`check_integration()` 与 `install_skill()`；实测 `limu agent check --host hermes --output json` 已能真实识别 Hermes 版本与 6 个 profile，并准确检查 `config.yaml` 绑定状态。
3. **MCP `CallToolResult` 协议不兼容**：Hermes 原生 MCP Python SDK 校验响应时报错 `1 validation error for CallToolResult: content Field required`。已在 [`StdioServer._dispatch`](../../interfaces/mcp-server/src/limu/mcp/server.py) 的 `tools/call` 路径补充标准 MCP `content`、`structuredContent` 与 `isError` 字段，同时保持顶层 LIMU 契约与 `STRICT` 脱敏边界不变。
4. **同步 `retain` 易撞上外部 LLM 切换/限流超时**：实测容器日志显示当默认 LLM（`nvidia/nemotron-3.5-bolt-e4b`）出现 `SSLWantReadError` 超时或备用模型 `Hy4-flash` 触发 `429` 限流时，同步 `POST /memories` 会阻塞 286s–476s 超过 MCP 工具默认 `300s` 超时。已在 [`retain_memory`](../../core/src/limu/core/application/memory.py) 与 `memory_retain` 工具中补齐可选 `"async": true` 开关（默认保持 `false` 向后兼容）。

---

## 二、实机验证证据汇总

### 2.1 `limu` CLI + Live Hindsight 只读巡检

- `limu doctor --output json`：`SUCCEEDED`（Python 3.12.14、Docker v29.10.2、`deploy/compose/basic/hindsight.yaml` 通过）。
- `limu provider banks --output json`：`SUCCEEDED`，实时读回 `PMem` Bank 元数据。
- `limu agent check --host hermes --output json`：真实发现 `hermes` 及其 6 个 profile，并准确检测宿主尚未写入 `mcp_servers.limu` 时给出 `WARN`（未误报 PASS）。
- 注：`limu env audit --output json` 在当前纯外部 LLM 拓扑下如实报告 `provider.containers: 1/2 required service(s) healthy (llama failing)`（因为当前未运行本地 `llama` 容器）。

### 2.2 `limu-mcp` ↔ Live Hindsight 完整读写与撤销链路（同步 `retain`）

通过独立隔离进程测试，真实启动 `/home/bryan/limu/.venv/bin/limu-mcp --host hermes --profile software-engineer --mode basic`（及 `--host codex --profile default`）连接 `http://127.0.0.1:8888`：

| 验证项 | 结果 | 关键实测依据 |
|---|---|---|
| `HermesAdapter` 生成 + Hermes `validate_mcp_server_entry` | PASS | 生成 `config.yaml`，原生校验返回无错误 |
| `initialize` / `tools/list` | PASS | 发现全部 14 个工具，含 `memory_recall` / `memory_retain` / `memory_update` |
| 非授权 Bank (`PMem`) / 无 Grant 写入 / 伪造 `agent_id` | PASS（全部拦截） | 前两者返回 `refused=True, exit_code=3`，伪造 `agent_id` 被 JSON Schema `-32602` 拒绝 |
| Hermes 授权 `memory_retain`（同步）+ `list_memories` + `memory_recall` | PASS | 写入 `proj-r4_hermes_live`，Token 统计自动脱敏，召回 `id=71be2c4f-3039-4d64-8387-87e4f47f9479` |
| Codex (`--host codex --profile default`) 跨进程 `memory_recall` | PASS | 同项目 Bank `proj-r4_hermes_live` 召回同一决策 |
| Hermes `memory_update`（`state=invalidated`） | PASS | 成功失效测试记忆单元 |
| 撤销写权限（`revoke_access`）后带有效 Grant 重试写入 | PASS（拦截） | 执行器门禁拒绝（`exit_code=3`），审计链记录 `namespace_refused` |
| 清理临时 Bank 与 `PMem` 不变性核验 | PASS | 删除 `proj-r4_hermes_live`，`PMem` 保持 `25583` 条记录 |

### 2.3 Hermes 原生 `MCPManager`（`hermes_bootstrap` + `discover_mcp_tools` + `registry.dispatch`）实机加载

在隔离的 `HERMES_HOME`（`software-engineer` profile）与 `XDG_CONFIG_HOME` 中由 Hermes Agent Python 3.14 运行时直接加载 `HermesAdapter` 产出的 `config.yaml`：

- `discover_mcp_tools()` 成功启动 `limu-mcp` 并注册全部 14 个工具（`Servers ready: ['limu'] Tools: 14`）；
- `registry.dispatch('mcp__limu__inspect_memory_banks', {})` 成功返回 Hindsight Bank 列表与 `structuredContent`；
- `registry.dispatch('mcp__limu__memory_recall', {'namespace': 'PMem', ...})` 返回规范拒绝（`unknown namespace kind 'PMem'`）；
- `registry.dispatch('mcp__limu__memory_retain', {'namespace': 'project:r4_hermes_mgr', 'async': True, ...})`（无 Grant）被 `grant` 守卫拦截；
- 带操作员审批 Grant 的 `mcp__limu__memory_retain(..., async=True)` 立即返回 `HTTP 200` 与后台 `operation_id`，随后 `mcp__limu__memory_recall` 返回 `SUCCEEDED`。

---

## 三、遗留环境约束与后续建议

1. **宿主 `~/.hermes/config.yaml` 状态**：为避免干扰运行中的 `gateway.pid`，本次实机验证全部采用隔离 `HERMES_HOME` 镜像配置，尚未修改用户真实 `~/.hermes/config.yaml`。确认后可执行 `HermesAdapter().configure("http://127.0.0.1:8888")` 正式接管。
2. **Hindsight 外部 LLM 稳定性**：宿主容器 `hindsight-app` 当前主 LLM（NVIDIA）与备用 LLM（AMD `Hy4-flash` 限流 `4 RPM`）存在间歇性超时与 `429`，建议在真实多工具日常使用或 R4 Codex/Cursor PoC 期间优先检查 LLM 配额或为 MCP 写操作开启 `async=True`。
3. **下一步（Task 6）**：开展 Codex CLI（`~/.codex/config.toml`）与 Cursor（`/mnt/c/Users/TIAN/.cursor` / `~/.cursor/mcp.json`）真实 MCP 客户端 PoC 及跨三工具联调。
