"""Uzum seller kabinet (api-seller.uzum.uz) bilan ishlash: umumiy menejer sessiyasi, pacer va FBO taymslot endpointlari.

Qoidalar (Sellway'da real xatolardan o'rganilgan):
  * token hech qachon logga / xato matniga chiqmaydi; pacer kaliti — tokenning sha256 xeshi;
  * har chaqiruv BITTA urinish: 429 darhol xato bo'lib qaytadi, kutishni kuzatuvchi o'zi boshqaradi;
  * 401 — sessiya o'lgan; 403 — ruxsat yo'q, sessiya tirik;
  * bitta sessiyada bir vaqtda 1 ta so'rov, oralig'i ≥ gap, hammasi birga ≤ rps; foydalanuvchi so'rovi fon kuzatuvchisidan oldin."""
from __future__ import annotations

import base64
import hashlib
import heapq
import itertools
import json
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select

from app import db as D
from app.config import settings

log = logging.getLogger("taymslot.uzum")

SELLER_WEB = "https://seller.uzum.uz"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
REFRESH_BEFORE = timedelta(days=3)
CHECK_FRESH = timedelta(minutes=5)
CHECK_STALE_OK = timedelta(minutes=30)


class UzumError(Exception):
    def __init__(self, message: str, status: int | None = None, payload: Any = None):
        super().__init__(message)
        self.message, self.status, self.payload = message, status, payload


class SessionExpired(UzumError):
    pass


class AccessForbidden(UzumError):
    pass


class CabinetNotConnected(UzumError):
    pass


@dataclass
class Response:
    status: int
    data: Any


def error_text(data: Any, default: str) -> str:
    if isinstance(data, dict):
        errs = data.get("errors")
        if isinstance(errs, list) and errs and isinstance(errs[0], dict):
            return str(errs[0].get("message") or errs[0].get("code") or default)[:300]
        for k in ("error_description", "message", "error"):
            if isinstance(data.get(k), str) and data[k]:
                return data[k][:300]
    return default


class HttpxTransport:
    def __init__(self) -> None:
        import httpx
        self._http = httpx.Client(timeout=settings.uzum_timeout, follow_redirects=True)

    def send(self, method: str, url: str, *, headers: dict, params: dict | None = None, json: Any = None, data: dict | None = None) -> Response:
        import httpx
        try:
            r = self._http.request(method, url, headers=headers, params=params, json=json, data=data)
        except httpx.HTTPError as e:
            raise UzumError(f"Uzum bilan aloqa xatosi: {type(e).__name__}") from None
        try:
            body = r.json()
        except ValueError:
            body = None
        return Response(r.status_code, body)


_transport = None
_tlock = threading.Lock()


def transport():
    global _transport
    with _tlock:
        if _transport is None:
            if settings.uzum_mode == "fake":
                from app.fake_uzum import FakeUzum
                _transport = FakeUzum()
            else:
                _transport = HttpxTransport()
        return _transport


def set_transport(t) -> None:
    global _transport
    _transport = t
    _checked.clear()


def is_live() -> bool:
    return isinstance(transport(), HttpxTransport)


# ─── pacer ──────────────────────────────────────────────────────────────────────

class CabinetPacer:
    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._busy: set[str] = set()
        self._next: dict[str, float] = {}
        self._global_next = 0.0
        self._queue: dict[str, list[tuple[int, int]]] = {}
        self._tickets = itertools.count()
        self._local = threading.local()
        self.gap, self.rps = 0.5, 10.0

    def configure(self, gap_ms: float | None = None, max_rps: float | None = None) -> None:
        with self._cv:
            if gap_ms is not None:
                self.gap = max(0.0, float(gap_ms) / 1000)
            if max_rps is not None:
                self.rps = max(0.0, float(max_rps))

    def background(self, on: bool = True) -> None:
        self._local.low = on

    @contextmanager
    def rush(self) -> Iterator[None]:
        """Band qilish yo'li: shu oqimning so'rovlari navbatning boshiga o'tadi va so'rovlar orasidagi kutishsiz jo'natiladi."""
        prev = getattr(self._local, "rush", False)
        self._local.rush = True
        try:
            yield
        finally:
            self._local.rush = prev

    @contextmanager
    def slot(self, key: str) -> Iterator[None]:
        wait = self._acquire(key)
        try:
            if wait > 0:
                time.sleep(wait)
            yield
        finally:
            with self._cv:
                self._busy.discard(key)
                self._cv.notify_all()

    def _acquire(self, key: str) -> float:
        rush = getattr(self._local, "rush", False)
        me = (-1 if rush else 1 if getattr(self._local, "low", False) else 0, next(self._tickets))
        with self._cv:
            q = self._queue.setdefault(key, [])
            heapq.heappush(q, me)
            while key in self._busy or q[0] != me:
                self._cv.wait()
            heapq.heappop(q)
            if not q:
                del self._queue[key]
            self._busy.add(key)
            now = time.monotonic()
            if rush:                                                  # kutishsiz; keyingi oddiy so'rov esa odatdagi oraliqni saqlaydi
                self._next[key] = now + self.gap
                return 0.0
            start = max(now, self._next.get(key, 0.0))
            if self.rps > 0:
                start = max(start, self._global_next)
                self._global_next = start + 1.0 / self.rps
            self._next[key] = start + self.gap
            return start - now


pacer = CabinetPacer()


# ─── sessiya (umumiy menejer akkaunti) ──────────────────────────────────────────

def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("uzum-session|" + settings.app_secret).encode()).digest()))


def _enc(v: str | None) -> str | None:
    return _fernet().encrypt(v.encode()).decode() if v else None


def _dec(v: str | None) -> str | None:
    if not v:
        return None
    try:
        return _fernet().decrypt(v.encode()).decode()
    except InvalidToken:
        return None


def _h(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()[:32]


def web_headers(with_basic: bool = True) -> dict:
    h = {"Origin": SELLER_WEB, "Referer": f"{SELLER_WEB}/", "Access-Content-Allow-Origin": "*", "User-Agent": BROWSER_UA}
    if with_basic and settings.uzum_auth_basic:
        h["Authorization"] = "Basic " + base64.b64encode(settings.uzum_auth_basic.encode()).decode()
    return h


def jwt_expiry(token: str) -> datetime | None:
    try:
        p = token.split(".")[1]
        p += "=" * (-len(p) % 4)
        exp = json.loads(base64.urlsafe_b64decode(p)).get("exp")
        return datetime.fromtimestamp(int(exp), tz=timezone.utc) if exp else None
    except (IndexError, ValueError, TypeError):
        return None


def _row(db, sid: int = 1) -> D.UzumSession | None:
    row = db.get(D.UzumSession, sid)
    if row is None and sid == 1:
        row = D.UzumSession(id=1, status="NONE")
        db.add(row)
        db.flush()
    return row


def token(db, sid: int | None = None) -> str | None:
    """Akkaunt tokeni. 1-akkaunt uchun .env dagi UZUM_SELLER_TOKEN ustun."""
    sid = sid or 1
    if sid == 1 and settings.uzum_seller_token:
        return settings.uzum_seller_token
    row = _row(db, sid)
    return _dec(row.access_token) if row is not None else None


def rows(db) -> list[D.UzumSession]:
    _row(db, 1)
    return list(db.scalars(select(D.UzumSession).order_by(D.UzumSession.id)))


def usable(db) -> list[int]:
    """Ishlayotgan akkauntlar (tokeni bor, sessiyasi o'lmagan)."""
    return [r.id for r in rows(db) if (r.id == 1 and settings.uzum_seller_token) or (r.access_token and r.status == "VALID")]


def phone(db, sid: int | None) -> str:
    row = _row(db, sid or 1)
    v = (row.phone if row is not None else None) or (D.cfg(db).get("managerPhone") if (sid or 1) == 1 else None)
    v = str(v or "").strip()
    bare = v.replace(" ", "").replace("-", "").removeprefix("+")
    return bare[3:] if bare.isdigit() and len(bare) == 12 and bare.startswith("998") else v   # hamma joyda bir xil: 9 xonali («934840312»)


_seen_by: dict[int, set[str]] = {}                               # akkaunt → shu akkaunt ko'radigan do'konlar (sinxronda yangilanadi)


def note_seen(sid: int, exts) -> None:
    _seen_by[sid] = {str(x) for x in exts}


def drop_seen(sid: int, shop_ext: str) -> None:
    _seen_by.get(sid, set()).discard(str(shop_ext))


def pollers(db, shop_ext: str) -> list[int]:
    """Do'kon slotlarini so'ray oladigan akkauntlar: asosiysi birinchi, keyin shu do'konni ko'radigan boshqa ishlayotgan akkauntlar.
    Sotuvchi ikki raqamni ham Menejer qilib qoldirsa — so'rovlar navbat bilan ketadi va do'kon ikki barobar tez tekshiriladi."""
    prim, ext = sid_of(db, shop_ext), str(shop_ext)
    extra = [s for s in sorted(_seen_by) if s != prim and ext in _seen_by[s]]
    if not extra:
        return [prim]
    ok = set(usable(db))
    return [prim] + [s for s in extra if s in ok]


def sid_of(db, shop_ext: str) -> int:
    """Do'kon qaysi akkaunt orqali ishlaydi."""
    return db.scalar(select(D.Shop.session_id).where(D.Shop.external_id == str(shop_ext))) or 1


def shop_count(db, sid: int) -> int:
    """Akkauntga biriktirilgan (yoki ko'chib kelayotgan) faol do'konlar."""
    eff = func.coalesce(D.Shop.move_to, D.Shop.session_id, 1)
    return db.scalar(select(func.count()).select_from(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.user_id.is_not(None), eff == sid)) or 0


_checked: dict[str, tuple[datetime, dict]] = {}


def check_token(tok: str) -> dict:
    """check_token: {active, exp, permissions, ...}. Yaroqsiz → SessionExpired."""
    if not tok:
        raise CabinetNotConnected("Uzum kabinet (menejer) ulanmagan")
    r = transport().send("POST", settings.uzum_seller_api_base + "/api/auth/seller/check_token",
                         headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded", **web_headers()}, data={"token": tok})
    if r.status in (400, 401, 403):
        raise SessionExpired(f"Uzum sessiyasi yaroqsiz yoki muddati tugagan (Uzum {r.status})", r.status)
    if r.status >= 400 or not isinstance(r.data, dict):
        raise UzumError(error_text(r.data, f"check_token xatosi ({r.status})"), r.status)
    if not r.data.get("active") or r.data.get("banned"):
        raise SessionExpired("Uzum sessiyasi faol emas", 401)
    _checked[_h(tok)] = (D.now(), r.data)
    return r.data


def _token_request(form: dict) -> dict:
    r = transport().send("POST", settings.uzum_auth_url, headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded", **web_headers()}, data=form)
    if r.status in (400, 401, 403):
        raise SessionExpired(error_text(r.data, "Login yoki parol noto'g'ri"), r.status)
    if r.status >= 400 or not isinstance(r.data, dict) or not r.data.get("access_token"):
        raise UzumError(error_text(r.data, f"Uzum token xatosi ({r.status})"), r.status)
    return r.data


def _ident(info: dict) -> str | None:
    v = info.get("accountId") or info.get("email") or info.get("sellerId")
    return str(v)[:120] if v not in (None, "") else None


def _digits(v: str | None) -> str:
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-9:]


def _place(db, access: str, hint: str | None) -> tuple[int, bool, str | None]:
    """Token qaysi qatorga tegishli: o'sha Uzum akkaunti allaqachon bor bo'lsa — o'sha (qayta kirish), bo'lmasa yangi qator. -> (id, yangi, ident)."""
    ident = _ident(check_token(access))
    all_rows = rows(db)
    for r in all_rows:                                                # eski qatorlarning belgisi hali yozilmagan bo'lishi mumkin
        tok = token(db, r.id) if r.ident is None else None
        if tok:
            try:
                r.ident = _ident(check_token(tok))
            except UzumError:
                pass
    for r in all_rows:
        if (ident and r.ident == ident) or (r.ident is None and _digits(hint) and len(_digits(hint)) >= 7 and _digits(phone(db, r.id)) == _digits(hint)):
            return r.id, False, ident
    free = next((r for r in all_rows if r.status == "NONE" and not r.access_token and not (r.id == 1 and settings.uzum_seller_token)
                 and shop_count(db, r.id) == 0), None)
    if free is None:
        free = D.UzumSession(id=max(r.id for r in all_rows) + 1, status="NONE")
        db.add(free)
        db.flush()
    return free.id, True, ident


def _store(db, d: dict, old_refresh: str | None = None, sid: int = 1, ident: str | None = None, hint: str | None = None) -> None:
    row = _row(db, sid)
    exp = jwt_expiry(d["access_token"]) or (D.now() + timedelta(seconds=int(d.get("expires_in") or 28 * 86400)))
    row.access_token, row.refresh_token = _enc(d["access_token"]), _enc(d.get("refresh_token") or old_refresh)
    row.expires_at, row.status, row.error, row.refresh_failed_at, row.updated_at = exp, "VALID", None, None, D.now()
    if ident:
        row.ident = ident
    if hint and not phone(db, sid):
        row.phone = hint.strip()[:200]
    db.commit()


def login(db, username: str, password: str, sid: int | None = None) -> tuple[int, bool]:
    """Akkauntni login/parol bilan ulash. Parol saqlanmaydi. sid berilmasa: shu akkaunt bor bo'lsa — qayta kirish, bo'lmasa YANGI akkaunt. -> (id, yangi)."""
    username = username.strip()
    bare = username.replace(" ", "").replace("-", "").removeprefix("+")
    if bare.isdigit() and len(bare) in (9, 12):                           # Uzum raqamni 998 bilan kutadi: «940862255» → «Invalid seller»
        bare = bare if len(bare) == 12 else "998" + bare
    else:
        bare = username
    d = _token_request({"grant_type": "password", "username": bare, "password": password})
    new, ident = False, None
    if sid is None:
        sid, new, ident = _place(db, d["access_token"], username)
    _store(db, d, sid=sid, ident=ident, hint=username)
    return sid, new


def import_token(db, access: str, refresh: str | None = None, sid: int | None = None) -> tuple[int, bool]:
    access = access.strip().removeprefix("Bearer ").strip()
    new, ident = False, None
    if sid is None:
        sid, new, ident = _place(db, access, None)
    else:
        check_token(access)
    _store(db, {"access_token": access, "refresh_token": (refresh or "").strip() or None}, sid=sid, ident=ident)
    return sid, new


def disconnect(db, sid: int = 1) -> None:
    row = _row(db, sid)
    if row is None:
        return
    row.access_token = row.refresh_token = row.expires_at = None
    row.status, row.updated_at = "NONE", D.now()
    db.commit()


def refresh_due(db) -> bool:
    """Har akkaunt: tugashidan 3 kun oldin refresh_token bilan yangilash. Muvaffaqiyatsiz bo'lsa 6 soatdan (token tirik) yoki 5 daqiqadan (o'lgan) keyin qayta."""
    done = False
    for row in rows(db):
        rt = _dec(row.refresh_token)
        exp, now = D.aware(row.expires_at), D.now()
        if not rt or exp is None or exp - now > REFRESH_BEFORE:
            continue
        failed = D.aware(row.refresh_failed_at)
        if failed and now - failed < (timedelta(hours=6) if exp > now else timedelta(minutes=5)):
            continue
        try:
            _store(db, _token_request({"grant_type": "refresh_token", "refresh_token": rt}), rt, sid=row.id)
            log.info("uzum sessiyasi yangilandi (akkaunt %s)", row.id)
            done = True
        except UzumError as e:
            row.refresh_failed_at, row.error = now, e.message[:300]
            db.commit()
            log.warning("uzum sessiyasini yangilab bo'lmadi (akkaunt %s): %s", row.id, e.message)
    return done


_revived: dict[int, datetime] = {}


def revive(db, sid: int = 1) -> bool:
    """Sessiya o'ldi (masalan shu akkauntga boshqa joydan kirildi): refresh_token bilan darhol yangi token olishga urinish. Akkauntga 10 daqiqada bir marta."""
    row, now = _row(db, sid), D.now()
    rt = _dec(row.refresh_token) if row is not None else None
    last = _revived.get(sid)
    if not rt or (sid == 1 and settings.uzum_seller_token) or (last and now - last < timedelta(minutes=10)):
        return False
    _revived[sid] = now
    try:
        _store(db, _token_request({"grant_type": "refresh_token", "refresh_token": rt}), rt, sid=sid)
    except UzumError as e:
        log.warning("o'lgan uzum sessiyasini tiklab bo'lmadi (akkaunt %s): %s", sid, e.message)
        return False
    log.warning("uzum sessiyasi o'lgan edi — refresh_token bilan tiklandi (akkaunt %s)", sid)
    return True


def mark_dead(db, msg: str, sid: int = 1) -> None:
    row = _row(db, sid)
    if row is not None and row.status != "EXPIRED" and revive(db, sid):
        return
    if row is not None and row.status != "EXPIRED":
        log.warning("uzum sessiyasi o'ldi (akkaunt %s): %s", sid, msg)
        row.status, row.error, row.updated_at = "EXPIRED", msg[:300], D.now()
        db.commit()


def session_state(db, live: bool = False, sid: int = 1) -> dict:
    row = _row(db, sid)
    tok = token(db, sid)
    env = sid == 1 and bool(settings.uzum_seller_token)
    status = "NONE" if not tok else "VALID" if env and row.status == "NONE" else row.status
    out = {"id": sid, "phone": phone(db, sid), "status": status, "expiresAt": D.iso(row.expires_at), "error": row.error, "refreshable": bool(row.refresh_token),
           "source": "env" if env else "stored", "updatedAt": D.iso(row.updated_at), "shops": None, "shopCount": shop_count(db, sid),
           "moving": db.scalar(select(func.count()).select_from(D.Shop).where(D.Shop.is_active.is_(True), D.Shop.move_to == sid)) or 0}
    if live and tok:
        try:
            info = check_token(tok)
            out["status"], out["error"] = "VALID", None
            out["email"] = info.get("email")
            out["shops"] = len(list_shops(db, sid))
            if row.status != "VALID" and not env:
                row.status, row.error = "VALID", None
                db.commit()
        except SessionExpired as e:
            out["status"], out["error"] = "EXPIRED", e.message
            mark_dead(db, e.message, sid)
        except UzumError as e:
            out["error"] = e.message
    return out


def accounts(db, live: bool = False) -> list[dict]:
    """Hamma akkauntlar holati (uzilgan va do'koni qolmaganlari ko'rsatilmaydi, 1-akkaunt har doim bor)."""
    out = [session_state(db, live, r.id) for r in rows(db)]
    return [a for a in out if a["id"] == 1 or a["status"] != "NONE" or a["shopCount"] or a["moving"]]


# ─── kabinet chaqiruvlari ───────────────────────────────────────────────────────

class Cabinet:
    """Bitta so'rov = pacer'ning bitta sloti. check_token natijasi 5 daqiqa keshlanadi, shuning uchun tekshiruv BITTA Uzum so'rovi."""

    def __init__(self, db, sid: int | None = None) -> None:
        tok = token(db, sid)
        if not tok:
            raise CabinetNotConnected("Uzum kabinet (menejer) ulanmagan")
        self._tok, self.key, self._db, self.sid = tok, _h(tok), db, sid or 1

    def _ensure(self) -> None:
        c = _checked.get(self.key)
        if c and D.now() - c[0] <= CHECK_FRESH:
            return
        try:
            check_token(self._tok)
        except SessionExpired:
            raise
        except UzumError:
            if not (c and D.now() - c[0] <= CHECK_STALE_OK):       # Uzum vaqtinchalik xato berdi: 30 daqiqagacha eski natija ishlatiladi
                raise

    def request(self, method: str, path: str, *, params: dict | None = None, body: Any = None) -> Any:
        with pacer.slot(self.key) if is_live() else _null():
            self._ensure()
            headers = {"Accept": "application/json", "Accept-Language": "uz-UZ", "Authorization": f"Bearer {self._tok}",
                       "Origin": SELLER_WEB, "Referer": f"{SELLER_WEB}/", "User-Agent": BROWSER_UA}
            r = transport().send(method, settings.uzum_seller_api_base + path, headers=headers, params=params, json=body() if callable(body) else body)
        if r.status == 401:
            _checked.pop(self.key, None)
            raise SessionExpired(error_text(r.data, "Uzum sessiyasi yaroqsiz yoki muddati tugagan"), 401)
        if r.status == 403:
            raise AccessForbidden(error_text(r.data, "Uzum ruxsati yetarli emas (403)"), 403, r.data)
        if r.status >= 400:
            raise UzumError(error_text(r.data, f"Uzum xatosi ({r.status})"), r.status, r.data)
        return r.data


@contextmanager
def _null():
    yield


def _payload(data: Any) -> Any:
    return data.get("payload") if isinstance(data, dict) and "payload" in data else data


def list_shops(db, sid: int | None = None) -> list[dict]:
    data = Cabinet(db, sid).request("GET", "/api/seller/shop/")
    data = _payload(data)
    out = []
    for s in data if isinstance(data, list) else []:
        if isinstance(s, dict) and s.get("id") is not None:
            title = s.get("shopTitle")
            if isinstance(title, dict):
                title = title.get("uz") or title.get("ru") or next(iter(title.values()), None)
            out.append({"id": str(s["id"]), "name": str(title or f"Do'kon {s['id']}")[:300]})
    return out


def invoice_page(db, shop_id: str, page: int = 0, size: int = 50) -> list[dict]:
    data = _payload(Cabinet(db, sid_of(db, shop_id)).request("GET", f"/api/seller/shop/{shop_id}/invoice", params={"page": page, "size": size}))
    if isinstance(data, dict):
        for k in ("content", "invoices", "items", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _int(v):
    return int(v) if str(v).isdigit() else v


def time_slots_get(db, shop_id: str, invoice_id: str, pool_source: str, time_from_ms: int, sid: int | None = None) -> list[dict]:
    """timeFrom = so'rov haqiqatda jo'natilgan paytdagi «hozir + 1 soat» (chaqiruvchi callable berishi mumkin)."""
    def body():
        return {"invoiceIds": [_int(invoice_id)], "poolSource": pool_source, "timeFrom": int(time_from_ms() if callable(time_from_ms) else time_from_ms)}
    data = _payload(Cabinet(db, sid or sid_of(db, shop_id)).request("POST", f"/api/seller/shop/{shop_id}/v2/invoice/time-slot/get", body=body))
    if isinstance(data, dict):
        data = data.get("timeSlots")
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def time_slot_set(db, shop_id: str, invoice_id: str, stock_id: str, pool_source: str, time_from_ms: int) -> dict:
    """YOZISH. Har set bitta remainingAmountOfUpdates sarflaydi; bekor qilish so'rovi yo'q."""
    body = {"timeFrom": int(time_from_ms), "invoiceIds": [_int(invoice_id)], "stockId": _int(stock_id), "poolSource": pool_source}
    data = _payload(Cabinet(db, sid_of(db, shop_id)).request("POST", f"/api/seller/shop/{shop_id}/v2/invoice/time-slot/set", body=body))
    return data if isinstance(data, dict) else {}
