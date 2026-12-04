"""Qabul mezonlari (TAYMSLOT_TALABLAR.md, 12-bo'lim) — soxta Uzum va soxta Telegram bilan."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import auto as AU
from app import billing as BL
from app import bot as BOT
from app import db as D
from app import uzum as U
from app import watcher as TW
from app.fake_uzum import TZ, ms


def today():
    return datetime.now(TZ).date()


def mk(e, mode="WATCH", inv="8002", days=5, tf="00:00", tt="23:59"):
    return TW.create_watch(e.db, e.user, e.shop, inv, today(), today() + timedelta(days=days), tf, tt, mode, actor="Ali", consent=mode == "BOOK")


def events(e, type_=None):
    q = select(D.Event).order_by(D.Event.id)
    return [x for x in e.db.scalars(q) if type_ is None or x.type == type_]


def writes(e, on=True):
    D.set_cfg(e.db, {"writesEnabled": on})


def test_whole_day_window_takes_slot_ending_at_midnight(env):
    w = mk(env)
    d = today() + timedelta(days=2)
    a = datetime.fromtimestamp(ms(d, 23) / 1000, TZ)
    assert TW.matches(w, a, a + timedelta(hours=1), D.now())
    w.time_from, w.time_to = "08:00", "12:00"
    assert not TW.matches(w, a, a + timedelta(hours=1), D.now())


def test_watch_notifies_once_per_slot(env):
    w = mk(env)
    assert TW.check(env.db, w) == "found"
    assert TW.check(env.db, w) == "found"
    found = events(env, "TIMESLOT_FOUND")
    assert len(found) == 1 and len(found[0].payload["slots"]) == 3
    assert env.fake.sets == []
    assert env.fake.gets[0]["timeFrom"] >= ms(today(), 0)             # hozir + 1 soatdan so'raladi (aks holda soxta Uzum 400 beradi)


def test_book_mode_only_notifies_while_writes_disabled(env):
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "found"
    assert env.fake.sets == [] and events(env, "TIMESLOT_FOUND")[0].payload["notBookedReason"] == "writes"


def test_book_mode_books_once_and_confirms_by_reread(env):
    D.set_cfg(env.db, {"seekEarlier": True})                          # eski rejim: band qilgach ertaroq slot qidirish
    writes(env)
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "booked"
    assert len(env.fake.sets) == 1 and w.status == "BOOKED" and w.booked_from is not None
    b = env.db.scalars(select(D.Booking)).one()
    assert b.status == "BOOKED" and b.confirmed and b.trigger == "AUTO"
    assert w.seek_earlier and w.updates_left == 1                     # o'zgartirish qolgan → ertaroq slot qidiriladi
    assert len(events(env, "TIMESLOT_BOOKED")) == 1
    assert TW.moving(mk(env, "BOOK"))                                 # o'zgartirish qolgan: bot band qilgan nakladnoyni yana surish mumkin


def test_taken_slot_is_set_aside_and_watch_goes_on(env):
    writes(env)
    w = mk(env, "BOOK")
    gets0 = len(env.fake.gets)
    env.fake.fail["set"] = "taken"
    assert TW.check(env.db, w) == "taken"                             # shu javobdagi uchala mos slotga ham urinildi, hammasini boshqa olgan
    assert w.status == "ACTIVE" and [b.status for b in env.db.scalars(select(D.Booking))] == ["FAILED"] * 3
    assert len(env.fake.gets) == 2 + gets0 and env.db.scalars(select(D.Audit).where(D.Audit.action == "TIMESLOT_RECHECK")).one().details["stillListed"] is True and env.db.scalars(select(D.Audit).where(D.Audit.action == "TIMESLOT_BOOK")).first().details["choices"] == 3
    env.fake.fail.clear()
    assert TW.check(env.db, w) == "none"                              # rad etilgan slotlar 2 daqiqa chetda; kuzatuv davom etadi


def test_next_slot_of_the_same_answer_is_tried_when_the_first_is_taken(env, monkeypatch):
    writes(env)
    w = mk(env, "BOOK")
    real, n = U.time_slot_set, []

    def first_taken(*a, **k):
        n.append(1)
        if len(n) == 1:
            raise U.UzumError("Time slot cannot be reserved", 400, {"errors": [{"code": "bad-request"}]})
        return real(*a, **k)
    monkeypatch.setattr(U, "time_slot_set", first_taken)
    gets = len(env.fake.gets)
    assert TW.check(env.db, w) == "booked"                            # yangi so'rovsiz, o'sha javobdagi keyingi slot olindi
    assert len(env.fake.gets) == gets + 1 and TW.slot_label("uz", w.booked_from).endswith("09:00")
    env.db.refresh(env.user)
    assert env.user.balance == 1_000_000 - 20000                      # faqat olingan slot uchun haq olindi


def test_not_editable_stops(env):
    writes(env)
    w = mk(env, "BOOK")
    env.fake.fail["set"] = "not_editable"
    assert TW.check(env.db, w) == "stopped" and w.stop_code == "NOT_EDITABLE"
    assert len(events(env, "TIMESLOT_STOPPED")) == 1


def test_repeated_403_stops_only_after_patient_retries(env):
    w = mk(env)
    env.fake.fail["get"] = "403"
    assert TW.check(env.db, w) == "error" and D.aware(w.next_check_at) >= D.now() + timedelta(seconds=55)   # vaqtinchalik 403: daqiqadan keyin qayta
    assert [TW.check(env.db, w) for _ in range(4)] == ["error", "error", "error", "stopped"]
    assert w.stop_code == "FBO_FORBIDDEN"


def test_429_is_a_short_pause_and_slows_down(env):
    w = mk(env)
    env.fake.fail["get"] = "429"
    now = D.now()
    assert TW.check(env.db, w, now=now) == "error"
    assert w.next_check_at - now <= TW.MAX_RATE_BACKOFF and w.last_error is None and w.log[-1]["kind"] == "wait"
    assert TW._slow["f"] > 1.0
    env.fake.fail.clear()
    TW.check(env.db, w)
    assert w.failures == 0


def test_ambiguous_answer_is_resolved_by_reread(env):
    writes(env)
    w = mk(env, "BOOK")
    env.fake.fail["set_after"] = "500"                                # Uzum yozdi, lekin javob yo'qoldi
    assert TW.check(env.db, w) == "booked"
    w2 = mk(env, "BOOK", inv="8006")
    env.fake.fail.pop("set_after")
    env.fake.fail["set"] = "500"                                      # yozilmadi: tegilmagani tasdiqlanadi → qayta urinish mumkin
    assert TW.check(env.db, w2) == "retry" and w2.status == "ACTIVE"
    assert env.db.scalars(select(D.Booking).where(D.Booking.watch_id == w2.id)).one().target_guard is None   # himoya bo'shatilgan


def test_unconfirmed_is_never_retried(env):
    writes(env)
    w = mk(env, "BOOK")
    orig = TW.fbo_invoice
    calls = {"n": 0}

    def flaky(db, shop, ext):
        calls["n"] += 1
        if calls["n"] > 1:
            raise TW.U.UzumError("timeout")
        return orig(db, shop, ext)
    TW.fbo_invoice = flaky
    env.fake.fail["set"] = "500"
    try:
        assert TW.check(env.db, w) == "unconfirmed"
    finally:
        TW.fbo_invoice = orig
    assert w.status == "STOPPED" and w.stop_code == "UNCONFIRMED"
    b = env.db.scalars(select(D.Booking)).one()
    assert b.status == "UNCONFIRMED" and b.target_guard is not None    # himoyalar qoladi


def test_near_slot_is_only_asked_even_in_book_mode(env):
    writes(env)
    w = mk(env, "BOOK", days=1)                                       # slotlar bugun + 3 kunda: oxirgi kundan 2 kun keyin
    assert TW.check(env.db, w) == "near"
    ev = events(env, "TIMESLOT_FOUND")
    assert len(ev) == 1 and ev[0].payload["near"] and ev[0].payload["daysAfter"] == 2 and env.fake.sets == []
    assert TW.book_now(env.db, env.user, w, TW.parse_ts(ev[0].payload["slotFrom"]), actor="Ali", is_near=True) == "booked"


def test_far_slot_is_not_offered(env):
    w = mk(env, days=1)
    d = today() + timedelta(days=10)
    env.fake.slots = [{"timeFrom": ms(d, 9), "timeTo": ms(d, 10)}]
    assert TW.check(env.db, w) == "none" and events(env) == []
    assert "juda uzoq" in w.log[-1]["text"]


def test_earlier_slot_is_offered_and_moved_only_by_tap(env):
    D.set_cfg(env.db, {"seekEarlier": True})                          # eski rejim: band qilgach ertaroq slot qidirish
    writes(env)
    d = today() + timedelta(days=3)
    env.fake.slots = [{"timeFrom": ms(d, 14), "timeTo": ms(d, 15)}]
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "booked" and TW.seeking(w)
    assert TW.check(env.db, w) == "none"
    env.fake.slots.append({"timeFrom": ms(d, 9), "timeTo": ms(d, 10)})
    assert TW.check(env.db, w) == "earlier" and TW.check(env.db, w) == "earlier"
    assert len(events(env, "TIMESLOT_EARLIER")) == 1 and len(env.fake.sets) == 1      # o'zi ko'chirmaydi
    want = TW.parse_ts(ms(d, 9))
    assert TW.move_now(env.db, env.user, w, want, actor="Ali") == "moved"
    assert TW.slot_label("uz", w.booked_from).endswith("09:00") and not w.seek_earlier and w.seek_stop_code == "NO_UPDATES_LEFT"
    assert [b.trigger for b in env.db.scalars(select(D.Booking).order_by(D.Booking.id))] == ["AUTO", "MOVE"]


def test_move_refused_when_slot_changed_in_cabinet(env):
    D.set_cfg(env.db, {"seekEarlier": True})                          # eski rejim: band qilgach ertaroq slot qidirish
    writes(env)
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "booked"
    env.fake.invoices[110414][8002]["timeSlotReservation"]["timeFrom"] += 3_600_000
    assert TW.move_now(env.db, env.user, w, TW.parse_ts(ms(today() + timedelta(days=3), 8)), actor="Ali") == "stopped"
    assert w.seek_stop_code == "CHANGED" and len(env.fake.sets) == 1


def pays(e, kind):
    return [x for x in e.db.scalars(select(D.Payment).order_by(D.Payment.id)) if x.kind == kind]


def test_booking_charges_price_once(env):
    writes(env)
    D.set_cfg(env.db, {"bookingPrice": 25000})
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "booked"
    env.db.refresh(env.user)
    assert env.user.balance == 1_000_000 - 25000
    assert env.db.scalars(select(D.Booking)).one().price == 25000
    assert [x.amount for x in pays(env, "CHARGE")] == [-25000] and not pays(env, "REFUND")


def test_refused_slot_refunds_money(env):
    writes(env)
    w = mk(env, "BOOK")
    env.fake.fail["set"] = "taken"
    assert TW.check(env.db, w) == "taken"
    env.db.refresh(env.user)
    assert env.user.balance == 1_000_000                              # slot olinmadi → pul qaytdi
    assert len(pays(env, "CHARGE")) == 3 and [x.amount for x in pays(env, "REFUND")] == [20000] * 3   # har urinish: yechildi → qaytdi
    assert [b.price for b in env.db.scalars(select(D.Booking))] == [0, 0, 0]


def test_no_money_means_notify_only_and_unlimited_is_free(env):
    writes(env)
    w = mk(env, "BOOK")
    env.user.balance = 5000                                           # narx 20 000
    env.db.commit()
    assert TW.check(env.db, w) == "found" and w.status == "ACTIVE"    # o'zi band qilmaydi, faqat xabar
    assert not env.fake.sets and events(env, "TIMESLOT_FOUND")[0].payload["notBookedReason"] == "limit"
    with pytest.raises(TW.ServiceError) as x:
        mk(env, inv="8006")
    assert x.value.code == "NO_MONEY"
    with pytest.raises(TW.ServiceError) as x:
        TW.book_now(env.db, env.user, w, TW.parse_ts(w.found_slots[0]["from"]), actor="Ali")
    assert x.value.code == "NO_MONEY" and not env.fake.sets
    env.user.is_unlimited = True                                      # admin bergan cheksiz tarif: pul yechilmaydi
    env.db.commit()
    w.notified_key = None
    assert TW.check(env.db, w) == "booked"
    env.db.refresh(env.user)
    assert env.user.balance == 5000 and not pays(env, "CHARGE")


def test_blocked_user_pauses_but_never_stops(env):
    w = mk(env)
    env.user.is_blocked = True
    env.db.commit()
    assert TW.check(env.db, w) == "skipped" and w.status == "ACTIVE"


def test_welcome_bonus_once(env):
    D.set_cfg(env.db, {"welcomeBonus": 20000})
    u = D.User(tg_id=2002, name="Yangi", lang="uz", balance=0)
    env.db.add(u)
    env.db.flush()
    assert BL.welcome(env.db, u) == 20000 and BL.welcome(env.db, u) == 0
    env.db.commit()
    assert u.balance == 20000 and BL.can_pay(env.db, u)


def test_callback_signature_and_ttl(env):
    data = BOT.cb("k", 7, D.now())
    assert BOT.parse_cb(data)[:2] == ("k", 7)
    assert BOT.parse_cb(data.replace(":7:", ":8:")) == "bad"
    assert BOT.parse_cb(data, now=D.now() + timedelta(days=8)) == "old"
    assert len(data.encode()) <= 64


def test_shop_connect_rules(env):
    other = D.User(tg_id=2002, name="Vali", sub_until=D.now() + timedelta(days=5))
    env.db.add(other)
    env.db.commit()
    with pytest.raises(TW.ServiceError) as x:
        AU.connect_shop(env.db, other, "110414")
    assert x.value.code == "SHOP_TAKEN"
    with pytest.raises(TW.ServiceError) as x:
        AU.connect_shop(env.db, other, "999999")
    assert x.value.code == "SHOP_NOT_VISIBLE"
    assert AU.connect_shop(env.db, other, "220002").user_id == other.id


def _press(env, data, mid=1, text="x", markup=None):
    BOT.handle_update({"callback_query": {"id": "c1", "from": {"id": 1001, "first_name": "Ali"}, "data": data,
                                          "message": {"message_id": mid, "chat": {"id": 1001, "type": "private"}, "text": text, "reply_markup": markup or {}}}})
    env.db.expire_all()


def test_new_invoice_question_and_auto_button(env):
    writes(env)
    AU.sync_shop(env.db, env.shop)                                    # mavjud aktlar: birinchi ko'rilganda yangi hisoblanadi
    asked = events(env, "TIMESLOT_INVOICE_NEW")
    assert len(asked) == 2
    AU.sync_shop(env.db, env.shop)
    assert len(events(env, "TIMESLOT_INVOICE_NEW")) == 2              # har aktga bir marta
    BOT.dispatch(env.db)
    sent = [p for m, p in env.tg.sent if m == "sendMessage"]
    kb = sent[0]["reply_markup"]["inline_keyboard"]
    assert len(sent) == 2 and sum(len(r) for r in kb) == 3
    _press(env, kb[0][0]["callback_data"], markup=sent[0]["reply_markup"])
    w = env.db.scalars(select(D.Watch)).one()
    assert w.mode == "BOOK" and w.consent_at is not None and w.status == "ACTIVE"
    assert TW.check(env.db, w) == "booked"


def test_found_message_buttons_and_manual_book(env):
    writes(env)
    w = mk(env)
    TW.check(env.db, w)
    BOT.dispatch(env.db)
    msg = [p for m, p in env.tg.sent if m == "sendMessage"][-1]
    rows = msg["reply_markup"]["inline_keyboard"]
    assert len(rows) == 4 and "To'xtatish" in rows[-1][0]["text"]     # 3 slot + to'xtatish
    env.fake.slots.pop(0)                                             # bosilgan slot ketib qolgan: faqat ogohlantirish, kuzatuv faol
    _press(env, rows[0][0]["callback_data"], markup=msg["reply_markup"])
    assert env.db.get(D.Watch, w.id).status == "ACTIVE"
    _press(env, rows[1][0]["callback_data"], markup=msg["reply_markup"])
    w = env.db.get(D.Watch, w.id)
    assert w.status == "BOOKED" and env.db.scalars(select(D.Booking).where(D.Booking.status == "BOOKED")).one().trigger == "MANUAL"


def test_foreign_user_cannot_press(env):
    w = mk(env)
    BOT.handle_update({"callback_query": {"id": "c9", "from": {"id": 5555, "first_name": "Begona"}, "data": BOT.cb("s", w.id),
                                          "message": {"message_id": 1, "chat": {"id": 5555, "type": "private"}, "text": "x"}}})
    env.db.expire_all()
    assert env.db.get(D.Watch, w.id).status == "ACTIVE"


def test_auto_rule_creates_watch_once(env):
    writes(env)
    AU.save_rule(env.db, env.shop, enabled=True, mode="BOOK", actor="Ali")
    AU.sync_shop(env.db, env.shop)
    ws = list(env.db.scalars(select(D.Watch)))
    assert len(ws) == 2 and all(w.mode == "BOOK" and w.consent_at for w in ws) and events(env, "TIMESLOT_INVOICE_NEW") == []
    TW.stop_watch(env.db, ws[0], "Ali")
    AU.sync_shop(env.db, env.shop)
    assert env.db.query(D.Watch).count() == 2                         # to'xtatilgan kuzatuv qayta yaratilmaydi


def test_slot_command_lists_everything(env):
    mk(env)
    BOT.handle_update({"message": {"message_id": 5, "from": {"id": 1001, "first_name": "Ali"}, "chat": {"id": 1001, "type": "private"}, "text": "/slot"}})
    text = env.tg.sent[-1][1]["text"]
    assert "Faol kuzatuvlar" in text and "1100010010021" in text


def test_admin_api(env):
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app)
    assert c.get("/api/stats").status_code == 401
    assert c.post("/api/login", json={"login": "admin", "password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"login": "admin", "password": "admin-pass"}).status_code == 200
    h = {"X-Requested-With": "taymslot"}
    assert c.get("/api/stats").json()["users"] == 1
    uid = env.user.id
    assert c.post(f"/api/users/{uid}/balance", json={"amount": 50000}).status_code == 403          # CSRF sarlavhasiz
    r = c.post(f"/api/users/{uid}/balance", json={"amount": 50000, "note": "Click"}, headers=h).json()
    assert r["balance"] == 1_050_000 and r["payments"][0]["kind"] == "TOPUP"
    r = c.post(f"/api/users/{uid}/flags", json={"isUnlimited": True}, headers=h).json()
    assert r["isUnlimited"] and r["plan"] == "Cheksiz"
    assert c.post("/api/settings", json={"writesEnabled": True, "fboIntervalSeconds": 0}, headers=h).json() == {**c.get("/api/settings").json(), "writesEnabled": True, "fboIntervalSeconds": 1}


# ─── Vercel (serverless): cron tick, ijara qulfi, webhook ───────────────────────

def test_tick_books_and_sends(env):
    from app import workers as WK
    D.set_cfg(env.db, {"writesEnabled": True})
    today = datetime.now(TW.TZ).date()
    w = TW.create_watch(env.db, env.user, env.shop, "8002", today, today + timedelta(days=7), "00:00", "23:59", "BOOK", actor="Ali", consent=True)
    out = WK.tick(0.2, pause=0.05)
    assert out["ok"] and out["checked"] >= 1 and out["sent"] >= 1
    env.db.expire_all()
    assert env.db.get(D.Watch, w.id).status != "ACTIVE" or env.db.query(D.Booking).count() == 1
    assert env.db.query(D.Booking).count() == 1
    assert any(m == "sendMessage" for m, _ in env.tg.sent)


def test_tick_lease_blocks_second_runner(env):
    from app import workers as WK
    assert D.lease_take(env.db, "tick", "other", 60)
    assert WK.tick(0.1, pause=0.05) == {"ok": True, "busy": True}
    assert not D.lease_take(env.db, "tick", "third", 60)
    D.lease_drop(env.db, "tick", "other")
    assert WK.tick(0.1, pause=0.05).get("loops", 0) >= 1
    env.db.expire_all()
    assert env.db.get(D.Setting, "tick").value["at"]                       # oxirgi tick vaqti bazada (admin panel uchun)


def test_cron_and_webhook_need_secret(env):
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.main import app
    c = TestClient(app)
    assert c.get("/api/cron/tick").status_code == 401                      # CRON_SECRET yo'q → hech kim chaqira olmaydi
    settings.cron_secret, settings.tick_seconds, chain, settings.tick_chain_seconds = "cron-secret-123", 0.1, settings.tick_chain_seconds, 0
    try:
        assert c.get("/api/cron/tick", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/api/cron/tick", headers={"Authorization": "Bearer cron-secret-123"}).json()["ok"] is True
    finally:
        settings.cron_secret, settings.tick_seconds, settings.tick_chain_seconds = "", 25, chain
    env.tg.sent.clear()                                                    # tick yangi nakladnoylar haqida xabar yuborgan
    upd = {"update_id": 1, "message": {"message_id": 5, "chat": {"id": 1001, "type": "private"}, "from": {"id": 1001, "first_name": "Ali"}, "text": "/slot"}}
    assert c.post("/api/tg/webhook", json=upd).status_code == 403
    assert c.post("/api/tg/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "x"}).status_code == 403
    assert not env.tg.sent
    assert c.post("/api/tg/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": settings.webhook_secret}).status_code == 200
    assert any(m == "sendMessage" and p["chat_id"] == 1001 for m, p in env.tg.sent)


def test_tick_chains_second_leg_once(env, monkeypatch):
    from fastapi.testclient import TestClient
    from app import serverless as SV
    from app import workers as WK
    from app.config import settings
    from app.main import app
    kicked, ran = [], []
    monkeypatch.setattr(SV, "kick", lambda url: kicked.append(url) or True)
    monkeypatch.setattr(WK, "tick", lambda seconds: ran.append(seconds) or {"ok": True})
    monkeypatch.setattr(settings, "cron_secret", "s3")
    monkeypatch.setattr(settings, "tick_seconds", 25)
    monkeypatch.setattr(settings, "tick_chain_seconds", 30)
    c, h = TestClient(app), {"Authorization": "Bearer s3"}
    assert c.get("/api/cron/tick", headers=h).json()["chained"] is True
    assert ran == [25] and len(kicked) == 1 and kicked[0].endswith("/api/cron/tick?leg=2")
    assert c.get("/api/cron/tick?leg=2", headers=h).json() == {"ok": True}
    assert ran == [25, 30] and len(kicked) == 1                           # ikkinchi bo'lak yana zanjir boshlamaydi
    assert c.get("/api/cron/tick?leg=2").status_code == 401
    monkeypatch.setattr(WK, "tick", lambda seconds: {"ok": True, "busy": True})
    assert "chained" not in c.get("/api/cron/tick", headers=h).json() and len(kicked) == 1


def test_vercel_rewrite_path_is_restored(env):
    from fastapi.testclient import TestClient
    from app.main import RestorePath, app
    c = TestClient(RestorePath(app))
    assert c.get("/api/index?__path=/healthz").json() == {"ok": True}
    assert c.get("/api/index?__path=/api/users&q=ali").status_code == 401        # asl yo'l va qolgan parametrlar saqlanadi
    assert c.get("/api/index").status_code == 404


# ─── sloti bor nakladnoyni surish (bot bir marta yozadi) ────────────────────────

def reserve_in_cabinet(e, inv=8002, days=30):
    """Sotuvchi kabinetda o'zi uzoq kunga slot belgilagan."""
    d = today() + timedelta(days=days)
    row = e.fake.invoices[110414][inv]
    row["timeSlotReservation"] = {"id": 4001, "status": "RESERVED", "timeFrom": ms(d, 10), "timeTo": ms(d, 11)}
    row["remainingAmountOfUpdates"] = 1
    return row


def test_reserved_invoice_is_moved_once_into_window(env):
    writes(env)
    row = reserve_in_cabinet(env)
    old = row["timeSlotReservation"]["timeFrom"]
    w = mk(env, "BOOK")
    assert TW.moving(w) and w.status == "ACTIVE"
    assert TW.check(env.db, w) == "booked"
    assert len(env.fake.sets) == 1 and row["timeSlotReservation"]["timeFrom"] != old
    assert w.status == "BOOKED" and not w.seek_earlier and TW.slot_label("uz", w.booked_from).endswith("08:00")
    ev = events(env, "TIMESLOT_BOOKED")[0]
    assert ev.payload["movedFrom"] and env.db.scalars(select(D.Booking)).one().price == 20000
    with pytest.raises(TW.ServiceError) as x:                          # o'zgartirish qolmagan: boshqa surilmaydi
        mk(env, "BOOK")
    assert x.value.code == "ALREADY_RESERVED"
    row["remainingAmountOfUpdates"] = 1                                # Uzum yana imkon bersa — bot yana suradi
    w2 = mk(env, "BOOK")
    assert TW.moving(w2) and TW.check(env.db, w2) == "booked" and len(env.fake.sets) == 2
    assert [b.status for b in env.db.scalars(select(D.Booking))] == ["BOOKED", "BOOKED"]


def test_moving_watch_stops_if_slot_changed_in_cabinet(env):
    writes(env)
    row = reserve_in_cabinet(env)
    w = mk(env, "BOOK")
    d = today() + timedelta(days=40)
    row["timeSlotReservation"] = {"id": 4002, "status": "RESERVED", "timeFrom": ms(d, 12), "timeTo": ms(d, 13)}
    assert TW.check(env.db, w) == "stopped" and w.stop_code == "CHANGED" and not env.fake.sets
    env.db.refresh(env.user)
    assert env.user.balance == 1_000_000                               # hech narsa yechilmagan


def test_invoice_booked_by_the_bot_can_be_moved_while_uzum_allows(env):
    writes(env)
    w = mk(env, "BOOK")
    assert TW.check(env.db, w) == "booked" and not w.seek_earlier       # standart: ertaroq slot qidirilmaydi — bitta yozuv
    first = w.booked_from
    w2 = mk(env, "BOOK")                                                # sanasiz nakladnoy band qilindi → Uzum'da hali o'zgartirish bor
    assert TW.moving(w2) and TW.check(env.db, w2) == "booked" and len(env.fake.sets) == 2
    assert w2.booked_from != first and env.fake.invoices[110414][8002]["remainingAmountOfUpdates"] == 0
    env.db.refresh(env.user)
    assert env.user.balance == 1_000_000 - 40000                        # har muvaffaqiyatli surish alohida to'lanadi
    with pytest.raises(TW.ServiceError) as x:
        mk(env, "BOOK")
    assert x.value.code == "ALREADY_RESERVED"


def test_picker_lists_reserved_invoices_too(env):
    reserve_in_cabinet(env, 8006)
    AU.sync_shop(env.db, env.shop, notify=False)
    got = {i.external_id: i for i in AU.pickable_invoices(env.db, env.shop)}
    assert set(got) == {"8002", "8006"} and AU.movable(got["8006"]) and AU.waiting(got["8002"])
    assert [i.external_id for i in AU.waiting_invoices(env.db, env.shop)] == ["8002"]


def test_new_column_is_added_to_an_old_database(env):
    from sqlalchemy import inspect, text
    with D.engine.begin() as c:
        c.execute(text("ALTER TABLE watches DROP COLUMN moving_to"))
        c.execute(text("DELETE FROM settings WHERE key = 'schema'"))
    D.init_db()
    assert "moving_to" in {c["name"] for c in inspect(D.engine).get_columns("watches")}


# ─── bot ichidagi admin menyusi ─────────────────────────────────────────────────

def _msg(e, text, uid=1001):
    BOT.on_message(e.db, {"message_id": 1, "chat": {"id": uid, "type": "private"}, "from": {"id": uid, "first_name": "A"}, "text": text})


def _tap(e, data, uid=1001):
    BOT.on_callback(e.db, {"id": "q", "from": {"id": uid, "first_name": "A"}, "data": data, "message": {"message_id": 9, "chat": {"id": uid, "type": "private"}}})


def test_bot_admin_menu_changes_settings_and_balance(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "admin_telegram_ids", {1001})
    _msg(env, "/admin")
    assert "Admin menyusi" in env.tg.sent[-1][1]["text"]
    _tap(env, "a:e:bookingPrice")
    _msg(env, "abc")                                                       # noto'g'ri qiymat saqlanmaydi
    assert D.cfg(env.db)["bookingPrice"] == 20000
    _msg(env, "35 000")
    assert D.cfg(env.db)["bookingPrice"] == 35000
    _tap(env, "a:t:writesEnabled")                                         # yoqish faqat tasdiqdan keyin
    assert not D.cfg(env.db)["writesEnabled"]
    _tap(env, "a:t:writesEnabled:y")
    assert D.cfg(env.db)["writesEnabled"]
    other = D.User(tg_id=3003, name="Mijoz", lang="uz", balance=0)
    env.db.add(other)
    env.db.commit()
    _tap(env, "a:find")
    _msg(env, "3003")
    assert "Mijoz" in env.tg.sent[-1][1]["text"]
    _tap(env, f"a:b:{other.id}:p")
    _msg(env, "50000 Click")
    env.db.refresh(other)
    assert other.balance == 50000 and len(events(env, "BALANCE_TOPUP")) == 1
    _tap(env, f"a:f:{other.id}:u")
    env.db.refresh(other)
    assert other.is_unlimited


def test_bot_admin_menu_is_closed_to_ordinary_users(env):
    _msg(env, "/admin")
    assert "Admin menyusi" not in env.tg.sent[-1][1]["text"]
    _tap(env, "a:t:enabled")
    _tap(env, "a:e:bookingPrice")
    _tap(env, f"a:b:{env.user.id}:p")
    _msg(env, "999999")
    env.db.refresh(env.user)
    assert D.cfg(env.db)["enabled"] and D.cfg(env.db)["bookingPrice"] == 20000 and env.user.balance == 1_000_000


def _kb(e):
    """Oxirgi yuborilgan / tahrirlangan xabarning tugmalari."""
    return next(p["reply_markup"]["inline_keyboard"] for _, p in reversed(e.tg.sent) if p.get("reply_markup"))


def test_calendar_first_tap_is_start_second_is_end(env):
    AU.sync_shop(env.db, env.shop, notify=False)
    inv = env.db.scalars(select(D.Invoice).where(D.Invoice.external_id == "8002")).one()
    _tap(env, f"m:ni:{inv.id}")
    kb = _kb(env)
    days = [b["callback_data"] for row in kb for b in row if b["callback_data"].startswith("m:cd:")]
    assert len(days) >= 14 and all(len(row) == 7 for row in kb[1:5])       # hafta kunlari + 3 hafta, har qatorda 7 ta
    a, b = today() + timedelta(days=5), today() + timedelta(days=2)
    _tap(env, f"m:cd:{a:%Y%m%d}")
    env.db.refresh(env.user)
    assert env.user.state["d1"] == a.isoformat() and "df" not in env.user.state
    marked = [x["text"] for row in _kb(env) for x in row if x["text"].startswith("✅")]
    assert len(marked) == 1
    _tap(env, f"m:cd:{b:%Y%m%d}")                                          # ikkinchisi oldinroq bo'lsa ham oraliq to'g'ri tartiblanadi
    env.db.refresh(env.user)
    assert (env.user.state["df"], env.user.state["dt"]) == (b.isoformat(), a.isoformat()) and "d1" not in env.user.state
    _tap(env, f"m:cd:{today() - timedelta(days=1):%Y%m%d}")                # o'tgan kun qabul qilinmaydi
    env.db.refresh(env.user)
    assert "d1" not in env.user.state


def test_confirm_step_extra_days_and_change_days(env):
    AU.sync_shop(env.db, env.shop, notify=False)
    inv = env.db.scalars(select(D.Invoice).where(D.Invoice.external_id == "8002")).one()
    a, b = today() + timedelta(days=1), today() + timedelta(days=2)
    for data in (f"m:ni:{inv.id}", f"m:cd:{a:%Y%m%d}", f"m:cd:{b:%Y%m%d}", "m:nh:0", "m:nm:W"):
        _tap(env, data)
    assert not env.db.scalars(select(D.Watch)).all()                       # rejim tanlangach hali hech narsa yaratilmaydi — avval xulosa
    text = next(p["text"] for _, p in reversed(env.tg.sent) if p.get("reply_markup"))
    assert "20 000" in text and "1 tasi ishlatiladi, 1 tasi qoladi" in text
    _tap(env, "m:nx:2")
    assert any(x["text"].startswith("✅") for row in _kb(env) for x in row)
    _tap(env, "m:ne")                                                      # kunlarni o'zgartirish: soat va rejim saqlanadi
    c = today() + timedelta(days=4)
    _tap(env, f"m:cd:{c:%Y%m%d}")
    _tap(env, f"m:cd:{c:%Y%m%d}")
    env.db.refresh(env.user)
    assert env.user.state["df"] == env.user.state["dt"] == c.isoformat() and env.user.state["mode"] == "W" and env.user.state["nx"] == 2
    _tap(env, "m:go")
    w = env.db.scalars(select(D.Watch)).one()
    assert (w.date_from, w.date_to, w.near_days, w.mode) == (c, c, 2, "WATCH")
    slot = lambda d: TW.parse_ts(ms(d, 9))                                 # noqa: E731
    assert TW.near(w, slot(c + timedelta(days=2)), slot(c + timedelta(days=2)) + timedelta(hours=1), D.now())
    assert not TW.near(w, slot(c + timedelta(days=3)), slot(c + timedelta(days=3)) + timedelta(hours=1), D.now())


def test_cancel_on_confirm_step_creates_nothing(env):
    AU.sync_shop(env.db, env.shop, notify=False)
    inv = env.db.scalars(select(D.Invoice).where(D.Invoice.external_id == "8002")).one()
    for data in (f"m:ni:{inv.id}", "m:nd:7", "m:nh:0", "m:nm:B", "m:nc"):
        _tap(env, data)
    env.db.refresh(env.user)
    assert env.user.state is None and not env.db.scalars(select(D.Watch)).all()


# ─── slot statistikasi ──────────────────────────────────────────────────────────

def test_slot_openings_are_counted_only_while_watching_steadily(env):
    from app import slotstats as SS
    SS._last.clear()
    d, now = today() + timedelta(days=3), D.now()
    sl = lambda h: {"from": TW.parse_ts(ms(d, h)), "to": TW.parse_ts(ms(d, h + 1)), "remaining": None}   # noqa: E731
    assert SS.summary(env.db, "77", d, d, now) is None                     # hali kuzatilmagan ombor
    SS.observe(env.db, "77", [sl(8), sl(9)], now, force=True)              # birinchi ko'rish: bor slotlar «bo'shadi» emas
    env.db.commit()
    assert SS.summary(env.db, "77", d, d, now)["count"] == 0
    SS.observe(env.db, "77", [sl(8), sl(9), sl(14)], now + timedelta(minutes=1), force=True)
    SS.observe(env.db, "77", [sl(8), sl(9), sl(14)], now + timedelta(minutes=2), force=True)             # takror ko'rinish qayta sanalmaydi
    env.db.commit()
    got = SS.summary(env.db, "77", d, d, now + timedelta(minutes=3))
    assert got["count"] == 1 and len(got["hours"]) == 1
    assert SS.summary(env.db, "77", d + timedelta(days=1), d + timedelta(days=2), now + timedelta(minutes=3))["count"] == 0
    SS.observe(env.db, "77", [sl(8), sl(16)], now + timedelta(hours=2), force=True)                      # uzilishdan keyin ko'ringanlar sanalmaydi
    env.db.commit()
    assert SS.summary(env.db, "77", d, d, now + timedelta(hours=2))["count"] == 1
    SS.observe(env.db, "77", [sl(8), sl(16), sl(9)], now + timedelta(hours=2, minutes=1), force=True)    # 9:00 band bo'lib, yana bo'shadi
    env.db.commit()
    assert SS.summary(env.db, "77", d, d, now + timedelta(hours=2, minutes=2))["count"] == 2


def test_watch_check_feeds_statistics_and_confirm_shows_it(env):
    from app import slotstats as SS
    SS._last.clear()
    w = mk(env)
    TW.check(env.db, w)
    assert env.db.scalars(select(D.SlotOpening)).all() and SS.summary(env.db, "77", today(), today() + timedelta(days=9), D.now())["count"] == 0
    AU.sync_shop(env.db, env.shop, notify=False)
    inv = env.db.scalars(select(D.Invoice).where(D.Invoice.external_id == "8006")).one()
    assert inv.stock_id == "77"
    for data in (f"m:ni:{inv.id}", "m:nd:7", "m:nh:0", "m:nm:W"):
        _tap(env, data)
    assert "📊" in next(p["text"] for _, p in reversed(env.tg.sent) if p.get("reply_markup"))


def test_bot_admin_diagnostics_reads_uzum_live(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "admin_telegram_ids", {1001})
    _tap(env, "a:diag")
    assert any(f"a:dg:{env.shop.id}" == x["callback_data"] for row in _kb(env) for x in row)
    _tap(env, f"a:dg:{env.shop.id}")
    text = next(p["text"] for _, p in reversed(env.tg.sent) if p.get("reply_markup"))
    assert "CREATED × 2" in text and "slot kutyapti" in text and "bo'sh: 3 ta" in text and not env.fake.sets
    env.fake.fail["list"] = "403"
    _tap(env, f"a:dg:{env.shop.id}")
    assert "HTTP 403" in next(p["text"] for _, p in reversed(env.tg.sent) if p.get("reply_markup"))
    env.fake.fail.clear()
    mk(env)
    _tap(env, "a:dw")
    assert "Faol kuzatuvlar</b>: 1 ta" in next(p["text"] for _, p in reversed(env.tg.sent) if p.get("reply_markup"))


# ─── 429: pauza bazada, slotlar javobi bo'lishiladi ─────────────────────────────

def test_429_pauses_everything_and_survives_a_new_process(env):
    from app import workers as WK
    w = mk(env)
    env.fake.fail["get"] = "429"
    assert TW.check(env.db, w) in ("error", "retry") and TW.rate_blocked(env.db, D.now())
    stored = env.db.get(D.Setting, "rate").value["f"]
    assert stored > 1
    env.fake.fail.clear()
    n = len(env.fake.gets)
    w.next_check_at = D.now() - timedelta(seconds=1)
    env.db.commit()
    WK.fast_once(env.db, D.cfg(env.db))                                    # pauza: Uzum'ga hech narsa yuborilmaydi
    assert len(env.fake.gets) == n
    TW._slow["f"] = 1.0                                                    # yangi jarayon (Vercel'da keyingi chaqiruv)
    TW.rate_load(env.db)
    assert TW._slow["f"] == stored
    row = env.db.get(D.Setting, "rate")
    row.value = {**row.value, "until": D.iso(D.now() - timedelta(seconds=1))}
    env.db.commit()
    WK.fast_once(env.db, D.cfg(env.db))                                    # pauza tugadi → tekshiruv davom etadi
    assert len(env.fake.gets) == n + 1


def test_watches_of_one_warehouse_share_one_slot_request(env):
    TW.SLOT_CACHE_SECONDS = 60
    try:
        a, b = mk(env), mk(env, inv="8006")
        assert TW.check(env.db, a) == "found" and TW.check(env.db, b) == "found"
        assert len(env.fake.gets) == 1
    finally:
        TW.SLOT_CACHE_SECONDS = 0
        TW._slot_cache.clear()


def test_bot_admin_logs_in_to_uzum_and_deletes_the_password_message(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "admin_telegram_ids", {1001})
    seen = []
    monkeypatch.setattr(U, "login", lambda db, n, p: seen.append((n, p)))
    _tap(env, "a:uz")
    assert any(x["callback_data"] == "a:ul" for row in _kb(env) for x in row)
    _tap(env, "a:ul")
    _msg(env, "+998901112233")
    _msg(env, "s3cret pass")
    assert seen == [("+998901112233", "s3cret pass")]
    assert sum(1 for m, _ in env.tg.sent if m == "deleteMessage") == 2          # login ham, parol ham chatdan o'chirildi
    assert not any("s3cret" in str(p) for _, p in env.tg.sent)
    assert env.db.scalar(select(D.User).where(D.User.tg_id == 1001)).state is None
    audits = list(env.db.scalars(select(D.Audit).where(D.Audit.action == "ADMIN_UZUM_CONNECT")))
    assert len(audits) == 1 and "s3cret" not in str(audits[0].details)

    def boom(db, n, p):
        raise U.SessionExpired("Login yoki parol noto'g'ri", 401)
    monkeypatch.setattr(U, "login", boom)
    _tap(env, "a:ul")
    _msg(env, "x")
    _msg(env, "wrong")
    assert "Kirib bo'lmadi" in next(p["text"] for m, p in reversed(env.tg.sent) if m == "sendMessage")
    _msg(env, "/admin", uid=2002)                                              # admin bo'lmagan: menyu ochilmaydi
    _tap(env, "a:ul", uid=2002)
    assert (env.db.scalar(select(D.User).where(D.User.tg_id == 2002)).state or {}).get("s") != "adm_ul"


def test_admin_is_told_when_a_slot_is_booked(env, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "admin_telegram_ids", {555})
    D.set_cfg(env.db, {"writesEnabled": True})
    env.db.commit()
    w = mk(env, mode="BOOK")
    assert TW.check(env.db, w) == "booked"
    ev = env.db.scalar(select(D.Event).where(D.Event.type == "ADMIN_BOOKED"))
    assert ev is not None and ev.user_id == 0 and ev.payload["tgId"] == 1001
    env.tg.sent.clear()
    BOT.dispatch(env.db)
    mine = [p["text"] for m, p in env.tg.sent if m == "sendMessage" and p["chat_id"] == 555]
    assert len(mine) == 1 and "Slot olindi" in mine[0] and "Yechildi" in mine[0]


def test_booking_requests_skip_the_pacer_gap():
    import time as _t
    p = U.CabinetPacer()
    p.configure(gap_ms=400, max_rps=0)
    with p.slot("k"):
        pass
    t0 = _t.monotonic()
    with p.rush():
        with p.slot("k"):
            pass
        with p.slot("k"):
            pass
    assert _t.monotonic() - t0 < 0.15                                      # ikkala so'rov kutishsiz ketdi
    t0 = _t.monotonic()
    with p.slot("k"):
        pass
    assert _t.monotonic() - t0 > 0.3                                       # oddiy so'rov yana oraliqni saqlaydi


def test_fresh_synced_invoice_skips_the_read_before_writing(env):
    D.set_cfg(env.db, {"writesEnabled": True})
    env.db.commit()
    AU.sync_shop(env.db, env.shop, notify=False)                           # nakladnoy hozirgina sinxronlangan
    env.db.commit()
    w = mk(env, mode="BOOK")
    calls, orig = [], TW.fbo_invoice
    TW.fbo_invoice = lambda *a, **k: calls.append(1) or orig(*a, **k)
    try:
        assert TW.check(env.db, w) == "booked"
        assert len(calls) == 1 and len(env.fake.sets) == 1                 # faqat yozuvdan keyingi tasdiqlovchi o'qish
        inv = env.db.scalar(select(D.Invoice).where(D.Invoice.external_id == "8006"))
        inv.updated_at = D.now() - timedelta(minutes=10)                   # eskirgan kesh: avvalgidek oldin qayta o'qiladi
        env.db.commit()
        w2 = mk(env, mode="BOOK", inv="8006")
        calls.clear()
        assert TW.check(env.db, w2) == "booked" and len(calls) == 2
    finally:
        TW.fbo_invoice = orig


def test_watches_of_one_shop_and_warehouse_share_a_single_slot_request(env):
    from app import workers as WK
    a, b = mk(env), mk(env, inv="8006")
    b.next_check_at = D.now() + timedelta(hours=1)                         # sherikning navbati hali kelmagan
    env.db.commit()
    TW.SLOT_CACHE_SECONDS = 5
    try:
        n = len(env.fake.gets)
        WK.fast_once(env.db, D.cfg(env.db))
        env.db.refresh(a), env.db.refresh(b)
        assert len(env.fake.gets) == n + 1                                 # Uzum'ga bitta so'rov ketdi
        assert a.checks == 1 and b.checks == 1 and b.found_slots           # ikkalasi ham shu javobdan tekshirildi
        assert D.aware(b.next_check_at) < D.now() + timedelta(minutes=1)   # sherik endi birga yuradi
    finally:
        TW.SLOT_CACHE_SECONDS = 0
        TW._slot_cache.clear()


def test_group_request_rotates_between_invoices_and_interval_follows_lanes(env, monkeypatch):
    a, b = mk(env), mk(env, inv="8006")
    monkeypatch.setattr(TW, "SLOT_CACHE_SECONDS", 5)
    assert b.stock_id == a.stock_id and TW.lanes(env.db) == {1: 1}
    seen = []
    for _ in range(4):
        TW._slot_cache.clear()
        wid = TW.leader(env.db, a.id)
        seen.append(wid)
        assert TW.check_one(env.db, wid, D.cfg(env.db)) is not None and set(TW.siblings(env.db, wid)) == {a.id, b.id} - {wid}
    assert seen[0] != seen[1] and seen[:2] == seen[2:]                # so'rov navbat bilan har nakladnoy nomidan ketadi
    c = {**D.cfg(env.db), "fboIntervalSeconds": 1, "_lanes": {1: 4}}
    TW._slot_cache.clear()
    now = D.now()
    TW.check(env.db, a, c, now)
    assert D.aware(a.next_check_at) - now >= timedelta(seconds=4.3)   # 4 yo'lak x 1,1 s: Uzum limitidan oshilmaydi
    TW._slot_cache.clear()


# ─── bir nechta menejer akkaunt ─────────────────────────────────────────────────

def _second_user(env):
    u2 = D.User(tg_id=1002, name="Vali", lang="uz", balance=1_000_000, sub_until=D.now() + timedelta(days=30), trial_used=True)
    env.db.add(u2)
    env.db.flush()
    s2 = D.Shop(user_id=u2.id, external_id="220002", name="Ikkinchi do'kon", first_sync_done=True)
    env.db.add(s2)
    env.db.commit()
    return u2, s2


def test_new_manager_account_takes_half_of_the_shops_after_the_seller_adds_it(env):
    from app import accounts as AC
    from app import workers as WK
    D.set_cfg(env.db, {"managerPhone": "900000001", "invoiceSyncSeconds": 30})
    u2, s2 = _second_user(env)
    sid, new = U.login(env.db, "901112233", "pw")
    assert (sid, new) == (2, True) and U.phone(env.db, 2) == "901112233" and U.usable(env.db) == [1, 2]
    assert U.login(env.db, "901112233", "pw") == (2, False)                # o'sha akkaunt: qayta kirish, yangi qator emas
    tok2 = U.token(env.db, 2)
    env.fake.visible[tok2] = set()                                         # sotuvchi hali yangi raqamni menejer qilmagan
    assert AC.rebalance(env.db) == 1 and AC.rebalance(env.db) == 0         # 2 do'kon → bittasi ko'chadi; qayta chaqirish hech narsa qilmaydi
    assert s2.move_to == 2 and s2.session_id is None and env.shop.move_to is None
    ev = events(env, "MANAGER_CHANGE")
    assert len(ev) == 1 and ev[0].user_id == u2.id and ev[0].payload == {"old": "900000001", "new": "901112233", "shops": ["Ikkinchi do'kon"]}
    text = BOT.render(env.db, ev[0], u2)[0]
    assert "901112233" in text and "900000001" in text and "tezlashtirish" in text
    WK.sync_once(env.db, D.cfg(env.db))
    assert s2.session_id is None and U.sid_of(env.db, "220002") == 1       # ko'rinmaguncha eski akkaunt orqali ishlayveradi
    env.fake.visible[tok2] = {220002}                                      # sotuvchi yangi raqamni qo'shdi
    env.fake.visible["fake-token"] = {110414}                              # …va eskisini o'chirdi
    s2.synced_at = env.shop.synced_at = None
    env.db.commit()
    WK.sync_once(env.db, D.cfg(env.db))
    env.db.refresh(s2)
    assert s2.session_id == 2 and s2.move_to is None and s2.sync_error is None and env.shop.sync_error is None
    done = events(env, "MANAGER_MOVED")
    assert len(done) == 1 and "900000001" in BOT.render(env.db, done[0], u2)[0]
    assert AC.pick(env.db) == 1 and U.shop_count(env.db, 1) == 1 and U.shop_count(env.db, 2) == 1


def test_new_shop_is_found_on_whichever_account_the_seller_added(env):
    from app import accounts as AC
    D.set_cfg(env.db, {"managerPhone": "900000001"})
    U.login(env.db, "901112233", "pw")
    tok2 = U.token(env.db, 2)
    env.fake.visible["fake-token"], env.fake.visible[tok2] = {110414}, {220002}
    assert AC.pick(env.db) == 2                                            # yangi do'konga eng bo'sh akkaunt raqami ko'rsatiladi
    u2 = D.User(tg_id=1003, name="Sami", lang="uz", balance=1000, sub_until=D.now() + timedelta(days=30), trial_used=True)
    env.db.add(u2)
    env.db.commit()
    shop = AU.connect_shop(env.db, u2, "220002")
    assert shop.session_id == 2 and U.sid_of(env.db, "220002") == 2
    AU.sync_shop(env.db, shop)                                             # so'rovlar 2-akkaunt tokeni bilan ketadi (1-akkaunt bu do'konni ko'rmaydi)
    w = TW.create_watch(env.db, u2, shop, "8002", today(), today() + timedelta(days=5), "00:00", "23:59", "WATCH", actor="t") if env.fake.invoices[220002] else None
    assert w is None and TW.lanes(env.db) == {}


def test_each_account_has_its_own_request_budget(env):
    _, s2 = _second_user(env)
    env.fake.invoices[220002] = {9001: {**env.fake.invoices[110414][8002], "id": 9001}}
    U.login(env.db, "901112233", "pw")
    a = mk(env)
    b = TW.create_watch(env.db, env.db.get(D.User, s2.user_id), s2, "9001", today(), today() + timedelta(days=5), "00:00", "23:59", "WATCH", actor="t")
    assert TW.lanes(env.db) == {1: 2}                                      # bitta akkauntda ikki yo'lak: har biri 2,2 s da bir
    s2.session_id = 2
    env.db.commit()
    assert TW.lanes(env.db) == {1: 1, 2: 1}                                # ikki akkauntda bittadan: har biri 1,1 s da bir
    c = {**D.cfg(env.db), "fboIntervalSeconds": 1, "_lanes": TW.lanes(env.db)}
    now = D.now()
    TW.check(env.db, b, c, now)
    assert timedelta(seconds=1) <= D.aware(b.next_check_at) - now < timedelta(seconds=1.4) and a.id != b.id


def test_admin_adds_and_drains_manager_accounts(env):
    from fastapi.testclient import TestClient

    from app.main import app
    D.set_cfg(env.db, {"managerPhone": "900000001"})
    u2, s2 = _second_user(env)
    c, h = TestClient(app), {"X-Requested-With": "taymslot"}
    assert c.post("/api/login", json={"login": "admin", "password": "admin-pass"}).status_code == 200
    r = c.post("/api/uzum/login", json={"username": "901112233", "password": "pw"}, headers=h).json()
    assert r["added"] is True and r["movedUsers"] == 1 and [a["id"] for a in r["accounts"]] == [1, 2] and r["accounts"][1]["moving"] == 1
    r = c.post("/api/uzum/login", json={"username": "901112233", "password": "pw"}, headers=h).json()
    assert r["added"] is False and r["movedUsers"] == 0
    assert c.post("/api/uzum/accounts/2", json={"phone": "+998 90 111 22 33"}, headers=h).json()["accounts"][1]["phone"] == "901112233"   # bir xil ko'rinish: 9 xonali
    r = c.post("/api/uzum/accounts/1/drain", json={}, headers=h).json()                             # 1-raqamdan butunlay voz kechish
    env.db.expire_all()
    assert r["movedUsers"] == 1 and env.shop.move_to == 2 and len(events(env, "MANAGER_CHANGE")) == 2
    assert c.post("/api/uzum/disconnect", json={"id": 2}, headers=h).json()["accounts"][1]["status"] == "NONE"


def test_dead_session_is_revived_with_the_refresh_token_once(env):
    U.login(env.db, "901112233", "pw")
    old = U.token(env.db, 2)
    U._revived.clear()
    U.mark_dead(env.db, "Uzum 400", 2)                                     # boshqa joydan kirilgan: token o'ldi, refresh_token bilan yangisi olindi
    assert U.usable(env.db) == [1, 2] and U.token(env.db, 2) != old
    U.mark_dead(env.db, "Uzum 400", 2)                                     # 10 daqiqa ichida yana o'lsa — qayta urinilmaydi, admin ko'radi
    assert U.usable(env.db) == [1] and U._row(env.db, 2).status == "EXPIRED"


def test_broadcast_goes_to_everyone_who_can_be_reached(env):
    from fastapi.testclient import TestClient

    from app.main import app
    stopped = D.User(tg_id=2001, name="Ketgan", lang="uz", chat_ok=False)
    banned = D.User(tg_id=2002, name="Bloklangan", lang="uz", is_blocked=True)
    plain = D.User(tg_id=2003, name="Do'konsiz", lang="ru")
    env.db.add_all([stopped, banned, plain])
    env.db.commit()
    assert set(TW.audience(env.db)) == {env.user.id, plain.id} and TW.audience(env.db, "shops") == [env.user.id]
    c, h = TestClient(app), {"X-Requested-With": "taymslot"}
    assert c.post("/api/login", json={"login": "admin", "password": "admin-pass"}).status_code == 200
    assert c.post("/api/broadcast", json={"audience": "all", "dry": True}, headers=h).json() == {"recipients": 2}
    assert not events(env, "ADMIN_MESSAGE") and c.post("/api/broadcast", json={"text": " ", "audience": "all"}, headers=h).status_code == 400
    assert c.post("/api/broadcast", json={"text": "Yangilik <b>", "audience": "all"}, headers=h).json()["recipients"] == 2
    env.db.expire_all()
    ev = events(env, "ADMIN_MESSAGE")
    assert {e.user_id for e in ev} == {env.user.id, plain.id} and BOT.render(env.db, ev[0], env.user)[0] == "Yangilik &lt;b&gt;"
    assert TW.broadcast(env.db, "Faqat do'konlilarga", "shops") == 1 and len(events(env, "ADMIN_MESSAGE")) == 3


def test_admin_broadcasts_from_the_bot_after_a_preview(env, monkeypatch):
    from app import botadmin as BA
    monkeypatch.setattr(BA, "allowed", lambda u: True)
    cq = {"id": "q", "message": {"message_id": 9, "chat": {"id": 1001}}}
    BA.on_callback(env.db, env.user, cq, ["bc"])
    assert env.user.state == {"s": "adm_bc"} and BA.on_text(env.db, env.user, 1001, "Salom hammaga")
    assert env.user.state["s"] == "adm_bc2" and "Salom hammaga" in env.tg.sent[-1][1]["text"] and not events(env, "ADMIN_MESSAGE")
    BA.on_callback(env.db, env.user, cq, ["bcw", "shops"])
    assert env.user.state["w"] == "shops"
    BA.on_callback(env.db, env.user, cq, ["bcy"])
    assert env.user.state is None and [e.payload for e in events(env, "ADMIN_MESSAGE")] == [{"text": "Salom hammaga"}]
    BA.on_callback(env.db, env.user, cq, ["bcy"])                          # ikki marta bosilsa — qayta yuborilmaydi
    assert len(events(env, "ADMIN_MESSAGE")) == 1


def test_admin_broadcasts_a_photo_with_caption_as_an_exact_copy(env, monkeypatch):
    from app import botadmin as BA
    monkeypatch.setattr(BA, "allowed", lambda u: True)
    other = D.User(tg_id=2003, name="Boshqa", lang="uz")
    env.db.add(other)
    env.db.commit()
    cq = {"id": "q", "message": {"message_id": 9, "chat": {"id": 1001}}}
    BA.on_callback(env.db, env.user, cq, ["bc"])
    photo = {"message_id": 77, "photo": [{"file_id": "f1"}], "caption": "224 talik nakladnoy uchun taymslot olib berdi"}
    assert BA.on_text(env.db, env.user, 1001, "", 77, photo)                # matn bo'sh — «Matn bo'sh» demaydi
    assert env.user.state["s"] == "adm_bc2" and env.user.state["c"] == {"chat": 1001, "mid": 77}
    assert ("copyMessage", {"chat_id": 1001, "from_chat_id": 1001, "message_id": 77}) in env.tg.sent and "Matn bo'sh" not in str(env.tg.sent)
    BA.on_callback(env.db, env.user, cq, ["bcy"])
    ev = events(env, "ADMIN_MESSAGE")
    assert env.user.state is None and len(ev) == 2 and all(e.payload == {"copy": {"chat": 1001, "mid": 77}} for e in ev)
    env.tg.sent.clear()
    assert BOT.dispatch(env.db) == 2
    assert sorted(p["chat_id"] for m, p in env.tg.sent if m == "copyMessage" and p["message_id"] == 77) == [1001, 2003]
    assert not any(m == "sendMessage" for m, _ in env.tg.sent)


def test_referral_bonus_is_paid_once_when_the_invited_seller_connects_a_shop_and_starts_a_watch(env):
    D.set_cfg(env.db, {"referralBonus": 5000})
    _msg(env, f"/start ref{env.user.id}", uid=3001)                         # yangi odam taklif havolasi bilan kirdi
    friend = env.db.scalar(select(D.User).where(D.User.tg_id == 3001))
    assert friend.ref_by == env.user.id and BOT.render(env.db, events(env, "REF_JOINED")[0], env.user)[0].count("5 000") == 1
    _msg(env, f"/start ref{friend.id}")                                     # eski foydalanuvchi birovning havolasini bossa — sanalmaydi
    env.db.refresh(env.user)
    assert env.user.ref_by is None
    inviter = D.User(tg_id=3002, name="Vali", lang="uz")
    env.db.add(inviter)
    env.db.flush()
    env.user.ref_by = inviter.id                                            # Ali — Vali taklif qilgan sotuvchi; do'koni bor
    env.db.commit()
    mk(env)                                                                 # kuzatuv yoqdi → shart bajarildi
    env.db.refresh(inviter)
    assert inviter.balance == 5000 and env.user.ref_paid_at is not None
    ev = events(env, "REF_BONUS")
    assert len(ev) == 1 and ev[0].user_id == inviter.id and "+5 000" in BOT.render(env.db, ev[0], inviter)[0]
    mk(env, inv="8006")                                                     # ikkinchi kuzatuv — bonus qayta berilmaydi
    env.db.refresh(inviter)
    assert inviter.balance == 5000 and BL.referral_stats(env.db, inviter.id) == {"invited": 1, "paid": 1, "total": 5000}
    text, kb = BOT.ref_view(env.db, inviter)
    assert f"https://t.me/fake_bot?start=ref{inviter.id}" in text and "5 000" in text and kb["inline_keyboard"][0][0]["url"].startswith("https://t.me/share/url")


def test_referral_bonus_is_not_paid_for_a_shop_that_existed_before_the_invited_user_joined(env):
    D.set_cfg(env.db, {"referralBonus": 5000})
    inviter = D.User(tg_id=3002, name="Vali", lang="uz")
    env.db.add(inviter)
    env.db.flush()
    env.user.ref_by, env.shop.created_at = inviter.id, D.now() - timedelta(days=30)   # eski do'kon yangi akkauntga ko'chirilgan
    env.db.commit()
    mk(env)
    env.db.refresh(inviter)
    assert not inviter.balance and env.user.ref_paid_at is None and not events(env, "REF_BONUS")


def test_referral_programme_is_announced_to_everyone_exactly_once(env):
    from fastapi.testclient import TestClient

    from app.main import app
    env.db.add(D.User(tg_id=2003, name="Boshqa", lang="ru"))
    env.db.commit()
    c, h = TestClient(app), {"X-Requested-With": "taymslot"}
    assert c.post("/api/login", json={"login": "admin", "password": "admin-pass"}).status_code == 200
    assert "announced" not in c.post("/api/settings", json={"referralBonus": 0}, headers=h).json() and not events(env, "REF_ANNOUNCE")
    assert c.post("/api/settings", json={"referralBonus": 7000}, headers=h).json()["announced"] == 2
    assert "announced" not in c.post("/api/settings", json={"referralBonus": 9000}, headers=h).json()
    env.db.expire_all()
    ev = events(env, "REF_ANNOUNCE")
    text = BOT.render(env.db, ev[0], env.user)[0]
    assert len(ev) == 2 and "9 000" in text and f"start=ref{env.user.id}" in text and "kuzatuv yoqishi" in text
    assert c.get("/users/5").status_code == 200 and c.get("/referrals").status_code == 200 and c.get("/nope").status_code == 404
    r = c.get("/api/referrals").json()
    assert r["bonus"] == 9000 and r["announced"] is True
    s = c.get("/api/stats").json()
    assert len(s["days"]) == 30 and len(s["hours"]) == 24 and s["funnel"][0] == ["Botga kirgan", 2] and s["referrals"]["bonus"] == 9000


def test_every_booking_is_announced_to_all_other_users_with_a_picture(env):
    writes(env)
    other = D.User(tg_id=2003, name="Boshqa", lang="uz")
    env.db.add(other)
    env.db.commit()
    w = mk(env, "BOOK")
    assert w.qty == 224 and TW.check(env.db, w) == "booked"
    ev = events(env, "PUBLIC_BOOKED")
    assert [e.user_id for e in ev] == [other.id]                            # egasiga o'zining xabari boradi, bu — qolganlarga
    p = ev[0].payload
    assert p["qty"] == 224 and p["invoice"] == "110001001••••" and "Sinov" not in str(p)       # do'kon nomi va to'liq raqam yo'q
    env.tg.sent.clear()
    BOT.dispatch(env.db)
    photo = next(q for m, q in env.tg.sent if m == "sendPhoto")
    assert photo["chat_id"] == 2003 and "224 dona tovar" in photo["caption"] and "bayt" in photo["photo"]
    D.set_cfg(env.db, {"publicBookings": False})                           # admin o'chirsa — umumiy xabar ketmaydi
    assert TW.mask("12345") == "••••"
