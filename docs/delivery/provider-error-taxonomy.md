# Provider 错误分类（GAP-02）

> 文档编号：HD-DELIVERY-002
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/provider_errors.py`

## 1. 问题

健康检查的 Provider 探测原来只说"调用失败"。一个错误的 API Key、一个解析不到的域名、一张过期的证书、一次超时和一次限流，在输出里长得一模一样，但它们需要完全不同的处置：换 Key、修域名、换证书、调超时、等配额窗口。

分类必须给出**可执行**的结论，而不是把原始错误换个格式。

## 2. 分类表

| 类别 | 触发条件 | 可重试 | 处置建议 |
|---|---|---|---|
| `AUTHENTICATION` | HTTP 401 / 403 | 否 | 检查 Provider API Key、Authorization 头与该 Key 的权限范围 |
| `DNS` | `socket.gaierror`，或 URLError 包裹它 | 否 | 检查 Provider Base URL 的主机名与 DNS 解析 |
| `CONNECTION` | `ConnectionRefusedError` / `ConnectionResetError` / 其它 `OSError` | 是 | 检查网络连通性、代理与防火墙；确认 Provider 端点可达 |
| `TLS` | `ssl.SSLError` / `ssl.CertificateError` | 否 | 检查证书链、CA 信任与主机名；**不要**用 `--insecure` 绕过 |
| `TIMEOUT` | `TimeoutError` / `socket.timeout` | 是 | 提高超时时间或降低请求负载；确认 Provider 未变慢 |
| `RATE_LIMIT` | HTTP 429 | 是 | 降低并发与请求频率，等待配额窗口恢复后重试 |
| `MODEL_NOT_FOUND` | HTTP 404 | 否 | 核对模型名与 Provider 账号的模型可用性 |
| `API_INCOMPATIBLE` | HTTP 400 / 405 / 406 / 415 / 422 及其它 4xx | 否 | 确认该端点支持 OpenAI 兼容协议与所用的请求字段 |
| `UPSTREAM_ERROR` | HTTP 5xx | 是 | Provider 侧服务异常，稍后重试并查看 Provider 状态页 |
| `UNKNOWN` | 无法归因 | 否 | 未识别的错误；查看脱敏后的错误摘要与 Provider 日志 |

查询当前表：

```bash
hindsight-deploy provider-taxonomy
```

## 3. 分类规则

分类由**可观察事实**驱动，不是对成因的猜测：

- Provider 返回的 **HTTP 状态码**直接映射；
- **传输层异常**按其自身类型映射；
- 其余一律 `UNKNOWN`。

`UNKNOWN` 是显式结论，不是兜底遗漏。**永远不臆测诊断**：一个无法归因的失败报为 `UNKNOWN`，不报为"认证失败"。

### 3.1 边界（这些是负向测试钉住的）

| 断言 | 含义 |
|---|---|
| 超时**不是**认证失败 | `TIMEOUT` 与 `AUTHENTICATION` 不重叠 |
| 401/403**不是**网络失败，也不是模型不存在 | `AUTHENTICATION` 独立于 `DNS`/`CONNECTION`/`MODEL_NOT_FOUND` |
| 404 / 模型别名错误**不是** DNS 或 TLS | `MODEL_NOT_FOUND` 独立于 `DNS`/`TLS` |
| 429 与通用 5xx**区分开** | `RATE_LIMIT` 独立于 `UPSTREAM_ERROR` |
| 未知异常保持 `UNKNOWN` | 不做猜测 |

### 3.2 顺序

异常判定有固定顺序，因为一个异常往往同时命中多个类型：

1. `HTTPError` → 走状态码映射
2. `socket.gaierror` → DNS（它也是 `OSError`）
3. `ssl.SSLError` / `ssl.CertificateError` → TLS（它也是 `OSError`）
4. `TimeoutError` / `socket.timeout` → TIMEOUT
5. `ConnectionRefusedError` / `ConnectionResetError` → CONNECTION
6. `URLError` → 拆开看 `reason`，只按能明确归因的类型下判断
7. 其它 `OSError` → CONNECTION
8. 其余 → UNKNOWN

## 4. 输出契约

`ProviderDiagnostic` 只携带：类别、安全摘要、可重试标志、处置建议、HTTP 状态码、脱敏后的错误摘录、Provider/模型标识、证据来源。

**不携带**：凭据、请求头、请求体。Provider 错误正文可能回显导致失败的请求，而请求体就是操作员的 prompt 与工具的凭据——所以 `_safe_excerpt()` 只取 Provider 自己的错误消息（JSON 的 `error.message` / `message` 字段，或 HTTP reason phrase），取不到就**丢弃**，而不是截断转发。

## 5. 与健康检查的集成

`HealthMonitor.check_llm_reachable()` 使用该分类器。失败时健康检查的 `Check` 证据里带：

- `category`：类别
- `retryable`：是否可重试
- `remediation`：处置建议
- `provider_diagnostic`：完整诊断对象（已脱敏）

成功时 `category` 为 `PASS`，无 Provider 错误。

## 6. 与报告模型的集成

`ProviderDiagnostic.to_dict()` 的输出**不含 Provider 特有细节**，可以直接进入 GAP-01 的报告模型而不泄漏 Provider 特有的请求结构。

## 7. 负向测试

`tests/test_delivery_safety.py::TestProviderTaxonomy` 覆盖每一类（含歧义与未知错误）、可重试性的保守性、以及凭据/请求体不出现在诊断或日志中。
