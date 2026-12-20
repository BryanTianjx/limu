"""The database boundary: bundled PostgreSQL vs customer-managed external.

The production Compose file declares its own PostgreSQL service. That is
a *bundled* database — the toolkit brings it up, owns its volume and
manages its lifecycle. It is **not** the same thing as pointing the
deployment at a database the customer already runs, and confusing the
two is exactly the mistake this module exists to prevent: a sales page
that says "production mode" does not mean "we connect to your existing
PostgreSQL".

What this module does
---------------------
It reads the Compose declarations and the configuration parsing rules
and reports, per deployment mode:

* whether the mode declares a bundled database service,
* how the connection URL is assembled (which keys, which defaults),
* whether the URL can be overridden to point at an external server,
* which database-side preconditions the deployment expects (the
  ``vector`` extension),
* the **verification status** of the external path.

What it deliberately does not do
-------------------------------
It does not connect to a database, does not create one, does not migrate
data, and does not change the default topology. The external path stays
unverified until an integration test proves it — the acceptance
criteria allow for exactly that conclusion, and reporting
"not verified" is the honest answer until the test exists.

Secret handling
---------------
The connection URL is reported in **redacted** form: the password and the
host are never printed. The report says whether a URL was configured and
where it came from, not what it contained.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, Dict, List

from .settings import get_compose_file
from memassure.core.domain.redaction import redact_text

#: The extension the deployment expects in its database.
REQUIRED_EXTENSION = "vector"

#: The extension that provides it.
EXTENSION_PROVIDER = "pgvector"


def _compose_services(compose_file: Path) -> Dict[str, Any]:
    """Read the service declarations from a Compose file (read-only)."""
    try:
        import yaml
    except ImportError:  # pragma: no cover - yaml is a hard dependency
        return {}
    try:
        parsed = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    services = parsed.get("services") if isinstance(parsed, dict) else None
    return services if isinstance(services, dict) else {}


def _database_url_keys(service_config: Dict[str, Any]) -> List[str]:
    """The config keys that carry a database URL in one service."""
    keys: List[str] = []
    environment = service_config.get("environment")
    if isinstance(environment, dict):
        for key in environment:
            if "DATABASE_URL" in str(key).upper():
                keys.append(str(key))
    elif isinstance(environment, list):
        for item in environment:
            text = str(item)
            if "DATABASE_URL" in text.upper():
                keys.append(text.split("=", 1)[0])
    return sorted(keys)


class SupportStatus(str, Enum):
    """How well a deployment path is understood.

    The vocabulary the commercial acceptance criteria ask for:
    ``Supported`` / ``Conditional`` / ``Not verified`` / ``Unsupported``.
    """

    SUPPORTED = "Supported"
    CONDITIONAL = "Conditional"
    NOT_VERIFIED = "Not verified"
    UNSUPPORTED = "Unsupported"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


def describe_database_boundary(mode: str = "basic") -> Dict[str, Any]:
    """Describe how *mode* reaches its database.

    The result is a plain mapping, safe to print and to embed in a
    report: it contains the *shape* of the configuration, never a
    password or an unredacted host.
    """
    try:
        compose_file = get_compose_file(mode)
    except ValueError:
        compose_file = Path("")

    result: Dict[str, Any] = {
        "mode": mode,
        "compose_file": str(compose_file) if compose_file else "",
        "bundled_database": False,
        "database_service": "",
        "database_image": "",
        "required_extension": REQUIRED_EXTENSION,
        "extension_provider": EXTENSION_PROVIDER,
        "connection_url_keys": [],
        "connection_url_source": "",
        "external_database_overridable": False,
        "external_database_verification": "NOT CHECKED",
        "external_database_support_status": SupportStatus.NOT_VERIFIED.value,
        "bundled_database_support_status": SupportStatus.SUPPORTED.value,
        "external_database_notes": "",
        "create_database_automatically": False,
        "migrates_customer_data": False,
    }

    if not compose_file or not compose_file.is_file():
        result["external_database_notes"] = (
            "compose file unavailable; the boundary could not be traced"
        )
        return result

    services = _compose_services(compose_file)
    db_service = ""
    for name, config in services.items():
        if not isinstance(config, dict):
            continue
        image = str(config.get("image", ""))
        if name == "db" or "postgres" in image.lower():
            db_service = str(name)
            result["database_image"] = image
            break

    if db_service:
        result["bundled_database"] = True
        result["database_service"] = db_service
        db_config = services.get(db_service) or {}
        result["connection_url_keys"] = _database_url_keys(db_config)
        # A bundled service with an explicit URL key means the URL is
        # assembled from the environment, which is what makes an
        # external server *possible* to point at.
        if result["connection_url_keys"]:
            result["connection_url_source"] = (
                "compose environment interpolation "
                f"({', '.join(result['connection_url_keys'])})"
            )
            result["external_database_overridable"] = True

    # The API service is where the URL is actually consumed.
    api_config = services.get("hindsight")
    if isinstance(api_config, dict):
        keys = _database_url_keys(api_config)
        if keys:
            result["connection_url_keys"] = sorted(
                set(result["connection_url_keys"]) | set(keys)
            )
            result["connection_url_source"] = (
                "compose environment interpolation "
                f"({', '.join(result['connection_url_keys'])})"
            )
            result["external_database_overridable"] = True

    # The bundled service initialises the extension itself; an external
    # server has to provide it beforehand.
    init_dir = compose_file.parent / "init"
    has_init = init_dir.is_dir() and any(init_dir.glob("*.sql"))
    result["bundled_database_initialises_extension"] = has_init

    if result["external_database_overridable"]:
        result["external_database_verification"] = "NOT CHECKED"
        result["external_database_support_status"] = SupportStatus.NOT_VERIFIED.value
        result["external_database_notes"] = (
            "连接 URL 由环境变量插值得到，原则上可以指向外部 PostgreSQL；"
            "但仓库当前没有针对外部数据库的集成测试证据，"
            "因此该路径标记为未验证，不得作为已支持能力对外承诺。"
            "外部数据库必须自行提供 vector 扩展，且需要独立的凭据与 TLS 配置。"
        )
    else:
        result["external_database_verification"] = "NOT CHECKED"
        result["external_database_support_status"] = SupportStatus.UNSUPPORTED.value
        result["external_database_notes"] = (
            "该模式没有暴露可覆盖的数据库连接 URL：数据库由 Compose 内置服务"
            "管理，无法指向客户已有的外部 PostgreSQL。"
        )

    result["safe_summary"] = redact_text(
        f"mode={mode} bundled={result['bundled_database']} "
        f"overridable={result['external_database_overridable']} "
        f"verification={result['external_database_verification']}"
    )
    return result


__all__ = [
    "SupportStatus",
    "REQUIRED_EXTENSION",
    "EXTENSION_PROVIDER",
    "describe_database_boundary",
]
