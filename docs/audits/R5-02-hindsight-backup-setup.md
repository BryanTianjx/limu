# R5-02 Hindsight 备份计划、授权和执行流程（2026-12-31）

**目标：** 备份计划、授权和执行流程分离，副作用需明确授权。

## 一、备份方案

- **备份对象**：Hindsight External（`http://localhost:18888`，Windows Docker Desktop 部署）
- **备份方式**：通过 HTTP API 的 `POST /v1/default/banks/{bank_id}/transfer/export` 异步导出，轮询 `/v1/default/banks/{bank_id}/operations/{operation_id}` 到 `completed`，下载 `result_metadata.download_url` 的 ZIP
- **备份内容**：4 个 Bank（personal-memo / verifier / engineer / architect）各导出一个 ZIP，打包为 `<backup_id>.zip`
- **备份目录**：`~/.hindsight/backups`（注意：`hindsight` 不是 `hintsight`）
- **脚本**：`/home/administrator/.hermes/scripts/hindsight_backup.py`
- **备份 ID 格式**：`YYYYMMDDTHHMMSSZ-xxxxxxxx`（UTC 时间 + 8 位 hex）

## 二、备份文件结构

每个备份包含：
- `<backup_id>.zip` — 4 个 Bank 导出 ZIP 打包（约 13 MB）
- `<backup_id>.zip.sha256` — SHA-256 校验和（含文件名，兼容 `sha256sum -c`）
- `<backup_id>-manifest.json` — 元数据（backup_id、created_at、mode、api_url、sha256、bank 列表、文件大小、格式、版本）
- `<backup_id>/` — 临时工作目录（4 个 Bank 导出 ZIP，备份完成后保留）

## 三、自动 cron

```
# Hindsight External: daily backup (API export + SHA-256 + manifest)
17 4 * * * /home/administrator/.hermes/scripts/hindsight_backup.py --mode basic >> /home/administrator/.hermes/state/hindsight_backup.log 2>&1

# Hindsight catch-up: run once if 26h no fresh backup (boot-power-off recovery)
10 5 * * * /home/administrator/.hermes/scripts/hindsight_backup.py --catch-up --mode basic >> /home/administrator/.hermes/state/hindsight_backup.log 2>&1
```

## 四、systemd catch-up

`hindsight-backup-catchup.service`（用户单元）开机时运行：
```
ExecStart=/home/administrator/.hermes/scripts/hindsight_backup.py --catch-up --mode basic
```
catch-up 逻辑：若 26h 内已有新鲜备份则跳过，避免重复全量导出。WSL 夜间断电后自动补备份。

## 五、保留策略

- 自动备份目录（`YYYYMMDDTHHMMSSZ-...` 格式）：保留 30 天，超出自动清理
- 手工快照（`m3-rehearsal-*`、`bank-reclass-*`、`npse-*` 等含字母的名字）：**永不自动清理**
- 清理范围：备份目录 + 相关 sidecar（`.sha256`、`-manifest.json`、`.zip`）

## 六、退出码

| 码 | 含义 |
|---|---|
| 0 | 备份 + 健康检查均成功 |
| 1 | 备份失败（无任何 Bank 导出成功 / API 错误） |
| 2 | 健康检查失败（备份已落盘） |
| 3 | 锁被占用（并发保护） |
| 4 | Python 缺失 / 参数错误 |

## 七、验证结果（2026-12-31）

- `hindsight_backup.py --mode basic`：4/4 banks 导出成功，ZIP 13,094,821 bytes，SHA-256 生成，`sha256sum -c` OK，`zipfile.testzip()` PASS
- `hindsight_backup.py --catch-up --mode basic`：检测到新鲜备份（`20261231T064138Z-c126b1f9`）后跳过，Exit 0
- `find_recent_backup` 修复：识别新脚本 `YYYYMMDDTHHMMSSZ-xxxxxxxx` 和历史 `YYYYMMDDTHHMMSSZ-uuid...` 两种格式，手工快照不参与 catch-up

## 八、注意事项

1. **路径**：`~/.hindsight`（不是 `~/.hintsight`）；历史误创建的 `~/.hintsight` 已清理
2. **API 端点**：Hindsight 运行在 Windows Docker Desktop（localhost:18888），不是 WSL Docker；Hindsight 无直接数据库工具（psql/pg_dump），必须通过 API 导出
3. **Zip 打包**：改用 Python `zipfile`（系统无 `zip` 命令）
4. **catch-up 窗口**：26 小时；WSL 夜间断电后 5:10 catch-up 或 systemd boot catch-up 补备份
5. **恢复**：将 `<backup_id>.zip` 解压，各 Bank ZIP 通过 `POST /v1/default/banks/{bank_id}/transfer/import` 导入（Hindsight API 支持）
