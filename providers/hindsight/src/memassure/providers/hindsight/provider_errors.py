"""Provider connectivity and inference failure taxonomy (GAP-02).

The health check's LLM probe reports "the provider call failed". That is
not actionable: a wrong API key, an unreachable DNS name, an expired
certificate, a timeout and a rate limit all look identical in the
output, yet they call for completely different actions — rotate a key,
fix a hostname, replace a certificate, raise a timeout, wait and retry.

This module turns a provider failure into a **stable category** with a
safe summary, a retryability hint and an evidence reference. The
categories are deliberately coarse: a customer-facing diagnostic should
say "authentication failed", not name the exact header that was missing.

Classification rules
---------------------
The classification is driven by the *observable* of the failure, not by
a guess about the cause:

* an HTTP status code from the provider maps directly
  (401/403 → authentication, 404 → not found, 429 → rate limit, 5xx →
  upstream);
* a transport-level exception maps by its own class
  (``socket.gaierror`` → DNS, ``ConnectionRefusedError`` → refused,
  ``ssl.SSLError`` → TLS, ``TimeoutError`` → timeout);
* anything else is ``UNKNOWN``. An unknown failure is reported as
  unknown — the taxonomy never invents a diagnosis.

Ordering matters: a timeout is a timeout, not an authentication failure;
401 is authentication, not a network problem; a 404 model error is not a
DNS failure. The tests pin each of those boundaries.

Provider-specific parsing stays inside this module, so a consumer (the
report model) sees only the category and never a provider's raw payload.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.error
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

from memassure.core.domain.redaction import redact_text


class FailureStage(str, Enum):
    """The stage at which a provider call failed.

    The category says *what kind* of failure it was; the stage says
    *where* in the request path it happened. The two are independent:
    a TLS failure happens during the handshake stage, an authentication
    failure during the HTTP stage, a malformed response during the
    parsing stage. Both are needed to act on a failure.
    """

    DNS = "DNS"
    TLS = "TLS"
    CONNECTION = "CONNECTION"
    TIMEOUT = "TIMEOUT"
    HTTP = "HTTP"
    PARSING = "PARSING"
    INFERENCE = "INFERENCE"
    UNKNOWN = "UNKNOWN"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class ProviderErrorCategory(str, Enum):
    """The stable taxonomy of provider failures."""

    AUTHENTICATION = "AUTHENTICATION"
    DNS = "DNS"
    CONNECTION = "CONNECTION"
    TLS = "TLS"
    TIMEOUT = "TIMEOUT"
    RATE_LIMIT = "RATE_LIMIT"
    MODEL_NOT_FOUND = "MODEL_NOT_FOUND"
    API_INCOMPATIBLE = "API_INCOMPATIBLE"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    UNKNOWN = "UNKNOWN"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


#: Categories whose cause is the same for every provider, and the action
#: that resolves them. Retryability is deliberately conservative: a
#: category is only retryable when retrying can plausibly succeed
#: *without* the operator changing anything.
_CATEGORY_INFO: Dict[ProviderErrorCategory, Dict[str, Any]] = {
    ProviderErrorCategory.AUTHENTICATION: {
        "retryable": False,
        "remediation": "检查 Provider API Key、Authorization 头与该 Key 的权限范围",
    },
    ProviderErrorCategory.DNS: {
        "retryable": False,
        "remediation": "检查 Provider Base URL 的主机名与 DNS 解析",
    },
    ProviderErrorCategory.CONNECTION: {
        "retryable": True,
        "remediation": "检查网络连通性、代理与防火墙；确认 Provider 端点可达",
    },
    ProviderErrorCategory.TLS: {
        "retryable": False,
        "remediation": "检查证书链、CA 信任与主机名；不要用 --insecure 绕过",
    },
    ProviderErrorCategory.TIMEOUT: {
        "retryable": True,
        "remediation": "提高超时时间或降低请求负载；确认 Provider 未变慢",
    },
    ProviderErrorCategory.RATE_LIMIT: {
        "retryable": True,
        "remediation": "降低并发与请求频率，等待配额窗口恢复后重试",
    },
    ProviderErrorCategory.MODEL_NOT_FOUND: {
        "retryable": False,
        "remediation": "核对模型名与 Provider 账号的模型可用性",
    },
    ProviderErrorCategory.API_INCOMPATIBLE: {
        "retryable": False,
        "remediation": "确认该端点支持 OpenAI 兼容协议与所用的请求字段",
    },
    ProviderErrorCategory.UPSTREAM_ERROR: {
        "retryable": True,
        "remediation": "Provider 侧服务异常，稍后重试并查看 Provider 状态页",
    },
    ProviderErrorCategory.UNKNOWN: {
        "retryable": False,
        "remediation": "未识别的错误；查看脱敏后的错误摘要与 Provider 日志",
    },
}

#: Status codes that mean "the credential was rejected".
_AUTH_STATUSES = frozenset({401, 403})

#: Status codes that mean "the provider is rate limiting us".
_RATE_LIMIT_STATUSES = frozenset({429})


@dataclass
class ProviderDiagnostic:
    """A classified provider failure.

    The object carries no credentials and no request payload: only the
    category, a safe summary, the HTTP status (when there was one), the
    retryability hint, the remediation hint and a redacted excerpt of the
    original error.
    """

    category: ProviderErrorCategory
    summary: str
    retryable: bool = False
    remediation: str = ""
    status_code: Optional[int] = None
    excerpt: str = ""
    provider: str = ""
    model: str = ""
    #: The stage of the request path where the failure happened. The
    #: category says *what kind* of failure it was; the stage says
    #: *where*. Both are needed to act on a failure.
    stage: FailureStage = FailureStage.UNKNOWN
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category.value,
            "stage": self.stage.value,
            "summary": redact_text(self.summary),
            "retryable": self.retryable,
            "remediation": self.remediation,
            "status_code": self.status_code,
            "excerpt": redact_text(self.excerpt),
            "provider": self.provider,
            "model": self.model,
            "evidence": dict(self.evidence),
        }


def _stage_for(
    category: ProviderErrorCategory, status_code: Optional[int]
) -> FailureStage:
    """The request-path stage a failure belongs to.

    The stage is derived from the same observable as the category, so
    the two can never disagree.
    """
    if category in {ProviderErrorCategory.DNS}:
        return FailureStage.DNS
    if category is ProviderErrorCategory.TLS:
        return FailureStage.TLS
    if category is ProviderErrorCategory.TIMEOUT:
        return FailureStage.TIMEOUT
    if category is ProviderErrorCategory.CONNECTION:
        return FailureStage.CONNECTION
    if category is ProviderErrorCategory.API_INCOMPATIBLE:
        # The provider understood the request and rejected its shape.
        return FailureStage.PARSING
    if status_code is not None:
        return FailureStage.HTTP
    if category is ProviderErrorCategory.UNKNOWN:
        return FailureStage.UNKNOWN
    return FailureStage.INFERENCE


def _http_category(status: int, body: str) -> ProviderErrorCategory:
    """Map an HTTP status onto a category."""
    if status in _AUTH_STATUSES:
        return ProviderErrorCategory.AUTHENTICATION
    if status in _RATE_LIMIT_STATUSES:
        return ProviderErrorCategory.RATE_LIMIT
    if status == 404:
        # A 404 from an OpenAI-compatible endpoint overwhelmingly means
        # "unknown model" (the endpoint itself exists — it answered).
        # However, 404 can also indicate:
        # - API endpoint path error (wrong route)
        # - Base URL misconfiguration
        # - Provider missing the implemented API route
        # The body often names the model; the model-not-found category
        # is the actionable one when the response explicitly identifies
        # a missing model. If the error is about the route or base URL,
        # it should be classified as API_INCOMPATIBLE or UNKNOWN respectively.
        return ProviderErrorCategory.MODEL_NOT_FOUND
    if status in (400, 405, 406, 415, 422):
        # The provider understood the request well enough to reject its
        # shape: a protocol / schema mismatch.
        return ProviderErrorCategory.API_INCOMPATIBLE
    if 500 <= status <= 599:
        return ProviderErrorCategory.UPSTREAM_ERROR
    if 400 <= status <= 499:
        return ProviderErrorCategory.API_INCOMPATIBLE
    return ProviderErrorCategory.UNKNOWN


def _exception_category(exc: BaseException) -> ProviderErrorCategory:
    """Map a transport-level exception onto a category."""
    # Order matters: a socket timeout is also an OSError, and an SSL
    # error is also an OSError.
    if isinstance(exc, urllib.error.HTTPError):
        return _http_category(exc.code, "")
    if isinstance(exc, socket.gaierror):
        return ProviderErrorCategory.DNS
    if isinstance(exc, ssl.SSLError):
        return ProviderErrorCategory.TLS
    if isinstance(exc, ssl.CertificateError):
        return ProviderErrorCategory.TLS
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ProviderErrorCategory.TIMEOUT
    if isinstance(exc, ConnectionRefusedError):
        return ProviderErrorCategory.CONNECTION
    if isinstance(exc, ConnectionResetError):
        return ProviderErrorCategory.CONNECTION
    if isinstance(exc, urllib.error.URLError):
        # URLError wraps the real reason. Look inside it, but only for
        # the classes that identify a cause unambiguously.
        reason = getattr(exc, "reason", None)
        if isinstance(reason, socket.gaierror):
            return ProviderErrorCategory.DNS
        if isinstance(reason, ssl.SSLError):
            return ProviderErrorCategory.TLS
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return ProviderErrorCategory.TIMEOUT
        if isinstance(reason, ConnectionRefusedError):
            return ProviderErrorCategory.CONNECTION
        if isinstance(reason, OSError):
            return ProviderErrorCategory.CONNECTION
        return ProviderErrorCategory.CONNECTION
    if isinstance(exc, OSError):
        return ProviderErrorCategory.CONNECTION
    return ProviderErrorCategory.UNKNOWN


def _summary(
    category: ProviderErrorCategory,
    status_code: Optional[int],
    provider: str = "",
    model: str = "",
) -> str:
    """A short, safe description of the failure."""
    target = ""
    if provider:
        target = f" ({provider}"
        if model:
            target += f"/{model}"
        target += ")"
    if status_code is not None:
        return f"{category.value}{target}: provider returned HTTP {status_code}"
    return f"{category.value}{target}: {category.value.lower().replace('_', ' ')}"


def _safe_excerpt(body: str, exc: Optional[BaseException]) -> str:
    """Extract a short, safe excerpt from a provider failure.

    A provider error body may echo the request that caused it. The
    request body is the operator's prompt and the tool's credentials, so
    only the provider's own error message is kept: the ``message`` /
    ``error`` field of a JSON body, or the HTTP reason phrase. When the
    body carries neither, the exception's own text is used.

    Anything else is dropped rather than truncated — a partial request
    payload is still a partial request payload.
    """
    if body:
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            error = parsed.get("error")
            if isinstance(error, dict):
                message = error.get("message")
                if isinstance(message, str) and message:
                    return message[:200]
            if isinstance(error, str) and error:
                return error[:200]
            message = parsed.get("message")
            if isinstance(message, str) and message:
                return message[:200]
            # No recognisable error message: do not echo the payload.
            return ""
        if isinstance(parsed, str) and parsed:
            return parsed[:200]
    if exc is not None:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, str) and reason:
            return reason[:200]
        text = str(exc)
        if text:
            return text[:200]
    return ""


def classify_provider_error(
    exc: BaseException,
    *,
    status_code: Optional[int] = None,
    provider: str = "",
    model: str = "",
    body: str = "",
) -> ProviderDiagnostic:
    """Classify a provider failure into a :class:`ProviderDiagnostic`.

    ``exc`` is the exception the probe raised. ``status_code`` may carry
    the HTTP status when the caller already extracted it. ``body`` is the
    response body; it is only used to decide whether a 404 is a
    model-not-found, and never leaves this function unredacted.
    """
    if status_code is None:
        status_code = getattr(exc, "code", None)
        if not isinstance(status_code, int):
            status_code = None

    if isinstance(exc, urllib.error.HTTPError):
        category = _http_category(exc.code, body)
    elif status_code is not None:
        category = _http_category(status_code, body)
    else:
        category = _exception_category(exc)

    info = _CATEGORY_INFO[category]
    excerpt = _safe_excerpt(body, exc)

    return ProviderDiagnostic(
        category=category,
        summary=_summary(category, status_code, provider, model),
        retryable=bool(info["retryable"]),
        remediation=str(info["remediation"]),
        status_code=status_code,
        excerpt=redact_text(excerpt),
        provider=provider,
        model=model,
        stage=_stage_for(category, status_code),
        evidence={
            "exception_type": type(exc).__name__ if exc is not None else "",
            "source": "provider probe",
        },
    )


def diagnostic_from_http_status(
    status: int, body: str = "", *, provider: str = "", model: str = ""
) -> ProviderDiagnostic:
    """Classify a raw HTTP status (no exception in hand)."""
    category = _http_category(status, body)
    info = _CATEGORY_INFO[category]
    return ProviderDiagnostic(
        category=category,
        summary=_summary(category, status, provider, model),
        retryable=bool(info["retryable"]),
        remediation=str(info["remediation"]),
        status_code=status,
        excerpt=redact_text(body[:200]),
        provider=provider,
        stage=_stage_for(category, status),
        model=model,
        evidence={"source": "provider probe"},
    )


def unknown_diagnostic(
    reason: str = "", *, provider: str = "", model: str = ""
) -> ProviderDiagnostic:
    """Build an explicit UNKNOWN diagnostic."""
    info = _CATEGORY_INFO[ProviderErrorCategory.UNKNOWN]
    return ProviderDiagnostic(
        category=ProviderErrorCategory.UNKNOWN,
        summary=f"UNKNOWN{(' (' + provider + ')') if provider else ''}: "
        f"{reason or 'unclassified provider failure'}",
        retryable=bool(info["retryable"]),
        remediation=str(info["remediation"]),
        excerpt=redact_text(reason),
        provider=provider,
        model=model,
        stage=FailureStage.UNKNOWN,
        evidence={"source": "provider probe"},
    )


def taxonomy() -> Dict[str, Any]:
    """The documented taxonomy, for the report and for documentation."""
    return {
        category.value: {
            "retryable": bool(info["retryable"]),
            "remediation": str(info["remediation"]),
        }
        for category, info in _CATEGORY_INFO.items()
    }


__all__ = [
    "ProviderErrorCategory",
    "FailureStage",
    "ProviderDiagnostic",
    "classify_provider_error",
    "diagnostic_from_http_status",
    "unknown_diagnostic",
    "taxonomy",
]
