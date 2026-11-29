"""Bazani bir joydan boshqasiga ko'chirish (masalan Neon Postgres -> serverdagi SQLite).

    python scripts/copy_db.py <manba URL | env:NOM> <manzil URL>

Manba faqat o'qiladi. Manzil bo'sh bo'lishi shart (jadvallar yaratiladi). Bot to'xtatilgan holda ishlating.
Maxfiy URL'ni buyruq qatoriga yozmaslik uchun `env:DATABASE_URL` ko'rinishida muhit o'zgaruvchisi nomini bering."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["WORKERS_ENABLED"] = "false"

from sqlalchemy import func, insert, select  # noqa: E402

from app import db as D  # noqa: E402

SKIP = {"leases"}                                                     # vaqtinchalik qulflar ko'chirilmaydi


def _url(v: str) -> str:
    if v.startswith("env:"):
        v = os.environ[v[4:]]
    for pre in ("postgres://", "postgresql://"):
        if v.startswith(pre):
            v = "postgresql+psycopg://" + v[len(pre):]
    return v


def _fix(v):
    """Vaqtlar UTC, vaqt zonasisiz saqlanadi (kod o'qiganda UTC deb oladi)."""
    return v.astimezone(timezone.utc).replace(tzinfo=None) if isinstance(v, datetime) and v.tzinfo is not None else v


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    src, dst = D.make_engine(_url(sys.argv[1])), D.make_engine(_url(sys.argv[2]))
    meta = D.Base.metadata
    meta.create_all(dst)
    with src.connect() as s, dst.begin() as d:
        for t in meta.sorted_tables:
            if d.scalar(select(func.count()).select_from(t)):
                print(f"TO'XTADI: manzildagi «{t.name}» jadvali bo'sh emas")
                return 1
        for t in meta.sorted_tables:
            if t.name in SKIP:
                continue
            rows = [{k: _fix(v) for k, v in r._mapping.items()} for r in s.execute(select(t))]
            if rows:
                d.execute(insert(t), rows)
            print(f"{t.name}: {len(rows)}")
    with src.connect() as s, dst.connect() as d:                       # tekshiruv: qatorlar soni bir xil
        bad = [t.name for t in meta.sorted_tables if t.name not in SKIP
               and s.scalar(select(func.count()).select_from(t)) != d.scalar(select(func.count()).select_from(t))]
    print("XATO: soni mos kelmadi: " + ", ".join(bad) if bad else "OK: hamma jadvallar ko'chirildi")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
