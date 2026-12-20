# Host plugins

> **Status: PLANNED / NOT IMPLEMENTED.**
>
> This directory is a design note, not a distribution. There is **no plugin package, entry point, installer, or CI test that installs or runs a plugin**. Nothing here is shipped or supported. Do not claim a working host-plugin capability from this repository.


Host plugin adapters (ADR-014).

The plugin *interface* -- the internal Manifest contract, the call
contract, the permission model and the lifecycle -- is defined in
`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md` (Proposed). No
plugin implementation exists yet.

A plugin is a host-native package that exposes MemAssure's use cases to
a host that has no MCP client. The plugin is an **adapter**: it calls
the Application API and never a provider directly (NEG-019).

The naming convention is `memassure-plugin-<host>` (ADR-021).
