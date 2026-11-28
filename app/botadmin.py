"""Bot ichidagi admin menyusi (/admin) — faqat ADMIN_TELEGRAM_IDS dagilar uchun.
Admin paneldagi sozlamalar, foydalanuvchi balansi/huquqlari va qisqa statistika. Har chaqiruvda admin ekani qayta tekshiriladi.
Uzum login-paroli bu yerda so'ralmaydi: parolni Telegram orqali yuborish xavfsiz emas — u faqat admin panelda kiritiladi."""
from __future__ import annotations

import html
import time
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select

from app import billing as BL
from app import db as D
from app import tg as TG
from app import uzum as U
from app import watcher as TW
from app.texts import money

E = html.escape
# kalit: (nomi, tur, eng kichik, eng katta) — chegaralar admin paneldagi bilan bir xil
FIELDS = {
    "bookingPrice": ("1 ta surish narxi, so'm", int, 0, 10_000_000),
    "welcomeBonus": ("Yangi foydalanuvchiga bonus, so'm", int, 0, 10_000_000),
    "managerPhone": ("Menejer telefoni yoki emaili", str, 0, 200),
    "paymentText": ("To'lov ko'rsatmasi (botda «Balansni to'ldirish»)", str, 0, 2000),
    "supportContact": ("Yordam kontakti", str, 0, 200),
    "fboIntervalSeconds": ("Tekshiruv oralig'i, soniya", int, 3, 120),
    "fboSessionGapMs": ("So'rovlar orasi, ms", int, 100, 10000),
    "invoiceSyncSeconds": ("Nakladnoylar sinxroni, soniya", int, 30, 3600),
}
TOGGLES = {"enabled": "Xizmat", "writesEnabled": "Uzum'da band qilish"}


def allowed(u: D.User) -> bool:
    return u is not None and BL.is_admin(u) and not u.is_blocked


def _actor(u: D.User) -> str:
    return f"tg-admin:{u.tg_id}"


def _on(v) -> str:
    return "✅ yoqilgan" if v else "❌ o'chiq"


def home(db) -> tuple[str, dict]:
    c = D.cfg(db)
    return ("🛠 <b>Admin menyusi</b>\n\n"
            f"Xizmat: {_on(c.get('enabled', True))}\nBand qilish: {_on(c.get('writesEnabled'))}\n1 ta surish: <b>{money(BL.price(db))} so'm</b>",
            TG.kb([[("⚙️ Sozlamalar", "a:set"), ("📊 Statistika", "a:stats")], [("👥 Foydalanuvchini topish", "a:find"), ("🆕 Oxirgilar", "a:last")]]))


def settings_view(db) -> tuple[str, dict]:
    c = D.cfg(db)
    lines = ["⚙️ <b>Sozlamalar</b>", "", f"Xizmat: {_on(c.get('enabled', True))}", f"Uzum'da band qilish: {_on(c.get('writesEnabled'))}", ""]
    for k, (name, kind, _, _) in FIELDS.items():
        v = c.get(k)
        lines.append(f"{name}: <b>{money(v) if kind is int and k in ('bookingPrice', 'welcomeBonus') else E(str(v if v not in (None, '') else '—'))[:300]}</b>")
    rows = [[("Xizmat: " + ("o'chirish" if c.get("enabled", True) else "yoqish"), "a:t:enabled"),
             ("Band qilish: " + ("o'chirish" if c.get("writesEnabled") else "yoqish"), "a:t:writesEnabled")]]
    keys = list(FIELDS)
    rows += [[("✏️ " + FIELDS[k][0].split(",")[0][:28], f"a:e:{k}") for k in keys[i:i + 2]] for i in range(0, len(keys), 2)]
    rows.append([("⬅️ Orqaga", "a:home")])
    return "\n".join(lines), TG.kb(rows)


def stats_view(db) -> tuple[str, dict]:
    now, month = D.now(), BL.month_start()
    cnt = lambda q: db.scalar(q) or 0   # noqa: E731
    uz = U.session_state(db)
    tick = (getattr(db.get(D.Setting, "tick"), "value", None) or {}).get("at")
    ago = int((now - D.aware(datetime.fromisoformat(tick))).total_seconds()) if tick else None
    text = ("📊 <b>Statistika</b>\n\n"
            f"Foydalanuvchilar: <b>{cnt(select(func.count()).select_from(D.User))}</b> (7 kunda +{cnt(select(func.count()).select_from(D.User).where(D.User.created_at >= now - timedelta(days=7)))})\n"
            f"Ulangan do'konlar: <b>{cnt(select(func.count()).select_from(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None)))}</b>\n"
            f"Faol kuzatuvlar: <b>{cnt(select(func.count()).select_from(D.Watch).where(D.Watch.status.in_(TW.OPEN)))}</b>\n"
            f"Band qilingan (oy): <b>{cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == 'BOOKED', D.Booking.created_at >= month))}</b>\n"
            f"Tasdiqlanmagan: <b>{cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == 'UNCONFIRMED'))}</b>\n"
            f"Tushum (oy): <b>{money(-cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind.in_(('CHARGE', 'REFUND')), D.Payment.created_at >= month)))} so'm</b>\n"
            f"To'ldirishlar (oy): <b>{money(cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind == 'TOPUP', D.Payment.created_at >= month)))} so'm</b>\n"
            f"Balanslarda: <b>{money(cnt(select(func.coalesce(func.sum(D.User.balance), 0))))} so'm</b>\n\n"
            f"Uzum akkaunti: {'✅ ulangan' if uz.get('status') == 'VALID' else '❌ ' + E(str(uz.get('status')))}\n"
            f"Oxirgi tekshiruv: {'—' if ago is None else str(ago) + ' soniya oldin'}")
    return text, TG.kb([[("🔄 Yangilash", "a:stats"), ("⬅️ Orqaga", "a:home")]])


def user_view(db, x: D.User) -> tuple[str, dict]:
    shops = db.scalar(select(func.count()).select_from(D.Shop).where(D.Shop.user_id == x.id, D.Shop.is_active.is_(True))) or 0
    pays = list(db.scalars(select(D.Payment).where(D.Payment.user_id == x.id).order_by(D.Payment.id.desc()).limit(5)))
    text = (f"👤 <b>{E(x.name or '—')}</b>" + (f" @{E(x.username)}" if x.username else "") + f"\nTelegram ID: <code>{x.tg_id}</code>\n\n"
            f"Balans: <b>{money(x.balance)} so'm</b>\nDo'konlar: {shops} · Faol kuzatuvlar: {TW.active_count(db, x.id)}\n"
            f"Cheksiz tarif: {'✅' if x.is_unlimited else '—'}" + (" (admin)" if BL.is_admin(x) else "") + f"\nBloklangan: {'⛔ ha' if x.is_blocked else '—'}")
    if pays:
        text += "\n\n<b>Oxirgi harakatlar</b>\n" + "\n".join(
            f"{D.aware(p.created_at).astimezone(TW.TZ):%d.%m %H:%M} · {'+' if p.amount > 0 else ''}{money(p.amount)} · {E(p.note or p.kind)}" for p in pays)
    return text, TG.kb([[("➕ Balansni to'ldirish", f"a:b:{x.id}:p"), ("➖ Kamaytirish", f"a:b:{x.id}:m")],
                        [("♾ Cheksizni olib tashlash" if x.is_unlimited else "♾ Cheksiz tarif berish", f"a:f:{x.id}:u"),
                         ("Blokdan chiqarish" if x.is_blocked else "⛔ Bloklash", f"a:f:{x.id}:b")],
                        [("🔄 Yangilash", f"a:u:{x.id}"), ("⬅️ Orqaga", "a:home")]])


def find_user(db, q: str) -> D.User | None:
    q = q.strip().lstrip("@")
    if not q:
        return None
    if q.isdigit():
        return db.scalar(select(D.User).where(or_(D.User.tg_id == int(q), D.User.id == int(q))).order_by((D.User.tg_id == int(q)).desc()).limit(1)) \
            or db.scalar(select(D.User).where(D.User.tg_id == int(q)))
    s = f"%{q}%"
    return db.scalar(select(D.User).where(or_(D.User.username.ilike(s), D.User.name.ilike(s))).order_by(D.User.id.desc()).limit(1))


def on_command(db, u: D.User, cid: int) -> None:
    u.state = None
    db.commit()
    TG.send(cid, *home(db))


def on_callback(db, u: D.User, cq: dict, p: list[str]) -> None:
    if not allowed(u):
        return TG.answer(cq["id"], "Ruxsat yo'q", True)
    cid, mid = cq["message"]["chat"]["id"], cq["message"]["message_id"]
    act, arg = (p[0] if p else ""), (p[1] if len(p) > 1 else "")

    def show(text, markup=None):
        try:
            TG.edit(cid, mid, text, markup)
        except TG.TgError:
            TG.send(cid, text, markup)
        TG.answer(cq["id"])

    def ask(state: dict, text: str):
        u.state = state
        db.commit()
        TG.answer(cq["id"])
        TG.send(cid, text + "\n\nBekor qilish: /cancel")

    if act == "home":
        show(*home(db))
    elif act == "set":
        show(*settings_view(db))
    elif act == "stats":
        show(*stats_view(db))
    elif act == "t" and arg in TOGGLES:
        cur = bool(D.cfg(db).get(arg, arg == "enabled"))
        if arg == "writesEnabled" and not cur and (len(p) < 3 or p[2] != "y"):     # yoqish — tasdiq bilan
            return show("❓ <b>Band qilish yoqilsinmi?</b>\nBot foydalanuvchilar nomidan Uzum'da slot band qiladi va balansdan pul yechadi.",
                        TG.kb([[("✅ Ha, yoqish", "a:t:writesEnabled:y"), ("⬅️ Yo'q", "a:set")]]))
        D.set_cfg(db, {arg: not cur})
        TW.audit(db, None, "ADMIN_SETTINGS", "success", _actor(u), {arg: not cur})
        db.commit()
        show(*settings_view(db))
    elif act == "e" and arg in FIELDS:
        name, kind, lo, hi = FIELDS[arg]
        ask({"s": "adm_set", "k": arg}, f"✏️ <b>{E(name)}</b>\nYangi qiymatni yuboring" + (f" ({lo}–{money(hi)})." if kind is int else " (matn; bo'shatish uchun «-»)."))
    elif act == "find":
        ask({"s": "adm_find"}, "👥 Foydalanuvchining <b>Telegram ID</b> raqami, @username yoki ismini yuboring.")
    elif act == "last":
        rows = list(db.scalars(select(D.User).order_by(D.User.id.desc()).limit(10)))
        show("🆕 <b>Oxirgi foydalanuvchilar</b>", TG.kb([[(f"{(x.name or '—')[:22]} · {money(x.balance)}", f"a:u:{x.id}")] for x in rows] + [[("⬅️ Orqaga", "a:home")]]))
    elif act == "u" and arg.isdigit() and db.get(D.User, int(arg)) is not None:
        show(*user_view(db, db.get(D.User, int(arg))))
    elif act == "b" and arg.isdigit() and len(p) > 2 and p[2] in ("p", "m") and db.get(D.User, int(arg)) is not None:
        x = db.get(D.User, int(arg))
        ask({"s": "adm_bal", "uid": x.id, "sign": 1 if p[2] == "p" else -1},
            f"{'➕ To‘ldirish' if p[2] == 'p' else '➖ Kamaytirish'}: <b>{E(x.name or str(x.tg_id))}</b> (balans {money(x.balance)} so'm)\nSummani yuboring, so'mda. Izoh qo'shish mumkin: <code>50000 Click</code>")
    elif act == "f" and arg.isdigit() and len(p) > 2 and p[2] in ("u", "b") and db.get(D.User, int(arg)) is not None:
        x = db.get(D.User, int(arg))
        if p[2] == "b" and x.id == u.id:
            return TG.answer(cq["id"], "O'zingizni bloklay olmaysiz", True)
        attr = "is_unlimited" if p[2] == "u" else "is_blocked"
        setattr(x, attr, not getattr(x, attr))
        TW.audit(db, None, "ADMIN_USER_FLAGS", "success", _actor(u), {attr: getattr(x, attr)}, user_id=x.id)
        db.commit()
        show(*user_view(db, x))
    else:
        TG.answer(cq["id"], "Eskirgan tugma", True)


def on_text(db, u: D.User, cid: int, text: str) -> bool:
    """Admin holatidagi matn. -> True: xabar shu yerda ishlandi."""
    st = u.state or {}
    s = st.get("s") or ""
    if not s.startswith("adm_"):
        return False
    if not allowed(u):
        u.state = None
        db.commit()
        return False
    if s == "adm_set" and st.get("k") in FIELDS:
        k = st["k"]
        name, kind, lo, hi = FIELDS[k]
        if kind is int:
            raw = text.replace(" ", "").replace(" ", "")
            if not raw.isdigit() or not lo <= int(raw) <= hi:
                db.commit()
                TG.send(cid, f"Raqam kerak: {lo}–{money(hi)}. Qayta yuboring yoki /cancel")
                return True
            val = int(raw)
        else:
            val = "" if text.strip() == "-" else text.strip()[:hi]
        D.set_cfg(db, {k: val})
        TW.audit(db, None, "ADMIN_SETTINGS", "success", _actor(u), {} if k == "paymentText" else {k: val})
        u.state = None
        db.commit()
        TG.send(cid, f"✅ Saqlandi: {E(name)}")
        TG.send(cid, *settings_view(db))
        return True
    if s == "adm_find":
        x = find_user(db, text)
        if x is None:
            db.commit()
            TG.send(cid, "Topilmadi. Boshqa ID yoki @username yuboring, yoki /cancel")
            return True
        u.state = None
        db.commit()
        TG.send(cid, *user_view(db, x))
        return True
    if s == "adm_bal":
        x = db.get(D.User, int(st.get("uid") or 0))
        parts = text.replace(" ", " ").split(None, 1)
        raw = (parts[0] if parts else "").replace(" ", "").replace(",", "").replace("_", "")
        if x is None or not raw.isdigit() or int(raw) <= 0 or int(raw) > 1_000_000_000:
            db.commit()
            TG.send(cid, "Summa noto'g'ri. Masalan: <code>50000</code> yoki <code>50000 Click</code>. Bekor qilish: /cancel")
            return True
        amount = int(raw) * (1 if st.get("sign") == 1 else -1)
        try:
            BL.adjust_balance(db, x, amount, (parts[1].strip()[:300] if len(parts) > 1 else None) or "Admin (Telegram)", _actor(u))
        except BL.BillingError as e:
            db.rollback()
            TG.send(cid, f"❌ {E(e.message)}. Boshqa summa yuboring yoki /cancel")
            return True
        TW.audit(db, None, "ADMIN_BALANCE", "success", _actor(u), {"amount": amount}, user_id=x.id)
        if amount > 0:
            TW.emit(db, x.id, "BALANCE_TOPUP", {"amount": amount, "balance": x.balance}, f"topup:{x.id}:{time.time_ns()}")
        u.state = None
        db.commit()
        TG.send(cid, f"✅ Bajarildi: {'+' if amount > 0 else ''}{money(amount)} so'm")
        TG.send(cid, *user_view(db, x))
        return True
    u.state = None
    db.commit()
    return False
