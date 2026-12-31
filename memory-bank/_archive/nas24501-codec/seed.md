# 3GPP NAS Codec 工程上下文（种子模板）

范围：3GPP TS 24.501 Non-Access-Stratum (NAS) 消息的编解码实现，属 Encodix 协议代码生成工具链。

工作流：spec -> spec2src 源码生成 -> 代码审查 -> 测试验证，四阶段分属独立的 agent profile：
- nrnas-spec2src-agent：从 TS 24.501 规范生成源码。
- nrnas-review-agent：代码审查。
- nrnas-test-agent：测试与验证。

注意 NAS 消息的扩展性与可选 IE 处理：未识别 IE 必须能安全跳过而非导致整帧解析失败。
