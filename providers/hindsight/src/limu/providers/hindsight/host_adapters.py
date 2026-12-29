"""Client adapters: configuration surfaces for MCP clients.

Each adapter answers three questions:

* ``targets()``   which configuration files control this client?
* ``configure()`` how do we point them at a Hindsight endpoint?
* ``verify()``    is the client actually wired up (not just "we wrote a file")?

Everything is filesystem-local and reversible; nothing here mutates state
without an explicit call.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

HOME = Path.home()


@dataclass
class ConfigTarget:
    """One configuration file a client reads."""

    path: Path
    kind: str = "json"  # json | toml
    exists: bool = False
    writable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "exists": self.exists,
            "writable": self.writable,
        }


class ClientAdapter:
    """Base adapter. Subclasses declare their configuration surfaces."""

    name: str = "generic"
    label: str = "Generic MCP client"

    def __init__(
        self, name: Optional[str] = None, label: Optional[str] = None
    ) -> None:
        if name is not None:
            self.name = name
        if label is not None:
            self.label = label

    def targets(self) -> List[ConfigTarget]:
        raise NotImplementedError

    def configure(self, api_url: str, **options: Any) -> Dict[str, Any]:
        """Write the configuration pointing at *api_url*."""
        raise NotImplementedError

    def verify(self) -> Dict[str, Any]:
        """Report whether this client is actually wired to Hindsight."""
        raise NotImplementedError

    # ── helpers ──────────────────────────────────────────────────────────
    @staticmethod
    def _target(path: Path, kind: str = "json") -> ConfigTarget:
        exists = path.exists()
        writable = False
        if exists:
            writable = os.access(path, os.W_OK)
        elif os.access(path.parent, os.W_OK) if path.parent.exists() else False:
            writable = True
        return ConfigTarget(path=path, kind=kind, exists=exists, writable=writable)

    @staticmethod
    def _backup(path: Path) -> Path:
        """Copy a config file aside before modifying it."""
        if not path.exists():
            raise FileNotFoundError(f"config not found: {path}")
        backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, backup)
        try:
            os.chmod(backup, 0o600)
        except OSError:
            pass
        return backup


def _limu_mcp_entry(host: str, **options: Any) -> Dict[str, Any]:
    profile = str(options.get("profile") or "default").strip() or "default"
    mode = str(options.get("mode") or "basic").strip() or "basic"
    command = str(options.get("command") or "limu-mcp").strip() or "limu-mcp"
    return {
        "command": command,
        "args": ["--host", host, "--profile", profile, "--mode", mode],
    }


def _is_limu_mcp_spec(spec: Any, host: str) -> bool:
    if not isinstance(spec, dict):
        return False
    command = str(spec.get("command", "")).strip()
    args = [str(a) for a in (spec.get("args") or [])]
    if not (command == "limu-mcp" or command.endswith("/limu-mcp")):
        return False
    for idx, token in enumerate(args[:-1]):
        if token == "--host" and args[idx + 1] == host:
            return True
    return False


def _is_direct_upstream_bypass(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    url = str(spec.get("url", "")).strip()
    args = [str(a) for a in (spec.get("args") or [])]
    if url.endswith("/mcp") or url.endswith("/mcp/"):
        return True
    return any("server-everything" in token for token in args)


def _strip_toml_section(text: str, section_name: str) -> str:
    header = f"[mcp_servers.{section_name}]"
    lines = text.splitlines()
    out: List[str] = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if stripped == header:
            skipping = True
            continue
        if skipping and stripped.startswith("[") and stripped.endswith("]"):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out).rstrip()


class HermesAdapter(ClientAdapter):
    """Hermes Agent: `~/.hermes/hindsight/config.json` + LIMU MCP gateway."""

    name = "hermes"
    label = "Hermes Agent"

    def config_path(self, profile: Optional[str] = None) -> Path:
        if profile:
            return HOME / ".hermes" / "profiles" / profile / "hindsight" / "config.json"
        return HOME / ".hermes" / "hindsight" / "config.json"

    def mcp_config_path(self, profile: Optional[str] = None) -> Path:
        if profile:
            return HOME / ".hermes" / "profiles" / profile / "mcp.json"
        return HOME / ".hermes" / "mcp.json"

    def profiles(self) -> List[str]:
        profiles_root = HOME / ".hermes" / "profiles"
        if not profiles_root.is_dir():
            return []
        return sorted(
            p.name
            for p in profiles_root.iterdir()
            if p.is_dir()
            and ((p / "hindsight" / "config.json").is_file() or (p / "mcp.json").is_file())
        )

    def targets(self) -> List[ConfigTarget]:
        found = [
            self._target(self.config_path()),
            self._target(self.mcp_config_path()),
        ]
        for profile in self.profiles():
            found.append(self._target(self.config_path(profile)))
            found.append(self._target(self.mcp_config_path(profile)))
        return found

    def configure(self, api_url: str = "", **options: Any) -> Dict[str, Any]:
        """Configure Hermes profiles to talk to LIMU (`limu-mcp`) and Hindsight."""
        bank_id = options.get("bank_id")
        server_name = str(options.get("server_name") or "limu")
        mode = str(options.get("mode") or "basic")
        command = str(options.get("command") or "limu-mcp")
        requested_profile = options.get("profile")
        changed: List[str] = []
        backups: List[str] = []

        profile_entries: List[Optional[str]] = [None]
        known_profiles = set(self.profiles())
        if requested_profile:
            known_profiles.add(str(requested_profile))
        profile_entries.extend(sorted(known_profiles))

        for profile in profile_entries:
            hindsight_path = self.config_path(profile)
            if hindsight_path.is_file():
                backup = self._backup(hindsight_path)
                backups.append(str(backup))
                data = json.loads(hindsight_path.read_text(encoding="utf-8"))
                data["mode"] = "local_external"
                if api_url:
                    data["api_url"] = api_url
                    data["apiUrl"] = api_url
                if bank_id:
                    data["bank_id"] = bank_id
                hindsight_path.write_text(
                    json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                try:
                    os.chmod(hindsight_path, 0o600)
                except OSError:
                    pass
                changed.append(str(hindsight_path))

            mcp_path = self.mcp_config_path(profile)
            mcp_path.parent.mkdir(parents=True, exist_ok=True)
            mcp_data: Dict[str, Any] = {}
            if mcp_path.is_file():
                backups.append(str(self._backup(mcp_path)))
                try:
                    mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    mcp_data = {}
            servers = dict(mcp_data.get("mcpServers") or {})
            servers[server_name] = _limu_mcp_entry(
                self.name,
                profile=profile or "default",
                mode=mode,
                command=command,
            )
            mcp_data["mcpServers"] = servers
            mcp_path.write_text(
                json.dumps(mcp_data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            try:
                os.chmod(mcp_path, 0o600)
            except OSError:
                pass
            changed.append(str(mcp_path))

        return {"client": self.name, "changed": changed, "backups": backups}

    def verify(self) -> Dict[str, Any]:
        """Verify Hermes profiles use `limu-mcp` and valid Hindsight config."""
        results = []
        mcp_results = []
        consistent = True
        urls = set()
        for path in [self.config_path()] + [
            self.config_path(p) for p in self.profiles()
        ]:
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                results.append({"path": str(path), "ok": False, "error": str(exc)})
                consistent = False
                continue
            url = data.get("api_url") or data.get("apiUrl")
            urls.add(url)
            results.append(
                {
                    "path": str(path),
                    "ok": data.get("mode") == "local_external" and bool(url),
                    "mode": data.get("mode"),
                    "api_url": url,
                    "bank_id": data.get("bank_id"),
                }
            )
        for mcp_path in [self.mcp_config_path()] + [
            self.mcp_config_path(p) for p in self.profiles()
        ]:
            if not mcp_path.is_file():
                continue
            try:
                mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                mcp_results.append({"path": str(mcp_path), "ok": False, "error": str(exc)})
                continue
            servers = mcp_data.get("mcpServers") or {}
            limu_servers = {
                k: v for k, v in servers.items() if _is_limu_mcp_spec(v, self.name)
            }
            bypasses = [
                k for k, v in servers.items() if _is_direct_upstream_bypass(v)
            ]
            mcp_results.append(
                {
                    "path": str(mcp_path),
                    "ok": bool(limu_servers) and not bypasses,
                    "limu_servers": limu_servers,
                    "direct_bypasses": bypasses,
                }
            )
        configs_ok = not results or (consistent and all(r.get("ok") for r in results))
        mcp_ok = bool(mcp_results) and all(r.get("ok") for r in mcp_results)
        return {
            "client": self.name,
            "ok": configs_ok and mcp_ok,
            "consistent": consistent,
            "api_urls": sorted(u for u in urls if u),
            "configs": results,
            "mcp_configs": mcp_results,
        }


class CursorAdapter(ClientAdapter):
    """Cursor: `~/.cursor/mcp.json` wired to `limu-mcp`."""

    name = "cursor"
    label = "Cursor"

    def config_path(self) -> Path:
        return HOME / ".cursor" / "mcp.json"

    def targets(self) -> List[ConfigTarget]:
        return [self._target(self.config_path())]

    def configure(self, api_url: str = "", **options: Any) -> Dict[str, Any]:
        del api_url  # Upstream Hindsight URL is never exposed directly to Cursor.
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        server_name = str(options.get("server_name") or "limu")
        data: Dict[str, Any] = {}
        if path.is_file():
            self._backup(path)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                data = {}
        servers = dict(data.get("mcpServers") or {})
        if _is_direct_upstream_bypass(servers.get("hindsight")):
            servers.pop("hindsight", None)
        servers[server_name] = _limu_mcp_entry(self.name, **options)
        data["mcpServers"] = servers
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return {
            "client": self.name,
            "changed": [str(path)],
            "servers": list(data.get("mcpServers", {})),
        }

    def verify(self) -> Dict[str, Any]:
        path = self.config_path()
        if not path.is_file():
            return {"client": self.name, "ok": False, "error": f"missing {path}"}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return {"client": self.name, "ok": False, "error": str(exc)}
        servers = data.get("mcpServers", {})
        limu_servers = {
            k: v for k, v in servers.items() if _is_limu_mcp_spec(v, self.name)
        }
        direct_bypasses = [
            k for k, v in servers.items() if _is_direct_upstream_bypass(v)
        ]
        return {
            "client": self.name,
            "ok": bool(limu_servers) and not direct_bypasses,
            "servers": list(servers),
            "limu_servers": limu_servers,
            "direct_bypasses": direct_bypasses,
        }


class CodexAdapter(ClientAdapter):
    """Codex CLI: `~/.codex/config.toml` wired to `limu-mcp`."""

    name = "codex"
    label = "Codex CLI"

    def config_path(self) -> Path:
        return HOME / ".codex" / "config.toml"

    def targets(self) -> List[ConfigTarget]:
        return [self._target(self.config_path(), kind="toml")]

    def configure(self, api_url: str = "", **options: Any) -> Dict[str, Any]:
        del api_url  # Upstream Hindsight URL is never exposed directly to Codex.
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        server_name = str(options.get("server_name") or "limu")
        spec = _limu_mcp_entry(self.name, **options)
        args_toml = json.dumps(spec["args"])
        entry = (
            f"\n[mcp_servers.{server_name}]\n"
            f'command = "{spec["command"]}"\n'
            f"args = {args_toml}\n"
        )
        if path.is_file():
            self._backup(path)
            existing = _strip_toml_section(
                path.read_text(encoding="utf-8"), server_name
            )
            existing = _strip_toml_section(existing, "hindsight")
            prefix = (existing + "\n") if existing else ""
            path.write_text(prefix + entry.lstrip("\n") if not prefix else prefix + entry, encoding="utf-8")
        else:
            path.write_text(entry.lstrip("\n"), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return {"client": self.name, "changed": [str(path)], "server": server_name}

    def verify(self) -> Dict[str, Any]:
        path = self.config_path()
        if not path.is_file():
            return {"client": self.name, "ok": False, "error": f"missing {path}"}
        text = path.read_text(encoding="utf-8")
        mcp_servers: Dict[str, Any] = {}
        try:
            import tomllib

            parsed = tomllib.loads(text)
            if isinstance(parsed.get("mcp_servers"), dict):
                mcp_servers = parsed["mcp_servers"]
        except Exception as exc:
            return {"client": self.name, "ok": False, "error": str(exc)}
        limu_servers = {
            k: v for k, v in mcp_servers.items() if _is_limu_mcp_spec(v, self.name)
        }
        direct_bypasses = [
            k for k, v in mcp_servers.items() if _is_direct_upstream_bypass(v)
        ]
        return {
            "client": self.name,
            "ok": bool(limu_servers) and not direct_bypasses,
            "servers": list(mcp_servers),
            "limu_servers": limu_servers,
            "direct_bypasses": direct_bypasses,
        }


class GenericMcpAdapter(ClientAdapter):
    """Any MCP client described by an explicit URL: read-only verification."""

    name = "mcp"
    label = "Generic MCP endpoint"

    def __init__(self, url: str = "") -> None:
        self.url = url

    def targets(self) -> List[ConfigTarget]:
        return []

    def verify(self) -> Dict[str, Any]:
        from .mcp_client import mcp_handshake, mcp_tools

        if not self.url:
            return {"client": self.name, "ok": False, "error": "no MCP url given"}
        try:
            session = mcp_handshake(self.url)
            tools = mcp_tools(self.url, session)
        except Exception as exc:  # noqa: BLE001 - report verbatim
            return {"client": self.name, "ok": False, "error": str(exc)[:300]}
        return {
            "client": self.name,
            "ok": True,
            "session": session[:12],
            "tools": len(tools),
        }


_ADAPTERS: Dict[str, type] = {
    "hermes": HermesAdapter,
    "cursor": CursorAdapter,
    "codex": CodexAdapter,
    "mcp": GenericMcpAdapter,
}


def get_adapter(name: str, url: str = "") -> ClientAdapter:
    """Instantiate the adapter for a client name."""
    key = (name or "").strip().lower()
    if key not in _ADAPTERS:
        raise ValueError(
            f"unknown client {name!r}; available: {', '.join(sorted(_ADAPTERS))}"
        )
    if key == "mcp":
        return GenericMcpAdapter(url)
    return _ADAPTERS[key]()


def available_targets() -> List[str]:
    return sorted(_ADAPTERS)


__all__ = [
    "ClientAdapter",
    "ConfigTarget",
    "HermesAdapter",
    "CursorAdapter",
    "CodexAdapter",
    "GenericMcpAdapter",
    "get_adapter",
    "available_targets",
]
