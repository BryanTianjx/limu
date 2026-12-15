# Host plugins

Host plugin adapters (ADR-014).

A plugin is a host-native package that exposes MemAssure's use cases to
a host that has no MCP client. The plugin is an **adapter**: it calls
the Application API and never a provider directly (NEG-019).

The naming convention is `memassure-plugin-<host>` (ADR-021).
