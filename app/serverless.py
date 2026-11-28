"""Vercel (serverless) kirish nuqtalari: cron tick va Telegram webhook.
Doimiy jarayon yo'q, shuning uchun: kuzatuv — har daqiqada cron chaqiradigan /api/cron/tick ichida; bot — getUpdates o'rniga webhook."""
from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app import bot as BOT
from app import db as D
from app import tg as TG
from app import workers as WK
from app.config import settings

log = logging.getLogger("taymslot.serverless")
router = APIRouter()
COMMANDS = [{"command": "slot", "description": "Taymslotlar"}, {"command": "start", "description": "Boshlash"},
            {"command": "help", "description": "Yordam"}, {"command": "cancel", "description": "Bekor qilish"}]


@router.get("/api/cron/tick")
def cron_tick(request: Request):
    """Vercel Cron (yoki tashqi pinger) har daqiqada chaqiradi: `Authorization: Bearer <CRON_SECRET>`."""
    got = request.headers.get("authorization") or ""
    if not settings.cron_secret or not hmac.compare_digest(got.encode(), f"Bearer {settings.cron_secret}".encode()):
        raise HTTPException(401, "Ruxsat yo'q")
    if request.query_params.get("leg") == "2":                       # zanjirning ikkinchi bo'lagi: o'zimiz chaqirganmiz, davomi yo'q
        return WK.tick(settings.tick_chain_seconds)
    out = WK.tick(settings.tick_seconds)
    if settings.tick_chain_seconds > 0 and not out.get("busy"):
        out["chained"] = kick(_base(request) + "/api/cron/tick?leg=2")
    return out


def _base(request: Request | None) -> str:
    base = settings.public_url or (str(request.base_url).rstrip("/") if request is not None else "")
    if base and not base.startswith("http"):
        base = "https://" + base
    if settings.serverless and base.startswith("http://"):           # Vercel proksi ortida sxema http ko'rinishi mumkin
        base = "https://" + base[7:]
    return base


def kick(url: str) -> bool:
    """Ikkinchi bo'lakni ishga tushirish: so'rov yuboriladi, javob kutilmaydi (u o'zi alohida chaqiruv bo'lib ~30 s ishlaydi).
    Tashqi pinger javobni ~30 s kutadi, shuning uchun bitta uzun tick o'rniga ikkita ketma-ket bo'lak."""
    import httpx
    try:
        httpx.get(url, headers={"Authorization": f"Bearer {settings.cron_secret}"}, timeout=httpx.Timeout(3.0, connect=5.0))
    except httpx.ReadTimeout:
        return True                                                   # kutilgan holat: bo'lak ishlayapti
    except httpx.HTTPError as e:
        log.warning("zanjir ishga tushmadi: %s", type(e).__name__)
        return False
    return True


@router.post("/api/tg/webhook")
async def tg_webhook(request: Request):
    """Telegram update. Sarlavhadagi maxfiy belgi tekshiriladi; javob har doim 200 (aks holda Telegram qayta yuboradi)."""
    got = request.headers.get("x-telegram-bot-api-secret-token") or ""
    if not hmac.compare_digest(got.encode(), settings.webhook_secret.encode()):
        raise HTTPException(403, "Ruxsat yo'q")
    try:
        upd = await request.json()
    except ValueError:
        return {"ok": True}
    await run_in_threadpool(_handle, upd)
    return {"ok": True}


def _handle(upd: dict) -> None:
    BOT.handle_update(upd)
    try:
        with D.SessionLocal() as db:                 # yuboruvchi oqim yo'q: shu so'rov yaratgan xabarlar darhol ketadi
            BOT.dispatch(db, 20)
    except Exception:  # noqa: BLE001
        log.exception("webhook xabarlari yuborilmadi")


def webhook_url(request: Request | None = None) -> str:
    return _base(request) + "/api/tg/webhook"


def webhook_info() -> dict:
    if settings.telegram_mode != "live":
        return {"mode": settings.telegram_mode}
    try:
        i = TG.api().call("getWebhookInfo") or {}
        return {"mode": "live", "set": bool(i.get("url")), "ours": str(i.get("url") or "").endswith("/api/tg/webhook"),
                "pending": i.get("pending_update_count") or 0, "lastError": i.get("last_error_message")}
    except TG.TgError as e:
        return {"mode": "live", "error": e.description}


def webhook_set(request: Request) -> dict:
    url = webhook_url(request)
    if not url.startswith("https://"):
        raise ValueError("Webhook uchun HTTPS manzil kerak (PUBLIC_URL ni kiriting)")
    api = TG.api()
    api.call("setWebhook", url=url, secret_token=settings.webhook_secret, allowed_updates=["message", "callback_query", "my_chat_member"], max_connections=10)
    api.call("setMyCommands", commands=COMMANDS)
    return webhook_info()
