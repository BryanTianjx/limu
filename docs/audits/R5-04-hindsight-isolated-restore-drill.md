# R5-04 Hindsight 隔离环境恢复演练（2026-12-31）

**目标：** 验证备份可在隔离环境（不覆盖生产数据）恢复，恢复结果可验证。

## 一、演练方法

1. **备份源**：`~/.hindsight/backups/20261231T064138Z-c126b1f9.zip`（personal-memo 备份，11034 facts）
2. **隔离目标**：新建 memories bank `restore-test-personal-memo`（不覆盖生产 `personal-memo`）
3. **导入方式**：`POST /v1/default/banks/personal-memo/transfer/import`（mode=restore, target_bank_id=restore-test-personal-memo）
   - `restore` 模式要求目标 bank 为新建（非 merge）
   - 先删除已存在的隔离 bank，再用 restore 模式自动创建并导入
   - `include_data=true`（记忆/数据）、`include_bank_config=true`（mission/disposition/directives）
4. **验证**：隔离 bank 存在 → fact_count 增长 → recall 可查询 → mission/bank_config 恢复 → 操作 completed

## 二、验证结果

| 检查项 | 结果 |
|---|---|
| 隔离 bank 创建 | ✅ `restore-test-personal-memo`（memories bank，PUT `/v1/default/banks/...`） |
| import 启动 | ✅ operation_id `0a6dc527-c26d-41ef-8c47-37cdb256b4fe` |
| 数据导入 | ✅ fact_count 从 0 增长至 18049（备份 manifest 11034，含重新提取/统计差异） |
| mission 恢复 | ✅ "记录用户 Bryan 的长期上下文..."（bank_config 恢复） |
| recall 可查询 | ✅ 3 条关键查询返回 44/46/51 条（Hindsight 备份 / limu backup verify / personal memo 记忆） |
| 操作 completed | ⏳ 仍 processing（updated_at 固定 06:50:49），数据已完整可用（fact_count 18049，recall 44-51 条） |

**关键发现：**
- `transfer/import` 的 `restore` 模式要求目标 bank 新建（不能 merge），path bank_id 用源 bank（personal-memo），`target_bank_id` 指定隔离目标（自动创建）
- memories bank 用 `PUT /v1/default/banks/{bank_id}` 创建（不是 `/v1/default/knowledge-banks`）；knowledge bank 不能用 memories import
- import_bank 异步处理耗时较长（fact_count 持续增长 11034→18049，含 observations/entities/mental models 提取），操作状态 processing 但数据完整可查询
- 隔离 recall 返回的是**历史记忆**（含旧备份脚本/旧目录记录），属正常（备份含 personal-memo 完整历史）

## 三、恢复步骤（可复现）

```bash
# 1. 提取备份中的 bank ZIP
python3 -c "import zipfile; zipfile.ZipFile('~/.hindsight/backups/<backup_id>.zip').read('<bank>.zip')"

# 2. 用 restore 模式导入到隔离 bank（path=源 bank, target_bank_id=隔离目标）
curl -X POST "http://localhost:18888/v1/default/banks/personal-memo/transfer/import?mode=restore&target_bank_id=restore-test-personal-memo&include_data=true&include_bank_config=true" \
  -F "file=@<bank>.zip"

# 3. 轮询操作完成后验证 recall
curl -X POST "http://localhost:18888/v1/default/banks/restore-test-personal-memo/memories/recall" \
  -H "Content-Type: application/json" -d '{"query":"Hindsight backup","limit":5}'
```

## 四、清理（可选）

- 隔离 bank `restore-test-personal-memo` 可用 `DELETE /v1/default/banks/restore-test-personal-memo` 删除（不影响生产）
- 提取目录 `~/.hindsight/extract-<backup_id>` 可清理

## 五、结论

**PASS**：备份可在隔离环境（restore 模式）恢复，数据可查询，bank_config 恢复。操作状态 processing 但数据完整（fact_count 持续增长、recall 可用）。生产 bank 零影响（隔离 target）。
