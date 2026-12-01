import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="taymslot-test-")
os.environ.update({"DATA_DIR": _tmp, "DATABASE_URL": f"sqlite:///{_tmp}/test.db".replace("\\", "/"), "UZUM_MODE": "fake", "TELEGRAM_MODE": "fake",
                   "TELEGRAM_BOT_TOKEN": "", "APP_SECRET": "test-secret-test-secret-test-secret-0123456789", "ADMIN_PASSWORD": "admin-pass",
                   "WORKERS_ENABLED": "false", "UZUM_SELLER_TOKEN": "fake-token", "ADMIN_TELEGRAM_IDS": "", "UZUM_WRITES_ENABLED": "false"})

from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402

from app import db as D  # noqa: E402
from app import tg as TG  # noqa: E402
from app import uzum as U  # noqa: E402
from app import watcher as TW  # noqa: E402
from app.fake_uzum import FakeUzum  # noqa: E402


@pytest.fixture()
def env():
    D.Base.metadata.drop_all(D.engine)
    D.init_db()
    fake, tg = FakeUzum(), TG.FakeTelegram()
    U.set_transport(fake)
    TG.set_api(tg)
    TW._slow["f"] = 1.0
    TW.SLOT_CACHE_SECONDS = 0                                          # testlar har tekshiruvda soxta Uzum'ni ko'rsin
    TW._slot_cache.clear()
    TW._refused.clear()
    TW._turn.clear()
    U._seen_by.clear()
    U._revived.clear()
    db = D.SessionLocal()
    user = D.User(tg_id=1001, name="Ali", lang="uz", balance=1_000_000, sub_until=D.now() + timedelta(days=30), trial_used=True)
    db.add(user)
    db.flush()
    shop = D.Shop(user_id=user.id, external_id="110414", name="Sinov do'koni", first_sync_done=True)
    db.add(shop)
    db.commit()

    class Env:
        pass
    e = Env()
    e.db, e.fake, e.tg, e.user, e.shop = db, fake, tg, user, shop
    yield e
    db.close()
