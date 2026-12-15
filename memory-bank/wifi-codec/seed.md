# Wi-Fi Codec 工程上下文（种子模板）

范围：IEEE 802.11（含 WiFi 7 / EHT）MAC 帧的编解码实现，属 Encodix 协议代码生成工具链。

工作流：spec -> spec2src 源码生成 -> 代码审查 -> 测试验证，四阶段分属独立的 agent profile：
- wifi-spec2src-agent：从协议规范生成源码。
- wifi-review-agent：代码审查。
- wifi-test-agent：测试与验证。

生成代码需要保留规范可追溯性：字段偏移、长度与单位必须能回指规范条款。
