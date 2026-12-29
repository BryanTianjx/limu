# REV-013 Phase 3 — 架构和接口复核证据

## 验证范围

基线：`main` HEAD `de692e6`
执行日期：2026-12-26
测试文件（scratch，未提交至仓库）：
`/home/bryan/.hermes/cache/scratch/rev013_phase3_negative_tests.py`

## 已验证子任务及结果

### P3-03 Operation Registry 完整性 ✅

| 测试 | 结果 |
| --- | --- |
| 未注册的操作类型，`implementation_id()` 抛出 `ValueError` (fail closed) | PASS |
| 所有已注册的操作类型都有非空 `implementation_id` | PASS |
| `spec()` 返回 `implementation_id=None` 时，`implementation_id()` 必须 fail closed | PASS |

代码位置：`core/src/limu/core/execution/operations.py` (`OperationRegistry.implementation_id`, `default_operation_registry`)

### P3-06 MCP Schema 完整性 (F02) ✅

| 测试 | 结果 |
| --- | --- |
| `run_memory_e2e_test` Schema `required` 仅 `["bank_id"]`，`grant_id`/`operation_id` 非必填 | PASS (发现 F02) |
| 工具声明 `requires_grant=True` 与 Schema 不一致 | PASS (发现 F02) |

代码位置：`interfaces/mcp-server/src/limu/mcp/__init__.py:326-351` (`run_memory_e2e_test` 工具定义)

## 已由现有仓库测试覆盖的子任务

| 子任务 | 覆盖方式 |
| --- | --- |
| P3-01 Domain 依赖边界 | `tests/architecture/test_layer_dependencies.py` (9 条层级规则) |
| P3-02 Application Use Case 一致性 | `tests/test_entrypoint_consistency.py` |

现有架构测试 48 个全部通过（与 Phase 1 负向测试同一批运行）。

## 尚未执行的 Phase 3 子任务

| 子任务 | 状态 |
| --- | --- |
| P3-04 Legacy Callable 入口收敛 | pending |
| P3-05 CLI / SDK / MCP 行为一致性 | pending |
| P3-07 五个发行包独立安装 | pending |
| P3-08 PEP420 Namespace 冲突 | pending |
| P3-09 版本兼容矩阵真实性 | pending |

注意：P3-07/P3-08 需要构建和安装包，P3-09 需要验证兼容矩阵与实际测试一致。这些可能需要更多环境准备。

下一步：可继续 Phase 3 剩余子任务，或进入 Phase 4（产品与交付治理）。

## R1-02 / R1-06 基线同步说明（2026-12-29 增量对齐）

针对原 `de692e6` 冻结基线下的 `F02`（MCP Schema 完整性）遗留冲突，后续整改已给出明确裁决与代码闭环：

1. **F02 vs NEG-018 契约边界**：`apply_deployment`、`create_backup`、`verify_restore` 在 MCP Schema 层将 `grant_id` 设为必填并暴露 `operation_id`；`run_memory_e2e_test` 暴露 `grant_id` 与 `operation_id` 属性，同时保留 `required: ["bank_id"]`，确保无 `grant_id` 调用能够到达共享 `Executor` 授权门禁（不触达 Provider），与 CLI/SDK 一致返回 `refused=True`、`exit_code=3`（满足 `NEG-018` / `NEG-021`）。
2. **Stdio JSON-RPC 信封与执行主体绑定**：修复 `StdioServer.handle()` 将含字符串 `"error"` 的 `UseCaseResult` 误判为 JSON-RPC 错误信封的问题，并修复 `grant_guard` 使用已验证 `principal_id` 作为 `claimed_by`。
3. **新增验证证据**：`tests/negative/test_r1_mcp_authorization.py`（通过 `LIMUMCPServer.call_tool` 与 `StdioServer.handle` 覆盖注解一致性、过期授权、单次授权重放、跨进程吊销、`approver==executor` 越权及 `operation_id`/目标不匹配）。
