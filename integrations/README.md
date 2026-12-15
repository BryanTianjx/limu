# Integrations

Host-specific integration adapters (ADR-014).

The seam these will implement already exists:

* `memassure.core.contracts.host` -- the Host Port.
* `memassure.core.contracts.registry` -- the registry a host registers
  itself with.

The concrete adapters live with the provider distribution today, in
`providers/hindsight/src/memassure/providers/hindsight/host_adapters.py`,
because that is where the knowledge of a host's configuration layout
belongs. This directory is where a host integration will live when it
is independent of the memory provider.
