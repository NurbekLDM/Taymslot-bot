"""Telegram Bot API klienti (httpx, long polling). Xato matnida token hech qachon ko'rinmaydi."""
from __future__ import annotations

import threading
from typing import Any

from app.config import settings


class TgError(Exception):
    def __init__(self, code: int, description: str, retry_after: int | None = None):
        super().__init__(f"Telegram {code}: {description}")
        self.code, self.description, self.retry_after = code, description, retry_after

    @property
    def permanent(self) -> bool:
        """Bot bloklangan / chat yo'q — qayta urinish foydasiz."""
        d = self.description.lower()
        return self.code in (401, 403) or "chat not found" in d or "user is deactivated" in d


class Telegram:
    def __init__(self, token: str):
        import httpx
        self._base = f"https://api.telegram.org/bot{token}/"
        self._http = httpx.Client(timeout=40)

    def call(self, method: str, **params: Any) -> Any:
        import httpx
        try:
            r = self._http.post(self._base + method, json={k: v for k, v in params.items() if v is not None},
                                timeout=params.get("timeout", 0) + 15 if method == "getUpdates" else 15)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TgError(0, f"aloqa xatosi: {type(e).__name__}") from None
        if not data.get("ok"):
            raise TgError(int(data.get("error_code") or r.status_code), str(data.get("description") or ""), (data.get("parameters") or {}).get("retry_after"))
        return data.get("result")

    def upload(self, method: str, files: dict, **params: Any) -> Any:
        """Fayl bilan chaqiruv (multipart): sendPhoto va h.k."""
        import json

        import httpx
        try:
            r = self._http.post(self._base + method, files=files, timeout=40,
                                data={k: (v if isinstance(v, str) else json.dumps(v)) for k, v in params.items() if v is not None})
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TgError(0, f"aloqa xatosi: {type(e).__name__}") from None
        if not data.get("ok"):
            raise TgError(int(data.get("error_code") or r.status_code), str(data.get("description") or ""), (data.get("parameters") or {}).get("retry_after"))
        return data.get("result")


class FakeTelegram:
    """Testlar va TELEGRAM_MODE=fake: hech narsa yuborilmaydi, chaqiruvlar `sent` da saqlanadi."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.fail: TgError | None = None
        self._id = 100

    def call(self, method: str, **params: Any) -> Any:
        if method == "getUpdates":
            return []
        if self.fail is not None:
            raise self.fail
        self.sent.append((method, params))
        self._id += 1
        return {"message_id": self._id, "username": "fake_bot", "photo": [{"file_id": f"file-{self._id}"}]} if method != "answerCallbackQuery" else True

    def upload(self, method: str, files: dict, **params: Any) -> Any:
        return self.call(method, **params, **{k: f"<{len(v[1])} bayt>" for k, v in files.items()})


_api = None
_lock = threading.Lock()


def api():
    global _api
    with _lock:
        if _api is None:
            _api = Telegram(settings.telegram_bot_token) if settings.telegram_mode == "live" and settings.telegram_bot_token else FakeTelegram()
        return _api


def set_api(a) -> None:
    global _api
    _api = a
    _me.clear()


_me: dict = {}


def username() -> str:
    """Botning @username'i (taklif havolasi uchun) — bir marta so'raladi."""
    if "u" not in _me:
        try:
            _me["u"] = str((api().call("getMe") or {}).get("username") or "")
        except TgError:
            return ""
    return _me["u"]


def photo(chat_id: int, image, caption: str = "", markup: dict | None = None) -> Any:
    """Rasm yuborish: image — PNG baytlari (yuklanadi) yoki oldin yuklangan rasmning file_id'si."""
    kw = dict(chat_id=chat_id, caption=caption[:1024] or None, parse_mode="HTML", reply_markup=markup)
    if isinstance(image, (bytes, bytearray)):
        return api().upload("sendPhoto", {"photo": ("taymslot.png", bytes(image), "image/png")}, **kw)
    return api().call("sendPhoto", photo=image, **kw)


def send(chat_id: int, text: str, markup: dict | None = None, silent: bool = False) -> Any:
    return api().call("sendMessage", chat_id=chat_id, text=text[:4096], parse_mode="HTML", reply_markup=markup,
                      disable_notification=silent or None, link_preview_options={"is_disabled": True})


def copy(chat_id: int, from_chat_id: int, message_id: int) -> Any:
    """Xabarni aynan o'zidek (rasm, video, fayl, izoh va formatlash bilan) ko'chirish — «Forwarded from» yozuvisiz."""
    return api().call("copyMessage", chat_id=chat_id, from_chat_id=from_chat_id, message_id=message_id)


def edit(chat_id: int, message_id: int, text: str, markup: dict | None = None) -> Any:
    try:
        return api().call("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4096], parse_mode="HTML",
                          reply_markup=markup or {"inline_keyboard": []}, link_preview_options={"is_disabled": True})
    except TgError as e:
        if "not modified" in e.description.lower():
            return None
        raise


def answer(callback_id: str, text: str | None = None, alert: bool = False) -> None:
    try:
        api().call("answerCallbackQuery", callback_query_id=callback_id, text=(text or "")[:190] or None, show_alert=alert or None)
    except TgError:
        pass


def kb(rows: list[list[tuple[str, str]]]) -> dict:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows if row]}
