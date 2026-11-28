"""Ishga tushish xatosi uchun zaxira ilova: bo'sh 500 o'rniga sababi ko'rsatiladi (masalan, Vercel'da muhit o'zgaruvchisi yetishmasa).
Bu modul sozlamalarni import qilmaydi — sozlamalar xato bergan holatda ham ishlashi kerak."""
from __future__ import annotations

import logging
import re


def failed_app(e: BaseException):
    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse

    logging.getLogger("taymslot").error("ishga tushmadi: %s: %s", type(e).__name__, e)
    # Maxfiy qiymat chiqmasin: manzil ichidagi login:parol va uzun belgilar ketma-ketligi yashiriladi
    msg = re.sub(r"://[^@\s/]+@", "://***@", f"{type(e).__name__}: {e}")
    msg = re.sub(r"[A-Za-z0-9_\-]{32,}", "***", msg)[:600]
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    def _failed(path: str):
        return PlainTextResponse("Taymslot bot ishga tushmadi.\n\n" + msg + "\n\nTuzatgach Vercel'da qayta deploy qiling.", status_code=500)

    return app
