# Taymslot bot

Uzum FBO nakladnoylari uchun bo'sh taymslotni kuzatadigan va (rozilik bilan) o'zi band qiladigan Telegram bot + admin panel.
Sellway'dagi «Taymslot kuzatuvchi / Avto-taymslot» funksiyasining alohida dasturi (talablar: `TAYMSLOT_TALABLAR.md`).

## Qanday ishlaydi

1. Sotuvchi botda do'konini ulaydi: umumiy menejer raqamini Uzum kabinetida «Menejer» qilib qo'shadi va botga do'kon ID sini yuboradi.
2. Nakladnoy, sanalar va soatlarni tanlaydi; rejim: **🔔 Faqat xabar ber** yoki **🤖 Avtomatik band qil**.
3. Bot Uzum'dan bo'sh slotlarni har ~5 soniyada so'raydi. Mos slot chiqsa — darhol xabar («✅ Band qilish» tugmasi bilan) yoki o'zi band qiladi.
4. Band qilingandan keyin ertaroq slot bo'shasa, «⏩ Ko'chirish» taklif qilinadi (faqat tugma bosilganda ko'chiriladi).
5. Do'konda **Avto-taymslot** yoqilsa, har yangi nakladnoyga kuzatuv o'zi yaratiladi; o'chiq bo'lsa, yangi nakladnoy haqida savol keladi.
6. `/slot` — hamma kuzatuvlar va slot kutayotgan nakladnoylar bitta xabarda.

To'lov: obuna yo'q — **har bir muvaffaqiyatli surish (slot band qilish) uchun** balansdan narx yechiladi. Narxni admin panel → Sozlamalar'da admin belgilaydi
(«1 ta surish narxi», 0 = bepul). Balansni admin to'ldiradi. Pul Uzum'ga yozishdan oldin yechiladi va slot olinmasa darhol qaytariladi; ertaroq slotga ko'chirish bepul.
Balans yetmasa bot o'zi band qilmaydi — faqat xabar beradi. Admin belgilagan foydalanuvchi («Cheksiz tarif») va `ADMIN_TELEGRAM_IDS` dagilardan pul yechilmaydi.

## Ishga tushirish

```
pip install -r requirements.txt
copy .env.example .env        # TELEGRAM_BOT_TOKEN, ADMIN_PASSWORD, ADMIN_TELEGRAM_IDS ni to'ldiring
python -m app.main            # admin panel: http://127.0.0.1:8080
```

Keyin admin panelda: **Sozlamalar → Uzum menejer akkaunti** (login/parol yoki token), **menejer telefon raqami**, va tayyor bo'lgach **«Uzum'da band qilish yoqilgan»**.

Sinov (haqiqiy Uzum va Telegram'siz): `python scripts/demo.py` → http://127.0.0.1:8099 (admin / demo). Testlar: `python -m pytest -q`.

## Vercel'ga joylash

Vercel'da doimiy jarayon va doimiy disk yo'q, shuning uchun u yerda dastur boshqacha ishlaydi:
bot — **webhook** orqali (`/api/tg/webhook`), kuzatuv — har daqiqada **cron** chaqiradigan `/api/cron/tick` ichida (bitta chaqiruv ~55 soniya aylanadi), baza — **PostgreSQL**.

1. Postgres yarating (Vercel → Storage → Neon; hudud Frankfurt, funksiya ham `fra1` da).
2. Project → Settings → Environment Variables:

   | O'zgaruvchi | Qiymat |
   |---|---|
   | `DATABASE_URL` | Postgres manzili (Neon integratsiyasi o'zi qo'yadi; «pooled» manzil ma'qul) |
   | `APP_SECRET` | kamida 32 belgili tasodifiy satr — **keyin o'zgartirmang** (Uzum tokeni shu bilan shifrlangan) |
   | `ADMIN_PASSWORD` | admin panel paroli |
   | `CRON_SECRET` | tasodifiy satr — Vercel Cron shu bilan `/api/cron/tick` ni chaqiradi |
   | `TELEGRAM_BOT_TOKEN`, `ADMIN_TELEGRAM_IDS` | bot tokeni va admin ID lari |
   | `PUBLIC_URL` | ixtiyoriy: o'z domeningiz (`https://bot.example.uz`) |

3. `vercel --prod` (yoki GitHub'dan import). Keyin admin panel → **Sozlamalar → «Webhookni ulash»** ni bir marta bosing, Uzum akkauntini ulang.
4. **Kuzatuvni ishga tushiruvchi pinger.** Vercel Hobby (tekin) tarifida cron kuniga faqat bir marta ishlaydi, shuning uchun `vercel.json` da cron yo'q.
   Tashqi tekin pinger (masalan cron-job.org) **har daqiqada** shuni chaqirsin:
   `GET https://<domen>/api/cron/tick`, sarlavha `Authorization: Bearer <CRON_SECRET>`, timeout — eng kattasi (30 soniya).
   Pinger javobni 30 soniyadan ortiq kutmaydi, shuning uchun tekshiruv **ikki bo'lakli zanjir**: pinger chaqirgan bo'lak 25 soniya ishlaydi
   (`TICK_SECONDS=25`) va tugashida o'zi ikkinchi bo'lakni ishga tushiradi (`TICK_CHAIN_SECONDS=30`). Natijada slotlar daqiqa davomida
   uzluksiz, har ~5 soniyada tekshiriladi (daqiqa oxirida ~5 soniyalik tanaffus). Zanjirni o'chirish: `TICK_CHAIN_SECONDS=0`.
   Pinger ishlamasa bot javob beradi, lekin slotlar tekshirilmaydi.

Vercel Pro'ga o'tsangiz pinger o'rniga `vercel.json` ga qo'shing: `"crons": [{ "path": "/api/cron/tick", "schedule": "* * * * *" }]`.
Tekin tarifda funksiya ishlash vaqti cheklangan: tick deyarli uzluksiz ishlagani uchun limitga yetib qolishi mumkin — Vercel → Usage'ni kuzating,
kerak bo'lsa `TICK_CHAIN_SECONDS` ni kamaytiring. Pro cron bilan: `TICK_SECONDS=55`, `TICK_CHAIN_SECONDS=0`.

Farqlari: ikki tick orasida bir necha soniya tanaffus bo'ladi; so'rovlar tezligi cheklovi (pacer) faqat bitta nusxa ichida amal qiladi,
shuning uchun foydalanuvchi tugma bosgan payt fon tekshiruvi bilan ustma-ust tushishi mumkin (ikki marta band qilishdan baza UNIQUE himoyasi saqlaydi).

VPS varianti ham qolgan: `docker compose up -d --build` yoki `deploy/taymslot.service` (u yerda polling va fon oqimlari, SQLite).
**Faqat bitta joyda ishlasin** — Vercel va VPS bir vaqtda emas.

## Tuzilishi

| Fayl | Vazifasi |
|---|---|
| `app/watcher.py` | Kuzatuv, tekshiruv, band qilish, ko'chirish (asosiy qoidalar shu yerda) |
| `app/auto.py` | Nakladnoylar sinxroni, avto-taymslot qoidasi, do'konni ulash |
| `app/uzum.py` | Uzum kabinet klienti, menejer sessiyasi (shifrlangan), pacer |
| `app/bot.py`, `app/texts.py`, `app/tg.py` | Telegram bot (uz/ru), tugmalar, xabar yuborish |
| `app/billing.py` | Balans va har surish uchun to'lov (yechish, qaytarish, bonus) |
| `app/admin.py`, `app/static/admin.html` | Admin panel |
| `app/workers.py` | Fon oqimlari (VPS) va cron tick (Vercel) |
| `app/serverless.py`, `api/index.py`, `vercel.json` | Vercel: cron tick, Telegram webhook, kirish nuqtasi |
| `app/fake_uzum.py` | Soxta Uzum (sinov va testlar) |

## Buzilmasligi kerak bo'lgan qoidalar

- Booking qatori UNIQUE himoyalar bilan Uzum'ga yozishdan **oldin** commit qilinadi — ikki marta band qilinmaydi.
- 200 javobga ishonilmaydi: yozishdan keyin nakladnoy qayta o'qiladi. Noaniq natija → `UNCONFIRMED`, qayta urinilmaydi.
- Sanalardan keyingi (≤ 4 kun) slot va ertaroq slotga ko'chirish — faqat inson tugmani bosganda.
- 429 — xato emas, pauza; bitta sessiyada bir vaqtda bitta so'rov.
- Token logga / brauzerga chiqmaydi. `data/secret.key` ni yo'qotmang (token shu kalit bilan shifrlangan).

## Hozircha yo'q

FBS (OpenAPI) kuzatuvlari, sloti bor aktni «adopt» qilib yaqinroqqa ko'chirish, Click/Payme avtomatik to'lov, Web Push.
