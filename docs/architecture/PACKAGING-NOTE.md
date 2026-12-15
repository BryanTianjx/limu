# Packaging note -- the namespace layout

## The requirement

SAD-001 §12 puts the components in different directories (`core/`,
`apps/cli/`, `providers/hindsight/`, `interfaces/...`). ADR-017 requires
each component to carry its own SemVer. ADR-021 requires one canonical
package name per ecosystem.

Those three requirements together mean: **several independently
installable distributions, sharing one import namespace, inside one
repository.**

## The constraint that decides it

A distribution must not depend on a sibling's *files*. If
`memassure-cli` reached into `memassure-core`'s source directory, the
two could not be versioned or installed independently.

The only mechanism Python offers for "several distributions, one
namespace" is the **implicit namespace package** (PEP 420).

## The layout

```text
core/src/memassure/core/                         <- memassure-core
apps/cli/src/memassure/apps/cli/                 <- memassure-cli
providers/hindsight/src/memassure/providers/hindsight/   <- memassure-provider-hindsight
interfaces/sdk-python/src/memassure/sdk/         <- memassure
interfaces/mcp-server/src/memassure/mcp/         <- memassure-mcp
```

The `memassure/`, `memassure/apps/` and `memassure/providers/`
directories carry **no `__init__.py`**. That is what makes them
namespace portions rather than regular packages, and it is what allows
each distribution to contribute to the same `memassure.*` tree.

`tests/architecture/test_layer_dependencies.py::test_namespace_directories_have_no_init`
asserts this, because a stray `__init__.py` would silently collapse the
namespace and break the independent installability.

## The build configuration

Each member uses setuptools with a single source root:

```toml
[tool.setuptools]
package-dir = {"" = "src"}

[tool.setuptools.packages.find]
where = ["src"]
namespaces = true
```

`namespaces = true` is required for the discovery to find the namespace
portions.

The repository root is a uv workspace. It declares no code of its own;
it resolves the members and pins them to each other:

```toml
[tool.uv.workspace]
members = ["core", "apps/cli", "providers/hindsight",
           "interfaces/sdk-python", "interfaces/mcp-server"]

[tool.uv.sources]
memassure-core = { workspace = true }
...
```

## What was verified

The layout was proven empirically before the code was written:

1. A single distribution with `package-dir = {"" = "src"}` and
   `namespaces = true` imports correctly and installs a console script.
2. Five distributions with the same layout install side by side and all
   import from the shared `memassure` namespace.
3. A namespace directory that *does* carry an `__init__.py` breaks the
   sharing -- which is why the architecture test forbids it.

## Alternatives that were rejected

* **One distribution with all the code.** Simpler, but it violates
  ADR-017: the CLI, the provider adapter and the SDK could no longer be
  versioned independently, and a user installing only the SDK would
  pull in the provider.
* **A regular package with `__init__.py` in `memassure/`.** Works for
  one distribution. With five, the first one installed wins the
  namespace and the others become invisible.
* **Different top-level names per distribution** (`memassure_core`,
  `memassure_cli`, ...). Avoids the namespace problem, but breaks the
  import paths the design baseline specifies (`memassure.core.domain`,
  `memassure.apps.cli`) and makes the shared vocabulary awkward.
