"""To'lov modeli: obuna yo'q — har bir muvaffaqiyatli surish (slot band qilish) uchun balansdan narx yechiladi.
Narxni admin panelda admin belgilaydi (bookingPrice). Pul Uzum'ga yozishdan oldin band qilinadi va slot olinmasa darhol qaytariladi.
Admin belgilagan (is_unlimited) yoki ADMIN_TELEGRAM_IDS dagi foydalanuvchi — cheksiz: to'lov olinmaydi."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update

from app import db as D
from app.config import settings

OPEN_LIMITS = {"max_shops": 0, "max_watches": 0, "max_bookings": 0}


class BillingError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def is_admin(user: D.User) -> bool:
    return user.tg_id in settings.admin_telegram_ids


def unlimited(user: D.User) -> bool:
    return bool(user.is_unlimited) or is_admin(user)


def price(db) -> int:
    """Bitta surish narxi (so'm). 0 = bepul."""
    return max(0, int(D.cfg(db).get("bookingPrice") or 0))


def limits(db, user: D.User, now: datetime | None = None) -> dict | None:
    """None = xizmat yopiq (bloklangan). Obuna yo'q, shuning uchun do'kon va kuzatuvlar soni cheklanmaydi."""
    if user is None or user.is_blocked:
        return None
    return dict(OPEN_LIMITS, plan="Cheksiz" if unlimited(user) else "Har surish uchun to'lov")


def can_pay(db, user: D.User) -> bool:
    """Bitta surishga yetarli pul bormi (cheksiz foydalanuvchi — har doim)."""
    return user is not None and (unlimited(user) or int(user.balance or 0) >= price(db))


def booking_allowed(db, user: D.User, lim: dict | None = None) -> bool:
    lim = lim if lim is not None else limits(db, user)
    return lim is not None and can_pay(db, user)


def charge(db, user_id: int, note: str) -> int | None:
    """Surish narxini balansdan yechish. -> yechilgan summa (cheksiz / bepul bo'lsa 0) yoki None (pul yetmaydi).
    Shartli UPDATE: ikki jarayon bir vaqtda yechsa ham balans manfiy bo'lmaydi. Commit chaqiruvchida (himoya qatori bilan bitta tranzaksiya)."""
    user = db.get(D.User, user_id)
    if user is None:
        return None
    p = 0 if unlimited(user) else price(db)
    if p <= 0:
        return 0
    if db.execute(update(D.User).where(D.User.id == user_id, D.User.balance >= p).values(balance=D.User.balance - p)).rowcount != 1:
        return None
    db.refresh(user)
    db.add(D.Payment(user_id=user_id, kind="CHARGE", amount=-p, balance_after=user.balance, note=note[:500], actor="system"))
    return p


def refund(db, booking: D.Booking, note: str = "Qaytarildi: slot band qilinmadi") -> int:
    """Band qilinmagan urinish uchun yechilgan pulni qaytarish. Bir marta: qaytarilgach booking.price = 0."""
    p = int(booking.price or 0)
    if p <= 0:
        return 0
    user = db.get(D.User, booking.user_id)
    db.execute(update(D.User).where(D.User.id == booking.user_id).values(balance=D.User.balance + p))
    db.refresh(user)
    booking.price = 0
    db.add(D.Payment(user_id=booking.user_id, kind="REFUND", amount=p, balance_after=user.balance, note=note[:500], actor="system"))
    return p


def welcome(db, user: D.User) -> int:
    """Yangi foydalanuvchiga bir martalik bonus (admin panelda: welcomeBonus). -> berilgan summa."""
    amount = max(0, int(D.cfg(db).get("welcomeBonus") or 0))
    if user.trial_used or amount <= 0:
        return 0
    user.trial_used = True
    _pay(db, user, "BONUS", amount, "Xush kelibsiz bonusi", "system")
    return amount


def _pay(db, user: D.User, kind: str, amount: int, note: str | None, actor: str) -> D.Payment:
    user.balance = int(user.balance or 0) + int(amount)
    p = D.Payment(user_id=user.id, kind=kind, amount=int(amount), balance_after=user.balance, note=(note or None) and note[:500], actor=actor[:100])
    db.add(p)
    return p


def adjust_balance(db, user: D.User, amount: int, note: str | None, actor: str) -> D.Payment:
    if amount == 0:
        raise BillingError("BAD_AMOUNT", "Summa 0 bo'lmasligi kerak")
    if (user.balance or 0) + amount < 0:
        raise BillingError("NEGATIVE", "Balans manfiy bo'lib qoladi")
    p = _pay(db, user, "TOPUP" if amount > 0 else "ADJUST", amount, note, actor)
    db.commit()
    return p


def month_start() -> datetime:
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Tashkent")
    t = datetime.now(tz)
    return datetime(t.year, t.month, 1, tzinfo=tz)


def bookings_this_month(db, user_id: int) -> int:
    return db.scalar(select(func.count()).select_from(D.Booking).where(
        D.Booking.user_id == user_id, D.Booking.status.in_(("BOOKED", "UNCONFIRMED", "PENDING")), D.Booking.trigger != "MOVE",
        D.Booking.created_at >= month_start())) or 0
