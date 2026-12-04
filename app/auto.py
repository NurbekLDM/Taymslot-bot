"""Nakladnoylar sinxroni (to'g'ridan-to'g'ri kabinet ro'yxatidan — yangi akt darhol ko'rinadi) va avto-taymslot qoidasi.

  * qoida yoqilgan do'kon → har yangi CREATED aktga kuzatuv o'zi yaratiladi (bir o'tishda ≤ 3 ta);
  * qoida o'chiq → Telegram'ga savol: «🤖 Avtomatik band qil / 🔔 Faqat xabar ber / ✖️ Kerak emas» (har aktga bir marta);
  * bitta akt uchun bitta avtomatik urinish (Invoice.mark); to'xtatilgan kuzatuv qayta yaratilmaydi."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from app import billing as BL
from app import db as D
from app import uzum as U
from app import watcher as TW

log = logging.getLogger("taymslot.auto")
HOOK_LIMIT = 3
NO_MARK = ("NO_MONEY", "PLAN_LIMIT", "FEATURE_DISABLED", "UZUM_RATE_LIMIT", "PLAN_REQUIRED", "SESSION_EXPIRED", "MANAGER_REQUIRED", "UZUM_ERROR")


def _upsert(db, shop: D.Shop, row: dict, now: datetime) -> tuple[D.Invoice, bool]:
    ext = str(row.get("id"))
    inv = db.scalar(select(D.Invoice).where(D.Invoice.shop_id == shop.id, D.Invoice.external_id == ext))
    new = inv is None
    if new:
        inv = D.Invoice(shop_id=shop.id, external_id=ext, first_seen_at=now)
        db.add(inv)
    r = TW.reserved(row)
    stock = row.get("stock") if isinstance(row.get("stock"), dict) else {}
    inv.number, inv.status = str(row.get("invoiceNumber") or ext), TW.inv_status(row)
    inv.reserved_from, inv.reserved_to = (TW.parse_ts(r.get("timeFrom")), TW.parse_ts(r.get("timeTo"))) if r else (None, None)
    inv.updates_left, inv.stock_title, inv.updated_at = TW.updates(row), stock.get("title"), now
    inv.stock_id = str(stock["id"]) if stock.get("id") is not None else inv.stock_id
    inv.qty = int(row["totalToStock"]) if str(row.get("totalToStock") or "").isdigit() else inv.qty
    return inv, new


def waiting(inv: D.Invoice) -> bool:
    """Slot kutayotgan akt: CREATED, bron yo'q, o'zgartirish qolgan."""
    return inv.status == "CREATED" and inv.reserved_from is None and (inv.updates_left or 0) > 0


def movable(inv: D.Invoice) -> bool:
    """Sloti belgilangan, lekin hali topshirilmagan va o'zgartirish imkoniyati qolgan akt — boshqa kunga surish mumkin."""
    return inv.status == "CREATED" and inv.reserved_from is not None and (inv.updates_left or 0) > 0


def pickable_invoices(db, shop: D.Shop, limit: int = 12) -> list[D.Invoice]:
    """Yangi kuzatuv uchun tanlov: slot kutayotganlar + sloti bor, surish mumkin bo'lganlar."""
    rows = db.scalars(select(D.Invoice).where(D.Invoice.shop_id == shop.id, D.Invoice.status == "CREATED").order_by(D.Invoice.id.desc()).limit(80))
    return [i for i in rows if (waiting(i) or movable(i)) and not has_open_watch(db, shop.id, i.external_id)][:limit]


def has_open_watch(db, shop_id: int, ext: str) -> bool:
    return db.scalar(select(D.Watch.id).where(D.Watch.shop_id == shop_id, D.Watch.invoice_external_id == ext, D.Watch.status.in_(TW.OPEN)).limit(1)) is not None


def rule_window(shop: D.Shop, now: datetime) -> tuple:
    today = now.astimezone(TW.TZ).date()
    return today, today + timedelta(days=max(1, min(30, shop.rule_days or 14))), shop.rule_time_from or "00:00", shop.rule_time_to or "23:59"


def auto_watch(db, shop: D.Shop, inv: D.Invoice, user: D.User, now: datetime) -> str:
    """Qoida bo'yicha bitta akt uchun kuzatuv. Belgi Uzum'dan o'qishdan OLDIN qo'yiladi (bitta akt — bitta urinish)."""
    inv.mark, inv.mark_code = "PENDING", None
    db.commit()
    mode, why = shop.rule_mode or "BOOK", None
    if mode == "BOOK" and not (shop.rule_consent_at and TW.writes_enabled(db)):
        mode, why = "WATCH", "rozilik yo'q" if not shop.rule_consent_at else "band qilish o'chirilgan"
    df, dt, tf, tt = rule_window(shop, now)
    try:
        w = TW.create_watch(db, user, shop, inv.external_id, df, dt, tf, tt, mode, actor="avto-taymslot", consent=mode == "BOOK", auto=True)
    except TW.ServiceError as e:
        db.rollback()
        if e.code in NO_MARK:
            inv.mark = None                                           # keyingi o'tishda yana urinadi
        elif e.code in ("NOT_CREATED", "ALREADY_RESERVED", "NO_UPDATES_LEFT", "WATCH_EXISTS", "INVOICE_NOT_FOUND"):
            inv.mark, inv.mark_code = "SKIPPED", e.code
        else:
            inv.mark, inv.mark_code = "FAILED", e.code
        db.commit()
        return e.code
    if why:
        TW._log(w, "auto", f"Rejim «faqat xabar» ga o'tkazildi: {why}", now)   # noqa: SLF001
    inv.mark = "WATCH"
    TW.emit(db, user.id, "TIMESLOT_AUTO_STARTED", {"watchId": w.id, "shop": shop.name, "invoice": w.invoice_number, "mode": mode,
                                                  "dateFrom": df.isoformat(), "dateTo": dt.isoformat(), "timeFrom": tf, "timeTo": tt}, f"tsauto:{inv.id}")
    db.commit()
    return "WATCH"


def sync_shop(db, shop: D.Shop, now: datetime | None = None, *, notify: bool = True) -> list[D.Invoice]:
    """Kabinet ro'yxatining birinchi sahifasi (eng yangi 50 akt) → lokal kesh + yangi akt hook'i. Uzum xatosini otadi."""
    now = now or D.now()
    rows = U.invoice_page(db, shop.external_id, page=0, size=50)
    fresh: list[D.Invoice] = []
    for row in rows:
        if row.get("id") is None:
            continue
        inv, new = _upsert(db, shop, row, now)
        if new and waiting(inv):
            fresh.append(inv)
    first = not shop.first_sync_done
    shop.synced_at, shop.sync_error, shop.first_sync_done = now, None, True
    db.commit()
    user = db.get(D.User, shop.user_id) if shop.user_id else None
    if user is None or BL.limits(db, user) is None:
        return fresh
    if shop.rule_enabled:
        sweep(db, shop, user, now)
    elif notify:
        for inv in fresh:
            if first:                                                 # do'konning birinchi importi: eski aktlar haqida so'ralmaydi (/slot da ko'rinadi)
                inv.mark = "OLD"
                continue
            inv.mark = "ASKED"
            TW.emit(db, user.id, "TIMESLOT_INVOICE_NEW", {"invoiceId": inv.id, "shop": shop.name, "shopId": shop.id, "invoice": inv.number,
                                                         "stock": inv.stock_title}, f"tsinv:{inv.id}")
        db.commit()
    return fresh


def sweep(db, shop: D.Shop, user: D.User, now: datetime) -> int:
    """Qoida yoqilgan do'konning hali kuzatuvi yo'q CREATED aktlari (qoida yoqilishidan oldingilari ham). Bir o'tishda ≤ 3 ta."""
    done = 0
    rows = db.scalars(select(D.Invoice).where(D.Invoice.shop_id == shop.id, D.Invoice.status == "CREATED", D.Invoice.reserved_from.is_(None),
                                              (D.Invoice.mark.is_(None)) | (D.Invoice.mark.in_(("OLD", "ASKED")))).order_by(D.Invoice.id.desc()).limit(20))
    for inv in list(rows):
        if done >= HOOK_LIMIT:
            break
        if not waiting(inv) or has_open_watch(db, shop.id, inv.external_id):
            continue
        auto_watch(db, shop, inv, user, now)
        done += 1
    return done


def save_rule(db, shop: D.Shop, *, enabled: bool | None = None, mode: str | None = None, days: int | None = None,
              time_from: str | None = None, time_to: str | None = None, actor: str = "") -> D.Shop:
    """Qoidani saqlash. BOOK rejimini yoqish = rozilik (bot ogohlantirish bilan so'raydi); WATCH tanlansa rozilik o'chiriladi. FAILED belgilar tozalanadi."""
    if mode is not None:
        shop.rule_mode = "BOOK" if mode == "BOOK" else "WATCH"
    if days is not None:
        shop.rule_days = max(1, min(30, int(days)))
    if time_from is not None and time_to is not None:
        if not TW._HHMM.match(time_from) or not TW._HHMM.match(time_to) or time_from >= time_to:   # noqa: SLF001
            raise TW.ServiceError("BAD_INPUT", "Soat oralig'i: HH:MM, boshlanishi tugashidan oldin")
        shop.rule_time_from, shop.rule_time_to = time_from, time_to
    if enabled is not None:
        shop.rule_enabled = bool(enabled)
    shop.rule_consent_at = (shop.rule_consent_at or D.now()) if shop.rule_mode == "BOOK" and shop.rule_enabled else None
    for inv in db.scalars(select(D.Invoice).where(D.Invoice.shop_id == shop.id, D.Invoice.mark == "FAILED")):
        inv.mark, inv.mark_code = None, None
    TW.audit(db, None, "TIMESLOT_RULE_UPDATE", "success", actor, {"shopId": shop.id, "enabled": shop.rule_enabled, "mode": shop.rule_mode, "days": shop.rule_days,
                                                                 "timeFrom": shop.rule_time_from, "timeTo": shop.rule_time_to}, user_id=shop.user_id)
    db.commit()
    return shop


def waiting_invoices(db, shop: D.Shop, limit: int = 10) -> list[D.Invoice]:
    rows = db.scalars(select(D.Invoice).where(D.Invoice.shop_id == shop.id, D.Invoice.status == "CREATED", D.Invoice.reserved_from.is_(None))
                      .order_by(D.Invoice.id.desc()).limit(60))
    return [i for i in rows if waiting(i) and not has_open_watch(db, shop.id, i.external_id)][:limit]


def connect_shop(db, user: D.User, external_id: str) -> D.Shop:
    """Do'konni ulash: umumiy menejer akkaunti shu do'konni ko'rishi shart (sotuvchi raqamni «Menejer» qilib qo'shgan). Bitta do'kon — bitta foydalanuvchi."""
    lim = BL.limits(db, user)
    if lim is None:
        raise TW.ServiceError("PLAN_REQUIRED", "Obuna faol emas")
    ext = str(external_id).strip()
    shop = db.scalar(select(D.Shop).where(D.Shop.external_id == ext))
    if shop is not None and shop.user_id not in (None, user.id):
        raise TW.ServiceError("SHOP_TAKEN", "Bu do'kon boshqa foydalanuvchiga ulangan")
    if shop is not None and shop.user_id == user.id and shop.is_active:
        return shop
    cap = int(lim.get("max_shops") or 0)
    mine = db.query(D.Shop).filter(D.Shop.user_id == user.id, D.Shop.is_active.is_(True)).count()
    if cap > 0 and mine >= cap:
        raise TW.ServiceError("PLAN_LIMIT", f"Tarifingizda do'konlar limiti: {cap}")
    from app import accounts as AC
    try:
        hit = AC.find_shop(db, ext)
    except Exception as e:  # noqa: BLE001
        raise TW.api_error(e) from None
    if hit is None:
        raise TW.ServiceError("SHOP_NOT_VISIBLE", "Menejer akkaunti bu do'konni ko'rmayapti")
    sid, found = hit
    if shop is None:
        shop = D.Shop(external_id=ext)
        db.add(shop)
    shop.user_id, shop.name, shop.is_active, shop.first_sync_done = user.id, found["name"], True, False
    shop.session_id, shop.move_to = sid, None
    db.flush()
    TW.audit(db, None, "SHOP_CONNECT", "success", f"user:{user.id}", {"shopId": shop.id, "externalId": ext, "name": shop.name, "account": sid}, user_id=user.id)
    TW.emit(db, 0, "ADMIN_SHOP_CONNECTED", {"shop": shop.name, "externalId": ext, "user": user.name or user.username or str(user.tg_id), "tgId": user.tg_id}, f"admshop:{shop.id}:{user.id}")
    db.commit()
    return shop


def disconnect_shop(db, shop: D.Shop, actor: str) -> None:
    """Do'konni uzish: faol kuzatuvlar to'xtaydi (tarix qoladi), band qilingan slotlar joyida qoladi."""
    for w in list(db.scalars(select(D.Watch).where(D.Watch.shop_id == shop.id, (D.Watch.status == "ACTIVE") | (D.Watch.seek_earlier.is_(True))))):
        try:
            TW.stop_watch(db, w, actor, "SHOP_REMOVED" if w.status == "ACTIVE" else "CANCELED")
        except TW.ServiceError:
            pass
    TW.audit(db, None, "SHOP_DISCONNECT", "success", actor, {"shopId": shop.id, "externalId": shop.external_id}, user_id=shop.user_id)
    shop.user_id, shop.is_active, shop.rule_enabled, shop.rule_consent_at = None, False, False, None
    db.commit()
