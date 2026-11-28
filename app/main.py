"""Ishga tushirish: `python -m app.main` — admin panel (FastAPI) + fon oqimlari (kuzatuvchi, sinxron, Telegram bot)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import admin, db, serverless, workers
from app.config import DATA, settings

log = logging.getLogger("taymslot")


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


app = FastAPI(title="Taymslot bot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.include_router(admin.router)
app.include_router(serverless.router)


@app.get("/healthz")
def healthz():
    return {"ok": True}


def run() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)          # httpx so'rov URL'ini (bot tokeni bilan) logga yozmasin
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    run()
