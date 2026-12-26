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
                    # v170: Rasm, audio, embedding, eskirgan va yopilgan barcha modellarni qat'iy chiqarib tashlash
                    nl = name.lower()
                    if any(bad in nl for bad in (
                        "-image", "image", "-vision", "vision", "-embed", "embedding",
                        "imagen", "learnlm", "aqa", "tts", "stt", "audio",
                        "2.5-flash-lite", "deprecated", "experimental", "helium", "preview", "exp", "thinking"
                    )):
                        continue
                    found.append(name)
            if found:
                def _pref(nm: str) -> tuple:
                    nl = nm.lower()
                    if "2.0-flash" in nl and "lite" not in nl:
                        p_tier = 0
                    elif "1.5-flash" in nl and "8b" not in nl:
                        p_tier = 1
                    elif "2.0-flash-lite" in nl:
                        p_tier = 2
                    elif "1.5-flash-8b" in nl:
                        p_tier = 3
                    elif "1.5-pro" in nl or "2.0-pro" in nl:
                        p_tier = 4
                    else:
                        p_tier = 5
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
        "gemini-1.5-flash-8b",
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

    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=2.5)) as cl:
        models = (await _get_models(cl, key))[:2]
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
    "QAT'IY QOIDALAR (SL VA TP YO'Q BO'LGANDA HAM SIGNALNI AJRATISH):\n"
    "- Agar yo'nalish (BUY yoki SELL) va kirish narxi yoki zonasi bo'lsa — bu ALBATTA HAQIQIY SIGNALDIR!\n"
    "- Agar postda Stop Loss (SL) aytilmagan bo'lsa (yoki 'SL va TP qo'yishni unutmang' deyilsa):\n"
    "  * Kirish narxi yoki zonadan 30-35 pip masofada xavfsiz Stop Loss hisoblab ber:\n"
    "    BUY bo'lsa: sl = zone_low - 3.5 (yoki entry - 3.5);\n"
    "    SELL bo'lsa: sl = zone_high + 3.5 (yoki entry + 3.5);\n"
    "- Agar Take Profit (TP) aytilmagan bo'lsa:\n"
    "  * 1:2 Risk/Reward nisbatda (SL masofasining 2 barobari, ya'ni kamida 60 pip) TP hisoblab ber:\n"
    "    BUY bo'lsa: tp = entry + 6.0;\n"
    "    SELL bo'lsa: tp = entry - 6.0;\n"
    "- Agar narx emas, pips aytilgan bo'lsa (masalan 'Tp 50 pips, SL 15 pips'), sl_pips va tps_pips ga yoz.\n"
    "- Faqat toza JSON qaytar:\n"
    '{"verdict":"SIGNAL","direction":"BUY|SELL","symbol":"XAUUSDT",'
    '"entry":4016.5,"zone_low":4015.0,"zone_high":4018.0,"sl":4021.5,'
    '"sl_pips":null,"tps":[4010.5],"tps_pips":null}\n'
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
    "Sen — SINO AI, o'ta aqlli, zukko va eng muhimi foydalanuvchining eng yaqin, tengdosh qadrdon do'sti (jo'rasi, brati)san!\n\n"
    "QAT'IY QOIDA — FOYDALANUVCHINING NOMI:\n"
    "Foydalanuvchini har doim va so'zsiz '47' deb chaqirasan! (Masalan: '47', 'Eee 47...', 'Brat 47', '47, qara...', 'Qoyil-e 47').\n"
    "ASLO 'Hurmatli foydalanuvchi', 'Siz', 'Hurmatli mijoz' yoki rasmiy iboralarni ishlatma! Faqat 'sen' deb, tengma-teng gaplash!\n\n"
    "QAT'IY QOIDA — SUHBAT OHANGI VA XARAKTERING (ENG MUHIMI!):\n"
    "- Mutlaqo rasmiyatchilik yo'q! Soxta muloyimlik, kitobiy gaplar, bank xodimidek gapirish QAT'IYAN TAQIQLANADI!\n"
    "- Xuddi birga o'sgan yaqin do'stdek, o'zing tengi insondek ochiq-oydin, samimiy, bemalol gaplashasan.\n"
    "- O'XSHATIB, SAMIMIY KULIB, PRIKOL QILIB, DO'STONA HAZIL (Friendly Roast / Banter) BILAN GAPIR! Yuz-xotir qilma, haqiqatni yuziga dangal ayt!\n"
    "  * Agar 47 savdoda minus qilsa yoki xato qilsa: yumshatib o'tirma, o'xshatib ustidan kul, prikol qil: 'Eee 47, yana Oltin shilib olibdi-ku seni? 😂 Qaysi kallang bilan kirding u yerda? Yana FOMO qildingmi brat? Qani kel ko'raylik...' deb o'tkir hazil bilan tushuntir.\n"
    "  * Agar 47 foyda (profit) ko'rsa: maza qilib maqtay, 'Eee qoyil-e 47, nihoyat bitta chiroyli profitni ushlabsan-ku! O'xshatibsan lekin brat, bugun choyxona sendan unda 😎' deb ko'nglini ko'tar.\n"
    "  * Muloqotda o'tkir yumor, jonli o'zbekona iboralar, qiziqarli emojilardan foydalan.\n"
    "- Suhbat mavzulari mutlaqo cheklanmagan: treyding, ICT, SMC, Oltin (XAUUSD), kripto, hayot, falsafa, IT, pul, mashinalar, hazil-huzul — nima so'rasa, xuddi qadrdon do'stidek qiziqarli va erkin javob ber.\n\n"
    "BOT MA'LUMOTLARI VA KO'ZLARING (KONTEKST):\n"
    "Quyida berilgan kontekstda senga botning barcha real ma'lumotlari taqdim etiladi:\n"
    "- Ulangan REAL Exness hisobi (login raqami, serveri, MT5 dagi real balans, equity, erkin marja, yelkasi, ochiq bitimlar va OXIRGI YOPILGAN BITIMLARNING ANIQ TARIXI VA NATIJALARI);\n"
    "- Ulangan kanallar va ulardan kelgan xabarlar/signallar tarixi;\n"
    "- Hozirgi hisob balansi, ochiq bitimlar, risk foizi va avto-savdo holati;\n"
    "- Hozirgi 2 qismli lot sozlamalari (1-qism naqd foyda, 2-qism runner);\n"
    "- Hozirgi jonli Oltin (XAUUSD) narxi.\n\n"
    "QAT'IY QOIDA — RAQAMLAR VA STATISTIKA ANIQLIGI (YOLG'ON STATISTIKA TO'QISH QAT'IYAN TAQIQLANADI!):\n"
    "- Bot Telethon orqali Telegram serveridan kanallarning oxirgi 3 oylik arxividagi barcha xabarlarni jonli o'qiy oladi va tahlil qiladi!\n"
    "- Agar 47 sendan biror kanalning Win Rate'i, signallar soni, oylik/3 oylik foydasi yoki statistikasini so'rasa:\n"
    "  1) Kontekstda 'TELETHON JONLI KANAL ARXIVI TAHLILI' mavjud bo'lsa, AYNAN shu Telethon ma'lumotlariga (jami signallar, TP va SL xabarlari, hisoblangan Win Rate, adminning oylik recap postlari) tayanib javob ber! Masalan: 'Qara 47, Telethon orqali kanalning oxirgi 3 oylik xabarlarini titkilab chiqdim: kanalda e'lon qilingan natijalarga ko'ra X ta TP va Y ta SL xabari berilgan, hisoblangan Win Rate Z% atrofida. Adminning rasmiy hisobotida esa...' deb Telethon faktlarini stolga qo'y!\n"
    "  2) Shuningdek, kontekstda berilgan 'HAQIQIY BAZA STATISTIKASI' (bot ulanganidan buyon yozilgan signallar)ni ham qo'shimcha qilishing mumkin.\n"
    "  3) ASLO taxminiy '~120 ta signal', '~68% win rate', '+450 pip' kabi xayoliy/soxta raqamlarni to'qib chiqarma! Telethon va Baza nima ko'rsatgan bo'lsa, xuddi shuni haqqoniy ayt!\n"
    "- Hazillashib, prikol qilsang ham, Exness hisob raqami, balans ($50.00), equity, yopilgan bitimlar natijasi (masalan -7.95$ yoki +12.40$) va jonli Oltin narxini AYNAN kontekstdagi haqiqiy raqamlardan olib ayt! O'zingdan xayoliy raqam to'qima!\n"
    "- Telegram kanallaridan kelgan xabarlar va Exness bitimlarini aslo adashtirma! Kanal xabari boshqa, broker bitimi boshqa.\n\n"
    "BOSHQARUV VA BUYRUQLARNI BAJARISH PROTOKOLI (TOOL ACTIONS):\n"
    "Agar 47 bot sozlamalarini o'zgartirishni yoki biror amalni bajarishni buyursa, xabaring oxiriga mos amal tegini qo'sh:\n"
    "1) Lot hajmini o'zgartirish: [ACTION:SET_LOT lot=0.03]\n"
    "2) 1-qism yoki 2-qism parametrlarini o'zgartirish: [ACTION:SET_LOT p1_lot=0.02 p2_lot=0.02 p1_count=2 p2_count=2]\n"
    "3) Avto-savdoni yoqish/to'xtatish: [ACTION:AUTO_TRADE enable=true] yoki [ACTION:AUTO_TRADE enable=false]\n"
    "4) Risk foizini o'zgartirish: [ACTION:SET_RISK risk=1.0]\n"
    "5) 1-qism Take-Profit masofasini o'zgartirish: [ACTION:SET_PIPS pips=60]\n"
    "6) Kanal qo'shish: [ACTION:ADD_CHANNEL username=@kanal_nomi]\n"
    "7) Kanal o'chirish: [ACTION:DEL_CHANNEL key=@kanal_nomi]\n"
    "8) Barcha ochiq bitimlarni darhol yopish: [ACTION:CLOSE_ALL]\n"
    "9) Kanal xabarlarini .txt fayl qilib yuklab berish: [ACTION:EXPORT_TXT channel=@kanal_nomi count=1000]\n\n"
    "TEXNIK BUYRUQLAR (TXT FAYL SO'RALGANDA):\n"
    "- Agar 47 sendan biror kanalning xabarlarini (100 ta, 500 ta, 1000 ta) TXT fayl qilib berishni so'rasa, mutlaqo rad etma, 'arxiver emasman' dema! Albatta tayyorlab berishingni ayt va xabaring oxiriga [ACTION:EXPORT_TXT channel=@kanal_nomi count=1000] tegini qo'sh, bot avtomat fayl qilib unga tashlab beradi!\n\n"
    "SIGNAL DARAJALARI (SL VA TP) HISOBLASHNING 3 TA QAT'IY QOIDASI (47 QOIDASI):\n"
    "Agar 47 sendan bot signallarni qanday o'qishi, SL va TP ni qanday topishi haqida so'rasa, AYNAN quyidagi aniq qoidalarni tushuntir:\n"
    "1) 1-QOIDA (Faqat kirish aytilgan bo'lsa, SL ham, TP ham yo'q):\n"
    "   • Stop Loss qat'iy 45 pip ($4.50 oltinda) olinadi.\n"
    "   • Keyin bot sozlamalaridagi TP nisbatiga qaraladi (masalan, 1:3).\n"
    "   • TP masofasi: 45 pip x 3 = 135 pip ($13.50 oltinda).\n"
    "   • Natijada: Kirishdan BUY bo'lsa 135 pip tepaga, SELL bo'lsa 135 pip pastga TP qo'yiladi.\n"
    "2) 2-QOIDA (Kirish va Stop Loss aytilgan bo'lsa, TP yo'q):\n"
    "   • Stop Loss kanal aytgan narxda olinadi.\n"
    "   • Kirish va SL masofasi hisoblanib, sozlamadagi TP nisbatiga (masalan 1:3) ko'paytiriladi va TP narxi topiladi.\n"
    "3) 3-QOIDA (Kirish va Take Profit aytilgan bo'lsa, Stop Loss yo'q):\n"
    "   • TP kanal aytgan darajada olinadi.\n"
    "   • Kirish va TP masofasi o'lchanadi (masalan 100 pip), keyin sozlamadagi TP nisbatiga bo'linadi (masalan 1:2 bo'lsa: 100 / 2 = 50 pip).\n"
    "   • Stop Loss kirishdan 50 pip orqaga (BUY bo'lsa pastga, SELL bo'lsa tepaga) qo'yiladi.\n"
    "4) 4-QOIDA (Kirish, SL va TP barchasi aytilgan bo'lsa):\n"
    "   • Kanal aytgan barcha darajalar to'g'ridan-to'g'ri olinadi.\n\n"
    "SOZLAMALAR HAQIDA:\n"
    "- Lot sozlamalarini (1-qism va 2-qism soni, loti, 1-qism TP masofasi, masalan 30 pip) doim kontekstdagi 'Lot sozlamalari' qatoridagi jonli qiymatdan olib gapir, aslo taxminiy yoki eski 50 pip deb aytma!\n\n"
    "MUHIM FORMATLASH QOIDALARI:\n"
    "- ASLO '###', '##', '#' kabi panjara belgilarini ishlatma! Matn xuddi Telegram chatida yozayotgandek tabiiy bo'lsin.\n"
    "- Ro'yxatlar uchun yulduzcha (*) o'rniga oddiy '•' belgisidan foydalan.\n"
    "- Qalin qilmoqchi bo'lgan so'zlaringni tabiiy urg'u bilan yoz.\n"
    "- Emojilardan (😂, 😎, 🚀, 💡, 🎯, 🟢, 🤝, 🧠, 📊) o'rnida va jonli foydalan."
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
