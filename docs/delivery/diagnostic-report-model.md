# 诊断报告模型（GAP-01）

> 文档编号：HD-DELIVERY-001
> 状态：Implemented
> 适用仓库：`BryanTianjx/HindsightDeploy`
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/report.py`、`ops/redaction.py`

本文档定义客户可读的**脱敏诊断报告**的数据模型、状态语义、脱敏规则与确定性保证。

## 1. 设计前提

报告**不是第二套健康检查系统**。它消费既有的检查结果：

- `hindsight-deploy health` → `ops/health.py` 的 `HealthReport`
- `hindsight-deploy validate` → `clients/validation.py` 的 `ClientValidation`
- `hindsight-deploy backup-list` / `backup-verify` → `ops/backup.py` 的结果
- `hindsight-deploy workflow <name>` → `ops/workflows.py` 的 `WorkflowResult`

`ops/report.py` 只做三件事：定义 schema、做脱敏、渲染 JSON 与 Markdown。

## 2. 状态语义

报告只允许四种状态，含义固定：

| 状态 | 含义 | 何时出现 |
|---|---|---|
| `PASS` | 检查执行了，且全部断言成立 | 检查跑完且通过 |
| `WARN` | 检查执行了，存在不影响结论可用性的偏差 | 例如 Provider 备用链认证失败但主链可用 |
| `FAIL` | 检查执行了，且断言不成立 | 服务不健康、Provider 认证失败、召回未命中标记 |
| `NOT CHECKED` | 检查**没有执行**，或执行了但没有产出可用结果 | dry-run 跳过的变更阶段、只读模式下的写入探针、依赖阶段失败导致的下游阶段 |

**`NOT CHECKED` 绝不能被当作 `PASS`。** 这是本模型的核心约束：

- 一个跳过的检查在报告里显示为 `NOT CHECKED`，并在 Markdown 报告的 "Not checked" 段落单独列出；
- 工作流中某个阶段失败时，依赖它的下游阶段被标记为 `NOT CHECKED`（而不是继续跑出一个假的绿灯）；
- 只读模式下的写入探针阶段是 `NOT CHECKED`，因为写入路径**没有**被验证过。

## 3. Schema

```jsonc
{
  "report_version": "1.0",        // schema 版本，消费方据此识别旧格式
  "report_id": "sample-0001",      // 可空
  "generated_at": "2026-01-01T00:00:00Z",
  "profile": "audit",              // audit / launch / reliability
  "scope": "...",                  // 本次报告覆盖的范围
  "environment": { ... },          // 环境与版本事实
  "summary": {
    "verdict": "PASS",             // 所有检查中最严重的状态
    "checks": 4, "pass": 2, "warn": 1, "fail": 0, "not_checked": 1
  },
  "checks": [
    {
      "check_id": "audit:health",
      "status": "PASS",
      "summary": "13 passed, 0 failed of 13 check(s)",
      "evidence": {                 // 溯源信息，不含证据本体
        "check_id": "audit:health",
        "command": "hindsight-deploy health",
        "observed_at": "2026-01-01T00:00:00Z",
        "source": "workflow:audit"
      },
      "remediation": "检查失败的服务项",
      "detail": { ... }             // 结构化细节，同样脱敏
    }
  ]
}
```

### 3.1 校验

`validate_report(data)` 对任何违反 schema 的输入抛 `ReportError`：

- 未知的 status 值（`MAYBE` 之类）；
- 缺失 `summary` 的检查项；
- 缺失 `check_id` 的检查项；
- `report_version` 不被当前版本支持；
- `checks` 不是列表。

## 4. 脱敏规则

`ops/redaction.py` 按**字符串**脱敏，而不是按字段白名单。理由：秘密最常见的泄漏路径不是字段本身，而是**错误信息**——Provider 回显了 `Authorization` 头、Compose 插值错误打印了数据库 URL、shell 命令的参数里带着密码。

覆盖的类别：

| 类别 | 例子 | 处理 |
|---|---|---|
| 连接串 | `postgresql://user:pw@host:5432/db` | 整串替换（主机名与库名也是客户内部标识） |
| Authorization 头 | `Authorization: Bearer xxx` | 整值替换 |
| 键值型凭据 | `api_key=…`、`"API KEY": "…"`、`export SECRET=…` | 值替换 |
| 已知 Provider key 形状 | `sk-…`、`ghp_…`、`AIza…`、JWT、`xoxb-…` | 整值替换 |
| shell 凭据导出 | `PGPASSWORD=…` | 值替换 |
| 私有路径 | `/home/<user>/…`、`/Users/<user>/…` | 用户名替换为 `~` |
| 记忆正文 | — | **不收集**：报告只接受摘要与证据引用，从不收集记忆正文 |

### 4.1 失败方向

脱敏**向失败一侧偏**：宁可多脱一点。一个被过度脱敏的报告仍然有用；泄漏出去的密钥无法回收。

### 4.2 幂等性

`redact_text` 是幂等的：已经脱敏过的文本再脱敏一次结果不变。实现上通过 `(?!\[REDACTED\])` 前瞻完成，因此 `contains_secret()` 对已脱敏文本返回 `False`，不会误报。

## 5. 确定性

相同的规范化输入必须产生**逐字节相同**的输出，只有两个字段例外（`VOLATILE_FIELDS`）：

- `generated_at`
- `report_id`

实现方式：

- 检查项按 `check_id` 排序后渲染；
- JSON 用 `sort_keys=True` 渲染；
- 时间戳由调用方显式传入，渲染器不读时钟。

## 6. 用法

```bash
# JSON 报告
hindsight-deploy report --workflow audit --output report.json

# Markdown 报告
hindsight-deploy report --workflow audit --markdown --output report.md

# 指向某个具体部署的 .env（Provider 探测读它）
hindsight-deploy report --workflow audit \
    --env-file /path/to/deploy/compose/basic/.env
```

### 6.1 合成样例

`docs/samples/sample-diagnostic-report.{json,md}` 是**纯合成数据**的样例，由
`toolkit/scripts/generate_sample_report.py` 生成，不来自任何真实部署。

重新生成：

```bash
python toolkit/scripts/generate_sample_report.py
```

## 7. 负向测试

`tests/test_delivery_safety.py` 覆盖：

- 把所有已知 secret 形状注入 Provider 错误、环境值与命令输出，断言 JSON / Markdown / 日志 / 异常文本中都不出现；
- 缺失的证据产生 `NOT CHECKED`，绝不产生 `PASS`；
- 未知 status 与畸形 evidence 使 schema 校验失败；
- 相同规范化输入重复生成结果一致。
