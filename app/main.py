"""Ishga tushirish: `python -m app.main` — admin panel (FastAPI) + fon oqimlari (kuzatuvchi, sinxron, Telegram bot).
Vercel'da shu modulning `app` obyekti to'g'ridan-to'g'ri ishlatiladi: fon oqimlari yo'q, o'rniga /api/cron/tick va /api/tg/webhook."""
from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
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
        return {"ok": True}

    if _VERCEL and os.getenv("ROUTE_DEBUG", "1") == "1":              # vaqtinchalik: Vercel ilovaga qaysi yo'lni berayotganini ko'rish
        from starlette.exceptions import HTTPException as SHE
        from starlette.responses import JSONResponse

        @a.exception_handler(SHE)
        async def _dbg(request, exc):
            if exc.status_code != 404:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            h = {k: v for k, v in request.headers.items() if any(x in k for x in ("path", "uri", "url", "matched", "original", "invoke"))}
            return JSONResponse({"detail": "Not Found", "path": request.scope.get("path"), "root_path": request.scope.get("root_path"),
                                 "headers": sorted(request.headers.keys()), "hint": h}, status_code=404)

    return a


if _VERCEL:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)             # httpx so'rov URL'ini (bot tokeni bilan) logga yozmasin
    try:
        app = _build()
    except Exception as e:  # noqa: BLE001 — bo'sh 500 o'rniga sababi ko'rinsin
        from app.boot import failed_app
        app = failed_app(e)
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
