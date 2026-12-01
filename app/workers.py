"""Fon oqimlari: tezkor tekshiruv sikli (har 1 s), nakladnoylar sinxroni, Uzum sessiyasini yangilash, Telegram polling va xabar yuboruvchi."""
from __future__ import annotations

import logging
import secrets
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from app import accounts as AC
from app import auto as AU
from app import billing as BL
from app import db as D
from app import uzum as U
from app import watcher as TW

log = logging.getLogger("taymslot.workers")
stop = threading.Event()
state = {"fast_at": None, "sync_at": None, "checked": 0}
LANE_MAX = 20
FAST_PAUSE = 0.1                                                  # muddati kelgan kuzatuv ko'pi bilan shuncha kutadi (doimiy jarayon; baza mahalliy bo'lsa arzon)


def fast_once(db, c: dict, until: float | None = None) -> None:
    """Muddati kelgan kuzatuvlar, eng oldin muddati kelgani birinchi. Bitta umumiy sessiya — bitta lane; pacer so'rovlar oralig'ini saqlaydi."""
    state["fast_at"] = D.now()
    if not c.get("enabled", True) or TW.rate_blocked(db, D.now()):   # 429 dan keyingi pauza: Uzum'ga hech narsa yuborilmaydi
        return
    U.pacer.configure(gap_ms=c.get("fboSessionGapMs"), max_rps=c.get("fboMaxRps"))
    c = {**c, "_lanes": TW.lanes(db)}                                 # tekshiruv oralig'i yo'laklar soniga moslashadi: Uzum limitidan (≈1 so'rov/s) oshilmaydi
    done: set[int] = set()
    for due in TW.due_ids(db, D.now(), LANE_MAX):
        if stop.is_set() or (until is not None and time.monotonic() > until):
            break
        if due in done:
            continue
        wid = TW.leader(db, due)                                      # guruh nomidan navbat bilan har a'zoning nakladnoyi so'raydi
        if wid in done:
            wid = due
        done.add(wid)
        if TW.check_one(db, wid, c) is None:
            continue
        state["checked"] += 1
        for sid in TW.siblings(db, wid):                              # sheriklar shu javobdan, qo'shimcha so'rovsiz
            if sid not in done:
                done.add(sid)
                if TW.check_one(db, sid, c) is not None:
                    state["checked"] += 1
    TW.rate_sync(db)


def sync_once(db, c: dict, until: float | None = None) -> None:
    """Har do'kon invoiceSyncSeconds da bir marta: yangi nakladnoylar → avto-kuzatuv yoki Telegram savoli. Sessiya ham shu yerda yangilanadi."""
    state["sync_at"] = D.now()
    U.refresh_due(db)
    if not c.get("enabled", True) or not U.usable(db) or TW.rate_blocked(db, D.now()):
        return
    every = timedelta(seconds=max(30, int(c.get("invoiceSyncSeconds") or 120)))
    now = D.now()
    shops = list(db.scalars(select(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None)).order_by(D.Shop.synced_at.is_(None).desc(), D.Shop.synced_at)))
    seen: dict[int, set[str]] = {}
    ids = U.usable(db)
    if len(ids) > 1 and time.monotonic() - state.get("seen_at", 0) > 60:   # qaysi akkaunt qaysi do'konni ko'radi: ikkalasi ko'rsa — navbat bilan so'raladi
        state["seen_at"] = time.monotonic()
        for sid in ids:
            try:
                seen[sid] = {s["id"] for s in U.list_shops(db, sid)}
                U.note_seen(sid, seen[sid])
            except Exception as e:  # noqa: BLE001
                log.warning("akkaunt %s do'konlari o'qilmadi: %s", sid, getattr(e, "message", e))
    for shop in shops:
        if stop.is_set() or (until is not None and time.monotonic() > until):
            break
        if shop.synced_at is not None and now - D.aware(shop.synced_at) < every:
            continue
        if BL.limits(db, db.get(D.User, shop.user_id)) is None:
            continue
        try:
            if shop.move_to:                                          # sotuvchi yangi raqamni menejer qildimi?
                AC.settle(db, shop, seen)
            AU.sync_shop(db, shop)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            kind, msg = TW.classify(e)
            shop.synced_at, shop.sync_error = D.now(), f"{kind}: {msg}"[:300]
            db.commit()
            if kind in ("auth", "cabinet", "rate"):       # sessiya o'lgan yoki limit: qolgan do'konlar keyingi o'tishda
                break


def fast_loop() -> None:
    U.pacer.background(True)                                          # foydalanuvchi tugmasi fon tekshiruvidan oldin o'tadi
    while not stop.wait(FAST_PAUSE):
        try:
            with D.SessionLocal() as db:
                fast_once(db, D.cfg(db))
        except Exception:  # noqa: BLE001
            log.exception("tezkor sikl xatosi")
            time.sleep(2)


def sync_loop() -> None:
    U.pacer.background(True)
    while not stop.wait(5.0):
        try:
            with D.SessionLocal() as db:
                sync_once(db, D.cfg(db))
        except Exception:  # noqa: BLE001
            log.exception("sinxron sikli xatosi")
            time.sleep(5)


def tick(seconds: float, pause: float = 1.0) -> dict:
    """Serverless (Vercel Cron) uchun: fon oqimlari o'rniga bitta chaqiruv `seconds` davomida kuzatuv → sinxron → xabar yuborishni aylantiradi.
    Ijara qulfi: oldingi tick hali ishlayotgan bo'lsa, yangisi hech narsa qilmay qaytadi (Uzum'ga ikki barobar so'rov ketmaydi)."""
    from app import bot as BOT
    owner, until, loops, sent, before = secrets.token_hex(8), time.monotonic() + seconds, 0, 0, state["checked"]
    with D.SessionLocal() as db:
        if not D.lease_take(db, "tick", owner, seconds + 20):
            return {"ok": True, "busy": True}
        try:
            BOT.remind_expiring(db)
            TW.rate_load(db)                                          # oldingi chaqiruvlarda to'plangan sekinlashuv
            while True:
                loops += 1
                try:
                    c = D.cfg(db)
                    fast_once(db, c, until)
                    sync_once(db, c, until)
                    TW.wake.clear()
                    sent += BOT.dispatch(db)
                except Exception:  # noqa: BLE001
                    db.rollback()
                    log.exception("tick xatosi")
                if time.monotonic() + pause >= until:
                    break
                time.sleep(pause)
        finally:
            db.rollback()
            try:                                                      # admin panel boshqa nusxada ochiladi: oxirgi tick bazadan ko'rinadi
                row = db.get(D.Setting, "tick") or D.Setting(key="tick", value={})
                row.value = {"at": D.iso(D.now()), "loops": loops, "total": int((row.value or {}).get("total") or 0) + state["checked"] - before}
                db.add(row)
                TW.rate_save(db)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
            D.lease_drop(db, "tick", owner)
    return {"ok": True, "loops": loops, "checked": state["checked"] - before, "sent": sent}


def start() -> list[threading.Thread]:
    from app import bot as BOT
    threads = [threading.Thread(target=fast_loop, name="timeslot-fast", daemon=True),
               threading.Thread(target=sync_loop, name="invoice-sync", daemon=True),
               threading.Thread(target=BOT.sender_loop, args=(stop,), name="tg-sender", daemon=True),
               threading.Thread(target=BOT.polling_loop, args=(stop,), name="tg-polling", daemon=True)]
    for t in threads:
        t.start()
    return threads
