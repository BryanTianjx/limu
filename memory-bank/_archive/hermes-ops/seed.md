# Hermes 与基础设施运维（种子模板）

> 脱敏模板：部署拓扑、路径、密钥位置与供应商配额属于私有配置，
> 不应进入产品仓库。

部署仓库：`<deploy-repo>`
- Compose 定义与 project/volume 命名：`<compose-projects>`
- 备份/恢复工具：`<backup-tool>`
- Memory Bank manifest 与种子模板：`<memory-bank-dir>`

运维原则：
- 任何变更前先备份并校验，保留回滚件。
- 部署目录（compose project 名 + volume 名）变更等同于换库：操作前必须确认数据是否已存在。
- health 必须同时断言 Bank 存在性与数据量；只看 /health 会漏掉空库。