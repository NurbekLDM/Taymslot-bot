"""Vercel kirish nuqtasi: hamma so'rovlar (vercel.json rewrite) shu FastAPI ilovaga keladi."""
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SERVERLESS", "1")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)        # httpx so'rov URL'ini (bot tokeni bilan) logga yozmasin

from app import db  # noqa: E402

db.init_db()                                                 # jadval va boshlang'ich tariflar (takror chaqirilsa zarari yo'q)

from app.main import app  # noqa: E402,F401
