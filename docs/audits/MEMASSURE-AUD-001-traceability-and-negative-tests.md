# MEMASSURE-AUD-001 — 追踪矩阵与负向验收测试

| Finding | Task | PRD | SAD | ADR | Negative test IDs |
|---|---|---|---|---|---|
| MA-001 | R11-T01 | §C | §A-§C | ADR-004/005/016 | NEG-001..004 |
| MA-002 | R11-T02 | §D | §C | ADR-005/019 | NEG-005..009 |
| MA-003 | R11-T03 | §F | §B | ADR-004/006/018 | NEG-010..013 |
| MA-004 | R11-T04 | §E | §D | ADR-016/020 | NEG-014..017 |
| MA-005 | R11-T05 | §B | §A | ADR-011/013/014/015 | NEG-018..021 |
| MA-006 | R11-T06 | §C | §A | ADR-008/015 | NEG-022..024 |
| MA-007 | R11-T07 | §B | §A | ADR-012/014/021 | NEG-025..027 |
| MA-008 | R11-T08 | §G | §F | ADR-017/022 | NEG-028..030 |
| MA-009 | R11-T09 | §G | §G | ADR-006/017/022 | NEG-031..033 |
| MA-010 | R11-T10 | §I | §H | ADR-010 | NEG-034..037 |
| MA-011 | R11-T11 | §A | Context | ADR-001 | NEG-038..039 |
| MA-012 | R11-T12 | §B | §A | ADR-021 | NEG-040..041 |
| MA-013 | R11-T13 | §H | N/A | N/A | NEG-042..043 |
| MA-014 | R11-T14 | §C | §E | ADR-018 | NEG-044..047 |

## 负向测试目录

以下测试为验收要求，不代表已有测试代码或已通过测试。

| Test ID | 场景 | 预期结果 |
|---|---|---|
| NEG-001 | 同时传入 `--plan --apply` | 参数拒绝，无副作用 |
| NEG-002 | 未授权 Apply | 拒绝，写入拒绝证据 |
| NEG-003 | MCP/SDK 绕过 CLI 直接 Apply | 仍由统一策略拒绝 |
| NEG-004 | Read-only 命令未传模式参数 | 正常执行只读路径 |
| NEG-005 | Agent 批准自身授权请求 | 拒绝 |
| NEG-006 | 批准后 Plan Digest 改变 | 拒绝 Apply |
| NEG-007 | Grant Target/Scope 不匹配 | 拒绝 |
| NEG-008 | Grant 过期、撤销或已消费 | 拒绝重放 |
| NEG-009 | 授权拒绝被标记成功 | 契约测试失败 |
| NEG-010 | Operation 成功但 Check=FAIL | Exit Code 不得为 0 |
| NEG-011 | 存在 WARN/NOT_CHECKED 且无 FAIL | Exit Code 不得为 0 |
| NEG-012 | FAIL 与授权拒绝并存 | 两类证据均保留 |
| NEG-013 | 未知 Check Result 枚举 | Schema 校验失败 |
| NEG-014 | 未指定 E2E 隔离目标 | 拒绝写入或只读预检 |
| NEG-015 | E2E 目标等于生产 Bank 且无专项授权 | 拒绝 |
| NEG-016 | E2E 清理失败 | 不得报告完整 PASS |
| NEG-017 | Provider 不支持隔离却声称 Sandbox | 验收失败 |
| NEG-018 | 任一入口绕过授权 | 拒绝 |
| NEG-019 | Plugin 直接操作 Provider | 架构测试失败 |
| NEG-020 | MCP 直接调用容器命令绕过策略 | 架构测试失败 |
| NEG-021 | 不同入口输出不同核心契约 | 契约一致性测试失败 |
| NEG-022 | Report Generate 隐式触发诊断 | 测试失败 |
| NEG-023 | Workflow 复制单项业务规则 | 架构边界测试失败 |
| NEG-024 | Workflow 与单项 Use Case 结果语义冲突 | 契约测试失败 |
| NEG-025 | 宿主不支持 metadata.provider | Skill 原生校验仍应通过 |
| NEG-026 | 同一分发物有冲突 canonical package name | 发布检查失败 |
| NEG-027 | 未核验包名被标记可发布 | 发布检查失败 |
| NEG-028 | 未实测组合标记 Tested | 兼容性验收失败 |
| NEG-029 | Contract Major 不兼容 | 拒绝或显式迁移 |
| NEG-030 | 未知 Provider/Host 版本 | NOT_CHECKED，不得 PASS |
| NEG-031 | 缺少必需版本指纹 | 不得标记完整兼容验证 |
| NEG-032 | 无法获取 Digest | NOT_CHECKED，不得伪造 |
| NEG-033 | 报告包含 Token/密码 | 脱敏测试失败 |
| NEG-034 | 未授权用户读取敏感配置 | 文件权限测试失败 |
| NEG-035 | 并发 JSONL 写入导致截断/交错 | 并发完整性测试失败 |
| NEG-036 | 清理临时目录删除正式 Evidence | 生命周期测试失败 |
| NEG-037 | 证据路径不可写却静默继续 | 必须显式失败 |
| NEG-038 | README/PRD 产品类别冲突 | 文档一致性检查失败 |
| NEG-039 | 宣称 Hindsight 官方认证/背书 | 文案合规检查失败 |
| NEG-040 | 未完成命名核验标记品牌 Final | 发布检查失败 |
| NEG-041 | CLI/报告/包元数据品牌冲突 | 发布检查失败 |
| NEG-042 | 未做恢复演练却声称备份已验证可恢复 | 文案/报告检查失败 |
| NEG-043 | 对所有 Provider 承诺恢复成功 | 文案合规检查失败 |
| NEG-044 | JSON stdout 混入进度文本 | CLI 输出测试失败 |
| NEG-045 | strict 模式输出密钥 | 脱敏测试失败 |
| NEG-046 | 未知输出格式静默回退 | Usage Error |
| NEG-047 | 未知 Check Result 被默认映射 PASS | 契约测试失败 |

## 测试执行证据要求

每个负向测试记录：
- Test ID、测试代码位置和测试版本。
- 前置环境和目标资源标识（脱敏）。
- 输入参数及身份/权限上下文。
- 预期结果、实际结果和退出码。
- Operation ID、Evidence ID。
- 测试时间、执行者和结论。

测试未执行时标记 NOT_CHECKED；不得以测试设计文档替代测试通过证据。
