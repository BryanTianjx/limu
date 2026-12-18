# ADR-031: 隔离证明的签名与密钥持有（F03）

- 状态：Accepted（R1，2026-12-17）
- 相关：REV-007-F03（P0）、REV-007-F01/F02（guards/registry）、ADR-020（隔离边界，若存在）
- 决策：隔离证明（`IsolationProof`）必须由可信 issuer 用 HMAC-SHA256 签发；验证者在读取任何字段前先验 MAC。密钥为 32 字节，存于 0600 文件或环境变量，仅由 composition root/提供方适配器持有，不传给 Executor 或调用方。

## 背景

REV-007-F03：`verify_isolation_proof` 只做语义校验（provider/resource/边界/生产状态/有效期），调用方可以直接构造 `IsolationProof.proven(...)` 并伪造证明，隔离守卫会信任它。证明没有密码学绑定到任何可信发行者。

## 决策

1. `IsolationProof` 增加 `proof_mac`、`proof_issuer`、`proof_jti`（frozen dataclass；issuer 用 `dataclasses.replace` 生成新对象）。
2. canonical 绑定覆盖：provider_id、resource_id、resource_kind、boundary、state、production、issued_at、expires_at、detail 以及 metadata 的 SHA-256；HMAC-SHA256 输出 hex。
3. `IsolationProofIssuer`：持有密钥，`issue(proof)` 返回签名副本（含 jti 与 issuer 名）。
4. `load_isolation_proof_key()`：`MEMASSURE_ISOLATION_PROOF_KEY_FILE` 优先（文件内 base64/hex 文本），否则 `MEMASSURE_ISOLATION_PROOF_KEY`；文件权限若 group/world 可访问即拒绝（ValueError）；密钥非 32 字节拒绝。未配置返回 None。
5. `verify_isolation_proof(..., proof_key=...)`：配置了密钥时先验 MAC；未签/篡改/错密钥/jti 缺失 → `NOT_VERIFIABLE` 拒绝；未配置密钥时保留旧的语义校验（开发模式，文档要求生产必须配置）。
7. `decide_isolation(..., proof_key=...)` 同样先验 MAC；`integration.py` 的 E2E 门把加载到的密钥传给它，故 E2E 决策与守卫同一规则（未签/篡改/错密钥拒绝）。密钥不可加载时预决策降为语义规则，但执行守卫仍 fail closed（DENY），不会写入。
6. `guards.isolation_guard`：加载密钥（ValueError 即 DENY，fail closed）并传入 proof_key。
7. Hindsight adapter 的 `isolation_proof`：签名版方法包装未签版，密钥存在时签发，不存在时原样返回（开发/无密钥环境）。

## 后果

- 调用方直接构造或篡改证明在生产（已配置密钥）下被拒绝；签名证明通过。
- 迁移：无密钥的旧证明/旧流程在开发模式仍可用；生产部署必须配置密钥，否则应视为未配置而非“安全”（文档/CI 需检查）。
- 密钥更换会使旧证明失效；证明自带 expires_at，短期有效即可。
- 残余风险：同进程代码可 monkeypatch verifier 或直接调用 issuer（若可得密钥）；HMAC 防御“能构造 Executor 但拿不到密钥持有者”的调用方。更强的边界需提供方侧非对称签名/KMS（后续 ADR）。
- 密钥轮换与部署：`docs/runbook/isolation-proof-key.md` 已补（0600/环境变量注入、权限检查、启动校验、轮换与泄露处置）。

## 验证

- `tests/negative/test_f03_isolation_proof_integrity.py`（6 项）：未签拒绝、签名通过、篡改拒绝、错密钥拒绝、0600 密钥文件通过、文件密钥下未签拒绝。
- 全量（排除 e2e）：330 passed。
- 运行/轮换/泄露处置：`docs/runbook/isolation-proof-key.md`（单密钥切换使旧证明失效，默认 TTL 900s；无缝轮换需后续 keyring）。