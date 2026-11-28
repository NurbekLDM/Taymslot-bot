"""Vercel kirish nuqtasi: hamma so'rovlar (vercel.json rewrite) shu FastAPI ilovaga keladi. Ilova app/main.py da quriladi."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("VERCEL", "1")

from app.main import app  # noqa: E402,F401
