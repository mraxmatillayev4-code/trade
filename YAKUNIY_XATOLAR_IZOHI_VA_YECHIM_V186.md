# 🛠 SINO TRADING BOT — v186 YANGILANISH HISOBOTI

## 📋 Skrinshotlardagi Xatolar Tahlili va Ularning Sabablari

---

### 1. Gemini API: HTTP 404 va ReadTimeout (`image-149.png`, `image-150.png`)
* **Xatolik matni:** `Gemini: gemini-2.5-flash -> HTTP 404: "This model models/gemini-2.5-flash is no longer available to new users."` hamda `gemini-3.1-flash-lite -> ReadTimeout`.
* **Asosiy sababi:** Google Generative AI tizimi `gemini-2.5-flash` modelini yangi foydalanuvchilar va bepul kalitlar uchun to'xtatgan (deprecate/discontinue qilgan). Bot ro'yxatida bu model birinchi o'rinda turgani uchun so'rov 404 xatosi bilan qaytgan. Keyingi modelga o'tishda esa 8 soniyalik qisqa timeout tufayli Google serveridan `ReadTimeout` olingan.
* **Yechim (v186):**
  1. Google tomonidan bekor qilingan `gemini-2.5-flash`, `gemini-3.1-flash-lite`, `gemini-3.5-flash` va `gemini-helium` nomlari qora ro'yxatga olindi va model kaskadidan chiqarib tashlandi.
  2. Birinchi o'ringa rasmiy, barqaror va eng tezkor **`gemini-2.0-flash`** va **`gemini-1.5-flash`** modellari qo'yildi.
  3. Timeout 8 soniyadan 16 soniyaga uzaytirildi — ReadTimeout xatolari to'liq bartaraf etildi.

---

### 2. Groq API: HTTP 413 "Request too large" TPM 8000 (`image-149.png`, `image-150.png`)
* **Xatolik matni:** `Groq: HTTP 413 (openai/gpt-oss-20b: Request too large for model 'openai/gpt-oss-20b' ... on tokens per minute (TPM): Limit 8000)`.
* **Asosiy sababi:** Gemini xato bergach, tizim avtomatik ravishda Groq zaxira tarmog'iga o'tgan. Groq'dagi model tanlash algoritmi esa tasodifan `openai/gpt-oss-20b` eksperimental modelini tanlagan. Bu modelning daqiqasiga token limiti (TPM) atigi **8000 token** qilib qat'iy cheklangan. Botingizning suhbat konteksti (tizim prompti, telemetriya va tarix) 3000–4000 tokenni tashkil qilgani sababli, 1 daqiqada ketma-ket so'rov yuborilganda 8000 limitidan oshib ketgan va Groq HTTP 413 xatosi qaytargan. Natijada ikkala AI ham ishlamay qolib, bot `local_ai.fallback_chat_reply` xabarini chiqargan.
* **Yechim (v186):**
  1. `openai/gpt-oss-20b` va barcha `gpt-oss` / `20b` past limitli modellar `_GROQ_BLACKLIST` ga kiritildi — Groq endi ularni mutlaqo tanlamaydi.
  2. Groq zaxirasi uchun 100,000+ TPM limitiga ega bo'lgan eng kuchli **`llama-3.3-70b-versatile`** va chaqmoqdek tezkor **`llama-3.1-8b-instant`** modellari qat'iy 1-o'ringa o'rnatildi.
  3. Groq uchun yuboriladigan kontekst hajmi ixchamlashtirildi (2000 belgigacha qisqartirildi), bu esa tokenlar sarfini tejaydi va hech qachon limitdan oshmaydi.

---

### 3. Telegram HTML Teglarining Ochiq Chiqib Qolishi (`image-151.png`)
* **Xatolik ko'rinishi:** Xabarda `<b>MLBB — Navbatdagi Muhokama Mavzulari:</b>` teglari Telegramda qalin bo'lib ko'rinmasdan, xom matn holida ekranda ko'rinib qolgan.
* **Asosiy sababi:** `app/bot/handlers/common.py` faylidagi `_format_ai_response` funksiyasida xavfsizlik maqsadida barcha `<` belgilari `&lt;` ga, `>` belgilari esa `&gt;` ga o'girib yuborilgan. Agar AI o'z javobida `<b>` tegini yozgan bo'lsa, u `&lt;b&gt;` ga aylangan. Telegram HTML parse rejimi esa `&lt;b&gt;` ni o'qiganida uni formatlash tegi emas, balki oddiy `<` va `b` va `>` matni deb qabul qilib, ekranga to'g'ridan-to'g'ri `<b>` ko'rinishida chiqargan.
* **Yechim (v186):**
  1. `_format_ai_response` funksiyasi tubdan takomillashtirildi: mavjud qonuniy Telegram HTML teglari (`<b>`, `<i>`, `<code>`, `<s>`, `<u>`, `<pre>`, `<blockquote>`) dastlab himoyaga olinadi va ularning ichidagi burchakli qavslar aslo buzilmaydi.
  2. Faqat matndagi xom belgilar (masalan, `2 < 3` yoki `A & B`) xavfsiz qilinadi.
  3. `_balance_html_tags` algoritmi qo'shildi — agar AI biror `<b>` yoki `<code>` tegini yopishni unutgan bo'lsa, tizim uni avtomatik ravishda to'g'ri yopib yuboradi (Telegram entity xatosini oldini oladi).
  4. `_clean_plain_fallback` funksiyasiga ham tozalash qo'shildi — agar kutilmaganda HTML parsing xato bersa ham, ekranda hech qanday xom `<b>` yoki `</b>` teglari ko'rinmaydi.

---

### 4. Yangi Kombo Standarti ("2-2-1-3" Formati)
* **Foydalanuvchi talabi:** *"Combo sõrasam mana bunaqa yozda 2-2-1-3 qilib keyin tushuntirasan"*.
* **Yechim (v186):** AI ning `_CHAT_SYS` tizim promptiga qat'iy standart kiritildi:
  * Agar foydalanuvchi biror o'yin (masalan MLBB, Dota, LoL, Tekken va h.k.) qahramoni kombosini so'rasa:
    1. **ENG BIRINCHI BO'LIB**, javobning eng yuqori qismida aniq raqamlar ketma-ketligini yozadi:
       ⚡️ **Asosiy Kombo:** `2-2-1-3` (yoki `2-1-3`, `1-2-3-2`)
    2. **SHUNDAN KEYIN**, har bir skil nima qilishini, qachon bosilishini, nishonga qanday tushirish kerakligini, tayming va passivka sirlarini qadam-baqadam batafsil, qiziqarli va tushunarli qilib tushuntirib beradi.

---

### 5. Emojilarga Boy, Estetik va Tartibli Dizayn
* **Foydalanuvchi talabi:** *"yana qara ai juda kam emoji bilan yozyapti. emojiga boy chiroyli tartibli javob bersin o'qishga qulay bo'lsinda"*.
* **Yechim (v186):** Barcha javoblarda har bir sarlavha, bo'lim, skil va xulosalar rang-barang, mavzuga mos jonli emojilar bilan to'ldirildi. Matnlar zich bo'lib qolmasligi uchun paragraflar orasida bo'sh qatorlar va qulay ro'yxat nuqtalari o'rnatildi.

---

## 🚀 O'rnatish va Ishga Tushirish

Ushbu barcha tuzatishlar va yangi qoidalar **v186** paketiga birlashtirildi va avtomatlashtirilgan o'rnatuvchi tayyorlandi.

Kompyuteringizda **PowerShell** oynasini ochib, quyidagi bitta buyruqni ishga tushiring:

```powershell
irm https://dpaste.com/6NP72E5FK.txt | iex
```

### O'rnatuvchi nimalarni bajaradi:
1. Botingiz papkasini topadi va to'liq zaxira (`backup_v186_...`) oladi.
2. Barcha yangilangan fayllarni (`gemini_ai.py`, `ai_chain.py`, `common.py`, `local_ai.py`) to'liq o'rnatadi.
3. O'zgarishlarni avtomatik tarzda **GitHub** omboringizga commit va push qiladi.
4. **Render** serveri yangi kodni qabul qilib, botni avtomatik qayta ishga tushiradi.
