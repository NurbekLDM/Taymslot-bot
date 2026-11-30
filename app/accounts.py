"""Menejer akkauntlari orasida do'konlarni taqsimlash.

Uzum limiti (≈1 so'rov/s) akkauntga qo'yilgan: akkaunt ko'p bo'lsa, har do'kon tezroq tekshiriladi. Yangi do'kon eng bo'sh akkauntga
tushadi. Akkaunt qo'shilganda do'konlar teng taqsimlanadi: ko'chadigan sotuvchiga botda xabar boradi («yangi raqamni Menejer qiling»),
do'kon esa yangi akkauntda KO'RINGANIDAN keyingina o'tkaziladi — shungacha eski akkaunt orqali uzluksiz ishlayveradi."""
from __future__ import annotations

import logging

from sqlalchemy import select

from app import db as D
from app import uzum as U
from app import watcher as TW

log = logging.getLogger("taymslot.accounts")


def _eff(s: D.Shop) -> int:
    return s.move_to or s.session_id or 1


def _shops(db) -> list[D.Shop]:
    return list(db.scalars(select(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None)).order_by(D.Shop.id)))


def targets(db) -> list[int]:
    """Do'kon biriktirsa bo'ladigan akkauntlar: ishlayapti va sotuvchiga ko'rsatiladigan raqami bor."""
    return [sid for sid in U.usable(db) if U.phone(db, sid)]


def pick(db) -> int | None:
    """Yangi do'kon uchun akkaunt: eng kam do'konli."""
    ids = targets(db) or U.usable(db)
    return min(ids, key=lambda sid: (U.shop_count(db, sid), sid)) if ids else None


def find_shop(db, ext: str) -> tuple[int, dict] | None:
    """Do'konni qaysi akkaunt ko'ryapti (sotuvchi qaysi raqamni menejer qilgan). Avval tavsiya qilingan (eng bo'sh) akkaunt qaraladi."""
    ids, first = U.usable(db), pick(db)
    if not ids:
        raise U.CabinetNotConnected("Uzum kabinet (menejer) ulanmagan")
    err: Exception | None = None
    for sid in ([first] if first else []) + [i for i in ids if i != first]:
        try:
            found = next((s for s in U.list_shops(db, sid) if s["id"] == ext), None)
        except Exception as e:  # noqa: BLE001 — bitta akkaunt xatosi boshqalarini tekshirishga to'sqinlik qilmaydi
            err = e
            continue
        if found is not None:
            return sid, found
    if err is not None:
        raise err
    return None


def move_user(db, user_id: int, src: int, dst: int) -> int:
    """Foydalanuvchining `src` akkauntdagi do'konlarini `dst` ga ko'chirishni boshlash va unga xabar yuborish. -> do'konlar soni."""
    rows = [s for s in _shops(db) if s.user_id == user_id and _eff(s) == src]
    ask: dict[int, list[str]] = {}
    for s in rows:
        cur = s.session_id or 1
        s.move_to = None if cur == dst else dst
        if cur != dst:
            ask.setdefault(cur, []).append(s.name or s.external_id)
    hour = int(D.now().timestamp() // 3600)
    for cur, names in ask.items():
        TW.emit(db, user_id, "MANAGER_CHANGE", {"old": U.phone(db, cur), "new": U.phone(db, dst), "shops": names[:10]}, f"mgr:{user_id}:{cur}>{dst}:{hour}")
    if rows:
        TW.audit(db, None, "MANAGER_MOVE_START", "success", "system", {"from": src, "to": dst, "shops": [s.id for s in rows]}, user_id=user_id)
    return len(rows)


def rebalance(db) -> int:
    """Do'konlarni akkauntlar orasida tenglashtirish (foydalanuvchining do'konlari birga ko'chadi). -> ko'chirilgan foydalanuvchilar soni."""
    ids = targets(db)
    if len(ids) < 2:
        return 0
    moved = 0
    for _ in range(500):
        groups: dict[tuple[int, int], int] = {}
        for s in _shops(db):
            groups[(s.user_id, _eff(s))] = groups.get((s.user_id, _eff(s)), 0) + 1
        load = {sid: 0 for sid in ids}
        for (_, e), n in groups.items():
            if e in load:
                load[e] += n
        hi, lo = max(load, key=lambda k: (load[k], -k)), min(load, key=lambda k: (load[k], k))
        gap = load[hi] - load[lo]
        cands = [(n, -uid) for (uid, e), n in groups.items() if e == hi and n < gap]     # n < farq: ko'chirish farqni kamaytiradi
        if not cands:
            break
        n, neg = min(cands)
        move_user(db, -neg, hi, lo)
        db.flush()
        moved += 1
    db.commit()
    return moved


def drain(db, sid: int) -> int:
    """Akkauntni bo'shatish: hamma do'konlari boshqa akkauntlarga ko'chiriladi (masalan raqamdan butunlay voz kechilganda)."""
    others = [t for t in targets(db) if t != sid]
    if not others:
        raise TW.ServiceError("NO_ACCOUNT", "Ko'chirish uchun boshqa ishlayotgan akkaunt yo'q")
    moved = 0
    for uid in sorted({s.user_id for s in _shops(db) if _eff(s) == sid}):
        move_user(db, uid, sid, min(others, key=lambda t: (U.shop_count(db, t), t)))
        db.flush()
        moved += 1
    db.commit()
    return moved


def settle(db, shop: D.Shop, seen: dict[int, set[str]]) -> bool:
    """Ko'chayotgan do'kon yangi akkauntda ko'rindimi? Ko'rinsa — o'tkaziladi va sotuvchiga «eski raqamni o'chirsangiz bo'ladi» deyiladi."""
    dst = shop.move_to
    if not dst or dst not in U.usable(db):
        return False
    if dst not in seen:
        seen[dst] = {s["id"] for s in U.list_shops(db, dst)}
    if shop.external_id not in seen[dst]:
        return False
    old = shop.session_id or 1
    shop.session_id, shop.move_to = dst, None
    for w in db.scalars(select(D.Watch).where(D.Watch.shop_id == shop.id, D.Watch.status == "ACTIVE")):
        w.forbidden_count, w.failures, w.next_check_at = 0, 0, None
    TW.emit(db, shop.user_id, "MANAGER_MOVED", {"shop": shop.name, "old": U.phone(db, old), "new": U.phone(db, dst)},
            f"mgrok:{shop.id}:{dst}:{int(D.now().timestamp() // 3600)}")
    TW.audit(db, None, "MANAGER_MOVE_DONE", "success", "system", {"shopId": shop.id, "from": old, "to": dst}, user_id=shop.user_id)
    db.commit()
    log.info("do'kon %s akkaunt %s dan %s ga o'tdi", shop.id, old, dst)
    return True
