# Agent → Memory Bank 路由规则

> 本文件是版本管理的事实源。Bank 隔离由**明确的路由规则**实现，不依赖 Bank 名称的隐式约定。

## 路由表

下表与 `~/.hermes/hindsight/config.json` 及各 profile 的
`~/.hermes/profiles/<name>/hindsight/config.json` 保持一致（2026-11-04 实测校对）。

| Agent / Profile | 主 Bank（写入） | 只读副 Bank（recall） | 说明 |
|---|---|---|---|
| `default`（主会话，人机协作） | `personal-bryan` | `nas24501-codec`, `wifi-codec`, `protocol-knowledge`, `hermes-ops` | 个人长期上下文 + 跨项目参考 |
| `hermes-ops` 基础设施运维 | `hermes-ops` | — | 部署、记忆服务、配置与回滚路径 |
| `wifi-spec2src-agent` | `wifi-codec` | `protocol-knowledge` | WiFi 规范转源码 |
| `wifi-review-agent` | `wifi-codec` | — | WiFi 代码审查 |
| `wifi-test-agent` | `wifi-codec` | — | WiFi 测试验证 |
| `nrnas-spec2src-agent` | `nas24501-codec` | `protocol-knowledge` | NR-NAS 规范转源码 |
| `nrnas-review-agent` | `hermes-ops` | `protocol-knowledge` | NR-NAS 代码审查（审查记录入运维库） |
| `nrnas-test-agent` | `nas24501-codec` | `protocol-knowledge` | NR-NAS 测试验证 |
| `procodec-wifi-agent` | `wifi-codec` | `protocol-knowledge` | WiFi 编解码子任务 |
| `procodec-nrnas-agent` | `nas24501-codec` | `protocol-knowledge` | NR-NAS 编解码子任务 |
| `procodec`（dispatcher） | `protocol-knowledge` | — | 只路由委派 |

## 规则

1. **主 Bank 唯一**：每个 Agent profile 只有一条写入路径（主 Bank），避免同一事实被写进多个 Bank。
2. **只读副 Bank**：`protocol-knowledge` 作为参考 Bank 被读取，不被协议类 Agent 写入。
3. **跨 Bank 不串用**：协议类 Agent 不得写入或读取其他协议的 Bank（`wifi-codec` ↔ `nas24501-codec` 严格隔离）。
4. **dispatcher 不记忆**：`procodec` 仅做路由与委派，不持有 Bank，避免路由决策污染记忆。
5. **默认 Bank 兜底**：未在上表中的 Agent 使用 `personal-bryan`。
6. **项目级知识不外泄**：`wifi-codec` / `nas24501-codec` 中的协议实现细节不得进入 `personal-bryan`。

## Bank 命名：`nas24501-codec` 与 `3gpp-codec` 的关系

服务端 canonical bank id 是 **`nas24501-codec`**（与 `memory-bank/nas24501-codec/manifest.json`
及全部 profile 配置一致）。

`3gpp-codec` 作为 **alias** 保留在服务端（`bank_aliases` 表），指向 `nas24501-codec`：

    SELECT alias, bank_id FROM bank_aliases;
    -- 3gpp-codec | nas24501-codec

alias 在服务端全局解析：对 `3gpp-codec` 的读、recall、写入均落到 canonical bank
`nas24501-codec`，不产生第二份数据。保留 alias 是为了让旧脚本、旧配置和历史文档中
出现的 `3gpp-codec` 继续可用。

新增/修改 alias：

    POST   /v1/{tenant}/banks/nas24501-codec/aliases   {"alias": "3gpp-codec"}
    DELETE /v1/{tenant}/banks/nas24501-codec/aliases/3gpp-codec

## 与 Hermes 配置的对应关系

Hermes 插件的 Bank 选取顺序（`~/.hermes/plugins/hindsight/__init__.py`）：

1. `HINDSIGHT_BANK_ID` 环境变量（最高优先级）
2. `config.json` 的 `bank_id`
3. `bank_id_template`（按 project/platform/user 模板展开）
4. 默认 `hermes`

因此 profile 级的 Bank 路由通过每个 profile 的 `~/.hermes/profiles/<name>/hindsight/config.json`
中的 `bank_id` 字段落地，而不是靠约定。`recall_additional_banks` 决定只读副 Bank。

## 服务端 Bank 集合

服务端实际存在的 Bank 由 `memory-bank/*/manifest.json` 声明，并由
`hindsight-deploy provision` 创建。二者的差集由 `hindsight-deploy provision` 的
报告暴露——本地声明不等于服务端存在，这是本架构被反复验证过的事实。

当前 manifest 声明 6 个 bank：5 个**正式** bank 与服务端一一对应，另加 1 个
**验证专用**的可销毁 bank（不属于任何 Agent 的读写路径）。

正式 bank（5 个）：

| bank_id | purpose |
|---|---|
| `personal-bryan` | `personal_long_term_context` |
| `hermes-ops` | `hermes_infrastructure_operations` |
| `nas24501-codec` | `3gpp_protocol_codec` |
| `wifi-codec` | `wifi_protocol_codec` |
| `protocol-knowledge` | `protocol_knowledge_engineering` |

验证专用 bank（1 个，可销毁）：

| bank_id | 用途 | 路由 |
|---|---|---|
| `memassure-e2e-test` | `memassure agent validate` 的合成探针 | 无 Agent 写入；仅 E2E 验证使用 |

`memassure-e2e-test` 在 `memory-bank/memassure-e2e-test/manifest.json` 中以
`isolation.disposable = true` 显式声明（服务端不存 purpose/tags，隔离边界由本地
manifest 声明 + 服务端存在性共同成立，见 ADR-032）。它不启用 seed。

已移除的 bank（无服务端数据、无 profile 引用）：`personal-core`、`personal-learning`、
`personal-workspace`、`3gpp-codec`（后者的能力由 alias 承接）。
