"""Vercel kirish nuqtasi: hamma so'rovlar (vercel.json rewrite) shu FastAPI ilovaga keladi.
Ishga tushishda xato bo'lsa (masalan, muhit o'zgaruvchisi yetishmasa), bo'sh 500 o'rniga sababi ko'rsatiladi."""
import logging
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SERVERLESS", "1")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)        # httpx so'rov URL'ini (bot tokeni bilan) logga yozmasin

try:
    from app import db

    db.init_db()                                             # jadvallar (takror chaqirilsa zarari yo'q)

    from app.main import app
except Exception as e:  # noqa: BLE001
    logging.getLogger("taymslot").exception("ishga tushmadi")
    # Maxfiy qiymat chiqmasin: manzil ichidagi login:parol va uzun belgilar ketma-ketligi yashiriladi
    _msg = re.sub(r"://[^@\s/]+@", "://***@", f"{type(e).__name__}: {e}")
    _msg = re.sub(r"[A-Za-z0-9_\-]{32,}", "***", _msg)[:600]

    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    def _failed(path: str):
        return PlainTextResponse("Taymslot bot ishga tushmadi.\n\n" + _msg + "\n\nTuzatgach Vercel'da qayta deploy qiling.", status_code=500)
