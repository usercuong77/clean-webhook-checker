from contextlib import asynccontextmanager
import hmac
import html
import os

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse

from app_modules.api.controller import (
    CheckRequest,
    LatestPostRequest,
    RealtimeBulkRequest,
    UidResolveFastRequest,
    VipLikeOrderRequest,
    check_input,
    check_name_input,
    checkpost_direct_input,
    check_tick_input,
    check_tick_v2_input,
    cookie_reload_input,
    cookie_status_input,
    health_payload,
    latest_post_input,
    realtime_check_bulk,
    uid_resolve_fast_input,
    viplike_order_input,
    viplike_packages_input,
)
from app_modules.checkers.probes.mode1_graph_public import reset_mode1_http_client
from app_modules.core.config import get_config
from app_modules.core.render_registration import schedule_render_registration, stop_render_registration
from app_modules.core.render_scheduler import schedule_gateway_cron
from app_modules.core.watchdog import schedule_watchdog, stop_watchdog
from app_modules.features.profile_tick_fast import shutdown_profile_tick_fast_executor
from app_modules.telegram.telegram_relay import relay_status, relay_telegram_webhook


@asynccontextmanager
async def lifespan(_app: FastAPI):
    schedule_render_registration()
    schedule_gateway_cron()
    schedule_watchdog()
    try:
        yield
    finally:
        stop_render_registration()
        stop_watchdog()
        reset_mode1_http_client()
        shutdown_profile_tick_fast_executor()


app = FastAPI(
    title="Clean Webhook Checker",
    version="step16-clean-webhook-checker-local",
    lifespan=lifespan,
)

_default_origins = [
    "https://lamquoccuong.com",
    "https://www.lamquoccuong.com",
    "https://edit.lamquoccuong.com",
    "https://mxh.lamquoccuong.com",
    "https://nuoitoi.lamquoccuong.com",
    "http://localhost:3000",
]
_allowed_origins = list(dict.fromkeys(
    _default_origins
    + [
        origin.strip()
        for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ]
))
_allowed_headers = [
    header.strip()
    for header in os.getenv(
        "CORS_ALLOW_HEADERS",
        "Content-Type,Authorization,X-API-Key",
    ).split(",")
    if header.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=_allowed_headers,
)


class LeadMessageRequest(BaseModel):
    source: str = Field(default="lamquoccuong.com", max_length=120)
    formId: str = Field(default="", max_length=120)
    name: str = Field(default="Người gửi ẩn danh", max_length=120)
    phone: str = Field(default="", max_length=200)
    email: str = Field(default="", max_length=200)
    service: str = Field(default="", max_length=200)
    urgency: str = Field(default="", max_length=200)
    budget: str = Field(default="", max_length=200)
    callbackTime: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=2500)
    message: str = Field(default="", max_length=2500)


# Startup/shutdown lifecycle is handled by the FastAPI lifespan context manager above.


def require_api_key(x_api_key: str | None) -> None:
    config = get_config()
    if not config.api_key:
        if config.require_api_key:
            raise HTTPException(status_code=503, detail="api_key_not_configured")
        return
    if not hmac.compare_digest(config.api_key.encode("utf-8"), str(x_api_key or "").encode("utf-8")):
        raise HTTPException(status_code=401, detail="invalid_api_key")


@app.get("/health")
def health() -> dict:
    return health_payload()


@app.get("/")
def root() -> dict:
    payload = health_payload()
    payload.update(
        {
            "architecture": "clean_combined_render_service",
            "features": [
                "/webhook/telegram",
                "/webhook/lead",
                "/check",
                "/checktick",
                "/latest-post",
                "/checkpost",
                "/cookies/status",
                "/cookies/reload",
                "/uid-resolve-fast",
                "/realtime/check-bulk",
                "/viplike/packages",
                "/viplike/order",
            ],
        }
    )
    payload.update(relay_status())
    return payload


@app.post("/check")
def check(req: CheckRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return check_input(req)


@app.post("/uid-resolve-fast")
@app.post("/uid-resolve-fast/")
async def uid_resolve_fast(req: UidResolveFastRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return await uid_resolve_fast_input(req)


@app.post("/checkname")
@app.post("/check-name")
def check_name(req: CheckRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return check_name_input(req)


@app.post("/checktick")
@app.post("/check-tick")
def check_tick(req: CheckRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return check_tick_input(req)


@app.post("/checktick-v2")
@app.post("/check-tick-v2")
def check_tick_v2(req: CheckRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return check_tick_v2_input(req)


@app.get("/cookies/status")
@app.get("/cookies/status/")
def cookies_status(x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return cookie_status_input()


@app.post("/cookies/reload")
@app.post("/cookies/reload/")
def cookies_reload(x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return cookie_reload_input()


@app.post("/latest-post")
@app.post("/latest-post/")
def latest_post(req: LatestPostRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return latest_post_input(req)


@app.post("/checkpost")
@app.post("/checkpost/")
def check_post(req: LatestPostRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return checkpost_direct_input(req)


@app.post("/realtime/check-bulk")
@app.post("/realtime/check-bulk/")
def realtime_bulk(req: RealtimeBulkRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return realtime_check_bulk(req)


@app.get("/viplike/packages")
@app.get("/viplike/packages/")
def viplike_packages(
    refresh: bool = False,
    includeRaw: bool = False,
    x_api_key: str | None = Header(default=None),
) -> dict:
    require_api_key(x_api_key)
    return viplike_packages_input(refresh=refresh, include_raw=includeRaw)


@app.post("/viplike/order")
@app.post("/viplike/order/")
def viplike_order(req: VipLikeOrderRequest, x_api_key: str | None = Header(default=None)) -> dict:
    require_api_key(x_api_key)
    return viplike_order_input(req)


@app.post("/webhook/telegram")
async def webhook_telegram(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    body = await request.body()
    content_type = request.headers.get("content-type", "application/json")
    background_tasks.add_task(relay_telegram_webhook, body or b"{}", content_type)
    return JSONResponse({"ok": True, "queued": True}, status_code=200)


@app.post("/webhook/lead")
async def webhook_lead(lead: LeadMessageRequest) -> dict:
    config = get_config()
    if not config.lead_telegram_bot_token or not config.lead_telegram_chat_id:
        raise HTTPException(status_code=503, detail="lead_telegram_not_configured")

    name = lead.name.strip() or "Người gửi ẩn danh"
    note = lead.note.strip() or lead.message.strip()
    service = lead.service.strip()
    if not note and not service:
        raise HTTPException(status_code=422, detail="message_or_service_required")

    lines = [
        "TIN NHAN MOI",
        f"Ho ten: {html.escape(name)}",
        f"Lien he: {html.escape(lead.phone.strip() or lead.email.strip() or 'Khong cung cap')}",
    ]
    for label, value in (
        ("Dich vu", service),
        ("Do uu tien", lead.urgency.strip()),
        ("Ngan sach", lead.budget.strip()),
        ("Gio lien he", lead.callbackTime.strip()),
    ):
        if value:
            lines.append(f"{label}: {html.escape(value)}")
    if note:
        lines.append(f"Loi nhan: {html.escape(note)}")
    lines.append(f"Nguon: {html.escape(lead.source.strip())}")
    text = "\n".join(lines)
    url = f"https://api.telegram.org/bot{config.lead_telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json={
                    "chat_id": config.lead_telegram_chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                },
            )
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="telegram_delivery_failed") from exc

    if not result.get("ok"):
        raise HTTPException(status_code=502, detail="telegram_delivery_failed")
    return {"ok": True, "delivered": True}
