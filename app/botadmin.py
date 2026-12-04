"""Bot ichidagi admin menyusi (/admin) — faqat ADMIN_TELEGRAM_IDS dagilar uchun.
Admin paneldagi sozlamalar, foydalanuvchi balansi/huquqlari va qisqa statistika. Har chaqiruvda admin ekani qayta tekshiriladi.
Uzum menejer akkauntiga kirish ham shu yerda: parol hech qayerda saqlanmaydi, logga yozilmaydi va parol yozilgan xabar darhol o'chiriladi."""
from __future__ import annotations

import html
import time
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select

from app import accounts as AC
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
    "referralBonus": ("Taklif bonusi, so'm", int, 0, 10_000_000),
    "managerPhone": ("Menejer telefoni yoki emaili", str, 0, 200),
    "paymentText": ("To'lov ko'rsatmasi (botda «Balansni to'ldirish»)", str, 0, 2000),
    "supportContact": ("Yordam kontakti", str, 0, 200),
    "fboIntervalSeconds": ("Tekshiruv oralig'i, soniya", int, 1, 120),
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
            TG.kb([[("⚙️ Sozlamalar", "a:set"), ("📊 Statistika", "a:stats")], [("👥 Foydalanuvchini topish", "a:find"), ("🆕 Oxirgilar", "a:last")],
                   [("🔑 Uzum akkaunt", "a:uz"), ("🔎 Diagnostika", "a:diag")], [("📣 Hammaga xabar", "a:bc")]]))


MEDIA = ("photo", "video", "animation", "document", "audio", "voice", "video_note", "sticker")


def bc_preview(db, text: str, who: str, media: bool = False) -> tuple[str, dict]:
    n = len(TW.audience(db, who))
    if media:
        pick = [[(("● " if k == who else "") + name, f"a:bcw:{k}")] for k, name in TW.AUDIENCES.items()]
        return (f"📣 <b>Umumiy xabar</b>\n\nOluvchilar: <b>{E(TW.AUDIENCES[who])}</b> — {n} ta\n\nFoydalanuvchi yuqoridagi xabarni aynan shunday ko'radi "
                "(«Forwarded from» yozuvisiz).\n\n⚠️ Yuborilguncha asl xabaringizni o'chirmang.\nAlmashtirish uchun yangisini yuboring.",
                TG.kb(pick + [[(f"✅ Yuborish ({n} ta)", "a:bcy"), ("✖️ Bekor qilish", "a:bcn")]]))
    pick = [[(("● " if k == who else "") + name, f"a:bcw:{k}")] for k, name in TW.AUDIENCES.items()]
    return (f"📣 <b>Umumiy xabar</b>\n\nOluvchilar: <b>{E(TW.AUDIENCES[who])}</b> — {n} ta\n\nFoydalanuvchi shunday ko'radi:\n———\n{E(text)}\n———\n\n"
            "Matnni almashtirish uchun yangisini yuboring.",
            TG.kb(pick + [[(f"✅ Yuborish ({n} ta)", "a:bcy"), ("✖️ Bekor qilish", "a:bcn")]]))


UZ_STATUS = {"VALID": "✅ ulangan", "EXPIRED": "❌ sessiya tugagan — qayta kirish kerak", "NONE": "❌ ulanmagan"}


def uzum_view(db) -> tuple[str, dict]:
    """Menejer akkauntlari holati (Uzum'dan jonli tekshiriladi)."""
    try:
        accs = U.accounts(db, live=True)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        accs = [{"id": 1, "status": "?", "error": str(e)[:200]}]
    out = ["🔑 <b>Uzum menejer akkauntlari</b>", "", "Har akkaunt soniyasiga ~1 so'rov ko'taradi: akkaunt ko'p bo'lsa slotlar tezroq tekshiriladi.", ""]
    for s in accs:
        out.append(f"<b>#{s['id']}</b> <code>{E(str(s.get('phone') or '—'))}</code> — {UZ_STATUS.get(s.get('status'), E(str(s.get('status'))))}")
        bits = [f"do'konlar: {s.get('shopCount', 0)}"]
        if s.get("moving"):
            bits.append(f"ko'chib kelmoqda: {s['moving']}")
        if s.get("shops") is not None:
            bits.append(f"ko'radi: {s['shops']}")
        exp = TW.parse_ts(s.get("expiresAt")) if s.get("expiresAt") else None
        if exp:
            bits.append(f"sessiya: {exp.astimezone(TW.TZ):%d.%m.%Y}" + (" (o'zi yangilanadi)" if s.get("refreshable") else ""))
        out.append("   " + " · ".join(bits))
        if s.get("error"):
            out.append(f"   Xato: <code>{E(str(s['error'])[:300])}</code>")
        if s.get("source") == "env":
            out.append("   Token serverdagi UZUM_SELLER_TOKEN sozlamasidan olinmoqda.")
    out += ["", "Yangi akkaunt qo'shilsa do'konlar o'zi teng taqsimlanadi, ko'chadigan sotuvchilarga xabar boradi."]
    return "\n".join(out), TG.kb([[("➕ Akkaunt qo'shish / qayta kirish", "a:ul")], [("🔄 Qayta tekshirish", "a:uz"), ("⬅️ Orqaga", "a:home")]])


def _forget(cid: int, mid: int | None) -> bool:
    """Maxfiy ma'lumot yozilgan xabarni chatdan o'chirish."""
    if not mid:
        return False
    try:
        TG.api().call("deleteMessage", chat_id=cid, message_id=mid)
        return True
    except TG.TgError:
        return False


def settings_view(db) -> tuple[str, dict]:
    c = D.cfg(db)
    lines = ["⚙️ <b>Sozlamalar</b>", "", f"Xizmat: {_on(c.get('enabled', True))}", f"Uzum'da band qilish: {_on(c.get('writesEnabled'))}", ""]
    for k, (name, kind, _, _) in FIELDS.items():
        v = c.get(k)
        lines.append(f"{name}: <b>{money(v) if kind is int and k in ('bookingPrice', 'welcomeBonus', 'referralBonus') else E(str(v if v not in (None, '') else '—'))[:300]}</b>")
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


def diag_home(db) -> tuple[str, dict]:
    shops = list(db.scalars(select(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None)).order_by(D.Shop.id.desc()).limit(12)))
    rows = [[(f"🏪 {(s.name or s.external_id)[:26]} · {s.external_id}", f"a:dg:{s.id}")] for s in shops]
    rows += [[("⚠️ Kuzatuvlar va xatolar", "a:dw")], [("⬅️ Orqaga", "a:home")]]
    return ("🔎 <b>Diagnostika</b>\n\nDo'konni tanlang — Uzum'dan nakladnoylar va slotlar <b>hozir</b> o'qib ko'riladi (faqat o'qish, hech narsa band qilinmaydi)."
            + ("" if shops else "\n\nUlangan do'kon yo'q."), TG.kb(rows))


def _uzum_error(e: Exception) -> str:
    kind, msg = TW.classify(e)
    status = getattr(e, "status", None)
    return f"❌ {E(kind)}" + (f" · HTTP {status}" if status else "") + f"\n<code>{E(str(msg)[:300])}</code>"


def diag_shop(db, shop: D.Shop) -> tuple[str, dict]:
    """Jonli tekshiruv: Uzum nakladnoylar ro'yxati nima qaytaryapti va bot ularni qanday tushunyapti."""
    from collections import Counter
    out = [f"🔎 <b>{E(shop.name or '')}</b> · ID <code>{E(shop.external_id)}</code>", ""]
    back = TG.kb([[("🔄 Qayta tekshirish", f"a:dg:{shop.id}"), ("⬅️ Orqaga", "a:diag")]])
    try:
        rows = U.invoice_page(db, shop.external_id, page=0, size=50)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return "\n".join([*out, "<b>Nakladnoylar ro'yxati</b>", _uzum_error(e)]), back
    out.append(f"<b>Nakladnoylar ro'yxati</b>: {len(rows)} ta (birinchi sahifa)")
    if not rows:
        out.append("Uzum bo'sh ro'yxat qaytardi. Menejer akkaunti shu do'konda nakladnoylarni ko'rmayapti yoki nakladnoy yo'q.")
        return "\n".join(out), back
    out.append("Holatlar: " + ", ".join(f"{E(k or '?')} × {n}" for k, n in Counter(TW.inv_status(r) for r in rows).most_common()))
    out.append("Maydonlar: <code>" + E(", ".join(sorted(str(k) for k in rows[0]))[:500]) + "</code>")
    out.append("")
    usable = None
    created = [r for r in rows if TW.inv_status(r) == "CREATED"]
    out.append("Bot faqat «CREATED» holatdagi nakladnoylar bilan ishlaydi — slot so'rovi faqat ular uchun yuboriladi:" if created
               else "«CREATED» holatdagi nakladnoy yo'q — bot ishlaydigan narsa topilmadi.")
    for r in created[:8]:
        res = TW.reserved(r)
        rem = r.get("remainingAmountOfUpdates", "yo'q")
        problem = TW.invoice_problem(r)
        movable = problem == "ALREADY_RESERVED" and TW.inv_status(r) == "CREATED" and (TW.updates(r) or 0) > 0
        verdict = "✅ slot kutyapti" if problem is None else "✅ surish mumkin" if movable else f"⛔ {problem}"
        if usable is None and (problem is None or movable):
            usable = r
        out.append(f"№{E(str(r.get('invoiceNumber') or r.get('id')))} · {E(TW.inv_status(r) or '?')} · slot: "
                   f"{TW.slot_label('uz', TW.parse_ts(res.get('timeFrom'))) if res and res.get('timeFrom') else '—'} · o'zgartirish: {E(str(rem))} · {verdict}")
    out.append("")
    if usable is None:
        out.append("<b>Slotlar</b>: tekshirilmadi — bot ishlata oladigan nakladnoy topilmadi (yuqoridagi ⛔ sabablarga qarang).")
        return "\n".join(out)[:3900], back
    stock = usable.get("stock") if isinstance(usable.get("stock"), dict) else {}
    try:
        if TW.rate_blocked(db, D.now()):
            wait = max(1, int((TW.rate_until(db) - D.now()).total_seconds()))
            out.append(f"<b>Slotlar</b>: hozir so'ralmadi — Uzum yaqinda 429 (so'rovlar limiti) qaytargan, bot yana {wait} soniya kutadi.")
            return "\n".join(out)[:3900], back
        slots = U.time_slots_get(db, shop.external_id, str(usable.get("id")), stock.get("poolSource") or "FULLFILMENT",
                                 TW.ms(D.now() + TW.SLOT_LEAD))
    except Exception as e:  # noqa: BLE001
        db.rollback()
        out += [f"<b>Slotlar</b> (№{E(str(usable.get('invoiceNumber') or usable.get('id')))})", _uzum_error(e)]
        return "\n".join(out)[:3900], back
    free = [s for s in slots if not isinstance(s.get("remainingCapacity"), int) or s["remainingCapacity"] > 0]
    out.append(f"<b>Slotlar</b> (№{E(str(usable.get('invoiceNumber') or usable.get('id')))}): Uzum {len(slots)} ta qaytardi, bo'sh: {len(free)} ta")
    if slots:
        out.append("Maydonlar: <code>" + E(", ".join(sorted(str(k) for k in slots[0]))[:300]) + "</code>")
        out += [f"• {TW.slot_label('uz', TW.parse_ts(s.get('timeFrom')), TW.parse_ts(s.get('timeTo')))} · qolgan: {E(str(s.get('remainingCapacity', '?')))}" for s in free[:6]]
    return "\n".join(out)[:3900], back


def diag_watches(db) -> tuple[str, dict]:
    c = D.cfg(db)
    out = ["⚠️ <b>Kuzatuvlar va xatolar</b>", "", f"Xizmat: {_on(c.get('enabled', True))} · Band qilish: {_on(c.get('writesEnabled'))}"]
    rate = getattr(db.get(D.Setting, "rate"), "value", None) or {}
    until = TW.rate_until(db)
    left = int((until - D.now()).total_seconds()) if until else 0
    out += [f"Uzum limiti (429): sekinlashuv ×{float(rate.get('f') or 1):.1f}" + (f" · pauza yana {left} s" if left > 0 else " · pauza yo'q"), ""]
    ws = list(db.scalars(select(D.Watch).where(D.Watch.status.in_(TW.OPEN)).order_by(D.Watch.id.desc()).limit(8)))
    out.append(f"<b>Faol kuzatuvlar</b>: {len(ws)} ta" + ("" if ws else " — hech kim kuzatuv yaratmagan"))
    for w in ws:
        last = (w.log or [{}])[-1]
        out.append(f"#{w.id} №{E(w.invoice_number or '')} · {w.date_from:%d.%m}–{w.date_to:%d.%m} · {'🤖' if w.mode == 'BOOK' else '🔔'} · tekshiruv: {w.checks or 0}"
                   + (f"\n   ❌ {E(w.last_error)}" if w.last_error else "") + (f"\n   {E(str(last.get('text'))[:160])}" if last.get("text") else ""))
    bad = list(db.scalars(select(D.Audit).where(D.Audit.status == "failed").order_by(D.Audit.id.desc()).limit(6)))
    out += ["", f"<b>Oxirgi xatolar</b>: {len(bad)} ta"]
    out += [f"{D.aware(a.created_at).astimezone(TW.TZ):%d.%m %H:%M} · {E(a.action)} · {E((a.error or '')[:160])}" for a in bad]
    stopped = list(db.scalars(select(D.Watch).where(D.Watch.status == "STOPPED").order_by(D.Watch.id.desc()).limit(4)))
    if stopped:
        out += ["", "<b>To'xtagan kuzatuvlar</b>"] + [f"#{w.id} №{E(w.invoice_number or '')} · {E(w.stop_code or '')}: {E((w.stop_message or '')[:140])}" for w in stopped]
    return "\n".join(out)[:3900], TG.kb([[("🔄 Yangilash", "a:dw"), ("⬅️ Orqaga", "a:diag")]])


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
    elif act == "uz":
        TG.answer(cq["id"], "Uzum'dan tekshirilmoqda…")
        show(*uzum_view(db))
    elif act == "ul":
        ask({"s": "adm_ul"}, "🔑 <b>Uzum'ga kirish</b>\n\nMenejer akkauntining <b>loginini</b> yuboring (telefon raqami yoki email).\n\n"
                             "Yangi akkaunt bo'lsa — qo'shiladi, bor akkaunt bo'lsa — sessiyasi yangilanadi.")
    elif act == "bc":
        ask({"s": "adm_bc"}, "📣 <b>Hammaga xabar</b>\n\nXabar matnini yoki rasm / video / faylni (izohi bilan) yuboring. Boshqa chatdan forward qilsangiz ham bo'ladi. "
                             "Yuborishdan oldin ko'rib, tasdiqlaysiz.")
    elif act in ("bcw", "bcy", "bcn"):
        st = u.state or {}
        if st.get("s") != "adm_bc2" or not (st.get("t") or st.get("c")):
            return TG.answer(cq["id"], "Eskirgan tugma", True)
        if act == "bcn":
            u.state = None
            db.commit()
            return show("Bekor qilindi.", TG.kb([[("⬅️ Admin menyusi", "a:home")]]))
        if act == "bcw" and arg in TW.AUDIENCES:
            u.state = {**st, "w": arg}
            db.commit()
            return show(*bc_preview(db, st.get("t") or "", arg, bool(st.get("c"))))
        if act == "bcy":
            u.state = None
            n = TW.broadcast(db, st.get("t") or "", st.get("w") or "all", _actor(u), copy=st.get("c"))
            return show(f"✅ Xabar {n} ta foydalanuvchiga navbatga qo'yildi. Bir necha soniya ichida yetib boradi.", TG.kb([[("⬅️ Admin menyusi", "a:home")]]))
        TG.answer(cq["id"], "Eskirgan tugma", True)
    elif act == "diag":
        show(*diag_home(db))
    elif act == "dw":
        show(*diag_watches(db))
    elif act == "dg" and arg.isdigit() and db.get(D.Shop, int(arg)) is not None:
        TG.answer(cq["id"], "Uzum'dan o'qilmoqda…")
        text, markup = diag_shop(db, db.get(D.Shop, int(arg)))
        TG.send(cid, text, markup)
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


def on_text(db, u: D.User, cid: int, text: str, mid: int | None = None, msg: dict | None = None) -> bool:
    """Admin holatidagi matn. -> True: xabar shu yerda ishlandi."""
    st = u.state or {}
    s = st.get("s") or ""
    if not s.startswith("adm_"):
        return False
    if not allowed(u):
        u.state = None
        db.commit()
        return False
    if s == "adm_ul":
        login = text.strip()[:200]
        _forget(cid, mid)
        u.state = {"s": "adm_up", "n": login}
        db.commit()
        TG.send(cid, "Endi <b>parolni</b> yuboring.\n\nParol hech qayerda saqlanmaydi; xabaringiz o'qilishi bilan chatdan o'chiriladi.\n\nBekor qilish: /cancel")
        return True
    if s == "adm_up":
        login, gone = str(st.get("n") or ""), _forget(cid, mid)              # avval o'chiriladi, keyin Uzum'ga yuboriladi
        u.state = None
        db.commit()
        try:
            sid, new = U.login(db, login, text)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            TW.audit(db, None, "ADMIN_UZUM_CONNECT", "failed", _actor(u), {"via": "bot"}, error=str(getattr(e, "message", e))[:300])
            db.commit()
            TG.send(cid, "❌ Kirib bo'lmadi: " + E(str(getattr(e, "message", e))[:300]) + ("" if gone else "\n\n⚠️ Parol yozilgan xabarni o'zingiz o'chirib qo'ying."),
                    TG.kb([[("🔁 Qayta urinish", "a:ul"), ("⬅️ Orqaga", "a:uz")]]))
            return True
        moved = AC.rebalance(db) if new else 0
        TW.audit(db, None, "ADMIN_UZUM_CONNECT", "success", _actor(u), {"via": "bot", "account": sid, "new": new, "movedUsers": moved})
        db.commit()
        TG.send(cid, (f"✅ Yangi akkaunt #{sid} qo'shildi. {moved} ta foydalanuvchiga raqamni almashtirish xabari yuborildi." if new else f"✅ Akkaunt #{sid} qayta ulandi.")
                + ("" if gone else "\n\n⚠️ Parol yozilgan xabarni o'zingiz o'chirib qo'ying."))
        TG.send(cid, *uzum_view(db))
        return True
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
        sent = TW.referral_announce(db, _actor(u)) if k == "referralBonus" else 0
        TG.send(cid, f"✅ Saqlandi: {E(name)}" + (f"\n📣 Taklif dasturi haqida e'lon {sent} ta foydalanuvchiga yuborildi." if sent else ""))
        TG.send(cid, *settings_view(db))
        return True
    if s in ("adm_bc", "adm_bc2") and mid and any((msg or {}).get(k) for k in MEDIA):
        u.state = {"s": "adm_bc2", "t": ((msg or {}).get("caption") or "")[:200], "c": {"chat": cid, "mid": mid}, "w": st.get("w") or "all"}
        db.commit()
        try:
            TG.copy(cid, cid, mid)                                        # admin o'zi ko'radi: foydalanuvchiga xuddi shunday boradi
        except TG.TgError as e:
            u.state = {"s": "adm_bc"}
            db.commit()
            TG.send(cid, f"Bu xabarni ko'chirib bo'lmadi: {E(e.description)}\nBoshqasini yuboring yoki /cancel")
            return True
        TG.send(cid, *bc_preview(db, "", u.state["w"], True))
        return True
    if s in ("adm_bc", "adm_bc2"):
        body = text.strip()[:3500]
        if not body:
            db.commit()
            TG.send(cid, "Matn bo'sh. Qayta yuboring yoki /cancel")
            return True
        u.state = {"s": "adm_bc2", "t": body, "w": st.get("w") or "all"}
        db.commit()
        TG.send(cid, *bc_preview(db, body, u.state["w"]))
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
