"""Sozlamalar: hammasi .env / muhit o'zgaruvchilaridan. Maxfiy qiymatlar hech qachon logga chiqmaydi."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def _bool(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


# Vercel (serverless): doimiy jarayon va doimiy disk yo'q — fon oqimlari o'rniga cron tick + Telegram webhook, baza faqat PostgreSQL.
SERVERLESS = bool(os.getenv("VERCEL")) or _bool("SERVERLESS")
DATA = Path(os.getenv("DATA_DIR") or ("/tmp/taymslot" if SERVERLESS else ROOT / "data"))


def _need(name: str) -> RuntimeError:
    return RuntimeError(f"{name} muhit o'zgaruvchisi berilmagan — Vercel'da majburiy (Project → Settings → Environment Variables)")


def _db_url() -> str:
    v = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or ""
    for pre in ("postgres://", "postgresql://"):                      # Neon / Vercel Postgres bergan manzil → psycopg 3 drayveri
        if v.startswith(pre):
            v = "postgresql+psycopg://" + v[len(pre):]
    if not v and SERVERLESS:
        raise _need("DATABASE_URL")
    return v or f"sqlite:///{(DATA / 'taymslot.db').as_posix()}"


def _secret() -> str:
    """APP_SECRET: tugma imzosi, admin cookie va Uzum tokenini shifrlash kaliti. Berilmagan bo'lsa bir marta yaratilib, data/secret.key da saqlanadi."""
    v = os.getenv("APP_SECRET")
    if v and len(v) >= 32:
        return v
    if SERVERLESS:                                                    # /tmp har nusxada boshqa: kalit fayli ishlamaydi
        raise _need("APP_SECRET (kamida 32 belgi)")
    DATA.mkdir(parents=True, exist_ok=True)
    f = DATA / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


class Settings:
    def __init__(self) -> None:
        self.serverless = SERVERLESS
        self.database_url = _db_url()
        self.app_secret = _secret()
        self.cron_secret = os.getenv("CRON_SECRET", "")                                                # Vercel Cron shu qiymatni Authorization: Bearer bilan yuboradi
        self.tick_seconds = max(5, min(280, int(os.getenv("TICK_SECONDS", "25"))))                     # bitta cron chaqiruvi shuncha vaqt ishlaydi
        # Zanjir: tashqi pinger chaqirgan tick tugagach, o'zi ikkinchi bo'lakni ishga tushiradi — daqiqaning qolgan qismi ham tekshiriladi (0 = o'chiq)
        self.tick_chain_seconds = max(0, min(280, int(os.getenv("TICK_CHAIN_SECONDS", "30"))))
        self.public_url = (os.getenv("PUBLIC_URL") or os.getenv("VERCEL_PROJECT_PRODUCTION_URL") or "").strip().rstrip("/")
        self.webhook_secret = hmac.new(self.app_secret.encode(), b"tg-webhook", hashlib.sha256).hexdigest()[:48]
        # Telegram
        self.telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.telegram_mode = os.getenv("TELEGRAM_MODE", "live" if self.telegram_bot_token else "off")   # live | fake | off
        self.admin_telegram_ids = {int(x) for x in os.getenv("ADMIN_TELEGRAM_IDS", "").replace(" ", "").split(",") if x.isdigit()}
        # Admin panel
        self.admin_login = os.getenv("ADMIN_LOGIN", "admin")
        self.admin_password = os.getenv("ADMIN_PASSWORD", "")
        if SERVERLESS and not self.admin_password:
            raise _need("ADMIN_PASSWORD")
        self.host = os.getenv("HOST", "127.0.0.1")
        self.port = int(os.getenv("PORT", "8080"))
        # Uzum
        self.uzum_mode = os.getenv("UZUM_MODE", "live")                                                # live | fake
        self.uzum_seller_api_base = os.getenv("UZUM_SELLER_API_BASE", "https://api-seller.uzum.uz").rstrip("/")
        self.uzum_auth_url = os.getenv("UZUM_AUTH_URL", "https://api-seller.uzum.uz/api/oauth/token")
        self.uzum_auth_basic = os.getenv("UZUM_AUTH_BASIC") or "b2b-front:clientSecret"
        self.uzum_seller_token = os.getenv("UZUM_SELLER_TOKEN", "")
        self.uzum_timeout = float(os.getenv("UZUM_TIMEOUT", "20"))
        self.uzum_writes_enabled = _bool("UZUM_WRITES_ENABLED", False)                                 # standart o'chiq; admin panelda yoqiladi
        self.manager_phone = os.getenv("UZUM_MANAGER_PHONE", "")
        self.workers_enabled = _bool("WORKERS_ENABLED", True) and not SERVERLESS


settings = Settings()
