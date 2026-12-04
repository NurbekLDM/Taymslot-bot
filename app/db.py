"""Baza: modellar va sessiya. Qatorlar hech qachon o'chirilmaydi (kuzatuv tarixi, band qilishlar, to'lovlar, audit)."""
from __future__ import annotations

from datetime import date, datetime, timezone, timedelta

from sqlalchemy import JSON, BigInteger, Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import DATA, settings


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def iso(d: datetime | None) -> str | None:
    d = aware(d)
    return d.isoformat() if d else None


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(32))
    lang: Mapped[str] = mapped_column(String(2), default="uz")
    balance: Mapped[int] = mapped_column(BigInteger, default=0)                 # so'm
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"))
    sub_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_used: Mapped[bool] = mapped_column(Boolean, default=False)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, default=False)          # admin bergan cheksiz tarif
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    chat_ok: Mapped[bool] = mapped_column(Boolean, default=True)                # bot bloklangan bo'lsa False
    state: Mapped[dict | None] = mapped_column(JSON)                            # botdagi suhbat holati
    note: Mapped[str | None] = mapped_column(Text)
    ref_by: Mapped[int | None] = mapped_column(Integer, index=True)             # kim taklif qilgan (users.id)
    ref_paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # taklif qiluvchiga bonus berilgan payt
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    price: Mapped[int] = mapped_column(BigInteger, default=0)
    days: Mapped[int] = mapped_column(Integer, default=30)
    max_shops: Mapped[int] = mapped_column(Integer, default=1)                  # 0 = cheksiz
    max_watches: Mapped[int] = mapped_column(Integer, default=5)                # 0 = cheksiz
    max_bookings: Mapped[int] = mapped_column(Integer, default=0)               # oyiga; 0 = cheksiz
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Payment(Base):
    """Balans harakati: to'ldirish (admin), tarif sotib olish, tuzatish."""
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))                               # TOPUP | ADJUST | CHARGE | REFUND | BONUS
    amount: Mapped[int] = mapped_column(BigInteger, default=0)                  # balansga ta'siri (+/-)
    balance_after: Mapped[int] = mapped_column(BigInteger, default=0)
    plan_id: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(500))
    actor: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Shop(Base):
    __tablename__ = "shops"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)   # None = uzilgan
    external_id: Mapped[str] = mapped_column(String(32), unique=True)                 # Uzum shopId
    name: Mapped[str | None] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # avto-taymslot qoidasi
    rule_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    rule_mode: Mapped[str] = mapped_column(String(8), default="BOOK")
    rule_days: Mapped[int] = mapped_column(Integer, default=14)
    rule_time_from: Mapped[str] = mapped_column(String(5), default="00:00")
    rule_time_to: Mapped[str] = mapped_column(String(5), default="23:59")
    rule_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_error: Mapped[str | None] = mapped_column(String(300))
    first_sync_done: Mapped[bool] = mapped_column(Boolean, default=False)
    session_id: Mapped[int | None] = mapped_column(Integer)                     # qaysi menejer akkaunti orqali ishlaydi (None = 1)
    move_to: Mapped[int | None] = mapped_column(Integer)                        # shu akkauntga ko'chirilmoqda: sotuvchi yangi raqamni menejer qilishi kutilmoqda
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Invoice(Base):
    """Kabinetdan o'qilgan nakladnoy (kesh) va unga bitta avtomatik urinish belgisi (mark)."""
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(32))
    number: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str | None] = mapped_column(String(40))
    reserved_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reserved_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updates_left: Mapped[int | None] = mapped_column(Integer)
    stock_title: Mapped[str | None] = mapped_column(String(300))
    stock_id: Mapped[str | None] = mapped_column(String(32))                    # ombor ID (slot statistikasi shu bo'yicha)
    qty: Mapped[int | None] = mapped_column(Integer)                            # nakladnoydagi tovar soni (totalToStock)
    mark: Mapped[str | None] = mapped_column(String(12))                        # None | ASKED | WATCH | SKIPPED | FAILED | DECLINED | OLD
    mark_code: Mapped[str | None] = mapped_column(String(40))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (Index("ux_invoice_shop_ext", "shop_id", "external_id", unique=True),)


class Watch(Base):
    __tablename__ = "watches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    invoice_external_id: Mapped[str] = mapped_column(String(32))
    invoice_number: Mapped[str | None] = mapped_column(String(64))
    stock_id: Mapped[str | None] = mapped_column(String(32))
    stock_title: Mapped[str | None] = mapped_column(String(300))
    pool_source: Mapped[str | None] = mapped_column(String(32))
    qty: Mapped[int | None] = mapped_column(Integer)                            # nakladnoydagi tovar soni
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    time_from: Mapped[str] = mapped_column(String(5))
    time_to: Mapped[str] = mapped_column(String(5))
    mode: Mapped[str] = mapped_column(String(8))                                # WATCH | BOOK
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_by: Mapped[str | None] = mapped_column(String(200))
    idempotency_key: Mapped[str] = mapped_column(String(36), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="ACTIVE")           # ACTIVE | BOOKING | BOOKED | STOPPED | EXPIRED | CANCELED
    stop_code: Mapped[str | None] = mapped_column(String(40))
    stop_message: Mapped[str | None] = mapped_column(String(500))
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checks: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    forbidden_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300))
    found_slots: Mapped[list | None] = mapped_column(JSON)
    found_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_key: Mapped[str | None] = mapped_column(String(40))
    near_notified_key: Mapped[str | None] = mapped_column(String(40))
    booked_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booked_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    moving_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # surish kuzatuvi: yaratilgan paytdagi (eski) slot
    moving_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    near_days: Mapped[int | None] = mapped_column(Integer)                      # oraliqdan keyin yana necha kun so'rab ko'riladi (None = standart)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seek_earlier: Mapped[bool] = mapped_column(Boolean, default=False)
    earlier_slots: Mapped[list | None] = mapped_column(JSON)
    earlier_notified_key: Mapped[str | None] = mapped_column(String(40))
    updates_left: Mapped[int | None] = mapped_column(Integer)
    seek_stop_code: Mapped[str | None] = mapped_column(String(40))
    log: Mapped[list | None] = mapped_column(JSON)
    created_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (Index("ix_watch_due", "status", "next_check_at"),)


class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    shop_id: Mapped[int] = mapped_column(Integer)
    target: Mapped[str] = mapped_column(String(80))
    watch_guard: Mapped[str | None] = mapped_column(String(60), unique=True)    # PENDING/BOOKED/UNCONFIRMED da to'ldirilgan; toza FAILED → NULL
    target_guard: Mapped[str | None] = mapped_column(String(120), unique=True)
    slot_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    slot_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(8))                             # AUTO | MANUAL | MOVE
    status: Mapped[str] = mapped_column(String(12))                             # PENDING | BOOKED | UNCONFIRMED | FAILED
    actor: Mapped[str | None] = mapped_column(String(200))
    uzum_ref: Mapped[str | None] = mapped_column(String(64))
    price: Mapped[int] = mapped_column(BigInteger, default=0)                   # shu urinish uchun balansdan yechilgan summa (qaytarilsa 0)
    error_code: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(String(500))
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Event(Base):
    """Telegram'ga yuboriladigan xabarlar navbati. dedupe_key UNIQUE — bitta hodisa bir marta."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON)
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="NEW", index=True)  # NEW | SENT | FAILED | SKIPPED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    watch_id: Mapped[int | None] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12))
    actor: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UzumSession(Base):
    """Uzum menejer akkaunti sessiyasi — har akkauntga bitta qator (Uzum limiti akkauntga: akkaunt ko'p bo'lsa tekshiruv tez). Tokenlar Fernet bilan shifrlangan."""
    __tablename__ = "uzum_session"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str | None] = mapped_column(String(200))                      # sotuvchiga ko'rsatiladigan raqam/email («shuni Menejer qiling»)
    ident: Mapped[str | None] = mapped_column(String(120))                      # Uzum'dagi akkaunt belgisi: bitta akkaunt ikki marta qo'shilmaydi
    access_token: Mapped[str | None] = mapped_column(Text)
    refresh_token: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="NONE")             # NONE | VALID | EXPIRED
    error: Mapped[str | None] = mapped_column(String(300))
    refresh_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict | None] = mapped_column(JSON)


class SlotOpening(Base):
    """Omborda bo'sh slot paydo bo'lgan payt (statistika: «7 kunda nechta slot bo'shadi»)."""
    __tablename__ = "slot_openings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_id: Mapped[str] = mapped_column(String(32))
    slot_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    slot_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))          # birinchi marta bo'sh ko'ringan vaqt
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    initial: Mapped[bool] = mapped_column(Boolean, default=False)               # kuzatuv boshlanganda allaqachon bo'sh edi — sanoqqa kirmaydi
    __table_args__ = (Index("ix_slot_opening_stock", "stock_id", "slot_from"), Index("ix_slot_opening_seen", "stock_id", "seen_at"))


class Lease(Base):
    """Bir vaqtda faqat bitta cron tick ishlashi uchun ijara qulfi (serverless'da jarayon ichidagi qulf yetmaydi)."""
    __tablename__ = "leases"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    owner: Mapped[str] = mapped_column(String(40), default="")
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def make_engine(url: str):
    sqlite = url.startswith("sqlite")
    if sqlite:
        DATA.mkdir(parents=True, exist_ok=True)
    if sqlite:
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
    else:
        # prepare_threshold=None: Neon/pgbouncer (transaction pooling) tayyorlangan so'rovlarni ko'tarmaydi. Kichik pool: serverless nusxa ko'p ulanish ochmasin.
        args = {"prepare_threshold": None} if "+psycopg" in url else {}
        eng = create_engine(url, connect_args=args, pool_pre_ping=True, pool_size=2, max_overflow=3, pool_recycle=240)
    if sqlite:
        @event.listens_for(eng, "connect")
        def _pragma(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return eng


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(engine, expire_on_commit=False)

DEFAULTS = {
    "enabled": True, "writesEnabled": settings.uzum_writes_enabled, "fboIntervalSeconds": 5, "fboSessionGapMs": 500, "fboMaxRps": 10,
    "invoiceSyncSeconds": 120, "seekEarlier": False, "bookingPrice": 20000, "welcomeBonus": 0, "managerPhone": settings.manager_phone,
    "paymentText": "To'lov uchun administratorga yozing.", "supportContact": "",
    "referralBonus": 0,                                               # taklif bonusi (so'm); 0 = dastur o'chiq
    "publicBookings": True,                                           # har surilgan nakladnoy haqida hamma foydalanuvchiga rasmli xabar
}


def cfg(db) -> dict:
    row = db.get(Setting, "app")
    return {**DEFAULTS, **((row.value if row else None) or {})}


def set_cfg(db, patch: dict) -> dict:
    row = db.get(Setting, "app")
    if row is None:
        row = Setting(key="app", value={})
        db.add(row)
    row.value = {**(row.value or {}), **patch}
    db.commit()
    return cfg(db)


SCHEMA = 6                                                            # model o'zgarganda oshiriladi → yetishmayotgan ustunlar qo'shiladi


def _add_missing_columns() -> None:
    """Jadval bor, ustun yo'q bo'lsa — ALTER TABLE ADD COLUMN (faqat qo'shadi, hech narsa o'chirmaydi)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}'))


def init_db() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        row = db.get(Setting, "schema")
        if row is None or int((row.value or {}).get("v") or 0) < SCHEMA:
            _add_missing_columns()
            if row is None:
                row = Setting(key="schema")
                db.add(row)
            row.value = {"v": SCHEMA}
            db.commit()


def lease_take(db, name: str, owner: str, seconds: float) -> bool:
    """Ijarani olish: bo'sh yoki muddati o'tgan bo'lsa True. Shartli UPDATE — ikki nusxa bir vaqtda ola olmaydi."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError
    t = now()
    if db.get(Lease, name) is None:
        try:
            db.add(Lease(name=name, owner="", until=t - timedelta(seconds=1)))
            db.commit()
        except IntegrityError:
            db.rollback()
    n = db.execute(update(Lease).where(Lease.name == name, Lease.until < t).values(owner=owner, until=t + timedelta(seconds=seconds))).rowcount
    db.commit()
    return n == 1


def lease_drop(db, name: str, owner: str) -> None:
    from sqlalchemy import update
    db.execute(update(Lease).where(Lease.name == name, Lease.owner == owner).values(until=now() - timedelta(seconds=1)))
    db.commit()
