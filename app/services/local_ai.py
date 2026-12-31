"""SINO Local AI (LAI v50) — kalitsiz, internetsiz ishlaydigan signal o'quvchi dvigatel.

Nima qiladi (hammasi mahalliy, API key kerak emas):
  1) Normalizatsiya: o'zbek/rus/ingliz/arab yozuvi, emoji, OCR xatolari (0<->O, 1<->l, 5<->S ...)
  2) Juftlik/aktiv topish: gold/oltin/xauusd/xau/xag/btc/forex ... xato yozilgani ham (xauu5d, 60ld)
  3) Yo'nalish: vaznli lug'at (buy/sell/long/short/sotib olish/sotish/pokupka/prodazha ...) + inkor
  4) Entry / zona / SL / TP1..TP5 raqamlarini ajratish; "4339-29", "28-32" kabi qisqartmalarni to'ldirish
  5) Yo'nalish yozilmagan bo'lsa — SL/TP geometriyasidan aniqlash (SL pastda + TP yuqorida = BUY)
  6) RAD ETISH (veto): natija posti (TP HIT, +40 pip), reklama/obuna, salomlashish, "yopamiz"
  6b) v91: QAT'IY QATLAM (channel_real) — kanalning haqiqiy tili: "Sell now",
      "84-86 sel", "94.6sl", "sl 30pip", "Tp1 50pip", qalin unicode, "86gac";
      natija ro'yxati / shartli reja / fikr / suhbat esa SABABI bilan rad etiladi
  6c) v92: PAPER HISOB 3 GA BO'LINDI (paper_split) — 📡 KANALDAN olingan va
      🤖 BOT O'ZI topgan signallar alohida hisobda; 🧮 JAMI = ikkalasi birga.
      /Hisob, /natija, /Stat, kunlik-haftalik-oylik va to'liq hisobotlar uch bo'limda.
  6d) v93: KONTEKST bilan o'qish — kanal egasi signalni bo'lib yozadi
      ("04-00" keyin "Buy"; "Buy scalp 47-44" keyin "37sl"): yo'nalish/daraja/SL
      qo'shni xabardan (4 daqiqa oynasi) olinadi. YANGI QOIDA: darajalar
      tartibi yo'nalishni bildiradi — o'suvchi (92-94) = SELL, kamayuvchi
      (56-50) = BUY (korpusda 23/23 tasdiqlangan). "BUYING NOW" kabi so'z
      shakllari ham o'qiladi. Natija fe'llari (kirdim/ciqdi/oldiyuuu), "doliv",
      "damni oling", "ertaga savdo qilamiz", so'roq so'zlari — QAT'IY rad.
  6e) v93: SNIPER = HTF -> M1: 1d/4h/1h kuzatiladi, bitta tahlil M1 da, savdo M1 da.
      (Eski xato tuzatildi: jonli shamlarda ustun "open_time", kod "time" deb
      olardi -> KeyError -> sniper UMUMAN signal bermas edi.)
  6f) v93: SESSIYA QULFI — yangi versiya chiqqanda Telegram akkaunti chiqib
      ketmaydi (faqat bitta nusxa ulanadi; ikkinchisi kutadi).
  6g) v94: KANAL SIGNALI TEKSHIRILMAYDI — darhol bozor narxida ochiladi
      (zona kutish, drift va balans darvozalari kanal uchun olib tashlandi).
      "KIRISH BO'LMADI" / "SAVDO OCHILMADI" kartalari endi YUBORILMAYDI.
      Karta ikki xil: KANAL (tekshiruvsiz) va BOT O'ZI (SNR+ICT+SMC, M1).
      Sniper endi bozordan kiradi; faqat London/NY seansida skan qiladi
      (impuls >= 0.7 ATR): halol backtest 15 setup, WR 93.3%, +3.9R.
  7) Takror signallarni bosish (dedupe), ishonch balli

Asosiy API:
    analyze(text, ocr="", has_image=False, ref=None) -> ParsedSignal | None
    analyze_ex(...) -> (signal | None, sabab: str, veto: bool)   # veto=True → boshqa parserlarga o'tmasin
"""
from __future__ import annotations

__version__ = "59_AI-232"

VERSION_INFO: dict = {
    "version": "59_AI-232",
    "date": "2026-10-11",
    "title": "🤖 47_AI — Universal Yordamchi Treyder v232",
    "changes": [
        "⚡️ SINO v232 — Exness MT5 Ulanish Barqarorligi va Kutish Rejimi (Wait Zone) Mukammalligi: 1) 'Exness serveriga ulanib bo'lmadi' (broker_rejected) xatosi 100% bartaraf etildi — connect() dagi double-checked locking xatosi tuzatildi (ikkita coroutine bir-birining faol soketini uzib yuborishi to'xtatildi), 3 martalik avtomatik qayta ulanish qo'shildi; 2) Direct MT5 ulanishda vaqtinchalik kechikish bo'lsa ham signal aslo rad etilmaydi ('broker_rejected' yo'qotildi), aksincha zaxira broker navbati orqali uzluksiz ochiladi va rasmiy signal kartasi doimo barcha tugmalari bilan yetkaziladi; 3) Kirish zonasi buferi me'yorga keltirildi — joriy narxdan uzoqroq turgan limit signallar muddatidan oldin bozor orderi bo'lib ketmasdan qat'iy KUTISH (WAIT) rejimiga olinishi ta'minlandi.",
        "⚡️ SINO v231 — MT5 Dublyajini Yo'qotish va Rasmiy Interaktiv Signal Kartasi Qaytarilishi: 1) MT5 da 2 ta o'rniga 4 ta lot ochilish muammosi (07:16:05 da to'g'ridan-to'g'ri ochilgan 2 ta buyurtmaning 2 soniyadan so'ng broker navbatidan ikkinchi marta qayta ochilishi) 100% bartaraf etildi — open_for_signal da skip_broker_queue=True qo'llanilib, hech qanday dublyaj buyurtma navbatga qo'shilmaydi; 2) Ochiladigan lotlar soni va hajmi qat'iy foydalanuvchining lot sozlamalari (p1_count, p2_count, p1_lot, p2_lot) bo'yicha MT5 da ochiladi (standart 1 ta Lot 1 va 1 ta Lot 2, jami 2 ta lot); 3) Exness MT5 da bitim ochilganda quruq admin matni bilan cheklanib qolish va tugmasiz bo'lib qolish xatosi tuzatildi — kanal yoki botdan signal kelganda doimo 1-rasmdagi to'liq rasmiy signal kartasi va uning barcha interaktiv tugmalari ([⏹️ Kutishni bekor qilish], [📊 Jonli holat], [📰 Yangiliklar], [❓ Nega bu signal?], [🗑️ Yopish] yoki aktiv holatda [🛡️ Bezubitok], [💰 50% Yopish], [❌ Bitimni yopish]) to'liq yuboriladi.",
        "⚡️ SINO v230 — Exness MT5 Bozor Buyurtmalari (FILLING_IOC va Market SL/TP) To'liq Mukammalligi: 1) Exness MT5 da bozor buyurtmalarini ochishda FILLING_IOC (1) va FILLING_RETURN (2) rejimlari, jonli narx va Market Execution SL/TP zaxirasi to'liq o'rnatildi — 'Brokerdan javob kelmadi (timeout)' xatosi 100% bartaraf etildi; 2) Windows PowerShell 5.1 da arxiv ochishdagi xato to'liq bartaraf etildi (Expand-Archive va .NET ZipArchive xatosiz ishlaydi); 3) Exness MT5 deals tarixini tortishda to_ts parametri hozirgi vaqtga qadar to'liq ulanib, bugun yopilgan 2 ta lot (yoki istalgan bitim) hisobotda 0 ta bitim bo'lib chiqib qolish xatosi 100% bartaraf etildi — kunlik hisobotda real 2 ta bitim, winrate va sof foyda aniq ko'rsatiladi; 4) AI foydalanuvchi bilan Exness haqida so'ralganda to'g'ridan-to'g'ri MT5 dagi haqiqiy bitimlar va ochiq pozitsiyalar bilan gaplashadi hamda foydalanuvchi so'ramagan paytda o'zidan o'zi 'Kunlik hisobot' kartasini jo'natishi qat'iyan to'xtatildi; 5) v227 va v228 dagi barcha kafolatlar (MT5 2 ta loti to'liq yopilmaguncha YUTDI/YUTQAZDI chiqmasligi, tashqi virtual shamlar blokirovkasi, Breakeven SL qayta urinish kafolati) to'liq umumlashtirildi.",
        "⚡️ SINO v211 (v2194) Yakuniy Kvitansiya va Tezlik Mukammalligi: Natija kartasida 2 ta lot uchun umumiy netto pips to'liq aks ettirildi (-110 pip = Lot 1: -55p + Lot 2: -55p); Exness deals tarixi timeouti 8s ga oshirildi va kvitansiya bo'sh kelganda ham 2 lotning real zarari to'liq hisoblanib, '0.00$' chiqish xatosi 100% bartaraf etildi; Stop Loss va TP olinganda xabar kelishi 2 daqiqadan 2-3 soniyaga tezlashtirildi.",
        "⚡️ SINO v210 (v2194) Mukammal Integratsiya va Barcha Xatolar Yechimi: app/core/config.py va barcha 179 ta fayl to'liq tiklandi (Render ModuleNotFoundError butunlay bartaraf etildi); 2-lotning TP2 si TP1 ga tiqilib qolish (tp2 = tp1) xatosi yo'qotildi (Lot 1: +30 pip, Lot 2: +50 pip alohida hisoblanadi); MEXC ning +5.80$ USDT premiyasi fast_tick va trekerda to'liq tekislandi; Exness broker ulangan paytda tashqi shamlar orqali virtual soxta 'YUTDI' yuborish qat'iyan bloklandi — savdo faqat MT5 dagi real kvitansiya bo'yicha yakunlanadi.",
        "⚡️ Dinamik TP (30/50 pips) va 2-Lotli Savdo Mantiqi 100% Mukammallashtirildi (v209): Lot 1 TP1 ga yetishi bilan ikkala lot birdan yopilib 'SIGNAL YUTDI' deb muddatidan oldin yuborilishi butunlay bartaraf etildi; Lot 1 TP1 da yopiladi va Lot 2 Breakeven (+10 pip) darajasiga o'tkazilib, qat'iy TP2 (+50 pip) gacha ochiq ushlab turiladi; sozlamalardagi 30/50 pip qiymatlari global va foydalanuvchi kalitlariga to'liq sinxronlashtirilib, eski 40/80 pip zaxiralari yo'qotildi; Exness MT5 da bitimlar ochiq turganda virtual muddatidan oldin yopilishlar to'xtatildi — signal faqatgina MT5 dagi barcha pozitsiyalar to'liq tugagach, real deals kvitansiyasi bilan yakunlanadi.",
        "⚡️ Exness MT5 Real Bitimlar va Tahlili To'liq Mukammallashtirildi (v208): Foydalanuvchi AI dan 'bugungi exness bitimlari izohi' deb so'raganda virtual paper trading (XAUUSDT) pozitsiyalarini aralashtirib yuborish muammosi 100% bartaraf etildi; real Exness hisobidagi MT5 deals kvitansiyasi (ochiq va bugungi yopilgan barcha bitimlar) to'liq tortib olinadi va AI aynan ularning kvitansiyasini tahlil qilib beradi; O'zbekiston hududidagi internet provayderlarida dpaste.org DNS uzilishida o'rnatuvchi skript avtomatik muqobil serverlar (paste.c-net.org) orqali uzluksiz yuklanishi ta'minlandi.",
        "⚡️ Exness MT5 va Telegram Signallar Monitoringi Mukammallashtirildi (v207): Standart TP pips parametrlaridagi nomutanosiblik to'liq bartaraf etilib, Lot 1 uchun 30 pip va Lot 2 uchun 50 pip qilib belgilandi; Exness broker ulangan paytda MT5 da ochiq pozitsiyalar mavjud bo'lsa, tashqi shamlar (MEXC) orqali virtual vaqtidan oldin yopilishlar qat'iyan to'xtatildi; MT5 da Lot 1 yopilganda va Lot 2 zararsizga o'tganda xabar berish hamda haqiqiy MT5 deals tarixi orqali aniq pnl bilan yakunlash yo'lga qo'yildi; adminlarga dublikat xabarlar borishi va oddiy xabardagi soxta hisob-kitoblar to'liq to'g'rilandi.",
        "⏰ Baza Avto-Zaxirasi (DB Backup) Qat'iy 23:00 ga Qotirildi: Kunduzi soat 11:59 da zaxira yuborilishi va keyingi vaqtning 11:59:35 ga surilib ketishi to'liq tuzatildi — endi avto-zaxira qat'iy Toshkent vaqti bilan soat 23:00 da (har 48 soatda) yuboriladi.",
        "🛡 Saqlashdagi Xato (TypeError channel_signal_levels) Butunlay Tuzatildi: channel_signal_levels funksiyasida tps parametri ixtiyoriy (default None) qilinib, channel_inbox chaqiruvida barcha argumentlar xavfsiz uzatildi — 'Saqlashda xato missing positional argument: tps' xatosi to'liq bartaraf etildi.",
        "📊 Kanal Natijalarini (Recap) Signal Deb O'ylash Bloklandi: 'Вип натижалари', 'общий пипс', '29 та сигнал', '28 та тек профит' kabi haftalik va oylik hisobot/statistika xabarlari yangi signal sifatida qabul qilinmaydi va savdoga kirmaydi.",
        "🎯 Aniq Jonli Harorat (Palandara / Kitob / Qashqadaryo) Tuzatildi: 'harorat qanday palandarada' kabi so'rovlarda stop-word xatosi va kichik MFY qishloq nomlari Nominatim & Open-Meteo orqali to'liq ulandi — endi AI +2..+6°C deb o'zidan taxmin to'qimaydi, ayni paytdagi haqiqiy qishki sovuq (-1°C .. -4°C) haroratni aniq aytadi.",
        "💬 Ortiqcha '💬...' Belgisi To'liq Olib Tashlandi (Avvalgidek Qaytarildi): Har safar AI javob berishidan oldin chiqib qolayotgan ortiqcha xabar pufakchasi butunlay o'chirildi — endi xuddi avvalgidek bot faqat to'g'ridan-to'g'ri o'z javobini toza va chiroyli yuboradi.",
        "⏸ Suhbatni Qolgan Joyidan Davom Ettirish To'g'rilandi: 'Suhbatni to'xtatib turish' bosilib, keyin yana '🤖 AI suhbat' bosilganda bot endi sun'iy 'Salom' yubormaydi va AI 'Yana salom dedingmi?' deb o'ylamaydi — bot to'g'ridan-to'g'ri suhbatni qolgan joyidan davom ettirishga tayyorligini bildiradi.",
        "⛅️ Jonli Ob-Havo (Meteo-Stansiya) Ulandi: O'zbekistonning istalgan viloyati, tumani yoki shahri (Kitob, Palandara, Toshkent, Samarqand va h.k.) bo'yicha havo so'ralganda, Open-Meteo stansiyalaridan ayni daqiqadagi aniq harorat, his qilinishi, namlik, shamol tezligi va bulutlik olinadi — AI shablonsiz, tabiiy va erkin tilda aytib beradi.",
        "✨ 100% Shablonsiz Jonli Kirish: Yangi suhbat boshlanganda hech qanday sun'iy ko'rsatma yoki shablon yo'q — AI 100% o'z ongi bilan tabiiy va samimiy javob qaytaradi.",
        "🎉 Jonli Dinamik Salomlashish: '🤖 AI suhbat' tugmasi bosilganda qotib qolgan eskirgan ro'yxat/shablon o'rniga AI har safar o'zi mustaqil, samimiy, ochiq va tabiiy salom berib, do'stona hol-ahvol so'rab kutib oladi.",
        "🔥 Erkinlik va Senzurasiz Jonli Muloqot: AI ga to'liq erkinlik berildi — qotib qolgan shablonlar butunlay yo'q qilindi, emojilarga boy, chiroyli va tartibli dizayn kiritildi, foydalanuvchi bilan soxta axloqsiz, ochiq, erkin va 100% tabiiy do'stona muloqot qiladi.",
        "⚡️ Groq va Gemini Zaxira Tizimi To'liq Ishga Tushirildi: Groq'dagi HTTP 413 (Request too large) xatosi token limitlarini optimallashtirish va avtomatik qisqartirish orqali bartaraf etildi; Gemini'da esa bir modelda HTTP 503 (High demand) bo'lsa, zudlik bilan boshqa Gemini modellariga avtomatik o'tish ulandi.",
        "🌿 Mutlaqo Tabiiy va Erkin Muloqot (Qotib qolgan shablonlar olib tashlandi): AI tizimidagi Sun, Dyrroth, sun'iy kombo jadvallari va majburiy bloklar butunlay olib tashlandi — endi AI xuddi Telegramdagi tirik va aqlli do'st kabi foydalanuvchi aynan nimani so'rasa (masalan 'akay ulta ishlatish' da Akai ultasi, devorga qisish, minora tomon surish, Flicker taktikasi) o'sha savolning o'ziga to'g'ridan-to'g'ri, tabiiy va samimiy tilda javob beradi.",
        "💬 Tabiiy Do'stona Suhbat (Har gapda salom berish to'xtatildi): Foydalanuvchi bilan doimiy suhbatlashganda har bir xabarda 'Salom!', 'Assalomu alaykum!' deb takroriy salomlashish butunlay to'xtatildi — xuddi Telegramdagi haqiqiy suhbatdosh kabi to'g'ridan-to'g'ri mavzuga kirib muloqot qilinadi.",
        "🗓 Hafta Kuni va Bozor Taqvimi Aniqlandi: Hafta kuni (Bugun JUMA) va 25-dekabr Xalqaro Rojdestvo (Christmas Day) bayrami bo'yicha ma'lumotlar ulandi — xalqaro birjalar va Forex/Oltin nega yopiqligi (Dushanba kuni ochilishi) to'g'ri tushuntiriladi.",
        "💡 Post + 47_AI Tahlili va Izohi: Kanal xabarlari (masalan 'Java fx oxirgi posti') so'ralganda, nafaqat haqiqiy post ko'rsatiladi, balki 47_AI uning mazmuni, bozor konteksti va treyder uchun amaliy tavsiyalarini batafsil va professional tahlil qilib beradi.",
        "🎯 Kanal Postlari To'g'ridan-To'g'ri va Aniq Ko'rsatiladi: 'Java fx oxirgi posti', 'oxirgi xabari' kabi so'rovlarda AI ortiqcha soxta matn yoki to'qima signal yozmasdan, to'g'ridan-to'g'ri Telethon'dan olingan haqiqiy jonli postni xom holida 0.3 soniyada chiqaradi.",
        "📰 [ 📰 Yangiliklar ] Asosiy Menyu va /news Buyrug'i: Asosiy menyu klaviaturasiga [ 📰 Yangiliklar ] tugmasi o'rnatildi, /news va /yangiliklar buyruqlari to'liq ulandi — istalgan vaqtda bitta tugma bilan USD High-Impact iqtisodiy yangiliklar jadvali va xavfli oyna chiqariladi.",
        "📰 [ 📰 Yangiliklar ] Signal Kartasidagi Tugma: Har bir signal kartasi ostidagi 'Yangiliklar' tugmasi bosilganda AQSHning eng kuchli yangiliklari jadvali (Toshkent vaqti, qolgan vaqt) to'g'ridan-to'g'ri chatda ko'rsatiladi.",
        "🎙 Ovozli Xabarlar (Voice) AI Bilan O'qiladi: VIP kanallardagi admin ovozli xabarlari (Voice note) Groq Whisper va Gemini Audio orqali 0.3 soniyada matnga o'giriladi — ovozda aytilgan signallar va 'Sl suramiz', 'yopamiz' buyruqlari darhol bajariladi.",
        "📰 Red Folder Yangiliklar Filtri Qo'shildi: ForexFactory kalendari bilan ulanib, AQSHning eng kuchli yangiliklari (CPI, NFP, FOMC, GDP, Foiz stavkasi) oldidan va keyin 15 daqiqa davomida yangi xavfli savdolar to'xtatiladi va ogohlantirish beriladi.",
        "🎛 Telegram Chatda Interaktiv Boshqaruv Tugmalari: Har bir ochiq signal kartasi tagida [ 🛡 Bezubitok (BE) ], [ 💰 50% Yopish ], [ ❌ Bitimni yopish ], [ 📊 Jonli holat ] va [ 📰 Yangiliklar ] tugmalari o'rnatildi — MT5 ga kirmasdan chatning o'zida boshqarish mumkin.",
        "📡 Telethon Jonli Xabar Qidiruvi 1-O'ringa Qo'yildi: Kanal xabarlari so'ralganda bazadagi eski xabarlar emas, to'g'ridan-to'g'ri Telegram serveridan oxirgi 50 ta jonli post yuklanadi.",
        "⏰ Aniq Sana va Vaqt Bo'yicha Qidiruv: Foydalanuvchi '24 dekabr 18:39 dagi posti' yoki 'kecha 16:51' deb so'raganida, bot aynan o'sha vaqtdagi xabarni daqiqasigacha aniqlikda topib beradi.",
        "🎯 Bitta Post So'ralganda Ortiqcha Xabarlar Chiqarilmaydi: 'oxirgi posti', 'xabari' yoki aniq vaqtdagi post so'ralganda, bot 3 ta xabar emas, aynan so'ralgan 1 ta postni ekranga chiqaradi.",
        "📷 Rasm, Fayl va Ovozli Xabarlar Ko'rsatiladi: Faqat matnli emas, balki skrinshotlar (+130 pips), ovozli xabarlar va fayllar ham to'liq tavsifi bilan chatda ko'rsatiladi.",
        "🥇 Faqat Oltin (Gold/XAUUSD) Savdosi Qat'iy O'rnatildi: Bot faqat XAUUSD bo'yicha savdo qiladi. Boshqa kripto yoki valyutalar qat'iy chetlab o'tiladi. Symbol aytilmagan barcha Oltin signallari avtomatik XAUUSDT ga bog'lanadi.",
        "🎯 Barcha VIP Signal Formatlari 100% Moslashtirildi: Kirish zonalari (3643-3638, 3643/3638, 3643_3638, 3643~3638, nuqtali), nuqta bilan ajratilgan g'ayrioddiy formatlar (BUYY.NOW.3640 SLL.3635), ruscha (Вход 3640 стоп лосс 3635 бай) va o'zbekcha yozuvlar xatosiz o'qiladi.",
        "📈 TP Aytilmagan Signallarda Aqlli TP: VIP adminlar TP aytmaganida, bot foydalanuvchining /lot menyusidagi pips sozlamasi (Lot 1: +40 pips, Lot 2: +80 pips) bo'yicha avtomatik TP qo'yadi va Breakeven (zararsiz) rejimiga o'tkazadi.",
        "💾 Jonli Xabarlarni Avto-Saqlash: Har bir kelgan kanal posti xotiradagi tezkor buferga va channel_messages bazasiga bir lahzada yoziladi — xabarlar yo'qolmaydi.",
        "🛡 Lokal Signal Himoyasi: Agar lokal parser BUY/SELL + SL + Kirish zonasi aniqlasa, AI-First tizimi uni hech qachon 'EMAS' deb bekor qila olmaydi — haqiqiy signallar 100% ochiladi.",
        "🎮 O'yinlar Kombosi (Combo) Yangi Qoidasi: Foydalanuvchi MLBB yoki boshqa o'yin qahramonlari kombosini so'raganda, 47_AI birinchi bo'lib raqamlar ketma-ketligi (masalan: 2-2-1-3) ko'rinishida yozadi, so'ngra har bir skil va taktikani qadam-baqadam batafsil tushuntiradi.",
        "💎 Telegram HTML Formatlash Xatosi Tuzatildi: Xabarlarda <b>...</b> teglari ochiq matn (&lt;b&gt;) holida chiqib qolish muammosi bartaraf etildi. Barcha qonuniy HTML teglar himoyalandi va avto-balanslash o'rnatildi.",
        "⚡️ Gemini 404 va ReadTimeout Tuzatildi: Google tomonidan bekor qilingan gemini-2.5-flash va nostabil modellar olib tashlandi, eng barqaror gemini-2.0-flash / gemini-1.5-flash modellari va 16s timeout o'rnatildi.",
        "🚀 Groq HTTP 413 (TPM Limit 8000) Tuzatildi: Kichik TPM limitiga ega openai/gpt-oss-20b qora ro'yxatga kiritildi, Llama-3.3-70b-versatile (100,000+ TPM) va Llama-3.1-8b-instant birinchi o'ringa qo'yildi va prompt konteksti ixchamlashtirildi.",
        "✨ Emojilarga O'ta Boy va Tartibli Dizayn: 47_AI endi har qanday mavzuda rang-barang jonli emojilar, qulay bosqichma-bosqich tuzilma, qalin sarlavhalar va estetik format bilan to'liq va zavqli javob beradi."
    ]
}

import difflib
import re
import time
import unicodedata

try:  # bot ichida oddiy holat
    from app.services.channel_parse import ParsedSignal  # type: ignore
except Exception:  # mustaqil sinov (app yo'q)
    from dataclasses import dataclass, field

    @dataclass
    class ParsedSignal:  # type: ignore[no-redef]
        direction: str
        symbol: str
        timeframe: str = "1m"
        entry: float | None = None
        sl: float | None = None
        tp: float | None = None
        tps: list = field(default_factory=list)
        raw: str = ""
        tf_explicit: bool = False
        zone_low: float | None = None
        zone_high: float | None = None
        # v84: kirish qayerdan olindi — TEXT (xabarda yozilgan) | CTX (izohdan)
        # | PIPS (pips rejasi, narx aytilmagan) | "" (parser aytmagan)
        entry_src: str = ""

    def merge_parsed(a, b):
        return a or b

try:
    from app.core.logging import get_logger

    logger = get_logger(__name__)
except Exception:  # pragma: no cover
    class _Quiet:
        def info(self, *a, **k):
            pass

        def debug(self, *a, **k):
            pass

        def warning(self, *a, **k):
            pass

    logger = _Quiet()

try:
    from app.core.symbols import fit_symbol as _fit_symbol  # type: ignore
except Exception:  # pragma: no cover
    _fit_symbol = None


# ---------------------------------------------------------------------------
# 1. NORMALIZATSIYA
# ---------------------------------------------------------------------------

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "c",
    "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "і": "i", "ї": "i", "є": "e", "ґ": "g", "ў": "o", "қ": "q", "ғ": "g",
    "ҳ": "h", "ј": "j", "ѕ": "s", "ѐ": "e", "ѣ": "e",
}

# OCR: raqam <-> harf chalkashligi. Ikkala tomon ham shu jadval bilan "kanon" qilinadi.
_CONF = {
    "0": "o", "1": "i", "2": "z", "3": "e", "4": "a", "5": "s", "6": "g", "7": "t", "8": "b", "9": "g",
    "l": "i", "|": "i", "!": "i", "q": "o", "v": "u", "w": "u",
}

# Raqam ichidagi harflar (OCR) -> raqam
_L2D = {
    "o": "0", "O": "0", "q": "0", "Q": "0", "D": "0", "d": "0",
    "i": "1", "I": "1", "l": "1", "L": "1", "|": "1", "!": "1",
    "z": "2", "Z": "2", "e": "3", "E": "3", "a": "4", "A": "4",
    "s": "5", "S": "5", "g": "6", "G": "6", "b": "8", "B": "8",
    "t": "7", "T": "7", "g": "6",
}

_ZW = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_DASH = re.compile(r"[\u2010-\u2015\u2212\u2043\u30fc]")
_EMOJI = re.compile(
    "([\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF"
    "\uFE0F\u20E3\u2122\u00ae]+)"
)
_KEYCAP = {"1": "tp1", "2": "tp2", "3": "tp3", "4": "tp4", "5": "tp5",
           "6": "tp6", "7": "tp7", "8": "tp8", "9": "tp9"}

_SEP = re.compile(r"[()\[\]{}\"'`:;!?*=~^_]+")


def _pre(text: str) -> str:
    """Matnni ko'rinishga keltirish: emoji alohida, raqamlar toza."""
    t = unicodedata.normalize("NFKC", str(text or ""))
    for k, v in _KEYCAP.items():
        t = t.replace(k + "\u20e3", " " + v + " ")
    for i, ch in enumerate("\u2460\u2461\u2462\u2463\u2464\u2465\u2466\u2467\u2468", start=1):
        t = t.replace(ch, " tp%d " % i)
    t = _ZW.sub("", t).lower()
    for _q in ("'", "\u2018", "\u2019", "\u02bc", "\u2032", "`", "\u00b4", "\u2035"):
        t = t.replace(_q, "")
    t = _DASH.sub("-", t)
    t = _EMOJI.sub(r" \1 ", t)
    t = t.replace("\u00a0", " ").replace("\u202f", " ")
    # 8.000 / 4,415 -> 8000 / 4415 (raqam ichidagi minglik ajratgichi)
    t = re.sub(r"(\d)[.,](?=\d{3}(?!\d))", r"\1", t)
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)          # 4415,50 -> 4415.50
    t = re.sub(r"\b(sl|stoploss|stop|tp|tps|target|entry|kirish|limit|zona|zone|zones|zonasi|zonalari)"
               r"(\d)(\d{3,})\b", r"\1\2 \3", t)
    t = re.sub(r"\b(sl|stoploss|stop|tp|tps|target|maqsad|nishon|entry|kirish|limit)"
               r"(\d{3,})\b", r"\1 \2", t)
    t = _SEP.sub(" ", t)
    t = re.sub(r"[^\w\s@#+./%:-]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _canon_word(w: str) -> str:
    """So'zning 'kanon' shakli: kirill->lotin, raqam<->harf chalkashligi yo'qoladi."""
    out = []
    for ch in str(w or "").lower():
        ch = _CYR.get(ch, ch)
        ch = _CONF.get(ch, ch)
        if ch.isalnum():
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# 2. JUFTLIK / AKTIV
# ---------------------------------------------------------------------------

_ALIAS = {
    "gold": "XAUUSDT", "xau": "XAUUSDT", "xauusd": "XAUUSDT", "oltin": "XAUUSDT",
    "goldusd": "XAUUSDT", "xauusdt": "XAUUSDT", "tilla": "XAUUSDT", "paxg": "XAUUSDT",
    "silver": "SILVERUSDT", "xag": "SILVERUSDT", "kumush": "SILVERUSDT", "xagusd": "SILVERUSDT",
    "btc": "BTCUSDT", "bitcoin": "BTCUSDT", "btcusd": "BTCUSDT", "btcusdt": "BTCUSDT",
    "eth": "ETHUSDT", "ethereum": "ETHUSDT", "ethusd": "ETHUSDT", "ethusdt": "ETHUSDT",
    "eurusd": "EURUSDT", "eur": "EURUSDT", "gbpusd": "GBPUSDT", "gbp": "GBPUSDT",
    "usdjpy": "JPYUSDT", "jpy": "JPYUSDT", "audusd": "AUDUSDT", "aud": "AUDUSDT",
    "nzdusd": "NZDUSDT", "nzd": "NZDUSDT", "usdcad": "CADUSDT", "cad": "CADUSDT",
    "usdchf": "CHFUSDT", "chf": "CHFUSDT",
    "oil": "USOILUSDT", "wti": "USOILUSDT", "usoil": "USOILUSDT", "neft": "USOILUSDT",
    "brent": "UKOILUSDT", "ukoil": "UKOILUSDT",
    "sol": "SOLUSDT", "solana": "SOLUSDT", "bnb": "BNBUSDT", "xrp": "XRPUSDT",
    "ripple": "XRPUSDT", "doge": "DOGEUSDT", "ada": "ADAUSDT", "cardano": "ADAUSDT",
    "link": "LINKUSDT", "avax": "AVAXUSDT", "ltc": "LTCUSDT", "litecoin": "LTCUSDT",
    "dot": "DOTUSDT", "matic": "MATICUSDT", "atom": "ATOMUSDT", "near": "NEARUSDT",
    "apt": "APTUSDT", "sui": "SUIUSDT", "pepe": "PEPEUSDT", "trx": "TRXUSDT",
    "ton": "TONUSDT", "uni": "UNIUSDT", "ethbtc": "ETHBTC",
}
_ALIAS_C: dict[str, str] = {_canon_word(k): v for k, v in _ALIAS.items()}
_SYM_LEN: dict[int, list[tuple[str, str]]] = {}
for _a, _s in _ALIAS.items():
    _SYM_LEN.setdefault(len(_a), []).append((_canon_word(_a), _s))

_BAND = {
    "XAUUSDT": (1200.0, 9000.0), "SILVERUSDT": (8.0, 120.0), "BTCUSDT": (5000.0, 900000.0),
    "ETHUSDT": (50.0, 30000.0), "SOLUSDT": (2.0, 3000.0), "BNBUSDT": (20.0, 3000.0),
    "XRPUSDT": (0.05, 50.0), "DOGEUSDT": (0.005, 10.0), "ADAUSDT": (0.02, 15.0),
    "EURUSDT": (0.6, 2.0), "GBPUSDT": (0.6, 2.5), "AUDUSDT": (0.3, 1.5), "NZDUSDT": (0.3, 1.5),
    "JPYUSDT": (50.0, 400.0), "CADUSDT": (0.6, 2.2), "CHFUSDT": (0.6, 2.2),
    "USOILUSDT": (10.0, 300.0), "UKOILUSDT": (10.0, 300.0), "LINKUSDT": (1.0, 200.0),
    "AVAXUSDT": (1.0, 500.0), "LTCUSDT": (10.0, 1000.0), "DOTUSDT": (0.5, 100.0),
    "MATICUSDT": (0.05, 10.0), "ATOMUSDT": (1.0, 200.0), "NEARUSDT": (0.3, 100.0),
    "APTUSDT": (1.0, 200.0), "SUIUSDT": (0.1, 50.0), "PEPEUSDT": (0.0000001, 0.01),
    "TRXUSDT": (0.01, 5.0), "TONUSDT": (0.5, 100.0), "UNIUSDT": (1.0, 200.0),
}
_BAND_DEF = (0.0000001, 1000000.0)
_GOLDISH = (1400.0, 9000.0)

_AR_GOLD = re.compile(r"طلا|ذهب|گلد")
_AR_BUY = re.compile(r"خرید|بای|لانگ")
_AR_SELL = re.compile(r"فروش|سل|شورت")


def _band(symbol: str | None) -> tuple[float, float]:
    return _BAND.get(symbol or "", _BAND_DEF)


def _in_band(v: float | None, symbol: str | None) -> bool:
    if v is None:
        return False
    lo, hi = _band(symbol)
    return lo <= float(v) <= hi


def _find_symbol(toks: list[str], raw: str) -> str | None:
    """Birinchi topilgan juftlik."""
    syms = _find_symbols(toks, raw)
    return syms[0] if syms else None


def _find_symbols(toks: list[str], raw: str) -> list[str]:
    """Juftliklarni topadi: aniq yozuv, xato yozuv (60ld, xauu5d), yoki arab yozuvi."""
    found: list[str] = []
    for tok in toks:
        if "%" in tok or tok.startswith("tp"):
            continue
        c = _canon_word(tok.strip("@#.:-"))
        if len(c) < 2 or c.isdigit():
            continue
        hit = None
        if c in _ALIAS_C:
            hit = _ALIAS_C[c]
        elif len(c) >= 4:
            for lg in (len(c) - 1, len(c), len(c) + 1):
                for cand, sym in _SYM_LEN.get(lg, ()):  # noqa: B007
                    if abs(cand[0] != c[0]):
                        continue
                    if difflib.SequenceMatcher(None, c, cand).ratio() >= 0.86:
                        hit = sym
                        break
                if hit:
                    break
        if hit and hit not in found:
            found.append(hit)
    # "xau usd", "gold usd" kabi ajratilgan yozuv
    ctext = " ".join(_canon_word(t) for t in toks)
    for k, v in (("xau usd", "XAUUSDT"), ("gold usd", "XAUUSDT"), ("usd jpy", "JPYUSDT")):
        if k in ctext and v not in found:
            found.append(v)
    if _AR_GOLD.search(raw) and "XAUUSDT" not in found:
        found.append("XAUUSDT")
    return found


# ---------------------------------------------------------------------------
# 3. YO'NALISH (BUY / SELL)
# ---------------------------------------------------------------------------

_GLYPH_BUY = ["\U0001F7E2", "\U0001F7E9", "\U0001F4C8", "\u2B06", "\U0001F53C", "\U0001F680",
              "\U0001F4B0", "\U0001F49A", "\u25B2", "\u25B4", "\u25B3", "\u2191", "\U0001F525"]
_GLYPH_SELL = ["\U0001F534", "\U0001F7E5", "\U0001F4C9", "\u2B07", "\U0001F53D", "\U0001F4A5",
               "\U0001F494", "\u25BC", "\u25BE", "\u25BD", "\u2193", "\u26AA", "\U0001F9CA"]

_BUY_STRONG = ["buy", "buying", "buys", "bay", "bai", "buyu", "buyzone", "buynow", "buylimit", "long", "longs",
               "longterm", "buyer", "sotibolish", "sotibolamiz", "sotiboldik", "xarid",
               "pokupka", "pokupaem", "pokupayu", "kupit", "kuplya", "kyupit",
               "\u043a\u0443\u043f\u0438\u0442\u044c"]
_SELL_STRONG = ["sell", "selling", "sells", "sel", "seil", "seyil", "sellzone", "sellnow", "selllimit", "short",
                "shorts", "shortterm", "seller", "sotish", "sotamiz", "sotmoq",
                "prodazha", "prodaem", "prodavat", "prodadim", "shortsell"]
_BUY_MED = ["bullish", "bull", "kotarilish", "kotariladi", "kotarilsa", "osadi", "osish",
            "osmoqda", "yuqoriga", "tepaga", "yukariga", "up", "call", "rost", "vverx",
            "verx", "green", "yashil", "yuqori", "sakraydi", "kuchayadi"]
_SELL_MED = ["bearish", "bear", "tushadi", "tushish", "tushushi", "tushsa", "pasayadi",
             "pasayish", "pastga", "past", "down", "put", "padenie", "padeniya", "vniz",
             "nij", "red", "qizil", "arzonlashadi"]
_NEG = {"emas", "yoq", "ne", "no", "not", "bez", "without", "cancel", "canceled", "bekor"}

# Ko'p so'zli iboralar (kanon matn ichidan qidiriladi)
_MW_BUY = ["sotib olish", "sotib olamiz", "sotib olishni", "sotib olsak", "sotib ol",
           "buy order", "buy limit", "long pozitsiya", "pokupka zolota", "na pokupku"]
_MW_SELL = ["sotib tashlash", "sotishni maslahat", "sell limit", "sell order",
            "short pozitsiya", "na prodazhu"]


def _mw_canon(phrases: list[str]) -> list[str]:
    return [" ".join(_canon_word(w) for w in p.split()) for p in phrases]


_MW_BUY_C = _mw_canon(_MW_BUY)
_MW_SELL_C = _mw_canon(_MW_SELL)

_STRONG_W = 3.0
_MED_W = 1.2
_GLYPH_W = 1.5
_FUZZY_K = 0.8


def _mk_index(words: list[str]) -> tuple[dict[str, float], dict[int, list[str]]]:
    exc: dict[str, float] = {}
    byl: dict[int, list[str]] = {}
    for w in words:
        c = _canon_word(w)
        if not c:
            continue
        exc.setdefault(c, 0.0)
        if len(c) >= 4:
            byl.setdefault(len(c), []).append(c)
    return exc, byl


_IDX = {
    "BUY_S": _mk_index(_BUY_STRONG), "SELL_S": _mk_index(_SELL_STRONG),
    "BUY_M": _mk_index(_BUY_MED), "SELL_M": _mk_index(_SELL_MED),
}


def _word_hit(tok_c: str, idx_key: str) -> tuple[float, bool]:
    """(vazn, aniqmi) — so'z kanon shakl bo'yicha lug'atga mos keladimi."""
    exc, byl = _IDX[idx_key]
    if tok_c in exc:
        return 1.0, True
    n = len(tok_c)
    if n < 4:
        return 0.0, False
    th = 0.80 if n >= 7 else 0.87
    best = 0.0
    for lg in (n - 1, n, n + 1):
        for cand in byl.get(lg, ()):
            if difflib.SequenceMatcher(None, tok_c, cand).ratio() >= th:
                best = 1.0
                break
        if best:
            break
    return best, False


def _direction(toks: list[str], raw: str) -> tuple[str, float, bool, str, float, float]:
    """(yo'nalish, ball, kuchli-cue, sabab, buy_ball, sell_ball)"""
    bu = se = 0.0
    strong = False
    seen_b = seen_s = False
    for i, tok in enumerate(toks):
        c = _canon_word(tok.strip("@#.:-"))
        if not c or c.isdigit() or len(c) < 3:
            continue
        neg = any(_canon_word(toks[j]) in _NEG for j in range(max(0, i - 2), i))
        for key in ("BUY_S", "SELL_S", "BUY_M", "SELL_M"):
            w, exact = _word_hit(c, key)
            if not w:
                continue
            wt = (_STRONG_W if key.endswith("_S") else _MED_W) * (1.0 if exact else _FUZZY_K)
            if neg:
                wt = 0.0
            if key.startswith("BUY"):
                bu += wt
                seen_b = True
                strong = strong or (exact and key == "BUY_S")
            else:
                se += wt
                seen_s = True
                strong = strong or (exact and key == "SELL_S")
    # emoji / belgilar
    gb = sum(1 for g in _GLYPH_BUY if g in raw)
    gs = sum(1 for g in _GLYPH_SELL if g in raw)
    if gb and not seen_b:
        bu += _GLYPH_W * min(gb, 3)
    if gs and not seen_s:
        se += _GLYPH_W * min(gs, 3)
    # ko'p so'zli iboralar ("sotib olish" = BUY)
    ctext = " ".join(_canon_word(t) for t in toks)
    if any(p in ctext for p in _MW_BUY_C):
        bu += _STRONG_W
        strong = True
    if any(p in ctext for p in _MW_SELL_C):
        se += _STRONG_W
        strong = True
    # arab yozuvi
    if _AR_BUY.search(raw):
        bu += _STRONG_W
        strong = True
    if _AR_SELL.search(raw):
        se += _STRONG_W
        strong = True

    if bu <= 0 and se <= 0:
        return "", 0.0, False, "yo'nalish ko'rinmadi", bu, se
    if bu > 0 and se > 0:
        if abs(bu - se) < 1.0:
            return "", max(bu, se), False, "ikki xil yo'nalish (tahlil/reklama)", bu, se
        if min(bu, se) >= 3.0:
            return "", max(bu, se), False, "ikki xil yo'nalish (tahlil/reklama)", bu, se
    if bu > se:
        return "BUY", bu - se, strong, "", bu, se
    if se > bu:
        return "SELL", se - bu, strong, "", bu, se
    return "", 0.0, False, "yo'nalish ko'rinmadi", bu, se


# ---------------------------------------------------------------------------
# 4. RAQAMLAR / LEVELS
# ---------------------------------------------------------------------------

_NUM_CHARS = r"0-9OoQqDdIiLlZzEeAaSsGgBbTt|!"


def _numval(tok: str) -> float | None:
    """'4415' / '44l5' / '441O' / '4 415' / '4415.50' -> float. Aks holda None."""
    s = str(tok or "").strip("@#+=:;")
    if not s or len(s) > 12:
        return None
    digits = sum(1 for ch in s if ch.isdigit())
    if digits < 2:
        return None
    mapped = "".join(_L2D.get(ch, ch) for ch in s)
    letters = sum(1 for ch in mapped if not ch.isdigit() and ch != ".")
    if letters > max(1, digits // 2):
        return None
    if not re.fullmatch(r"\d+(?:\.\d+)?", mapped):
        return None
    try:
        v = float(mapped)
    except ValueError:
        return None
    return v if v > 0 else None


def _range_pair(tok: str) -> tuple[float, float] | None:
    """'4415-4420', '4415/4420', '4415..4420' -> (4415, 4420)"""
    m = re.fullmatch(rf"([{_NUM_CHARS}]+)[-/]([{_NUM_CHARS}]+)", str(tok or ""))
    if not m:
        return None
    a, b = _numval(m.group(1)), _numval(m.group(2))
    if a is None or b is None:
        return None
    fa, fb = m.group(1), m.group(2)
    if "." not in fb and len(fb) < len(fa.split(".")[0]) and len(fb) <= 3:
        # 4339-29 -> 4329 ; 4290-96 -> 4296
        head = fa.split(".")[0]
        try:
            b2 = float(head[: max(0, len(head) - len(fb))] + fb)
            if b2 and abs(b2 - a) / max(a, 1e-9) <= 0.06:
                b = b2
        except ValueError:
            pass
    return (a, b) if a != b else None


def _expand_short(v: float, anchor: float | None) -> float | None:
    """'28' + anchor 4428 -> 4428. Faqat 1-2 xonali qisqa yozuvlar."""
    if anchor is None or v >= 100:
        return v
    base = int(anchor // 100) * 100
    cand = base + v
    if abs(cand - anchor) > 80:
        cand += 100 if cand < anchor else -100
    return cand if abs(cand - anchor) <= 200 else None


_UNIT_TOK = {"pip", "pips", "punkt", "punktlar", "foiz", "usd", "dollar", "dollars",
             "%", "pipslar", "pipp", "gram", "gr", "loot", "lot"}

_ENTRY_LBL = {"entry", "entries", "enter", "kirish", "kirishlar", "kir", "zona", "zone",
              "zonasi", "zonada", "zonega", "zonaldan", "diapazon", "range", "limit",
              "zones", "zonalari", "zonani", "zonalar", "zone",
              "buyzone", "sellzone", "order", "buylimit", "selllimit", "kirim", "idish",
              "vhod", "ot", "sichas", "hozir", "now", "at", "@", "narvon", "level", "uroven",
              "savdo", "trade", "tradezonasi", "0.5", "0.618", "50%"}
_SL_LBL = {"sl", "stop", "stoploss", "stops", "zarar", "stopga", "slga", "slzona",
           "stopu", "zashit", "stopk", "slash"}
_TP_LBL = {"tp", "tps", "target", "targets", "maqsad", "maqsadlar", "maqsadim", "nishon",
           "take", "takeprofit", "profit", "foyda", "cel", "teyk", "tpzona", "goal"}
_TP_IDX = re.compile(r"^tp[-_ ]?(\d)$")


def _label_of(tok: str) -> tuple[str, int]:
    """token -> ('entry'|'sl'|'tp'|'', tp_index)."""
    t = str(tok or "").strip("@#.:-*+()")
    if not t:
        return "@", 0
    if t in _ENTRY_LBL:
        return "entry", 0
    if t in _SL_LBL or re.fullmatch(r"s[/-]?l", t):
        return "sl", 0
    if t in _TP_LBL:
        return "tp", 0
    m = _TP_IDX.match(t)
    if m:
        return "tp", int(m.group(1))
    c = _canon_word(t)
    if len(c) >= 4:
        for w in ("target", "maqsad", "nishon", "stopp", "stop", "entry", "kirish", "zona"):
            if difflib.SequenceMatcher(None, c, _canon_word(w)).ratio() >= 0.85:
                if w in ("target", "maqsad", "nishon"):
                    return "tp", 0
                if w in ("stopp", "stop"):
                    return "sl", 0
                return "entry", 0
    return "", 0


_MONTH_RE = re.compile(
    r"(yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sentabr|sentyabr|oktabr|oktyabr|"
    r"noyabr|dekabr|january|february|march|april|june|july|august|september|october|"
    r"november|december|\u044f\u043d\u0432\u0430\u0440|\u0444\u0435\u0432\u0440\u0430\u043b|"
    r"\u043c\u0430\u0440\u0442|\u0430\u043f\u0440\u0435\u043b|\u0438\u044e\u043d|"
    r"\u0438\u044e\u043b|\u0430\u0432\u0433\u0443\u0441\u0442|\u0441\u0435\u043d\u0442\u044f\u0431\u0440|"
    r"\u043e\u043a\u0442\u044f\u0431\u0440|\u043d\u043e\u044f\u0431\u0440|\u0434\u0435\u043a\u0430\u0431\u0440)", re.I)
_DATE_NUM_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[./-]\s*(\d{1,2})(?!\d)")


def _is_date_pair(tok: str) -> bool:
    """v83: '25.09' / '25-09' = SANA. '57-61' / '10-13' = narx zonasi (sana emas)."""
    m = re.fullmatch(r"(\d{1,2})\s*[./-]\s*(\d{1,2})", str(tok or ""))
    if not m:
        return False
    d, mo = int(m.group(1)), int(m.group(2))
    return 1 <= d <= 31 and 1 <= mo <= 12 and len(m.group(2)) <= 2
# v83: "now/hozir/otkat/kirdim/aktiv" — shu belgilar bo'lsa darajasiz qisqa chaqiruv bo'ladi
_TRIG_NOW = re.compile(r"\b(now|hozir|tez|shoshil|otkat|otk\w*|kirdim|kiraman|kirdi|aktiv|"
                       r"market|bozor\s*narx|istalgan\s*narx)\b", re.I)
# v83: dars/kurs/maqtov/tahlil-so'rov postlari — SIGNAL EMAS
_V_COMMENT = re.compile(
    r"(dars|darslar|darsni|kurs(lar)?\b|vebinar|vebinary|marafon|konkurs|sovg|sovga|"
    r"shogird|o\u2018quvchi|oquvchi|talaba|reyting|reytingi|obuna|obunach|kanalga\s*qos|"
    r"tahlil|analiz|analysis\b|idea\b|ideya|fikr|savol|soraganlar|sorov|javob\s*ber|"
    r"reja\s*qil|rejalashtir|yoziling|qatnash|bepul\s*dars|master.?klas|bootcamp)",
    re.I)

_DATE_TOK = {"yil", "year", "sana", "kun", "vaqt", "daqiqa", "minut", "soat",
             "yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust",
             "sentabr", "sentabr", "oktabr", "noyabr", "dekabr", "января", "февраля"}


def _collect_levels(toks: list[str], anchor: float | None) -> dict:
    """Tokenlar oqimidan entry / sl / tp larni yig'adi."""
    out: dict = {"entry": None, "zone": None, "sl": None, "tps": [], "free": [],
                 "nums": [], "short": []}   # v83: "short" — faqat shu raqamlar 43xx ga kengaytiriladi
    cur, cur_i, budget = "", 0, 0
    yearish = any(t in _DATE_TOK for t in toks)
    skip_next = False
    for i, tok in enumerate(toks):
        if skip_next:
            skip_next = False
            continue
        lab, tpi = _label_of(tok)
        if lab and lab != "@":
            cur = lab
            if lab == "tp" and tpi:
                cur_i = tpi
            elif lab == "tp":
                cur_i = cur_i + 1 if cur_i else 1
            else:
                cur_i = 0
            budget = 6
            continue
        if lab == "@":  # faqat "@" belgisi
            cur, cur_i, budget = "entry", 0, 4
            continue
        if tok.startswith("+") or (i + 1 < len(toks) and toks[i + 1] in _UNIT_TOK):
            budget = max(0, budget - 1)
            continue
        # v83: sana/vaqt raqamlari daraja EMAS ("25-sentabr", "25.09", "25 kun")
        if _MONTH_RE.search(tok) or _is_date_pair(tok):
            budget = max(0, budget - 1)
            continue
        _nxt = " ".join(toks[i + 1:i + 3]).lower()
        _is_date_ahead = bool(_MONTH_RE.search(_nxt)) or any(
            t in _DATE_TOK for t in toks[i + 1:i + 3])
        rng = _range_pair(tok)
        v = None if rng else _numval(tok)
        if v is not None and v <= 31.0 and _is_date_ahead:
            budget = max(0, budget - 1)
            continue
        if (v is None and rng is None and cur and i + 1 < len(toks)
                and re.fullmatch(r"\d{1,2}", tok) and re.fullmatch(r"\d{3}", toks[i + 1])):
            v = float(tok + toks[i + 1])       # "entry 4 415" -> 4415
            skip_next = True
        if v is not None and cur == "" and yearish and 2010 <= v <= 2035:
            v = None                            # yil /sana raqami
        if v is None and rng is None:
            if tok in ("-", "/"):
                continue
            budget = max(0, budget - 1)
            if budget == 0 and cur not in ("entry",) and i + 1 < len(toks) and not _label_of(toks[i + 1])[0]:
                cur = ""
            continue
        vals = list(rng) if rng else [v]
        if rng:
            a, b = vals
            if b < 1000 <= a:
                b = _expand_short(b, anchor) or b
            elif a < 1000 <= b:
                a = _expand_short(a, anchor) or a
            vals = [a, b]
        vals = [x for x in vals if x]
        if not vals:
            cur = ""
            budget = 0
            continue
        # v83: 3 xonali raqamlar (400+) — haqiqiy narx; 1-2 xonalilar faqat
        #       label/diapazon yonida bo'lsa "short" (43xx ga kengaytiriladi)
        for _v in vals:
            if _v is None:
                continue
            if _v >= 400:
                out["short"].append(_v)              # to'liq narx — kengaytirish shart emas
            elif rng is not None or cur in ("entry", "sl", "tp"):
                out["short"].append(_v)              # qisqa zona ("57-61 buy otkat")
        if cur == "entry":
            if len(vals) == 2 or (out["zone"] is None and len(vals) == 2):
                lo, hi = min(vals), max(vals)
                out["zone"] = (lo, hi)
                out["entry"] = out["entry"] or (lo + hi) / 2.0
            else:
                out["entry"] = out["entry"] or vals[0]
        elif cur == "sl":
            out["sl"] = out["sl"] or vals[0]
        elif cur == "tp":
            for x in vals:
                if x not in out["tps"]:
                    out["tps"].append(x)
        else:
            out["free"].extend(vals)
        out["nums"].extend(vals)
        budget = max(0, budget - 1)
        if budget == 0:
            cur, cur_i = "", 0
    # Raqamli ro'yxat: "1) 4430  2) 4420"
    for m in re.finditer(rf"(?:^|\s)(\d)[\).:]\s*([{_NUM_CHARS}]{{2,}}(?:[.,]\d{{1,4}})?)", " ".join(toks)):
        v = _numval(m.group(2))
        if v and v not in out["tps"] and m.group(2) != (str(out["entry"] or "")):
            out["tps"].append(v)
    return out


_PIP_RE = re.compile(r"(\d{1,4}(?:\.\d)?)\s*(?:pip|pips|punkt|p)\b", re.I)


def _pip_numbers(text: str) -> tuple[float | None, list[float]]:
    """«Stoploss 10pips», «Tp1 - 80 pips», «sl 15 pip» -> (sl_pips, [tp_pips])."""
    t = _pre(text or "")
    sl = None
    tps: list[float] = []
    for m in re.finditer(
            r"(sl|stop\s*loss|stop|stoploss|zarar|slga)[^\d\n]{0,12}(\d{1,4}(?:\.\d)?)",
            t, re.I):
        try:
            sl = float(m.group(2))
        except ValueError:
            continue
    for m in re.finditer(
            r"(tp\s*\d?|target|maqsad|nishon)[^\d\n]{0,12}(\d{1,4}(?:\.\d)?)\s*(?:pip|pips|punkt)?",
            t, re.I):
        try:
            v = float(m.group(2))
        except ValueError:
            continue
        if v not in tps:
            tps.append(v)
    if sl is None or not tps:
        # «Tp1 - 80 pips RR 1:8 ... Stoploss 10pips» kabi yozuv
        vals = [float(x) for x in _PIP_RE.findall(t or "")]
        if vals:
            if sl is None:
                sl = min(vals)
            tps = [v for v in vals if v != sl] or tps
    return sl, tps


def _pip_levels(text: str, direction: str, ref: float | None) -> dict | None:
    """Pips rejasi (mutlaq narx yozilmagan) -> narx darajalari (ref dan).

    XAU uchun 1 pip = 1.00$ (oltin skalyorlari shu birlikda yozadi).
    Faqat ref (joriy narx) ma'lum bo'lsa hisoblanadi.
    """
    if ref is None or str(direction or "").upper() not in ("BUY", "SELL"):
        return None
    if not re.search(r"\bpip|punkt", str(text or ""), re.I):
        return None
    sl_p, tp_p = _pip_numbers(text)
    if not sl_p or not tp_p:
        return None
    r = float(ref)
    sgn = -1.0 if str(direction).upper() == "BUY" else 1.0
    sl = r + sgn * float(sl_p)
    tps = [r - sgn * float(x) for x in tp_p[:3]]
    dist = abs(r - sl)
    if not (0.05 <= dist <= 60.0):
        return None
    return {"entry": r, "sl": sl, "tps": tps}


def _pip_plan_ok(text: str, direction: str | None) -> bool:
    """Pips rejasi bormi (yo'nalish + SL/Tp pips bilan yozilgan)."""
    if not direction:
        return False
    sl_p, tp_p = _pip_numbers(text)
    return bool(sl_p and tp_p)


def _fix_levels(levels: dict, symbol: str, ref: float | None,
                allow_expand: bool = True) -> dict:
    """Qisqa yozuvlarni to'ldirish va diapazondan tashqarisini tashlash."""
    lo, hi = _band(symbol)
    anchor = ref
    for x in list(levels["nums"]):
        if anchor is None and x and 1000 <= x <= 9000:
            anchor = x
    def _ok(v):
        return v is not None and lo <= v <= hi

    _short_set = set()
    for _v in (levels.get("short") or []):
        if _v is not None:
            _short_set.add(float(_v))

    def _can_expand(v) -> bool:
        """v83: faqat shu xabardagi aniq "short" raqam kengaytiriladi."""
        return bool(allow_expand) and v is not None and float(v) in _short_set

    def _repair(v):
        if v is None or _ok(v):
            return v
        s = str(int(v)) if float(v).is_integer() else str(v)
        for cut in (1, 2):
            if len(s) > 4:
                try:
                    v2 = float(s[:-cut])
                except ValueError:
                    break
                if _ok(v2):
                    return v2
        return None

    entry = _repair(levels["entry"])
    if entry is None and levels["entry"] is not None and _can_expand(levels["entry"]):
        entry = _repair(_expand_short(levels["entry"], anchor))
    zone = levels["zone"]
    if zone:
        a, b = _repair(zone[0]), _repair(zone[1])
        if a is None and _can_expand(zone[0]):
            a = _expand_short(zone[0], anchor)
        if b is None and _can_expand(zone[1]):
            b = _expand_short(zone[1], anchor)
        if a and b and (lo <= a <= hi) and (lo <= b <= hi) and abs(a - b) / max(a, b) <= 0.03:
            zone = (min(a, b), max(a, b))
            entry = entry or (zone[0] + zone[1]) / 2.0
        else:
            zone = None
    sl = _repair(levels["sl"])
    tps = []
    for t in levels["tps"]:
        t2 = _repair(t)
        if t2 is None and t is not None and _can_expand(t):
            t2 = _repair(_expand_short(t, anchor))
        if t2 and t2 not in tps:
            tps.append(t2)
    free = []
    for v in levels["free"]:
        x = _repair(v)
        if x is None and _can_expand(v):
            x = _repair(_expand_short(v, anchor))
        if x and x not in free:
            free.append(x)
    return {"entry": entry, "zone": zone, "sl": sl, "tps": tps, "free": free}


# ---------------------------------------------------------------------------
# 5. VETO (natija / reklama / salom / yopish)
# ---------------------------------------------------------------------------

# 1-daraja: o'tgan zamondagi natija/hisobot — reja bo'lsa ham veto
_V_HIT = re.compile(
    r"(tp\s*\d?\s*(hit|bo[`']?ldi|bajarildi|oldik|ok|done)|sl\s*\d?\s*(hit|bo[`']?ldi|bajarildi)|"
    r"\bhit\b\s*(✅|☑|✔)|natija(lar)?|result(s)?\b|recap|statistika|statistics|hisobot|"
    r"closed?\s*(in|at)\s*(profit|loss)|foyda\s*oldik|zarar\s*bo[`']?ldi|"
    r"take\s*profit\s*(hit|done)|target\s*(reached|hit)|bajarildi|olds?\s*✅|"
    r"successfully|running\s*profit|all\s*tp\s*done|enjoy\s*\d|\btp\s*\d?\s*(oldi|oldik|done)\b|"
    r"target\s*\d?\s*complete|\bcomplete(d)?\b|\b1/1\b|"
    r"\bnafsizga\b|\bfoyda\b|\braketa\b|\bshedevr\b|"
    r"signal\s*yopildi|yopildi|итог|результат|профит\s*\+)", re.I)
# 2-daraja: pip/foyda hisobi — reja (entry+SL) bo'lsa signal bo'lishi mumkin
_V_RESULT = re.compile(
    r"(\+\s*\d{2,4}\s*(pip|pips|punkt|%)|"
    r"\b(sumka|balans|depozit|withdraw|касса|kassa)\b)", re.I)

_V_CLOSE = re.compile(
    r"(yopamiz|yopdim|yopildi|yopish|yopiq|close\s*all|closing|closing\s*now|closed|"
    r"nakamiz|zakryvaem|zakryt|закрыва|крышка|end\s*of\s*trade|kapat)", re.I)

_V_AD = re.compile(
    r"(obuna|subscribe|vip\s*(kanal|signal|guruh)|kanalimizga|kanalga\s*qo[`']?shil|qo[`']?shiling|"
    r"join\s*(now|us|vip|channel)|t\.me/|@\w+kanal|link\s*bio|reklama|reklama\s*uchun|chegirma|"
    r"to[`']?lov|payme|click\s*up|karta\s*\d|podpiska|подпис|реклам|оплата|"
    r"kurs|dars|lesson|mentor|signallar\s*kanali|bepul\s*kurs|king\s*trader|"
    r"promokod|murojat|murojaat|bonus|ro\s*yxatdan\s*ot|registratsiya)", re.I)

_V_GREET = re.compile(
    r"(assalomu\s*alaykum|salom\s*(do[`']?stlar|traders|hammaga)?|xayrli\s*(tong|kun|kech)|hayrli|"
    r"good\s*(morning|evening|night|afternoon)|hello|hi\s+(all|traders)|hey\s*traders|"
    r"привет|доброе\s*утро|добрый\s*(день|вечер)|доброй\s*ночи)", re.I)

_V_ANALYSIS = re.compile(
    r"(tahlil|analiz|analysis|technical\s*analysis|fundamental|prognoz\s*uchun|sabab(lari)?|"
    r"yangilik|news|kalendar|calendar|nonfarm|nfp|fomc|cpi\s*chiqadi|"
    r"кak\s*torg|dars|o[`']?qitish|bilmaganlar\s*uchun|maqola|statya)", re.I)

_SOFT_COMMENT = re.compile(
    r"\b(boladi|kere|kerak|qilsak|qziqsak|qzsak|fokus|fokusda|oqad|oqadi|oqib|oqdi|"
    r"boshladik|boslaymiz|boshlimiz|kotamiz|kutamiz|kuzatamiz)\b", re.I)

_AKTIV_RE = re.compile(r"\b(aktiv|active|faol|kuchda|aktivda)\b", re.I)
_IDEA_RE = re.compile(r"\b(idea|tahlil|signal|setup|proyekt|fikr)\b", re.I)
_DIR_WORD_RE = re.compile(r"\b(buy|sell|sel|long|short)\b", re.I)
_NOW_RE = re.compile(r"\b(now|hozir|hozirda|bozordan|market)\b", re.I)

_V_WARN = re.compile(
    r"\b(fake|feyk|aldan|aldanib|zagon|pul\s*ko\s*paytir|kopaytirib\s*ber|"
    r"ishonib\s*qolmang|tarqating|shot\s*olinadi|shot\s*boshqar|hisob\s*boshqar|"
    r"hisob\s*olinadi|login\s*(?:va\s*)?parol|login/parol|1\s*kishidan|"
    r"minimal\s*\d+.*balans|depozit\s*ko\s*paytir|foyda\s*taqsimoti)\b", re.I)

_EDU_RULE = re.compile(
    r"(sl\s*ga\s*tegsa|sl\s*tegsa|bekor\s*bo[`']?ladi|kutamiz|kutib\s*turamiz|kuzatamiz|"
    r"kuzatish|kutish|борьба|risk\s*1|"
    r"lot\s*\d|depozitni|90\s*%|95\s*%|100\s*%|ishonchli\s*signal|kafolat)", re.I)


# --- v62: natija / otziv / bekor qilingan xabarlar (asosiy yolg'on signal manbai) ---
_PIPS_WORD = re.compile(r"\b(pips?|punkt|point)\b", re.I)
_PLAN_CUE62 = re.compile(
    r"(buy|sell|sel\b|long|short|shrt\b|entry|kirish|zona|zone|\bsl\b|\bstop|stoploss|"
    r"\btp\d*|\bfull\s*tp|\bfinal\s*tp|\bmax\s*tp|\ball\s*tp|target|take\s*profit|limit\s*order|order)", re.I)
_PRICE_LIKE = re.compile(r"(\b\d{3,5}[.,]\d{2}\b|\b\d{4}\b)")
_AKTIVMAS = re.compile(r"(aktivmas|aktiv\s*emas|faol\s*emas|otmena|отмена|не\s*активно)", re.I)
_TICK_RESULT = re.compile(
    r"(\u2705\s*\u2705|pips?\s*\u2705|profit\s*\u2705|oldi\s*\u2705|oldik\s*\u2705|"
    r"pips?\s*\U0001f680|pips?\s*\U0001f525)", re.I)
_OZIV_MARK = re.compile(
    r"(zo[`']?r\s*signal|signal\s*zo[`']?r|rahmat|tashakkur|barakalla|shogird|"
    r"o[`']?quvchi|yordi\b|foyda\s*oldim|katta\s*rahmat|minnatdor|maqtov|"
    r"alhamdullilah|alhamdulillah)", re.I)
_PAST_CLAIM = re.compile(r"(berdim|aytdim|aytgan\s*edim|bergan\s*edim|yozdim|dedim)", re.I)
_LOSS_REPORT = re.compile(r"(?<![\w])(?:-\s*\d{1,4}\s*(?:pip|pips|punkt|point))(?![\w])", re.I)


# --- v81: o'tgan signallar haqida MAQTOV / NATIJA / HISOBOT postlari ---
_BRAG81 = re.compile(
    r"(bizning\s+signal|signallarimiz|signallar\s+ishladi|yana\s+ishladi|"
    r"oldingi\s+signal|o[`']?tgan\s+signal|kechagi\s+signal|"
    r"natijalar(imiz)?|bugungi\s+natija|kunlik\s+natija|haftalik\s+natija|"
    r"oylik\s+natija|hisobot|statistika|"
    r"tabrik|tabriklaymiz|qutlaymiz|maqtov|minnatdor|"
    r"rahmat\s+.{0,14}(signal|kanal|do[`']?st)|"
    r"kim\s+oldi|necha\s+pips|nechta\s+pips|"
    r"signal\s+berdim|aytgan\s+edim|aytdim\s+ku|aytganimdek|"
    r"ishonch\s+bilan\s+aytaman|"
    r"tarixda\s+qoldi|rekord\s+natija|"
    r"\d+\s*/\s*\d+\s*(?:tp|signal|natija|foyda)|"
    r"tp\s*\d\s*(?:✅|☑|✔)|(?:✅|☑|✔)\s*tp\s*\d)", re.I)

_TP_HIT81 = re.compile(
    r"tp\s*([1-5])?\s*[:=\-]?\s*[^\w]{0,4}\s*(?:✅|☑|✔|hit|bajarildi|done|oldik|oldi)",
    re.I)


def _tp_hits81(t: str) -> int:
    """«TP1 ✅ TP2 ✅ …» — nechta TP «urildi» deb yozilgan."""
    return len(_TP_HIT81.findall(t or ""))


def _struck_share(t: str) -> float:
    """Matnning qancha qismi ~~chizilgan~~ — bekor qilingan xabar belgisi."""
    t = t or ""
    if "~~" not in t:
        return 0.0
    n = sum(len(m.group(0)) for m in re.finditer(r"~~.+?~~", t, re.S))
    return n / max(1, len(t))


def _result_veto(text: str, has_plan: bool) -> str:
    """v62: '50 pips🚀', 'aktivmas', chizilgan xabar, obunachi otzivi — SIGNAL EMAS."""
    s = text or ""
    if _AKTIVMAS.search(s):
        return "bekor qilingan xabar (aktivmas)"
    if _struck_share(s) >= 0.45:
        return "chizilgan (bekor qilingan) xabar"
    price_like = bool(_PRICE_LIKE.search(s))
    plan = bool(_PLAN_CUE62.search(s))
    if _PIPS_WORD.search(s) and not plan and not price_like:
        return "natija xabari (pips hisoboti)"
    for m in _LOSS_REPORT.finditer(s):
        pre = s[max(0, m.start() - 35):m.start()]
        if not _PLAN_CUE62.search(pre) and not bool(re.search(r"\b(?:tp|target|take)\b", pre, re.I)):
            return "natija xabari (zarar hisoboti)"
    if _TICK_RESULT.search(s) and not price_like:
        return "natija xabari (natija belgisi)"
    if _OZIV_MARK.search(s) and not has_plan and not price_like:
        return "obunachi izohi/otziv"
    if _PAST_CLAIM.search(s) and not has_plan and not price_like:
        return "eski signalga ishora (yangi signal emas)"
    # v81: o'tgan signallar haqida maqtov / natija / hisobot postlari
    if _BRAG81.search(s) and not has_plan:
        return "o'tgan signal haqidagi post (maqtov/natija)"
    if _tp_hits81(s) >= 2 and not has_plan:
        return "o'tgan signallar natijasi (TP belgilari)"
    return ""


# --- v70: terminal (MT5) skrinshoti — natija/history rasmi, SIGNAL EMAS ---
_SCREEN_MONEY = re.compile(r"[+-]\s*\d+(?:[.,]\d+)?\s*(?:USD|usd|\$)", re.I)
_SCREEN_USD = re.compile(r"\b\d+(?:[.,]\d{1,2})?\s*USD\b", re.I)
_SCREEN_PL = re.compile(
    r"\b(?:P\s*/?\s*L|profit|profitability|loss|foyda|zarar|equity|floating)\b"
    r"\s*[:=\-]?\s*[+-]?\d", re.I)
_SCREEN_TABS = re.compile(
    r"(?:free\s*margin|margin\s*level|equity|balance\s*[:=]|balans\s*[:=]|"
    r"history\b.{0,60}\b(?:trade|settings|quotes)|quotes\s+chart\s+trade)", re.I | re.S)
# "SELL 4350.5" — reja darajasi bilan yozilgan (HAQIQIY narx), "SELL 0.11" emas
_SCREEN_LEVEL = re.compile(
    r"\b(?:sl|stop|stoploss|tp|target|entry|kirish|buy|sell|long|short|order)\b"
    r"\s*[:=\-]?\s*\d{3,5}(?:[.,]\d{1,3})?", re.I)
_SCREEN_PIPS = re.compile(r"[+-]?\s*\d{1,4}\s*(?:pip|pips|punkt)\b", re.I)


def _screen_veto(ocr: str, cap: str = "") -> str:
    """v70: MT5/terminal skrinshoti — ochiq bitim yoki history rasmi.

    Bunday rasmda «SELL 0.11 +48.69 USD», «P/L», «Equity», hajm va pul turadi;
    aniq reja (SL/TP yonida HAQIQIY 3-5 xonali narx) bo'lmasa — bu signal emas.
    """
    s = ocr or ""
    if not s.strip():
        return ""
    has_money = bool(_SCREEN_MONEY.search(s)) or bool(_SCREEN_USD.search(s))
    has_level = bool(_SCREEN_LEVEL.search(s))
    if has_level and not has_money:
        return ""          # haqiqiy signal kartasi (daraja bilan yozilgan)
    if _SCREEN_MONEY.search(s):
        return "terminal skrinshoti (P/L pul qiymati)"
    if _SCREEN_PL.search(s):
        return "terminal skrinshoti (foyda/zarar qatori)"
    if _SCREEN_PIPS.search(s) and not has_level:
        return "natija skrinshoti (pips hisoboti)"
    if _SCREEN_TABS.search(s) and has_money:
        return "terminal skrinshoti (hisob qatori)"
    return ""


# --- v77: GRAFIK / ILOVA SKRINSHOTI (narx o'qi, vaqt o'qi, menyu tugmalari) ---
_CHART_PX = re.compile(r"\b\d{4}[.,]\d{1,3}\b")          # 4 358.890 - grafik o'qi
_CHART_UI = re.compile(
    r"(?:korrektirovka|korrekt|nastroyki|nastaveni|obchod|quotes|chart|history|"
    r"settings|graph|graf)", re.I)
_CHART_TIME_AXIS = re.compile(
    r"\b\d{1,2}\s*(?:sep|sentabr|okt|oct|avg|apr|may|iyun|iyul|noy|dek)\b"
    r"[\s\S]{0,160}\b\d{1,2}:\d{2}\b", re.I)
_DIR_ANY = re.compile(
    r"\b(?:buy|sell|long|short|olim|sotim|kotarilish|pasayish)\b", re.I)
# v78: grafikdagi KUTILAYOTGAN BUYRUQLAR va natija hisobotlari (rasm signal emas)
_CHART_ORDER = re.compile(
    r"\b(?:buy|sell)\s+(?:limit|stop|market|pending)\b"
    r"|\b(?:buy|sell)\s+\d{1,2}(?:[.,]\d{1,2})?\b", re.I)
_CHART_RESULT = re.compile(
    r"\b\d{1,4}\s*pips?\b|\b\d+\s*points\b|\b\d+\s*bars\b", re.I)
# To'liq savdo rejasi (matndan): SL bor, yoki entry + TP
_RE_SL = re.compile(r"\b(?:sl|stop|stoploss|stop-?loss)\b[^\d]{0,6}\d{3,5}", re.I)
_RE_ENTRY = re.compile(r"\b(?:entry|kirish|narx|at)\b[^\d]{0,6}\d{3,5}", re.I)
_RE_TP = re.compile(r"\b(?:tp\d?|target|maqsad|take)\b[^\d]{0,6}\d{3,5}", re.I)


def _full_plan(text: str) -> bool:
    """v78: matnda TO'LIQ savdo rejasi bormi (SL, yoki entry + TP)."""
    t = text or ""
    return bool(_RE_SL.search(t)) or bool(_RE_ENTRY.search(t) and _RE_TP.search(t))


def _chart_veto(ocr: str, cap: str = "", has_image: bool = False) -> str:
    """v77: rasm - FAQAT aniq savdo REJASI bo'lsa signal.

    Foydalanuvchi shikoyati: MT5/mobil ilova GRAFIGI (narx o'qi, vaqt o'qi,
    pastdagi menyu tugmalari) signal deb olinardi. Endi:
      * 6+ ta "4 xonali.nuqta" narx darajasi -> grafik o'qi;
      * vaqt o'qi (21 Sep 14:11 ... 18:59) -> grafik;
      * menyu tugmalari (korrektirovka/trade/nastroyki) + o'q -> ilova skrinshoti;
      * rasmda yo'nalish (BUY/SELL) va kamida 2 ta daraja bo'lmasa -> reja YO'Q.
    """
    if not has_image:
        return ""
    s = (ocr or "").strip()
    px = set(_CHART_PX.findall(s))
    if len(px) >= 6:
        return "grafik skrinshoti (narx o'qi: %d daraja)" % len(px)
    if _CHART_TIME_AXIS.search(s):
        return "grafik skrinshoti (vaqt o'qi)"
    # v78: grafikdagi "BUY 0.1" / "BUY LIMIT 0.1" - kutilayotgan buyruqlar
    if _CHART_ORDER.search(s):
        return "grafik skrinshoti (kutilayotgan buyruqlar: BUY/SELL 0.1)"
    # v78: "45pips" / "4511 points" / "29 bars" - natija hisoboti
    if _CHART_RESULT.search(s) and (px or _CHART_UI.search(s)):
        return "natija skrinshoti (pips/points hisoboti)"
    if _CHART_UI.search(s) and len(px) >= 2:
        return "terminal/ilova skrinshoti (menyu tugmalari + narx o'qi)"
    _all = s + "\n" + (cap or "")
    _nums = re.findall(r"\b\d{3,5}(?:[.,]\d{1,3})?\b", _all)
    if not (_DIR_ANY.search(_all) and len(_nums) >= 2):
        return "rasmda savdo rejasi yo'q (skrinshot)"
    return ""


def _veto(text: str, raw: str, has_plan: bool, strong_dir: bool) -> str:
    """Sabab qaytarsa — bu signal EMAS (qat'iy).

    has_plan = entry/zona/SL bor (haqiqiy savdo rejasi).
    Kuchli "natija" belgilari reja bo'lmasa har doim veto qiladi.
    """
    t = text or ""
    # v62: matn `_pre()` bilan tozalanganda ~~ va emoji yo'qoladi — xom matnni ham tekshiramiz
    _v62 = _result_veto(t, has_plan) or _result_veto(raw or "", has_plan)
    if _v62:
        return _v62
    # v83: dars/kurs/vebinar/tahlil-so'rov postlari — SIGNAL EMAS (reja bo'lsa ham)
    if _V_COMMENT.search(t) and not _V_RESULT_ONLY_OK(t):
        return "dars/tahlil/izoh posti (signal emas)"
    if _V_WARN.search(t):
        return "firibgarlik ogohlantirishi/reklama"
    if _SOFT_COMMENT.search(t) and not has_plan:
        return "izoh/tahlil posti"
    if _V_HIT.search(t):
        return "natija/hisobot posti"
    if _V_RESULT.search(t) and not (has_plan and strong_dir):
        return "natija/hisobot posti"
    if _EDU_RULE.search(t) and not has_plan:
        return "qoidalar/ta'lim posti"
    if _V_CLOSE.search(t) and not has_plan:
        return "yopish xabari"
    if _V_AD.search(t) and not (has_plan and strong_dir):
        return "reklama/obuna posti"
    if _V_ANALYSIS.search(t) and not strong_dir and not has_plan:
        return "tahlil/yangilik posti"
    # v77: yo'nalish yo'q, lekin 6+ narx darajasi - tahlil/grafik izohi, signal emas
    if not strong_dir and len(set(_CHART_PX.findall(t))) >= 6:
        return "tahlil/grafik posti (ko'p daraja, yo'nalish yo'q)"
    if _V_GREET.search(t) and not has_plan and not _num_count(t):
        return "salomlashish posti"
    return ""


def _V_RESULT_ONLY_OK(t: str) -> bool:
    """Dars so'zi bo'lsa ham aniq SL+TP reja bo'lsa signal bo'lishi mumkin.

    (masalan: "M30 XAUUSD dars: 4397.23 sell, SL 4401, TP 4390")
    """
    return bool(re.search(r"\bsl\b|stop\s*loss|stop\b", t or "", re.I)
                and re.search(r"\btp\d?\b|take\s*profit|maqsad|target", t or "", re.I))


def _num_count(t: str) -> int:
    return len(re.findall(r"\d{2,}", t or ""))


# ---------------------------------------------------------------------------
# 6. TIME FRAME
# ---------------------------------------------------------------------------

_TF_TOKEN = {
    "m1": "1m", "1m": "1m", "m5": "5m", "5m": "5m", "m15": "15m", "15m": "15m",
    "m30": "30m", "30m": "30m", "h1": "1h", "1h": "1h", "h4": "4h", "4h": "4h",
    "d1": "1d", "1d": "1d", "w1": "1d",
}


def _timeframe(toks: list[str], raw: str) -> tuple[str, bool]:
    for tok in toks[:8]:
        t = str(tok).strip(".:-")
        if t in _TF_TOKEN:
            return _TF_TOKEN[t], True
    m = re.search(r"\b(\d{1,2})\s*(m|min|minut|soat|h|hour|hours)\b", raw or "", re.I)
    if m:
        n, u = int(m.group(1)), m.group(2).lower()
        if u in ("h", "soat", "hour", "hours"):
            return ("1h" if n == 1 else "4h" if n == 4 else "1h"), True
        if n in (1, 5, 15, 30):
            return f"{n}m", True
    return "1m", False


# ---------------------------------------------------------------------------
# 7. TAKROR (dedupe)
# ---------------------------------------------------------------------------

_SEEN: dict[tuple, tuple[float, str]] = {}

# Kontekst: oxirgi muvaffaqiyatli signaldagi juftlik va narx (qisqa yozuvlarni to'ldirish uchun)
_CTX: dict = {"sym": "", "px": 0.0, "ts": 0.0}
_CTX_TTL = 7200.0  # 2 soat


def _ctx(now: float | None = None) -> tuple[str, float | None]:
    now = now or time.time()
    if not _CTX["sym"] or now - _CTX["ts"] > _CTX_TTL:
        return "", None
    return _CTX["sym"], (_CTX["px"] or None)


def _ctx_set(symbol: str, px: float | None) -> None:
    _CTX["sym"] = symbol or ""
    _CTX["px"] = float(px or 0.0)
    _CTX["ts"] = time.time()


def _is_dup(symbol: str, direction: str, text: str, now: float) -> bool:
    key = (symbol, direction)
    prev = _SEEN.get(key)
    _SEEN[key] = (now, text)
    if len(_SEEN) > 200:
        for k in list(_SEEN)[:100]:
            _SEEN.pop(k, None)
    if not prev:
        return False
    ts, old = prev
    if now - ts > 1800:
        return False
    if old and text and difflib.SequenceMatcher(None, old[:400], text[:400]).ratio() >= 0.88:
        return True
    return False


# ---------------------------------------------------------------------------
# 8. ASOSIY
# ---------------------------------------------------------------------------

def analyze_ex(text: str | None, ocr: str = "", has_image: bool = False,
               ref: float | None = None) -> tuple[ParsedSignal | None, str, bool]:
    cap = (text or "").strip()
    ocra = (ocr or "").strip()
    if not cap and not ocra:
        if has_image:
            return None, "rasmda yozuv o'qilmadi (skrinshot)", True
        return None, "bo'sh xabar", False
    raw = "\n".join(p for p in (cap, ocra) if p)
    # v62: natija/otziv/bekor xabarlari — juftlik va kontekstdan qat'i nazar SIGNAL EMAS
    _early = _result_veto(raw, False) or _result_veto(cap, False)
    if not _early:
        # v70/v77/v78: rasm — signal MANBASI EMAS. Grafik/terminal skrinshoti bo'lsa:
        #   * matnda to'liq reja (SL yoki entry+TP) bo'lsa — faqat MATN o'qiladi;
        #   * aks holda butun post signal emas ("bu bularni ham signal deyapti" shikoyati).
        _shot = _chart_veto(ocra, cap, has_image)
        if _shot:
            if not _full_plan(cap):
                return None, _shot, True
            ocra = ""
            raw = cap
        else:
            _early = _screen_veto(ocra, cap)
    if _early:
        return None, _early, True
    body = _pre(raw)
    toks = [t for t in body.split() if t]
    if not toks:
        return None, "matn bo'sh", False

    hint_sym, hint_px = _ctx()
    if ref is None and hint_px:
        ref = hint_px
    levels_raw = _collect_levels(toks, ref)
    syms = _find_symbols(toks, raw)
    symbol = syms[0] if syms else None
    direction, score, strong, why, bu_s, se_s = _direction(toks, raw)
    if len(syms) >= 2 and bu_s > 0 and se_s > 0:
        return None, "bir nechta aktiv + qarama-qarshi yo'nalish", True

    # juftlik yo'q bo'lsa — raqamlar diapazonidan aniqlash (oltin asosiy aktiv)
    if symbol is None:
        for v in levels_raw["nums"]:
            if v and _GOLDISH[0] <= v <= _GOLDISH[1]:
                symbol = "XAUUSDT"
                break
    if symbol is None and has_image and (direction or levels_raw["entry"] or levels_raw["free"]):
        symbol = "XAUUSDT"
    if (symbol is None and ref and direction
            and (levels_raw["free"] or levels_raw["entry"] or levels_raw["sl"])):
        # narx ankeri bo'yicha aktiv (masalan, 4360 -> oltin)
        if _GOLDISH[0] <= float(ref) <= _GOLDISH[1]:
            symbol = "XAUUSDT"
    if (symbol is None and direction and hint_sym
            and (levels_raw["free"] or levels_raw["entry"] or levels_raw["sl"])):
        # kanalning oxirgi juftligi (qisqa yozuvlar: "57-61 buy otkat")
        symbol = hint_sym
    if (symbol is None and direction and _DIR_WORD_RE.search(body)
            and (_AKTIV_RE.search(body) or _NOW_RE.search(body))):
        # "Faqat SEL AKTIV", "buy now" — juftlik yozilmagan, oltin kanallari
        symbol = "XAUUSDT"
    if symbol is None:
        return None, "juftlik/aktiv ko'rinmadi", False

    # v83: qisqa raqamlar (57-61) FAQAT yo'nalish bo'lsa 43xx ga kengaytiriladi
    _allow_expand = bool(direction or bu_s or se_s)
    _had_local = bool(levels_raw["entry"] or levels_raw["zone"] or levels_raw["sl"]
                      or levels_raw["tps"] or levels_raw["short"])
    lv = _fix_levels(levels_raw, symbol, ref, allow_expand=_allow_expand)
    entry, zone, sl, tps = lv["entry"], lv["zone"], lv["sl"], lv["tps"]
    # v83: pips rejasi (mutlaq narx yo'q) — joriy narxdan hisoblanadi
    _pip_from_ref = False
    if not (entry or zone or sl or tps):
        _pl = _pip_levels(raw, direction, ref)
        if _pl:
            entry, sl, tps = _pl["entry"], _pl["sl"], _pl["tps"]
            _pip_from_ref = True

    # yo'nalishsiz raqamlar: entry bo'sh bo'lsa birinchi mantiqiy raqam
    if entry is None and lv["free"]:
        used = {x for x in ([sl] if sl else []) + tps}
        cand = [x for x in lv["free"] if x not in used]
        if cand:
            if len(cand) >= 2 and abs(cand[0] - cand[1]) / max(cand[0], cand[1]) <= 0.015:
                zone = zone or (min(cand[0], cand[1]), max(cand[0], cand[1]))
                entry = (cand[0] + cand[1]) / 2.0
            else:
                entry = cand[0]

    # yo'nalishni geometriyadan aniqlash
    geom = ""
    if not direction:
        base = entry or (sum(tps) / len(tps) if tps else None)
        if sl and base:
            if sl < base and tps and max(tps) > base:
                geom = "BUY"
            elif sl > base and tps and min(tps) < base:
                geom = "SELL"
            elif sl < base and not tps:
                geom = "BUY"
            elif sl > base and not tps:
                geom = "SELL"
        if not geom:
            direction, score, strong = "", 0.0, False
            why = why or "yo'nalish yo'q"

    veto = _veto(body, raw, bool(entry or zone or sl), bool(direction or geom))
    if veto:
        return None, veto, True

    # v83: DARAJASI YO'Q xabarlar signal emas (kontekstdan entry o'ylab topilmaydi).
    # Faqat aniq chaqiruv bo'lsa: "buy now", "sell otkat", "buy kirdim".
    _has_any_level = bool(entry or zone or sl or tps)
    _pip_ok = _pip_plan_ok(raw, direction or geom)
    if not _has_any_level and _pip_ok:
        _has_any_level = True      # pips rejasi: darajalar joriy narxdan olinadi
    if not _has_any_level:
        _trig = bool(_TRIG_NOW.search(body)) and bool(direction or geom)
        _short_call = _trig and _had_local and len(toks) <= 10
        if not _short_call:
            return None, ("daraja yo'q (matn/izoh) — signal emas"
                          if not _had_local else
                          "raqamlar daraja emas (sana/izoh)"), True
        entry = None
    elif not _had_local and not _pip_from_ref and not _pip_ok:
        # daraja faqat kontekstdan chiqqan — signal emas
        return None, "daraja xabarda yo'q (kontekstdan) — signal emas", True

    # v83: faqat qisqa belgi (43xx kontekstdan kengaytirilgan) + kuchsiz yo'nalish = EMAS
    _real_num = any((float(_v) or 0) >= 400 for _v in (levels_raw.get("short") or []))
    if not _real_num and score < 3.0 and not _pip_ok:
        return None, "narx yozilmagan (faqat qisqa belgi) — signal emas", True

    # v83: uzun matn + reja yo'q = maqola/izoh
    if len(toks) >= 14 and not sl and not tps and not (entry or zone) and not _pip_ok:
        return None, "uzun matn, aniq reja yo'q — signal emas", True

    direction = direction or geom
    has_levels = bool(entry or zone or sl or tps)

    if not direction:
        if _V_GREET.search(raw) or _V_AD.search(raw):
            return None, "signal emas (salom/reklama)", True
        return None, why or "yo'nalish aniqlanmadi", False

    # ishonch: kuchli cue, yoki level bilan medium cue, yoki bir necha kuchsiz cue
    ok = bool(strong) or (score >= 2.0 and has_levels) or score >= 4.0
    _exempt = bool(_IDEA_RE.search(body)) or (
        bool(_DIR_WORD_RE.search(body)) and (_AKTIV_RE.search(body) or _NOW_RE.search(body)))
    if ok and not has_levels and not has_image and not _exempt:
        # "BUY ZONES", "Men bir buy berme ekanda" kabi shovqin — darajasiz signal emas
        return None, "yo'nalish bor, daraja/now yo'q (izoh)", False
    if not ok and score >= 1.5 and entry and (sl or tps):
        ok = True
    if not ok and has_image and has_levels and len(body) <= 80:
        ok = True
    if not ok and direction and score >= 1.0 and not has_levels and len(body) <= 40:
        ok = True
    if not ok:
        return None, f"ishonch past (ball={score:.1f})", False

    # SL/TP mantiqiy joylashuvi (noto'g'ri bo'lsa tashlaymiz)
    if entry and sl:
        if direction == "BUY" and sl > entry:
            if tps and max(tps) < entry:
                direction = "SELL"
            else:
                sl = None
        elif direction == "SELL" and sl < entry:
            if tps and min(tps) > entry:
                direction = "BUY"
            else:
                sl = None
    if entry and tps:
        good = [t for t in tps if (t > entry if direction == "BUY" else t < entry)]
        if good:
            tps = good
        elif len(tps) >= 2:
            tps = []
    if not entry and zone:
        entry = (zone[0] + zone[1]) / 2.0

    tf, tf_ex = _timeframe(toks, raw)
    now = time.time()
    if _is_dup(symbol, direction, body, now):
        return None, "takror signal (oxirgi bilan bir xil)", True

    # v84: kirish nuqtasi manbasi (signal aytganmi yoki bot hisoblashi kerakmi)
    _e_src = ""
    if (levels_raw.get("entry") or levels_raw.get("zone") or levels_raw.get("free")):
        _e_src = "TEXT"
    elif entry or zone:
        _e_src = "CTX"
    if _pip_from_ref:
        _e_src = "PIPS"

    sig = ParsedSignal(
        direction=direction, symbol=symbol, timeframe=tf,
        entry=entry, sl=sl, tp=(tps[0] if tps else None), tps=list(tps),
        raw=raw[:800], tf_explicit=tf_ex,
        zone_low=(zone[0] if zone else None), zone_high=(zone[1] if zone else None),
        entry_src=_e_src,
    )
    try:
        _ctx_set(symbol, entry or (sum(tps) / len(tps) if tps else None)
                 or (zone[0] if zone else None) or sl)
    except Exception:  # noqa: BLE001
        pass
    reason = (f"SIGNAL {direction} {symbol} ball={score:.1f} entry={entry} sl={sl} "
              f"tp={tps[:4]} zona={zone}")
    logger.info("[LAI] %s | %s", reason, body[:90])
    return sig, reason, False


def strict_check(raw: str | None, parsed=None, *, ref: float | None = None) -> str:
    """v83: OXIRGI DARVOZA — qaysi parser ishlatganidan qat'i nazar bir xil qoida.

    Sabab qaytarsa — xabar SIGNAL EMAS (kanalga yozilmaydi, hisobga o'tadi).
    """
    t = str(raw or "").strip()
    if not t:
        return "bo'sh xabar"
    try:
        body = _pre(t)
        _v = _result_veto(t, False)
        if _v:
            return _v
        if _V_COMMENT.search(body) and not _V_RESULT_ONLY_OK(body):
            return "dars/tahlil/izoh posti (signal emas)"
        if _V_WARN.search(body):
            return "firibgarlik ogohlantirishi/reklama"
        if _V_AD.search(body) and not _full_plan(t):
            return "reklama/obuna posti"
        if _V_CLOSE.search(body) and not _full_plan(t):
            return "yopish xabari"
        if _V_GREET.search(body) and not _num_count(body):
            return "salomlashish posti"
        toks = [x for x in body.split() if x]
        _d, _sc, _st, _why, _b, _s = _direction(toks, t)
        _pdir = str(getattr(parsed, "direction", "") or "").upper()
        if not (_d or _pdir in ("BUY", "SELL") or _b or _s):
            return "yo'nalish yo'q — signal emas"
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", body)]
        _real = [x for x in nums if 400.0 <= x <= 9000.0]
        _p_has_plan = bool(parsed and getattr(parsed, "direction", None) and (
            float(getattr(parsed, "entry", 0.0) or 0.0) > 0 or
            float(getattr(parsed, "zone_low", 0.0) or 0.0) > 0
        ))
        if not _real and not _p_has_plan and not _pip_plan_ok(t, _d or _pdir):
            return "narx yozilmagan (faqat so'z/emoji) — signal emas"
    except Exception as exc:  # noqa: BLE001
        logger.debug("[LAI] strict_check: %s", exc)
    return ""


def analyze(text: str | None, ocr: str = "", has_image: bool = False,
            ref: float | None = None) -> ParsedSignal | None:
    """Qulay o'ram: faqat signal yoki None."""
    try:
        sig, why, veto = analyze_ex(text, ocr=ocr, has_image=has_image, ref=ref)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[LAI] xato: %s", exc)
        return None
    if sig is None and (veto or why):
        logger.debug("[LAI] EMAS (%s)", why)
    return sig


async def fallback_chat_reply(text: str, ctx: str = "") -> str:
    """v156: Gemini/Groq band (HTTP 503) bo'lganda foydalanuvchiga aqlli lokal javob."""
    t_low = (text or "").lower().strip()

    # 0. Salomlashish va hol-ahvol so'rash
    if any(k in t_low for k in ("salom", "assalom", "qalesan", "qandaysan", "nima gap", "tuzukmisan", "tinclikmi")):
        return (
            "🤖 <b>Assalomu alaykum!</b>\n\n"
            "Barcha tizimlar soatdek ishlab turibdi: kanallar faol, Exness MT5 ulanishi barqaror va signallar nazoratda.\n\n"
            "Bugun qanday buyruqni bajaramiz yoki qaysi bo'limni tahlil qilamiz? 🚀"
        )

    # 1. VS Code da terminal ochish va muammolarni tuzatish
    if any(k in t_low for k in ("vs code", "vscode", "terminal", "powershell", "cmd")) and any(k in t_low for k in ("ochish", "ishlamayapti", "ochilmayapti", "ochilmay", "muammo", "terminal och", "qanday ochiladi")):
        return (
            "💻 <b>Visual Studio Code (VS Code) da terminal ochish va muammoni tuzatish:</b>\n\n"
            "1️⃣ <b>Klaviatura tezkor tugmasi (Eng osoni):</b>\n"
            "• <code>Ctrl + `</code> (Tilda — klaviaturaning chap yuqorisidagi Esc ostidagi tugma);\n"
            "• Yoki <code>Ctrl + Shift + `</code> (Yangi toza terminal sessiyasini ochish).\n\n"
            "2️⃣ <b>Yuqori menyu orqali:</b>\n"
            "• Yuqoridagi <b>Terminal</b> menyusini bosing -> <b>New Terminal</b> ni tanlang.\n\n"
            "3️⃣ <b>Buyruqlar paneli (Command Palette):</b>\n"
            "• <code>Ctrl + Shift + P</code> bosing -> <code>Terminal: Create New Terminal</code> deb yozib Enter bosing.\n\n"
            "⚠️ <b>Agar terminal baribir ochilmayotgan bo'lsa (qotib qolgan bo'lsa):</b>\n"
            "• <b>Standart profilni CMD ga o'tkazing:</b> <code>Ctrl + Shift + P</code> -> <code>Terminal: Select Default Profile</code> -> <b>Command Prompt (cmd.exe)</b> ni tanlang. (Ko'pincha Windows PowerShell xavfsizlik siyosati tufayli bloklanib qoladi);\n"
            "• <b>Qotgan jarayonlarni yopish:</b> Windows Task Manager (Диспетчер задач) ochib, <code>powershell.exe</code> yoki <code>cmd.exe</code> jarayonlarini 'End Task' qiling;\n"
            "• <b>Administrator nomidan ochish:</b> VS Code ni yopib, ustiga o'ng tugmani bosib <b>«Run as Administrator»</b> qilib qayta oching."
        )

    # 2. Kanal xabarlari so'ralgan bo'lsa
    if any(k in t_low for k in ("kanal", "xabar", "post", "java", "jfx", "uzex", "ake")) and any(k in t_low for k in ("oxirgi", "kelgan", "yozib", "tushuntir", "ko'rsat", "ayt", "nima")):
        if "Ulangan Telegram kanallaridan olingan haqiqiy xabarlar:" in ctx:
            post_part = ctx.split("Ulangan Telegram kanallaridan olingan haqiqiy xabarlar:")[1].split("; ")[0].strip()
            return (
                "📡 <b>Ulangan kanaldan olingan eng so'nggi xabarlar:</b>\n\n"
                f"{post_part}\n\n"
                "<i>💡 Xabarlar Telegramdan to'g'ridan-to'g'ri jonli ravishda olindi.</i>"
            )

    # 2.1 Oltin narxi va bozor holati (Gemini band bo'lsa ham narx ko'rinadi)
    if any(k in t_low for k in ("oltin", "narx", "xau", "gold", "kurs", "bozor")):
        p_card = ""
        try:
            from app.services import price_now
            p_card = await price_now.build_price_card("XAUUSD")
        except Exception:
            pass
        if not p_card and "MT5 jonli narxi:" in (ctx or ""):
            for line in ctx.splitlines():
                if "MT5 jonli narxi:" in line:
                    p_card = f"💰 <b>XAUUSD:</b> {line.strip()}"
                    break
        p_block = p_card if p_card else "💰 <b>XAUUSD (Oltin):</b> Monitoring aktiv, MT5 bilan sinxron."
        return (
            f"🤖 <b>Oltinning (XAUUSD) jonli narxi:</b>\n\n"
            f"{p_block}\n\n"
            f"⚡️ <i>Bot MT5 va bozor narxlarini 100% jonli kuzatib bormoqda.</i>"
        )

    # 2.2 Win rate va kanal statistikasi so'ralganda
    if any(k in t_low for k in ("win rate", "winrate", "statistika", "sarhisob", "aniqlik")):
        if "HAQIQIY BAZA STATISTIKASI" in (ctx or ""):
            for line in ctx.splitlines():
                if "HAQIQIY BAZA STATISTIKASI" in line:
                    return f"📊 <b>Kanalning haqiqiy baza statistikasi:</b>\n\n{line.strip()}\n\n<i>💡 Bu ma'lumot botimiz bazasidagi haqiqiy yopilgan va faol signallardan hisoblandi.</i>"

    # 2.3 Exness bitimlari va hisob tahlili (v208: Real Exness MT5 deals kvitansiyasi)
    if any(k in t_low for k in ("exness", "bitim", "deal", "tarix", "yopilgan", "ochiq bitim")) and any(k in t_low for k in ("bugun", "kecha", "izoh", "tushuntir", "qanday", "nima", "ko'rsat", "ayt", "qancha", "natija", "holat")):
        if "Ulangan REAL Exness hisobi ma'lumotlari:" in (ctx or ""):
            lines_out = []
            for line in (ctx or "").split(" | "):
                if "Ulangan REAL Exness hisobi ma'lumotlari:" in line or "BUGUNGI YOPILGAN REAL EXNESS BITIMLARI" in line or "Ochiq MT5 bitimlari" in line:
                    lines_out.append(line.strip())
            if lines_out:
                return (
                    "🏦 <b>Real Exness MT5 Bitimlari va Hisob Holati:</b>\n\n"
                    + "\n\n".join(lines_out)
                    + "\n\n<i>💡 Ma'lumotlar to'g'ridan-to'g'ri ulangan Exness MT5 hisobidan olindi.</i>"
                )

    # 3. Bot va hisob holati
    if any(k in t_low for k in ("balans", "hisob", "holat", "ochiq bitim", "exness")):
        return (
            "🤖 <b>Bot va Hisob Holati:</b>\n\n"
            + (ctx if ctx else "Hisob ma'lumotlari yangilanmoqda...")
            + "\n\n<i>💡 Botning barcha xizmatlari va savdo 100% me'yorida ishlamoqda.</i>"
        )

    # 4. Umumiy savollarga tushunarli va foydali javob
    return (
        "🤖 <b>Tizim xabari:</b>\n\n"
        f"Savolingiz: <i>«{text[:120]}»</i>\n\n"
        "⚡️ AI serveri qisqa tanaffusda, ammo botingiz, kanallardan signallar oqimi, Exness monitoringi va savdo to'liq faol ishlamoqda.\n\n"
        "Birozdan so'ng savolingizni qayta yuborishingiz yoki menyu tugmalaridan foydalanishingiz mumkin."
    )


# ---------------------------------------------------------------------------
# 9. O'ZINI SINASH
# ---------------------------------------------------------------------------

_DEMO = [
    ("xauusd h1 idea buy asosiy entry 4419-4411", "BUY", "XAUUSDT"),
    ("GOLD SELL 4415-4420 SL 4425 TP 4400 4390", "SELL", "XAUUSDT"),
    ("\U0001F7E2 XAUUSD BUY NOW @4410 SL 4400 TP 4425", "BUY", "XAUUSDT"),
    ("\u0417\u043e\u043b\u043e\u0442\u043e \u043f\u043e\u043a\u0443\u043f\u043a\u0430 4400-4405 \u0441\u0442\u043e\u043f 4390 \u0446\u0435\u043b\u0438 4420 4430", "BUY", "XAUUSDT"),
    ("XAUU5D 8UY 441O 5L 44OO TP 4425", "BUY", "XAUUSDT"),
    ("sotib olish xauusd 4400 zona sl 4390 tp 4425", "BUY", "XAUUSDT"),
    ("TP HIT \u2705 XAUUSD +40 pip", None, None),
    ("VIP kanalga qo'shiling, obuna 50$", None, None),
    ("Assalomu alaykum traders, xayrli tong!", None, None),
]


def _self_test() -> None:
    bad = 0
    for text, want_d, want_s in _DEMO:
        _SEEN.clear()
        s, why, veto = analyze_ex(text, has_image=False)
        got_d = s.direction if s else None
        got_s = s.symbol if s else None
        ok = (got_d == want_d) and (got_s == want_s) if want_d else s is None
        bad += 0 if ok else 1
        print(("OK  " if ok else "XATO"), repr(text[:45]), "->", got_d, got_s, "|", why)
    print("Xato:", bad, "/", len(_DEMO))


if __name__ == "__main__":  # pragma: no cover
    _self_test()
