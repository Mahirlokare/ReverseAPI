import json
import urllib.parse
from pathlib import Path
from typing import Any

from app.core.url_security import redact_headers, redact_json

STATIC_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".bmp",
    ".css",
    ".js",
    ".mjs",
    ".cjs",
    ".map",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".mp4",
    ".mp3",
    ".webm",
    ".ogg",
    ".wav",
    ".avi",
    ".pdf",
)

STATIC_MIME_PREFIXES = (
    "image/",
    "font/",
    "audio/",
    "video/",
    "text/css",
    "text/javascript",
    "application/javascript",
    "application/x-javascript",
    "application/font",
    "application/octet-stream",
)

ANALYTICS_DOMAINS = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "analytics.google.com",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "hotjar.com",
    "amplitude.com",
    "sentry.io",
    "clarity.ms",
    "connect.facebook.net",
    "facebook.com/tr",
    "datadoghq.com",
    "newrelic.com",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
)


def _get_header_value(headers: dict[str, str], target_name: str) -> str:
    lower_target = target_name.lower()
    for k, v in headers.items():
        if k.lower() == lower_target:
            return str(v)
    return ""


def _is_analytics_host(host: str, full_url: str) -> bool:
    h = (host or "").lower()
    u = (full_url or "").lower()
    for domain in ANALYTICS_DOMAINS:
        if domain in h or (("/" in domain) and domain in u):
            return True
    return False


def is_static_or_tracking_entry(entry: dict[str, Any]) -> bool:
    """Return True if a HAR entry is a static asset or known analytics/tracking call."""
    req = entry.get("request", {}) or {}
    res = entry.get("response", {}) or {}

    raw_url = str(req.get("url", "") or "")
    parsed = urllib.parse.urlparse(raw_url)
    path_lower = (parsed.path or "").lower()
    host_lower = (parsed.hostname or "").lower()

    if _is_analytics_host(host_lower, raw_url):
        return True

    if any(path_lower.endswith(ext) for ext in STATIC_EXTENSIONS):
        return True

    res_content = res.get("content", {}) or {}
    mime = str(res_content.get("mimeType", "") or "").lower().split(";")[0].strip()
    if mime and any(mime.startswith(prefix) for prefix in STATIC_MIME_PREFIXES):
        return True

    # Also check response Content-Type header if content.mimeType was empty
    if not mime:
        res_headers = {
            str(h.get("name", "")).lower(): str(h.get("value", "")).lower()
            for h in (res.get("headers", []) if isinstance(res.get("headers"), list) else [])
            if isinstance(h, dict)
        }
        ct = res_headers.get("content-type", "").split(";")[0].strip()
        if ct and any(ct.startswith(prefix) for prefix in STATIC_MIME_PREFIXES):
            return True

    return False


def _parse_body_preview(raw_text: str | None, max_chars: int = 16000) -> Any:
    if not raw_text:
        return None
    truncated = raw_text[:max_chars]
    try:
        parsed = json.loads(raw_text)
        return redact_json(parsed)
    except (json.JSONDecodeError, TypeError):
        return {"raw": truncated[:500]}


def sanitize_har_document(har_data: dict[str, Any], *, strip_static: bool = False) -> dict[str, Any]:
    """Return a deep-sanitized copy of a HAR document with sensitive headers & JSON keys masked."""
    log_obj = har_data.get("log", {}) if isinstance(har_data, dict) else {}
    raw_entries = log_obj.get("entries", []) if isinstance(log_obj, dict) else []

    clean_entries: list[dict[str, Any]] = []
    for entry in raw_entries:
        if not isinstance(entry, dict):
            continue
        if strip_static and is_static_or_tracking_entry(entry):
            continue

        req = dict(entry.get("request", {}) or {})
        res = dict(entry.get("response", {}) or {})

        req_headers_map = redact_headers(req.get("headers", []))
        req["headers"] = [{"name": k, "value": v} for k, v in req_headers_map.items()]
        req.pop("cookies", None)

        post_data = req.get("postData")
        if isinstance(post_data, dict) and post_data.get("text"):
            pd = dict(post_data)
            parsed_pd = _parse_body_preview(pd.get("text"))
            if isinstance(parsed_pd, (dict, list)) and not (
                isinstance(parsed_pd, dict) and set(parsed_pd.keys()) == {"raw"}
            ):
                pd["text"] = json.dumps(parsed_pd)
            req["postData"] = pd

        res_headers_map = redact_headers(res.get("headers", []))
        res["headers"] = [{"name": k, "value": v} for k, v in res_headers_map.items()]
        res.pop("cookies", None)

        res_content = res.get("content")
        if isinstance(res_content, dict) and res_content.get("text"):
            rc = dict(res_content)
            parsed_rc = _parse_body_preview(rc.get("text"))
            if isinstance(parsed_rc, (dict, list)) and not (
                isinstance(parsed_rc, dict) and set(parsed_rc.keys()) == {"raw"}
            ):
                rc["text"] = json.dumps(parsed_rc)
            res["content"] = rc

        clean_entry = dict(entry)
        clean_entry["request"] = req
        clean_entry["response"] = res
        clean_entries.append(clean_entry)

    return {
        "log": {
            "version": log_obj.get("version", "1.2"),
            "creator": log_obj.get("creator", {"name": "ReverseAPIEngineer", "version": "1.0"}),
            "entries": clean_entries,
        }
    }


def parse_and_sanitize_har(har_data: dict[str, Any], default_host: str = "") -> dict[str, Any]:
    """Deterministically filter static/analytics noise and extract redacted API endpoint records."""
    log_obj = har_data.get("log", {}) if isinstance(har_data, dict) else {}
    entries = log_obj.get("entries", []) if isinstance(log_obj, dict) else []

    if not isinstance(entries, list):
        raise ValueError("Invalid HAR format: 'log.entries' must be a list.")

    methods_dist: dict[str, int] = {}
    hosts_dist: dict[str, int] = {}
    endpoints: list[dict[str, Any]] = []
    skipped_static = 0

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if is_static_or_tracking_entry(entry):
            skipped_static += 1
            continue

        req = entry.get("request", {}) or {}
        res = entry.get("response", {}) or {}

        raw_url = str(req.get("url", "") or "")
        if not raw_url:
            continue
        parsed = urllib.parse.urlparse(raw_url)
        method = str(req.get("method", "GET") or "GET").upper()
        host = parsed.netloc or default_host
        path = parsed.path or "/"

        methods_dist[method] = methods_dist.get(method, 0) + 1
        if host:
            hosts_dist[host] = hosts_dist.get(host, 0) + 1

        req_headers = redact_headers(req.get("headers", []))
        res_headers = redact_headers(res.get("headers", []))

        query_params: dict[str, str] = {}
        raw_qs = req.get("queryString", [])
        if isinstance(raw_qs, list):
            for q in raw_qs:
                if isinstance(q, dict) and q.get("name") is not None:
                    q_key = str(q["name"])
                    if q_key.lower() in ("token", "api_key", "apikey", "access_token", "secret", "password"):
                        query_params[q_key] = "***REDACTED***"
                    else:
                        query_params[q_key] = str(q.get("value", ""))

        post_data = req.get("postData") or {}
        req_body = _parse_body_preview(post_data.get("text")) if isinstance(post_data, dict) else None
        req_content_type = (
            post_data.get("mimeType") if isinstance(post_data, dict) and post_data.get("mimeType") else None
        ) or _get_header_value(req_headers, "content-type") or "application/json"

        res_content = res.get("content") or {}
        res_body = _parse_body_preview(res_content.get("text")) if isinstance(res_content, dict) else None
        res_content_type = (
            res_content.get("mimeType") if isinstance(res_content, dict) and res_content.get("mimeType") else None
        ) or _get_header_value(res_headers, "content-type") or "application/json"

        endpoints.append({
            "name": f"{method} {path}",
            "method": method,
            "path": path,
            "full_url": raw_url,
            "host": host,
            "status_code": int(res.get("status", 0) or 0),
            "request_headers": req_headers,
            "query_params": query_params,
            "request_body": req_body,
            "request_content_type": req_content_type,
            "response_headers": res_headers,
            "response_body": res_body,
            "response_content_type": res_content_type,
            "timing_ms": int(float(entry.get("time", 0) or 0)),
        })

    sanitized_har = sanitize_har_document(har_data, strip_static=True)
    return {
        "total_entries": len(entries),
        "skipped_static": skipped_static,
        "api_request_count": len(endpoints),
        "methods_distribution": methods_dist,
        "host_distribution": hosts_dist,
        "endpoints": endpoints,
        "sanitized_har": sanitized_har,
    }


def load_and_parse_har_file(har_path: Path, default_host: str = "") -> dict[str, Any]:
    raw_text = har_path.read_text(encoding="utf-8", errors="replace")
    har_data = json.loads(raw_text)
    return parse_and_sanitize_har(har_data, default_host=default_host)
