"""Soxta Uzum (UZUM_MODE=fake va testlar): haqiqiy so'rov yo'q, hamma qiymat sintetik. Shakllar real kabinet javoblariga mos.
fail: {"list"|"get"|"set"|"shops": "401"|"403"|"429"|"500"|"timeout"|"not_editable"|"taken"} — xato kiritish."""
from __future__ import annotations

import re
import time as _time
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.uzum import Response, UzumError

TZ = ZoneInfo("Asia/Tashkent")
STATUS_TEXT = {"CREATED": "Yaratilgan", "ACCEPTED": "Stokda qabul qilingan", "CANCELLED": "Bekor qilingan"}


def ms(d: date, hh: int, mm: int = 0) -> int:
    return int(datetime.combine(d, time(hh, mm), TZ).timestamp() * 1000)


def status_fields(code: str) -> dict:
    """Real ro'yxatdagidek: `status` — ko'rsatilgan MATN, kod faqat invoiceStatus.value da."""
    t = STATUS_TEXT.get(code, code.title())
    return {"status": t, "invoiceStatus": {"text": t, "value": code}}


class FakeUzum:
    def __init__(self) -> None:
        today = datetime.now(TZ).date()
        self.fail: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.sets: list[dict] = []
        self.gets: list[dict] = []
        self.shops = {110414: "Sinov do'koni", 220002: "Ikkinchi do'kon"}
        self.accounts: dict[str, int] = {}                           # token → akkaunt ID (har login — alohida akkaunt)
        self.visible: dict[str, set[int]] = {}                       # token → ko'radigan do'konlar (yo'q bo'lsa — hammasi)
        stock = {"id": 77, "title": "Toshkent FBO ombori", "address": "Toshkent sh.", "poolSource": "FULLFILMENT"}
        self.invoices: dict[int, dict[int, dict]] = {
            110414: {
                8002: {"id": 8002, "invoiceNumber": 1100010010021, "totalToStock": 224, **status_fields("CREATED"), "remainingAmountOfUpdates": 2, "timeSlotReservation": None, "stock": dict(stock)},
                8006: {"id": 8006, "invoiceNumber": 1100010010061, **status_fields("CREATED"), "remainingAmountOfUpdates": 1, "timeSlotReservation": None, "stock": dict(stock)},
                8001: {"id": 8001, "invoiceNumber": 1100010010011, **status_fields("ACCEPTED"), "remainingAmountOfUpdates": 0, "timeSlotReservation": None, "stock": dict(stock)},
            },
            220002: {},
        }
        d = today + timedelta(days=3)
        self.slots: list[dict] = [{"timeFrom": ms(d, h), "timeTo": ms(d, h + 1)} for h in (8, 9, 14)]

    def set_status(self, shop: int, invoice: int, code: str) -> None:
        self.invoices[shop][invoice].update(status_fields(code))

    def _failure(self, key: str) -> Response | None:
        mode = self.fail.get(key)
        if mode == "timeout":
            raise UzumError("Uzum bilan aloqa xatosi: timeout")
        table = {"401": (401, "unauthorized", "Unauthorized"), "403": (403, "forbidden-001", "The access is permanently forbidden"),
                 "429": (429, "too-many-requests", "Too many requests"), "500": (500, "internal", "fake"),
                 "not_editable": (400, "002-invoice-not-editable", "Invoice cannot be edited"), "taken": (400, "bad-request", "Time slot cannot be reserved")}
        if mode in table:
            st, code, msg = table[mode]
            return Response(st, {"errors": [{"code": code, "message": msg}]})
        return None

    def send(self, method: str, url: str, *, headers: dict, params: dict | None = None, json=None, data: dict | None = None) -> Response:
        path = "/" + url.split("://", 1)[-1].split("/", 1)[-1]
        params, body = params or {}, json
        tok = str((headers or {}).get("Authorization") or "").removeprefix("Bearer ").strip()
        sees = self.visible.get(tok)
        if path.endswith("/api/auth/seller/check_token"):
            if self.fail.get("check") == "401":
                return Response(401, {"error": "invalid_token"})
            acc = self.accounts.setdefault(str((data or {}).get("token") or ""), len(self.accounts) + 1)
            return Response(200, {"active": True, "exp": 2_600_000, "sellerId": 1, "accountId": acc, "email": f"fake{acc}@example.test", "permissions": {}})
        if path.endswith("/api/oauth/token"):
            name = str((data or {}).get("username") or "")
            return Response(200, {"access_token": "fake-access-token" + (f"-{name}" if name else ""), "refresh_token": "fake-refresh-token", "expires_in": 28 * 86400})
        if path == "/api/seller/shop/":
            self.calls.append((method, path))
            return self._failure("shops") or Response(200, [{"id": i, "shopTitle": n} for i, n in self.shops.items() if sees is None or i in sees])
        m = re.match(r"^/api/seller/shop/(\d+)/(invoice|v2/invoice/time-slot/get|v2/invoice/time-slot/set)$", path)
        if not m:
            return Response(404, {"errors": [{"code": "not-found", "message": "Not found"}]})
        self.calls.append((method, path))
        shop, route = int(m.group(1)), m.group(2)
        if shop not in self.invoices or (sees is not None and shop not in sees):
            return Response(403, {"errors": [{"code": "forbidden-001", "message": "Shop is not available"}]})
        invs = self.invoices[shop]
        if route == "invoice":
            f = self._failure("list")
            if f:
                return f
            size, page = int(params.get("size", 50)), int(params.get("page", 0))
            rows = sorted(invs.values(), key=lambda r: -r["id"])
            return Response(200, deepcopy(rows[page * size:(page + 1) * size]))
        if route.endswith("/get"):
            f = self._failure("get")
            if f:
                return f
            start = int((body or {}).get("timeFrom") or 0)
            self.gets.append(deepcopy(body or {}))
            if start < _time.time() * 1000 + 50 * 60_000:              # «hozir» → 400 Validation failed (kabinet har doim hozir + 1 soatdan so'raydi)
                return Response(400, {"errors": [{"code": "validation-failed", "message": "Validation failed"}]})
            return Response(200, {"payload": {"timeSlots": [dict(s) for s in self.slots if s["timeFrom"] >= start]}})
        f = self._failure("set")
        if f:
            return f
        b = body or {}
        self.sets.append(deepcopy(b))
        ids = [int(i) for i in b.get("invoiceIds") or []]
        if not ids or any(i not in invs for i in ids):
            return Response(404, {"errors": [{"code": "not-found", "message": "Invoice not found"}]})
        rows = [invs[i] for i in ids]
        if any(r["invoiceStatus"]["value"] != "CREATED" or r["remainingAmountOfUpdates"] <= 0 for r in rows):
            return Response(400, {"errors": [{"code": "002-invoice-not-editable", "message": "Invoice cannot be edited"}]})
        slot = next((s for s in self.slots if s["timeFrom"] == int(b.get("timeFrom") or 0)), None)
        if slot is None:
            return Response(400, {"errors": [{"code": "bad-request", "message": "Time slot cannot be reserved"}]})
        self.slots.remove(slot)
        res = {"id": 5000 + len(self.sets), "status": "RESERVED", "timeFrom": slot["timeFrom"], "timeTo": slot["timeTo"]}
        for r in rows:                                               # bron qilingan aktga set = KO'CHIRISH (eski slot yana bo'shaydi); har set bitta o'zgartirishni sarflaydi
            old = r.get("timeSlotReservation")
            if old and not any(s["timeFrom"] == old["timeFrom"] for s in self.slots):
                self.slots.append({"timeFrom": old["timeFrom"], "timeTo": old["timeTo"]})
                self.slots.sort(key=lambda s: s["timeFrom"])
            r["timeSlotReservation"], r["remainingAmountOfUpdates"] = dict(res), r["remainingAmountOfUpdates"] - 1
        if self.fail.get("set_after") == "500":                      # yozildi, lekin javob yo'qoldi (noaniq natija)
            return Response(500, {"error": "fake"})
        return Response(200, {"payload": {"timeSlotReservation": res}})
