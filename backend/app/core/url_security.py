import ipaddress
import re
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from fastapi import HTTPException, status

SENSITIVE_HEADERS = frozenset({
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-csrf-token",
    "proxy-authorization",
    "x-auth-token",
})

SENSITIVE_JSON_KEYS = frozenset({
    "password",
    "token",
    "secret",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "client_secret",
    "private_key",
})

_SECRET_VALUE_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9\-_]{10,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{16,}"),
    re.compile(r"gsk_[A-Za-z0-9\-_]{16,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9\-_\.=]{10,}", re.IGNORECASE),
    re.compile(r"(api[_-]?key|token|secret|password)\s*[=:]\s*['\"]?[^\s'\";&]{6,}", re.IGNORECASE),
]

_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "127.0.0.1",
    "::1",
    "0.0.0.0",  # nosec B104 -- SSRF denylist literal, never bound as a socket
    "169.254.169.254",
    "metadata.google.internal",
})


def _is_ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_target_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Validate HTTP(S) target URL and block SSRF destinations."""
    if not raw_url or not isinstance(raw_url, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target URL is required.",
        )

    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only http and https URLs are allowed.",
        )
    if not parsed.hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid hostname in target URL.",
        )

    hostname = parsed.hostname.lower().strip("[]")
    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or hostname.endswith(".localhost")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Navigation to restricted loopback, local, or internal hostnames is prohibited.",
        )

    # Check literal IP addresses before DNS lookup
    try:
        literal_ip = ipaddress.ip_address(hostname)
        if _is_ip_blocked(literal_ip):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Private, loopback, link-local, or reserved IP destinations are blocked.",
            )
        return cleaned
    except ValueError:
        pass

    if resolve_dns:
        try:
            addr_info = socket.getaddrinfo(hostname, None)
        except socket.gaierror:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to resolve target domain.",
            )

        for info in addr_info:
            ip = ipaddress.ip_address(info[4][0])
            if _is_ip_blocked(ip):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Private or internal IP destinations are blocked.",
                )

    return cleaned


def sanitize_text(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact API keys, bearer tokens, and secret-like assignments from logs/stderr."""
    if not text:
        return ""
    out = text
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret) >= 6:
                out = out.replace(secret, "***REDACTED***")
    for pattern in _SECRET_VALUE_PATTERNS:
        out = pattern.sub("***REDACTED***", out)
    return out


def redact_headers(headers: dict[str, Any] | list[dict[str, Any]]) -> dict[str, str]:
    """Normalize HAR/dict headers and mask sensitive values."""
    result: dict[str, str] = {}
    if isinstance(headers, list):
        items = ((h.get("name", ""), h.get("value", "")) for h in headers if isinstance(h, dict))
    elif isinstance(headers, dict):
        items = headers.items()
    else:
        return result

    for k, v in items:
        key = str(k)
        if key.lower() in SENSITIVE_HEADERS:
            result[key] = "***REDACTED***"
        else:
            result[key] = str(v)
    return result


def redact_json(value: Any) -> Any:
    """Recursively mask sensitive keys inside JSON payloads."""
    if isinstance(value, dict):
        redacted = {}
        for k, v in value.items():
            if str(k).lower() in SENSITIVE_JSON_KEYS:
                redacted[k] = "***REDACTED***"
            else:
                redacted[k] = redact_json(v)
        return redacted
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    return value


def resolve_safe_storage_path(storage_root: Path, candidate: str | Path) -> Path:
    """Ensure a file path resolves strictly inside storage_root (prevents path traversal cross-platform)."""
    raw_candidate = str(candidate)
    if "\x00" in raw_candidate:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid path character detected.",
        )
    # Normalize Windows backslashes so '..\\..\\secret' is rejected on POSIX as well as Windows
    normalized = raw_candidate.replace("\\", "/")
    root_resolved = storage_root.resolve()
    target = Path(normalized)
    if not target.is_absolute():
        target = root_resolved / target
    target_resolved = target.resolve()
    try:
        target_resolved.relative_to(root_resolved)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access outside storage root is prohibited.",
        )
    return target_resolved
