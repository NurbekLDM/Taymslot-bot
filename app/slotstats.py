"""Slot statistikasi: omborda bo'sh slot qachon paydo bo'lgani yozib boriladi («bu oraliqqa 7 kunda N ta slot bo'shadi»).
Ma'lumot faqat kuzatuvlar o'sha omborni tekshirayotgan paytda yig'iladi. Uzum'ga qo'shimcha so'rov yuborilmaydi —
kuzatuvchi baribir o'qigan slotlar ishlatiladi; bazaga yozish har ombor uchun daqiqada bir martadan oshmaydi."""
from __future__ import annotations

import logging
import time
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from app import db as D

log = logging.getLogger("taymslot.stats")
TZ = ZoneInfo("Asia/Tashkent")
EVERY = 60.0                         # bitta ombor uchun yozish oralig'i (soniya)
GAP = timedelta(minutes=15)          # shuncha vaqt ko'rinmagan slot qayta chiqsa — yangi «bo'shash»
KEEP = timedelta(days=30)
_last: dict[str, float] = {}
_gc = {"at": 0.0}
SO = D.SlotOpening


def _free(s: dict) -> bool:
    return s.get("remaining") is None or s["remaining"] > 0


def observe(db, stock_id: str | None, slots: list[dict], now: datetime, force: bool = False) -> None:
    """Hozir o'qilgan slotlar. Avval ko'rinmagan bo'sh slot = bo'shash. Kuzatuv uzilib qolgan bo'lsa (yoki birinchi marta),
    ko'ringan slotlar «boshlang'ich» deb belgilanadi va sanoqqa kirmaydi — aks holda mavjud slotlar ham «bo'shadi» bo'lib qolardi."""
    if not stock_id:
        return
    t = time.monotonic()
    if not force and t - _last.get(stock_id, -1e9) < EVERY:
        return
    _last[stock_id] = t
    free = {s["from"]: s for s in slots if s.get("from") and _free(s)}
    with db.begin_nested():
        mark = db.get(D.Setting, f"slotobs:{stock_id}")
        prev = (mark.value or {}).get("at") if mark is not None else None
        steady = prev is not None and now - D.aware(datetime.fromisoformat(prev)) <= GAP
        if mark is None:
            mark = D.Setting(key=f"slotobs:{stock_id}")
            db.add(mark)
        mark.value = {"at": D.iso(now), "since": (mark.value or {}).get("since") or D.iso(now)}
        if free:
            lo, hi = min(free), max(free)
            seen = set()
            for r in db.scalars(select(SO).where(SO.stock_id == stock_id, SO.slot_from >= lo, SO.slot_from <= hi, SO.last_seen_at >= now - GAP)):
                r.last_seen_at = now
                seen.add(D.aware(r.slot_from))
            for f, s in free.items():
                if f not in seen:
                    db.add(SO(stock_id=stock_id, slot_from=f, slot_to=s.get("to"), seen_at=now, last_seen_at=now, initial=not steady))
        if t - _gc["at"] > 3600:
            _gc["at"] = t
            db.execute(delete(SO).where(SO.seen_at < now - KEEP).execution_options(synchronize_session=False))


def summary(db, stock_id: str | None, df: date, dt: date, now: datetime, days: int = 7) -> dict | None:
    """Oxirgi `days` kunda [df, dt] sanalariga nechta slot bo'shagan va kunning qaysi soatlarida. None = hali kuzatilmagan ombor."""
    if not stock_id:
        return None
    mark = db.get(D.Setting, f"slotobs:{stock_id}")
    if mark is None:
        return None
    hours: Counter[int] = Counter()
    for r in db.scalars(select(SO).where(SO.stock_id == stock_id, SO.initial.is_(False), SO.seen_at >= now - timedelta(days=days))):
        if df <= D.aware(r.slot_from).astimezone(TZ).date() <= dt:
            hours[D.aware(r.seen_at).astimezone(TZ).hour] += 1
    top = [h for h, _ in sorted(hours.items(), key=lambda x: (-x[1], x[0]))[:2]]
    since = (mark.value or {}).get("since")
    return {"count": sum(hours.values()), "hours": sorted(top), "since": D.aware(datetime.fromisoformat(since)) if since else None}


def hours_text(hours: list[int]) -> str:
    return ", ".join(f"{h:02d}–{(h + 1) % 24:02d}" for h in hours)
