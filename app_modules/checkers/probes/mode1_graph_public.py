from __future__ import annotations

import os
import threading
import time
from typing import Any

import httpx
import requests

from app_modules.core.config import get_config
from app_modules.checkers.probe_result import ProbeResult


_DEFAULT_REQUESTS_GET = requests.get
_GRAPH_CLIENT_LOCK = threading.Lock()
_GRAPH_HTTP_CLIENT: httpx.Client | None = None
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_UNTIL = 0.0
_RATE_LIMIT_STREAK = 0
_GRAPH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CleanRebuildBot/1.0)",
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
    "Accept": "application/json,text/plain,*/*",
}


def _env_enabled(key: str, default: bool = True) -> bool:
    raw = os.getenv(key, "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off", "disabled"}


def _http_pool_enabled() -> bool:
    return _env_enabled("REALTIME_HTTP_POOL", True)


def _rate_limit_backoff_enabled() -> bool:
    return _env_enabled("REALTIME_429_BACKOFF", True)


def _maybe_pace_on_rate_limit() -> None:
    if not _rate_limit_backoff_enabled():
        return
    with _RATE_LIMIT_LOCK:
        remaining = _RATE_LIMIT_UNTIL - time.monotonic()
    if remaining > 0:
        time.sleep(min(remaining, 0.35))


def _record_rate_limit() -> None:
    global _RATE_LIMIT_UNTIL, _RATE_LIMIT_STREAK
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_STREAK = min(_RATE_LIMIT_STREAK + 1, 4)
        cooldown = min(6.0, 0.5 * (2 ** (_RATE_LIMIT_STREAK - 1)))
        _RATE_LIMIT_UNTIL = max(_RATE_LIMIT_UNTIL, time.monotonic() + cooldown)


def _clear_rate_limit_streak() -> None:
    global _RATE_LIMIT_STREAK
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_STREAK = 0


def reset_mode1_rate_limit_state() -> None:
    """Reset in-process 429 cooldown state (primarily for clean test isolation)."""
    global _RATE_LIMIT_UNTIL, _RATE_LIMIT_STREAK
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_UNTIL = 0.0
        _RATE_LIMIT_STREAK = 0


def _get_graph_client() -> httpx.Client:
    """Reuse one SSLContext and HTTP/1.1 keep-alive pool across worker threads."""
    global _GRAPH_HTTP_CLIENT
    with _GRAPH_CLIENT_LOCK:
        if _GRAPH_HTTP_CLIENT is None or _GRAPH_HTTP_CLIENT.is_closed:
            _GRAPH_HTTP_CLIENT = httpx.Client(
                http2=False,
                follow_redirects=True,
                limits=httpx.Limits(max_keepalive_connections=16, max_connections=24),
            )
        return _GRAPH_HTTP_CLIENT


def reset_mode1_http_client() -> None:
    """Close and reset the shared keep-alive client (primarily for clean test isolation)."""
    global _GRAPH_HTTP_CLIENT
    with _GRAPH_CLIENT_LOCK:
        if _GRAPH_HTTP_CLIENT is not None and not _GRAPH_HTTP_CLIENT.is_closed:
            _GRAPH_HTTP_CLIENT.close()
        _GRAPH_HTTP_CLIENT = None


def probe_mode1_graph_public(uid: str) -> ProbeResult:
    normalized_uid = str(uid or "").strip()
    if not normalized_uid.isdigit():
        return ProbeResult(
            status="DIE",
            confidence="strong",
            source="mode1_graph_public",
            reason="numeric_uid_required",
            http_code=0,
            details={},
        )

    config = get_config()
    url = f"https://graph.facebook.com/{normalized_uid}/picture?type=normal&redirect=false"
    _maybe_pace_on_rate_limit()
    try:
        # Preserve test hooks and allow instant REALTIME_HTTP_POOL=0 rollback via env.
        if requests.get is not _DEFAULT_REQUESTS_GET or not _http_pool_enabled():
            response: Any = requests.get(
                url,
                headers=_GRAPH_HEADERS,
                timeout=config.request_timeout_seconds,
                allow_redirects=True,
            )
        else:
            response = _get_graph_client().get(
                url,
                headers=_GRAPH_HEADERS,
                timeout=config.request_timeout_seconds,
            )
    except (httpx.HTTPError, requests.RequestException) as exc:
        return ProbeResult(
            status="UNKNOWN",
            confidence="weak",
            source="mode1_graph_public",
            reason=f"request_error:{exc}",
            http_code=0,
            details={"url": url},
        )

    http_code = int(response.status_code or 0)
    if http_code in {404, 410}:
        _clear_rate_limit_streak()
        return ProbeResult(
            status="DIE",
            confidence="strong",
            source="mode1_graph_public",
            reason=f"graph_http_{http_code}",
            http_code=http_code,
            details={"url": url},
        )

    # A throttled or failed upstream is not proof that the Facebook account is
    # dead. Return UNKNOWN so the caller can retry without changing state.
    if http_code in {401, 403, 408, 425, 429} or 500 <= http_code <= 599:
        if http_code == 429:
            _record_rate_limit()
        return ProbeResult(
            status="UNKNOWN",
            confidence="weak",
            source="mode1_graph_public",
            reason=f"graph_http_{http_code}",
            http_code=http_code,
            details={"url": url},
        )

    payload = _parse_json_response(response)
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        message = str(error.get("message") or "").lower()
        code = _to_int(error.get("code"))
        if "unsupported get request" in message or "cannot be loaded due to missing permissions" in message:
            _clear_rate_limit_streak()
            return ProbeResult(
                status="DIE",
                confidence="strong",
                source="mode1_graph_public",
                reason="graph_error_unsupported",
                http_code=http_code,
                details={"message": message},
            )
        if _is_transient_graph_error(code, message):
            if code in {4, 17, 341} or "rate limit" in message or "too many" in message:
                _record_rate_limit()
            return ProbeResult(
                status="UNKNOWN",
                confidence="weak",
                source="mode1_graph_public",
                reason=f"graph_transient_error:{code or 'message'}",
                http_code=http_code,
                details={"code": error.get("code"), "message": message},
            )
        _clear_rate_limit_streak()
        return ProbeResult(
            status="DIE",
            confidence="strong",
            source="mode1_graph_public",
            reason="graph_error",
            http_code=http_code,
            details={"message": message},
        )

    raw_data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_data, dict) or not raw_data:
        return ProbeResult(
            status="UNKNOWN",
            confidence="weak",
            source="mode1_graph_public",
            reason="graph_invalid_or_empty_data",
            http_code=http_code,
            details={
                "hasData": isinstance(raw_data, dict),
                "payloadKeys": sorted(payload.keys()) if isinstance(payload, dict) else [],
            },
        )

    _clear_rate_limit_streak()

    data = raw_data
    image_url = str(data.get("url") or "")
    is_silhouette = data.get("is_silhouette")
    has_dimensions = _positive_number(data.get("height")) and _positive_number(data.get("width"))

    if has_dimensions:
        return ProbeResult(
            status="LIVE",
            confidence="strong",
            source="mode1_graph_public",
            reason="graph_profile_picture_dimensions",
            http_code=http_code,
            details={
                "imageUrl": image_url,
                "height": data.get("height"),
                "width": data.get("width"),
                "isSilhouette": is_silhouette,
            },
        )

    return ProbeResult(
        status="DIE",
        confidence="strong",
        source="mode1_graph_public",
        reason="graph_missing_picture_dimensions",
        http_code=http_code,
        details={
            "imageUrl": image_url,
            "height": data.get("height"),
            "width": data.get("width"),
            "isSilhouette": is_silhouette,
        },
    )


def _parse_json_response(response: requests.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _positive_number(value: Any) -> bool:
    try:
        return float(value or 0) > 0
    except (TypeError, ValueError):
        return False


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _is_transient_graph_error(code: int, message: str) -> bool:
    if code in {1, 2, 4, 17, 341}:
        return True
    return any(
        marker in message
        for marker in ("temporarily", "limit", "rate limit", "too many", "please reduce", "unknown error", "try again")
    )
