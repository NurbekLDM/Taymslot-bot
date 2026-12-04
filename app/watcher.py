"""Taymslot kuzatuvchi (FBO): bitta nakladnoy uchun Uzum'dan bo'sh slot qidiradi va rozilik bo'lsa band qiladi.

Asosiy qoidalar (o'zgartirilmasin):
  * hech qachon ikki marta band qilmaslik: booking qatori UNIQUE himoyalar bilan Uzum'ga yozishdan OLDIN commit qilinadi;
  * 200 javobga ishonmaslik: yozishdan keyin nakladnoy qayta o'qiladi, RESERVED bo'lsagina BOOKED;
  * noaniq natija (5xx / timeout, qayta o'qishda ham aniqlanmasa) → UNCONFIRMED, hech qachon qayta urinilmaydi;
  * avto-band faqat: rejim BOOK + rozilik + yozish yoqilgan + obuna faol + oylik limit;
  * tanlangan sanalardan keyingi (near, ≤ 4 kun) slot hech qachon o'zi band qilinmaydi — faqat so'raladi;
  * ertaroq slotga ko'chirish faqat inson tugmani bosganda;
  * har tekshiruv BITTA Uzum so'rovi; 429 — xato emas, qisqa pauza."""
from __future__ import annotations

import logging
import re
import threading
import time as _clock
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import billing as BL
from app import db as D
from app import uzum as U
from app.db import aware, iso

log = logging.getLogger("taymslot.watcher")

TZ = ZoneInfo("Asia/Tashkent")
W, B = D.Watch, D.Booking
OPEN = ("ACTIVE", "BOOKING")
HELD = ("PENDING", "BOOKED", "UNCONFIRMED")
MAX_RANGE_DAYS = 60
FORBIDDEN_STOP = 5                                                # ketma-ket shuncha 403 (orasida 1, 2, 4, 8 daqiqa kutib — jami ~15 daqiqa) bo'lsa to'xtaydi: Uzum yuklama paytida vaqtinchalik 403 beradi
MAX_BACKOFF = timedelta(minutes=30)
MAX_RATE_BACKOFF = timedelta(minutes=2)
RATE_WARN = 3
RATE_SLOWER, RATE_MAX_SLOW, RATE_EASE = 1.5, 12.0, 0.98
RATE_COOLDOWN = 15                                                # 429 dan keyin hamma tekshiruvlar shuncha soniya × sekinlashuv to'xtaydi (≤ 2 daqiqa)
SLOT_CACHE_SECONDS = 0.5                                          # bir xil so'rovli kuzatuvlar bitta javobni bo'lishadi; eng qisqa tekshiruv oralig'idan ANCHA kichik bo'lsin — eskirgan slotga yozilmaydi
INVOICE_FRESH = timedelta(seconds=150)                            # sinxronlangan nakladnoy shu vaqtgacha «yangi»: yozishdan oldingi qayta o'qish (~0,4 s) tashlab ketiladi
NEAR_DAYS = 4
FBO_MIN_SECONDS = 1
REQ_GAP = 1.1                                                     # bitta menejer sessiyasi ~1 so'rov/s ko'taradi: har «yo'lak» (do'kon+ombor+oyna) shuncha soniyada bitta so'rov oladi
BOOK_TRIES = 3                                                    # bitta javobdagi mos slotlardan ketma-ket shunchasiga uriniladi (birinchisini boshqa olib ulgursa)
FBO_SPREAD = 0.2
MAX_LOG = 30
MAX_FOUND = 12
MSG_SLOTS = 4
REANNOUNCE = timedelta(minutes=10)
REFUSED_FOR = timedelta(minutes=2)
DOWN_AFTER = 3
INVOICE_PAGES = 4
SEEK_MIN_LEAD = timedelta(hours=1)
SLOT_LEAD = timedelta(hours=1)
SAME_SLOT = timedelta(seconds=60)
MOVE_LOCK_WAIT = 4.0
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

MONTHS = {"uz": ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"],
          "ru": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]}

STOP = {
    "NOT_EDITABLE": "Nakladnoyni o'zgartirib bo'lmaydi (Uzum: Invoice cannot be edited). Kuzatuv to'xtatildi.",
    "ALREADY_RESERVED": "Nakladnoyda slot allaqachon band qilingan — qayta band qilinmaydi. Kuzatuv to'xtatildi.",
    "NO_UPDATES_LEFT": "Nakladnoyda slotni tanlash imkoniyati qolmagan. Kuzatuv to'xtatildi.",
    "NOT_CREATED": "Nakladnoy holati CREATED emas — slot tanlab bo'lmaydi. Kuzatuv to'xtatildi.",
    "INVOICE_NOT_FOUND": "Nakladnoy Uzum kabinetida topilmadi. Kuzatuv to'xtatildi.",
    "FBO_FORBIDDEN": "Menejer akkauntida nakladnoy (INVOICE) ruxsati yo'q (Uzum 403). Kuzatuv to'xtatildi.",
    "UNCONFIRMED": "Band qilish natijasini tasdiqlab bo'lmadi — Uzum kabinetida tekshiring. Qayta urinilmaydi.",
    "REJECTED": "Uzum band qilishni rad etdi. Kuzatuv to'xtatildi.",
    "EXPIRED": "Kuzatuv muddati tugadi.",
    "CANCELED": "Foydalanuvchi to'xtatdi.",
    "SHOP_REMOVED": "Do'kon uzildi. Kuzatuv to'xtatildi.",
}
STOP["CHANGED"] = "Nakladnoy sloti Uzum kabinetida o'zgartirilgan. Kuzatuv to'xtatildi."
SEEK_STOP = {
    "NO_UPDATES_LEFT": "Slotni o'zgartirish imkoniyati qolmadi — ertaroq slot qidirilmaydi.",
    "NOT_CREATED": "Nakladnoy holati CREATED emas — ertaroq slot qidirilmaydi.",
    "CHANGED": "Slot Uzum kabinetida o'zgartirilgan — ertaroq slot qidirilmaydi.",
    "INVOICE_NOT_FOUND": "Nakladnoy Uzum kabinetida topilmadi — ertaroq slot qidirilmaydi.",
    "TOO_LATE": "Band qilingan slotgacha 1 soatdan kam qoldi — ertaroq slot qidirilmaydi.",
    "WINDOW_ENDED": "Kuzatuv oralig'i tugadi — ertaroq slot qidirilmaydi.",
    "DECLINED": "Ertaroq slot kerak emas — qidirish to'xtatildi.",
    "FBO_FORBIDDEN": "Menejer akkauntida nakladnoy ruxsati yo'q — ertaroq slot qidirilmaydi.",
    "NOT_EDITABLE": "Nakladnoyni o'zgartirib bo'lmaydi — ertaroq slot qidirilmaydi.",
    "UNCONFIRMED": "Ko'chirish natijasini tasdiqlab bo'lmadi — Uzum kabinetida tekshiring.",
}


class ServiceError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _now() -> datetime:
    return datetime.now(timezone.utc)


wake = threading.Event()          # yangi xabar bor: yuboruvchi oqim darhol uyg'onadi (60 s kutish yo'q)


# ─── vaqt ───────────────────────────────────────────────────────────────────────

def parse_ts(v: Any) -> datetime | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
            return datetime.fromtimestamp(int(v) / 1000, timezone.utc)
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return (dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt).astimezone(timezone.utc)


def ms(dt: datetime) -> int:
    return int(aware(dt).timestamp() * 1000)


def slot_label(lang: str, start, end=None) -> str:
    """«12-oktabr 10:00–12:00» / «12 октября 10:00–12:00» (Toshkent vaqti)."""
    a = parse_ts(start) if not isinstance(start, datetime) else aware(start)
    b = parse_ts(end) if not isinstance(end, datetime) else aware(end)
    if a is None:
        return ""
    a = a.astimezone(TZ)
    m = MONTHS.get(lang, MONTHS["uz"])[a.month - 1]
    day = f"{a.day} {m}" if lang == "ru" else f"{a.day}-{m}"
    return f"{day} {a:%H:%M}" + (f"–{b.astimezone(TZ):%H:%M}" if b else "")


def window(w: W) -> tuple[datetime, datetime]:
    hf, mf = map(int, w.time_from.split(":"))
    ht, mt = map(int, w.time_to.split(":"))
    return (datetime.combine(w.date_from, time(hf, mf), TZ).astimezone(timezone.utc),
            datetime.combine(w.date_to, time(ht, mt), TZ).astimezone(timezone.utc))


def _fits_hours(w: W, start: datetime, end: datetime) -> bool:
    """Tanlangan soatlarga mos: time_from dan oldin boshlanmaydi, o'sha kuni time_to gacha tugaydi. 00:00 da tugaydigan slot «24:00»."""
    ls, le = start.astimezone(TZ), end.astimezone(TZ)
    end_day, end_hm = le.date(), le.strftime("%H:%M")
    if le.time() == time(0) and end_day == ls.date() + timedelta(days=1):
        end_day, end_hm = ls.date(), "24:00"
    until = "24:00" if w.time_to == "23:59" else w.time_to
    return end_day == ls.date() and ls.strftime("%H:%M") >= w.time_from and end_hm <= until


def matches(w: W, start: datetime | None, end: datetime | None, now: datetime) -> bool:
    if start is None or end is None or start <= now or end <= start:
        return False
    return w.date_from <= start.astimezone(TZ).date() <= w.date_to and _fits_hours(w, start, end)


def near_days(w: W) -> int:
    """Tanlangan sanalardan keyin yana necha kun «so'rab ko'riladi». Foydalanuvchi tanlamagan (eski / avto) kuzatuvda — standart."""
    return NEAR_DAYS if w.near_days is None else max(0, min(7, int(w.near_days)))


def near(w: W, start: datetime | None, end: datetime | None, now: datetime) -> bool:
    """Tanlangan sanalardan keyingi 1–4 kun ichidagi, soatlarga mos slot. Faqat so'raladi."""
    if start is None or end is None or start <= now or end <= start:
        return False
    d = start.astimezone(TZ).date()
    return w.date_to < d <= w.date_to + timedelta(days=near_days(w)) and _fits_hours(w, start, end)


def _slot(raw: dict) -> dict:
    rem = raw.get("remainingCapacity")
    return {"from": parse_ts(raw.get("timeFrom")), "to": parse_ts(raw.get("timeTo")),
            "remaining": rem if isinstance(rem, int) and not isinstance(rem, bool) else None}


def _free(s: dict) -> bool:
    return s["remaining"] is None or s["remaining"] > 0


def _out(s: dict) -> dict:
    return {"from": iso(s["from"]), "to": iso(s["to"])}


def _dedupe(slots: list[dict]) -> list[dict]:
    """60 soniyadan kam farq qiladigan ikki boshlanish — bitta slot."""
    out: list[dict] = []
    for s in sorted(slots, key=lambda x: x["from"]):
        if not out or s["from"] - out[-1]["from"] >= SAME_SLOT:
            out.append(s)
    return out


def _same(a: datetime | None, b: datetime | None) -> bool:
    return a is not None and b is not None and abs(aware(a) - aware(b)) < SAME_SLOT


def seeking(w: W) -> bool:
    return w.status == "BOOKED" and bool(w.seek_earlier)


# ─── tarix ──────────────────────────────────────────────────────────────────────

def _tidy(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        last = out[-1] if out else None
        if last and r.get("kind") in ("wait", "error") and last.get("kind") == r.get("kind") and (r["kind"] == "wait" or last.get("text") == r.get("text")):
            out[-1] = {**r, "n": int(last.get("n") or 1) + int(r.get("n") or 1)}
        else:
            out.append(r)
    return out


def _log(w: W, kind: str, text: str, now: datetime | None = None) -> None:
    rows = list(w.log or [])
    row = {"at": iso(now or _now()), "kind": kind, "text": text[:300]}
    if kind == "check":                                           # «check» har doim bitta va eng yangi o'rinda
        row["n"] = sum(int(r.get("n") or 1) for r in rows if r.get("kind") == "check") + 1
        rows = [r for r in rows if r.get("kind") != "check"]
    w.log = _tidy([*rows, row])[-MAX_LOG:]


def _when(s: dict, now: datetime) -> str:
    a, b = s["from"].astimezone(TZ), s["to"].astimezone(TZ)
    return slot_label("uz", a, b) if a.year == now.astimezone(TZ).year else f"{a:%d.%m.%Y %H:%M}–{b:%H:%M}"


def _answer(w: W, slots: list[dict], now: datetime) -> str:
    """Mos slot bo'lmaganda Uzum nima javob bergani va nega olinmayotgani."""
    free = sorted((s for s in slots if s["from"] and s["to"] and s["from"] > now and _free(s)), key=lambda s: s["from"])
    if not free:
        return "Uzum javob berdi: hozir bu nakladnoy uchun bo'sh slot yo'q"

    def day(s):
        return s["from"].astimezone(TZ).date()
    inside = [s for s in free if w.date_from <= day(s) <= w.date_to]
    if inside:
        return f"Uzum javob berdi: tanlangan sanalarda {len(inside)} ta bo'sh slot bor, lekin soatlarga mos emas (masalan, {_when(inside[0], now)})"
    after = [s for s in free if w.date_to < day(s) <= w.date_to + timedelta(days=near_days(w))]
    if after:
        return (f"Uzum javob berdi: tanlangan sanalarda bo'sh slot yo'q; eng yaqini {_when(after[0], now)} — oxirgi kundan "
                f"{(day(after[0]) - w.date_to).days} kun keyin, sanani uzaytirsangiz band qilish mumkin")
    before = [s for s in free if day(s) < w.date_from]
    if before:
        return f"Uzum javob berdi: tanlangan sanalarda bo'sh slot yo'q; Uzum ertaroq kunni beryapti: {_when(before[-1], now)}"
    return f"Uzum javob berdi: tanlangan sanalarda va keyingi {near_days(w)} kunda bo'sh slot yo'q (eng ertasi {_when(free[0], now)} — bu juda uzoq)"


# ─── yordamchilar ───────────────────────────────────────────────────────────────

def _target(w: W) -> str:
    return f"FBO:{w.invoice_external_id}"


def audit(db, w: W | None, action: str, status: str, actor: str, details: dict | None = None, error: str | None = None, user_id: int | None = None) -> None:
    db.add(D.Audit(user_id=w.user_id if w else user_id, watch_id=w.id if w else None, action=action, status=status, actor=(actor or "watcher")[:200],
                   details={**({"target": _target(w)} if w else {}), **(details or {})}, error=(error or None) and error[:500]))


def emit(db, user_id: int, type_: str, payload: dict, dedupe: str) -> bool:
    """Xabar navbatiga yozish (bitta dedupe kaliti — bitta xabar) va yuboruvchini darhol uyg'otish."""
    if db.scalar(select(D.Event.id).where(D.Event.dedupe_key == dedupe[:160]).limit(1)) is not None:
        return False
    try:
        with db.begin_nested():
            db.add(D.Event(user_id=user_id, type=type_, payload=payload, dedupe_key=dedupe[:160]))
    except IntegrityError:
        return False
    wake.set()
    return True


AUDIENCES = {"all": "Hamma foydalanuvchilar", "shops": "Do'koni ulanganlar", "watching": "Faol kuzatuvi borlar"}


def audience(db, who: str = "all") -> list[int]:
    """Umumiy xabar oluvchilar: botni to'xtatmagan va bloklanmagan foydalanuvchilar."""
    st = select(D.User.id).where(D.User.chat_ok.is_(True), D.User.is_blocked.is_(False)).order_by(D.User.id)
    if who == "shops":
        st = st.where(D.User.id.in_(select(D.Shop.user_id).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None))))
    elif who == "watching":
        st = st.where(D.User.id.in_(select(W.user_id).where(W.status == "ACTIVE")))
    return list(db.scalars(st))


def broadcast(db, text: str, who: str = "all", actor: str = "admin", copy: dict | None = None) -> int:
    """Umumiy xabarni navbatga qo'yish (yuboruvchi Telegram limitiga rioya qilib tarqatadi). -> oluvchilar soni.
    copy={"chat", "mid"} — matn o'rniga adminning shu xabari (rasm, video, fayl + izoh) aynan ko'chiriladi."""
    text = (text or "").strip()[:3500]
    if not text and not copy:
        raise ServiceError("EMPTY", "Matn bo'sh")
    if who not in AUDIENCES:
        raise ServiceError("BAD_AUDIENCE", "Oluvchilar guruhi noto'g'ri")
    ids, stamp = audience(db, who), _clock.time_ns()
    for uid in ids:
        emit(db, uid, "ADMIN_MESSAGE", {"copy": copy} if copy else {"text": text}, f"bc:{stamp}:{uid}")
    audit(db, None, "ADMIN_BROADCAST", "success", actor, {"audience": who, "recipients": len(ids), "text": text[:200], **({"media": True} if copy else {})})
    db.commit()
    return len(ids)


def _notify_admin(db, w: W, shop: D.Shop, b: B, start, end, old_from=None, old_to=None) -> None:
    """Slot olindi / surildi — adminlarga ham xabar (kim, qaysi do'kon, qancha yechildi)."""
    user = db.get(D.User, w.user_id)
    emit(db, 0, "ADMIN_BOOKED", {"shop": shop.name, "shopExt": shop.external_id, "invoice": w.invoice_number or w.invoice_external_id,
                                 "slotFrom": iso(start), "slotTo": iso(end), "movedFrom": iso(old_from), "movedTo": iso(old_to),
                                 "user": getattr(user, "name", None), "tgId": getattr(user, "tg_id", None), "price": int(b.price or 0),
                                 "trigger": b.trigger}, f"admbook:{b.id}:{ms(start)}")


def mask(number) -> str:
    """Nakladnoy raqami hammaga ko'rinadigan xabarda: oxirgi 4 raqam yashiriladi."""
    n = str(number or "")
    return (n[:-4] if len(n) > 6 else "") + "••••"


def _notify_all(db, w: W, shop: D.Shop, b: B, start, end, old_from=None, now: datetime | None = None) -> None:
    """Bot nakladnoyni surdi / slot oldi — qolgan hamma foydalanuvchiga rasmli xabar (do'kon nomi va to'liq raqam ko'rsatilmaydi)."""
    if not D.cfg(db).get("publicBookings", True):
        return
    now = now or _now()
    qty = w.qty or db.scalar(select(D.Invoice.qty).where(D.Invoice.shop_id == shop.id, D.Invoice.external_id == w.invoice_external_id).limit(1))
    total = db.query(B).filter(B.status == "BOOKED").count()
    p = {"bookingId": b.id, "invoice": mask(w.invoice_number or w.invoice_external_id), "qty": int(qty) if qty else None, "slotFrom": iso(start), "slotTo": iso(end),
         "movedFrom": iso(old_from) if old_from else None, "searchSec": max(0, int((now - aware(w.created_at)).total_seconds())) if w.created_at else None,
         "checks": int(w.checks or 0), "total": total}
    for uid in audience(db):
        if uid != w.user_id:
            emit(db, uid, "PUBLIC_BOOKED", p, f"pub:{b.id}:{ms(start)}:{uid}")


def referral_announce(db, actor: str = "admin") -> int:
    """«Do'stlarni taklif qilish dasturi ishga tushdi» — hamma foydalanuvchiga BIR MARTA (bonus summasi birinchi marta 0 dan katta qilinganda)."""
    c = D.cfg(db)
    if int(c.get("referralBonus") or 0) <= 0 or c.get("referralAnnounced"):
        return 0
    ids = audience(db)
    for uid in ids:
        emit(db, uid, "REF_ANNOUNCE", {}, f"refann:{uid}")
    audit(db, None, "REFERRAL_ANNOUNCE", "success", actor, {"recipients": len(ids), "bonus": int(c.get("referralBonus") or 0)})
    D.set_cfg(db, {"referralAnnounced": True})
    return len(ids)


def _notify(db, w: W, shop: D.Shop, type_: str, dedupe: str, **extra) -> None:
    emit(db, w.user_id, type_, {"watchId": w.id, "shop": shop.name, "shopId": shop.id, "invoice": w.invoice_number, **extra}, f"tsw:{w.id}:{dedupe}")


def writes_enabled(db) -> bool:
    return bool(D.cfg(db).get("writesEnabled"))


def _codes(payload: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(payload, dict):
        for k, v in payload.items():
            if k == "code" and isinstance(v, str):
                out.add(v)
            else:
                out |= _codes(v)
    elif isinstance(payload, list):
        for x in payload:
            out |= _codes(x)
    return out


def classify(e: Exception) -> tuple[str, str]:
    """(tur, matn): cabinet | auth | forbidden | rate | not_editable | taken | rejected | error. 'error' = aniq javob yo'q (5xx / timeout)."""
    if isinstance(e, U.CabinetNotConnected):
        return "cabinet", "Uzum kabinet (menejer) ulanmagan"
    if isinstance(e, U.AccessForbidden):
        return "forbidden", (e.message or "Uzum 403")[:200]
    if isinstance(e, U.SessionExpired):
        return "auth", (e.message or "Uzum sessiyasi yaroqsiz")[:200]
    if isinstance(e, U.UzumError):
        if e.status == 429:
            return "rate", "Uzum so'rovlar limiti (429)"
        if e.status == 403:
            return "forbidden", (e.message or "Uzum 403")[:200]
        if e.status == 401:
            return "auth", (e.message or "Uzum 401")[:200]
        codes = _codes(e.payload)
        if e.status == 400 and "002-invoice-not-editable" in codes:
            return "not_editable", "Invoice cannot be edited"
        if e.status == 400 and ("cannot be reserved" in (e.message or "").lower() or any("slot" in c.lower() for c in codes)):
            return "taken", (e.message or "Time slot cannot be reserved")[:200]
        if e.status is not None and 400 <= e.status < 500:
            return "rejected", (e.message or f"Uzum {e.status}")[:200]
        return "error", (e.message or "Uzum xatosi")[:200]
    return "error", type(e).__name__


def api_error(e: Exception) -> ServiceError:
    kind, msg = classify(e)
    if kind == "forbidden":
        return ServiceError("UZUM_FORBIDDEN", msg)
    if kind == "cabinet":
        return ServiceError("MANAGER_REQUIRED", msg)
    if kind == "rate":
        return ServiceError("UZUM_RATE_LIMIT", "Uzum so'rovlar limiti — birozdan keyin qayta urinib ko'ring")
    if kind == "auth":
        return ServiceError("SESSION_EXPIRED", msg)
    return ServiceError("UZUM_ERROR", msg)


# ─── Uzum o'qishlari ────────────────────────────────────────────────────────────

_slot_cache: dict[tuple, tuple[float, list[dict]]] = {}


def _slot_key(w: W, shop: D.Shop, now: datetime) -> tuple:
    first = window(w)[0]
    return (shop.external_id, w.pool_source or "FULLFILMENT", w.stock_id, ms(first) // 3_600_000 if first > now + SLOT_LEAD else "now")


_polled: dict[int, float] = {}                                    # watch → oxirgi marta O'Z nakladnoyi bilan Uzum'dan so'ragan payt
_timing: dict[int, dict] = {}                                     # watch → oxirgi so'rovlar davomiyligi (ms), faqat tashxis uchun


def _group(db, wid: int, now: datetime) -> tuple[tuple | None, list[int]]:
    """(kalit, a'zolar): shu kuzatuv bilan bitta so'rovni bo'lishadigan faol kuzatuvlar (o'zi ham ichida)."""
    w = db.get(W, wid)
    if w is None or w.status != "ACTIVE" or seeking(w) or not w.stock_id or SLOT_CACHE_SECONDS <= 0:
        return None, []
    shop = db.get(D.Shop, w.shop_id)
    if shop is None:
        return None, []
    key = _slot_key(w, shop, now)
    rows = db.scalars(select(W).where(W.status == "ACTIVE", W.shop_id == w.shop_id, W.stock_id == w.stock_id).order_by(W.next_check_at, W.id))
    return key, [x.id for x in rows if not seeking(x) and _slot_key(x, shop, now) == key]


def leader(db, wid: int, now: datetime | None = None) -> int:
    """Guruh nomidan Uzum'dan so'raydigan kuzatuv: o'z nakladnoyi bilan eng uzoq so'ramagani. Uzum javobi nakladnoyga bog'liq bo'lishi mumkin,
    shuning uchun so'rov navbat bilan har a'zoning nakladnoyi nomidan ketadi — hech kimning sloti doim «birovning ko'zi bilan» qidirilmaydi."""
    _, ids = _group(db, wid, now or _now())
    return min(ids, key=lambda i: (_polled.get(i, 0.0), i)) if len(ids) > 1 else wid


def siblings(db, wid: int, now: datetime | None = None) -> list[int]:
    """Hozirgina tekshirilgan kuzatuvning «sheriklari»: o'sha do'kon + ombor + oyna boshiga qaragan boshqa faol kuzatuvlar.
    Ular shu zahoti, Uzum'ga qo'shimcha so'rovsiz (keshdagi javobdan) tekshiriladi — so'rovlar byudjeti kuzatuvlar soniga emas, do'kon+omborlar soniga bo'linadi."""
    key, ids = _group(db, wid, now or _now())
    hit = _slot_cache.get(key) if key is not None else None
    if hit is None or _clock.monotonic() - hit[0] >= SLOT_CACHE_SECONDS:
        return []
    return [i for i in ids if i != wid]


def lanes(db, now: datetime | None = None) -> dict[int, int]:
    """Har menejer akkauntida nechta alohida so'rov «yo'lagi» bor: bitta so'rovni bo'lishadigan kuzatuvlar bitta yo'lak, ertaroq qidirayotgani — alohida.
    Uzum limiti akkauntga: akkaunt ko'p bo'lsa har birida yo'lak kam, tekshiruv tez."""
    now = now or _now()
    keys: dict[int, set] = {}
    shops: dict = {}
    for w in db.scalars(select(W).where((W.status == "ACTIVE") | ((W.status == "BOOKED") & W.seek_earlier.is_(True)))):
        if w.shop_id not in shops:
            shops[w.shop_id] = db.get(D.Shop, w.shop_id)
        shop = shops[w.shop_id]
        keys.setdefault((shop.session_id if shop is not None else None) or 1, set()).add(
            ("w", w.id) if shop is None or seeking(w) or not w.stock_id else _slot_key(w, shop, now))
    return {sid: len(k) for sid, k in keys.items()}


def poll(db, w: W, shop: D.Shop, now: datetime) -> list[dict]:
    """BITTA so'rov: shu nakladnoy uchun bo'sh slotlar. timeFrom = so'rov jo'natilgan paytdagi hozir + 1 soat (yoki oyna boshi)."""
    first = window(w)[0]
    # Bir do'kon + ombor + oyna boshi uchun javob bir xil: bir necha kuzatuv bitta so'rovni bo'lishadi (Uzum limiti tejaladi).
    key = _slot_key(w, shop, now)
    hit = _slot_cache.get(key) if w.stock_id and SLOT_CACHE_SECONDS > 0 else None
    if hit is not None and _clock.monotonic() - hit[0] < SLOT_CACHE_SECONDS:
        return [dict(s) for s in hit[1]]
    t0 = _clock.monotonic()
    rows = U.time_slots_get(db, shop.external_id, w.invoice_external_id, w.pool_source or "FULLFILMENT",
                            lambda: ms(max(max(now, _now()) + SLOT_LEAD, first)))
    if w.id is not None:
        if len(_polled) > 5000:
            _polled.clear()
            _timing.clear()
        _polled[w.id] = _clock.monotonic()
        _timing[w.id] = {"pollMs": int((_clock.monotonic() - t0) * 1000)}
    slots = [s for s in (_slot(r) for r in rows) if s["from"] and s["to"]]
    if w.stock_id and SLOT_CACHE_SECONDS > 0:
        if len(_slot_cache) > 500:
            _slot_cache.clear()
        _slot_cache[key] = (_clock.monotonic(), [dict(s) for s in slots])
    try:                                                              # statistika: qo'shimcha so'rovsiz, shu o'qilgan slotlardan
        from app import slotstats
        slotstats.observe(db, w.stock_id, slots, now)
    except Exception:  # noqa: BLE001 — statistika hech qachon kuzatuvni to'xtatmaydi
        log.warning("slot statistikasi yozilmadi", exc_info=True)
    return slots


def fbo_invoice(db, shop_ext: str, external_id: str) -> dict | None:
    for page in range(INVOICE_PAGES):
        rows = U.invoice_page(db, shop_ext, page=page, size=50)
        for r in rows:
            if str(r.get("id")) == str(external_id):
                return r
        if len(rows) < 50:
            break
    return None


def inv_status(row: dict) -> str:
    """Holat KODI invoiceStatus.value da; `status` — ko'rsatilgan matn («Yaratilgan»)."""
    for v in (row.get("invoiceStatus"), row.get("status")):
        if isinstance(v, dict) and v.get("value"):
            return str(v["value"]).strip().upper()
    for v in (row.get("invoiceStatus"), row.get("status")):
        if isinstance(v, str) and v.strip():
            return v.strip().upper()
    return ""


def reserved(row: dict) -> dict | None:
    r = row.get("timeSlotReservation")
    return r if isinstance(r, dict) and (r.get("status") or r.get("timeFrom") or r.get("id")) else None


def updates(row: dict | None) -> int | None:
    rem = (row or {}).get("remainingAmountOfUpdates")
    return rem if isinstance(rem, int) and not isinstance(rem, bool) else None


def invoice_problem(row: dict | None) -> str | None:
    if row is None:
        return "INVOICE_NOT_FOUND"
    if reserved(row):
        return "ALREADY_RESERVED"
    if inv_status(row) != "CREATED":
        return "NOT_CREATED"
    rem = updates(row)
    if rem is None or rem <= 0:
        return "NO_UPDATES_LEFT"
    return None


def moving(w) -> bool:
    """Surish kuzatuvi: nakladnoyda slot allaqachon bor edi, bot uni tanlangan oraliqqa bir marta ko'chiradi."""
    return w.moving_from is not None


def move_problem(w, row: dict | None) -> str | None:
    if row is None:
        return "INVOICE_NOT_FOUND"
    if inv_status(row) != "CREATED":
        return "NOT_CREATED"
    if not _same(reserved_start(row), w.moving_from):                 # kimdir kabinetda o'zgartirgan: bot tegmaydi
        return "CHANGED"
    rem = updates(row)
    if rem is None or rem <= 0:
        return "NO_UPDATES_LEFT"
    return None


def _problem(w, row: dict | None) -> str | None:
    return move_problem(w, row) if moving(w) else invoice_problem(row)


def _landed(w, row: dict | None, slot_from) -> bool:
    """Yozuvdan keyingi qayta o'qish: bron bormi. Surishda bron aynan YANGI slotga teng bo'lishi shart (eski bron ham «bron»)."""
    r = reserved(row or {})
    if not r or str(r.get("status") or "RESERVED").upper() != "RESERVED":
        return False
    return not moving(w) or _same(parse_ts(r.get("timeFrom")), slot_from)


def reserved_start(row: dict | None) -> datetime | None:
    r = reserved(row or {})
    if not r or str(r.get("status") or "RESERVED").upper() != "RESERVED":
        return None
    return parse_ts(r.get("timeFrom"))


def _seek_problem(w: W, row: dict | None) -> str | None:
    if row is None:
        return "INVOICE_NOT_FOUND"
    if inv_status(row) != "CREATED":
        return "NOT_CREATED"
    if not _same(reserved_start(row), w.booked_from):
        return "CHANGED"
    rem = updates(row)
    if rem is None or rem <= 0:
        return "NO_UPDATES_LEFT"
    return None


# ─── holat o'zgarishlari ────────────────────────────────────────────────────────

def _stop(db, w: W, shop: D.Shop, code: str, now: datetime, detail: str | None = None) -> None:
    w.status, w.stop_code = ("EXPIRED" if code == "EXPIRED" else "CANCELED" if code == "CANCELED" else "STOPPED"), code
    w.stop_message = (STOP.get(code, code) + (f" ({detail})" if detail else ""))[:500]
    w.next_check_at, w.updated_at = None, now
    _log(w, "stop", w.stop_message, now)
    if code != "CANCELED":
        _notify(db, w, shop, "TIMESLOT_EXPIRED" if code == "EXPIRED" else "TIMESLOT_STOPPED", "stop", code=code, detail=detail)


def fbo_base(c: dict) -> int:
    return max(1, min(120, int(c.get("fboIntervalSeconds") or 5)))


def _interval(w: W, c: dict) -> timedelta:
    """Har kuzatuvga qat'iy ±20 % tarqalish, hech qachon < 1 s."""
    return timedelta(seconds=max(FBO_MIN_SECONDS, round(fbo_base(c) * (1 + FBO_SPREAD * (((w.id or 0) * 37) % 41 - 20) / 20), 2)))


_slow = {"f": 1.0}                                                # bitta umumiy sessiya: 429 hamma tekshiruvlarni sekinlashtiradi
_refused: dict[int, dict[int, datetime]] = {}                     # watch → {slot ms: qachongacha chetda}


def _speed(rate: bool) -> float:
    f = _slow["f"]
    _slow["f"] = min(RATE_MAX_SLOW, f * RATE_SLOWER) if rate else max(1.0, f * RATE_EASE)
    return _slow["f"]


# 429 holati bazada saqlanadi: Vercel'da har chaqiruv yangi jarayon, xotiradagi sekinlashuv aks holda har 30 soniyada unutilardi.

def rate_load(db) -> None:
    v = getattr(db.get(D.Setting, "rate"), "value", None) or {}
    try:
        _slow["f"] = max(1.0, min(RATE_MAX_SLOW, float(v.get("f") or 1.0)))
    except (TypeError, ValueError):
        _slow["f"] = 1.0


def rate_until(db) -> datetime | None:
    v = getattr(db.get(D.Setting, "rate"), "value", None) or {}
    return parse_ts(v.get("until")) if v.get("until") else None


def rate_blocked(db, now: datetime) -> bool:
    """Uzum yaqinda 429 qaytargan: bitta umumiy akkaunt, shuning uchun HAMMA fon so'rovlari kutadi."""
    until = rate_until(db)
    return until is not None and now < until


def rate_save(db, until: datetime | None = None) -> None:
    row = db.get(D.Setting, "rate")
    if row is None:
        row = D.Setting(key="rate", value={})
        db.add(row)
    row.value = {"f": round(_slow["f"], 3), "until": iso(until) if until else (row.value or {}).get("until")}


def rate_sync(db) -> None:
    """Sekinlashuv xotirada asta kamayadi — bazadagi (holat ekranidagi) qiymat ham ortidan yangilanadi."""
    row = db.get(D.Setting, "rate")
    if row is None:
        return
    try:
        saved = float((row.value or {}).get("f") or 1.0)
    except (TypeError, ValueError):
        saved = 1.0
    if abs(saved - _slow["f"]) >= 0.05 or (saved != 1.0 and _slow["f"] == 1.0):
        rate_save(db)
        db.commit()


def rate_hit(db, now: datetime) -> None:
    f = _speed(True)
    rate_save(db, now + timedelta(seconds=min(MAX_RATE_BACKOFF.total_seconds(), RATE_COOLDOWN * f)))


def _after(d: timedelta) -> str:
    s = max(1, round(d.total_seconds()))
    return f"{s} soniyadan" if s < 90 else f"{round(s / 60)} daqiqadan"


def _backoff(w: W, c: dict, now: datetime, msg: str, kind: str = "error") -> None:
    w.failures = (w.failures or 0) + 1
    cap = MAX_RATE_BACKOFF if kind == "rate" else MAX_BACKOFF
    w.next_check_at = now + min(_interval(w, c) * (2 ** min(w.failures, 8)), cap)
    if kind == "rate":
        w.last_error = msg[:300] if w.failures >= RATE_WARN else None
        _log(w, "wait", f"Uzum so'rovlarni bir zum chekladi (429) — {_after(w.next_check_at - now)} keyin o'zi davom etadi", now)
        return
    w.last_error = msg[:300]
    _log(w, "error", msg, now)


def _forbidden(db, w: W, shop: D.Shop, c: dict, now: datetime, msg: str) -> str:
    w.forbidden_count = (w.forbidden_count or 0) + 1
    if w.forbidden_count >= FORBIDDEN_STOP:
        if seeking(w):
            _seek_end(w, "FBO_FORBIDDEN", now)
            return "seek_end"
        _stop(db, w, shop, "FBO_FORBIDDEN", now)
        return "stopped"
    _backoff(w, c, now, msg)
    w.next_check_at = max(w.next_check_at, now + timedelta(minutes=2 ** (w.forbidden_count - 1)))   # vaqtinchalik 403: shoshmasdan qayta urinish
    return "error"


def consent_valid(db, w: W) -> bool:
    """Rozilik amalda: egasi bloklanmagan va obunasi faol."""
    if not w.consent_at:
        return False
    return BL.limits(db, db.get(D.User, w.user_id)) is not None


def _seek_start(w: W, row: dict, now: datetime) -> None:
    rem = updates(row)
    w.updates_left = rem
    if rem is None or rem <= 0 or w.booked_from is None or aware(w.booked_from) - now < SEEK_MIN_LEAD or window(w)[1] <= now:
        return
    w.seek_earlier, w.earlier_slots, w.earlier_notified_key, w.seek_stop_code = True, None, None, None
    w.failures, w.forbidden_count, w.last_error = 0, 0, None
    w.next_check_at = now + timedelta(seconds=FBO_MIN_SECONDS)
    _log(w, "seek", f"Ertaroq slot qidirilmoqda — topilsa xabar beriladi, ko'chirish faqat tasdiq bilan (o'zgartirish imkoniyati: {rem})", now)


def _seek_end(w: W, code: str, now: datetime, detail: str | None = None) -> None:
    w.seek_earlier, w.earlier_slots, w.next_check_at, w.seek_stop_code, w.updated_at = False, None, None, code, now
    _log(w, "seekStop", SEEK_STOP.get(code, code) + (f" ({detail})" if detail else ""), now)


def _finish(db, w: W, b: B, shop: D.Shop, now: datetime, start, end, ref: str | None, row: dict | None) -> None:
    b.status, b.confirmed, b.uzum_ref, b.finished_at = "BOOKED", True, ref, now
    w.status, w.booked_from, w.booked_to, w.booked_at = "BOOKED", start, end, now
    w.next_check_at, w.stop_code, w.stop_message, w.updated_at = None, None, None, now
    extra = {"movedFrom": iso(w.moving_from), "movedTo": iso(w.moving_to)} if moving(w) else {}
    _log(w, "booked", (f"Surildi: {slot_label('uz', start, end)} (avval: {slot_label('uz', w.moving_from, w.moving_to)})" if moving(w)
                       else f"Band qilindi: {slot_label('uz', start, end)}"), now)
    audit(db, w, "TIMESLOT_BOOK", "success", b.actor or "watcher", {"slotFrom": iso(start), "slotTo": iso(end), "uzumRef": ref, "trigger": b.trigger, **extra})
    _notify(db, w, shop, "TIMESLOT_BOOKED", "booked", slotFrom=iso(start), slotTo=iso(end), trigger=b.trigger, **extra)
    _notify_admin(db, w, shop, b, start, end, *((w.moving_from, w.moving_to) if moving(w) else ()))
    _notify_all(db, w, shop, b, start, end, w.moving_from if moving(w) else None, now)
    if row is not None and not moving(w) and D.cfg(db).get("seekEarlier"):   # standart: bot bitta nakladnoyga bir marta yozadi
        _seek_start(w, row, now)


def _release(b: B, code: str | None, err: str | None, now: datetime) -> None:
    """Toza muvaffaqiyatsizlik (Uzum hech narsa qo'llamadi): himoyalar bo'shatiladi."""
    b.status, b.error_code, b.error, b.finished_at = "FAILED", code, (err or "")[:500] or None, now
    b.watch_guard = b.target_guard = None


# ─── band qilish ────────────────────────────────────────────────────────────────

def _fresh_stock(db, w: W, now: datetime) -> str | None:
    """Tez yo'l: nakladnoy yaqinda sinxronlangan va band qilishga tayyor bo'lsa — ombor ID, aks holda None (qayta o'qiladi).
    Yozuvdan KEYINGI tasdiqlovchi o'qish har doim qoladi."""
    if moving(w) or not w.stock_id:
        return None
    inv = db.scalar(select(D.Invoice).where(D.Invoice.shop_id == w.shop_id, D.Invoice.external_id == str(w.invoice_external_id)))
    if inv is None or inv.updated_at is None or now - aware(inv.updated_at) > INVOICE_FRESH or aware(inv.updated_at) > now + INVOICE_FRESH:
        return None
    ok = inv.status == "CREATED" and inv.reserved_from is None and (inv.updates_left or 0) > 0
    return str(inv.stock_id or w.stock_id) if ok else None


def book(db, w: W, shop: D.Shop, slot: dict, *, trigger: str, actor: str, c: dict, now: datetime | None = None) -> str:
    """JUST o'qilgan slot uchun bitta urinish. -> booked | stopped | duplicate | retry | taken | unconfirmed. Chaqiruvchi ruxsatlarni tekshirgan. Commit qiladi.
    Slot ko'ringan paytdan yozuvgacha har millisekund muhim: shu yo'ldagi Uzum so'rovlari navbatsiz va oraliq kutmasdan ketadi."""
    with U.pacer.rush():
        return _book(db, w, shop, slot, trigger=trigger, actor=actor, c=c, now=now)


def _book(db, w: W, shop: D.Shop, slot: dict, *, trigger: str, actor: str, c: dict, now: datetime | None = None) -> str:
    now = now or _now()
    target = _target(w)
    if not moving(w) and db.scalar(select(B.id).where(B.shop_id == w.shop_id, B.target == target, B.status.in_(HELD), B.trigger != "MOVE").limit(1)) is not None:
        _stop(db, w, shop, "ALREADY_RESERVED", now)
        db.commit()
        return "stopped"
    stock, stock_id = {}, _fresh_stock(db, w, now)
    if stock_id is None:                                              # kesh eski yoki surish: qayta o'qish — CREATED, o'zgartirish qolgan, bron yo'q
        try:
            row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
        except Exception as e:  # noqa: BLE001
            kind, msg = classify(e)
            out = _forbidden(db, w, shop, c, now, msg) if kind == "forbidden" else (_backoff(w, c, now, msg, kind) or "retry")
            db.commit()
            return "stopped" if out == "stopped" else "retry"
        problem = _problem(w, row)
        if problem:
            _stop(db, w, shop, problem, now)
            db.commit()
            return "stopped"
        stock = row.get("stock") if isinstance(row.get("stock"), dict) else {}
        stock_id = str(stock["id"]) if stock.get("id") is not None else w.stock_id
    if not stock_id:
        _stop(db, w, shop, "INVOICE_NOT_FOUND", now, "stockId")
        db.commit()
        return "stopped"
    w.stock_id, w.pool_source = stock_id, stock.get("poolSource") or w.pool_source or "FULLFILMENT"
    paid = BL.charge(db, w.user_id, f"Surish: nakladnoy №{w.invoice_number or w.invoice_external_id}")
    if paid is None:                                                  # balans yetmaydi: Uzum'ga hech narsa yuborilmaydi
        db.rollback()
        return "nomoney"
    guard = f"{w.shop_id}:{target}" + (f":m{ms(aware(w.moving_from))}" if moving(w) else "")     # surish: shu eski slot uchun bitta urinish
    b = B(watch_id=w.id, user_id=w.user_id, shop_id=w.shop_id, target=target, watch_guard=f"w:{w.id}", target_guard=guard,
          slot_from=slot["from"], slot_to=slot["to"], trigger=trigger, status="PENDING", actor=actor[:200], created_at=now, price=paid)
    db.add(b)
    w.status, w.updated_at = "BOOKING", now
    try:
        db.commit()                                                   # himoya qatori (va yechilgan pul) Uzum'ga yozishdan OLDIN mavjud
    except IntegrityError:
        db.rollback()
        log.info("kuzatuv %s: band qilish allaqachon jarayonda / bajarilgan — hech narsa yuborilmadi", w.id)
        return "duplicate"
    _slot_cache.clear()                                               # yozuvdan keyin eski slotlar ro'yxati yaroqsiz
    t0 = _clock.monotonic()
    try:
        U.time_slot_set(db, shop.external_id, w.invoice_external_id, stock_id, w.pool_source, ms(slot["from"]))
    except Exception as e:  # noqa: BLE001
        _timing.setdefault(w.id, {})["setMs"] = int((_clock.monotonic() - t0) * 1000)
        return _book_failed(db, w, b, shop, slot, e, c, now)
    try:                                                              # 200 ga ishonilmaydi — nakladnoy qayta o'qiladi
        row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
    except Exception as e:  # noqa: BLE001
        return _unconfirmed(db, w, b, shop, now, classify(e)[1])
    r = reserved(row or {})
    if not _landed(w, row, slot["from"]):
        return _unconfirmed(db, w, b, shop, now, "qayta o'qishda yangi slot ko'rinmadi" if moving(w) else "qayta o'qishda bron ko'rinmadi")
    _finish(db, w, b, shop, now, parse_ts(r.get("timeFrom")) or slot["from"], parse_ts(r.get("timeTo")) or slot["to"],
            str(r["id"]) if r.get("id") is not None else None, row)
    db.commit()
    return "booked"


def _unconfirmed(db, w: W, b: B, shop: D.Shop, now: datetime, why: str) -> str:
    b.status, b.error_code, b.error, b.finished_at = "UNCONFIRMED", "UNCONFIRMED", why[:500], now     # himoyalar qoladi: qayta urinilmaydi
    audit(db, w, "TIMESLOT_BOOK", "failed", b.actor or "watcher", {"slotFrom": iso(b.slot_from), "trigger": b.trigger}, f"UNCONFIRMED: {why}")
    _stop(db, w, shop, "UNCONFIRMED", now, why)
    db.commit()
    return "unconfirmed"


def _book_failed(db, w: W, b: B, shop: D.Shop, slot: dict, e: Exception, c: dict, now: datetime) -> str:
    kind, msg = classify(e)

    def aud():
        audit(db, w, "TIMESLOT_BOOK", "failed", b.actor or "watcher", {"slotFrom": iso(b.slot_from), "trigger": b.trigger, "kind": kind,
                                                                           "afterMs": int((_now() - now).total_seconds() * 1000), **_timing.get(w.id, {})}, msg)
    if kind == "error":                                               # aniq javob yo'q: faqat qayta o'qish aytadi
        try:
            row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
        except Exception as e2:  # noqa: BLE001
            return _unconfirmed(db, w, b, shop, now, f"{msg}; {classify(e2)[1]}")
        r = reserved(row or {})
        if _landed(w, row, b.slot_from):
            _finish(db, w, b, shop, now, parse_ts(r.get("timeFrom")) or b.slot_from, parse_ts(r.get("timeTo")) or b.slot_to,
                    str(r["id"]) if r.get("id") is not None else None, row)
            db.commit()
            return "booked"
        if row is not None and _problem(w, row) is None:              # tegilmagani tasdiqlandi → keyinroq yana urinish mumkin
            _release(b, "UZUM_ERROR", msg, now)
            BL.refund(db, b)
            aud()
            w.status = "ACTIVE"
            _backoff(w, c, now, msg)
            db.commit()
            return "retry"
        return _unconfirmed(db, w, b, shop, now, msg)
    _release(b, kind.upper(), msg, now)
    BL.refund(db, b)                                                  # slot olinmadi → pul darhol qaytadi
    aud()
    if kind == "not_editable":
        _stop(db, w, shop, "NOT_EDITABLE", now)
        out = "stopped"
    elif kind == "taken":                                             # faqat shu slot 2 daqiqaga chetga; kuzatuv davom etadi
        _refused.setdefault(w.id, {})[ms(slot["from"])] = now + REFUSED_FOR
        w.status, w.next_check_at, w.notified_key = "ACTIVE", now + timedelta(seconds=FBO_MIN_SECONDS), None
        _log(w, "taken", f"Uzum bu slotni bermadi ({slot_label('uz', slot['from'], slot['to'])}) — boshqa sotuvchi olib ulgurgan. Kuzatuv davom etadi", now)
        out = "taken"
    elif kind == "forbidden":
        w.status = "ACTIVE"
        out = "stopped" if _forbidden(db, w, shop, c, now, msg) == "stopped" else "retry"
    elif kind in ("rate", "auth", "cabinet"):
        w.status = "ACTIVE"
        _backoff(w, c, now, msg, kind)
        out = "retry"
    else:
        _stop(db, w, shop, "REJECTED", now, msg)
        out = "stopped"
    db.commit()
    return out


# ─── ko'chirish (faqat inson bosganda) ──────────────────────────────────────────

def move(db, w: W, shop: D.Shop, want: datetime, *, actor: str, now: datetime | None = None) -> str:
    """-> moved | stopped | duplicate | retry | rejected | unconfirmed. ServiceError: SLOT_GONE va Uzum o'qish xatolari. Commit qiladi."""
    now = now or _now()
    old_from, old_to = aware(w.booked_from), aware(w.booked_to)
    try:
        row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from None
    problem = _seek_problem(w, row)
    if problem:
        _seek_end(w, problem, now)
        audit(db, w, "TIMESLOT_MOVE", "skipped", actor, {"slotFrom": iso(want), "previousFrom": iso(old_from), "code": problem})
        db.commit()
        return "stopped"
    w.updates_left = updates(row)
    try:
        slots = poll(db, w, shop, now)
    except Exception as e:  # noqa: BLE001
        db.commit()
        raise api_error(e) from None
    slot = next((s for s in slots if _same(s["from"], want) and (matches(w, s["from"], s["to"], now) or near(w, s["from"], s["to"], now))
                 and s["from"] < old_from and _free(s)), None)
    if slot is None:
        db.commit()
        raise ServiceError("SLOT_GONE", "Bu slot endi bo'sh emas yoki hozirgi slotdan erta emas")
    stock = row.get("stock") if isinstance(row.get("stock"), dict) else {}
    stock_id = str(stock["id"]) if stock.get("id") is not None else w.stock_id
    if not stock_id:
        db.commit()
        raise ServiceError("INVOICE_NOT_FOUND", "Nakladnoy ombori (stockId) topilmadi")
    target, mark = _target(w), ms(old_from)
    b = B(watch_id=w.id, user_id=w.user_id, shop_id=w.shop_id, target=target, watch_guard=f"m:{w.id}:{mark}", target_guard=f"{w.shop_id}:{target}:m{mark}",
          slot_from=slot["from"], slot_to=slot["to"], trigger="MOVE", status="PENDING", actor=actor[:200], created_at=now)
    db.add(b)
    w.stock_id, w.updated_at = stock_id, now
    try:
        db.commit()                                                   # har band qilingan slot uchun bitta ko'chirish
    except IntegrityError:
        db.rollback()
        return "duplicate"
    try:
        U.time_slot_set(db, shop.external_id, w.invoice_external_id, stock_id, w.pool_source or "FULLFILMENT", ms(slot["from"]))
    except Exception as e:  # noqa: BLE001
        return _move_failed(db, w, b, shop, slot, e, now, old_from, old_to)
    try:
        row2 = fbo_invoice(db, shop.external_id, w.invoice_external_id)
    except Exception as e:  # noqa: BLE001
        return _move_unconfirmed(db, w, b, now, classify(e)[1])
    return _move_check(db, w, b, shop, slot, row2, now, old_from, old_to) or _move_unconfirmed(db, w, b, now, "qayta o'qishda yangi slot ko'rinmadi")


def _move_check(db, w: W, b: B, shop: D.Shop, slot: dict, row: dict | None, now: datetime, old_from, old_to) -> str | None:
    start = reserved_start(row)
    if not _same(start, slot["from"]):                                # bron YANGI slotga teng bo'lsagina «ko'chirildi»
        return None
    r = reserved(row) or {}
    end = parse_ts(r.get("timeTo")) or slot["to"]
    b.status, b.confirmed, b.uzum_ref, b.finished_at = "BOOKED", True, str(r["id"]) if r.get("id") is not None else None, now
    w.booked_from, w.booked_to, w.booked_at, w.updated_at = start, end, now, now
    w.earlier_slots, w.earlier_notified_key = None, None
    _log(w, "moved", f"Ko'chirildi: {slot_label('uz', start, end)} (avval: {slot_label('uz', old_from, old_to)})", now)
    audit(db, w, "TIMESLOT_MOVE", "success", b.actor or "watcher", {"slotFrom": iso(start), "slotTo": iso(end), "previousFrom": iso(old_from), "previousTo": iso(old_to)})
    _notify(db, w, shop, "TIMESLOT_BOOKED", f"moved:{ms(start)}", slotFrom=iso(start), slotTo=iso(end), movedFrom=iso(old_from), movedTo=iso(old_to))
    _notify_admin(db, w, shop, b, start, end, old_from, old_to)
    _notify_all(db, w, shop, b, start, end, old_from, now)
    rem = updates(row)
    w.updates_left = rem
    if rem is None or rem <= 0:
        _seek_end(w, "NO_UPDATES_LEFT", now)
    elif start - now < SEEK_MIN_LEAD:
        _seek_end(w, "TOO_LATE", now)
    else:
        w.next_check_at = now + timedelta(seconds=FBO_MIN_SECONDS)
    db.commit()
    return "moved"


def _move_unconfirmed(db, w: W, b: B, now: datetime, why: str) -> str:
    b.status, b.error_code, b.error, b.finished_at = "UNCONFIRMED", "UNCONFIRMED", why[:500], now
    audit(db, w, "TIMESLOT_MOVE", "failed", b.actor or "watcher", {"slotFrom": iso(b.slot_from)}, f"UNCONFIRMED: {why}")
    _seek_end(w, "UNCONFIRMED", now, why)
    db.commit()
    return "unconfirmed"


def _move_failed(db, w: W, b: B, shop: D.Shop, slot: dict, e: Exception, now: datetime, old_from, old_to) -> str:
    kind, msg = classify(e)
    if kind == "error":
        try:
            row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
        except Exception as e2:  # noqa: BLE001
            return _move_unconfirmed(db, w, b, now, f"{msg}; {classify(e2)[1]}")
        moved = _move_check(db, w, b, shop, slot, row, now, old_from, old_to)
        if moved:
            return moved
        if row is None or _seek_problem(w, row) is not None:
            return _move_unconfirmed(db, w, b, now, msg)
    _release(b, kind.upper(), msg, now)
    audit(db, w, "TIMESLOT_MOVE", "failed", b.actor or "watcher", {"slotFrom": iso(b.slot_from), "kind": kind}, msg)
    _log(w, "error", f"Ko'chirilmadi: {msg}", now)
    if kind == "not_editable":
        _seek_end(w, "NOT_EDITABLE", now)
        out = "stopped"
    elif kind in ("error", "rate", "auth", "cabinet", "forbidden"):
        out = "retry"
    else:
        out = "rejected"
    db.commit()
    return out


# ─── bitta tekshiruv ────────────────────────────────────────────────────────────

def check(db, w: W, c: dict | None = None, now: datetime | None = None) -> str:
    """-> expired | skipped | none | near | found | booked | taken | stopped | error | retry | duplicate | unconfirmed | earlier | seek_end. Commit qiladi."""
    c = c or D.cfg(db)
    now = now or _now()
    shop = db.get(D.Shop, w.shop_id)
    seek = seeking(w)
    if (w.status != "ACTIVE" and not seek) or shop is None:
        return "skipped"
    if seek and (window(w)[1] + timedelta(days=near_days(w)) <= now or w.booked_from is None or aware(w.booked_from) - now < SEEK_MIN_LEAD):
        _seek_end(w, "TOO_LATE" if w.booked_from is not None and aware(w.booked_from) - now < SEEK_MIN_LEAD else "WINDOW_ENDED", now)
        db.commit()
        return "seek_end"
    if not seek and window(w)[1] <= now:
        _stop(db, w, shop, "EXPIRED", now)
        db.commit()
        return "expired"
    user = db.get(D.User, w.user_id)
    lim = BL.limits(db, user)
    if lim is None:                                                   # obuna tugagan: kutadi, hech qachon jimgina to'xtamaydi
        w.next_check_at, w.last_error = now + timedelta(minutes=30), "Foydalanuvchi bloklangan — kuzatuv to'xtab turibdi"
        db.commit()
        return "skipped"
    w.checks, w.last_checked_at, w.updated_at = (w.checks or 0) + 1, now, now
    try:
        slots = poll(db, w, shop, now)
    except Exception as e:  # noqa: BLE001
        kind, msg = classify(e)
        out = _forbidden(db, w, shop, c, now, msg) if kind == "forbidden" else (_backoff(w, c, now, msg, kind) or "error")
        if kind == "rate":
            rate_hit(db, now)
        if kind in ("auth", "cabinet") and (w.failures or 0) >= DOWN_AFTER:
            emit(db, w.user_id, "TIMESLOT_INACTIVE", {"watchId": w.id, "shop": shop.name, "invoice": w.invoice_number, "code": kind.upper()},
                 f"tsdown:{shop.id}:{now.astimezone(TZ):%Y-%m-%d}")
            emit(db, 0, "ADMIN_SESSION_DOWN", {"reason": msg}, f"admdown:{now.astimezone(TZ):%Y-%m-%d}")
            if kind == "auth":
                U.mark_dead(db, msg, shop.session_id or 1)
        db.commit()
        return out
    w.failures, w.forbidden_count, w.last_error = 0, 0, None
    w.next_check_at = now + max(_interval(w, c), timedelta(seconds=REQ_GAP * int((c.get("_lanes") or {}).get(shop.session_id or 1) or 1))) * _speed(False)
    if seek:
        return _earlier(db, w, shop, slots, c, now)
    ref = _refused.get(w.id)
    if ref:
        for k in [k for k, until in ref.items() if until <= now]:
            del ref[k]
    free = _dedupe([s for s in slots if _free(s) and not (ref and ms(s["from"]) in ref) and not (moving(w) and _same(s["from"], w.moving_from))])
    good = [s for s in free if matches(w, s["from"], s["to"], now)]
    w.found_slots = [_out(s) for s in good[:MAX_FOUND]]
    writes = writes_enabled(db)
    if not good:
        _log(w, "check", _answer(w, slots, now), now)
        if w.notified_key and (w.found_at is None or now - aware(w.found_at) >= REANNOUNCE):
            w.notified_key = None                                     # uzoq yo'q bo'lib qaytgan slot — yana yangilik
        nears = [s for s in free if near(w, s["from"], s["to"], now)]
        if not nears:
            db.commit()
            return "none"
        first, key = nears[0], f"{ms(nears[0]['from'])}"
        if w.near_notified_key != key:                                # near slot faqat SO'RALADI, BOOK rejimida ham o'zi band qilinmaydi
            w.near_notified_key = key
            _log(w, "found", f"Sanalardan keyingi bo'sh slot: {slot_label('uz', first['from'], first['to'])} — so'raldi", now)
            _notify(db, w, shop, "TIMESLOT_FOUND", f"near:{key}:{int(now.timestamp() // 600)}", near=True, slotFrom=iso(first["from"]), slotTo=iso(first["to"]),
                    count=len(nears), slots=[_out(s) for s in nears[:MSG_SLOTS]], canBook=writes, dateFrom=w.date_from.isoformat(), dateTo=w.date_to.isoformat(),
                    timeFrom=w.time_from, timeTo=w.time_to, daysAfter=(first["from"].astimezone(TZ).date() - w.date_to).days)
        db.commit()
        return "near"
    first = good[0]
    w.found_at = now
    allowed = BL.booking_allowed(db, user, lim)
    if w.mode == "BOOK" and writes and w.consent_at and allowed:
        _log(w, "found", f"Mos slot: {slot_label('uz', first['from'], first['to'])} — band qilinmoqda", now)
        _timing.setdefault(w.id, {})["choices"] = len(good)
        out = "taken"
        for s1 in good[:BOOK_TRIES]:                                  # birinchisini boshqa olib ulgursa — shu javobdagi keyingi mos slot, yangi so'rov kutilmaydi
            out = book(db, w, shop, s1, trigger="AUTO", actor=w.consent_by or "watcher", c=c, now=now)
            if out != "taken" or w.status != "ACTIVE":
                break
        if out == "taken":                                            # tashxis: rad etilgan slot Uzum javobida hali turibdimi? (turgan bo'lsa — «boshqa oldi» emas)
            try:
                _slot_cache.pop(_slot_key(w, shop, now), None)
                again = {ms(s["from"]) for s in poll(db, w, shop, _now()) if _free(s)}
                audit(db, w, "TIMESLOT_RECHECK", "success", "watcher", {"slotFrom": iso(first["from"]), "stillListed": ms(first["from"]) in again,
                                                                         "afterMs": int((_now() - now).total_seconds() * 1000)})
                db.commit()
            except Exception:  # noqa: BLE001 — tashxis kuzatuvni buzmaydi
                db.rollback()
        return out
    key = f"{ms(first['from'])}"
    if w.notified_key != key:                                         # bitta eng erta slot uchun bir marta
        w.notified_key = key
        why = None if w.mode == "WATCH" else ("writes" if not writes else "limit" if not allowed else "consent")
        _log(w, "found", f"Bo'sh slot: {slot_label('uz', first['from'], first['to'])}", now)
        _notify(db, w, shop, "TIMESLOT_FOUND", f"found:{key}:{int(now.timestamp() // 600)}", slotFrom=iso(first["from"]), slotTo=iso(first["to"]), count=len(good),
                slots=[_out(s) for s in good[:MSG_SLOTS]], canBook=writes, notBookedReason=why)
    db.commit()
    return "found"


def _earlier(db, w: W, shop: D.Shop, slots: list[dict], c: dict, now: datetime) -> str:
    """Ertaroq qidirayotgan kuzatuv: oyna ichidagi (bo'lmasa near) va band qilingan slotdan QAT'IY oldin boshlanadigan slotlar faqat TAKLIF qilinadi."""
    booked = aware(w.booked_from)
    free = _dedupe([s for s in slots if _free(s) and s["from"] < booked])
    good = [s for s in free if matches(w, s["from"], s["to"], now)] or [s for s in free if near(w, s["from"], s["to"], now)]
    w.earlier_slots = [_out(s) for s in good[:MAX_FOUND]]
    if not good:
        if w.earlier_notified_key and (w.found_at is None or now - aware(w.found_at) >= REANNOUNCE):
            w.earlier_notified_key = None
        db.commit()
        return "none"
    w.found_at = now
    first, key = good[0], f"{ms(good[0]['from'])}"
    if w.earlier_notified_key == key:
        db.commit()
        return "earlier"
    try:                                                              # faqat yangilik bo'lganda yana bir o'qish
        row = fbo_invoice(db, shop.external_id, w.invoice_external_id)
    except Exception as e:  # noqa: BLE001
        kind, msg = classify(e)
        out = _forbidden(db, w, shop, c, now, msg) if kind == "forbidden" else (_backoff(w, c, now, msg, kind) or "error")
        db.commit()
        return out
    problem = _seek_problem(w, row)
    if problem:
        _seek_end(w, problem, now)
        db.commit()
        return "seek_end"
    w.updates_left, w.earlier_notified_key = updates(row), key
    _log(w, "earlier", f"Ertaroq bo'sh slot: {slot_label('uz', first['from'], first['to'])} (hozirgi: {slot_label('uz', w.booked_from, w.booked_to)})", now)
    _notify(db, w, shop, "TIMESLOT_EARLIER", f"earlier:{key}:{int(now.timestamp() // 600)}", slotFrom=iso(first["from"]), slotTo=iso(first["to"]),
            bookedFrom=iso(w.booked_from), bookedTo=iso(w.booked_to), count=len(good), updatesLeft=w.updates_left,
            slots=[_out(s) for s in good[:MSG_SLOTS]], canMove=writes_enabled(db))
    db.commit()
    return "earlier"


# ─── qulflar va navbat ──────────────────────────────────────────────────────────

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(wid: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(wid, threading.Lock())


def due_ids(db, now: datetime, limit: int = 20) -> list[int]:
    q = select(W.id).where((W.status == "ACTIVE") | ((W.status == "BOOKED") & W.seek_earlier.is_(True)),
                           (W.next_check_at.is_(None)) | (W.next_check_at <= now)).order_by(W.next_check_at.is_(None).desc(), W.next_check_at, W.id)
    return list(db.scalars(q.limit(limit)))


def check_one(db, wid: int, c: dict, now: datetime | None = None) -> str | None:
    """Bitta kuzatuv o'z qulfi ostida. Hech qachon xato otmaydi: bitta kuzatuv boshqalarni to'xtatmaydi."""
    lk = _lock(wid)
    if not lk.acquire(blocking=False):
        return None
    t = now or _now()
    try:
        w = db.get(W, wid, populate_existing=True)
        if w is None or not (w.status == "ACTIVE" or seeking(w)):
            return None
        return check(db, w, c, t)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("kuzatuv %s tekshiruvi yiqildi: %s", wid, type(exc).__name__, exc_info=True)
        try:
            w = db.get(W, wid)
            if w is not None and (w.status == "ACTIVE" or seeking(w)):
                _backoff(w, c, t, type(exc).__name__)
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        return "error"
    finally:
        lk.release()


# ─── foydalanuvchi amallari (bot / admin) ───────────────────────────────────────

def parse_window(df: date, dt: date, tf: str, tt: str, now: datetime) -> tuple[date, date, str, str]:
    if not _HHMM.match(tf) or not _HHMM.match(tt) or tf >= tt:
        raise ServiceError("BAD_INPUT", "Soat oralig'i: HH:MM, boshlanishi tugashidan oldin")
    today = now.astimezone(TZ).date()
    if dt < df or dt < today or (dt - df).days > MAX_RANGE_DAYS:
        raise ServiceError("BAD_RANGE", f"Sana oralig'i noto'g'ri (bugundan boshlab, ≤ {MAX_RANGE_DAYS} kun)")
    df = max(df, today)
    hh, mm = map(int, tt.split(":"))
    if datetime.combine(dt, time(hh, mm), TZ) <= now:
        raise ServiceError("BAD_RANGE", "Tanlangan oraliq allaqachon o'tib ketgan")
    return df, dt, tf, tt


def active_count(db, user_id: int) -> int:
    from sqlalchemy import func
    return db.scalar(select(func.count()).select_from(W).where(W.user_id == user_id, W.status.in_(OPEN))) or 0


def create_watch(db, user: D.User, shop: D.Shop, invoice_external_id: str, df: date, dt: date, tf: str, tt: str, mode: str, *,
                 actor: str, consent: bool = False, auto: bool = False, near_days: int | None = None) -> W:
    c = D.cfg(db)
    if not c.get("enabled", True):
        raise ServiceError("FEATURE_DISABLED", "Taymslot kuzatuvchi vaqtincha o'chirilgan")
    if shop.user_id != user.id or not shop.is_active:
        raise ServiceError("SHOP_FORBIDDEN", "Bu do'konga ruxsat yo'q")
    lim = BL.limits(db, user)
    if lim is None:
        raise ServiceError("PLAN_REQUIRED", "Xizmat siz uchun yopiq")
    if not BL.can_pay(db, user):
        raise ServiceError("NO_MONEY", "Balans yetarli emas")
    mode = (mode or "WATCH").upper()
    if mode not in ("WATCH", "BOOK"):
        raise ServiceError("BAD_INPUT", "Rejim: WATCH yoki BOOK")
    if mode == "BOOK" and not consent:
        raise ServiceError("CONSENT_REQUIRED", "Avtomatik band qilish uchun rozilik kerak")
    now = _now()
    df, dt, tf, tt = parse_window(df, dt, tf, tt, now)
    cap = int(lim.get("max_watches") or 0)
    if cap > 0 and active_count(db, user.id) >= cap:
        raise ServiceError("PLAN_LIMIT", f"Faol kuzatuvlar limiti: {cap}")
    ext = str(invoice_external_id)
    if db.scalar(select(W.id).where(W.shop_id == shop.id, W.status.in_(OPEN), W.invoice_external_id == ext).limit(1)) is not None:
        raise ServiceError("WATCH_EXISTS", "Bu nakladnoy uchun faol kuzatuv bor")
    try:
        row = fbo_invoice(db, shop.external_id, ext)                  # jonli tekshiruv: sloti bor aktni kuzatmaymiz
    except Exception as e:  # noqa: BLE001
        raise api_error(e) from None
    problem, old = invoice_problem(row), None
    if problem == "ALREADY_RESERVED" and not auto and inv_status(row) == "CREATED" and (updates(row) or 0) > 0 and reserved_start(row) is not None:
        # Slot allaqachon belgilangan (qo'lda yoki bot orqali), lekin Uzum'da o'zgartirish qolgan → surish kuzatuvi.
        # Necha marta surish mumkinligini Uzum hisoblaydi (remainingAmountOfUpdates); har surish — o'sha eski slot uchun bitta urinish.
        problem, old = None, (reserved_start(row), parse_ts((reserved(row) or {}).get("timeTo")))
    if problem:
        raise ServiceError(problem, STOP[problem].split(" Kuzatuv")[0])
    stock = row.get("stock") if isinstance(row.get("stock"), dict) else {}
    w = W(user_id=user.id, shop_id=shop.id, invoice_external_id=ext, invoice_number=str(row.get("invoiceNumber") or ext),
          stock_id=str(stock["id"]) if stock.get("id") is not None else None, stock_title=stock.get("title"), pool_source=stock.get("poolSource") or "FULLFILMENT",
          date_from=df, date_to=dt, time_from=tf, time_to=tt, mode=mode, idempotency_key=str(uuid.uuid4()), status="ACTIVE",
          checks=0, failures=0, forbidden_count=0, created_by=actor[:200], created_at=now, updated_at=now, next_check_at=now,
          qty=int(row["totalToStock"]) if str(row.get("totalToStock") or "").isdigit() else None)
    if mode == "BOOK":
        w.consent_at, w.consent_by = now, actor[:200]
    if old:
        w.moving_from, w.moving_to = old
    if near_days is not None:
        w.near_days = max(0, min(7, int(near_days)))
    db.add(w)
    db.flush()
    _log(w, "created", ("Avtomatik kuzatuv yaratildi" if auto else "Kuzatuv yaratildi") + (" (topilsa band qilish, rozilik berilgan)" if mode == "BOOK" else " (faqat xabar berish)"), now)
    audit(db, w, "TIMESLOT_AUTO_WATCH" if auto else "TIMESLOT_WATCH_CREATE", "success", actor,
          {"mode": mode, "dateFrom": df.isoformat(), "dateTo": dt.isoformat(), "timeFrom": tf, "timeTo": tt})
    ref = BL.referral_reward(db, user)                                # taklif qilingan foydalanuvchi sharti bajardi: do'kon ulangan + kuzatuv yoqildi
    if ref:
        audit(db, w, "REFERRAL_BONUS", "success", "system", {"inviter": ref[0].id, "amount": ref[1]}, user_id=user.id)
        emit(db, ref[0].id, "REF_BONUS", {"amount": ref[1], "balance": int(ref[0].balance or 0), "friend": user.name or user.username or str(user.tg_id)}, f"refbonus:{user.id}")
    db.commit()
    return w


def stop_watch(db, w: W, actor: str, code: str = "CANCELED") -> W:
    """Hech narsa o'chirilmaydi va Uzum'ga hech narsa yuborilmaydi. Ertaroq qidirilayotgan kuzatuvda faqat qidiruv to'xtaydi, bron qoladi."""
    if seeking(w):
        return stop_seeking(db, w, actor)
    if w.status == "BOOKING":
        raise ServiceError("BOOKING_IN_PROGRESS", "Band qilish jarayonda — natijani kuting")
    if w.status != "ACTIVE":
        raise ServiceError("NOT_ACTIVE", "Kuzatuv faol emas")
    _stop(db, w, db.get(D.Shop, w.shop_id), code, _now())
    audit(db, w, "TIMESLOT_WATCH_STOP", "success", actor, {"code": code})
    db.commit()
    return w


def stop_seeking(db, w: W, actor: str) -> W:
    if not seeking(w):
        raise ServiceError("NOT_SEEKING", "Bu kuzatuv ertaroq slot qidirmayapti")
    _seek_end(w, "DECLINED", _now())
    audit(db, w, "TIMESLOT_SEEK_STOP", "success", actor, {})
    db.commit()
    return w


def _hold(wid: int) -> threading.Lock | None:
    lk, end = _lock(wid), _clock.monotonic() + MOVE_LOCK_WAIT
    while not lk.acquire(blocking=False):
        if _clock.monotonic() >= end:
            return None
        _clock.sleep(0.1)
    return lk


def book_now(db, user: D.User, w: W, want: datetime | None, *, actor: str, is_near: bool = False) -> str:
    """«✅ Band qilish» tugmasi (bosish = tasdiq). Slotlar yangidan o'qiladi; slot hali bo'sh va oynaga (yoki near shartiga) mos bo'lishi kerak."""
    c = D.cfg(db)
    if not c.get("enabled", True):
        raise ServiceError("FEATURE_DISABLED", "Taymslot kuzatuvchi vaqtincha o'chirilgan")
    if not writes_enabled(db):
        raise ServiceError("WRITES_DISABLED", "Band qilish hozircha o'chirilgan")
    lim = BL.limits(db, user)
    if lim is None:
        raise ServiceError("PLAN_REQUIRED", "Obuna faol emas")
    if want is None:
        raise ServiceError("BAD_INPUT", "Slot vaqti noto'g'ri")
    lk = _hold(w.id)
    if lk is None:
        raise ServiceError("BUSY", "Kuzatuv hozir tekshirilmoqda — bir necha soniyadan keyin qayta bosing")
    try:
        db.refresh(w)
        if w.status != "ACTIVE":
            raise ServiceError("NOT_ACTIVE", "Kuzatuv faol emas")
        if not BL.booking_allowed(db, user, lim):
            raise ServiceError("NO_MONEY", "Balans yetarli emas")
        shop, now = db.get(D.Shop, w.shop_id), _now()
        try:
            slots = poll(db, w, shop, now)
        except Exception as e:  # noqa: BLE001
            raise api_error(e) from None
        fit = near if is_near else matches
        slot = next((s for s in slots if _same(s["from"], want) and fit(w, s["from"], s["to"], now) and _free(s)), None)
        if slot is None:
            raise ServiceError("SLOT_GONE", "Bu slot endi bo'sh emas yoki oraliqdan tashqarida")
        if is_near:
            _log(w, "found", f"{actor} tanlangan sanalardan keyingi slotni band qilishga ruxsat berdi", now)
        out = book(db, w, shop, slot, trigger="MANUAL", actor=actor, c=c, now=now)
        if out == "nomoney":
            raise ServiceError("NO_MONEY", "Balans yetarli emas")
        if out == "taken":
            raise ServiceError("SLOT_GONE", "Uzum bu slotni bermadi — uni boshqa sotuvchi olib ulgurgan. Kuzatuv davom etadi")
        if out in ("retry", "duplicate"):
            raise ServiceError(out.upper(), "Hozir band qilib bo'lmadi — birozdan keyin qayta bosing")
        return out
    finally:
        lk.release()


def move_now(db, user: D.User, w: W, want: datetime | None, *, actor: str) -> str:
    """«⏩ Ko'chirish» (bosish = tasdiq; bu oxirgi o'zgartirish bo'lishi mumkin). Kuzatuvchi o'zi hech qachon chaqirmaydi."""
    if not writes_enabled(db):
        raise ServiceError("WRITES_DISABLED", "Band qilish hozircha o'chirilgan")
    if BL.limits(db, user) is None:
        raise ServiceError("PLAN_REQUIRED", "Obuna faol emas")
    if want is None:
        raise ServiceError("BAD_INPUT", "Slot vaqti noto'g'ri")
    lk = _hold(w.id)
    if lk is None:
        raise ServiceError("BUSY", "Kuzatuv hozir tekshirilmoqda — bir necha soniyadan keyin qayta bosing")
    try:
        db.refresh(w)
        if not seeking(w):
            raise ServiceError("NOT_SEEKING", "Bu kuzatuv ertaroq slot qidirmayapti")
        out = move(db, w, db.get(D.Shop, w.shop_id), want, actor=actor)
        if out in ("retry", "duplicate"):
            raise ServiceError(out.upper(), "Hozir ko'chirib bo'lmadi — birozdan keyin qayta bosing")
        if out == "rejected":
            raise ServiceError("SLOT_GONE", "Uzum bu slotni bermadi — eski slot joyida qoldi")
        return out
    finally:
        lk.release()
