# 客户验收报告与残余风险交付（GAP-08）

> 文档编号：HD-DELIVERY-008
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/acceptance.py`

## 1. 与诊断报告的区别

| | 诊断报告（GAP-01） | 验收报告（GAP-08） |
|---|---|---|
| 回答的问题 | "检查结果是什么？" | "实际交付了什么、没交付什么、客户要承担什么？" |
| 面向 | 操作员 / 排障 | 客户 / 签收 |
| 重点 | 每个检查的状态 | 证据等级、排除项、残余风险、客户动作、签收 |

**容器健康不等于可交付。** 只有容器健康意味着这次交付被*观察*到了，而不是被*验收*了。验收报告把这个区别显式化。

## 2. 证据等级

每一条结论都带一个**证据等级**——这正是报告诚实的地方：操作员*相信*的事，和被*验证*过的事，不是同一件事。

| 等级 | 含义 |
|---|---|
| `VERIFIED` | 检查跑过，结果有记录 |
| `OBSERVED` | 操作员看到的，但没有测试记录 |
| `CUSTOMER_STATED` | 客户提供，本次未核验 |
| `ASSUMED` | 未验证的假设，可能不成立 |

从诊断报告映射过来时：

| 检查状态 | 证据等级 | 说明 |
|---|---|---|
| `PASS` | `VERIFIED` | 检查跑过且成立 |
| `WARN` | `VERIFIED` | 检查跑过但有偏差——**不算通过** |
| `FAIL` | `VERIFIED` | 检查跑过且不成立 |
| `NOT CHECKED` | `ASSUMED` | 从未验证过 |

## 3. 验收结论

`is_acceptable()` 只在**所有结论都是 PASS** 时为真。

- 有 `WARN` → 不可验收
- 有 `FAIL` → 不可验收
- 有 `NOT CHECKED` → **不可验收**：没检查过的项不能签收

这是刻意的保守取向。一个「基本没问题」的交付不值得签收——签收意味着客户知道自己承担什么。

## 4. 恢复声明的门禁

**没有恢复执行记录，就不能声称可恢复。**

- 提供了 `restore_record` 且 `executed=True` → `VERIFIED` / `PASS`
- 提供了 `restore_record` 但 `executed=False` → `ASSUMED` / `NOT CHECKED`
- 完全没提供：
  - `reliability` 档案 → 记为 `ASSUMED` / `NOT CHECKED`（这个档案的主题就是恢复就绪度，缺它就是缺口）
  - 其它档案 → 记为**排除项**（审计档案本来就不承诺恢复，缺它不是缺口）

> 最后这一条是设计上的一个修正：早期实现无条件添加一条"未执行恢复"的
> `NOT CHECKED` 结论，结果**每一份审计报告都永久不可验收**——为一件没人
> 承诺测过的事扣着不放。

## 5. 三个档案

对应三条交付工作流：

| 档案 | 面向 |
|---|---|
| `audit` | 部署审计：只读评估一个环境 |
| `launch` | Agent 记忆上线：客户端记忆闭环已验证 |
| `reliability` | 生产可靠性：备份与恢复就绪度 |

模板结构相同（结论、环境、结论清单、证据等级说明、排除项、残余风险、客户动作、未验证项、签收），读者学一次就能读全部。

## 6. 报告结构

```
# Acceptance report — audit

**Verdict: WARN** (NOT accepted)

**Scope:** ...

- Generated at: ...
- Findings: 5 (2 PASS, 1 WARN, 0 FAIL, 2 NOT CHECKED)

## Environment
## Findings            ← 状态 / 证据等级 / 结论 / 证据引用
## Provenance legend   ← 四种证据等级的含义
## Exclusions          ← 本次**未**覆盖的
## Residual risks      ← 严重度 / 风险 / 缓解 / 责任方
## Customer actions    ← 客户要做的事
## Not verified        ← 未通过的项，明确不是绿色结论
## Sign-off
```

## 7. 用法

```bash
# 合成样例（不跑任何检查）
hindsight-deploy acceptance --sample --profile audit --markdown

# 基于一次工作流运行生成验收档案
hindsight-deploy acceptance --profile launch --workflow launch \
    --env-file /path/to/.env \
    --compose-file /path/to/hindsight.yaml \
    --project my-deployment \
    --api-url http://127.0.0.1:8888 \
    --markdown --output acceptance.md
```

## 8. 样例

`docs/samples/sample-acceptance-{audit,launch,reliability}.{json,md}` 是**纯合成
数据**的样例，不含真实主机名、凭据或记忆正文。

样例**刻意不是可验收的**：它含 `NOT CHECKED` 与 `CUSTOMER_STATED` 条目，
展示一份诚实的报告长什么样。

## 9. 负向测试

`tests/test_acceptance.py` 覆盖：

- 缺失测试证据渲染 `NOT CHECKED` 而非 `PASS`；
- `WARN` / `FAIL` / `NOT CHECKED` 不能变成绿色结论；
- 没有执行记录不得声称恢复；
- 范围不匹配（未验证的 Provider/client 组合）被显式披露；
- 所有输出面（JSON 与 Markdown）的脱敏；
- 三个档案都有模板。
