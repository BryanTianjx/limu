# Agent → Memory Bank 路由规则（模板）

> 脱敏模板：真实路由表由私有配置仓库维护。本文件只定义规则与占位符，
> 不保存个人 Bank 映射或 profile 配置。

## 路由表（模板）

| Agent / Profile | 主 Bank（写入） | 只读副 Bank（recall） | 说明 |
|---|---|---|---|
| `<agent>` | `<primary-bank>` | `<read-only-bank>` | `<description>` |

## 规则

1. **主 Bank 唯一**：每个 Agent profile 只有一条写入路径（主 Bank），避免同一事实被写进多个 Bank。
2. **只读副 Bank**：参考 Bank 被读取，不被写入。
3. **跨 Bank 不串用**：不同协议/项目 Bank 之间严格隔离，不得交叉读写。
4. **dispatcher 不记忆**：dispatcher 仅做路由与委派，不持有 Bank，避免路由决策污染记忆。
5. **默认 Bank 兜底**：未在上表中的 Agent 使用默认 Bank。
6. **项目级知识不外泄**：项目/协议实现细节不得进入个人上下文 Bank。

## Bank 命名与别名

- 服务端 canonical bank id 必须与本地 manifest 一致。
- alias 只在服务端解析，读/recall/写入均落到 canonical bank，不产生第二份数据。
- 新增/修改 alias 时同步更新服务端与私有配置，不在产品仓库保存映射。

## 与 Hermes 配置的对应关系

- profile 级 Bank 路由由该 profile 私有配置中的 `bank_id` 落地，而不是靠约定。
- `recall_additional_banks` 决定只读副 Bank。
- 产品仓库只保留契约与规则，不保留 `~/.hermes` 或任何私有配置副本。