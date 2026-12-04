"""Telegram bot: do'konni ulash, kuzatuv yaratish, slot xabarlari tugmalari bilan, /slot, balans.

Tugma xavfsizligi: taymslot tugmalarining callback_data si HMAC bilan imzolangan va 7 kun amal qiladi; bundan tashqari har bosishda
kuzatuv / nakladnoy bosgan foydalanuvchiniki ekani bazadan tekshiriladi. Bosish = tasdiq, lekin servisdagi barcha tekshiruvlar baribir ishlaydi."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app import accounts as AC
from app import auto as AU
from app import billing as BL
from app import botadmin as ADM
from app import card as CARD
from app import db as D
from app import tg as TG
from app import uzum as U
from app import watcher as TW
from app.config import settings
from app.texts import T, err, money, stop_reason, t

log = logging.getLogger("taymslot.bot")
TZ = TW.TZ
CB_TTL = timedelta(days=7)
E = html.escape
_DIG = "0123456789abcdefghijklmnopqrstuvwxyz"
HOUR_PRESETS = [("00:00", "23:59"), ("06:00", "12:00"), ("12:00", "18:00"), ("18:00", "23:59")]


# ─── imzolangan tugmalar ────────────────────────────────────────────────────────

def b36(n: int) -> str:
    n, s = max(0, int(n)), ""
    while True:
        n, r = divmod(n, 36)
        s = _DIG[r] + s
        if n == 0:
            return s


def _sig(body: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(settings.app_secret.encode(), ("tscb|" + body).encode(), hashlib.sha256).digest()[:9]).decode()


def cb(action: str, obj_id: int, slot: datetime | None = None, now: datetime | None = None) -> str:
    exp = int(((now or D.now()) + CB_TTL).timestamp() // 60)
    body = f"ts:{action}:{obj_id}:{b36(int(D.aware(slot).timestamp() // 60)) if slot else '0'}:{b36(exp)}"
    return f"{body}:{_sig(body)}"


def parse_cb(data: str, now: datetime | None = None) -> tuple[str, int, datetime | None] | str:
    """(harakat, id, slot) yoki xato kodi: 'bad' | 'old'."""
    parts = (data or "").split(":")
    if len(parts) != 6 or parts[0] != "ts":
        return "bad"
    body = ":".join(parts[:5])
    if not hmac.compare_digest(_sig(body), parts[5]):
        return "bad"
    try:
        oid, slot_min, exp = int(parts[2]), int(parts[3], 36), int(parts[4], 36)
    except ValueError:
        return "bad"
    if exp * 60 < (now or D.now()).timestamp():
        return "old"
    return parts[1], oid, (datetime.fromtimestamp(slot_min * 60, TW.timezone.utc) if slot_min else None)


# ─── yordamchilar ───────────────────────────────────────────────────────────────

def menu(lang: str) -> dict:
    return {"keyboard": [[{"text": t(lang, "m_slots")}, {"text": t(lang, "m_new")}], [{"text": t(lang, "m_shops")}, {"text": t(lang, "m_sub")}],
                         [{"text": t(lang, "m_ref")}], [{"text": t(lang, "m_help")}, {"text": t(lang, "m_lang")}]], "resize_keyboard": True}


def ref_link(u: D.User) -> str:
    return f"https://t.me/{TG.username()}?start=ref{u.id}"


def ref_view(db, u: D.User) -> tuple[str, dict | None]:
    """Do'st taklif qilish: shaxsiy havola, shart va natijalar."""
    from urllib.parse import quote
    L, a, link = u.lang, BL.referral_bonus(db), ref_link(u)
    share = {"inline_keyboard": [[{"text": t(L, "ref_share"), "url": f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(t(L, 'ref_share_text'))}"}]]}
    if a <= 0:
        return t(L, "ref_off", link=link), share
    st = BL.referral_stats(db, u.id)
    return t(L, "ref_view", a=money(a), cond=t(L, "ref_cond"), link=link, n=st["invited"], k=st["paid"], sum=money(st["total"])), share


def public_text(L: str, p: dict) -> str:
    """Hammaga boradigan «nakladnoy surildi» xabarining matni (rasm ostidagi izoh)."""
    n, new = E(str(p.get("invoice") or "")), f"{CARD.day_label(L, p.get('slotFrom'))}, {TW.parse_ts(p.get('slotFrom')).astimezone(TZ):%H:%M}" if p.get("slotFrom") else "—"
    lines = [t(L, "pub_head_moved" if p.get("movedFrom") else "pub_head_booked"), "",
             t(L, "pub_qty", q=money(p["qty"]), n=n) if p.get("qty") else t(L, "pub_noqty", n=n)]
    if p.get("movedFrom"):
        d = CARD.gain_days(p)
        lines.append(t(L, "pub_moved", old=CARD.day_label(L, p["movedFrom"], False), new=new) + (t(L, "pub_gain", d=d) if d > 0 else ""))
    else:
        lines.append(t(L, "pub_slot", new=new))
    return "\n".join(lines + ["", t(L, "pub_cta")])


_cards: dict[tuple, str] = {}                                         # (band qilish, til) → Telegram file_id: rasm bir marta yuklanadi


def send_public(u: D.User, p: dict, text: str) -> None:
    key = (p.get("bookingId"), p.get("slotFrom"), u.lang)
    fid = _cards.get(key)
    if fid is None:
        png = CARD.booked({**p, "bot": TG.username()}, u.lang)
        if png is None:                                               # Pillow yo'q yoki chizilmadi — matnning o'zi ketadi
            TG.send(u.tg_id, text)
            return
        res = TG.photo(u.tg_id, png, text)
        ph = (res or {}).get("photo") if isinstance(res, dict) else None
        if ph:
            if len(_cards) > 200:
                _cards.clear()
            _cards[key] = ph[-1]["file_id"]
        return
    TG.photo(u.tg_id, fid, text)


def dm(d) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return f"{d:%d.%m}"


def short(lang: str, s: dict) -> str:
    a, b = TW.parse_ts(s["from"]).astimezone(TZ), TW.parse_ts(s["to"]).astimezone(TZ)
    return f"{a:%d.%m %H:%M}–{b:%H:%M}"


def actor_of(u: D.User) -> str:
    return (u.name or u.username or str(u.tg_id))[:100]


def get_user(db, frm: dict) -> tuple[D.User, bool]:
    u = db.scalar(select(D.User).where(D.User.tg_id == int(frm["id"])))
    new = u is None
    if new:
        u = D.User(tg_id=int(frm["id"]), lang="ru" if str(frm.get("language_code") or "").startswith("ru") else "uz", balance=0)
        db.add(u)
        db.flush()
    u.username = frm.get("username")
    u.name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x)[:200] or u.name
    u.last_seen_at, u.chat_ok = D.now(), True
    return u, new


def my_shops(db, u: D.User) -> list[D.Shop]:
    return list(db.scalars(select(D.Shop).where(D.Shop.user_id == u.id, D.Shop.is_active.is_(True)).order_by(D.Shop.id)))


def _mode(lang: str, mode: str) -> str:
    return t(lang, "mode_book" if mode == "BOOK" else "mode_watch")


# ─── hodisa → xabar ─────────────────────────────────────────────────────────────

def render(db, ev: D.Event, u: D.User) -> tuple[str, dict | None] | None:
    """Matn va klaviatura YUBORISH paytida hisoblanadi: harakat endi ma'nosiz bo'lsa, tugmasiz yuboriladi."""
    L, p, ty = u.lang, ev.payload or {}, ev.type
    shop, n = E(str(p.get("shop") or "")), E(str(p.get("invoice") or ""))
    w = db.get(D.Watch, p["watchId"]) if p.get("watchId") else None
    slot = TW.slot_label(L, p.get("slotFrom"), p.get("slotTo"))
    slots = p.get("slots") or []
    lines = [f"• {TW.slot_label(L, s['from'], s['to'])}" for s in slots] if len(slots) > 1 else []
    writes = TW.writes_enabled(db)
    if ty == "TIMESLOT_INVOICE_NEW":
        inv = db.get(D.Invoice, p.get("invoiceId"))
        sh = db.get(D.Shop, inv.shop_id) if inv else None
        ok = inv is not None and inv.mark == "ASKED" and AU.waiting(inv) and sh is not None and not sh.rule_enabled and not AU.has_open_watch(db, sh.id, inv.external_id)
        text = t(L, "ev_new", n=n, shop=shop) + (f"\n{E(p['stock'])}" if p.get("stock") else "")
        return text, (TG.kb([[(t(L, "b_auto"), cb("b", inv.id))], [(t(L, "b_watch"), cb("w", inv.id)), (t(L, "b_no"), cb("n", inv.id))]]) if ok else None)
    if ty == "TIMESLOT_FOUND":
        is_near = bool(p.get("near"))
        if is_near:
            day = TW.slot_label(L, p.get("slotFrom")).rsplit(" ", 1)[0]
            text = t(L, "ev_near", day=day, slot=slot, shop=shop, n=n, df=dm(p["dateFrom"]), dt=dm(p["dateTo"]), tf=p["timeFrom"], tt=p["timeTo"], k=p.get("daysAfter") or 1)
        else:
            text = t(L, "ev_found", slot=slot, shop=shop, n=n)
        if lines:
            text += "\n" + "\n".join(lines) + "\n" + t(L, "ev_count", c=p.get("count") or len(slots))
        active = w is not None and w.status == "ACTIVE"
        can = active and writes and bool(p.get("canBook"))
        rows = []
        if can:
            text += "\n\n" + t(L, "ev_ask") + (" " + t(L, "ev_ask_near") if is_near else "")
            a = "j" if is_near else "k"
            rows = [[(t(L, "b_book") if len(slots) == 1 else f"✅ {short(L, s)}", cb(a, w.id, TW.parse_ts(s["from"])))] for s in slots[:TW.MSG_SLOTS]]
        elif p.get("notBookedReason"):
            text += "\n\n" + t(L, f"why_{p['notBookedReason']}")
        if active:
            rows.append([(t(L, "b_stop"), cb("s", w.id))])
        return text, (TG.kb(rows) if rows else None)
    if ty == "TIMESLOT_BOOKED":
        if p.get("movedFrom"):
            return t(L, "ev_moved", slot=slot, shop=shop, n=n, prev=TW.slot_label(L, p.get("movedFrom"), p.get("movedTo"))), None
        paid = db.scalar(select(D.Booking.price).where(D.Booking.watch_id == w.id, D.Booking.status == "BOOKED", D.Booking.trigger != "MOVE").limit(1)) if w is not None else 0
        return t(L, "ev_booked", slot=slot, shop=shop, n=n) + ("\n\n" + t(L, "charged", a=money(paid), b=money(u.balance)) if paid else ""), None
    if ty == "TIMESLOT_EARLIER":
        text = t(L, "ev_earlier", slot=slot, shop=shop, n=n, cur=TW.slot_label(L, p.get("bookedFrom"), p.get("bookedTo")))
        if lines:
            text += "\n" + "\n".join(lines) + "\n" + t(L, "ev_count_e", c=p.get("count") or len(slots))
        k = p.get("updatesLeft")
        text += "\n\n" + (t(L, "warn_last1") if k == 1 else t(L, "warn_lastn", k=k) if isinstance(k, int) and k > 1 else t(L, "warn_last"))
        if w is None or not TW.seeking(w):
            return text, None
        rows = [[(t(L, "b_move", s=short(L, s)), cb("m", w.id, TW.parse_ts(s["from"])))] for s in slots[:TW.MSG_SLOTS]] if writes and p.get("canMove") else []
        rows.append([(t(L, "b_no"), cb("x", w.id))])
        return text, TG.kb(rows)
    if ty == "TIMESLOT_STOPPED":
        return t(L, "ev_stopped", shop=shop, n=n, reason=E(stop_reason(L, p.get("code") or "", p.get("detail")))), None
    if ty == "TIMESLOT_EXPIRED":
        return t(L, "ev_expired", shop=shop, n=n), None
    if ty == "TIMESLOT_INACTIVE":
        return t(L, "ev_inactive", shop=shop), None
    if ty == "TIMESLOT_AUTO_STARTED":
        return t(L, "ev_auto", n=n, shop=shop, mode=_mode(L, p.get("mode") or "WATCH"), df=dm(p["dateFrom"]), dt=dm(p["dateTo"]), tf=p["timeFrom"], tt=p["timeTo"]), \
            (TG.kb([[(t(L, "b_stop"), cb("s", w.id))]]) if w is not None and w.status == "ACTIVE" else None)
    if ty == "SUB_INACTIVE":
        return t(L, "ev_sub"), None
    if ty == "SUB_SOON":
        return t(L, "ev_sub_soon", d=p.get("days")), None
    if ty == "BALANCE_TOPUP":
        return t(L, "ev_topup", a=money(p.get("amount")), b=money(p.get("balance"))), None
    if ty == "SUB_GRANT":
        return t(L, "ev_grant", until=E(str(p.get("until") or "—"))), None
    if ty == "PUBLIC_BOOKED":
        return public_text(L, p), None
    if ty == "REF_ANNOUNCE":
        a = BL.referral_bonus(db)
        return (t(L, "ev_ref_announce", a=money(a), cond=t(L, "ref_cond"), link=ref_link(u)), None) if a > 0 else None
    if ty == "REF_JOINED":
        a = BL.referral_bonus(db)
        return (t(L, "ev_ref_joined", name=E(str(p.get("name") or "—")), a=money(a)), None) if a > 0 else None
    if ty == "REF_BONUS":
        return t(L, "ev_ref_bonus", a=money(p.get("amount")), name=E(str(p.get("friend") or "—")), b=money(u.balance)), None
    if ty == "ADMIN_MESSAGE":
        return E(str(p.get("text") or "")) or ("" if p.get("copy") else "—"), None
    if ty == "MANAGER_CHANGE":
        return t(L, "ev_mgr_change", shops=E(", ".join(str(x) for x in p.get("shops") or [])), new=E(str(p.get("new") or "")), old=E(str(p.get("old") or ""))), None
    if ty == "MANAGER_MOVED":
        return t(L, "ev_mgr_moved", shop=shop, new=E(str(p.get("new") or "")), old=E(str(p.get("old") or ""))), None
    return None


def render_admin(ev: D.Event) -> str | None:
    p = ev.payload or {}
    if ev.type == "ADMIN_SESSION_DOWN":
        return f"🚨 <b>Uzum menejer sessiyasi ishlamayapti</b>\n{E(str(p.get('reason') or ''))}\nAdmin panel → Sozlamalar → Uzum ulanishi."
    if ev.type == "ADMIN_BOOKED":
        moved = p.get("movedFrom")
        lines = ["✅ <b>" + ("Slot surildi" if moved else "Slot olindi") + f"</b>: №{E(str(p.get('invoice') or ''))}",
                 f"🕒 {TW.slot_label('uz', TW.parse_ts(p.get('slotFrom')), TW.parse_ts(p.get('slotTo')))}"]
        if moved:
            lines.append(f"Avval: {TW.slot_label('uz', TW.parse_ts(moved), TW.parse_ts(p.get('movedTo')))}")
        lines += [f"🏪 {E(str(p.get('shop') or ''))} (ID {E(str(p.get('shopExt') or ''))})",
                  f"👤 {E(str(p.get('user') or '—'))} · <code>{p.get('tgId')}</code>",
                  f"💰 Yechildi: {money(int(p.get('price') or 0))} so'm"]
        return "\n".join(lines)
    if ev.type == "ADMIN_SHOP_CONNECTED":
        return f"🏪 Yangi do'kon ulandi: <b>{E(str(p.get('shop')))}</b> (ID {E(str(p.get('externalId')))})\nFoydalanuvchi: {E(str(p.get('user')))} · <code>{p.get('tgId')}</code>"
    return None


SILENT = {"TIMESLOT_AUTO_STARTED", "SUB_SOON"}


def dispatch(db, limit: int = 50) -> int:
    """Navbatdagi xabarlarni yuborish. 429 urinish hisobiga kirmaydi; bot bloklangan bo'lsa chat o'chiriladi; ko'pi bilan 3 urinish."""
    sent = 0
    for ev in list(db.scalars(select(D.Event).where(D.Event.status == "NEW").order_by(D.Event.id).limit(limit))):
        try:
            if ev.user_id == 0:
                text = render_admin(ev)
                for chat in (settings.admin_telegram_ids if text else ()):
                    try:
                        TG.send(chat, text)
                    except TG.TgError as e:
                        log.warning("admin xabari yuborilmadi: %s", e.description)
                ev.status, ev.sent_at = "SENT" if text else "SKIPPED", D.now()
                db.commit()
                continue
            u = db.get(D.User, ev.user_id)
            out = render(db, ev, u) if u is not None and u.chat_ok and not u.is_blocked else None
            if out is None:
                ev.status = "SKIPPED"
                db.commit()
                continue
            cp = (ev.payload or {}).get("copy") if ev.type == "ADMIN_MESSAGE" else None
            if cp:                                                        # rasmli / faylli umumiy xabar: adminning xabari aynan ko'chiriladi
                TG.copy(u.tg_id, cp["chat"], cp["mid"])
            elif ev.type == "PUBLIC_BOOKED":
                send_public(u, ev.payload or {}, out[0])
            else:
                TG.send(u.tg_id, out[0], out[1], silent=ev.type in SILENT)
            ev.status, ev.sent_at = "SENT", D.now()
            sent += 1
        except TG.TgError as e:
            if e.code == 429:
                db.commit()
                time.sleep(min(30, int(e.retry_after or 3)))
                break
            ev.attempts, ev.error = (ev.attempts or 0) + 1, e.description[:300]
            if e.permanent:
                ev.status = "FAILED"
                u = db.get(D.User, ev.user_id)
                if u is not None:
                    u.chat_ok = False
            elif ev.attempts >= 3:
                ev.status = "FAILED"
        except Exception:  # noqa: BLE001
            log.exception("xabar %s yuborilmadi", ev.id)
            ev.attempts = (ev.attempts or 0) + 1
            if ev.attempts >= 3:
                ev.status = "FAILED"
        db.commit()
    return sent


def remind_expiring(db) -> None:
    """Obuna yo'q (har surish uchun to'lov) — eslatadigan narsa qolmagan."""
    return None


def sender_loop(stop: threading.Event) -> None:
    last = 0.0
    while not stop.is_set():
        TW.wake.wait(timeout=3.0)
        TW.wake.clear()
        try:
            with D.SessionLocal() as db:
                dispatch(db)
                if time.monotonic() - last > 600:
                    last = time.monotonic()
                    remind_expiring(db)
        except Exception:  # noqa: BLE001
            log.exception("yuboruvchi sikl xatosi")
            time.sleep(2)


# ─── /slot ──────────────────────────────────────────────────────────────────────

def slot_view(db, u: D.User) -> tuple[str, dict | None]:
    L = u.lang
    shops = {s.id: s for s in my_shops(db, u)}
    ws = list(db.scalars(select(D.Watch).where(D.Watch.user_id == u.id, D.Watch.status.in_(("ACTIVE", "BOOKING", "BOOKED"))).order_by(D.Watch.id.desc()).limit(60)))
    active = [w for w in ws if w.status in TW.OPEN]
    seek = [w for w in ws if TW.seeking(w)]
    recent = [w for w in ws if w.status == "BOOKED" and not w.seek_earlier][:3]
    parts, rows = [t(L, "sl_title")], []
    writes = TW.writes_enabled(db)

    def sname(w):
        return E(shops[w.shop_id].name or "") if w.shop_id in shops else "—"
    if active:
        parts.append("\n" + t(L, "sl_active"))
        for w in active[:6]:
            if w.last_error:
                state = "⚠️ " + E(w.last_error)
            elif w.last_checked_at:
                state = t(L, "sl_checked", t=f"{D.aware(w.last_checked_at).astimezone(TZ):%H:%M:%S}", c=w.checks or 0)
            else:
                state = t(L, "sl_notyet")
            found = list(w.found_slots or [])[:TW.MSG_SLOTS] if w.status == "ACTIVE" else []
            if found:
                state += "\n   " + t(L, "sl_free", s=", ".join(short(L, s) for s in found))
            parts.append(t(L, "sl_row", n=E(w.invoice_number or ""), shop=sname(w), mode=_mode(L, w.mode), df=dm(w.date_from), dt=dm(w.date_to), tf=w.time_from, tt=w.time_to, state=state))
            if writes:
                rows += [[(f"✅ №{w.invoice_number}: {short(L, s)}", cb("k", w.id, TW.parse_ts(s["from"])))] for s in found[:2]]
            if w.status == "ACTIVE":
                rows.append([(t(L, "b_stop_n", n=w.invoice_number), cb("s", w.id))])
        if len(active) > 6:
            parts.append(t(L, "sl_more", n=len(active) - 6))
    if seek:
        parts.append("\n" + t(L, "sl_seek"))
        for w in seek[:4]:
            parts.append(t(L, "sl_booked", n=E(w.invoice_number or ""), shop=sname(w), slot=TW.slot_label(L, w.booked_from, w.booked_to)))
            if writes:
                rows += [[(f"⏩ №{w.invoice_number} → {short(L, s)}", cb("m", w.id, TW.parse_ts(s["from"])))] for s in list(w.earlier_slots or [])[:2]]
            rows.append([(t(L, "b_x_n", n=w.invoice_number), cb("x", w.id))])
    if recent:
        parts.append("\n" + t(L, "sl_recent"))
        parts += [t(L, "sl_booked", n=E(w.invoice_number or ""), shop=sname(w), slot=TW.slot_label(L, w.booked_from, w.booked_to)) for w in recent]
    waiting = [(s, i) for s in shops.values() if not s.rule_enabled for i in AU.waiting_invoices(db, s, 6)][:6]
    if waiting:
        parts.append("\n" + t(L, "sl_wait"))
        for s, i in waiting:
            parts.append(f"№{E(i.number or '')} · {E(s.name or '')}")
            rows.append([(t(L, "b_auto_n", n=i.number), cb("b", i.id)), (t(L, "b_watch_n", n=i.number), cb("w", i.id))])
    ruled = [E(s.name or "") for s in shops.values() if s.rule_enabled]
    if ruled:
        parts.append("\n" + t(L, "sl_rules", shops=", ".join(ruled)))
    if not (active or seek or waiting or recent):
        parts.append(t(L, "sl_empty"))
    return "\n".join(parts)[:3900], (TG.kb(rows[:40]) if rows else None)


# ─── bo'limlar ──────────────────────────────────────────────────────────────────

def shops_view(db, u: D.User) -> tuple[str, dict]:
    L, shops = u.lang, my_shops(db, u)
    text = t(L, "shops_title") + "\n\n" + ("\n".join(f"• {E(s.name or '')} (ID {s.external_id})" for s in shops) if shops else t(L, "shops_none"))
    return text, TG.kb([[(f"🏪 {s.name}", f"m:shop:{s.id}")] for s in shops] + [[(t(L, "b_addshop"), "m:addshop")]])


def shop_view(db, u: D.User, s: D.Shop) -> tuple[str, dict]:
    L = u.lang
    text = t(L, "shop_card", name=E(s.name or ""), ext=s.external_id, rule=t(L, "on" if s.rule_enabled else "off"), mode=_mode(L, s.rule_mode),
             days=s.rule_days, tf=s.rule_time_from, tt=s.rule_time_to)
    if s.rule_mode == "BOOK":
        text += "\n\n" + t(L, "rule_consent")
    rows = [[(t(L, "b_rule_off" if s.rule_enabled else "b_rule_on"), f"m:rule:{s.id}:toggle")], [(t(L, "b_rule_mode"), f"m:rule:{s.id}:mode"), (t(L, "b_rule_hours"), f"m:rule:{s.id}:hours")],
            [(t(L, "b_days", n=d), f"m:rule:{s.id}:d{d}") for d in (7, 14, 30)], [(t(L, "b_unlink"), f"m:unlink:{s.id}"), (t(L, "b_back"), "m:shops")]]
    return text, TG.kb(rows)


def sub_view(db, u: D.User) -> tuple[str, dict]:
    """Balans: qoldiq, bitta surish narxi, to'ldirish va harakatlar tarixi."""
    L = u.lang
    text = t(L, "sub", bal=money(u.balance), price=money(BL.price(db)), id=u.tg_id, shops=len(my_shops(db, u)), w=TW.active_count(db, u.id))
    if BL.unlimited(u):
        text += "\n\n" + t(L, "sub_unl")
    return text, TG.kb([[(t(L, "b_topup"), "m:topup")], [(t(L, "b_hist"), "m:hist")]])


def _wizard_invoices(db, u: D.User, s: D.Shop) -> tuple[str, dict]:
    L = u.lang
    try:
        AU.sync_shop(db, s, notify=False)                             # jonli: kabinetda hozirgina yaratilgan akt darhol ko'rinadi
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return err(L, TW.api_error(e).code), TG.kb([[(t(L, "b_refresh"), f"m:nw:{s.id}")]])
    invs = AU.pickable_invoices(db, s, 12)
    if not invs:
        seen = list(db.scalars(select(D.Invoice).where(D.Invoice.shop_id == s.id)))
        created = [i for i in seen if i.status == "CREATED"]
        why = t(L, "no_inv_why", total=len(seen), created=len(created), locked=sum(1 for i in created if not (i.updates_left or 0) > 0),
                watched=sum(1 for i in created if AU.has_open_watch(db, s.id, i.external_id)))
        return t(L, "no_inv", shop=E(s.name or "")) + "\n\n" + why, TG.kb([[(t(L, "b_refresh"), f"m:nw:{s.id}")]])

    def label(i: D.Invoice) -> str:                                   # sloti bor akt: hozirgi sanasi ko'rinadi (surish)
        if i.reserved_from is not None:
            return f"📦 №{i.number} · 📍 {D.aware(i.reserved_from).astimezone(TZ):%d.%m %H:%M}"
        return f"📦 №{i.number}" + (f" · {i.stock_title}" if i.stock_title else "")
    return t(L, "pick_inv", shop=E(s.name or "")), TG.kb([[(label(i), f"m:ni:{i.id}")] for i in invs]
                                                         + [[(t(L, "b_refresh"), f"m:nw:{s.id}")]])


CAL_DAYS = 60                                                        # kalendar shu kungacha (kuzatuv oralig'i chegarasi bilan bir xil)
MONTHS = {"uz": ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr", "Dekabr"],
          "ru": ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]}
WEEKDAYS = {"uz": ["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"], "ru": ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]}


def _cal_first(today: date) -> date:
    return today - timedelta(days=today.weekday())                   # shu haftaning dushanbasi


def _calendar(u: D.User, page: int = 0) -> tuple[str, dict]:
    """Sana tanlash: birinchi bosilgan kun — boshlanish, ikkinchisi — tugash. Har sahifada 3 hafta."""
    L, st = u.lang if u.lang in MONTHS else "uz", u.state or {}
    today = datetime.now(TZ).date()
    last = today + timedelta(days=CAL_DAYS)
    page = max(0, min(page, (last - _cal_first(today)).days // 21))
    start = _cal_first(today) + timedelta(days=21 * page)
    d1 = date.fromisoformat(st["d1"]) if st.get("d1") else None
    head = max(start, today)
    rows = [[(f"{MONTHS[L][head.month - 1]} {head.year}", "m:noop")], [(x, "m:noop") for x in WEEKDAYS[L]]]
    for week in range(3):
        row = []
        for i in range(7):
            d = start + timedelta(days=7 * week + i)
            if d < today or d > last:
                row.append(("·", "m:noop"))
                continue
            lab = f"{d.day}.{d.month}" if d.day == 1 else str(d.day)
            row.append((("✅" + lab) if d == d1 else lab, f"m:cd:{d:%Y%m%d}"))
        rows.append(row)
    rows.append([(t(L, "b_ndays", n=7), "m:nd:7"), (t(L, "b_ndays", n=14), "m:nd:14")])
    nav = ([("◀️", f"m:cal:{page - 1}")] if page > 0 else []) + ([(t(L, "b_next3"), f"m:cal:{page + 1}")] if start + timedelta(days=21) <= last else [])
    rows.append(nav)
    text = t(L, "cal_end", n=E(st.get("n") or ""), d=dm(d1)) if d1 else t(L, "cal_start", n=E(st.get("n") or ""))
    return text, TG.kb(rows)


def _own_invoice(db, u: D.User, inv_id) -> tuple[D.Invoice, D.Shop] | None:
    inv = db.get(D.Invoice, int(inv_id)) if str(inv_id).isdigit() else None
    s = db.get(D.Shop, inv.shop_id) if inv else None
    return (inv, s) if s is not None and s.user_id == u.id and s.is_active else None


def _hours_kb(L: str) -> dict:
    return TG.kb([[(t(L, "b_allday"), "m:nh:0")], [(f"{a}–{b}", f"m:nh:{i}") for i, (a, b) in enumerate(HOUR_PRESETS) if i], [(t(L, "b_custom_hours"), "m:nh:c")]])


def _mode_step(u: D.User) -> tuple[str, dict]:
    L, st = u.lang, u.state or {}
    return t(L, "pick_mode", n=E(st.get("n") or ""), df=dm(st["df"]), dt=dm(st["dt"]), tf=st["tf"], tt=st["tt"]), \
        TG.kb([[(t(L, "b_auto"), "m:nm:B")], [(t(L, "b_watch"), "m:nm:W")]])


def _stats_line(db, L: str, inv: D.Invoice, df: date, dt: date) -> str:
    """«Bu oraliqqa 7 kunda N ta slot bo'shadi, ko'pi soat …» — yig'ilgan kuzatuvlardan."""
    from app import slotstats
    s = slotstats.summary(db, inv.stock_id, df, dt, D.now())
    if s is None:
        return t(L, "cf_stats_none")
    if not s["count"]:
        return t(L, "cf_stats_zero")
    return t(L, "cf_stats", n=s["count"], h=slotstats.hours_text(s["hours"]))


def _confirm_step(db, u: D.User) -> tuple[str, dict | None]:
    """Boshlashdan oldingi xulosa: nima suriladi, qayerga, qancha turadi, Uzum'da nechta o'zgartirish qoladi."""
    L, st = u.lang, u.state or {}
    own = _own_invoice(db, u, st.get("inv"))
    if own is None:
        return t(L, "a_denied"), None
    inv, shop = own
    nx, book = int(st.get("nx") or 0), st.get("mode") == "B"
    price = 0 if BL.unlimited(u) else BL.price(db)
    left = inv.updates_left if inv.updates_left is not None else 1
    lines = [f"📦 <b>№{E(inv.number or '')}</b> · 🛒 {E(shop.name or '')}",
             t(L, "cf_now", cur=TW.slot_label(L, inv.reserved_from, inv.reserved_to)) if inv.reserved_from is not None else t(L, "cf_noslot"),
             t(L, "cf_range", df=dm(st["df"]), dt=dm(st["dt"]), tf=st["tf"], tt=st["tt"]) + (t(L, "cf_plus", n=nx) if nx else ""),
             _stats_line(db, L, inv, date.fromisoformat(st["df"]), date.fromisoformat(st["dt"])),
             t(L, "cf_mode_b" if book else "cf_mode_w"),
             t(L, "cf_free") if price <= 0 else t(L, "cf_pay", price=money(price), bal=money(u.balance)),
             t(L, "cf_updates", left=max(0, left - 1)), "", t(L, "cf_ask")]
    rows = [[(("✅ " if nx == n else "") + t(L, "b_plus", n=n), f"m:nx:{n}") for n in (1, 2, 3)],
            [(t(L, "b_go_move" if inv.reserved_from is not None else "b_go"), "m:go")],
            [(t(L, "b_edit_days"), "m:ne"), (t(L, "b_cancel"), "m:nc")]]
    return "\n".join(lines), TG.kb(rows)


def _after_dates(db, u: D.User) -> tuple[str, dict | None]:
    """Sanalar tanlangach: soat va rejim allaqachon tanlangan bo'lsa (kunlarni o'zgartirish) — to'g'ri xulosaga, aks holda soat tanlashga."""
    L, st = u.lang, u.state or {}
    if st.get("tf") and st.get("mode"):
        return _confirm_step(db, u)
    return t(L, "pick_hours", df=dm(st["df"]), dt=dm(st["dt"])), _hours_kb(L)


def _parse_dates(text: str) -> tuple[date, date] | None:
    m = re.match(r"^\s*(\d{1,2})[./](\d{1,2})(?:[./]\d{2,4})?\s*[-–—]\s*(\d{1,2})[./](\d{1,2})(?:[./]\d{2,4})?\s*$", text or "")
    if not m:
        return None
    today = datetime.now(TZ).date()
    try:
        a, b = date(today.year, int(m[2]), int(m[1])), date(today.year, int(m[4]), int(m[3]))
        if a < today - timedelta(days=180):
            a = a.replace(year=a.year + 1)
        while b < a:
            b = b.replace(year=b.year + 1)
    except ValueError:
        return None
    return a, b


def _parse_hours(text: str) -> tuple[str, str] | None:
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})\s*$", text or "")
    if not m:
        return None
    a, b = f"{int(m[1]):02d}:{m[2]}", f"{int(m[3]):02d}:{m[4]}"
    return (a, b) if TW._HHMM.match(a) and TW._HHMM.match(b) and a < b else None    # noqa: SLF001


# ─── xabarlar ───────────────────────────────────────────────────────────────────

def on_message(db, msg: dict) -> None:
    chat, frm = msg.get("chat") or {}, msg.get("from") or {}
    if chat.get("type") != "private" or not frm.get("id") or frm.get("is_bot"):
        return
    u, new = get_user(db, frm)
    L, text = u.lang, (msg.get("text") or "").strip()
    cid = chat["id"]
    if u.is_blocked:
        db.commit()
        TG.send(cid, t(L, "blocked"))
        return
    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if new or cmd == "/start":
        arg = text.split()[1] if cmd == "/start" and len(text.split()) > 1 else ""
        if new and arg.startswith("ref") and arg[3:].isdigit():       # taklif havolasi: faqat botga birinchi marta kirgan odam sanaladi
            inviter = db.get(D.User, int(arg[3:]))
            if inviter is not None and inviter.id != u.id and not inviter.is_blocked:
                u.ref_by = inviter.id
                TW.emit(db, inviter.id, "REF_JOINED", {"name": u.name or u.username or str(u.tg_id)}, f"refjoin:{u.id}")
        bonus = BL.welcome(db, u)
        u.state = None
        db.commit()
        TG.send(cid, t(L, "welcome") + "\n\n" + t(L, "price_note", price=money(BL.price(db))) + ("\n" + t(L, "bonus", a=money(bonus)) if bonus else "")
                + ("\n\n🛠 Admin menyusi: /admin" if ADM.allowed(u) else ""), menu(L))
        return
    if cmd == "/cancel":
        u.state = None
        db.commit()
        TG.send(cid, t(L, "cancelled"), menu(L))
        return
    labels = {k: T[k] for k in ("m_slots", "m_new", "m_shops", "m_sub", "m_help", "m_lang", "m_ref")}
    key = next((k for k, pair in labels.items() if text in pair), None)
    if cmd in ("/slot", "/slots", "/taymslot", "/timeslot"):
        key = "m_slots"
    elif cmd == "/help":
        key = "m_help"
    elif cmd in ("/taklif", "/ref", "/invite"):
        key = "m_ref"
    elif cmd == "/id":
        db.commit()
        TG.send(cid, f"ID: <code>{u.tg_id}</code>")
        return
    elif cmd == "/admin" and ADM.allowed(u):
        ADM.on_command(db, u, cid)
        return
    if key:
        u.state = None
        db.commit()
        if key == "m_slots":
            TG.send(cid, *slot_view(db, u))
        elif key == "m_shops":
            TG.send(cid, *shops_view(db, u))
        elif key == "m_sub":
            TG.send(cid, *sub_view(db, u))
        elif key == "m_ref":
            TG.send(cid, *ref_view(db, u))
        elif key == "m_help":
            c = D.cfg(db).get("supportContact")
            TG.send(cid, t(L, "help", support=t(L, "support", c=E(c)) if c else ""), menu(L))
        elif key == "m_lang":
            TG.send(cid, "Tilni tanlang / Выберите язык:", TG.kb([[("🇺🇿 O'zbekcha", "m:lang:uz"), ("🇷🇺 Русский", "m:lang:ru")]]))
        elif key == "m_new":
            start_new(db, u, cid)
        return
    if ADM.on_text(db, u, cid, text, msg.get("message_id"), msg):
        return
    st = u.state or {}
    s = st.get("s")
    if s == "shop_id":
        if not text.isdigit() or len(text) > 12:
            db.commit()
            TG.send(cid, t(L, "shop_id_bad"))
            return
        try:
            shop = AU.connect_shop(db, u, text)
        except TW.ServiceError as e:
            db.rollback()
            TG.send(cid, err(L, e.code, e.message))
            return
        u.state = None
        db.commit()
        TG.send(cid, t(L, "shop_ok", name=E(shop.name or "")), menu(L))
        return
    if s == "new_dates":
        d = _parse_dates(text)
        try:
            if d is None:
                raise TW.ServiceError("BAD_RANGE", "")
            df, dt, _, _ = TW.parse_window(d[0], d[1], "00:00", "23:59", D.now())
        except TW.ServiceError:
            db.commit()
            TG.send(cid, t(L, "bad_dates"))
            return
        u.state = {**st, "s": "new", "df": df.isoformat(), "dt": dt.isoformat()}
        db.commit()
        TG.send(cid, t(L, "pick_hours", df=dm(df), dt=dm(dt)), _hours_kb(L))
        return
    if s in ("new_hours", "rule_hours"):
        h = _parse_hours(text)
        if h is None:
            db.commit()
            TG.send(cid, t(L, "bad_hours"))
            return
        if s == "rule_hours":
            shop = db.get(D.Shop, st.get("shop") or 0)
            u.state = None
            if shop is not None and shop.user_id == u.id:
                AU.save_rule(db, shop, time_from=h[0], time_to=h[1], actor=actor_of(u))
                TG.send(cid, *shop_view(db, u, shop))
            db.commit()
            return
        u.state = {**st, "s": "new", "tf": h[0], "tt": h[1]}
        db.commit()
        TG.send(cid, *_mode_step(u))
        return
    db.commit()
    TG.send(cid, t(L, "unknown"), menu(L))


def start_new(db, u: D.User, cid: int) -> None:
    L = u.lang
    if BL.limits(db, u) is None:
        TG.send(cid, t(L, "no_sub"))
        return
    if not BL.can_pay(db, u):
        TG.send(cid, t(L, "no_money", price=money(BL.price(db)), bal=money(u.balance)), TG.kb([[(t(L, "b_topup"), "m:topup")]]))
        return
    shops = my_shops(db, u)
    if not shops:
        TG.send(cid, t(L, "need_shop"), TG.kb([[(t(L, "b_addshop"), "m:addshop")]]))
    elif len(shops) == 1:
        TG.send(cid, *_wizard_invoices(db, u, shops[0]))
    else:
        TG.send(cid, t(L, "pick_shop"), TG.kb([[(f"🏪 {s.name}", f"m:nw:{s.id}")] for s in shops]))


# ─── tugmalar ───────────────────────────────────────────────────────────────────

def on_callback(db, cq: dict) -> None:
    frm, msg, data = cq.get("from") or {}, cq.get("message") or {}, cq.get("data") or ""
    chat = msg.get("chat") or {}
    if not frm.get("id") or chat.get("type") != "private":
        TG.answer(cq["id"])
        return
    u, _ = get_user(db, frm)
    db.commit()
    if u.is_blocked:
        TG.answer(cq["id"], t(u.lang, "blocked"), True)
        return
    if data.startswith("ts:"):
        ts_callback(db, u, cq, data)
    elif data.startswith("m:"):
        menu_callback(db, u, cq, data.split(":")[1:])
    elif data.startswith("a:"):
        ADM.on_callback(db, u, cq, data.split(":")[1:])
    else:
        TG.answer(cq["id"])


def _same_obj(data: str, group: str, oid: int) -> bool:
    p = data.split(":")
    return len(p) == 6 and p[0] == "ts" and p[2] == str(oid) and (p[1] in "bwn") == (group == "inv")


def _done(cq: dict, result: str, group: str, oid: int) -> None:
    """Xabarni tahrirlash: asl matn + natija. Klaviaturada faqat BOSHQA obyektlarning tugmalari qoladi (/slot ro'yxati)."""
    msg = cq.get("message") or {}
    rows = [[b for b in row if not _same_obj(b.get("callback_data") or "", group, oid)] for row in (msg.get("reply_markup") or {}).get("inline_keyboard") or []]
    rows = [r for r in rows if r]
    try:
        TG.edit(msg["chat"]["id"], msg["message_id"], E(msg.get("text") or "") + "\n\n" + result, {"inline_keyboard": rows})
    except TG.TgError as e:
        log.info("xabar tahrirlanmadi: %s", e.description)
    answer_cb(cq["id"])


KEEP = {"NO_MONEY", "SLOT_GONE", "RETRY", "DUPLICATE", "UZUM_RATE_LIMIT", "UZUM_ERROR", "SESSION_EXPIRED", "MANAGER_REQUIRED", "PLAN_LIMIT", "BUSY", "PLAN_REQUIRED", "WRITES_DISABLED"}


def ts_callback(db, u: D.User, cq: dict, data: str) -> None:
    L = u.lang
    parsed = parse_cb(data)
    if isinstance(parsed, str):
        TG.answer(cq["id"], t(L, "a_bad" if parsed == "bad" else "a_old"), True)
        return
    a, oid, slot = parsed
    who = actor_of(u)
    try:
        if a in "bwn":
            own = _own_invoice(db, u, oid)
            if own is None:
                TG.answer(cq["id"], t(L, "a_denied"), True)
                return
            inv, shop = own
            if a == "n":
                inv.mark = "DECLINED"
                TW.audit(db, None, "TIMESLOT_INVOICE_DECLINE", "success", who, {"invoiceId": inv.id}, user_id=u.id)
                db.commit()
                _done(cq, t(L, "r_declined") + f" — {E(who)}", "inv", oid)
                return
            df, dt, tf, tt = AU.rule_window(shop, D.now())             # qoidadagi oyna; standart 14 kun, 00:00–23:59
            mode = "BOOK" if a == "b" else "WATCH"
            TW.create_watch(db, u, shop, inv.external_id, df, dt, tf, tt, mode, actor=who, consent=mode == "BOOK")
            inv.mark = "WATCH"
            db.commit()
            res = t(L, "r_auto_on" if a == "b" else "r_watch_on", df=dm(df), dt=dm(dt), tf=tf, tt=tt)
            if a == "b" and not TW.writes_enabled(db):
                res += t(L, "writes_off_note")
            _done(cq, res + f" — {E(who)}", "inv", oid)
            return
        w = db.get(D.Watch, oid)
        if w is None or w.user_id != u.id:
            TG.answer(cq["id"], t(L, "a_denied"), True)
            return
        if a == "s":
            TW.stop_watch(db, w, who)
            _done(cq, t(L, "r_seek_stopped" if w.status == "BOOKED" else "r_stopped") + f" — {E(who)}", "watch", oid)
        elif a == "x":
            TW.stop_seeking(db, w, who)
            _done(cq, t(L, "r_seek_stopped") + f" — {E(who)}", "watch", oid)
        elif a in "kj":
            TG.answer(cq["id"], "⏳")
            cq = {**cq, "id": ""}
            out = TW.book_now(db, u, w, slot, actor=who, is_near=a == "j")
            db.refresh(w)
            if out == "booked":
                res = t(L, "r_booked", slot=TW.slot_label(L, w.booked_from, w.booked_to))
            elif out == "unconfirmed":
                res = t(L, "r_unconfirmed")
            else:
                res = t(L, "r_ended", reason=E(stop_reason(L, w.stop_code or "", None)))
            _done(cq, res + f" — {E(who)}", "watch", oid)
        elif a == "m":
            TG.answer(cq["id"], "⏳")
            cq = {**cq, "id": ""}
            old = TW.slot_label(L, w.booked_from, w.booked_to)
            out = TW.move_now(db, u, w, slot, actor=who)
            db.refresh(w)
            if out == "moved":
                res = t(L, "r_moved", slot=TW.slot_label(L, w.booked_from, w.booked_to), old=old)
            elif out == "unconfirmed":
                res = t(L, "r_unconfirmed")
            else:
                res = E(TW.SEEK_STOP.get(w.seek_stop_code or "", w.seek_stop_code or "")) if L != "ru" else t(L, "r_seek_stopped")
            _done(cq, res + f" — {E(who)}", "watch", oid)
        else:
            TG.answer(cq["id"], t(L, "a_bad"), True)
    except TW.ServiceError as e:
        db.rollback()
        text = err(L, e.code, e.message)
        if e.code in KEEP:                                            # hech narsa hal bo'lmadi: faqat ogohlantirish, tugmalar qoladi
            if cq["id"]:
                TG.answer(cq["id"], text, True)
            else:
                TG.send(cq["message"]["chat"]["id"], "⚠️ " + text)
        else:
            _done(cq, "⚠️ " + text, "inv" if a in "bwn" else "watch", oid)


def answer_cb(cq_id: str, text: str | None = None, alert: bool = False) -> None:
    if cq_id:
        TG.answer(cq_id, text, alert)


def menu_callback(db, u: D.User, cq: dict, p: list[str]) -> None:
    L, cid, mid = u.lang, cq["message"]["chat"]["id"], cq["message"]["message_id"]
    act = p[0] if p else ""
    arg = p[1] if len(p) > 1 else ""

    def show(text, markup=None):
        try:
            TG.edit(cid, mid, text, markup)
        except TG.TgError:
            TG.send(cid, text, markup)
        TG.answer(cq["id"])

    def shop_of(x) -> D.Shop | None:
        s = db.get(D.Shop, int(x)) if str(x).isdigit() else None
        return s if s is not None and s.user_id == u.id and s.is_active else None
    try:
        if act == "lang" and arg in ("uz", "ru"):
            u.lang = arg
            db.commit()
            TG.answer(cq["id"])
            TG.send(cid, t(arg, "lang_set"), menu(arg))
        elif act == "shops":
            show(*shops_view(db, u))
        elif act == "addshop":
            if BL.limits(db, u) is None:
                return TG.answer(cq["id"], t(L, "no_sub"), True)
            u.state = {"s": "shop_id"}
            db.commit()
            TG.answer(cq["id"])
            TG.send(cid, t(L, "addshop", phone=E(U.phone(db, AC.pick(db)) or D.cfg(db).get("managerPhone") or t(L, "no_phone"))))
        elif act == "shop" and shop_of(arg):
            show(*shop_view(db, u, shop_of(arg)))
        elif act == "rule" and shop_of(arg):
            s, op = shop_of(arg), p[2] if len(p) > 2 else ""
            if op == "hours":
                u.state = {"s": "rule_hours", "shop": s.id}
                db.commit()
                TG.answer(cq["id"])
                return TG.send(cid, t(L, "ask_hours"))
            if op == "toggle":
                if not s.rule_enabled and BL.limits(db, u) is None:
                    return TG.answer(cq["id"], t(L, "no_sub"), True)
                AU.save_rule(db, s, enabled=not s.rule_enabled, actor=actor_of(u))
            elif op == "mode":
                AU.save_rule(db, s, mode="WATCH" if s.rule_mode == "BOOK" else "BOOK", actor=actor_of(u))
            elif op[:1] == "d" and op[1:].isdigit():
                AU.save_rule(db, s, days=int(op[1:]), actor=actor_of(u))
            show(*shop_view(db, u, s))
        elif act == "unlink" and shop_of(arg):
            show(t(L, "unlink_q", name=E(shop_of(arg).name or "")), TG.kb([[(t(L, "b_yes"), f"m:unlinkok:{arg}"), (t(L, "b_back"), f"m:shop:{arg}")]]))
        elif act == "unlinkok" and shop_of(arg):
            AU.disconnect_shop(db, shop_of(arg), actor_of(u))
            show(t(L, "unlinked"))
        elif act == "nw" and shop_of(arg):
            show(*_wizard_invoices(db, u, shop_of(arg)))
        elif act == "ni" and _own_invoice(db, u, arg):
            inv, _ = _own_invoice(db, u, arg)
            u.state = {"s": "new", "inv": inv.id, "n": inv.number}
            db.commit()
            show(*_calendar(u))
        elif act == "noop":
            TG.answer(cq["id"])
        elif act == "cal" and (u.state or {}).get("inv") and arg.isdigit():
            show(*_calendar(u, int(arg)))
        elif act == "cd" and (u.state or {}).get("inv") and len(arg) == 8 and arg.isdigit():
            st, today = u.state, datetime.now(TZ).date()
            try:
                day = date(int(arg[:4]), int(arg[4:6]), int(arg[6:]))
            except ValueError:
                return TG.answer(cq["id"], t(L, "a_bad"), True)
            if day < today or day > today + timedelta(days=CAL_DAYS):
                return TG.answer(cq["id"], t(L, "cal_bad"), True)
            page = (day - _cal_first(today)).days // 21
            if not st.get("d1"):                                      # birinchi bosish — boshlanish kuni
                u.state = {**st, "s": "new", "d1": day.isoformat()}
                db.commit()
                return show(*_calendar(u, page))
            df, dt = sorted((date.fromisoformat(st["d1"]), day))      # ikkinchi bosish — tugash kuni (tartibi farqsiz)
            try:
                df, dt, _, _ = TW.parse_window(df, dt, "00:00", "23:59", D.now())
            except TW.ServiceError:
                u.state = {k: v for k, v in st.items() if k != "d1"}
                db.commit()
                TG.answer(cq["id"], t(L, "cal_bad"), True)
                return
            u.state = {**{k: v for k, v in st.items() if k != "d1"}, "s": "new", "df": df.isoformat(), "dt": dt.isoformat()}
            db.commit()
            show(*_after_dates(db, u))
        elif act == "nd" and (u.state or {}).get("inv"):
            if arg == "c":
                u.state = {**u.state, "s": "new_dates"}
                db.commit()
                TG.answer(cq["id"])
                return TG.send(cid, t(L, "ask_dates"))
            today = datetime.now(TZ).date()
            df, dt = today, today + timedelta(days=max(1, min(60, int(arg))))
            u.state = {**{k: v for k, v in u.state.items() if k != "d1"}, "s": "new", "df": df.isoformat(), "dt": dt.isoformat()}
            db.commit()
            show(*_after_dates(db, u))
        elif act == "nh" and (u.state or {}).get("df"):
            if arg == "c":
                u.state = {**u.state, "s": "new_hours"}
                db.commit()
                TG.answer(cq["id"])
                return TG.send(cid, t(L, "ask_hours"))
            tf, tt = HOUR_PRESETS[int(arg)] if arg.isdigit() and int(arg) < len(HOUR_PRESETS) else HOUR_PRESETS[0]
            u.state = {**u.state, "s": "new", "tf": tf, "tt": tt}
            db.commit()
            show(*_mode_step(u))
        elif act == "nm" and (u.state or {}).get("tf"):
            u.state = {**u.state, "mode": "B" if arg == "B" else "W", "nx": int((u.state or {}).get("nx") or 0)}
            db.commit()
            show(*_confirm_step(db, u))
        elif act == "nx" and (u.state or {}).get("mode") and arg in ("1", "2", "3"):
            u.state = {**u.state, "nx": 0 if int(u.state.get("nx") or 0) == int(arg) else int(arg)}     # qayta bosish — bekor
            db.commit()
            show(*_confirm_step(db, u))
        elif act == "ne" and (u.state or {}).get("mode"):
            u.state = {k: v for k, v in u.state.items() if k not in ("df", "dt", "d1")}
            db.commit()
            show(*_calendar(u))
        elif act == "nc":
            u.state = None
            db.commit()
            show(t(L, "cancelled"))
        elif act == "go" and (u.state or {}).get("mode") and (u.state or {}).get("df"):
            st = u.state
            own = _own_invoice(db, u, st["inv"])
            if own is None:
                return TG.answer(cq["id"], t(L, "a_denied"), True)
            inv, shop = own
            mode = "BOOK" if st["mode"] == "B" else "WATCH"
            w = TW.create_watch(db, u, shop, inv.external_id, date.fromisoformat(st["df"]), date.fromisoformat(st["dt"]), st["tf"], st["tt"], mode,
                                actor=actor_of(u), consent=mode == "BOOK", near_days=int(st.get("nx") or 0))
            inv.mark, u.state = "WATCH", None
            db.commit()
            text = t(L, "created_book" if mode == "BOOK" else "created_watch", n=E(w.invoice_number or ""), df=dm(w.date_from), dt=dm(w.date_to), tf=w.time_from, tt=w.time_to)
            if TW.moving(w):
                text += "\n\n" + t(L, "moving_note", cur=TW.slot_label(L, w.moving_from, w.moving_to))
            if mode == "BOOK" and not TW.writes_enabled(db):
                text += t(L, "writes_off_note")
            show(text, TG.kb([[(t(L, "b_stop"), cb("s", w.id))]]))
        elif act == "hist":
            pays = list(db.scalars(select(D.Payment).where(D.Payment.user_id == u.id).order_by(D.Payment.id.desc()).limit(15)))
            body = "\n".join(f"{D.aware(x.created_at).astimezone(TZ):%d.%m %H:%M} · <b>{'+' if x.amount > 0 else ''}{money(x.amount)}</b> · {E(x.note or x.kind)}"
                             for x in pays) or t(L, "hist_none")
            show(t(L, "hist") + "\n\n" + body, TG.kb([[(t(L, "b_back"), "m:sub")]]))
        elif act == "sub":
            show(*sub_view(db, u))
        elif act == "topup":
            TG.answer(cq["id"])
            TG.send(cid, t(L, "topup", text=E(D.cfg(db).get("paymentText") or ""), id=u.tg_id))
        else:
            TG.answer(cq["id"], t(L, "a_old"), True)
    except TW.ServiceError as e:
        db.rollback()
        TG.answer(cq["id"], err(L, e.code, e.message), True)


# ─── polling ────────────────────────────────────────────────────────────────────

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tg-handler")
_user_locks: dict[int, threading.Lock] = {}


def handle_update(upd: dict) -> None:
    """Bitta update. Bitta foydalanuvchining update'lari ketma-ket (qulf), turli foydalanuvchilarniki parallel."""
    src = upd.get("message") or upd.get("callback_query") or upd.get("my_chat_member") or {}
    uid = int((src.get("from") or {}).get("id") or 0)
    with _user_locks.setdefault(uid, threading.Lock()):
        with D.SessionLocal() as db:
            try:
                if "message" in upd:
                    on_message(db, upd["message"])
                elif "callback_query" in upd:
                    on_callback(db, upd["callback_query"])
                elif "my_chat_member" in upd:
                    m = upd["my_chat_member"]
                    u = db.scalar(select(D.User).where(D.User.tg_id == uid))
                    if u is not None and (m.get("chat") or {}).get("type") == "private":
                        u.chat_ok = (m.get("new_chat_member") or {}).get("status") not in ("kicked", "left")
                        db.commit()
            except TG.TgError as e:
                db.rollback()
                log.warning("telegram xatosi: %s", e.description)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("update ishlovida xato")


def polling_loop(stop: threading.Event) -> None:
    if settings.telegram_mode != "live" or not settings.telegram_bot_token:
        log.warning("TELEGRAM_BOT_TOKEN berilmagan — bot ishga tushmadi (admin panel ishlaydi)")
        return
    api, offset = TG.api(), None
    try:
        api.call("deleteWebhook")
        api.call("setMyCommands", commands=[{"command": "slot", "description": "Taymslotlar"}, {"command": "start", "description": "Boshlash"},
                                            {"command": "help", "description": "Yordam"}, {"command": "cancel", "description": "Bekor qilish"}])
        log.info("bot ishga tushdi: @%s", (api.call("getMe") or {}).get("username"))
    except TG.TgError as e:
        log.error("bot ishga tushmadi: %s", e.description)
    while not stop.is_set():
        try:
            for upd in api.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query", "my_chat_member"]) or []:
                offset = upd["update_id"] + 1
                _pool.submit(handle_update, upd)
        except TG.TgError as e:
            log.warning("getUpdates: %s", e.description)
            stop.wait(min(30, int(e.retry_after or 3)))
        except Exception:  # noqa: BLE001
            log.exception("polling xatosi")
            stop.wait(3)
