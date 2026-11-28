"""Ishga tushirish: `python -m app.main` — admin panel (FastAPI) + fon oqimlari (kuzatuvchi, sinxron, Telegram bot).
Vercel'da shu modulning `app` obyekti to'g'ridan-to'g'ri ishlatiladi: fon oqimlari yo'q, o'rniga /api/cron/tick va /api/tg/webhook."""
from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))      # Vercel bu faylni to'g'ridan-to'g'ri yuklasa ham `app` paketi topilsin

log = logging.getLogger("taymslot")
_VERCEL = bool(os.getenv("VERCEL"))


def _build() -> FastAPI:
    from app import admin, db, serverless, workers
    from app.config import DATA, settings

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.init_db()
        admin.admin_password()
        if settings.serverless:
            log.info("serverless rejim: fon oqimlari yo'q — /api/cron/tick va /api/tg/webhook")
        if not settings.admin_password:
            log.warning("ADMIN_PASSWORD berilmagan — parol %s faylida", DATA / "admin_password.txt")
        if settings.workers_enabled:
            workers.start()
        yield
        workers.stop.set()

    if settings.serverless:
        db.init_db()                                                  # Vercel lifespan'ni chaqirmasligi mumkin: jadvallar shu yerda yaratiladi
    a = FastAPI(title="Taymslot bot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    a.include_router(admin.router)
    a.include_router(serverless.router)

    @a.get("/healthz")
    def healthz():
        if not settings.serverless:
            return {"ok": True}
        with db.SessionLocal() as s:                                  # cron ishlayotganini tashqaridan ko'rish uchun: faqat vaqt, maxfiy narsa yo'q
            t = (getattr(s.get(db.Setting, "tick"), "value", None) or {})
        at = db.aware(datetime.fromisoformat(t["at"])) if t.get("at") else None
        return {"ok": True, "lastTickAt": t.get("at"), "lastTickAgoSeconds": int((db.now() - at).total_seconds()) if at else None, "loops": t.get("loops")}

    return a


class RestorePath:
    """Vercel rewrite funksiyaga har doim /api/index yo'lini beradi; asl yo'l vercel.json orqali `__path` so'rov parametrida keladi — shu yerda tiklanadi."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from urllib.parse import parse_qsl, urlencode
            qs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
            got = [v for k, v in qs if k == "__path"]
            if got:
                path = "/" + got[-1].lstrip("/")
                rest = urlencode([(k, v) for k, v in qs if k != "__path"])
                scope = dict(scope, path=path, raw_path=path.encode(), query_string=rest.encode("latin-1"))
        await self.inner(scope, receive, send)


if _VERCEL:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)             # httpx so'rov URL'ini (bot tokeni bilan) logga yozmasin
    try:
        app = _build()
    except Exception as e:  # noqa: BLE001 — bo'sh 500 o'rniga sababi ko'rinsin
        from app.boot import failed_app
        app = failed_app(e)
    app = RestorePath(app)
else:
    app = _build()


def run() -> None:
    import uvicorn

    from app.config import settings
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    run()
