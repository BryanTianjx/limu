# 外部 PostgreSQL 接入边界（GAP-05）

> 文档编号：HD-DELIVERY-005
> 状态：Implemented（结论：外部路径**未验证**）
> 实现位置：`toolkit/src/hindsight_deploy/hindsight_deploy/ops/database.py`

## 1. 结论

**当前部署路径不支持把 HindsightDeploy 指向客户已有的外部 PostgreSQL。** 至少没有集成测试证据支持这一承诺，因此本仓库不把它作为已支持能力对外表述。

| 部署模式 | 内置数据库 | 连接 URL 可覆盖 | 外部路径验证状态 |
|---|---|---|---|
| `basic` | 否（容器内嵌 pg0） | 否 | `NOT CHECKED` |
| `production` | 是（`db` 服务，`pgvector/pgvector`） | 是（环境变量插值） | `NOT CHECKED` |

## 2. 代码路径分析

### 2.1 Production 的内置数据库

`deploy/compose/production/hindsight.yaml`：

```yaml
services:
  db:
    image: pgvector/pgvector:${POSTGRES_IMAGE_TAG:-pg18}
    environment:
      POSTGRES_USER: hindsight
      POSTGRES_PASSWORD: ${HINDSIGHT_DB_PASSWORD:?Set HINDSIGHT_DB_PASSWORD in .env}
      POSTGRES_DB: hindsight
    volumes:
      - ./init/001-enable-vector.sql:/docker-entrypoint-initdb.d/001-enable-vector.sql:ro
```

`deploy/compose/production/init/001-enable-vector.sql` 在容器首次初始化时启用 `vector` 扩展。

API 服务的连接串：

```yaml
HINDSIGHT_API_DATABASE_URL: postgresql://hindsight:${HINDSIGHT_DB_PASSWORD:?...}@db:5432/hindsight
```

### 2.2 配置键

| 键 | 位置 | 作用 |
|---|---|---|
| `HINDSIGHT_DB_PASSWORD` | `deploy/compose/production/.env` | 内置 db 的密码，同时进入连接串 |
| `POSTGRES_IMAGE_TAG` | 同上 | 内置 db 的镜像 tag（默认 `pg18`） |
| `HINDSIGHT_API_DATABASE_URL` | compose 环境变量 | API 使用的连接串（当前由上面两项插值得到） |

### 2.3 可覆盖性

`HINDSIGHT_API_DATABASE_URL` 由环境变量插值，因此**原则上**可以指向外部服务器。但：

1. `db` 服务仍然会被 compose 拉起（除非被显式排除），一个未被使用的数据库容器仍在运行；
2. 外部服务器必须**自行**提供 `vector` 扩展——`init/001-enable-vector.sql` 只作用于内置容器；
3. 没有集成测试覆盖这条路径。

因此：机制上可覆盖，**产品上未承诺**。

## 3. 必需条件（外部数据库）

若客户要求使用外部 PostgreSQL，以下条件必须全部满足：

| 条件 | 说明 |
|---|---|
| `vector` 扩展 | 由 `pgvector` 提供；缺失会导致建表失败 |
| 凭据 | 独立的账号与密码，不复用内置 db 的 |
| TLS | 上游支持 `sslmode` 等参数；本仓库**未**验证 |
| 初始化 | 扩展需在连接**之前**就位 |
| 健康检查 | 需要确认 `db` 服务能被正确探测 |

## 4. 本工具的边界

`hindsight-deploy database-boundary` **只读**地报告上述事实：

```bash
hindsight-deploy database-boundary --mode production
```

它读取 Compose 声明与配置解析结果，**不连接任何数据库、不创建数据库、不迁移数据、不改变默认拓扑**。

报告中的连接 URL 只以**配置键名**的形式出现（`HINDSIGHT_API_DATABASE_URL`），**不包含**密码、主机或完整连接串。

## 5. 后续工作（若要支持外部数据库）

按"最小安全后续"排序：

1. 为外部 PostgreSQL 写一套隔离集成测试（一次性容器，不碰开发者或客户的库）；
2. 覆盖负向用例：连接失败、认证失败、缺 `vector` 扩展、缺失/非法 URL；
3. 让 `db` 服务在配置了外部 URL 时**不**被拉起；
4. 补充 TLS 与连接串模板化（凭据不落盘到 compose 文件）；
5. 测试通过后再更新本文件与 README，把结论从 `NOT CHECKED` 改成已验证。

## 6. 负向测试

`tests/test_delivery_safety.py::TestDatabaseBoundary` 覆盖：basic 无内置 db、production 有内置 db、两个模式的外部路径验证状态都是 `NOT CHECKED`、工具不自动建库也不迁移数据、连接串可追溯到配置键、报告里不出现密码。
