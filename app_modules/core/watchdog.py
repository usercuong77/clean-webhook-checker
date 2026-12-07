from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests

from app_modules.core.config import get_config
from app_modules.features.cookie_status import get_cookie_status


_WATCHDOG_LOCK = threading.Lock()
_WATCHDOG_STOP_EVENT = threading.Event()
_WATCHDOG_THREAD: threading.Thread | None = None
_STATE: dict[str, Any] = {
    "unreachable_streak": 0,
    "missing_lastrun_streak": 0,
    "cron_alert_active": False,
    "last_cron_alert_at": 0.0,
    "last_cookie_check_at": 0.0,
    "last_cookie_alert_at": 0.0,
}


def watchdog_enabled() -> bool:
    raw = os.getenv("WATCHDOG_ENABLED", "0").strip().lower()
    return raw in {"1", "true", "yes", "on", "enabled"}


def reset_watchdog_state() -> None:
    with _WATCHDOG_LOCK:
        _STATE["unreachable_streak"] = 0
        _STATE["missing_lastrun_streak"] = 0
        _STATE["cron_alert_active"] = False
        _STATE["last_cron_alert_at"] = 0.0
        _STATE["last_cookie_check_at"] = 0.0
        _STATE["last_cookie_alert_at"] = 0.0


def schedule_watchdog() -> bool:
    """Start background watchdog thread ONLY when WATCHDOG_ENABLED=1 (default off)."""
    global _WATCHDOG_THREAD
    if not watchdog_enabled():
        return False
    with _WATCHDOG_LOCK:
        if _WATCHDOG_THREAD is not None and _WATCHDOG_THREAD.is_alive():
            return False
        _WATCHDOG_STOP_EVENT.clear()
        thread = threading.Thread(target=_watchdog_loop, name="independent-watchdog", daemon=True)
        _WATCHDOG_THREAD = thread
        thread.start()
        _log_watchdog(f"started interval_sec={int(_interval_seconds())}")
        return True


def stop_watchdog() -> None:
    """Stop background watchdog cleanly on ASGI shutdown."""
    global _WATCHDOG_THREAD
    _WATCHDOG_STOP_EVENT.set()
    with _WATCHDOG_LOCK:
        _WATCHDOG_THREAD = None


def _watchdog_loop() -> None:
    # Initial delay lets startup registration & cold boot settle before probing.
    if _WATCHDOG_STOP_EVENT.wait(min(_interval_seconds(), 30.0)):
        return
    while not _WATCHDOG_STOP_EVENT.is_set():
        try:
            run_watchdog_once()
        except Exception as exc:
            _log_watchdog(f"loop_error={type(exc).__name__}")
        if _WATCHDOG_STOP_EVENT.wait(_interval_seconds()):
            break


def run_watchdog_once(*, now_monotonic: float | None = None) -> dict[str, Any]:
    """Execute one read-only watchdog check (Worker cron liveness + periodic cookie health)."""
    now = time.monotonic() if now_monotonic is None else float(now_monotonic)
    cron_report = _check_worker_cron(now)
    cookie_report = _check_cookie_health(now)
    _log_watchdog(f"{_format_cron_summary(cron_report)} | {_format_cookie_summary(cookie_report)}")
    return {
        "ok": True,
        "cron": cron_report,
        "cookie": cookie_report,
    }


def _check_worker_cron(now: float) -> dict[str, Any]:
    status_url = _worker_watchdog_url()
    secret = _registration_secret()
    if not status_url or not secret:
        return {"checked": False, "reason": "missing_watchdog_url_or_secret"}

    reachable = False
    http_status: int | None = None
    payload: dict[str, Any] = {}
    error_reason = ""
    try:
        resp = requests.get(
            status_url,
            headers={
                "Accept": "application/json",
                "x-render-registration-secret": secret,
                "user-agent": "clean-webhook-checker/watchdog-1.0",
            },
            timeout=(3, _request_timeout()),
        )
        http_status = int(resp.status_code)
        if 200 <= resp.status_code < 300:
            data = resp.json()
            if isinstance(data, dict):
                payload = data
                reachable = True
            else:
                error_reason = "invalid_json"
        else:
            error_reason = f"http_{resp.status_code}"
    except (requests.RequestException, ValueError) as exc:
        error_reason = f"request_error:{type(exc).__name__}"

    if not reachable:
        with _WATCHDOG_LOCK:
            _STATE["missing_lastrun_streak"] = 0
            _STATE["unreachable_streak"] = int(_STATE["unreachable_streak"]) + 1
            streak = int(_STATE["unreachable_streak"])
            should_alert = streak >= 2 and _cooldown_elapsed(_STATE["last_cron_alert_at"], _cron_cooldown_sec(), now)
            if should_alert:
                _STATE["cron_alert_active"] = True
                _STATE["last_cron_alert_at"] = now
        if should_alert:
            sent = _send_admin_telegram(
                f"Worker khong phan hoi ({streak} lan lien tiep, ly do: {error_reason}).",
                kind="cron_stale",
            )
            return {"checked": True, "reachable": False, "statusCode": http_status, "alerted": sent, "reason": error_reason}
        return {"checked": True, "reachable": False, "statusCode": http_status, "alerted": False, "reason": error_reason}

    cron_enabled = _extract_cron_enabled(payload)
    age_sec = _extract_last_run_age_sec(payload)
    threshold = _stale_threshold_sec()

    if cron_enabled is False:
        with _WATCHDOG_LOCK:
            _STATE["unreachable_streak"] = 0
            _STATE["missing_lastrun_streak"] = 0
        return {"checked": True, "reachable": True, "statusCode": http_status, "cronEnabled": False, "alerted": False}

    if age_sec is None:
        with _WATCHDOG_LOCK:
            _STATE["unreachable_streak"] = 0
            _STATE["missing_lastrun_streak"] = int(_STATE["missing_lastrun_streak"]) + 1
            missing_streak = int(_STATE["missing_lastrun_streak"])
            should_alert = (
                missing_streak >= _missing_lastrun_threshold()
                and _cooldown_elapsed(_STATE["last_cron_alert_at"], _cron_cooldown_sec(), now)
            )
            if should_alert:
                _STATE["cron_alert_active"] = True
                _STATE["last_cron_alert_at"] = now
        if should_alert:
            sent = _send_admin_telegram(
                f"Worker thieu du lieu uidLastRun ({missing_streak} lan lien tiep).",
                kind="cron_stale",
            )
            return {"checked": True, "reachable": True, "statusCode": http_status, "missingLastRunStreak": missing_streak, "alerted": sent}
        return {"checked": True, "reachable": True, "statusCode": http_status, "missingLastRunStreak": missing_streak, "alerted": False}

    if age_sec > threshold:
        with _WATCHDOG_LOCK:
            _STATE["unreachable_streak"] = 0
            _STATE["missing_lastrun_streak"] = 0
            should_alert = _cooldown_elapsed(_STATE["last_cron_alert_at"], _cron_cooldown_sec(), now)
            if should_alert:
                _STATE["cron_alert_active"] = True
                _STATE["last_cron_alert_at"] = now
        if should_alert:
            sent = _send_admin_telegram(
                f"Cloudflare UID cron im lang {int(age_sec)}s (> {int(threshold)}s).",
                kind="cron_stale",
            )
            return {"checked": True, "reachable": True, "statusCode": http_status, "staleSec": age_sec, "alerted": sent}
        return {"checked": True, "reachable": True, "statusCode": http_status, "staleSec": age_sec, "alerted": False}

    # Recovered if previously alerting and cron ran recently (< 180s).
    with _WATCHDOG_LOCK:
        _STATE["unreachable_streak"] = 0
        _STATE["missing_lastrun_streak"] = 0
        was_alerting = bool(_STATE["cron_alert_active"])
        recovered = was_alerting and age_sec <= _recover_threshold_sec()
        if recovered:
            _STATE["cron_alert_active"] = False
            _STATE["last_cron_alert_at"] = 0.0
    if recovered:
        sent = _send_admin_telegram(
            f"RECOVERED: Cloudflare Worker & UID cron da hoat dong lai (age={int(age_sec)}s).",
            kind="cron_unreachable_recovered",
        )
        return {"checked": True, "reachable": True, "statusCode": http_status, "recovered": sent, "ageSec": age_sec}
    return {"checked": True, "reachable": True, "statusCode": http_status, "alerted": False, "ageSec": age_sec}


def _check_cookie_health(now: float) -> dict[str, Any]:
    with _WATCHDOG_LOCK:
        last_check = float(_STATE["last_cookie_check_at"])
        if last_check > 0 and (now - last_check) < _cookie_check_interval_sec():
            return {"checked": False, "reason": "interval_not_elapsed"}
        _STATE["last_cookie_check_at"] = now

    status = get_cookie_status()
    usable = int(status.get("usable") or 0)
    live = int(status.get("live") or 0)
    total = int(status.get("total") or 0)
    if total == 0:
        return {"checked": True, "total": 0, "live": 0, "alerted": False}

    if live <= 1:
        with _WATCHDOG_LOCK:
            should_alert = _cooldown_elapsed(_STATE["last_cookie_alert_at"], _cookie_cooldown_sec(), now)
            if should_alert:
                _STATE["last_cookie_alert_at"] = now
        if should_alert:
            sent = _send_admin_telegram(
                f"Cookie Facebook sap het/da chet: live={live}/{total} (usable={usable}). "
                "UID LIVE/DIE van chay binh thuong; can /addcookie som cho checktick/checkpost.",
                kind="cookie_low",
            )
            return {"checked": True, "total": total, "live": live, "alerted": sent}
    return {"checked": True, "total": total, "live": live, "alerted": False}


def _send_admin_telegram(text: str, *, kind: str = "other") -> bool:
    config = get_config()
    token = config.lead_telegram_bot_token or os.getenv("LEAD_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = config.lead_telegram_chat_id or os.getenv("LEAD_TELEGRAM_CHAT_ID", "").strip()
    clean_text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    safe_kind = kind if kind in {"cron_stale", "cron_unreachable_recovered", "cookie_low", "other"} else "other"
    if token and chat_id:
        prefix = "[WATCHDOG RECOVERED]" if safe_kind == "cron_unreachable_recovered" else "[WATCHDOG]"
        direct_text = (clean_text if clean_text.startswith("[") else f"{prefix} {clean_text}")[:500]
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": direct_text},
                timeout=10,
            )
            ok = 200 <= resp.status_code < 300 and bool((resp.json() or {}).get("ok"))
            _log_watchdog(f"alert channel=direct kind={safe_kind} status={resp.status_code} sent={ok}")
            return ok
        except (requests.RequestException, ValueError) as exc:
            _log_watchdog(f"alert channel=direct kind={safe_kind} status=err reason={type(exc).__name__} sent=False")
            return False

    alert_url = _worker_watchdog_alert_url()
    secret = _registration_secret()
    if not alert_url or not secret:
        _log_watchdog(f"alert channel=relay kind={safe_kind} status=skip reason=missing_config sent=False")
        return False
    # Worker already prepends [WATCHDOG], so strip any leading [WATCHDOG] / [WATCHDOG RECOVERED] prefix.
    relay_text = re.sub(r"^(?:\[WATCHDOG(?:\s+RECOVERED)?\]\s*)+", "", clean_text, flags=re.IGNORECASE).strip()[:500]
    try:
        resp = requests.post(
            alert_url,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "x-render-registration-secret": secret,
                "user-agent": "clean-webhook-checker/watchdog-1.0",
            },
            json={"kind": safe_kind, "text": relay_text},
            timeout=(3, _request_timeout()),
        )
        if not 200 <= resp.status_code < 300:
            _log_watchdog(f"alert channel=relay kind={safe_kind} status={resp.status_code} sent=False")
            return False
        data = resp.json()
        sent = bool(data.get("sent")) if isinstance(data, dict) and "sent" in data else True
        reason = _sanitize_log_token(data.get("reason") if isinstance(data, dict) else "ok") or ("ok" if sent else "false")
        _log_watchdog(f"alert channel=relay kind={safe_kind} status={resp.status_code} sent={sent} reason={reason}")
        return sent
    except (requests.RequestException, ValueError) as exc:
        _log_watchdog(f"alert channel=relay kind={safe_kind} status=err reason={type(exc).__name__} sent=False")
        return False


def _sanitize_log_token(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]+", "_", str(value or "")).strip("_")[:48]


def _format_cron_summary(report: dict[str, Any]) -> str:
    if not report.get("checked"):
        return f"cron checked=False reason={_sanitize_log_token(report.get('reason') or 'unknown')}"
    status = report.get("statusCode")
    status_str = str(status) if status is not None else "err"
    reachable = bool(report.get("reachable"))
    if not reachable:
        return (
            f"cron status={status_str} reachable=False alerted={bool(report.get('alerted'))} "
            f"reason={_sanitize_log_token(report.get('reason') or 'err')}"
        )
    if report.get("cronEnabled") is False:
        return f"cron status={status_str} reachable=True enabled=False"
    if "missingLastRunStreak" in report:
        return (
            f"cron status={status_str} reachable=True age=None "
            f"missing_streak={int(report['missingLastRunStreak'])} alerted={bool(report.get('alerted'))}"
        )
    if "staleSec" in report:
        return (
            f"cron status={status_str} reachable=True stale_sec={int(report['staleSec'])} "
            f"alerted={bool(report.get('alerted'))}"
        )
    age_val = report.get("ageSec")
    age_str = str(int(age_val)) if isinstance(age_val, (int, float)) else "unknown"
    return (
        f"cron status={status_str} reachable=True age_sec={age_str} "
        f"recovered={bool(report.get('recovered'))}"
    )


def _format_cookie_summary(report: dict[str, Any]) -> str:
    if not report.get("checked"):
        return f"cookie checked=False reason={_sanitize_log_token(report.get('reason') or 'skip')}"
    return (
        f"cookie live={int(report.get('live') or 0)}/{int(report.get('total') or 0)} "
        f"alerted={bool(report.get('alerted'))}"
    )


def _log_watchdog(message: str) -> None:
    try:
        print(f"[watchdog] {message}", flush=True)
    except Exception:
        pass


def _worker_watchdog_url() -> str:
    explicit = os.getenv("WATCHDOG_STATUS_URL", "").strip()
    if explicit:
        return explicit
    return _worker_origin_url(os.getenv("WATCHDOG_STATUS_PATH", "/internal/watchdog-status"))


def _worker_watchdog_alert_url() -> str:
    explicit = os.getenv("WATCHDOG_ALERT_URL", "").strip()
    if explicit:
        return explicit
    status_explicit = os.getenv("WATCHDOG_STATUS_URL", "").strip()
    if status_explicit:
        parsed = urlparse(status_explicit)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            path = os.getenv("WATCHDOG_ALERT_PATH", "/internal/watchdog-alert").strip() or "/internal/watchdog-alert"
            if not path.startswith("/"):
                path = "/" + path
            return f"{parsed.scheme}://{parsed.netloc}{path}"
    return _worker_origin_url(os.getenv("WATCHDOG_ALERT_PATH", "/internal/watchdog-alert"))


def _worker_origin_url(default_path: str) -> str:
    register_url = _first_env("CLOUDFLARE_RENDER_REGISTER_URL", "RENDER_REGISTRATION_URL")
    if not register_url:
        return ""
    parsed = urlparse(register_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    path = (default_path or "/").strip() or "/"
    if not path.startswith("/"):
        path = "/" + path
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def _extract_cron_enabled(payload: dict[str, Any]) -> bool | None:
    cron_health = payload.get("cronHealth") if isinstance(payload.get("cronHealth"), dict) else payload
    for key in ("uidCronEnabled", "cronEnabled"):
        if key in cron_health:
            return bool(cron_health[key])
    return None


def _extract_last_run_age_sec(payload: dict[str, Any]) -> float | None:
    cron_health = payload.get("cronHealth") if isinstance(payload.get("cronHealth"), dict) else payload
    for key in ("uidLastRunAgeSec", "lastRunAgeSec"):
        val = cron_health.get(key)
        if isinstance(val, (int, float)):
            return max(0.0, float(val))
    raw_iso = str(cron_health.get("uidLastRunAt") or cron_health.get("lastRunAt") or "").strip()
    if raw_iso:
        try:
            dt = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
            return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds())
        except ValueError:
            return None
    return None


def _cooldown_elapsed(last_at: float, cooldown_sec: float, now: float) -> bool:
    return last_at <= 0 or (now - last_at) >= cooldown_sec


def _interval_seconds() -> float:
    return _bounded_float("WATCHDOG_INTERVAL_SEC", 180.0, 30.0, 900.0)


def _stale_threshold_sec() -> float:
    return _bounded_float("WATCHDOG_CRON_STALE_SEC", 600.0, 120.0, 3600.0)


def _recover_threshold_sec() -> float:
    return _bounded_float("WATCHDOG_CRON_RECOVER_SEC", 180.0, 30.0, 600.0)


def _missing_lastrun_threshold() -> int:
    try:
        return max(1, min(int(os.getenv("WATCHDOG_MISSING_LASTRUN_THRESHOLD", "3")), 20))
    except ValueError:
        return 3


def _cron_cooldown_sec() -> float:
    return _bounded_float("WATCHDOG_ALERT_COOLDOWN_SEC", 3600.0, 60.0, 86400.0)


def _cookie_check_interval_sec() -> float:
    return _bounded_float("WATCHDOG_COOKIE_CHECK_INTERVAL_SEC", 21600.0, 60.0, 86400.0)


def _cookie_cooldown_sec() -> float:
    return _bounded_float("WATCHDOG_COOKIE_COOLDOWN_SEC", 86400.0, 60.0, 604800.0)


def _request_timeout() -> float:
    return _bounded_float("WATCHDOG_REQUEST_TIMEOUT_SEC", 8.0, 2.0, 20.0)


def _bounded_float(key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        val = float(os.getenv(key, "") or default)
    except ValueError:
        val = default
    return max(minimum, min(val, maximum))


def _registration_secret() -> str:
    return _first_env("RENDER_REGISTRATION_SECRET", "CLOUDFLARE_RENDER_REGISTRATION_SECRET")


def _first_env(*keys: str) -> str:
    for key in keys:
        value = os.getenv(key, "").strip()
        if value:
            return value
    return ""
