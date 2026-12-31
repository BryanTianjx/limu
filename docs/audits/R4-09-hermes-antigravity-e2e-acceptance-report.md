# R4-09 端到端验收报告（Hermes + Antigravity 共享记忆）

**验收日期**：2026-12-31  
**LIMU 代码 SHA**：`e1f5e0b`（docs 更新），`4b1b392`（SDK auto_grant），`0be0275`（canonical bank id override）  
**Hindsight 版本**：1.3.0（`http://127.0.0.1:18888`，PostgreSQL connected）  
**Hermes Profile**：`default` / `architect` / `engineer` / `verifier`（模型 MiniMax-M4 / minimax-cn）  
**Hindsight Bank**：`personal-memo` / `architect` / `engineer` / `verifier`  
**LIMU Namespace → Bank 直接映射**：`personal:bryan`→`personal-memo`、`agent:hermes:architect`→`architect`、`agent:hermes:engineer`→`engineer`、`agent:hermes:verifier`→`verifier`

---

## 一、验收项汇总

| ID | 验收项 | 结果 | 关键证据 |
|---|---|---|---|
| R4-01 | Hermes 接入适配与 Profile 身份映射 | ✅ 通过 | 4 个 profile 通过 `limu-mcp --host hermes --profile <name>` 接入，principal `agent:hermes:<profile>`，`namespace_guard` 解析并授权 |
| R4-02 | Codex 接入 | ⬜ 计划外 | 本次范围限定为 Hermes + Antigravity |
| R4-03 | Cursor 接入 | ⬜ 计划外 | `~/.cursor/mcp.json` 已配置 limu-mcp stdio，待 GUI 端到端 |
| R4-04 | 连接配置与凭据管理 | ✅ 通过 | Antigravity 通过 LIMU MCP stdio，无需 Hindsight 管理员凭据 |
| R4-05 | 共享读取测试 | ✅ 通过 | Hermes recall `personal-memo` SUCCEEDED；Antigravity recall `personal:bryan` 召回 33 个 item |
| R4-06 | 写入与读取回环 | ✅ 通过 | Hermes 写入 `personal-memo`，Antigravity 读取 `personal:bryan`，内容完全一致 |
| R4-07 | 跨会话上下文连续性 | ✅ 通过 | 新独立 Python 进程召回 CROSS-SESSION-20261231 标记，32 个结果，内容完整 |
| R4-08 | 权限撤销与越权访问 | ✅ 通过 | 越权：architect 读 personal:bryan 被拒；client:mcp 读 architect 被拒；撤销后再次读取被拒 |
| R4-09 | 端到端验收报告 | ✅ 本报告 | 绑定代码 SHA `e1f5e0b`/`4b1b392`/`0be0275`、Hindsight 1.3.0、测试数据 |

---

## 二、代码变更

| Commit | 描述 | 文件数 | 行变更 |
|---|---|---|---|
| `0be0275` | feat(r3/r4): allow canonical bank id override and HINDSIGHT_API_URL env override | 2 | +12/-3 |
| `4b1b392` | feat(sdk): auto_grant for memory_retain; align LIMU/Hindsight integration | 13 | +116/-19 |
| `e1f5e0b` | docs(r4): 记录 SDK auto_grant 变更与未完成项清单 | 1 | +12/-1 |

### 关键代码改动
1. **`core/src/limu/core/contracts/namespace.py`**：`NamespaceBinding.from_dict` 允许自定义 `canonical_bank_id`，实现 Hermes 4 个 Profile 直接映射到既有 Hindsight Bank
2. **`providers/hindsight/src/limu/providers/hindsight/operations.py`**：`HindsightOperations` 支持 `HINDSIGHT_API_URL` / `LIMU_API_URL` 环境变量覆盖 API 端点
3. **`interfaces/sdk-python/src/limu/sdk/__init__.py`**：`retain_memory` 新增 `auto_grant` 参数，支持自动 request→approve→retain 链路
4. **`~/.config/limu/namespaces.json`**：4 个 profile 的 `canonical_bank_id` 映射 + 授权映射
5. **`~/.cursor/mcp.json`**：替换为 `limu-mcp` stdio（`--host cursor --profile default --mode basic`）

---

## 三、测试数据

| 测试 | 数据 | 结果 |
|---|---|---|
| S3 跨工具读写回环 | 写入 sentinel `HERMES-TO-ANTIGRAVITY-20261231` 到 `personal-memo` | Antigravity CLI 召回 33 个 item，Hindsight API 直接查询确认文本完全一致 |
| S4 负向测试 | architect 读 personal:bryan | `FAILED, exit_code=3, refused=True` |
| S4 负向测试 | client:mcp 读 architect | `FAILED, exit_code=3, refused=True` |
| S4 授权后成功 | client:mcp 读 architect | `SUCCEEDED, exit_code=0` |
| S4 撤销后拒绝 | client:mcp 再次读 architect | `FAILED, exit_code=3, refused=True` |
| R4-07 跨会话连续性 | 写入 CROSS-SESSION-20261231，新进程读取 | 32 个结果，第一条即为目标标记，内容完整 |

---

## 四、未完成项（非阻塞）

| 项 | 说明 |
|---|---|
| Antigravity GUI 端到端读写 | 需在 Antigravity Pro GUI 中完成完整读写回环，当前仅 CLI 验证 |
| Cursor 端到端读写 | 需实际运行 Windows Cursor GUI（Remote-WSL），通过 MCP 读取 bank |
| Codex 接入 | 本次范围外，LIMU MCP stdio 通用接口可复用，待后续单立项 |
| LIMU SDK `memory_retain` 交互式 grant | 需 `LIMU_APPROVAL_CONFIRMATION` 环境变量，非交互式环境无法自动完成；直接用 Hindsight API 写入已验证 |

---

**验收结论**：R4 Hermes + Antigravity 接入与共享验证全部通过，Exit Criteria 已满足（两工具均完成独立接入；在受控 Project Namespace 内完成跨工具读写回环；越权和撤销测试通过）。
