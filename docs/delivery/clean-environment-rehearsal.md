# 干净环境端到端演练（GAP-06）

> 文档编号：HD-DELIVERY-007
> 状态：Implemented
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/rehearsal.py`

## 1. 目的

回答一个问题：**一个干净环境能否走到可交付状态，另一个操作员能否重复做到？**

只跑通 happy path 的演练证明力很弱，所以演练同时做**故障注入**：每个关键门禁都被故意触发一次，断言它按预期失败。门禁被移除时，演练必须**失败**，而不是给出一个绿色结论。

## 2. "干净"的定义

干净环境**不是**维护者的长期开发实例。它是一次性栈，与开发实例不共享任何东西：

| 维度 | 隔离方式 |
|---|---|
| Compose project 名 | 独立（如 `hindsight-rehearsal`）——卷名与容器名都因此不同 |
| 数据卷 | 独立：`<project>_pg_data`、`<project>_hf_cache`、`<project>_llama_models` |
| 端口 | 独立（如 18888 / 19999 / 18080） |
| Bank 集合 | 从 manifest 重新 provision，不是复制 |
| 状态文件 | 独立（`provisioning-state.json` 不复用） |
| 凭据挂载 | 不挂载操作员的 Hermes 凭据 |

隔离本身是演练的一个**用例**：如果演练栈没有自己的卷，用例失败，演练报"不是干净环境"。

> 注意：Compose 用 project 名前缀卷名。project `hindsight-rehearsal` 的卷是
> `hindsight-rehearsal_pg_data`，而 live 栈的是 `hindsight_pg_data`——两者
> 不共享。这也是 2026-11-03 换 compose project 导致 1438 条记忆消失的机制：
> 换 project 名等同于换库。

## 3. 五个用例

| 用例 | 断言 |
|---|---|
| `isolation` | 演练栈有自己的卷，不共享 live 栈的数据库 |
| `provider-failure-classified` | 不可达的 Provider 被**分类**（不是被吞掉），分类落在已知类别里 |
| `invalid-config-not-healthy` | 无效配置**不产生**假健康 |
| `denied-approval-changes-nothing` | 被拒绝的授权导致**零变更**（Bank 记忆数不变） |
| `corrupt-backup-fails-closed` | 校验和与工件不一致的备份被恢复门禁**拒绝** |

每个用例都带 `expected`（期望）与 `actual`（实际），失败时能直接看出差在哪。

## 4. 跑一次演练

### 4.1 准备干净环境

```bash
CLEAN=/tmp/hindsight-rehearsal
rm -rf "$CLEAN" && mkdir -p "$CLEAN"
cp -r deploy/compose/basic/. "$CLEAN"/
cp /path/to/live/.env "$CLEAN"/.env

# 改 project 名、容器名与端口。操作员凭据挂载是可选本地偏离，只在
# hindsight.auth-mount.yaml 里，基础文件不含；干净演练不应带操作员凭据，
# 所以不复制也不使用覆盖文件。
python3 - "$CLEAN/hindsight.yaml" <<'PYEOF'
import sys
from pathlib import Path
p = Path(sys.argv[1]); t = p.read_text(encoding="utf-8")
t = t.replace("name: hindsight\n", "name: hindsight-rehearsal\n", 1)
t = t.replace("container_name: hindsight-llama", "container_name: hindsight-rehearsal-llama")
t = t.replace("container_name: hindsight-app",  "container_name: hindsight-rehearsal-app")
t = t.replace('"8080:8080"',  '"18080:8080"')
t = t.replace('"8888:8888"',  '"18888:8888"')
t = t.replace('"9999:9999"',  '"19999:9999"')
p.write_text(t, encoding="utf-8")
PYEOF
rm -f "$CLEAN/hindsight.auth-mount.yaml"

cd "$CLEAN" && docker compose --env-file .env -f hindsight.yaml -p hindsight-rehearsal up -d
```

首次启动会下载 embedding 与 reranker 模型（数分钟），这是干净环境的正常代价，
不是故障。

### 4.2 初始化 Bank

```bash
HINDSIGHT_API_URL=http://127.0.0.1:18888 \
  hindsight-memory provision \
    --manifest-dir /path/to/repo/memory-bank \
    --state-file "$CLEAN/provisioning-state.json"
```

### 4.3 跑工作流

```bash
hindsight-deploy workflow audit \
  --env-file "$CLEAN/.env" \
  --compose-file "$CLEAN/hindsight.yaml" \
  --project hindsight-rehearsal \
  --api-url http://127.0.0.1:18888
```

> **必须显式指定目标**。不指定时 health 阶段会解析仓库自带的 compose 文件，
> 于是**检查的是另一套栈**——演练就白做了。这个缺陷是在本次演练中实测发现的，
> 已修复：工作流现在接受 `--compose-file` / `--project` / `--api-url`。

### 4.4 跑演练

```bash
hindsight-deploy rehearse \
  --project hindsight-rehearsal \
  --env-file "$CLEAN/.env" \
  --compose-file "$CLEAN/hindsight.yaml" \
  --markdown --output "$CLEAN/rehearsal.md"
```

### 4.5 清理

```bash
cd "$CLEAN" && docker compose --env-file .env -f hindsight.yaml -p hindsight-rehearsal down -v
```

`-v` 删掉卷，否则干净环境会一直占着磁盘。

## 5. 演练产物

### 5.1 环境清单

演练结果带一份 manifest，让几个月后的"通过"仍然可解释：

| 字段 | 含义 |
|---|---|
| `os` | 操作系统与内核 |
| `docker_version` / `compose_version` | Docker 与 Compose 版本 |
| `image` / `image_digest` | 镜像与**不可变 digest**（tag 会漂移，digest 不会） |
| `provider` / `model` | Provider 与模型 |
| `client` | 客户端 |
| `toolkit_version` / `commit` | 工具版本与 commit |
| `deployment_mode` / `project_name` | 部署模式与 project 名 |

### 5.2 脱敏

演练产物只含环境清单与每个用例的期望/实际，不含凭据与记忆正文。`actual`
字段在渲染前经 `redact_text()` 处理——错误信息是秘密最常见的泄漏路径。

## 6. 实测结果

2026-12-14，本机 WSL2 / Docker 29.1.3 / Compose 5.7.0 / Hindsight 1.3.0：

```
Result: PASS (5/5 cases)
Clean environment: yes

| Result | Case                                          | Actual                     |
| PASS   | isolation                                    | isolated                   |
| PASS   | provider-failure-classified                 | CLASSIFIED: CONNECTION     |
| PASS   | invalid-config-not-healthy                  | failed as expected         |
| PASS   | denied-approval-changes-nothing             | refused, memory count unchanged |
| PASS   | corrupt-backup-fails-closed                 | refused as expected        |
```

干净环境中的完整交付链路也验证通过：

- health 13/13 通过（针对干净栈，不是 live 栈）；
- Provider 真实推理通过；
- 5 个 Bank 从 manifest provision 并 seed 完成；
- Agent 记忆闭环（写 → 召回 → 回收）通过；
- 回收后 5 个 Bank 的探针标签计数全为 0。

## 7. 演练中发现的两个真实缺陷

演练的价值在这两处：

### 7.1 工作流会检查错误的栈

`workflow` 的 health 阶段原本硬编码用仓库自带的 compose 文件，于是"针对干净
环境运行工作流"实际上检查的是 live 栈——**演练会给出误导性的绿灯**。

修复：工作流接受 `--compose-file` / `--project` / `--api-url`，health 阶段
用它们定位目标部署。

### 7.2 隔离用例的卷判定写反了

判定条件把 live 栈的 `hindsight_pg_data` 误判为"演练栈也在用"，于是隔离用例
永远失败。修复后按 `project_name + "_"` 前缀精确匹配，并且**演练栈没有自己的
卷时判为不隔离**。

## 8. 负向测试

`tests/test_rehearsal.py` 覆盖：manifest 不含秘密、不可达 Provider 被分类、
无效配置不产生假健康、缺失配置是 skipped 而不是伪造、被拒授权零变更、
损坏备份 fail-closed、报告只用四种状态、Markdown 不泄密、不存在的栈不算隔离。
