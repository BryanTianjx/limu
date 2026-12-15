# 交付工作流编排（GAP-03）

> 文档编号：HD-DELIVERY-004
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/workflows.py`

## 1. 原则

三条交付工作流，**编排**既有命令，不**重写**它们。

health、backup、restore、audit、client validation 全部保留原实现。工作流只做三件事：按正确顺序调用它们、记录每一步观察到的、在失败时停止。

## 2. 三条工作流

```bash
hindsight-deploy workflows            # 列出工作流与阶段
hindsight-deploy workflow audit       # 只读部署审计
hindsight-deploy workflow launch      # Agent 记忆上线
hindsight-deploy workflow reliability # 生产可靠性
```

### 2.1 Deployment Audit（只读）

| 阶段 | 命令 | 依赖 | 变更 |
|---|---|---|---|
| `health` | `hindsight-deploy health` | — | 否 |
| `provider` | `hindsight-deploy health --check-llm` | `health` | 否 |

Audit **不调用任何变更命令**。测试用"记录被调用的 action"的方式钉住这一点。

### 2.2 Agent Memory Launch

| 阶段 | 命令 | 依赖 | 变更 |
|---|---|---|---|
| `health` | `hindsight-deploy health` | — | 否 |
| `provider` | `hindsight-deploy health --check-llm` | `health` | 否 |
| `client-validation` | `hindsight-deploy validate` | `provider` | 否 |
| `memory-loop` | `hindsight-deploy memory-loop --write-probe` | `client-validation` | **是**（`probe-write`） |

### 2.3 Production Reliability

| 阶段 | 命令 | 依赖 | 变更 |
|---|---|---|---|
| `health` | `hindsight-deploy health` | — | 否 |
| `backup-readiness` | `hindsight-deploy backup-list` | `health` | 否 |

## 3. 阶段契约

每个阶段都暴露同样的六件事：

| 字段 | 含义 |
|---|---|
| `inputs` | 该阶段接收的输入 |
| `preconditions` | 执行前提 |
| `command` | 对应的命令 |
| `detail` | 结果 |
| `evidence` | 证据（结构化） |
| `recovery` | 失败时的恢复建议 |
| `target` / `operation` | 变更阶段的作用对象与操作种类（授权用） |

## 4. 失败即停

任一阶段失败会**停止依赖它的阶段**，并报告失败的是哪一步：

```
── 工作流 audit (执行) ──
  ✓ health: 13 passed, 0 failed of 13 check(s)
  ✗ provider: AUTHENTICATION (groq): provider returned HTTP 401
      恢复建议: 按诊断类别处理：认证/DNS/TLS/限流/模型名分别对应不同修复动作

结论: 未通过（失败阶段: provider）
```

继续跑下去会在坏掉的前提上产生一个**误导性的绿灯**，所以下游阶段被标记为 `NOT CHECKED` 而不是 PASS。

## 5. Dry-run

`--dry-run` 只执行只读阶段，变更阶段被跳过并显示将要做什么：

```
  · memory-loop: not executed: dry run — 将要执行变更
    操作: probe-write — 向 Memory Bank 写入探针记忆
    目标: probe-memory
    授权人: operator
```

## 6. 授权

变更阶段走 GAP-07 的门禁。缺少或被拒绝的授权会阻止该阶段**以及**它的所有下游阶段。

```bash
hindsight-deploy workflow launch --approve probe-write:nas-protocol-stack-engineering
```

## 7. 与报告模型的接口

`WorkflowResult.to_report()` 把一次运行转换成 GAP-01 的诊断报告：

- 正常完成的阶段 → `PASS`
- 失败的阶段 → `FAIL`
- 被跳过的阶段（dry-run、依赖失败）→ `NOT CHECKED`

因此一次工作流运行直接产出可被报告消费的证据，**不需要人工编造状态**。

## 8. 负向测试

`tests/test_delivery_safety.py::TestWorkflows` 覆盖：阶段失败停止下游、只读 Audit 不调用变更 action、被拒绝的授权导致零变更、dry-run 不执行变更 action、被跳过的阶段在报告里是 `NOT CHECKED`、阶段异常被报告而非吞掉。
