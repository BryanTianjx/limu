# Agent 记忆读写闭环验收（GAP-04）

> 文档编号：HD-DELIVERY-006
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/memory/agent_loop.py`

## 1. 为什么需要它

"客户端配置指向了 Hindsight"**不是**"客户端能用 Hindsight"的证据。配置可能写对了但没生效（文件写错、键名变了、客户端没重启、凭据被拒）。

唯一有效的证据是：**一次真实写入，随后一次真实召回**，而且走的是 Agent 实际使用的路径。

## 2. 验收链路

```
版本元组 → API 健康 → MCP 握手 → 工具发现 → Bank 访问
        → 写入探针 → 等待可列举 → 召回该探针 → 回收探针
```

| 阶段 | 失败意味着 |
|---|---|
| `api_health` | 服务不可达，后面的都没意义 |
| `mcp_handshake` | MCP 端点不工作，或不返回 `mcp-session-id` 头 |
| `tool_discovery` | 缺少 `retain` / `recall` 工具，Agent 无法读写 |
| `bank_access` | 目标 Bank 不存在或无权访问 |
| `retain` | 写入未完成（状态不是 `completed`） |
| `write_visible` | 写入提交了但索引未完成，召回会漏 |
| `recall` | 召回未命中本次写入的标记——写入路径没真正生效 |
| `cleanup` | 探针未被回收（软删除失败） |

## 3. 关键实现细节

### 3.1 写入是异步的

MCP `retain` 工具返回：

```json
{"status": "accepted", "message": "Memory storage initiated",
 "operation_id": "cdf66cdd-..."}
```

**记忆在数秒后才出现。** 紧接着发起的召回会与写入竞争，结果是"召回不到"——一个**假失败**。

因此：

1. 写入用 `sync_retain`（返回 `status: completed`）；
2. 之后**轮询记忆列表**，直到标记可列举（`write_visible` 阶段），而不是猜一个固定延时。

这个行为是在真实部署上实测发现的：首次运行 `retain` 后立刻 `recall` 失败，随后 20 秒后同一条记忆出现在 Bank 里。

### 3.2 召回必须命中本次写入的标记

每次探针写入携带唯一标记：

```
hindsight-deploy agent-loop probe 417b3b006335
```

召回必须**包含这个标记**才算通过。命中一条既有记忆**不算**通过——那不能证明写入路径有效。

### 3.3 回收只碰本次探针

回收按**唯一标记**匹配记忆，不是按"最近的记忆"。因此不会误删客户的记忆。

上游没有按 id 的硬删除，所以回收是**软删除**（`PATCH .../memories/{id}` 带 `{"state": "invalidated"}`）：事实退出召回与整合，但保留在 Bank 中以备审计，可恢复。

### 3.4 只读是默认

不加 `--write-probe` 时，写入与召回阶段都是 `NOT CHECKED`——写入路径**没有**被验证过，不能报成通过。

## 4. 用法

```bash
# 只读：验证链路可达，不写任何东西
hindsight-deploy memory-loop --bank <bank-id>

# 写入 + 召回 + 回收（需要显式授权）
hindsight-deploy memory-loop --bank <bank-id> \
    --write-probe --cleanup --approve probe-write:<bank-id>
```

授权与请求必须一致：请求 `probe-write:bank-A` 而授权 `probe-write:bank-B` 会被拒绝。

### 4.1 隔离 Bank

验收必须跑在**隔离测试 Bank** 上。把合成内容写进客户 Bank 会污染他们的数据。

本机使用的隔离 Bank：`nas-protocol-stack-engineering`（验收前为空 Bank）。

## 5. 已验证的版本组合

一次真实通过（2026-12-14，本机 WSL2 / Docker 29.1.3）：

| 项 | 值 |
|---|---|
| Hindsight API 版本 | `1.3.0` |
| 镜像 | `ghcr.io/vectorize-io/hindsight:1.3.0` |
| MCP 协议版本 | `2024-11-05` |
| 客户端 | `hermes` |
| Bank | `nas-protocol-stack-engineering`（隔离） |
| Provider | `nvidia/nemotron-3.5-super-vl:free`（OpenRouter 兼容端点） |

实测结果：

```
OK  api_health: status=healthy
OK  mcp_handshake: session dd0b14b6766d…
OK  tool_discovery: 49 tools
OK  bank_access: nas-protocol-stack-engineering is among 6 accessible bank(s)
OK  retain: probe marker written to nas-protocol-stack-engineering
OK  write_visible: the written marker is listable
OK  recall: marker found in the recall result
OK  cleanup: 1 probe memory/memories retired
```

回收后 Bank 计数回到 0；其余 5 个 Bank 的记忆数未变（12041 / 957 / 450 / 468 / 81），全部 Bank 的探针标签计数为 0。

## 6. 版本元组

`VersionTuple` 记录被实际验证过的组合：Hindsight API 版本、MCP 协议版本、客户端、Bank、Provider、模型。

**只有闭环真正跑通时才会记录完整元组**——未验证的组合不能被当作已支持。

## 7. 未覆盖的范围

- 不是"所有 Agent 都兼容"的声明：只验证了上表中的一个组合；
- 不是长期记忆质量评估：这里只验证"写得进、召得回"；
- 不迁移任何客户数据。
