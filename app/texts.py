"""Foydalanuvchi matnlari: uz va ru. t(lang, key, **qiymatlar). Qiymatlar chaqiruvchi tomonda html.escape qilinadi."""
from __future__ import annotations

T: dict[str, tuple[str, str]] = {
    # menyu
    "m_slots": ("🗓 Taymslotlar", "🗓 Таймслоты"),
    "m_new": ("➕ Yangi kuzatuv", "➕ Новое отслеживание"),
    "m_shops": ("🏪 Do'konlarim", "🏪 Мои магазины"),
    "m_sub": ("💳 Obuna", "💳 Подписка"),
    "m_help": ("ℹ️ Yordam", "ℹ️ Помощь"),
    "m_lang": ("🌐 Til / Язык", "🌐 Til / Язык"),
    "welcome": ("👋 <b>Assalomu alaykum!</b>\n\nBu bot Uzum FBO nakladnoylaringiz uchun <b>bo'sh taymslotni kuzatadi</b> va xohlasangiz <b>o'zi band qiladi</b>.\n\n"
                "Qanday ishlaydi:\n1. Do'koningizni ulaysiz (bizning raqamni Uzum kabinetida «Menejer» qilib qo'shasiz).\n"
                "2. Nakladnoy va sanalarni tanlaysiz.\n3. Bo'sh slot chiqishi bilan bot xabar beradi yoki o'zi band qiladi.\n\nBoshlash uchun: «🏪 Do'konlarim».",
                "👋 <b>Здравствуйте!</b>\n\nБот <b>отслеживает свободные таймслоты</b> для ваших накладных Uzum FBO и при желании <b>сам бронирует</b> их.\n\n"
                "Как это работает:\n1. Подключаете магазин (добавляете наш номер «Менеджером» в кабинете Uzum).\n"
                "2. Выбираете накладную и даты.\n3. Как только появится свободный слот — бот сообщит или забронирует сам.\n\nНачните с «🏪 Мои магазины»."),
    "trial": ("🎁 Sizga <b>{days} kunlik bepul sinov</b> muddati berildi.", "🎁 Вам открыт <b>бесплатный пробный период: {days} дн.</b>"),
    "help": ("ℹ️ <b>Yordam</b>\n\n• <b>Faqat xabar ber</b> — slot chiqsa xabar keladi, «✅ Band qilish» tugmasini o'zingiz bosasiz.\n"
             "• <b>Avtomatik band qil</b> — mos slot chiqishi bilan bot o'zi band qiladi.\n"
             "• <b>Avto-taymslot</b> (do'kon sozlamasi) — har yangi nakladnoyga kuzatuv o'zi yaratiladi.\n\n"
             "⚠️ Uzum'da slotni o'zgartirish soni cheklangan, band qilingan slotni <b>bekor qilib bo'lmaydi</b>.\n\n/slot — hamma kuzatuvlar\n{support}",
             "ℹ️ <b>Помощь</b>\n\n• <b>Только сообщить</b> — при появлении слота придёт сообщение, кнопку «✅ Забронировать» нажимаете сами.\n"
             "• <b>Бронировать автоматически</b> — бот сам бронирует подходящий слот.\n"
             "• <b>Авто-таймслот</b> (настройка магазина) — отслеживание создаётся для каждой новой накладной.\n\n"
             "⚠️ Количество изменений слота в Uzum ограничено, бронь <b>нельзя отменить</b>.\n\n/slot — все отслеживания\n{support}"),
    "support": ("Savollar uchun: {c}", "По вопросам: {c}"),
    "blocked": ("⛔ Akkauntingiz bloklangan. Administratorga murojaat qiling.", "⛔ Ваш аккаунт заблокирован. Обратитесь к администратору."),
    "no_sub": ("💳 Obunangiz faol emas. «💳 Obuna» bo'limida tarif tanlang.", "💳 Подписка не активна. Выберите тариф в разделе «💳 Подписка»."),
    "lang_set": ("✅ Til: o'zbekcha", "✅ Язык: русский"),
    "unknown": ("Menyudan tanlang 👇", "Выберите в меню 👇"),
    "cancelled": ("Bekor qilindi.", "Отменено."),
    # do'konlar
    "shops_title": ("🏪 <b>Do'konlaringiz</b>", "🏪 <b>Ваши магазины</b>"),
    "shops_none": ("Hali do'kon ulanmagan.", "Магазины ещё не подключены."),
    "b_addshop": ("➕ Do'kon ulash", "➕ Подключить магазин"),
    "addshop": ("🏪 <b>Do'konni ulash</b>\n\n1. Uzum seller kabinetida (seller.uzum.uz) <b>Sozlamalar → Xodimlar</b> bo'limini oching.\n"
                "2. <b>{phone}</b> ni <b>«Menejer»</b> qilib qo'shing va unga <b>nakladnoylar</b> bilan ishlash ruxsatini bering.\n"
                "3. So'ng shu yerga <b>do'kon ID raqamini</b> yuboring (kabinet manzilidagi raqam, masalan <code>110414</code>).\n\nBekor qilish: /cancel",
                "🏪 <b>Подключение магазина</b>\n\n1. В кабинете продавца Uzum (seller.uzum.uz) откройте <b>Настройки → Сотрудники</b>.\n"
                "2. Добавьте <b>{phone}</b> как <b>«Менеджер»</b> и дайте доступ к <b>накладным</b>.\n"
                "3. Затем отправьте сюда <b>ID магазина</b> (число из адреса кабинета, например <code>110414</code>).\n\nОтмена: /cancel"),
    "no_phone": ("(menejer kontakti hali sozlanmagan — administratorga yozing)", "(контакт менеджера ещё не настроен — напишите администратору)"),
    "shop_id_bad": ("Do'kon ID faqat raqamlardan iborat. Qayta yuboring yoki /cancel.", "ID магазина — только цифры. Отправьте ещё раз или /cancel."),
    "shop_ok": ("✅ Do'kon ulandi: <b>{name}</b>\n\nEndi «➕ Yangi kuzatuv» orqali nakladnoy uchun slot qidirishni boshlang.", "✅ Магазин подключён: <b>{name}</b>\n\nТеперь начните поиск слота через «➕ Новое отслеживание»."),
    "shop_card": ("🏪 <b>{name}</b> (ID {ext})\n\n🤖 Avto-taymslot: <b>{rule}</b>\nRejim: {mode}\nOldinga: {days} kun · Soatlar: {tf}–{tt}\n\n"
                  "<i>Avto-taymslot yoqilsa, har yangi nakladnoyga kuzatuv o'zi yaratiladi.</i>",
                  "🏪 <b>{name}</b> (ID {ext})\n\n🤖 Авто-таймслот: <b>{rule}</b>\nРежим: {mode}\nВперёд: {days} дн. · Часы: {tf}–{tt}\n\n"
                  "<i>Если авто-таймслот включён, отслеживание создаётся для каждой новой накладной.</i>"),
    "on": ("yoqilgan ✅", "включён ✅"), "off": ("o'chirilgan", "выключен"),
    "mode_book": ("🤖 avtomatik band qilish", "🤖 бронировать автоматически"), "mode_watch": ("🔔 faqat xabar berish", "🔔 только сообщать"),
    "b_rule_on": ("🤖 Avto-taymslotni yoqish", "🤖 Включить авто-таймслот"), "b_rule_off": ("⏸ Avto-taymslotni o'chirish", "⏸ Выключить авто-таймслот"),
    "b_rule_mode": ("🔁 Rejimni almashtirish", "🔁 Сменить режим"), "b_rule_hours": ("🕐 Soatlar", "🕐 Часы"),
    "b_days": ("{n} kun", "{n} дн."), "b_unlink": ("❌ Do'konni uzish", "❌ Отключить магазин"), "b_back": ("⬅️ Orqaga", "⬅️ Назад"),
    "unlink_q": ("❓ <b>{name}</b> do'konini uzasizmi? Faol kuzatuvlar to'xtaydi, band qilingan slotlar joyida qoladi.", "❓ Отключить магазин <b>{name}</b>? Активные отслеживания остановятся, брони останутся."),
    "b_yes": ("Ha, uzish", "Да, отключить"), "unlinked": ("Do'kon uzildi.", "Магазин отключён."),
    "rule_consent": ("⚠️ <b>Diqqat:</b> avtomatik rejimda bot mos slotni <b>sizning nomingizdan o'zi band qiladi</b>. Band qilingan slotni bekor qilib bo'lmaydi.",
                     "⚠️ <b>Внимание:</b> в автоматическом режиме бот <b>сам бронирует слот от вашего имени</b>. Бронь нельзя отменить."),
    "ask_hours": ("🕐 Soat oralig'ini yuboring, masalan: <code>08:00-20:00</code>\n/cancel — bekor qilish", "🕐 Отправьте интервал часов, например: <code>08:00-20:00</code>\n/cancel — отмена"),
    "bad_hours": ("Format: <code>08:00-20:00</code> (boshlanishi tugashidan oldin).", "Формат: <code>08:00-20:00</code> (начало раньше конца)."),
    "saved": ("✅ Saqlandi", "✅ Сохранено"),
    # yangi kuzatuv
    "need_shop": ("Avval do'kon ulang: «🏪 Do'konlarim».", "Сначала подключите магазин: «🏪 Мои магазины»."),
    "pick_shop": ("Do'konni tanlang:", "Выберите магазин:"),
    "pick_inv": ("📦 <b>{shop}</b> — slot kutayotgan nakladnoylar. Birini tanlang:", "📦 <b>{shop}</b> — накладные без слота. Выберите:"),
    "no_inv": ("📦 <b>{shop}</b>: slot kutayotgan nakladnoy yo'q.\n\nUzum kabinetida FBO nakladnoy yarating — u shu yerda paydo bo'ladi.",
               "📦 <b>{shop}</b>: нет накладных без слота.\n\nСоздайте накладную FBO в кабинете Uzum — она появится здесь."),
    "b_refresh": ("🔄 Yangilash", "🔄 Обновить"),
    "pick_days": ("📦 Nakladnoy <b>№{n}</b>\n\nQaysi sanalar orasidan slot qidiray?", "📦 Накладная <b>№{n}</b>\n\nВ какие даты искать слот?"),
    "b_ndays": ("Bugundan {n} kun", "{n} дн. с сегодня"), "b_custom_dates": ("✏️ Sanani o'zim yozaman", "✏️ Указать даты"),
    "ask_dates": ("📅 Sana oralig'ini yuboring, masalan: <code>28.11-05.12</code>\n/cancel — bekor qilish", "📅 Отправьте даты, например: <code>28.11-05.12</code>\n/cancel — отмена"),
    "bad_dates": ("Format: <code>28.11-05.12</code> (bugundan boshlab, ko'pi bilan 60 kun).", "Формат: <code>28.11-05.12</code> (с сегодня, не более 60 дней)."),
    "pick_hours": ("📅 {df} – {dt}\n\nKunning qaysi soatlari mos?", "📅 {df} – {dt}\n\nКакие часы подходят?"),
    "b_allday": ("Kun bo'yi (00:00–23:59)", "Весь день (00:00–23:59)"), "b_custom_hours": ("✏️ Soatni o'zim yozaman", "✏️ Указать часы"),
    "pick_mode": ("📦 Nakladnoy <b>№{n}</b>\n📅 {df} – {dt}, {tf}–{tt}\n\nSlot topilganda nima qilay?\n\n⚠️ «Avtomatik band qil» ni tanlasangiz, bot mos slotni <b>sizning nomingizdan o'zi band qiladi</b>. "
                  "Band qilingan slotni bekor qilib bo'lmaydi.",
                  "📦 Накладная <b>№{n}</b>\n📅 {df} – {dt}, {tf}–{tt}\n\nЧто делать, когда слот найдётся?\n\n⚠️ Если выбрать «Бронировать автоматически», бот <b>сам забронирует слот от вашего имени</b>. "
                  "Бронь нельзя отменить."),
    "b_auto": ("🤖 Avtomatik band qil", "🤖 Бронировать автоматически"), "b_watch": ("🔔 Faqat xabar ber", "🔔 Только сообщить"), "b_no": ("✖️ Kerak emas", "✖️ Не нужно"),
    "created_book": ("🤖 <b>Avtomatik band qilish yoqildi</b>\n📦 №{n} · {df} – {dt}, {tf}–{tt}\n\nMos slot chiqishi bilan band qilaman va xabar beraman.",
                     "🤖 <b>Автобронирование включено</b>\n📦 №{n} · {df} – {dt}, {tf}–{tt}\n\nЗабронирую подходящий слот и сообщу."),
    "created_watch": ("🔔 <b>Kuzatuv yoqildi</b>\n📦 №{n} · {df} – {dt}, {tf}–{tt}\n\nBo'sh slot chiqsa xabar beraman.", "🔔 <b>Отслеживание включено</b>\n📦 №{n} · {df} – {dt}, {tf}–{tt}\n\nСообщу о свободном слоте."),
    "writes_off_note": ("\n\nℹ️ Hozir avtomatik band qilish vaqtincha o'chirilgan — slot topilsa xabar beraman.", "\n\nℹ️ Автобронирование временно выключено — о слоте сообщу."),
    # hodisalar
    "ev_new": ("📦 <b>Yangi nakladnoy №{n} — taymslot kerakmi?</b> — {shop}", "📦 <b>Новая накладная №{n} — нужен таймслот?</b> — {shop}"),
    "ev_found": ("🗓 <b>Bo'sh slot: {slot}</b> — {shop}\nNakladnoy {n}", "🗓 <b>Свободный слот: {slot}</b> — {shop}\nНакладная {n}"),
    "ev_near": ("🗓 <b>Tanlangan sanalarda bo'sh slot yo'q, lekin {day} da bor: {slot}</b> — {shop}\nNakladnoy {n}\nSiz {df} – {dt} ({tf}–{tt}) sanalarini belgilagan edingiz, bu slot oxirgi kundan {k} kun keyin.",
                "🗓 <b>В выбранные даты слотов нет, но есть {day}: {slot}</b> — {shop}\nНакладная {n}\nВы указали {df} – {dt} ({tf}–{tt}), этот слот на {k} дн. позже последнего дня."),
    "ev_count": ("Bo'sh slotlar: {c} ta", "Свободных слотов: {c}"), "ev_count_e": ("Ertaroq slotlar: {c} ta", "Более ранних слотов: {c}"),
    "ev_ask": ("❓ <b>Band qilaymi?</b> Kerakli slot tugmasini bosing — bot o'zi Uzum'da band qiladi.", "❓ <b>Забронировать?</b> Нажмите кнопку нужного слота — бот сам забронирует в Uzum."),
    "ev_ask_near": ("Bosmasangiz, hech narsa band qilinmaydi.", "Если не нажмёте, ничего не бронируется."),
    "why_writes": ("ℹ️ Avtomatik band qilish hozir o'chirilgan.", "ℹ️ Автобронирование сейчас выключено."),
    "why_limit": ("ℹ️ Oylik band qilish limiti tugagan.", "ℹ️ Месячный лимит бронирований исчерпан."),
    "why_consent": ("ℹ️ Avtomatik band qilishga rozilik amalda emas.", "ℹ️ Согласие на автобронирование не действует."),
    "ev_booked": ("✅ <b>Slot band qilindi: {slot}</b> — {shop}\nNakladnoy {n}", "✅ <b>Слот забронирован: {slot}</b> — {shop}\nНакладная {n}"),
    "ev_moved": ("✅ <b>Slot ko'chirildi: {slot}</b> — {shop}\nNakladnoy {n}\nAvval: {prev}", "✅ <b>Слот перенесён: {slot}</b> — {shop}\nНакладная {n}\nБыло: {prev}"),
    "ev_earlier": ("⏩ <b>Ertaroq slot bo'shadi: {slot}</b> — {shop}\nNakladnoy {n}\nHozirgi slot: {cur}", "⏩ <b>Освободился более ранний слот: {slot}</b> — {shop}\nНакладная {n}\nТекущий слот: {cur}"),
    "warn_last1": ("⚠️ Ko'chirish <b>oxirgi o'zgartirishni</b> sarflaydi — keyin slotni Uzum kabinetida ham o'zgartirib bo'lmaydi.", "⚠️ Перенос потратит <b>последнее изменение</b> — после него слот не изменить даже в кабинете Uzum."),
    "warn_lastn": ("⚠️ Qolgan o'zgartirishlar: {k}. Har ko'chirish bittasini sarflaydi.", "⚠️ Осталось изменений: {k}. Каждый перенос тратит одно."),
    "warn_last": ("⚠️ Ko'chirish oxirgi o'zgartirish bo'lishi mumkin.", "⚠️ Перенос может оказаться последним изменением."),
    "ev_stopped": ("⚠️ <b>Taymslot kuzatuvi to'xtadi</b> — {shop}\nNakladnoy {n}\n{reason}", "⚠️ <b>Отслеживание таймслота остановлено</b> — {shop}\nНакладная {n}\n{reason}"),
    "ev_expired": ("⌛ <b>Taymslot kuzatuvi muddati tugadi</b> — {shop}\nNakladnoy {n}\nSlot topilmadi. Yangi sanalar bilan qayta yarating.", "⌛ <b>Срок отслеживания истёк</b> — {shop}\nНакладная {n}\nСлот не найден. Создайте заново с новыми датами."),
    "ev_inactive": ("⚠️ <b>Taymslot kuzatuvi vaqtincha ishlamayapti</b> — {shop}\nXizmat Uzum bilan ulanishni tiklamoqda. Ungacha bo'sh slotlar tekshirilmaydi.",
                    "⚠️ <b>Отслеживание временно не работает</b> — {shop}\nСервис восстанавливает подключение к Uzum. До этого слоты не проверяются."),
    "ev_sub": ("💳 <b>Obunangiz tugadi</b> — kuzatuvlar to'xtab turibdi. «💳 Obuna» bo'limida uzaytiring.", "💳 <b>Подписка закончилась</b> — отслеживания приостановлены. Продлите в разделе «💳 Подписка»."),
    "ev_sub_soon": ("⏳ Obunangiz {d} kundan keyin tugaydi. «💳 Obuna» bo'limida uzaytiring.", "⏳ Подписка закончится через {d} дн. Продлите в разделе «💳 Подписка»."),
    "ev_auto": ("🤖 <b>Yangi nakladnoy №{n}</b> — {shop}\nAvto-taymslot: kuzatuv yaratildi ({mode})\n📅 {df} – {dt}, {tf}–{tt}", "🤖 <b>Новая накладная №{n}</b> — {shop}\nАвто-таймслот: отслеживание создано ({mode})\n📅 {df} – {dt}, {tf}–{tt}"),
    "ev_topup": ("💰 Balansingiz to'ldirildi: <b>{a} so'm</b>\nBalans: {b} so'm", "💰 Баланс пополнен: <b>{a} сум</b>\nБаланс: {b} сум"),
    "ev_mgr_change": ("⚡️ <b>Menejer raqamini almashtiring</b>\n\nBotni tezlashtirish uchun do'konlar bir nechta menejer akkauntiga taqsimlanmoqda — "
                      "shunda slotlar tezroq tekshiriladi va tezroq band qilinadi.\n\nDo'kon: <b>{shops}</b>\n\n"
                      "1. Uzum seller kabinetida <b>Sozlamalar → Xodimlar</b> bo'limida <b>{new}</b> ni <b>«Menejer»</b> qilib qo'shing va unga nakladnoylar ruxsatini bering.\n"
                      "2. Bot yangi raqamni ko'rishi bilan sizga xabar beradi — shundan keyin eski <b>{old}</b> raqamini menejerlikdan o'chirib tashlang.\n\n"
                      "Hozirgi kuzatuvlaringiz to'xtamaydi.",
                      "⚡️ <b>Смените номер менеджера</b>\n\nЧтобы ускорить бота, магазины распределяются по нескольким аккаунтам менеджера — "
                      "слоты проверяются и бронируются быстрее.\n\nМагазин: <b>{shops}</b>\n\n"
                      "1. В кабинете продавца Uzum в разделе <b>Настройки → Сотрудники</b> добавьте <b>{new}</b> как <b>«Менеджер»</b> и дайте доступ к накладным.\n"
                      "2. Как только бот увидит новый номер, он сообщит вам — после этого удалите старый номер <b>{old}</b> из менеджеров.\n\n"
                      "Текущие отслеживания не останавливаются."),
    "ev_mgr_moved": ("✅ <b>{shop}</b> do'koni yangi menejer raqamiga (<b>{new}</b>) o'tdi.\n\nEndi eski <b>{old}</b> raqamini menejerlikdan o'chirib tashlashingiz mumkin.",
                     "✅ Магазин <b>{shop}</b> переведён на новый номер менеджера (<b>{new}</b>).\n\nТеперь старый номер <b>{old}</b> можно удалить из менеджеров."),
    "ev_grant": ("🎁 Obunangiz yangilandi. Amal qilish muddati: <b>{until}</b>", "🎁 Подписка обновлена. Действует до: <b>{until}</b>"),
    # tugmalar
    "b_book": ("✅ Band qilish", "✅ Забронировать"), "b_stop": ("⏹ To'xtatish", "⏹ Остановить"), "b_move": ("⏩ Ko'chirish → {s}", "⏩ Перенести → {s}"),
    "b_stop_n": ("⏹ №{n}: to'xtatish", "⏹ №{n}: остановить"), "b_x_n": ("✖️ №{n}: ertaroq kerak emas", "✖️ №{n}: раньше не нужно"),
    "b_auto_n": ("🤖 №{n}: avtomatik band qil", "🤖 №{n}: бронировать"), "b_watch_n": ("🔔 №{n}: xabar ber", "🔔 №{n}: сообщить"),
    # natijalar
    "r_booked": ("✅ Band qilindi: {slot}", "✅ Забронировано: {slot}"),
    "r_moved": ("✅ Ko'chirildi: {slot} (avval: {old})", "✅ Перенесено: {slot} (было: {old})"),
    "r_unconfirmed": ("⚠️ Natija tasdiqlanmadi — Uzum kabinetida tekshiring", "⚠️ Результат не подтверждён — проверьте в кабинете Uzum"),
    "r_stopped": ("⏹ Kuzatuv to'xtatildi", "⏹ Отслеживание остановлено"),
    "r_seek_stopped": ("✖️ Ertaroq slot qidirilmaydi (band qilingan slot joyida)", "✖️ Более ранний слот не ищется (бронь на месте)"),
    "r_declined": ("✖️ Taymslot kerak emas", "✖️ Таймслот не нужен"),
    "r_auto_on": ("🤖 Avtomatik band qilish yoqildi: {df} – {dt}, {tf}–{tt}", "🤖 Автобронирование включено: {df} – {dt}, {tf}–{tt}"),
    "r_watch_on": ("🔔 Kuzatuv yoqildi: {df} – {dt}, {tf}–{tt}", "🔔 Отслеживание включено: {df} – {dt}, {tf}–{tt}"),
    "r_ended": ("Kuzatuv yakunlandi: {reason}", "Отслеживание завершено: {reason}"),
    "a_bad": ("Noto'g'ri tugma", "Неверная кнопка"), "a_old": ("Tugma muddati o'tgan — /slot ni yuboring", "Кнопка устарела — отправьте /slot"),
    "a_denied": ("Ruxsat yo'q", "Нет доступа"),
    # /slot
    "sl_title": ("🗓 <b>Taymslotlar</b>", "🗓 <b>Таймслоты</b>"),
    "sl_empty": ("Faol kuzatuv yo'q. «➕ Yangi kuzatuv» ni bosing.", "Активных отслеживаний нет. Нажмите «➕ Новое отслеживание»."),
    "sl_active": ("<b>Faol kuzatuvlar</b>", "<b>Активные отслеживания</b>"), "sl_seek": ("<b>Band qilingan — ertaroq slot qidirilmoqda</b>", "<b>Забронировано — ищем слот пораньше</b>"),
    "sl_wait": ("<b>Slot kutayotgan nakladnoylar</b>", "<b>Накладные без слота</b>"), "sl_rules": ("🤖 Avto-taymslot yoqilgan: {shops}", "🤖 Авто-таймслот включён: {shops}"),
    "sl_more": ("… va yana {n} ta", "… и ещё {n}"),
    "sl_row": ("№{n} · {shop}\n   {mode} · {df}–{dt}, {tf}–{tt}\n   {state}", "№{n} · {shop}\n   {mode} · {df}–{dt}, {tf}–{tt}\n   {state}"),
    "sl_checked": ("oxirgi tekshiruv: {t} ({c} marta)", "последняя проверка: {t} (всего {c})"), "sl_notyet": ("hali tekshirilmadi", "ещё не проверялось"),
    "sl_free": ("bo'sh: {s}", "свободно: {s}"), "sl_booked": ("№{n} · {shop}\n   band: <b>{slot}</b>", "№{n} · {shop}\n   бронь: <b>{slot}</b>"),
    "sl_recent": ("<b>Oxirgi band qilinganlar</b>", "<b>Последние брони</b>"),
    # obuna
    "sub": ("💳 <b>Obuna</b>\n\nTarif: <b>{plan}</b>\nHolat: {state}\nBalans: <b>{bal} so'm</b>\nSizning ID: <code>{id}</code>\n\nDo'konlar: {shops}/{ms} · Faol kuzatuvlar: {w}/{mw}",
            "💳 <b>Подписка</b>\n\nТариф: <b>{plan}</b>\nСтатус: {state}\nБаланс: <b>{bal} сум</b>\nВаш ID: <code>{id}</code>\n\nМагазины: {shops}/{ms} · Активные отслеживания: {w}/{mw}"),
    "sub_until": ("faol, {d} gacha", "активна до {d}"), "sub_none": ("faol emas ❌", "не активна ❌"), "sub_unl": ("cheksiz ♾", "безлимит ♾"),
    "plans": ("<b>Tariflar</b> (oyiga):", "<b>Тарифы</b> (в месяц):"),
    "plan_row": ("• <b>{name}</b> — {price} so'm / {days} kun · do'kon: {ms} · kuzatuv: {mw}", "• <b>{name}</b> — {price} сум / {days} дн. · магазинов: {ms} · отслеживаний: {mw}"),
    "b_buy": ("{name} — {price} so'm", "{name} — {price} сум"), "b_topup": ("💰 Balansni to'ldirish", "💰 Пополнить баланс"),
    "buy_q": ("❓ <b>{name}</b> tarifini {price} so'mga sotib olasizmi? ({days} kun)", "❓ Купить тариф <b>{name}</b> за {price} сум? ({days} дн.)"),
    "b_confirm": ("✅ Tasdiqlash", "✅ Подтвердить"),
    "bought": ("✅ <b>{name}</b> tarifi faollashtirildi. Amal qilish muddati: {until}", "✅ Тариф <b>{name}</b> активирован. Действует до: {until}"),
    "no_money": ("Balans yetarli emas: kerak {price} so'm, balansda {bal} so'm.", "Недостаточно средств: нужно {price} сум, на балансе {bal} сум."),
    "topup": ("💰 <b>Balansni to'ldirish</b>\n\n{text}\n\nTo'lov izohida ID raqamingizni ko'rsating: <code>{id}</code>", "💰 <b>Пополнение баланса</b>\n\n{text}\n\nВ комментарии к платежу укажите ваш ID: <code>{id}</code>"),
    "unl": ("∞", "∞"),
    # xatolar
    "e_PLAN_REQUIRED": ("Obuna faol emas. «💳 Obuna» bo'limida tarif tanlang.", "Подписка не активна. Выберите тариф в разделе «💳 Подписка»."),
    "e_PLAN_LIMIT": ("Tarifingiz limiti tugagan. «💳 Obuna» bo'limida tarifni oshiring.", "Лимит тарифа исчерпан. Повысьте тариф в разделе «💳 Подписка»."),
    "e_SHOP_TAKEN": ("Bu do'kon boshqa foydalanuvchiga ulangan. Xato bo'lsa, administratorga yozing.", "Магазин подключён к другому пользователю. Если это ошибка — напишите администратору."),
    "e_SHOP_NOT_VISIBLE": ("Bu do'kon hali ko'rinmayapti. Raqam «Menejer» qilib qo'shilganini va ID to'g'riligini tekshiring, 1–2 daqiqadan keyin qayta yuboring.",
                           "Магазин пока не виден. Проверьте, что номер добавлен «Менеджером» и ID верный, и отправьте ещё раз через 1–2 минуты."),
    "e_MANAGER_REQUIRED": ("Xizmat Uzum bilan ulanmagan. Administratorga xabar bering.", "Сервис не подключён к Uzum. Сообщите администратору."),
    "e_SESSION_EXPIRED": ("Xizmatning Uzum ulanishi uzilgan — tiklanmoqda. Birozdan keyin urinib ko'ring.", "Подключение сервиса к Uzum прервано — восстанавливаем. Попробуйте позже."),
    "e_UZUM_FORBIDDEN": ("Menejer akkauntida bu do'konning nakladnoylariga ruxsat yo'q. Uzum kabinetida ruxsatni tekshiring.", "У менеджера нет доступа к накладным этого магазина. Проверьте права в кабинете Uzum."),
    "e_UZUM_RATE_LIMIT": ("Uzum so'rovlarni chekladi — birozdan keyin qayta urinib ko'ring.", "Uzum ограничил запросы — попробуйте чуть позже."),
    "e_UZUM_ERROR": ("Uzum javob bermadi — birozdan keyin qayta urinib ko'ring.", "Uzum не ответил — попробуйте чуть позже."),
    "e_WATCH_EXISTS": ("Bu nakladnoy uchun faol kuzatuv bor (/slot).", "Для этой накладной уже есть отслеживание (/slot)."),
    "e_ALREADY_RESERVED": ("Bu nakladnoyda slot allaqachon band qilingan.", "У этой накладной слот уже забронирован."),
    "e_NO_UPDATES_LEFT": ("Bu nakladnoyda slot tanlash imkoniyati qolmagan.", "У этой накладной не осталось изменений слота."),
    "e_NOT_CREATED": ("Nakladnoy holati «Yaratilgan» emas — slot tanlab bo'lmaydi.", "Статус накладной не «Создана» — слот выбрать нельзя."),
    "e_INVOICE_NOT_FOUND": ("Nakladnoy Uzum kabinetida topilmadi.", "Накладная не найдена в кабинете Uzum."),
    "e_SLOT_GONE": ("Bu slot endi bo'sh emas — uni boshqa sotuvchi olib ulgurgan. Kuzatuv davom etadi.", "Слот уже занят — его успел взять другой продавец. Отслеживание продолжается."),
    "e_WRITES_DISABLED": ("Band qilish hozircha o'chirilgan — slotni Uzum kabinetida tanlang.", "Бронирование пока выключено — выберите слот в кабинете Uzum."),
    "e_BUSY": ("Kuzatuv hozir tekshirilmoqda — bir necha soniyadan keyin qayta bosing.", "Идёт проверка — нажмите ещё раз через пару секунд."),
    "e_RETRY": ("Hozir bajarib bo'lmadi — birozdan keyin qayta bosing.", "Сейчас не получилось — нажмите ещё раз чуть позже."),
    "e_DUPLICATE": ("Bu amal allaqachon bajarilmoqda.", "Это действие уже выполняется."),
    "e_NOT_ACTIVE": ("Kuzatuv endi faol emas.", "Отслеживание уже не активно."),
    "e_NOT_SEEKING": ("Bu kuzatuv ertaroq slot qidirmayapti.", "Это отслеживание не ищет слот пораньше."),
    "e_BAD_RANGE": ("Sana oralig'i noto'g'ri (bugundan boshlab, ko'pi bilan 60 kun).", "Неверный интервал дат (с сегодня, не более 60 дней)."),
    "e_FEATURE_DISABLED": ("Xizmat vaqtincha o'chirilgan.", "Сервис временно выключен."),
    "e_other": ("Xatolik: {m}", "Ошибка: {m}"),
}

STOP_RU = {
    "CHANGED": "Слот накладной изменён в кабинете Uzum.",
    "NOT_EDITABLE": "Накладную нельзя изменить (Uzum: Invoice cannot be edited).",
    "ALREADY_RESERVED": "Слот у накладной уже забронирован — повторно не бронируется.",
    "NO_UPDATES_LEFT": "У накладной не осталось изменений слота.",
    "NOT_CREATED": "Статус накладной не CREATED — слот выбрать нельзя.",
    "INVOICE_NOT_FOUND": "Накладная не найдена в кабинете Uzum.",
    "FBO_FORBIDDEN": "У менеджера нет доступа к накладным (Uzum 403).",
    "UNCONFIRMED": "Результат бронирования не подтверждён — проверьте в кабинете Uzum. Повторной попытки не будет.",
    "REJECTED": "Uzum отклонил бронирование.",
    "EXPIRED": "Срок отслеживания истёк.",
    "SHOP_REMOVED": "Магазин отключён.",
}


# To'lov modeli: obuna emas, har surish uchun balansdan narx yechiladi.
T.update({
    "m_sub": ("💰 Balans", "💰 Баланс"),
    "no_sub": ("⛔ Xizmat siz uchun yopiq. Administratorga murojaat qiling.", "⛔ Сервис для вас закрыт. Обратитесь к администратору."),
    "price_note": ("💰 1 ta surish (slot band qilish): <b>{price} so'm</b>. Pul faqat slot band qilinganda yechiladi.",
                   "💰 1 перенос (бронирование слота): <b>{price} сум</b>. Деньги списываются только при успешном бронировании."),
    "bonus": ("🎁 Sizga <b>{a} so'm</b> bonus berildi.", "🎁 Вам начислен бонус: <b>{a} сум</b>."),
    "sub": ("💰 <b>Balans</b>\n\n<b>{bal} so'm</b>\n1 ta surish: <b>{price} so'm</b>\n✅ Pul faqat slot band qilinganda yechiladi, olinmasa qaytadi.\n\n"
            "Sizning ID: <code>{id}</code>\nDo'konlar: {shops} · Faol kuzatuvlar: {w}",
            "💰 <b>Баланс</b>\n\n<b>{bal} сум</b>\n1 перенос: <b>{price} сум</b>\n✅ Деньги списываются только при бронировании слота, иначе возвращаются.\n\n"
            "Ваш ID: <code>{id}</code>\nМагазины: {shops} · Активные отслеживания: {w}"),
    "sub_unl": ("♾ Sizda cheksiz tarif — to'lov olinmaydi.", "♾ У вас безлимит — оплата не списывается."),
    "b_hist": ("📜 Barcha harakatlar", "📜 Все операции"),
    "hist": ("📜 <b>Balans harakatlari</b> (oxirgi 15 ta)", "📜 <b>Операции по балансу</b> (последние 15)"),
    "hist_none": ("Hali harakat yo'q.", "Операций пока нет."),
    "charged": ("💰 Yechildi: <b>{a} so'm</b> · Balans: {b} so'm", "💰 Списано: <b>{a} сум</b> · Баланс: {b} сум"),
    "no_money": ("💰 Balans yetarli emas: 1 ta surish {price} so'm, balansda {bal} so'm.", "💰 Недостаточно средств: 1 перенос {price} сум, на балансе {bal} сум."),
    "why_limit": ("ℹ️ Balans yetarli emas — o'zi band qilinmadi. «💰 Balans» bo'limida to'ldiring.", "ℹ️ Недостаточно средств — слот не забронирован автоматически. Пополните в разделе «💰 Баланс»."),
    "pick_inv": ("📦 <b>{shop}</b> — nakladnoyni tanlang.\n📍 belgisi: slot allaqachon belgilangan — uni boshqa kunga <b>surish</b> mumkin (bot bir marta suradi).",
                 "📦 <b>{shop}</b> — выберите накладную.\n📍 — слот уже выбран, его можно <b>перенести</b> на другой день (бот переносит один раз)."),
    "no_inv": ("📦 <b>{shop}</b>: slot tanlash mumkin bo'lgan nakladnoy yo'q.\n\nKerak: holati «Yaratilgan» va o'zgartirish imkoniyati qolgan FBO nakladnoy.",
               "📦 <b>{shop}</b>: нет накладных, у которых можно выбрать слот.\n\nНужна FBO-накладная в статусе «Создана» с оставшимся изменением слота."),
    "moving_note": ("📍 Hozirgi slot: <b>{cur}</b>\nOraliqda bo'sh slot chiqsa, nakladnoy shu slotga suriladi (bir marta).",
                    "📍 Текущий слот: <b>{cur}</b>\nКогда в диапазоне появится свободный слот, накладная будет перенесена (один раз)."),
    "e_MOVED_ONCE": ("Bu nakladnoy bot orqali bir marta band qilingan — ikkinchi marta surilmaydi.", "Эта накладная уже была забронирована ботом — повторно не переносится."),
    "e_CHANGED": ("Nakladnoy sloti kabinetda o'zgartirilgan.", "Слот накладной изменён в кабинете."),
    "cal_start": ("📅 Nakladnoy <b>№{n}</b>\n\n<b>Boshlanish kunini</b> bosing. Keyin tugash kunini bosasiz — bot shu ikki sana orasidan slot qidiradi.",
                  "📅 Накладная <b>№{n}</b>\n\nНажмите <b>первый день</b>. Затем нажмёте последний — бот ищет слот между этими датами."),
    "cal_end": ("📅 Nakladnoy <b>№{n}</b>\n\n✅ Boshlanish: <b>{d}</b>\nEndi <b>tugash kunini</b> bosing (faqat bitta kun kerak bo'lsa, shu kunni yana bosing).",
                "📅 Накладная <b>№{n}</b>\n\n✅ Начало: <b>{d}</b>\nТеперь нажмите <b>последний день</b> (если нужен один день — нажмите его ещё раз)."),
    "cal_bad": ("Bu sanalar mos emas. Bugundan boshlab, ko'pi bilan 60 kun.", "Эти даты не подходят. С сегодня, не более 60 дней."),
    "b_next3": ("Keyingi 3 hafta ▶️", "Следующие 3 недели ▶️"),
    "b_ndays": ("Eng yaqin {n} kun", "Ближайшие {n} дн."),
    "cf_now": ("📍 Hozir: <b>{cur}</b>", "📍 Сейчас: <b>{cur}</b>"),
    "cf_noslot": ("📍 Hozir: slot belgilanmagan", "📍 Сейчас: слот не выбран"),
    "cf_range": ("🎯 Suramiz: <b>{df} – {dt}</b>, {tf}–{tt}", "🎯 Переносим на: <b>{df} – {dt}</b>, {tf}–{tt}"),
    "cf_plus": (" (+{n} kun so'rab)", " (+{n} дн. с вопросом)"),
    "cf_stats": ("📊 Bu oraliqqa 7 kunda <b>{n} ta</b> slot bo'shadi, ko'pi soat {h} da", "📊 За 7 дней на эти даты освободилось <b>{n}</b> слотов, чаще в {h}"),
    "cf_stats_zero": ("📊 Bu oraliqqa oxirgi 7 kunda slot bo'shagani kuzatilmadi", "📊 За 7 дней на эти даты слоты не освобождались"),
    "cf_stats_none": ("📊 Statistika hali yig'ilmoqda", "📊 Статистика пока собирается"),
    "cf_mode_b": ("🤖 Rejim: mos slot chiqsa, bot <b>o'zi band qiladi</b>", "🤖 Режим: бот <b>сам бронирует</b> подходящий слот"),
    "cf_mode_w": ("🔔 Rejim: slot chiqsa <b>xabar beradi</b>, tugmani o'zingiz bosasiz", "🔔 Режим: бот <b>сообщит</b>, кнопку нажмёте сами"),
    "cf_pay": ("💰 To'lov: <b>{price} so'm</b> — faqat slot band qilinganda yechiladi (balans: {bal} so'm)",
               "💰 Оплата: <b>{price} сум</b> — списывается только при бронировании (баланс: {bal} сум)"),
    "cf_free": ("🎁 To'lov: bepul", "🎁 Оплата: бесплатно"),
    "cf_updates": ("🔁 Uzum'dagi o'zgartirish: 1 tasi ishlatiladi, {left} tasi qoladi", "🔁 Изменения в Uzum: 1 будет использовано, останется {left}"),
    "cf_ask": ("➕ Tanlangan kunlarda topilmasa, keyingi kunlar ham bo'laversinmi? Slot chiqsa, avval sizdan so'rayman.",
               "➕ Если в выбранные дни слота не будет — подойдут и следующие дни? Перед бронированием спрошу вас."),
    "b_plus": ("+{n} kun", "+{n} дн."),
    "b_go": ("🚀 Boshlash", "🚀 Начать"), "b_go_move": ("🚀 Surishni boshlash", "🚀 Начать перенос"),
    "b_edit_days": ("✏️ Kunlarni o'zgartirish", "✏️ Изменить дни"), "b_cancel": ("✖️ Bekor", "✖️ Отмена"),
    "no_inv_why": ("Kabinetda ko'rilgan nakladnoylar: {total} ta · «Yaratilgan» holatda: {created} ta · shundan o'zgartirish imkoniyati qolmagani: {locked} ta · allaqachon kuzatuvda: {watched} ta.",
                   "Накладных в кабинете: {total} · в статусе «Создана»: {created} · из них без оставшихся изменений: {locked} · уже отслеживаются: {watched}."),
    "e_NO_MONEY": ("Balans yetarli emas. «💰 Balans» bo'limida to'ldiring.", "Недостаточно средств. Пополните в разделе «💰 Баланс»."),
    "e_PLAN_REQUIRED": ("Xizmat siz uchun yopiq. Administratorga murojaat qiling.", "Сервис для вас закрыт. Обратитесь к администратору."),
})


T.update({
    "m_ref": ("🎁 Do'st taklif qilish", "🎁 Пригласить друга"),
    "ref_cond": ("<b>Shart:</b> do'stingiz botga sizning havolangiz orqali kirishi, o'z do'konini ulashi va nakladnoy uchun kuzatuv yoqishi kerak. "
                 "Shundan keyin bonus balansingizga avtomatik tushadi.",
                 "<b>Условие:</b> друг должен зайти в бот по вашей ссылке, подключить свой магазин и включить отслеживание для накладной. "
                 "После этого бонус автоматически зачислится на ваш баланс."),
    "ref_view": ("🎁 <b>Do'stlarni taklif qiling</b>\n\nHar bir taklif qilgan do'stingiz uchun <b>{a} so'm</b> bonus oling.\n\n{cond}\n\n🔗 Sizning havolangiz:\n{link}\n\n"
                 "Taklif qilinganlar: <b>{n}</b>\nShartni bajarganlar: <b>{k}</b>\nOlingan bonus: <b>{sum} so'm</b>",
                 "🎁 <b>Приглашайте друзей</b>\n\nЗа каждого приглашённого друга получайте бонус <b>{a} сум</b>.\n\n{cond}\n\n🔗 Ваша ссылка:\n{link}\n\n"
                 "Приглашено: <b>{n}</b>\nВыполнили условие: <b>{k}</b>\nПолучено бонусов: <b>{sum} сум</b>"),
    "ref_off": ("🎁 <b>Do'stlarni taklif qilish</b>\n\nDastur hozircha ishga tushmagan. Ishga tushganda sizga xabar beramiz.\n\n🔗 Sizning havolangiz:\n{link}",
                "🎁 <b>Приглашение друзей</b>\n\nПрограмма пока не запущена. Мы сообщим, когда она начнёт работать.\n\n🔗 Ваша ссылка:\n{link}"),
    "ref_share": ("📨 Do'stga yuborish", "📨 Отправить другу"),
    "ref_share_text": ("Uzum FBO nakladnoyi uchun taymslotni o'zi topib, band qilib beradigan bot. Sinab ko'ring:",
                       "Бот, который сам находит и бронирует таймслот для накладной Uzum FBO. Попробуйте:"),
    "ev_ref_announce": ("🎉 <b>Do'stlarni taklif qilish dasturi ishga tushdi!</b>\n\nDo'stingizni botga taklif qiling va har biri uchun <b>{a} so'm</b> bonus oling.\n\n{cond}\n\n"
                        "🔗 Sizning havolangiz:\n{link}",
                        "🎉 <b>Запущена программа приглашения друзей!</b>\n\nПриглашайте друзей в бот и получайте <b>{a} сум</b> бонуса за каждого.\n\n{cond}\n\n"
                        "🔗 Ваша ссылка:\n{link}"),
    "ev_ref_joined": ("👋 Havolangiz orqali yangi foydalanuvchi qo'shildi: <b>{name}</b>.\nU do'kon ulab, nakladnoyga kuzatuv yoqsa — sizga <b>{a} so'm</b> bonus tushadi.",
                      "👋 По вашей ссылке пришёл новый пользователь: <b>{name}</b>.\nКогда он подключит магазин и включит отслеживание — вы получите бонус <b>{a} сум</b>."),
    "ev_ref_bonus": ("🎁 Taklif bonusi: <b>+{a} so'm</b>\nDo'stingiz <b>{name}</b> do'kon ulab, kuzatuv yoqdi.\nBalans: {b} so'm",
                     "🎁 Бонус за приглашение: <b>+{a} сум</b>\nВаш друг <b>{name}</b> подключил магазин и включил отслеживание.\nБаланс: {b} сум"),
    "pub_head_moved": ("🚀 <b>Botimiz yana bir nakladnoyni yaqinroq kunga surib berdi!</b>", "🚀 <b>Наш бот перенёс ещё одну накладную на более раннюю дату!</b>"),
    "pub_head_booked": ("🚀 <b>Botimiz yana bir nakladnoy uchun taymslot olib berdi!</b>", "🚀 <b>Наш бот забронировал таймслот ещё для одной накладной!</b>"),
    "pub_qty": ("📦 <b>{q} dona tovar</b> · nakladnoy №{n}", "📦 <b>{q} шт. товара</b> · накладная №{n}"),
    "pub_noqty": ("📦 Nakladnoy №{n}", "📦 Накладная №{n}"),
    "pub_moved": ("📅 {old} → <b>{new}</b>", "📅 {old} → <b>{new}</b>"),
    "pub_gain": (" ({d} kun oldinga)", " (на {d} дн. раньше)"),
    "pub_slot": ("📅 Taymslot: <b>{new}</b>", "📅 Таймслот: <b>{new}</b>"),
    "pub_cta": ("🤔 Sizning nakladnoyingiz hali ham uzoq kunda turibdimi?\n👇 «➕ Yangi kuzatuv» ni bosing — sizni ham oldinga suramiz!",
                "🤔 Ваша накладная всё ещё стоит на далёкой дате?\n👇 Нажмите «➕ Новое отслеживание» — перенесём и вашу!"),
})


def t(lang: str, key: str, **kw) -> str:
    pair = T.get(key)
    if pair is None:
        return key
    s = pair[1] if lang == "ru" else pair[0]
    return s.format(**kw) if kw else s


def err(lang: str, code: str, message: str = "") -> str:
    return t(lang, f"e_{code}") if f"e_{code}" in T else t(lang, "e_other", m=message or code)


def stop_reason(lang: str, code: str, detail: str | None = None) -> str:
    from app.watcher import STOP
    base = STOP_RU.get(code) if lang == "ru" else STOP.get(code, code).replace(" Kuzatuv to'xtatildi.", "")
    return (base or code) + (f" ({detail})" if detail else "")


def money(n: int) -> str:
    return f"{int(n or 0):,}".replace(",", " ")
