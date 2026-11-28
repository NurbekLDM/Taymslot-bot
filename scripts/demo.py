"""Sinov rejimi: haqiqiy Uzum va Telegram'siz butun tizimni ishga tushiradi (soxta Uzum, xabarlar yuborilmaydi).
    python scripts/demo.py      →  http://127.0.0.1:8099   (login: admin, parol: demo)
Ma'lumotlar vaqtinchalik papkada — haqiqiy bazaga tegmaydi."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({"UZUM_MODE": "fake", "TELEGRAM_MODE": "fake", "TELEGRAM_BOT_TOKEN": "", "ADMIN_PASSWORD": "demo", "PORT": os.getenv("PORT", "8099"),
                   "DATA_DIR": tempfile.mkdtemp(prefix="taymslot-demo-"), "DATABASE_URL": "", "UZUM_SELLER_TOKEN": "fake-token", "UZUM_MANAGER_PHONE": "+998 90 000 00 00"})

from datetime import datetime, timedelta  # noqa: E402

from app import db as D  # noqa: E402
from app import watcher as TW  # noqa: E402
from app.main import run  # noqa: E402

D.init_db()
with D.SessionLocal() as db:
    D.set_cfg(db, {"writesEnabled": True})
    ali = D.User(tg_id=1001, name="Ali Valiyev", username="ali", balance=130000, trial_used=True)
    vip = D.User(tg_id=1002, name="Admin belgilagan mijoz", is_unlimited=True)
    old = D.User(tg_id=1003, name="Balansi yo'q", balance=0, trial_used=True)
    db.add_all([ali, vip, old])
    db.flush()
    shop = D.Shop(user_id=ali.id, external_id="110414", name="Sinov do'koni", first_sync_done=True)
    db.add(shop)
    db.add(D.Payment(user_id=ali.id, kind="TOPUP", amount=150000, balance_after=150000, note="Click", actor="admin:admin"))
    db.add(D.Payment(user_id=ali.id, kind="CHARGE", amount=-20000, balance_after=130000, note="Surish: nakladnoy №1100010010001", actor="system"))
    db.commit()
    today = datetime.now(TW.TZ).date()
    TW.create_watch(db, ali, shop, "8002", today, today + timedelta(days=7), "00:00", "23:59", "BOOK", actor="Ali Valiyev", consent=True)
    TW.create_watch(db, ali, shop, "8006", today, today + timedelta(days=1), "00:00", "23:59", "WATCH", actor="Ali Valiyev")

run()
