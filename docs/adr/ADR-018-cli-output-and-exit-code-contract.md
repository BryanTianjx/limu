# ADR-018 — CLI Output and Exit Code Contract

- **状态**：Proposed
- **日期**：2026-12-14
- **关联审计**：MEMASSURE-AUD-001 / MA-003 / MA-014
- **关联任务**：R11-T03、R11-T14

## Context

CLI 需要同时服务人工操作和 CI/CD。重复 JSON 参数、stdout 混入进度日志、退出码与检查状态混用，会破坏脚本稳定性和门禁可靠性。

## Decision

1. Canonical 机器输出参数为 `--output json`。
2. JSON 输出携带稳定 Schema Version。
3. stdout 只输出结果；stderr 输出进度、诊断和交互信息。
4. strict redaction 默认开启，密钥类字段不可输出。
5. Operation Status、Check Result 和 Exit Code 分离。
6. Exit Code 初始映射：
   - `0`：所有要求检查 PASS，或执行成功且验证通过。
   - `1`：执行异常或检查 FAIL。
   - `2`：无 FAIL，但存在 WARN 或 NOT_CHECKED。
   - `3`：Preflight 阻断或授权拒绝。
7. Usage Error 独立分类；多错误优先级必须通过测试固定。

## Negative Acceptance Tests

- JSON stdout 混入非 JSON 文本时测试失败。
- WARN/NOT_CHECKED 被映射为 0 时测试失败。
- FAIL 被映射为 0 或 2 时测试失败。
- strict redaction 输出 Token/密码/API Key 时测试失败。
- 未知输出格式静默回退时测试失败。
- 未知 Check Result 枚举被接受时测试失败。

## Consequences

CLI 与 SDK 的错误模型需要稳定映射；变更退出码或 Schema 需要兼容性评审。
