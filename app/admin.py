"""Admin panel API: foydalanuvchilar, balans, obuna, tariflar, kuzatuvlar, statistika, sozlamalar, Uzum ulanishi.
Kirish: ADMIN_LOGIN / ADMIN_PASSWORD → imzolangan cookie (HttpOnly, 12 soat). Uzum tokeni hech qachon brauzerga chiqmaydi."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select

from app import accounts as AC
from app import auto as AU
from app import billing as BL
from app import db as D
from app import uzum as U
from app import watcher as TW
from app import workers as WK
from app.config import DATA, settings

router = APIRouter()
COOKIE, TTL = "ts_admin", 12 * 3600
STATIC = Path(__file__).parent / "static"
_fails: dict[str, list[float]] = {}


def admin_password() -> str:
    """ADMIN_PASSWORD berilmagan bo'lsa, bir marta tasodifiy parol yaratilib data/admin_password.txt ga yoziladi."""
    if settings.admin_password:
        return settings.admin_password
    f = DATA / "admin_password.txt"
    if not f.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_urlsafe(12), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


def _sign(exp: int) -> str:
    return hmac.new(settings.app_secret.encode(), f"admin|{exp}".encode(), hashlib.sha256).hexdigest()


def get_db():
    with D.SessionLocal() as db:
        yield db


def auth(request: Request) -> str:
    v = request.cookies.get(COOKIE) or ""
    exp, _, sig = v.partition(".")
    if not exp.isdigit() or int(exp) < time.time() or not hmac.compare_digest(sig, _sign(int(exp))):
        raise HTTPException(401, "Kirish talab qilinadi")
    if request.method != "GET" and request.headers.get("x-requested-with") != "taymslot":     # CSRF: brauzer formasi bu sarlavhani qo'ya olmaydi
        raise HTTPException(403, "So'rov rad etildi")
    return settings.admin_login


def bad(e: Exception) -> HTTPException:
    return HTTPException(400, getattr(e, "message", None) or str(e))


PAGES = ("users", "watches", "shops", "payments", "referrals", "broadcast", "accounts", "settings", "audit")


@router.get("/")
def index():
    return FileResponse(STATIC / "admin.html", headers={"Cache-Control": "no-cache"})


for _p in PAGES:                                                      # har sahifaning o'z manzili bor: /users, /users/12, /watches/5 … (hammasi bitta ilova)
    router.add_api_route(f"/{_p}", index, methods=["GET"], include_in_schema=False)
    router.add_api_route(f"/{_p}/{{sub}}", index, methods=["GET"], include_in_schema=False)


@router.post("/api/login")
async def login(request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    recent = [x for x in _fails.get(ip, []) if x > time.time() - 600]
    if len(recent) >= 8:
        raise HTTPException(429, "Juda ko'p urinish — 10 daqiqadan keyin qayta urinib ko'ring")
    body = await request.json()
    ok = hmac.compare_digest(str(body.get("login") or ""), settings.admin_login) & hmac.compare_digest(str(body.get("password") or ""), admin_password())
    if not ok:
        _fails[ip] = [*recent, time.time()]
        raise HTTPException(401, "Login yoki parol noto'g'ri")
    exp = int(time.time()) + TTL
    response.set_cookie(COOKIE, f"{exp}.{_sign(exp)}", max_age=TTL, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return {"ok": True}


@router.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ─── statistika ─────────────────────────────────────────────────────────────────

def _tday(v):
    v = D.aware(v)
    return v.astimezone(TW.TZ).date() if v else None


@router.get("/api/stats")
def stats(db=Depends(get_db), _=Depends(auth)):
    now, c = D.now(), D.cfg(db)
    cnt = lambda q: db.scalar(q) or 0   # noqa: E731
    month = BL.month_start()
    since = (now - timedelta(days=29)).astimezone(TW.TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    week = now - timedelta(days=7)
    # 30 kunlik qatorlar: bitta so'rov bilan o'qib, Toshkent kuni bo'yicha yig'iladi
    keys = [(since + timedelta(days=i)).date() for i in range(30)]
    series = {k: {"day": f"{k:%d.%m}", "bookings": 0, "refused": 0, "users": 0, "revenue": 0, "topups": 0, "watches": 0} for k in keys}

    def add(day, field, n=1):
        if day in series:
            series[day][field] += n
    books = list(db.execute(select(D.Booking.created_at, D.Booking.status, D.Booking.user_id, D.Booking.shop_id).where(D.Booking.created_at >= since)))
    for at, st, _u, _s in books:
        if st == "BOOKED":
            add(_tday(at), "bookings")
        elif st == "FAILED":
            add(_tday(at), "refused")
    for (at,) in db.execute(select(D.User.created_at).where(D.User.created_at >= since)):
        add(_tday(at), "users")
    for (at,) in db.execute(select(D.Watch.created_at).where(D.Watch.created_at >= since)):
        add(_tday(at), "watches")
    for at, kind, amount in db.execute(select(D.Payment.created_at, D.Payment.kind, D.Payment.amount).where(D.Payment.created_at >= since, D.Payment.kind.in_(("CHARGE", "REFUND", "TOPUP")))):
        add(_tday(at), "topups" if kind == "TOPUP" else "revenue", int(amount or 0) if kind == "TOPUP" else -int(amount or 0))
    # urinishlar: yutilgan / rad etilgan
    ok_all = cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "BOOKED"))
    bad_all = cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "FAILED"))
    ok7 = sum(1 for at, st, *_ in books if st == "BOOKED" and D.aware(at) >= week)
    bad7 = sum(1 for at, st, *_ in books if st == "FAILED" and D.aware(at) >= week)
    # voronka
    users = cnt(select(func.count()).select_from(D.User))
    funnel = [["Botga kirgan", users],
              ["Do'kon ulagan", cnt(select(func.count(func.distinct(D.Shop.user_id))).where(D.Shop.user_id.is_not(None)))],
              ["Kuzatuv yoqqan", cnt(select(func.count(func.distinct(D.Watch.user_id))))],
              ["Slot olgan", cnt(select(func.count(func.distinct(D.Booking.user_id))).where(D.Booking.status == "BOOKED"))],
              ["Balans to'ldirgan", cnt(select(func.count(func.distinct(D.Payment.user_id))).where(D.Payment.kind == "TOPUP"))]]
    # qidiruv vaqti (band qilingan kuzatuvlar) va surilgan tovar
    waits = sorted(max(0, int((D.aware(b_) - D.aware(a_)).total_seconds())) for a_, b_ in
                   db.execute(select(D.Watch.created_at, D.Watch.booked_at).where(D.Watch.booked_at.is_not(None))) if a_ and b_)
    # slot qaysi soatda paydo bo'ladi (14 kun)
    hours = [0] * 24
    for (at,) in db.execute(select(D.SlotOpening.seen_at).where(D.SlotOpening.initial.is_(False), D.SlotOpening.seen_at >= now - timedelta(days=14))):
        hours[D.aware(at).astimezone(TW.TZ).hour] += 1
    # akkauntlar yuklamasi
    lanes = TW.lanes(db)
    base = int(c.get("fboIntervalSeconds") or 5)
    accounts = [{"id": r.id, "phone": U.phone(db, r.id), "status": r.status, "shops": U.shop_count(db, r.id), "lanes": float(lanes.get(r.id) or 0),
                 "interval": round(max(base, TW.REQ_GAP * float(lanes.get(r.id) or 0)), 1) if lanes.get(r.id) else None} for r in U.rows(db)]
    # eng faol foydalanuvchilar
    top = []
    for uid, n in db.execute(select(D.Booking.user_id, func.count()).where(D.Booking.status == "BOOKED").group_by(D.Booking.user_id).order_by(func.count().desc()).limit(6)):
        u = db.get(D.User, uid)
        top.append({"id": uid, "name": (u.name or u.username or str(u.tg_id)) if u else f"#{uid}", "bookings": n,
                    "paid": -cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.user_id == uid, D.Payment.kind.in_(("CHARGE", "REFUND"))))})
    recent = []
    for b_ in db.scalars(select(D.Booking).where(D.Booking.status.in_(("BOOKED", "FAILED", "UNCONFIRMED"))).order_by(D.Booking.id.desc()).limit(10)):
        w, u, sh = db.get(D.Watch, b_.watch_id), db.get(D.User, b_.user_id), db.get(D.Shop, b_.shop_id)
        recent.append({"id": b_.id, "watchId": b_.watch_id, "status": b_.status, "trigger": b_.trigger, "slot": TW.slot_label("uz", b_.slot_from, b_.slot_to),
                       "user": (u.name or u.username or str(u.tg_id)) if u else None, "userId": b_.user_id, "shop": sh.name if sh else None,
                       "invoice": w.invoice_number if w else None, "qty": w.qty if w else None, "error": b_.error, "createdAt": D.iso(b_.created_at)})
    ref_paid = cnt(select(func.count()).select_from(D.User).where(D.User.ref_paid_at.is_not(None)))
    tick = (getattr(db.get(D.Setting, "tick"), "value", None) or {}) if settings.serverless else None
    return {
        "users": users,
        "usersActive": cnt(select(func.count()).select_from(D.User).where(or_(D.User.balance > 0, D.User.is_unlimited.is_(True)), D.User.is_blocked.is_(False))),
        "usersNew7": cnt(select(func.count()).select_from(D.User).where(D.User.created_at >= week)),
        "usersSeen7": cnt(select(func.count()).select_from(D.User).where(D.User.last_seen_at >= week)),
        "usersLost": cnt(select(func.count()).select_from(D.User).where(D.User.chat_ok.is_(False))),
        "shops": cnt(select(func.count()).select_from(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None))),
        "watchesActive": cnt(select(func.count()).select_from(D.Watch).where(D.Watch.status.in_(TW.OPEN))),
        "watchesSeeking": cnt(select(func.count()).select_from(D.Watch).where(D.Watch.status == "BOOKED", D.Watch.seek_earlier.is_(True))),
        "watchesTotal": cnt(select(func.count()).select_from(D.Watch)),
        "bookingsMonth": cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "BOOKED", D.Booking.trigger != "MOVE", D.Booking.created_at >= month)),
        "bookingsTotal": cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "BOOKED", D.Booking.trigger != "MOVE")),
        "bookingsAuto": cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "BOOKED", D.Booking.trigger == "AUTO")),
        "unconfirmed": cnt(select(func.count()).select_from(D.Booking).where(D.Booking.status == "UNCONFIRMED")),
        "attempts": {"won": ok_all, "lost": bad_all, "won7": ok7, "lost7": bad7},
        "itemsMoved": cnt(select(func.coalesce(func.sum(D.Watch.qty), 0)).where(D.Watch.booked_at.is_not(None))),
        "searchMedianSec": waits[len(waits) // 2] if waits else None, "searchFastestSec": waits[0] if waits else None,
        "revenueMonth": -cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind.in_(("CHARGE", "REFUND")), D.Payment.created_at >= month)),
        "revenueTotal": -cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind.in_(("CHARGE", "REFUND")))),
        "bookingPrice": BL.price(db),
        "topupsMonth": cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind == "TOPUP", D.Payment.created_at >= month)),
        "topupsTotal": cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind == "TOPUP")),
        "bonusTotal": cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind == "BONUS")),
        "balances": cnt(select(func.coalesce(func.sum(D.User.balance), 0))),
        "eventsFailed": cnt(select(func.count()).select_from(D.Event).where(D.Event.status == "FAILED", D.Event.created_at >= now - timedelta(days=1))),
        "referrals": {"bonus": BL.referral_bonus(db), "invited": cnt(select(func.count()).select_from(D.User).where(D.User.ref_by.is_not(None))), "paid": ref_paid,
                      "total": cnt(select(func.coalesce(func.sum(D.Payment.amount), 0)).where(D.Payment.kind == "BONUS", D.Payment.note.like(BL.REF_NOTE + "%")))},
        "days": list(series.values()), "funnel": funnel, "hours": hours, "accounts": accounts, "top": top, "recent": recent,
        "writesEnabled": bool(c.get("writesEnabled")), "enabled": bool(c.get("enabled", True)),
        "uzum": U.session_state(db), "uzumMode": settings.uzum_mode, "telegram": settings.telegram_mode,
        "workers": {"fastAt": tick.get("at"), "syncAt": tick.get("at"), "checked": tick.get("total") or 0, "slow": 1.0} if tick is not None else
                   {"fastAt": D.iso(WK.state["fast_at"]), "syncAt": D.iso(WK.state["sync_at"]), "checked": WK.state["checked"], "slow": round(TW._slow["f"], 2)},   # noqa: SLF001
    }


@router.get("/api/referrals")
def referrals(db=Depends(get_db), _=Depends(auth)):
    """Taklif dasturi: kim nechta odam taklif qilgan va taklif qilinganlar shartni bajarganmi."""
    name = lambda u: (u.name or u.username or str(u.tg_id)) if u else None   # noqa: E731
    inviters = []
    for uid, n in db.execute(select(D.User.ref_by, func.count()).where(D.User.ref_by.is_not(None)).group_by(D.User.ref_by).order_by(func.count().desc()).limit(100)):
        st = BL.referral_stats(db, uid)
        inviters.append({"id": uid, "name": name(db.get(D.User, uid)), "invited": n, "paid": st["paid"], "total": st["total"]})
    invited = []
    for u in db.scalars(select(D.User).where(D.User.ref_by.is_not(None)).order_by(D.User.id.desc()).limit(200)):
        invited.append({"id": u.id, "name": name(u), "by": u.ref_by, "byName": name(db.get(D.User, u.ref_by)), "createdAt": D.iso(u.created_at), "paidAt": D.iso(u.ref_paid_at),
                        "shops": db.scalar(select(func.count()).select_from(D.Shop).where(D.Shop.user_id == u.id, D.Shop.is_active.is_(True))) or 0,
                        "watches": db.scalar(select(func.count()).select_from(D.Watch).where(D.Watch.user_id == u.id)) or 0})
    c = D.cfg(db)
    return {"bonus": BL.referral_bonus(db), "announced": bool(c.get("referralAnnounced")), "inviters": inviters, "invited": invited}


# ─── foydalanuvchilar ───────────────────────────────────────────────────────────

def user_dict(db, u: D.User, full: bool = False) -> dict:
    lim = BL.limits(db, u)
    out = {"id": u.id, "tgId": u.tg_id, "username": u.username, "name": u.name, "lang": u.lang, "balance": u.balance or 0,
           "plan": "Cheksiz" if BL.unlimited(u) else None, "canPay": BL.can_pay(db, u),
           "active": lim is not None, "isUnlimited": bool(u.is_unlimited), "isAdmin": BL.is_admin(u), "isBlocked": bool(u.is_blocked), "chatOk": bool(u.chat_ok),
           "note": u.note, "createdAt": D.iso(u.created_at), "lastSeenAt": D.iso(u.last_seen_at), "refBy": u.ref_by, "refPaidAt": D.iso(u.ref_paid_at),
           "shops": db.scalar(select(func.count()).select_from(D.Shop).where(D.Shop.user_id == u.id, D.Shop.is_active.is_(True))) or 0,
           "watches": TW.active_count(db, u.id)}
    if full:
        out["shopList"] = [shop_dict(db, s) for s in db.scalars(select(D.Shop).where(D.Shop.user_id == u.id).order_by(D.Shop.id))]
        out["watchList"] = [watch_dict(db, w) for w in db.scalars(select(D.Watch).where(D.Watch.user_id == u.id).order_by(D.Watch.id.desc()).limit(30))]
        out["payments"] = [pay_dict(db, p) for p in db.scalars(select(D.Payment).where(D.Payment.user_id == u.id).order_by(D.Payment.id.desc()).limit(30))]
        out["bookingsMonth"] = BL.bookings_this_month(db, u.id)
        inviter = db.get(D.User, u.ref_by) if u.ref_by else None
        out["refByName"] = (inviter.name or inviter.username or str(inviter.tg_id)) if inviter else None
        out["referrals"] = BL.referral_stats(db, u.id)
        out["limits"] = lim
    return out


def shop_dict(db, s: D.Shop) -> dict:
    u = db.get(D.User, s.user_id) if s.user_id else None
    return {"id": s.id, "externalId": s.external_id, "name": s.name, "userId": s.user_id, "user": (u.name or u.username or str(u.tg_id)) if u else None,
            "isActive": s.is_active, "ruleEnabled": s.rule_enabled, "ruleMode": s.rule_mode, "ruleDays": s.rule_days, "ruleTime": f"{s.rule_time_from}–{s.rule_time_to}",
            "syncedAt": D.iso(s.synced_at), "syncError": s.sync_error, "createdAt": D.iso(s.created_at)}


def watch_dict(db, w: D.Watch, full: bool = False) -> dict:
    s, u = db.get(D.Shop, w.shop_id), db.get(D.User, w.user_id)
    out = {"id": w.id, "userId": w.user_id, "user": (u.name or u.username or str(u.tg_id)) if u else None, "shop": s.name if s else None, "invoice": w.invoice_number,
           "dateFrom": w.date_from.isoformat(), "dateTo": w.date_to.isoformat(), "timeFrom": w.time_from, "timeTo": w.time_to, "mode": w.mode, "status": w.status,
           "seeking": TW.seeking(w), "stopCode": w.stop_code, "stopMessage": w.stop_message, "lastCheckedAt": D.iso(w.last_checked_at), "checks": w.checks or 0,
           "lastError": w.last_error, "found": len(w.found_slots or []), "booked": TW.slot_label("uz", w.booked_from, w.booked_to) if w.booked_from else None,
           "createdAt": D.iso(w.created_at), "createdBy": w.created_by}
    if full:
        out["log"] = list(w.log or [])[::-1]
        out["bookings"] = [{"id": b.id, "status": b.status, "trigger": b.trigger, "slot": TW.slot_label("uz", b.slot_from, b.slot_to), "actor": b.actor,
                            "error": b.error, "createdAt": D.iso(b.created_at)} for b in db.scalars(select(D.Booking).where(D.Booking.watch_id == w.id).order_by(D.Booking.id))]
    return out


def pay_dict(db, p: D.Payment) -> dict:
    u = db.get(D.User, p.user_id)
    return {"id": p.id, "userId": p.user_id, "user": (u.name or u.username or str(u.tg_id)) if u else None, "kind": p.kind, "amount": p.amount,
            "balanceAfter": p.balance_after, "note": p.note, "actor": p.actor, "createdAt": D.iso(p.created_at)}


def _user(db, uid: int) -> D.User:
    u = db.get(D.User, uid)
    if u is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    return u


@router.get("/api/users")
def users(q: str = "", filter: str = "all", page: int = 0, db=Depends(get_db), _=Depends(auth)):
    now, st = D.now(), select(D.User)
    if q.strip():
        s = f"%{q.strip().lstrip('@')}%"
        cond = [D.User.username.ilike(s), D.User.name.ilike(s), D.User.phone.ilike(s)]
        if q.strip().isdigit():
            cond += [D.User.tg_id == int(q.strip()), D.User.id == int(q.strip())]
        st = st.where(or_(*cond))
    if filter == "active":
        st = st.where(or_(D.User.balance > 0, D.User.is_unlimited.is_(True)), D.User.is_blocked.is_(False))
    elif filter == "expired":
        st = st.where(D.User.balance <= 0, D.User.is_unlimited.is_(False))
    elif filter == "blocked":
        st = st.where(D.User.is_blocked.is_(True))
    elif filter == "unlimited":
        st = st.where(D.User.is_unlimited.is_(True))
    total = db.scalar(select(func.count()).select_from(st.subquery())) or 0
    rows = db.scalars(st.order_by(D.User.id.desc()).limit(50).offset(max(0, page) * 50))
    return {"items": [user_dict(db, u) for u in rows], "total": total, "page": page}


@router.get("/api/users/{uid}")
def user_get(uid: int, db=Depends(get_db), _=Depends(auth)):
    return user_dict(db, _user(db, uid), True)


@router.post("/api/users/{uid}/balance")
async def user_balance(uid: int, request: Request, db=Depends(get_db), actor=Depends(auth)):
    """Balansni to'ldirish (+) yoki kamaytirish (−). Har harakat to'lovlar jurnaliga yoziladi."""
    u, b = _user(db, uid), await request.json()
    try:
        amount = int(b.get("amount") or 0)
        BL.adjust_balance(db, u, amount, str(b.get("note") or "")[:500] or None, f"admin:{actor}")
    except (BL.BillingError, ValueError) as e:
        db.rollback()
        raise bad(e) from None
    TW.audit(db, None, "ADMIN_BALANCE", "success", f"admin:{actor}", {"amount": amount, "balance": u.balance}, user_id=u.id)
    if amount > 0:
        TW.emit(db, u.id, "BALANCE_TOPUP", {"amount": amount, "balance": u.balance}, f"topup:{u.id}:{time.time_ns()}")
    db.commit()
    return user_dict(db, u, True)


@router.post("/api/users/{uid}/flags")
async def user_flags(uid: int, request: Request, db=Depends(get_db), actor=Depends(auth)):
    u, b = _user(db, uid), await request.json()
    for key, attr in (("isUnlimited", "is_unlimited"), ("isBlocked", "is_blocked")):
        if key in b:
            setattr(u, attr, bool(b[key]))
    if "note" in b:
        u.note = str(b["note"] or "")[:2000] or None
    TW.audit(db, None, "ADMIN_USER_FLAGS", "success", f"admin:{actor}", {k: b[k] for k in ("isUnlimited", "isBlocked") if k in b}, user_id=u.id)
    db.commit()
    return user_dict(db, u, True)


@router.post("/api/users/{uid}/message")
async def user_message(uid: int, request: Request, db=Depends(get_db), _=Depends(auth)):
    u, b = _user(db, uid), await request.json()
    text = str(b.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Matn bo'sh")
    TW.emit(db, u.id, "ADMIN_MESSAGE", {"text": text[:3500]}, f"admmsg:{u.id}:{time.time_ns()}")
    db.commit()
    return {"ok": True}


@router.post("/api/broadcast")
async def broadcast(request: Request, db=Depends(get_db), actor=Depends(auth)):
    """Umumiy xabar. dry=true — faqat oluvchilar sonini qaytaradi (tasdiqlash oynasi uchun)."""
    b = await request.json()
    text, who = str(b.get("text") or "").strip(), str(b.get("audience") or "all")
    if who not in TW.AUDIENCES:
        raise HTTPException(400, "Oluvchilar guruhi noto'g'ri")
    if b.get("dry"):
        return {"recipients": len(TW.audience(db, who))}
    if not text:
        raise HTTPException(400, "Matn bo'sh")
    return {"ok": True, "recipients": TW.broadcast(db, text, who, f"admin:{actor}")}


# ─── kuzatuvlar, do'konlar, to'lovlar, audit ────────────────────────────────────

@router.get("/api/watches")
def watches(status: str = "active", db=Depends(get_db), _=Depends(auth)):
    seek = (D.Watch.status == "BOOKED") & D.Watch.seek_earlier.is_(True)
    st = select(D.Watch).where(D.Watch.status.in_(TW.OPEN) | seek) if status == "active" else select(D.Watch).where(~D.Watch.status.in_(TW.OPEN), ~seek)
    return {"items": [watch_dict(db, w) for w in db.scalars(st.order_by(D.Watch.id.desc()).limit(200))]}


@router.get("/api/watches/{wid}")
def watch_get(wid: int, db=Depends(get_db), _=Depends(auth)):
    w = db.get(D.Watch, wid)
    if w is None:
        raise HTTPException(404, "Kuzatuv topilmadi")
    return watch_dict(db, w, True)


@router.post("/api/watches/{wid}/stop")
def watch_stop(wid: int, db=Depends(get_db), actor=Depends(auth)):
    w = db.get(D.Watch, wid)
    if w is None:
        raise HTTPException(404, "Kuzatuv topilmadi")
    try:
        TW.stop_watch(db, w, f"admin:{actor}")
    except TW.ServiceError as e:
        raise bad(e) from None
    return watch_dict(db, w, True)


@router.get("/api/shops")
def shops(db=Depends(get_db), _=Depends(auth)):
    return {"items": [shop_dict(db, s) for s in db.scalars(select(D.Shop).order_by(D.Shop.id.desc()).limit(500))]}


@router.post("/api/shops/{sid}/detach")
def shop_detach(sid: int, db=Depends(get_db), actor=Depends(auth)):
    s = db.get(D.Shop, sid)
    if s is None:
        raise HTTPException(404, "Do'kon topilmadi")
    AU.disconnect_shop(db, s, f"admin:{actor}")
    return shop_dict(db, s)


@router.get("/api/payments")
def payments(db=Depends(get_db), _=Depends(auth)):
    return {"items": [pay_dict(db, p) for p in db.scalars(select(D.Payment).order_by(D.Payment.id.desc()).limit(200))]}


@router.get("/api/audit")
def audit_list(db=Depends(get_db), _=Depends(auth)):
    return {"items": [{"id": a.id, "userId": a.user_id, "watchId": a.watch_id, "action": a.action, "status": a.status, "actor": a.actor, "details": a.details,
                       "error": a.error, "createdAt": D.iso(a.created_at)} for a in db.scalars(select(D.Audit).order_by(D.Audit.id.desc()).limit(200))]}


# ─── sozlamalar va Uzum ulanishi ────────────────────────────────────────────────

EDITABLE = {"enabled": bool, "writesEnabled": bool, "fboIntervalSeconds": (1, 120), "fboSessionGapMs": (100, 10000), "fboMaxRps": (1, 50),
            "invoiceSyncSeconds": (30, 3600), "bookingPrice": (0, 10_000_000), "welcomeBonus": (0, 10_000_000), "referralBonus": (0, 10_000_000), "publicBookings": bool, "managerPhone": str, "paymentText": str, "supportContact": str}


def _settings(db) -> dict:
    c = D.cfg(db)
    return {**{k: v for k, v in c.items() if k in EDITABLE}, "referralAnnounced": bool(c.get("referralAnnounced")), "recipients": len(TW.audience(db))}


@router.get("/api/settings")
def settings_get(db=Depends(get_db), _=Depends(auth)):
    return _settings(db)


@router.post("/api/settings")
async def settings_set(request: Request, db=Depends(get_db), actor=Depends(auth)):
    b, patch = await request.json(), {}
    for k, kind in EDITABLE.items():
        if k not in b:
            continue
        if kind is bool:
            patch[k] = bool(b[k])
        elif kind is str:
            patch[k] = str(b[k] or "")[:2000]
        else:
            try:
                patch[k] = max(kind[0], min(kind[1], int(b[k])))
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k}: raqam kerak") from None
    TW.audit(db, None, "ADMIN_SETTINGS", "success", f"admin:{actor}", {k: v for k, v in patch.items() if k not in ("paymentText",)})
    D.set_cfg(db, patch)
    sent = TW.referral_announce(db, f"admin:{actor}") if "referralBonus" in patch else 0   # dastur birinchi marta yoqilganda — hammaga bir martalik e'lon
    return {**_settings(db), **({"announced": sent} if sent else {})}


def _uzum(db, **extra) -> dict:
    """1-akkaunt holati (eski maydonlar) + hamma akkauntlar ro'yxati."""
    accs = U.accounts(db, live=True)
    return {**next(a for a in accs if a["id"] == 1), "accounts": accs, **extra}


def _added(db, actor: str, via: str, sid: int, new: bool) -> dict:
    """Akkaunt ulandi. Yangi bo'lsa — do'konlar teng taqsimlanadi va ko'chadigan sotuvchilarga botda xabar boradi."""
    moved = AC.rebalance(db) if new else 0
    TW.audit(db, None, "ADMIN_UZUM_CONNECT", "success", f"admin:{actor}", {"via": via, "account": sid, "new": new, "movedUsers": moved})
    db.commit()
    return _uzum(db, added=new, movedUsers=moved, account=sid)


@router.get("/api/uzum")
def uzum_get(db=Depends(get_db), _=Depends(auth)):
    return _uzum(db)


@router.post("/api/uzum/login")
async def uzum_login(request: Request, db=Depends(get_db), actor=Depends(auth)):
    """Menejer akkauntini login/parol bilan ulash: bor akkaunt bo'lsa qayta kiradi, bo'lmasa yangi akkaunt qo'shiladi. Parol saqlanmaydi va logga yozilmaydi."""
    b = await request.json()
    try:
        sid, new = U.login(db, str(b.get("username") or "").strip(), str(b.get("password") or ""))
    except U.UzumError as e:
        db.rollback()
        raise bad(e) from None
    return _added(db, actor, "login", sid, new)


@router.post("/api/uzum/token")
async def uzum_token(request: Request, db=Depends(get_db), actor=Depends(auth)):
    b = await request.json()
    try:
        sid, new = U.import_token(db, str(b.get("accessToken") or ""), str(b.get("refreshToken") or "") or None)
    except U.UzumError as e:
        db.rollback()
        raise bad(e) from None
    return _added(db, actor, "token", sid, new)


def _account(db, sid: int) -> D.UzumSession:
    row = db.get(D.UzumSession, sid)
    if row is None:
        raise HTTPException(404, "Akkaunt topilmadi")
    return row


@router.post("/api/uzum/disconnect")
async def uzum_disconnect(request: Request, db=Depends(get_db), actor=Depends(auth)):
    try:
        b = await request.json()
    except ValueError:
        b = {}
    sid = int((b or {}).get("id") or 1)
    _account(db, sid)
    U.disconnect(db, sid)
    TW.audit(db, None, "ADMIN_UZUM_DISCONNECT", "success", f"admin:{actor}", {"account": sid})
    db.commit()
    return _uzum(db)


@router.post("/api/uzum/accounts/{sid}")
async def uzum_account_save(sid: int, request: Request, db=Depends(get_db), actor=Depends(auth)):
    """Sotuvchiga ko'rsatiladigan raqam («shuni Menejer qiling»)."""
    b = await request.json()
    row = _account(db, sid)
    row.phone = str(b.get("phone") or "").strip()[:200] or None
    TW.audit(db, None, "ADMIN_UZUM_ACCOUNT", "success", f"admin:{actor}", {"account": sid, "phone": row.phone})
    db.commit()
    return _uzum(db)


@router.post("/api/uzum/accounts/{sid}/drain")
def uzum_account_drain(sid: int, db=Depends(get_db), actor=Depends(auth)):
    """Akkauntni bo'shatish: hamma do'konlari boshqa akkauntlarga ko'chiriladi, sotuvchilarga xabar boradi."""
    _account(db, sid)
    try:
        moved = AC.drain(db, sid)
    except TW.ServiceError as e:
        raise HTTPException(400, e.message) from None
    TW.audit(db, None, "ADMIN_UZUM_DRAIN", "success", f"admin:{actor}", {"account": sid, "movedUsers": moved})
    db.commit()
    return _uzum(db, movedUsers=moved)


@router.post("/api/uzum/rebalance")
def uzum_rebalance(db=Depends(get_db), actor=Depends(auth)):
    moved = AC.rebalance(db)
    TW.audit(db, None, "ADMIN_UZUM_REBALANCE", "success", f"admin:{actor}", {"movedUsers": moved})
    db.commit()
    return _uzum(db, movedUsers=moved)


# ─── Telegram webhook (Vercel) ──────────────────────────────────────────────────

@router.get("/api/telegram")
def telegram_get(request: Request, _=Depends(auth)):
    from app import serverless as SV
    return {"serverless": settings.serverless, "cron": bool(settings.cron_secret), "url": SV.webhook_url(request), **SV.webhook_info()}


@router.post("/api/telegram/webhook")
def telegram_webhook_set(request: Request, db=Depends(get_db), actor=Depends(auth)):
    from app import serverless as SV
    try:
        out = SV.webhook_set(request)
    except (ValueError, SV.TG.TgError) as e:
        raise HTTPException(400, getattr(e, "description", None) or str(e)) from None
    TW.audit(db, None, "TG_WEBHOOK_SET", "OK", f"admin:{actor}")
    db.commit()
    return out
