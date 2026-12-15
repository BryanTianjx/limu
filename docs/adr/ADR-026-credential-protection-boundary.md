# ADR-026 — Credential Protection Is Not a Redaction Level

- **状态**：Proposed
- **日期**：2026-12-15
- **关联审计**：MEMASSURE-AUD-002 / AUD-002-F04 / AUD-002-004
- **修订**：ADR-006、ADR-023
- **实现**：`core/src/memassure/core/evidence/redaction.py`

## Context

ADR-006 要求「先有证据，再有结论」，并要求输出经过脱敏。实现把脱敏做成了
**分级**：`strict` / `standard` / `off`。

MEMASSURE-AUD-002 F04 指出这个设计有两个真实缺陷：

1. **连接字符串脱敏受 level 控制。** `OFF` 级别下，PostgreSQL / MySQL / Redis
   DSN 里的用户名和密码会原样输出。
2. **DSN 用正则匹配，遇到密码含 `@` 就匹配错。**
   `postgresql://admin:S3cr3tP@ss@db.internal:5432/hindsight` 被脱敏成
   `postgresql://admin:***@ss@db.internal:5432/hindsight`——密码的尾部 `ss`
   留在明文里。

缺陷 2 是这次实测发现的：用一条真实形状的 DSN 跑一遍旧实现即可复现。

## Decision

### 1. 凭据保护与普通数据清理分离

分成两层，**层只影响第二层**：

* **凭据保护**（`protect_credentials`）—— **无条件生效**，包括 `OFF`。
  移除密码、Token、API Key、DSN 凭据、Bearer/Basic 头、PEM 私钥、JWT。
* **普通数据清理**（`scrub_text` 的 level 相关部分）—— 受 level 控制。
  `strict` 额外清理 home 路径。

`OFF` 的含义因此是「不整理周围的信息」，不是「打印秘密」。

### 2. DSN 用解析器，不用正则

RFC 3986 规定 userinfo 段由 authority 中**最后一个** `@` 分隔——这正是
「密码里可以含 `@`」能成立的原因。实现改为解析：

* 有 `user:password` → `user:***REDACTED***`
* 只有 userinfo 没有冒号（`postgres://onlypassword@host`）→ **整个 userinfo 移除**，
  因为无法可靠解析时保守遮蔽是唯一正确的方向。

### 3. 覆盖形态

| 形态 | 处理 |
|---|---|
| URL / DSN | 解析 userinfo 后遮蔽 |
| 查询串 `?api_key=` | 遮蔽参数值 |
| `key=value` / `key: value` | 键名命中 secret 规则即遮蔽；保留引号，保证 JSON 仍合法 |
| 多词键 `api key =` | 单独规则，先于单词规则执行 |
| 散文 `the password is hunter2` | 单独规则（异常正文的常见形态） |
| Bearer / Basic 头 | 遮蔽 |
| PEM 私钥块 | 整块遮蔽 |
| JWT | 遮蔽 |
| 嵌套 JSON | 递归；**credential 类字段按类别移除，不看值** |

### 4. 唯一脱敏边界

`UseCaseResult.to_dict()` 是所有入口共用的**唯一**序列化点，因此它就是唯一的
脱敏边界：CLI 渲染它、MCP 返回它、SDK 返回它、Plugin 得到它。

CLI 自己的 `render.emit()` 与 MCP 的 `_result_to_payload()` 也各自再过一遍，
属于纵深防御，不是第二套规则。

`EvidenceStore.write()` 在**写盘时**再脱敏一次——`build()` 里的脱敏不够，
因为调用方可以直接构造 `EvidenceRecord` 写盘。

### 5. 探测器与脱敏器必须一致

`contains_secret()` 与脱敏器共用同一套边界规则，因此：
* 脱敏后的文本不会被误报为「仍含秘密」；
* 脱敏器改动过的地方，探测器一定报告。

否则负向测试就在检查错误的东西。

## Negative Acceptance Tests

- **NEG-RED-001**：OFF 模式下 PostgreSQL / MySQL / Redis / MongoDB DSN 密码不可见；
  含 `@` 的密码被**完整**移除；无冒号的 userinfo 整体移除。
- **NEG-RED-002**：嵌套 JSON 的 `database_url` / `token` / `api_key` 不可泄漏；
  脱敏后 JSON 仍合法；普通内容不被破坏。
- **NEG-RED-003**：Provider HTTP 异常正文含凭据时不泄漏（含 bearer / DSN / Basic /
  私钥 / 环境变量形态）。
- **NEG-RED-004**：CLI、SDK、MCP 三个入口的脱敏结果**逐字段相等**；Evidence 文件与
  Report 输出同样不含凭据。

测试位置：`tests/negative/test_redaction.py`（50 个测试）。

**反向验证**：把 `UseCaseResult.to_dict()` 的脱敏整体移除后重跑，
`test_neg_red_004_the_cli_sdk_and_mcp_redact_identically` 失败并显示原始凭据；
恢复后重新通过。该测试确实能检出边界失效。

## Consequences

* `RedactionLevel.OFF` 的语义收窄：它不再能让凭据通过，只能关闭 home 路径清理。
  这是一个**有意的行为收窄**，但 `OFF` 仍可用于本地调试非敏感载荷。
* Provider key 前缀（`sk-`、`ghp_`、`AIza` 等）改为**所有 level 生效**——
  它们本身就标识 API Key，属于凭据而非普通文本。前缀匹配仍然是大小写敏感且
  只在 token 边界生效，`authori**AIza**tion` 不会被破坏。
* `redact_text` 保留为公开 API（provider 包在用），新增
  `protect_credentials` 作为无 level 的凭据层。
* 破坏性变更：`OFF` 不再保留 DSN 密码。依赖旧行为的调用方必须改变。
