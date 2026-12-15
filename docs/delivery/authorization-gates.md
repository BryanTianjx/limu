# 交付授权与副作用门禁（GAP-07）

> 文档编号：HD-DELIVERY-003
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/authorization.py`

## 1. 原则

**只读是默认状态，每一次有后果的变更都需要显式且有范围的授权。**

之前的状态是混杂的：有的命令交互式确认，有的直接写，写探针靠一个容易漏看的 flag。对客户环境不可接受——诊断命令绝不应该改变任何东西，变更也绝不应该误发生。

## 2. 授权模型

一份授权命名三件事：

| 项 | 含义 | 例 |
|---|---|---|
| **operation** | 变更的种类 | `restore`、`deploy`、`client-config-write` |
| **target** | 变更作用的对象 | `/var/backups/one`、`nas-protocol-stack-engineering` |
| **impact** | 给人看的变更说明 | `恢复备份会清空目标数据` |

**为某个 target/operation 组合的授权，不能用于另一个组合。** `Authorization.require()` 比对全部三项，不匹配即抛 `AuthorizationError`，调用方必须不做任何变更。

授权记录了 **fingerprint**（三项的 SHA-256），用于审计与比对。

## 3. 变更操作清单

`MUTATING_OPERATIONS` 是**契约**，不是注释。新增变更类命令必须登记到这里：

| operation | 含义 |
|---|---|
| `deploy` | 启动/重建 Compose 服务 |
| `service-restart` | 重启 Compose 服务 |
| `client-config-write` | 写入客户端配置（Hermes / Cursor MCP 配置等） |
| `probe-write` | 向 Memory Bank 写入探针记忆 |
| `probe-cleanup` | 清理（软删除）探针记忆 |
| `bank-provision` | 创建/更新 Memory Bank |
| `backup` | 生成备份工件 |
| `restore` | 恢复备份（会清空目标数据） |
| `upgrade` | 升级镜像并重建服务 |
| `delete` | 删除数据或工件 |

对未知 operation 调用 `grant()` 或 `require()` 都会抛错，不会静默放行。

## 4. Dry-run

`dry_run=True` 的含义是"说明将要发生什么，不改变任何东西"。

门禁在操作**之前**检查，且操作本身不执行变更。`Authorization.plan()` 渲染操作员看到的原文：

```
DRY RUN — 不会执行任何变更
  操作: restore — 恢复备份（会清空目标数据）
  目标: /var/backups/one
  授权人: operator
```

同一段文本也写进审计记录，因此"批准的"与"看到的"是同一件事。

## 5. 审计事件

每次决策都记录：事件类型、actor、dry-run 标志、operation、target、impact、context、fingerprint。

审计输出**不含**凭据、连接串或记忆正文——`target` 等字段在写入前经 `redact_text()` 处理。

拒绝也会被记录（`event: denied`），带拒绝原因。

## 6. CLI 用法

```bash
# 只读：不需要授权
hindsight-deploy workflow audit

# 变更：必须显式授权，格式 <operation>:<target>
hindsight-deploy workflow launch --approve probe-write:nas-protocol-stack-engineering

# dry-run：任何变更都不执行
hindsight-deploy workflow launch --dry-run

# Agent 记忆闭环验收
hindsight-deploy memory-loop --bank nas-protocol-stack-engineering
hindsight-deploy memory-loop --bank nas-protocol-stack-engineering \
    --write-probe --cleanup --approve probe-write:nas-protocol-stack-engineering
```

`memory-loop` 的 `--approve` 会被校验与请求**一致**：请求 `probe-write:bank-A` 而授权 `probe-write:bank-B` 时直接拒绝。

## 7. 负向测试

`tests/test_delivery_safety.py::TestAuthorization` 与 `::TestWorkflows` 覆盖：

- 缺失、畸形或被拒绝的授权导致**零变更**；
- dry-run 不产生文件系统、进程、网络写入或数据库变更；
- 一个 target/operation 的授权不能授权另一个；
- 审计输出不含凭据、连接串或记忆正文。
