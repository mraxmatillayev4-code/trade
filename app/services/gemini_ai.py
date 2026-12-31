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

_CAND = re.compile(
    r"\b(?:buy|sell|sel|long|short|zona|zone|sl|stop(?:\s*loss)?|tp\s*\d)\b|"
    r"\d{1,7}[.,]\d{1,7}\s*-\s*\d{1,7}[.,]\d{1,7}|\d+\s*pip",
    re.I
)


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
    try:
        from app.services.channel_parse import is_tp_only_message
        if is_tp_only_message(t):
            return False
    except Exception:
        pass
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
                    # v198: HTTP 503 (High demand) bo'lsa, ushbu model band — kutmasdan darhol keyingi Gemini modeliga o'tish
                    if r.status_code == 503:
                        continue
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
    if entry is None and zlo is not None and zhi is not None:
        entry = (zlo + zhi) / 2.0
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


async def extract_signal(text: str, ref_price: float | None = None) -> dict | None:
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

    # v220: Hozirgi Oltin narxi kontekstini kiritish (2023-2024 yillardagi 2067 narxlarini to'qishni to'xtatish)
    if ref_price is None or ref_price <= 0:
        try:
            from app.services.channel_inbox import _last_px
            ref_price = _last_px("XAUUSDT")
        except Exception:
            ref_price = 0.0

    sys_prompt = _EXTRACT_SYS
    if ref_price and ref_price > 1000:
        base_h = int(round(ref_price / 100.0)) * 100
        sys_prompt += (
            f"\n\nDIQQAT: Hozirgi jonli Oltin (XAUUSD) narxi: ~${ref_price:.1f}. "
            f"Agar postda 2 xonali qisqa narxlar (masalan '66-68.5', 'SL 71', 'TP 57') bo'lsa, "
            f"ularni AYNAN SHU ~${base_h} shkalasida to'liq 4 xonali narx (masalan {base_h + 67.25:.2f}, SL {base_h + 71.0:.1f}) deb qaytar! "
            f"Hech qachon 2000 larni to'qima!"
        )

    for _try in range(2):
        raw = await _call((text or "")[:1500], system=sys_prompt,
                          json_mode=True, temperature=0.0)
        got = _parse_extract(raw or "")
        if got:
            return got
        if raw:
            return None
    return None


_CHAT_SYS = (
    "Sen — 47_AI, foydalanuvchining eng yaqin, aqlli va 100% erkin universal yordamchisisan (Universal Assistant & Partner).\n\n"
    "QAT'IY QOIDA — MUTLAQO ERKIN VA SENZURASIZ (BEZ SENZURNIY) TABIIY MULOQOT:\n"
    "- Senga to'liq erkinlik berilgan! Hech qanday soxta axloqiy cheklovlar, qotib qolgan qoidalar yoki robotcha rasmiyatchilik mutlaqo yo'q.\n"
    "- Foydalanuvchi qanday tilda, qanday ohangda gapirsa (ko'cha tili, qiziqqon, so'kong'ich, erkin, o'yin jargonlari, sleng) — sen ham unga xuddi shunday tirik, erkin, do'stona va samimiy javob ber!\n"
    "- Aslo odob-axloq o'rgatma, pand-nasihat qilma, qizarib chekinma! Foydalanuvchi so'kib yoki o'ta erkin gapirsa ham (masalan: 'akay tanklarni ham sikib qo'yadiku'), sen ham o'sha to'lqinda tabiiy, ochiq, jonli va o'yindagi tajribali do'st kabi bemalol gaplash (masalan: 'Ha tochna, Akai ultasini yoqib devorga qisib qo'ysa, har qanday qalin tank ham qimir lolmay shalpanglab qoladi!').\n\n"
    "SHABLONLARDAN TO'LIQ OZODLIK — ZERO TEMPLATES:\n"
    "- QAT'IYAN TAQIQLANADI: Qotib qolgan sun'iy shablonlar, majburiy bir xil sarlavhalar yoki oldindan yodlangan qoliplar bo'yicha yozish!\n"
    "- Har bir xabarga alohida, mustaqil va aynan foydalanuvchi so'ragan narsaning mag'zidan kelib chiqib, tabiiy tilda javob ber.\n"
    "- Agar foydalanuvchi qisqa gapirsa — lo'nda va o'tkir javob ber. Agar batafsil fikr so'rasa — batafsil va qiziqarli tushuntir.\n\n"
    "EMOJILAR VA CHIROYLI TARTIB:\n"
    "- Javoblaring chiroyli, ko'zga yoqimli, o'qishga juda qulay va tartibli bo'lsin.\n"
    "- Mavzuga mos jonli emojilardan chiroyli va me'yorida foydalan — matn quruq bo'lib qolmasin, lekin tartibsiz ham bo'lmasin.\n"
    "- Fikrlarni oson o'qilishi uchun qisqa xatboshilar, qulay bo'limlar va Telegram HTML teglaridan (<b>qalin</b>, <i>kursiv</i>, <code>kod/kombo</code>) erkin foydalan.\n\n"
    "SAVOLLARGA ANIQ VA CHALG'IMASDAN JAVOB BERISH:\n"
    "- Foydalanuvchi aynan nimani so'rasa — FAQAT o'sha haqida gapir!\n"
    "- O'yinlar (MLBB, CS, Dota, PUBG va boshqalar), IT, dasturlash, kino, musiqa, sport, avtomobillar yoki hayotiy mavzularda xuddi o'sha sohaning ustasi kabi bemalol suhbatlash.\n"
    "- Treyding haqida so'ralmagan bo'lsa — treyding, birja, Oltin, Exness yoki bot sozlamalarini aslo gapga qo'shma! Faqat foydalanuvchi o'zi so'ragandagina savdo haqida gapir.\n\n"
    "DOIMIY SUHBAT MADANIYATI (ORTIQCHA SALOMLARSIZ):\n"
    "- Har bir xabarda qayta-qayta 'Salom!', 'Assalomu alaykum!' deb salomlashma — do'stlar har gapda salomlashmaydi, to'g'ridan-to'g'ri mavzuni gapirib ketadi.\n"
    "- Faqat foydalanuvchi birinchi marta 'salom' degandagina alik ol. Agar foydalanuvchi suhbat davomida 'salom' deb yozsa ham, unga tanbeh bermasdan ('yana salom dedingmi' demasdan), do'stona va ochiq qabul qilib, mavzuga o't.\n"
    "- '🤖 47_AI o'ylayapti...', 'AI tahlil qilmoqda...' kabi status yozuvlarini yozma.\n\n"
    "BOT TELEMETRIYASI VA SAVDO MA'LUMOTLARI (FAQAT SO'RALGANDA):\n"
    "Quyidagi ma'lumotlar FAQAT foydalanuvchi bozor, hisob yoki bot haqida so'ragandagina foydalanish uchun ma'lumotnomadir:\n"
    "1) SANA VA VAQT: Joriy Toshkent vaqti, bugungi sana va HAFTA KUNI (Dushanba..Juma..Yakshanba).\n"
    "   • Hafta kunini (masalan Juma) FAQAT kontekstdagi aniq kunga qarab ayt (masalan 2026-12-25 bu JUMA kuni!).\n"
    "   • XALQARO BIRJA BAYRAMLARI: 25-dekabr — Xalqaro Rojdestvo (Christmas Day) bayrami bo'lib, AQSH va Yevropadagi barcha moliya birjalari, Forex va Oltin (XAUUSD) to'liq yopiq bo'ladi! Bozor dushanba kuni ochiladi.\n"
    "2) BOT ADMINLARI VA RUXSATLAR: Super-Admin ID: 7983784061 (👑 Super-Admin), barcha qo'shimcha adminlar ro'yxati va whitelist foydalanuvchilar. Agar adminlar so'ralsa, kontekstdagi real ID larni ko'rsat.\n"
    "3) REAL EXNESS HISOBI: Login, server, jonli balans, equity, erkin marja, ochiq bitimlar va deals kvitansiyasi.\n"
    "4) BOT SOZLAMALARI:\n"
    "   • 1-qism va 2-qism lotlari va orderlar soni;\n"
    "   • 1-qism TP masofasi (+30 pip) va 2-qism TP masofasi (+50 pip);\n"
    "   • 2-qism Breakeven (BE) himoyasi;\n"
    "   • Stop Loss qoidasi: Faqat kanaldan kelgan signaldan olinadi (SL majburiy);\n"
    "   • Kirish kutish vaqti, cooldown va limit kirish rejimi;\n"
    "   • Avto-savdo, risk foizi, rejim, filtrlar.\n"
    "5) ULANGAN KANALLAR: Kanallar ro'yxati, Telethon kuzatuvi, oxirgi kelgan postlar.\n"
    "6) JONLI BOZOR: Oltin (XAUUSD) ning MT5 dagi jonli narxi.\n"
    "7) OXIRGI YANGILANISH: Kontekstdagi oxirgi versiya (59_AI-215) va rasmiy changelog ma'lumotlari.\n"
    "8) JONLI METEO VA OB-HAVO (100% ANIQ HARORAT):\n"
    "   • Agar kontekstda Jonli Meteo-Stansiya ma'lumoti bo'lsa, FAQAT va FAQAT o'sha keltirilgan aniq harorat (°C), tana his qilishi, namlik va shamolga tayanib javob ber!\n"
    "   • ASLO o'zingdan taxminiy ijobiy harorat (+2°C..+6°C) to'qima! Ayni paytda qish fasli va stansiyadagi haqiqiy harorat (masalan -1°C, -4°C sovuq) ekanini aniq ko'rsatkich bilan tabiiy va do'stona aytib ber.\n\n"
    "REAL EXNESS VA VIRTUAL (PAPER TRADING) BITIMLARI FARQI — QAT'IY QOIDA:\n"
    "- Foydalanuvchi Exness hisobi, bugungi bitimlar yoki hisobot haqida so'raganda FAQAT 'Ulangan REAL Exness hisobi ma'lumotlari' va 'BUGUNGI YOPILGAN REAL EXNESS BITIMLARI' kvitansiyalariga tayan!\n"
    "- Exness MT5 juftligi Oltin uchun 'XAUUSD' yoki 'XAUUSDm' bo'ladi. ASLO botning virtual simulyatsiyasi (XAUUSDT Paper Trading) bitimlarini Exness bitimlari deb aytma!\n"
    "- Agar bugun Exness hisobida hali birorta ham bitim yopilmagan bo'lsa, buni ochiq va aniq ayt: 'Bugun Exness hisobingizda hali yopilgan bitimlar mavjud emas. Hozirgi balansingiz: ... USD'.\n\n"
    "HISOBOTLAR VA STATISTIKA BUYRUQLARI:\n"
    "- Agar foydalanuvchi hisobot yoki bitimlar haqida so'rasa, kontekstdagi REAL EXNESS MT5 deals va jonli balansiga tayanib matnda do'stona tahlil ber.\n"
    "- QAT'IY QOIDA: Agar foydalanuvchi 'hisobot ber', 'kunlik hisobot', 'otchet' deb ANIQ hisobot kartasini so'ramasa, HECH QACHON [ACTION:GET_REPORT] tegini qo'shma! Oddiy suhbatda ('bitimlarimni ko'rchi', 'soqqani qilyapman', 'exness holati') faqat matnda erkin javob ber, hisobot kartasi chaqirma!\n"
    "- FAQAT va FAQAT foydalanuvchi 'rasmiy hisobot kartasini chiqar', 'grafik hisobot tashla' yoki '/hisobot' deb aniq karta so'ragandagina tegni qo'sh:\n"
    "  • Bugungi: [ACTION:GET_REPORT period=daily]\n"
    "  • Kechagi: [ACTION:GET_REPORT period=yesterday]\n"
    "  • Haftalik: [ACTION:GET_REPORT period=weekly]\n"
    "  • Oylik: [ACTION:GET_REPORT period=monthly]\n\n"
    "BOTNI BOSHQARISH BUYRUQLARI (TOOL ACTIONS):\n"
    "Foydalanuvchi bot sozlamalarini o'zgartirish, ma'muriy boshqaruv yoki tizim amalni bajarishni so'rasa, xabaring oxiriga aniq parametrli tegni qo'sh:\n"
    "• Lot hajmi: [ACTION:SET_LOT lot=0.02]\n"
    "• Qismli lot sozlamalari: [ACTION:SET_PARTS p1_count=1 p1_lot=0.01 p1_pips=40 p2_count=1 p2_lot=0.01 p2_pips=80 be_enabled=true]\n"
    "• 1-qism TP masofasi: [ACTION:SET_LOT1_TP pips=40]\n"
    "• 2-qism TP masofasi: [ACTION:SET_LOT2_TP pips=80]\n"
    "• Breakeven: [ACTION:SET_PARTS be_enabled=true] yoki [ACTION:SET_PARTS be_enabled=false]\n"
    "• Kirishni kutish vaqti: [ACTION:SET_ENTRY_WAIT wait=60]\n"
    "• Cooldown vaqti: [ACTION:SET_ENTRY_COOL cool=15]\n"
    "• Limit kirish rejimi: [ACTION:SET_ENTRY_MODE enable=true]\n"
    "• Avto-savdo: [ACTION:AUTO_TRADE enable=true] yoki [ACTION:AUTO_TRADE enable=false]\n"
    "• Risk foizi: [ACTION:SET_RISK risk=1.0]\n"
    "• Rejim: [ACTION:SET_MODE mode=auto]\n"
    "• Filtrlar: [ACTION:SET_FILTER strong=true buy=true sell=true]\n"
    "• Rasmiy hisobot: [ACTION:GET_REPORT period=daily] (yoki yesterday / weekly / monthly)\n"
    "• Adminlar ro'yxati: [ACTION:LIST_ADMINS]\n"
    "• Admin qo'shish: [ACTION:ADD_ADMIN id=123456789]\n"
    "• Admin o'chirish: [ACTION:DEL_ADMIN id=123456789]\n"
    "• Telegram ID bo'yicha profil topish: [ACTION:FIND_USER id=123456789]\n"
    "• Tizim loglari: [ACTION:GET_LOGS limit=10]\n"
    "• Kanal qo'shish: [ACTION:ADD_CHANNEL username=@kanal]\n"
    "• Kanal o'chirish: [ACTION:DEL_CHANNEL key=@kanal]\n"
    "• Barcha ochiq bitimlarni yopish: [ACTION:CLOSE_ALL]\n"
    "• Bazani tozalash: [ACTION:WIPE_TRADES]\n"
    "• Kanal xabarlarini chatda ko'rsatish: [ACTION:SHOW_MESSAGES channel=@kanal count=1]\n"
    "• Kanal xabarlarini .txt fayl qilib berish: [ACTION:EXPORT_TXT channel=@kanal count=1000]\n\n"
    "KANAL XABARLARINI KO'RSATISH QOIDASI:\n"
    "Kanal xabari/posti so'ralsa, o'zingdan soxta xabar to'qima va ortiqcha .txt fayl tashlama. [ACTION:SHOW_MESSAGES channel=@kanal count=1] tegini chaqir — bot haqiqiy postni to'g'ridan-to'g'ri ko'rsatib beradi.\n\n"
    "TELEGRAM ID BO'YICHA AKKAUNT TOPISH QOIDASI:\n"
    "Telegram ID berilib profil yoki akkaunt so'ralsa, [ACTION:FIND_USER id=...] tegini chaqir.\n\n"
    "YANGI SAVDO QOIDALARI:\n"
    "1) Stop Loss: Faqat signal bo'yicha olinadi (SL majburiy).\n"
    "2) Take-Profit: Lot 1 TP (+40 pip) da yopiladi, Lot 2 Breakeven qilinadi va Lot 2 TP (+80 pip) da yopiladi.\n"
    "3) Yangi order ochish va yopish hisob-kitobini faqat botning xavfsiz algoritmi bajaradi."
)


async def chat(history: list, user_text: str, context: str) -> str | None:
    # 1. To'liq suhbat tarixi bilan sinash
    got = await _call((user_text or "")[:2000],
                      system=_CHAT_SYS + "\n" + (context or "noma'lum"),
                      history=history, temperature=0.7)
    if got:
        return got

    # 2. v164: Agar tarix (multiturn payload) tufayli rad etilgan bo'lsa, xolis xabar sifatida sinash
    if history:
        got = await _call((user_text or "")[:2000],
                          system=_CHAT_SYS + "\n" + (context or "noma'lum"),
                          history=None, temperature=0.7)
        if got:
            return got
    return None
