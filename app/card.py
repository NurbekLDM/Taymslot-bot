"""Surilgan nakladnoy uchun rasmli kartochka (PNG, Pillow). Pillow o'rnatilmagan yoki chizishda xato bo'lsa — None: xabar rasmsiz, matn bilan ketadi."""
from __future__ import annotations

import io
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

log = logging.getLogger("taymslot.card")
TZ = ZoneInfo("Asia/Tashkent")
W, H = 1080, 1080
BG, PANEL, LINE = (11, 11, 26), (22, 22, 46), (44, 44, 84)
TEXT, MUT, GREEN, VIOLET = (240, 240, 250), (150, 152, 185), (74, 222, 128), (139, 92, 246)

MONTHS = {"uz": ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"],
          "ru": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]}
DAYS = {"uz": ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"],
        "ru": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]}
S = {
    "moved": ("Nakladnoy yaqinroq kunga surildi", "Накладная перенесена на более раннюю дату"),
    "booked": ("Nakladnoy uchun taymslot olindi", "Для накладной забронирован таймслот"),
    "items": ("dona tovar", "шт. товара"),
    "slot": ("Taymslot", "Таймслот"),
    "inv": ("Nakladnoy", "Накладная"),
    "new": ("YANGI KUN", "НОВАЯ ДАТА"),
    "was": ("AVVAL", "БЫЛО"),
    "gain": ("{n} kun oldinga", "на {n} дн. раньше"),
    "search": ("Qidiruv", "Поиск"),
    "checks": ("Tekshiruvlar", "Проверок"),
    "total": ("Bot jami surgan", "Всего перенесено"),
    "total_v": ("{n} ta nakladnoy", "{n} накладных"),
    "cta": ("Nakladnoyingizni ham suramiz", "Перенесём и вашу накладную"),
    "h": ("soat", "ч"), "m": ("daq", "мин"), "s": ("soniya", "сек"),
}


def _s(lang: str, key: str, **kw) -> str:
    v = S[key][1 if lang == "ru" else 0]
    return v.format(**kw) if kw else v


def _dt(v) -> datetime | None:
    if not v:
        return None
    d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
    return d.astimezone(TZ)


def day_label(lang: str, v, weekday: bool = True) -> str:
    d = _dt(v)
    if d is None:
        return "—"
    L = "ru" if lang == "ru" else "uz"
    base = f"{d.day} {MONTHS[L][d.month - 1]}" if L == "ru" else f"{d.day}-{MONTHS[L][d.month - 1]}"
    return base + (f", {DAYS[L][d.weekday()]}" if weekday else "")


def duration(lang: str, sec) -> str:
    sec = int(sec or 0)
    if sec < 60:
        return f"{sec} {_s(lang, 's')}"
    h, m = sec // 3600, sec % 3600 // 60
    return f"{h} {_s(lang, 'h')} {m} {_s(lang, 'm')}" if h else f"{m} {_s(lang, 'm')}"


def num(n) -> str:
    return f"{int(n or 0):,}".replace(",", " ")


def gain_days(p: dict) -> int:
    a, b = _dt(p.get("movedFrom")), _dt(p.get("slotFrom"))
    return max(0, (a.date() - b.date()).days) if a and b else 0


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    names = (["DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "segoeuib.ttf", "arialbd.ttf"] if bold
             else ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "segoeui.ttf", "arial.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def booked(p: dict, lang: str = "uz") -> bytes | None:
    """p: invoice (yashirilgan raqam), qty, slotFrom, slotTo, movedFrom, searchSec, checks, total, bot."""
    try:
        from PIL import Image, ImageDraw, ImageFilter
    except ImportError:
        return None
    try:
        img = Image.new("RGB", (W, H), BG)
        glow = Image.new("RGB", (W, H), BG)
        g = ImageDraw.Draw(glow)
        g.ellipse((-260, -320, 620, 420), fill=(58, 34, 130))
        g.ellipse((640, 700, 1380, 1380), fill=(20, 70, 60))
        img = Image.blend(img, glow.filter(ImageFilter.GaussianBlur(170)), 0.9)
        d = ImageDraw.Draw(img)
        moved = bool(p.get("movedFrom"))
        x = 64

        # sarlavha
        d.rounded_rectangle((x, 56, x + 64, 120), 18, fill=VIOLET)
        d.text((x + 32, 88), "T", font=_font(40, True), fill="white", anchor="mm")
        d.text((x + 84, 62), "Taymslot bot", font=_font(34, True), fill=TEXT)
        d.text((x + 84, 102), _s(lang, "moved" if moved else "booked"), font=_font(22), fill=MUT)
        now = datetime.now(TZ)
        d.text((W - x, 88), f"{now:%d.%m.%Y · %H:%M}", font=_font(22), fill=MUT, anchor="rm")

        # katta raqam
        y = 190
        if p.get("qty"):
            big = _font(190, True)
            d.text((x - 6, y), num(p["qty"]), font=big, fill=GREEN)
            wd = d.textlength(num(p["qty"]), font=big)
            d.text((x + wd + 22, y + 142), _s(lang, "items"), font=_font(40, True), fill=TEXT)
        else:
            d.text((x - 4, y + 30), _s(lang, "slot"), font=_font(150, True), fill=GREEN)
        d.text((x, y + 236), f"{_s(lang, 'inv')} №{p.get('invoice') or '—'}", font=_font(34), fill=MUT)

        # sana paneli
        top = 520
        d.rounded_rectangle((x, top, W - x, top + 270), 32, fill=PANEL, outline=LINE, width=2)
        a, b = _dt(p.get("slotFrom")), _dt(p.get("slotTo"))
        hours = f"{a:%H:%M}" + (f" – {b:%H:%M}" if b else "") if a else ""
        if moved:
            mid = W // 2 + 10
            d.text((x + 40, top + 36), _s(lang, "was"), font=_font(22, True), fill=MUT)
            old = day_label(lang, p["movedFrom"], False)
            d.text((x + 40, top + 76), old, font=_font(44, True), fill=MUT)
            ow = d.textlength(old, font=_font(44, True))
            d.line((x + 36, top + 104, x + 44 + ow, top + 104), fill=MUT, width=4)
            d.text((x + 40, top + 136), day_label(lang, p["movedFrom"], True).split(", ")[-1], font=_font(26), fill=MUT)
            d.text((mid - 70, top + 100), "→", font=_font(70, True), fill=VIOLET, anchor="mm")
            d.text((mid, top + 36), _s(lang, "new"), font=_font(22, True), fill=GREEN)
            d.text((mid, top + 70), day_label(lang, p.get("slotFrom"), False), font=_font(56, True), fill=TEXT)
            d.text((mid, top + 140), f"{day_label(lang, p.get('slotFrom')).split(', ')[-1]} · {hours}", font=_font(28), fill=MUT)
            n = gain_days(p)
            if n > 0:
                label = _s(lang, "gain", n=n)
                lw = d.textlength(label, font=_font(30, True))
                d.rounded_rectangle((x + 40, top + 196, x + 80 + lw, top + 246), 25, fill=(18, 60, 38))
                d.text((x + 60, top + 221), label, font=_font(30, True), fill=GREEN, anchor="lm")
        else:
            d.text((x + 40, top + 40), _s(lang, "new"), font=_font(22, True), fill=GREEN)
            d.text((x + 40, top + 80), day_label(lang, p.get("slotFrom")), font=_font(62, True), fill=TEXT)
            d.text((x + 40, top + 170), hours, font=_font(46, True), fill=VIOLET)

        # uchta ko'rsatkich
        top2, gap = 826, 20
        cells = [(_s(lang, "search"), duration(lang, p.get("searchSec")) if p.get("searchSec") else "—"),
                 (_s(lang, "checks"), num(p.get("checks")) if p.get("checks") else "—"),
                 (_s(lang, "total"), _s(lang, "total_v", n=num(p.get("total") or 1)))]
        cw = (W - 2 * x - 2 * gap) // 3
        for i, (label, val) in enumerate(cells):
            x0 = x + i * (cw + gap)
            d.rounded_rectangle((x0, top2, x0 + cw, top2 + 120), 24, fill=PANEL, outline=LINE, width=2)
            d.text((x0 + 24, top2 + 22), label, font=_font(22), fill=MUT)
            size = 34
            while size > 20 and d.textlength(val, font=_font(size, True)) > cw - 48:
                size -= 2
            d.text((x0 + 24, top2 + 60), val, font=_font(size, True), fill=TEXT)

        # pastki qator
        d.text((x, 1010), _s(lang, "cta"), font=_font(28), fill=MUT, anchor="lm")
        if p.get("bot"):
            tag = "@" + str(p["bot"])
            tw = d.textlength(tag, font=_font(28, True))
            d.rounded_rectangle((W - x - tw - 48, 982, W - x, 1038), 28, fill=VIOLET)
            d.text((W - x - 24, 1010), tag, font=_font(28, True), fill="white", anchor="rm")
        out = io.BytesIO()
        img.save(out, "PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        log.exception("kartochka chizilmadi")
        return None
