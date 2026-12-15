# 个人长期上下文（种子模板）

用户：Bryan

工作范围：
- Hermes Agent 本身（配置、Profile、Gateway、记忆系统）。
- Encodix 电信协议代码生成工具链：WiFi7（IEEE 802.11be）、NR-NAS（3GPP TS 24.501）CCTF 编解码。
- ASN.1 C++17 编译器工具链（asn1-toolkit）。

协作偏好：
- 沟通简洁直接，不铺陈过程与填充语。
- 结论必须来自实际文件读取或命令输出，不接受 agent 自报成功。
- 先设计后实现；使用 P0/P1/P2 优先级与 M1–M6 里程碑 PASS/FAIL 汇报。
- 任何文件改动后先交付审阅，禁止自动 commit / push。

运行环境：
- WSL（Windows Subsystem for Linux），Hermes 自带 Python 3.14 运行时。
- 运行 venv Python 前须 unset PYTHONHOME PYTHONPATH，否则污染构建隔离。
- OpenRouter 余额为 0，仅能使用 `:free` 模型。
