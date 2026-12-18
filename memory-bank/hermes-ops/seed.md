# Hermes 与基础设施运维（种子模板）

部署仓库：~/hindsight-deploy
- deploy/compose/{basic,production}/hindsight.yaml：Compose 定义。
  basic 用 project 名 hindsight，production 用 hindsight-prod。
- toolkit/：Python CLI 工具链（hindsight-deploy / hindsight-memory）。
- memory-bank/：Memory Bank manifest 与种子模板（版本管理的事实源）。
- 05-evidence/：取证快照与变更前证据。

Hindsight External 关键事实：
- API 与 Control Plane 在 8888 / 9999；MCP 端点 http://localhost:8888/mcp/，
  session id 位于响应头 mcp-session-id，不在响应体。
- basic 模式使用容器内嵌 pg0，数据在 Docker 卷 hindsight_pg_data；
  bank 集合由服务端实际创建决定，本地 YAML 声明不等于服务端存在。
- LLM 后端：Groq（provider=groq，模型 openai/gpt-oss-120b，
  endpoint https://api.groq.com/openai/v1）。该 org 只接受
  service_tier=on_demand，镜像默认的 auto 会被拒（HTTP 400），
  必须由 HINDSIGHT_API_LLM_GROQ_SERVICE_TIER 显式覆盖。
  Groq 限额 8000 TPM，单次事实提取约需 3600 tokens。
- Embedding：本地 ONNX，模型 intfloat/multilingual-e5-small，384 维，
  mean pooling + normalize + query:/passage: 前缀。
  向量空间必须与迁移来源一致，否则 BM25 仍可用但语义检索静默失效。
- llama.cpp 侧的 gemma-4-e2b-it 作为离线回退侧存在，未运行。

Bank 集合与路由见 memory-bank/ROUTING.md。
canonical bank 为 nas24501-codec；3gpp-codec 是指向它的服务端 alias。

运维原则：
- 任何变更前先备份（pg_dump + SHA-256 校验），保留回滚件。
- 部署目录（compose project 名 + volume 名）变更等同于换库：
  2026-11-03 改 project 名时新卷为空，1438 条已迁移记忆随之消失。
- health 必须同时断言 bank 存在性与数据量；只看 /health 会漏掉空库。
