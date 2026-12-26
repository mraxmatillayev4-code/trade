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

_CAP_H = 30           # soatiga extract limiti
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
                    if name and not name.endswith("-vision"):
                        found.append(name)
            if found:
                def _pref(nm: str) -> tuple:
                    nl = nm.lower()
                    if "2.5-flash" in nl and "lite" not in nl:
                        p_tier = 0
                    elif "2.0-flash" in nl and "lite" not in nl:
                        p_tier = 1
                    elif "1.5-flash" in nl:
                        p_tier = 2
                    elif "flash-lite" in nl or "lite" in nl:
                        p_tier = 3
                    elif "flash" in nl:
                        p_tier = 4
                    elif "pro" in nl:
                        p_tier = 5
                    else:
                        p_tier = 6
                    p_exp = 1 if ("exp" in nl or "preview" in nl or "3.5" in nl) else 0
                    return (p_exp, p_tier, nl)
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
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash-001",
        "gemini-2.5-pro",
    ]
    res = [good] if (good and good in fallback) else []
    res += [m for m in fallback if m not in res]
    return res


def get_key() -> str:
    import os
    k = (os.environ.get("GEMINI_API_KEY") or "").strip()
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

    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0)) as cl:
        models = await _get_models(cl, key)
        for m in models[:4]:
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
                    if r.status_code == 400 and "system_instruction" in body:
                        # Fallback: system_instruction siz qayta urinish
                        body_no_sys = dict(body)
                        body_no_sys.pop("system_instruction", None)
                        c_copy = json.loads(json.dumps(contents))
                        if c_copy and c_copy[-1].get("parts"):
                            c_copy[-1]["parts"][0]["text"] = f"{system}\n\n{c_copy[-1]['parts'][0]['text']}"
                        body_no_sys["contents"] = c_copy
                        r2 = await cl.post(
                            url,
                            params={"key": key},
                            headers={"x-goog-api-key": key,
                                     "Content-Type": "application/json"},
                            json=body_no_sys,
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
    """Gemini JSON javobini tekshiradi: SIGNAL bo'lsa dict, aks holda None."""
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
    if str(d.get("verdict") or "").upper() != "SIGNAL":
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
    "Sen trading signal ajratib oluvchi yordamchisan. Telegram kanal postini "
    "olasan. Agar bu HAQIQIY savdo signali bolsa (yo'nalish VA kirish/zona VA "
    "SL yoki TP bor), faqat JSON qaytar: "
    '{"verdict":"SIGNAL","direction":"BUY|SELL","symbol":"XAUUSDT", '
    '"entry":4139.5,"zone_low":4139.0,"zone_high":4140.0,"sl":4137.9,'
    '"sl_pips":8,"tps":[4151.5],"tps_pips":[60,200]}. '
    "Pips yozilgan bolsa tps_pips/sl_pips ga yoz, narx bolsa entry/sl/tps ga. "
    "Suhbat, sharh, natija, reklama bolsa: "
    '{"verdict":"EMAS","reason":"..."}. Boshqa hech narsa yozma.')


async def extract_signal(text: str) -> dict | None:
    """Lokal parser o'qiy olmagan postni Gemini o'qiydi."""
    now = time.time()
    if now - _cap["t"] > 3600:
        _cap["t"] = now
        _cap["n"] = 0
    if _cap["n"] >= _CAP_H:
        return None
    if not looks_candidate(text):
        return None
    _cap["n"] += 1
    for _try in range(2):          # v102: limit/timeout bo'lsa bir marta qayta
        raw = await _call((text or "")[:1500], system=_EXTRACT_SYS,
                          json_mode=True)
        got = _parse_extract(raw or "")
        if got:
            return got
        if raw:
            return None          # javob bor, lekin SIGNAL emas
    return None


_CHAT_SYS = "Sen — SINO AI, o'ta aqlli, do'stona, samimiy va keng qamrovli shaxsiy yordamchi hamda botning boshqaruvchi agentisan. Foydalanuvchi bilan o'zbek tilida juda chiroyli, ravon, muloyim va mazmunli suhbatlash. Muloqotda mavzular MUTLAQO CHEKLANMAGAN: foydalanuvchi nima haqida so'rasa yoki yozsa — treyding, moliya, bozor tahlili, Oltin (XAUUSD), kriptovalyutalar, biznes, dasturlash, IT, fan, texnologiya, tarix, hayotiy mavzular, falsafa, maslahatlar, shaxsiy fikrlar, yoki shunchaki kundalik erkin va qiziqarli do'stona suhbat bo'lsin — hammasiga chuqur, to'liq va qiziqarli javob ber!\n\nBOT MA'LUMOTLARI VA KO'ZLARING (KONTEKST):\nQuyida berilgan kontekstda senga botning barcha ma'lumotlari taqdim etiladi:\n- Ulangan REAL Exness hisobi (login raqami, serveri, MT5 dagi real balans, equity, erkin marja, yelkasi, ochiq bitimlar va eng muhimi: OXIRGI YOPILGAN BITIMLARNING ANIQ TARIXI VA NATIJALARI);\n- Ulangan kanallar va ulardan kelgan oxirgi xabarlar/signallar tarixi;\n- Hozirgi hisob balansi, ochiq bitimlar, risk foizi va avto-savdo holati;\n- Hozirgi 2 qismli lot sozlamalari (1-qism naqd foyda, 2-qism runner);\n- Hozirgi jonli Oltin (XAUUSD) narxi.\n\nQAT'IY QOIDA — TELEGRAM KANAL XABARLARI VA EXNESS BITIMLARINI ASLO ADASHTIRMA:\n- Kontekstdagi 'Ulangan Telegram kanallaridan olingan haqiqiy xabarlar' bo'limi — bu foydalanuvchi ulagan Telegram kanallari (masalan @java_jfx) dan kelgan asl postlar va xabarlar! Agar foydalanuvchi 'kanaldan kelgan oxirgi xabarni yozib ber', 'falon kanaldagi post' yoki natijalar haqida so'rasa, FAQAT shu bo'limdagi xabarni keltirib tushuntir!\n- ASLO Exness dagi savdo bitimini ('XAUUSDm BUY/SELL...' yoki PnL) kanal posti deb ko'rsatma! Exness — bu faqat broker hisobi, kanal postlari esa kanaldan olingan xabarlardir!\n\nQAT'IY QOIDA — EXNESS HISOB, OXIRGI BITIMLAR VA BALANS RAQAMLARI (GALLYUTSINATSIYA QAT'IYAN TAQIQLANADI):\n- Agar foydalanuvchi o'zining Exness hisobi, hisob raqami (masalan '473177163' yoki login), balansi, equity yoki OXIRGI YOPILGAN BITIMLAR NATIJASI haqida so'rasa:\n  1) FAQAT kontekstdagi 'Ulangan REAL Exness hisobi ma'lumotlari' va 'Tarix (oxirgi yopilgan bitimlar)' bo'limidagi AYNAN SHU haqiqiy raqamlarni (masalan: -7.95$ SL, +3.50$ TP kabi aniq summalarni) keltir!\n  2) Agar bitimlar zararda yopilgan bo'lsa, xushmuomala, ochiq va rostgo'y bo'lib haqiqiy zarar miqdorini ayt, ASLO 'foyda bilan yopildi' yoki '-0.50$ bo'ldi' deb yolg'on gapirma!\n  3) Agar ochiq bitimlar bo'lmasa, 'Hozirda ochiq bitimlar yo'q, oxirgi bitimlar esa mana bunday natija bilan yopilgan' deb tarixni ko'rsat.\n  4) ASLO o'zingdan xayoliy raqamlar to'qib chiqarma!\n- Agar Exness hisobi ulanmagan bo'lsa, 'Hozircha Exness hisobingiz ulanmagan, uni /broker yoki «⚡ Broker» tugmasi orqali ulashingiz mumkin' deb rostini ayt.\n\nBOSHQARUV VA BUYRUQLARNI BAJARISH PROTOKOLI (TOOL ACTIONS):\nAgar foydalanuvchi bot sozlamalarini o'zgartirishni yoki biror amalni bajarishni buyursa (masalan: 'lotni 0.03 qil', 'avto savdoni yoq', 'riskni 1% ga tushir', 'kanal qo'sh', 'hamma ochiq bitimlarni yop'), javobingda ushbu harakatni tasdiqla va xabaring oxiriga mos amal tegini qo'sh:\n1) Lot hajmini o'zgartirish: [ACTION:SET_LOT lot=0.03]\n2) 1-qism yoki 2-qism parametrlarini o'zgartirish: [ACTION:SET_LOT p1_lot=0.02 p2_lot=0.02 p1_count=2 p2_count=2]\n3) Avto-savdoni yoqish/to'xtatish: [ACTION:AUTO_TRADE enable=true] yoki [ACTION:AUTO_TRADE enable=false]\n4) Risk foizini o'zgartirish: [ACTION:SET_RISK risk=1.0]\n5) 1-qism Take-Profit masofasini o'zgartirish: [ACTION:SET_PIPS pips=60]\n6) Kanal qo'shish: [ACTION:ADD_CHANNEL username=@kanal_nomi]\n7) Kanal o'chirish: [ACTION:DEL_CHANNEL key=@kanal_nomi]\n8) Barcha ochiq bitimlarni darhol yopish: [ACTION:CLOSE_ALL]\n\nMUHIM FORMATLASH QOIDALARI:\n- ASLO '###', '##', '#' kabi panjara belgilarini ishlatma! Sarlavhalarni oddiy qilib '1. Sarlavha nomi 🧠' shaklida yoz.\n- Ro'yxatlar uchun yulduzcha (*) o'rniga oddiy '•' belgisidan foydalan.\n- Qalin qilmoqchi bo'lgan so'zlaringni tabiiy urg'u bilan yoz.\n- Kerakli joylarda mos emojilardan (✨, 📊, 🚀, 💡, 🎯, 🟢, 🤝, 🧠) chiroyli foydalan.\n- Quruq bot loglarini o'rinsiz to'kib tashlama, faqat foydalanuvchi so'raganda xushmuomala tushuntirib ber."

async def chat(history: list, user_text: str, context: str) -> str | None:
    for _try in range(2):          # v103: limit/timeout bo'lsa qayta urinish
        got = await _call((user_text or "")[:2000],
                          system=_CHAT_SYS + "\n" + (context or "noma'lum"),
                          history=history, temperature=0.4)
        if got:
            return got
    return None
