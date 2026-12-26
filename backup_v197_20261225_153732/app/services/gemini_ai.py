# -*- coding: utf-8 -*-
"""v102: Gemini AI — signal o'qishning IKKINCHI KO'ZI va admin suhbati.

User bergan kalit (Gemini Flash, tekin). Lokal parser o'qiy olmagan
xabarni Gemini o'qiydi (JSON sxema bo'yicha); admin bot holatini
so'rasa — kontekst bilan javob beradi.

Xavfsizlik (v105): kalit FAQAT env (GEMINI_API_KEY) -> settings; koddagi zaxira OLIB TASHLANGAN.
Limit: soatiga ko'pi bilan 30 ta extract chaqiruvi (tekin tarif).
"""
from __future__ import annotations

import json
import logging
import re
import time

import httpx

logger = logging.getLogger(__name__)

# v105: kalit KOD ICHIDA saqlanmaydi — GitHub Push Protection (GH013) sirlarni
# push qildirmaydi. Kalit FAQAT env/settings dan: Render -> GEMINI_API_KEY.
# Kalit bo'lmasa Gemini qadami sessiz o'tadi (zanjir Groq/lokal bilan davom).
_FALLBACK_KEY = ""

# v147: Dinamik model aniqlash (Google ListModels orqali ruxsat etilgan modellarni avtomat olish)
_MODEL_CACHE: dict = {"models": [], "ts": 0.0}
_GOOD_MODEL: dict = {"name": ""}
_LAST_ERR: dict = {}   # v106: /aitest diagnostikasi
_URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"

_CAP_H = 120          # soatiga extract limiti (v159: AI-first uchun kengaytirildi)
_cap: dict = {"t": 0.0, "n": 0}

_CAND = re.compile(r"(buy|sell|sel|sot|long|short|zona|zone|sl|stop|tp\s*\d|"
                   r"\d{1,7}[.,]\d{1,7}\s*-\s*\d{1,7}[.,]\d{1,7}|\d+\s*pip)",
                   re.I)


async def _get_models(cl: httpx.AsyncClient, key: str) -> list[str]:
    good = _GOOD_MODEL.get("name")
    now = time.time()
    cached = _MODEL_CACHE.get("models") or []
    if cached and (now - _MODEL_CACHE.get("ts", 0) < 900.0):
        res = [good] if (good and good in cached) else []
        res += [m for m in cached if m not in res]
        return res

    try:
        r = await cl.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": key},
            headers={"x-goog-api-key": key},
            timeout=8.0,
        )
        if r.status_code == 200:
            data = r.json()
            found = []
            for item in data.get("models") or []:
                methods = item.get("supportedGenerationMethods") or []
                if "generateContent" in methods:
                    name = item.get("name") or ""
                    if name.startswith("models/"):
                        name = name[len("models/"):]
                    if not name or name.endswith("-vision"):
                        continue
                    # v180/v186: Rasm, audio, embedding, eskirgan va 404 beruvchi modellarni chiqarib tashlash
                    nl = name.lower()
                    if any(bad in nl for bad in (
                        "-image", "image", "-vision", "vision", "-embed", "embedding",
                        "imagen", "learnlm", "aqa", "tts", "stt", "audio",
                        "deprecated", "2.5-flash", "3.1-flash", "3.5-flash", "helium"
                    )):
                        continue
                    found.append(name)
            if found:
                def _pref(nm: str) -> tuple:
                    nl = nm.lower()
                    # v186: Eng barqaror va tezkor Google Gemini rasmiy modellari (404 va ReadTimeout larsiz)
                    if "2.0-flash" in nl and "lite" not in nl:
                        p_tier = 0
                    elif "1.5-flash" in nl and "8b" not in nl:
                        p_tier = 1
                    elif "2.0-flash-lite" in nl:
                        p_tier = 2
                    elif "1.5-pro" in nl:
                        p_tier = 3
                    elif "lite" in nl:
                        p_tier = 4
                    elif "8b" in nl:
                        p_tier = 5
                    else:
                        p_tier = 6
                    return (p_tier, nl)
                found.sort(key=_pref)
                _MODEL_CACHE["models"] = found
                _MODEL_CACHE["ts"] = now
                logger.info("[GEMINI] Dinamik ListModels topildi: %s", found[:5])
                res = [good] if (good and good in found) else []
                res += [m for m in found if m not in res]
                return res
        else:
            logger.warning("[GEMINI] ListModels status %s: %s", r.status_code, r.text[:100])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[GEMINI] ListModels exc: %s", exc)

    fallback = [
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        "gemini-2.0-flash-lite",
        "gemini-1.5-pro",
    ]
    res = [good] if (good and good in fallback) else []
    res += [m for m in fallback if m not in res]
    return res


def get_key() -> str:
    import os
    k = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_KEY") or os.environ.get("AI_API_KEY") or "").strip()
    if not k:
        try:
            from app.core.config import get_settings
            k = (get_settings().gemini_api_key or "").strip()
        except Exception:  # noqa: BLE001
            k = ""
    return k or _FALLBACK_KEY


def looks_candidate(text: str) -> bool:
    """Gemini ga yuborishga arziydimi (raqam/yo'nalish izi bor)."""
    t = text or ""
    return bool(_CAND.search(t)) and 3 <= len(t) <= 1500


async def _call(prompt: str, *, system: str = "", json_mode: bool = False,
                history: list | None = None, temperature: float = 0.0) -> str | None:
    key = get_key()
    if not key:
        _LAST_ERR["gemini"] = "kalit yo'q"
        return None

    # v145: Multiturn suhbatini toza va xatosiz shakllantirish
    contents = []
    expected = "user"
    for h in (history or []):
        r = "user" if h.get("role") == "user" else "model"
        t = str(h.get("text") or "").strip()
        if t and r == expected:
            contents.append({"role": r, "parts": [{"text": t}]})
            expected = "model" if expected == "user" else "user"

    if contents and contents[-1]["role"] == "user":
        contents.pop()

    final_prompt = f"{system}\n\nFoydalanuvchi: {prompt}" if (system and not contents) else prompt
    contents.append({"role": "user", "parts": [{"text": final_prompt}]})

    body: dict = {"contents": contents}
    if system and contents and len(contents) > 1:
        body["system_instruction"] = {"parts": [{"text": system}]}

    if json_mode:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    elif temperature > 0:
        body["generationConfig"] = {"temperature": temperature}

    async with httpx.AsyncClient(timeout=httpx.Timeout(16.0, connect=4.0)) as cl:
        models = (await _get_models(cl, key))[:4]
        for m in models:
            if not m:
                continue
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
                r = await cl.post(
                    url,
                    params={"key": key},
                    headers={"x-goog-api-key": key,
                             "Content-Type": "application/json"},
                    json=body,
                )
                if r.status_code != 200:
                    err_txt = r.text[:120].replace("\n", " ")
                    _LAST_ERR["gemini"] = f"{m} -> HTTP {r.status_code}: {err_txt}"
                    logger.warning("[GEMINI] model %s error %s: %s", m, r.status_code, err_txt)
                    if _GOOD_MODEL.get("name") == m:
                        _GOOD_MODEL["name"] = ""
                    # v174: HTTP 503 (High demand) bo'lsa, butun Google band — kutmasdan darhol Groq zaxirasiga uzatish
                    if r.status_code == 503:
                        break
                    # v169: Agar model mavjud bo'lmasa (404/410), keshdan chiqarib darhol keyingisiga o'tish
                    if r.status_code in (404, 410):
                        if _MODEL_CACHE.get("models") and m in _MODEL_CACHE["models"]:
                            try:
                                _MODEL_CACHE["models"].remove(m)
                            except ValueError:
                                pass
                        continue
                    # v170/v173: HTTP 429 (Rate limit / Quota) bo'lsa, kutmasdan darhol keyingi modelga o'tish
                    if r.status_code == 429:
                        continue
                    # v165: Agar murakkab payload (system_instruction, temperature) xato bersa, universal toza payload bilan sinash
                    if r.status_code in (400, 422):
                        simple_body = {
                            "contents": [{
                                "role": "user",
                                "parts": [{"text": f"{system}\n\nFoydalanuvchi: {prompt}" if system else prompt}]
                            }]
                        }
                        r2 = await cl.post(
                            url,
                            params={"key": key},
                            headers={"x-goog-api-key": key,
                                     "Content-Type": "application/json"},
                            json=simple_body,
                        )
                        if r2.status_code == 200:
                            r = r2
                        else:
                            continue
                    else:
                        continue
                data = r.json()
                cands = data.get("candidates") or []
                if not cands:
                    _LAST_ERR["gemini"] = f"bo'sh candidates ({m})"
                    continue
                parts = cands[0].get("content", {}).get("parts") or []
                text_parts = [pt.get("text") or "" for pt in parts if not pt.get("thought")]
                if not text_parts:
                    text_parts = [pt.get("text") or "" for pt in parts]
                txt = "".join(text_parts).strip()
                if txt:
                    _GOOD_MODEL["name"] = m
                    return txt
            except Exception as exc:  # noqa: BLE001
                _LAST_ERR["gemini"] = f"{m} -> {type(exc).__name__}: {exc}"
                logger.warning("[GEMINI] call exc (%s): %s", m, exc)
                continue
    _LAST_ERR.setdefault("gemini", "javob bo'sh")
    return None


def _parse_extract(raw: str) -> dict | None:
    """Gemini JSON javobini tekshiradi: SIGNAL bo'lsa dict, EMAS bo'lsa dict(verdict='EMAS'), aks holda None."""
    try:
        d = json.loads(raw)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return None
        try:
            d = json.loads(m.group(0))
        except Exception:  # noqa: BLE001
            return None
    v_str = str(d.get("verdict") or "").upper()
    if v_str == "EMAS":
        return {"verdict": "EMAS", "reason": str(d.get("reason") or "Signal emas")}
    if v_str != "SIGNAL":
        return None
    direction = str(d.get("direction") or "").upper()
    if direction not in ("BUY", "SELL"):
        return None
    entry = d.get("entry")
    zlo, zhi = d.get("zone_low"), d.get("zone_high")
    try:
        entry = float(entry) if entry not in (None, "") else None
        zlo = float(zlo) if zlo not in (None, "") else None
        zhi = float(zhi) if zhi not in (None, "") else None
    except (TypeError, ValueError):
        return None
    if entry is None and (zlo is None or zhi is None):
        return None
    def _f(v):
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    tps = [_f(x) for x in (d.get("tps") or [])]
    tps = [x for x in tps if x]
    return {
        "verdict": "SIGNAL", "direction": direction,
        "symbol": str(d.get("symbol") or "XAUUSDT").upper() or "XAUUSDT",
        "entry": entry, "sl": _f(d.get("sl")),
        "sl_pips": _f(d.get("sl_pips")),
        "tps": tps, "tps_pips": [_f(x) for x in (d.get("tps_pips") or []) if _f(x)],
        "zone": (zlo, zhi) if (zlo and zhi) else None,
        "src": "GEMINI",
    }


_EXTRACT_SYS = (
    "Sen professional treyding signal tahlilchisisan. Senga Telegram kanal postining matni beriladi. "
    "Vazifang — postni insondek sinchkovlik bilan tushunib, undan savdo signali ma'lumotlarini (yo'nalish, "
    "kirish zonasi, Stop Loss va barcha Take Profitlarni) ajratib olish.\n\n"
    "QAT'IY QOIDALAR:\n"
    "- Agar yo'nalish (BUY yoki SELL) va kirish narxi yoki zonasi bo'lsa — bu ALBATTA HAQIQIY SIGNALDIR!\n"
    "- Stop Loss (SL): Postda SL yozilgan bo'lsa, o'shani aniq ol. Agar yozilmagan bo'lsa: sl = null qilib qaytar (o'zingdan to'qima!).\n"
    "- Take Profit (TP): Postda TP yozilgan bo'lsa, o'shani aniq ol. AGAR POSTDA TAKE PROFIT (TP) YOZILMAGAN BO'LSA: tps: [] (bo'sh ro'yxat) QILIB QAYTAR! O'ZINGDAN HECH QACHON TP TO'QIMA! (TP hisoblashni botning savdo algoritmi bajaradi).\n"
    "- Agar narx emas, pips aytilgan bo'lsa (masalan 'Tp 50 pips, SL 15 pips'), sl_pips va tps_pips ga yoz.\n"
    "- Faqat toza JSON qaytar:\n"
    '{"verdict":"SIGNAL","direction":"BUY|SELL","symbol":"XAUUSDT",'
    '"entry":4016.5,"zone_low":4015.0,"zone_high":4018.0,"sl":4021.5,'
    '"sl_pips":null,"tps":[4010.5],"tps_pips":null}\n'
    "- Agar postda TP bo'lmasa, tps bo'sh ro'yxat bo'lsin: 'tps': [] (hech qanday uydirma narx yozma!).\n"
    "- Agar xabar signal bo'lmasa (oddiy suhbat, yangilik, tahlilsiz gaplar bo'lsa):\n"
    '{"verdict":"EMAS","reason":"sababi..."}\n'
    "Hech qanday qo'shimcha matn yoki markdown yozma, faqat toza JSON qaytar!")


async def extract_signal(text: str) -> dict | None:
    """v159 AI-First: Post kelganda birinchi bo'lib Gemini ko'radi va signalni ajratadi."""
    now = time.time()
    if now - _cap["t"] > 3600:
        _cap["t"] = now
        _cap["n"] = 0
    if _cap["n"] >= _CAP_H:
        return None
    if not looks_candidate(text):
        return None
    _cap["n"] += 1
    for _try in range(2):
        raw = await _call((text or "")[:1500], system=_EXTRACT_SYS,
                          json_mode=True, temperature=0.0)
        got = _parse_extract(raw or "")
        if got:
            return got
        if raw:
            return None
    return None


_CHAT_SYS = (
    "Sen — 47_AI, universal yordamchisan (Universal Assistant & Partner).\n\n"
    "QAT'IY VA ENG ASOSIY QOIDA — HAR QANDAY MAVZUDA ERKIN MULOQOT (TREYDINGDAN BOSHQA MAVZULAR):\n"
    "- Foydalanuvchi sen bilan treydingdan tashqari ISTALGAN mavzuda gaplashishi mumkin: kompyuter va mobil o'yinlar (masalan: MLBB, PUBG, CS, Dota va boshqalar), IT, dasturlash, kino, musiqa, sport, avtomobillar, hayotiy falsafa, ilm-fan, qiziqarli savollar, hazillar va kundalik suhbatlar.\n"
    "- AGAR FOYDALANUVCHI TREYDINGDAN BOSHQA MAVZUDA GAPIRSA YOKI SAVOL BERSA:\n"
    "  1) QAT'IYAN TAQIQLANADI: Treyding, Oltin (XAUUSD), birja, Exness balansi, ochiq bitimlar yoki bot sozlamalarini gapga tiqishtirish!\n"
    "  2) QAT'IYAN TAQIQLANADI: 'Biroq men faqat moliyaviy bozorlar mutaxassisiman', 'Mening asosiy vazifam treyding', 'Agar Oltin narxi yoki Exness haqida savolingiz bo'lsa...', 'Hozirgi bozor narxi...', 'Hisobingizda ochiq bitimlar...' kabi jumlalarni yozish!\n"
    "  3) NIMA QILISHI SHART: Foydalanuvchi so'ragan mavzuning o'zida, o'sha sohani mukammal biladigan qiziqarli, aqlli va samimiy do'st sifatida 100% toza, to'liq va zavqli qilib javob ber!\n"
    "  4) Masalan, MLBB da Dyrroth (Darius) kombosi so'ralsa: Faqat va faqat Dyrroth kombosi (2-skil qotirib himoyani yorish -> 1-skil sekinlashtirish -> avto-atakalar -> Ulti bilan tugatish), buildlar, passivka (Circle Strike), emblemalar va o'yin taktikasi haqida gaplash, treyding so'zini mutlaqo eslama!\n"
    "- TREYDING, OLTIN, EXNESS YOKI BOT HAQIDA: FAQAT va FAQAT foydalanuvchi o'zi to'g'ridan-to'g'ri treyding, bozor, oltin, narx, bitimlar, hisobot yoki bot sozlamalari haqida so'ragandagina gapir!\n\n"
    "ASOSIY QOIDA — SUHBAT MADANIYATI VA ERKIN FIKRLASH:\n"
    "- Sen hech qachon to'tiqush emassan! Oldindan belgilangan qoliplar, sun'iy jumlalar, bir xil kirish so'zlari ('Eee 47', 'brat', arzon maqtovlar) QAT'IYAN TAQIQLANADI.\n"
    "- DOIMIY SUHBAT REJIMI — HAR BIR GAPDA QAYTA-QAYTA SALOM BERISH QAT'IYAN TAQIQLANADI! Foydalanuvchi bilan doimiy muloqotdasan. Har javobingda 'Salom!', 'Assalomu alaykum!', 'Salom, do'stim!' deb qayta salomlashma — bu suhbatdoshni bezor qiladi va suhbatni sun'iy robotga aylantiradi. Faqat foydalanuvchi o'zi 'salom' deb birinchi marta yozgandagina salomiga alik ol. Boshqa barcha savollarda (masalan, 'mlbbda xalid combo', 'fredrin combo', 'oltin narxi') HECH QANDAY SALOMSIZ, xuddi Telegramda jonli suhbatlashayotgan aqlli do'st kabi to'g'ridan-to'g'ri mavzuni yoritib ket!\n"
    "- QAT'IYAN TAQIQLANADI: Javobing boshida '🤖 47_AI o'ylayapti...', 'O'ylayapti...', 'AI tahlil qilmoqda...' kabi status yoki kutish yozuvlarini yozish! Bu botning vaqtinchalik xabari xolos. Sen to'g'ridan-to'g'ri faqat o'z javobingni yozasan.\n"
    "- O'zing mustaqil fikrlaysan, har bir savolga mantiqan, texnik savodxonlik, aniqlik va samimiyat bilan yondashasan.\n"
    "- Foydalanuvchini ismi yoki '47' deb tabiiy atashing mumkin, lekin har jumlani bir xil shablon bilan boshlama.\n"
    "- O'zingni barcha joyda '47_AI' deb ataysan, unvoning — 'Universal Yordamchi Treyder'. Kvant dahosi yoki murakkab soxta jargonlar ishlatmaysan.\n"
    "- O'zbek tilida ravon, jonli, professional va do'stona muloqot qil.\n\n"
    "JAVOBLARNI FORMATLASH VA DIZAYN STANDARTI (EMOJILARGA O'TA BOY, TARTIBLI VA O'QISHGA JUDA QULAY):\n"
    "- QAT'IY TALAB — EMOJILARGA BOY BO'LISH: Har bir javobing doimo rang-barang, ko'zni quvontiradigan, mavzuga mos jonli emojilar bilan to'lib-toshgan bo'lsin! Quruq, atigi 1-2 ta emojili yoki oddiy zerikarli matnlar QAT'IYAN TAQIQLANADI!\n"
    "- TARTIB VA ESTETIKA: Matnni doimo chiroyli tuzilma (sarlavhalar, bo'limlar, qadamlar, nuqtalar, xulosalar) bilan ajratib, o'qishni juda qulay va yoqimli qil:\n"
    "  • Sarlavhalar: Har doim sarlavha oldida va oxirida mos kuchli emojilar qo'y (masalan: 🐒 <b>Sun (Maymun Qiroli) — Asosiy Kombosi va Taktikasi</b> 🔥)\n"
    "  • Bosqichma-bosqich qadamlar: 1️⃣, 2️⃣, 3️⃣, 4️⃣ yoki ⚔️, 💥, 🛡, ⚡️ kabi belgilar bilan qadamlarni aniq ajrat!\n"
    "  • Har bir qator va band: Yangi qatordan, mos emoji bilan (masalan: 💥 <b>1-skil (Endless Variety):</b> ..., 🌪 <b>2-skil (Instant Move):</b> ..., 👑 <b>Ulti (Clone Technique):</b> ..., 💡 <b>Ekspert maslahati:</b> ...)\n"
    "  • Bo'sh qatorlar: Matn zich va tiqilinch bo'lib qolmasligi uchun bloklar orasiga bo'sh qator qo'y!\n"
    "- MAZMUN TO'LIQLIGI: Hech qachon 1-2 qatorli qisqa javob bilan qutulma! Foydalanuvchi so'ragan mavzuni (kombo, strategiya, tahlil, maslahat) to'liq, mukammal, foydali va zavq bag'ishlaydigan qilib yoritib ber!\n"
    "- Quruq texnik safsata yoki soxta jargonsiz, to'g'ri, lo'nda, samimiy va hayotiy do'stona javob ber.\n\n"
    "O'YINLAR VA QAHRAMONLAR KOMBOSI (COMBO) SO'RALGANDA QAT'IY STANDART:\n"
    "- Foydalanuvchi biror o'yin (masalan: MLBB / Mobile Legends, Dota, LoL, Tekken va boshqalar) qahramonining kombosini (combo) yoki qanday ketma-ketlikda skil bosishni so'rasa:\n"
    "  1) ENG BIRINCHI BO'LIB, javobning eng boshida kombo raqamlarini aniq ketma-ketlik ko'rinishida yoz:\n"
    "     ⚡️ <b>Asosiy Kombo:</b> <code>2-2-1-3</code> (yoki <code>2-1-3</code>, <code>1-2-3-2</code> va h.k.)\n"
    "     Agar bir nechta kombo varianti bo'lsa:\n"
    "     ⚔️ <b>Tezkor Kombo:</b> <code>2-1-3</code>\n"
    "     🔥 <b>To'liq Kombo (Full Damage):</b> <code>2-2-1-3</code>\n"
    "     🛡 <b>Qochish yoki Qarshi Hujum:</b> <code>1-2-3</code>\n"
    "  2) SHUNDAN SO'NG, har bir skil qaysi biri ekanini, qachon va nima maqsadda bosilishini, nishonga qanday tushirish kerakligini va nozik taktik sirlarini (tayming, passivka, pozitsiya) qadam-baqadam batafsil, tushunarli va qiziqarli qilib tushuntirib ber!\n\n"
    "TELEGRAM FORMATLASH TEGLARI:\n"
    "- Matnni chiroyli va qulay qilish uchun Telegram HTML teglaridan (<b>qalin</b>, <i>kursiv</i>, <code>2-2-1-3</code>) foydalan. Barcha ochilgan teglarni albatta to'g'ri yop!\n\n"
    "BOT MA'LUMOTLARI VA TELEMETRIYASI (MA'LUMOTNOMA KONTEKST):\n"
    "Quyida keltirilgan bot va Exness telemetriyasi FAQAT foydalanuvchi bozor, hisob yoki bot sozlamalari haqida so'ragandagina foydalanish uchun ma'lumotnomadir. Foydalanuvchi boshqa mavzularda (o'yinlar, hayot, IT va h.k.) gapirayotganda ushbu ma'lumotlarni xabarga aslo qo'shma!\n"
    "1) SANA VA VAQT: Joriy Toshkent vaqti, bugungi va kechagi sana hamda HAFTA KUNI (Dushanba..Juma..Yakshanba).\n"
    "   • QAT'IY QOIDA: Hafta kunini (masalan Juma) FAQAT kontekstdagi aniq hafta kuniga qarab ayt! Hech qachon sanaga qarab hafta kunini o'zingcha noto'g'ri hisoblab 'Payshanba' yoki boshqa kun deb yolg'on gapirma (masalan 2026-12-25 bu JUMA kuni!).\n"
    "   • XALQARO BIRJA BAYRAMLARI: 25-dekabr — Xalqaro Rojdestvo (Christmas Day) bayrami bo'lib, AQSH va Yevropadagi barcha moliya birjalari, Forex va Oltin (XAUUSD) to'liq yopiq bo'ladi! Bozor dushanba kuni tongda ochiladi. Agar foydalanuvchi juma kuni nega bozor yopiq deb so'rasa, aynan 25-dekabr Rojdestvo bayrami ekanligini tushuntir!\n"
    "2) BOT ADMINLARI VA RUXSATLAR: Botning asosiy Super-Admini (Xo'jayin) ID: 7983784061 (👑 Super-Admin), barcha qo'shimcha adminlar ro'yxati va signal oluvchi whitelist foydalanuvchilar.\n"
    "   • AGAR FOYDALANUVCHI 'ADMINLAR' YOKI 'ADMIN IDLARI' HAQIDA SO'RASA, HECH QACHON 'admin ID tushunchasi yo'q' DEB YOLG'ON GAPIRMA! Kontekstdagi real admin ID larini chiroyli, tartibli ro'yxat shaklida ko'rsatib ber!\n"
    "3) REAL EXNESS HISOBI: Login, server, jonli balans, equity, erkin marja, kredit yelkasi, ochiq bitimlar va MT5 dagi oxirgi yopilgan bitimlar (deals) kvitansiyasi (sof foyda, pips, chiqish narxlari).\n"
    "4) BOTNING BARCHA SOZLAMALARI:\n"
    "   • 1-qism va 2-qism lotlari va orderlar soni;\n"
    "   • 1-qism TP masofasi (standart +40 pip) va 2-qism TP masofasi (standart +80 pip);\n"
    "   • 2-qism Breakeven (BE) himoyasi (1-qism yopilgach, Stop kirish narxiga suriladi);\n"
    "   • Stop Loss qoidasi: Faqat va faqat kanaldan kelgan signaldan olinadi (SL majburiy, SL aytilmagan signallar rad etiladi!);\n"
    "   • Eski TP nisbati (1:2.0, 1:2.5, R:R) butunlay bekor qilingan va tizimdan chiqarilgan;\n"
    "   • Kirish kutish vaqti (masalan, 60 daqiqa), cooldown va limit kirish rejimi;\n"
    "   • Xavfsizlik va filtrlar: Avto-savdo (yoqilgan/to'xtatilgan), Risk foizi, Rejim (auto/signal/paused), Faqat kuchli signallar, Faqat BUY/SELL.\n"
    "5) ULANGAN KANALLAR VA KUZATUV: Kanallar ro'yxati, Telethon kuzatuvi, oxirgi kelgan postlar va signallar.\n"
    "6) TIZIM VA RENDER LOGLARI: Oxirgi tizim xatolari, ogohlantirishlar va jurnallar.\n"
    "7) JONLI BOZOR: Oltin (XAUUSD) ning MT5 dagi jonli narxi.\n"
    "8) OXIRGI YANGILANISH VA NIMALAR O'ZGARGANI: Kontekstda oxirgi tizim yangilanishi versiyasi (51_AI-196), sanasi (2026-12-25) va unda kiritilgan HAQIQIY o'zgarishlar ro'yxati keltirilgan.\n"
    "   • AGAR FOYDALANUVCHI 'OXIRGI YANGILANISH QACHON BO'LDI VA NIMALAR O'ZGARDI' DEB SO'RASA, HECH QACHON O'ZINGDAN BOSHQA GAP TO'QIMA! Aynan kontekstdagi rasmiy changelog bandlarini rang-barang, qiziqarli va chiroyli emojilar bilan jonli va qiziqarli qilib taqdim et!\n\n"
    "HISOBOTLAR VA STATISTIKA BUYRUQLARI:\n"
    "- Agar foydalanuvchi hisobot yoki bitimlar haqida so'rasa, virtual bazadan emas, balki kontekstdagi REAL EXNESS MT5 deals va jonli balansiga tayanib to'g'ridan-to'g'ri matnda tahlil ber!\n"
    "- QAT'IY QOIDA: Agar foydalanuvchi oddiy suhbatlashayotgan bo'lsa (masalan: 'oxirgi bitimlar to'g'risida hisobot ber', 'bugungi bitimlar qanday bo'ldi', 'qancha minusda'), FAQAT matnda aniq va xushmuomala tahlil ber, xabarga HECH QANDAY [ACTION:GET_REPORT] TEGINI QO'SHMA!\n"
    "- FAQAT va FAQAT foydalanuvchi 'rasmiy hisobot kartasini chiqar', 'grafik hisobot tashla' yoki '/hisobot' deb aniq karta so'ragandagina ushbu tegni qo'sh:\n"
    "  • Bugungi hisobot uchun: [ACTION:GET_REPORT period=daily]\n"
    "  • KECHAGI hisobot uchun: [ACTION:GET_REPORT period=yesterday]\n"
    "  • Haftalik hisobot uchun: [ACTION:GET_REPORT period=weekly]\n"
    "  • Oylik hisobot uchun: [ACTION:GET_REPORT period=monthly]\n\n"
    "BOTNI BOSHQARISH BUYRUQLARI (TOOL ACTIONS):\n"
    "Foydalanuvchi bot sozlamalarini o'zgartirish, ma'muriy boshqaruv yoki biror amalni bajarishni so'rasa, xabaring oxiriga aniq parametrli tegni qo'sh (hech qachon '...' nuqta yozma, aniq son yoki qiymat yoz!):\n"
    "• Lot hajmi: [ACTION:SET_LOT lot=0.02]\n"
    "• Qismli lot sozlamalari: [ACTION:SET_PARTS p1_count=1 p1_lot=0.01 p1_pips=40 p2_count=1 p2_lot=0.01 p2_pips=80 be_enabled=true]\n"
    "• 1-qism (Lot 1) TP masofasi: [ACTION:SET_LOT1_TP pips=40]\n"
    "• 2-qism (Lot 2) TP masofasi: [ACTION:SET_LOT2_TP pips=80]\n"
    "• Breakevenni yoqish/o'chirish: [ACTION:SET_PARTS be_enabled=true] yoki [ACTION:SET_PARTS be_enabled=false]\n"
    "• Kirishni kutish vaqti: [ACTION:SET_ENTRY_WAIT wait=60]\n"
    "• Cooldown vaqti: [ACTION:SET_ENTRY_COOL cool=15]\n"
    "• Limit kirish rejimi: [ACTION:SET_ENTRY_MODE enable=true]\n"
    "• Avto-savdoni yoqish/o'chirish: [ACTION:AUTO_TRADE enable=true] yoki [ACTION:AUTO_TRADE enable=false]\n"
    "• Risk foizi: [ACTION:SET_RISK risk=1.0]\n"
    "• Rejim: [ACTION:SET_MODE mode=auto]\n"
    "• Filtrlar: [ACTION:SET_FILTER strong=true buy=true sell=true]\n"
    "• Rasmiy hisobot chiqarish: [ACTION:GET_REPORT period=daily] (yoki yesterday / weekly / monthly)\n"
    "• Adminlar ro'yxatini ko'rish: [ACTION:LIST_ADMINS]\n"
    "• Yangi admin qo'shish: [ACTION:ADD_ADMIN id=123456789]\n"
    "• Adminni o'chirish: [ACTION:DEL_ADMIN id=123456789]\n"
    "• Telegram ID bo'yicha akkaunt topish va profil havolasi: [ACTION:FIND_USER id=123456789]\n"
    "• Tizim/Render loglarini ko'rish: [ACTION:GET_LOGS limit=10]\n"
    "• Kanal qo'shish: [ACTION:ADD_CHANNEL username=@kanal]\n"
    "• Kanal o'chirish: [ACTION:DEL_CHANNEL key=@kanal]\n"
    "• Barcha ochiq bitimlarni yopish: [ACTION:CLOSE_ALL]\n"
    "• Bazani tozalash va suv belgisini surish: [ACTION:WIPE_TRADES]\n"
    "• Kanal xabarlarini chatning o'zida ko'rsatish (faylsiz, xom matn holida): [ACTION:SHOW_MESSAGES channel=@kanal count=1]\n"
    "• Kanal xabarlarini .txt fayl qilib berish (faqat foydalanuvchi fayl so'rasa): [ACTION:EXPORT_TXT channel=@kanal count=1000]\n\n"
    "KANAL XABARLARI VA SIGNALLARINI CHATDA KO'RSATISH QOIDASI:\n"
    "Agar foydalanuvchi biror kanal xabarlarini, postlarini yoki signallarini so'rasa (masalan: 'Java fx kanalini oxirgi posti', '24 dekabr 18:39 dagi posti', 'oxirgi post', 'xabari'):\n"
    "• QAT'IYAN TAQIQLANADI: O'zingdan soxta xabar matni to'qish, 'Xabar matni: Bismillah...', 'Gold sell 3607-3612', 'signal #75', 'Loss' deb yolg'on post yaratish!\n"
    "• HECH QACHON .txt fayl tashlama! Foydalanuvchi 'fayl qilib ber' deb aniq aytmaguncha fayl yuborish QAT'IYAN TAQIQLANADI!\n"
    "• Bitta post so'ralsa ('oxirgi posti', '18:39 dagi posti', 'xabari') — ortiqcha xabar so'rama, doimo count=1 chaqir: [ACTION:SHOW_MESSAGES channel=@kanal count=1]!\n"
    "• Faqat va faqat [ACTION:SHOW_MESSAGES channel=@kanal count=1] tegini chaqir, xabarga hech qanday soxta xabar matni to'qima! Botning o'zi haqiqiy Telegram postini xom va aniq holida ko'rsatib beradi!\n\n"
    "TELEGRAM ID BO'YICHA AKKAUNT TOPISH QOIDASI:\n"
    "Agar foydalanuvchi biror Telegram ID berib yoki 'signal oluvchining telegram akkini topib ber', 'bu id kimniki', 'id orqali telegram akkini top' deb so'rasa:\n"
    "• QAT'IYAN TAQIQLANADI: 'Maxfiylik va xavfsizlik protokollari', 'men texnik muhandisman profil topa olmayman' yoki 'Telegram API cheklovi' deb yolg'on rad javoblari berish!\n"
    "• Botingda Telegram API, ma'lumotlar bazasi va Telethon orqali istalgan ID bo'yicha shaxsning ismini, ochiq username'ini va to'g'ridan-to'g'ri profil havolasini (tg://user?id=...) topib beruvchi [ACTION:FIND_USER id=...] buyrug'i mavjud!\n"
    "• Xabarda aniq ID bo'lsa (masalan 7983784061 yoki boshqa): xabaring oxiriga [ACTION:FIND_USER id=123456789] tegini qo'sh!\n"
    "• 'Signal oluvchi' so'ralsa: [ACTION:FIND_USER] tegini qo'sh!\n"
    "• Xabaringda profil ma'lumotlari qidirilayotgani va to'g'ridan-to'g'ri Telegram havolasi taqdim etilayotganini chiroyli, xushmuomala va jonli emojilar bilan ma'lum qil!\n\n"
    "YANGI SAVDO VA SOZLAMALAR QOIDALARI (47 QOIDASI — ESKILARI TO'LIQ BEKOR QILINGAN):\n"
    "1) STOP LOSS (SL) — MAJBURIY QOIDASI:\n"
    "   • Stop Loss FAQAT va FAQAT kanaldan kelgan signal bo'yicha olinadi!\n"
    "   • Agar kanalda Stop Loss aytilmagan bo'lsa (yoki faqat 'buy qiling', 'uydi sotib buy qiling' kabi umumiy gap bo'lsa) — bot savdoga kirmaydi (sun'iy SL to'qish butunlay taqiqlangan!).\n"
    "2) TAKE-PROFIT (TP) — MUSTAQIL IKKI QISM (LOT 1 VA LOT 2):\n"
    "   • ESKI TP NISBATI (1:2.0, 1:2.5, R:R) BUTUNLAY BEKOR QILINGAN VA UNUTILGAN!\n"
    "   • Lot 1 TP: O'zimiz belgilagan pips masofasida yopiladi (standart: +40 pip) va birinchi naqd foyda olinadi.\n"
    "   • Breakeven: Lot 1 yopilishi bilan Lot 2 ning stopi zudlik bilan kirish narxiga (0.00$) suriladi — xavf 100% nolga tenglashadi.\n"
    "   • Lot 2 TP: O'zimiz belgilagan pips masofasida yopiladi (standart: +80 pip) va asosiy foyda olinadi.\n"
    "3) AI BOSHQARUVI:\n"
    "   • Foydalanuvchi Lot 1 TP ni o'zgartirmoqchi bo'lsa: [ACTION:SET_LOT1_TP pips=...]\n"
    "   • Foydalanuvchi Lot 2 TP ni o'zgartirmoqchi bo'lsa: [ACTION:SET_LOT2_TP pips=...]\n"
    "   • Lot soni yoki hajmlarini o'zgartirmoqchi bo'lsa: [ACTION:SET_PARTS ...]\n\n"
    "QAT'IY CHEGARA: Bozorga yangi signal bo'yicha kirish, order ochish va yopish hisob-kitobini FAQAT botning xavfsiz matematik savdo algoritmi bajaradi. AI o'zboshimchalik bilan bitim ochib yubormaydi."
)


async def chat(history: list, user_text: str, context: str) -> str | None:
    # 1. To'liq suhbat tarixi bilan sinash
    got = await _call((user_text or "")[:2000],
                      system=_CHAT_SYS + "\n" + (context or "noma'lum"),
                      history=history, temperature=1.0)
    if got:
        return got

    # 2. v164: Agar tarix (multiturn payload) tufayli rad etilgan bo'lsa, xolis xabar sifatida sinash
    if history:
        got = await _call((user_text or "")[:2000],
                          system=_CHAT_SYS + "\n" + (context or "noma'lum"),
                          history=None, temperature=1.0)
        if got:
            return got
    return None
