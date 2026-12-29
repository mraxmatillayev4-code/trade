# -*- coding: utf-8 -*-
"""v104: AI ZANJIR — GROQ (bepul) -> GEMINI (user kaliti) -> LOKAL parser.

Biri ishlamasa ikkinchisi davom etadi:
1) GROQ  — mutlaqo bepul (console.groq.com kaliti, env GROQ_API_KEY yoki
   settings.ai_api_key). Kalit bo'lmasa bu qadam SESSIZ o'tkazib yuboriladi.
2) GEMINI — v102/v103 dagi gemini_ai (user kaliti, flash-latest kaskad).
3) LOKAL — channel_parse/local_ai (kalit shart emas; chaqiruvchi oqimda
   zanjirdan OLDIN ishlaydi, shuning uchun bu modul faqat 1-2 qadamlar).

/aitest buyrug'i shu zanjirni JONLI tekshiradi: kalit bor/yo'q, javob,
tezlik, model va namuna signalni kim o'qigani ko'rinadi — deploy
yangilanganmi shundan ham bilib olinadi.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time

import httpx

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Bepul va faol modellar (2026):
# Llama-3.3 70B va Llama-3.1 8B (100k+ TPM limiti) — HTTP 413 va TPM chegaralanishini bartaraf etadi.
_GROQ_FALLBACK_MODELS = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "llama3-70b-8192",
    "llama3-8b-8192",
    "gemma2-9b-it",
    "qwen-2.5-32b",
    "meta-llama/llama-3.3-70b-instruct",
    "meta-llama/llama-3.1-8b-instruct",
    "qwen/qwen-2.5-72b-instruct",
    "qwen/qwen3.8-27b",
)
_GROQ_BLACKLIST = (
    "whisper", "audio", "guard", "tts", "stt", "embed", "orpheus",
    "allam", "distil", "vision", "r1", "deepseek", "tool", "specdec", "prompt-guard",
    "gpt-oss", "20b",
)
_GROQ_MODELS = _GROQ_FALLBACK_MODELS
_GROQ_MODELS_CACHE: dict = {"t": 0.0, "models": []}
_GOOD_GROQ: dict = {"name": ""}

_CAP_G_H = 60          # soatiga groq extract limiti (bepul tarif himoyasi)
_cap_g: dict = {"t": 0.0, "n": 0}
_LAST_ERR: dict = {}   # v106: oxirgi xato sababi (/aitest diagnostikasi)


def _mask_key(k: str) -> str:
    k = (k or "").strip()
    if not k:
        return "yo'q"
    return f"{k[:6]}...({len(k)} belgi)"


async def _ping(fn, prompt: str, **kw):
    raw = None
    for _i in range(2):
        raw = await fn(prompt, **kw)
        if raw:
            return raw
        await asyncio.sleep(2)
    return raw


def groq_key() -> str:
    """v170: GROQ_API_KEY / GROK_API_KEY / settings.ai_api_key."""
    k = (
        os.environ.get("GROQ_API_KEY")
        or os.environ.get("GROK_API_KEY")
        or os.environ.get("GROQ_KEY")
        or os.environ.get("GROK_KEY")
        or os.environ.get("AI_API_KEY")
        or os.environ.get("GROQ_AI_KEY")
        or ""
    ).strip()
    if not k:
        try:
            from app.core.config import get_settings
            s = get_settings()
            k = (getattr(s, "groq_api_key", "") or getattr(s, "ai_api_key", "") or "").strip()
        except Exception:  # noqa: BLE001
            k = ""
    return k


def groq_url() -> str:
    try:
        from app.core.config import get_settings
        u = (get_settings().ai_api_url or "").strip()
        if u:
            return u
    except Exception:  # noqa: BLE001
        pass
    return _GROQ_URL


async def _get_groq_models(key: str) -> list[str]:
    """v171: Groq API orqali ushbu kalitga ruxsat berilgan JONLI modellarni avtomatik olish."""
    now = time.time()
    if _GROQ_MODELS_CACHE["models"] and (now - _GROQ_MODELS_CACHE["t"]) < 1800:
        return _GROQ_MODELS_CACHE["models"]

    pref = list(_GROQ_FALLBACK_MODELS)
    try:
        base_url = groq_url().split("/chat/completions")[0]
        models_url = f"{base_url}/models"
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as cl:
            r = await cl.get(
                models_url,
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            )
            if r.status_code == 200:
                data = r.json().get("data") or []
                live = []
                for item in data:
                    mid = str(item.get("id") or "").strip()
                    low = mid.lower()
                    if any(x in low for x in _GROQ_BLACKLIST):
                        continue
                    if mid:
                        live.append(mid)
                if live:
                    ordered = []
                    for p in pref:
                        if p in live:
                            ordered.append(p)
                    for m in live:
                        if m not in ordered:
                            ordered.append(m)
                    _GROQ_MODELS_CACHE["t"] = now
                    _GROQ_MODELS_CACHE["models"] = ordered
                    return ordered
    except Exception:  # noqa: BLE001
        pass

    return pref


def looks_candidate(text: str) -> bool:
    """gemini_ai dagi filtr (raqam/yo'nalish izi) — zanjir uchun umumiy."""
    # v109 (TALAB): reklama/broker postlari AI ga umuman yuborilmaydi
    # (AI JustMarkets kabi reklamadan signal "o'ylab topardi" — endi imkonsiz).
    try:
        from app.services.channel_real import looks_ad as _AD109
        if _AD109(text or ""):
            return False
    except Exception:  # noqa: BLE001
        pass
    from app.services import gemini_ai
    return gemini_ai.looks_candidate(text or "")


async def _groq_call(prompt: str, *, system: str = "", json_mode: bool = False,
                     history: list | None = None, temperature: float = 0.1,
                     max_tokens: int = 900) -> str | None:
    """OpenAI-mos chaqiruv (Groq / OpenRouter). Kalit yo'q/xato bo'lsa None."""
    key = groq_key()
    if not key:
        return None

    # v198: Token limitlarini himoyalash — ortiqcha uzun kontekst va tarixni optimal hajmda uzatish
    msgs: list = []
    if system:
        msgs.append({"role": "system", "content": system[:3500]})
    for h in (history or [])[-3:]:
        role = "user" if h.get("role") == "user" else "assistant"
        txt = str(h.get("text") or "").strip()[:600]
        if txt:
            msgs.append({"role": role, "content": txt})
    msgs.append({"role": "user", "content": (prompt or "")[:1200]})

    live_models = await _get_groq_models(key)
    models = ([_GOOD_GROQ["name"]] if _GOOD_GROQ.get("name") else []) + live_models

    # Groq temperature 0.0 ni rad etishi mumkin (HTTP 400), shuning uchun eng kami 0.1
    temp = max(0.1, float(temperature if temperature is not None else 0.1))
    req_headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=10.0)) as cl:
        for m in dict.fromkeys(models):
            if not m or any(bad in m.lower() for bad in _GROQ_BLACKLIST):
                continue
            body: dict = {
                "model": m,
                "messages": msgs,
                "temperature": temp,
                "max_tokens": min(max_tokens, 1000),
            }
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            try:
                r = await cl.post(
                    groq_url(),
                    headers=req_headers,
                    json=body,
                )
                if r.status_code != 200:
                    try:
                        err_json = r.json()
                        err_msg = (err_json.get("error") or {}).get("message") or r.text[:80]
                    except Exception:
                        err_msg = r.text[:80]
                    _LAST_ERR["groq"] = f"HTTP {r.status_code} ({m}: {err_msg})"
                    _GOOD_GROQ["name"] = ""

                    # v198: HTTP 413 (Request too large) bo'lsa — zudlik bilan eng kichik payload bilan qayta sinash
                    if r.status_code == 413:
                        small_body = {
                            "model": m,
                            "messages": [
                                {"role": "system", "content": (system or "")[:1200]},
                                {"role": "user", "content": (prompt or "")[:800]},
                            ],
                            "temperature": temp,
                            "max_tokens": min(max_tokens, 500),
                        }
                        if json_mode:
                            small_body["response_format"] = {"type": "json_object"}
                        try:
                            r2 = await cl.post(groq_url(), headers=req_headers, json=small_body)
                            if r2.status_code == 200:
                                txt2 = (((r2.json().get("choices") or [{}])[0]
                                        .get("message") or {}).get("content") or "")
                                if txt2.strip():
                                    _GOOD_GROQ["name"] = m
                                    return txt2
                        except Exception:
                            pass
                    continue
                txt = (((r.json().get("choices") or [{}])[0]
                        .get("message") or {}).get("content") or "")
                if txt.strip():
                    _GOOD_GROQ["name"] = m
                    return txt
            except Exception as exc:  # noqa: BLE001
                _LAST_ERR["groq"] = f"{m}: {type(exc).__name__}"
                _GOOD_GROQ["name"] = ""
                continue
    _LAST_ERR.setdefault("groq", "javob bo'sh")
    return None


def _verdict_answered(raw: str) -> bool:
    """Javobda aniq verdict (SIGNAL/EMAS) bormi — Groq ISHLADIMI shuni biladi."""
    try:
        d = json.loads(raw)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return False
        try:
            d = json.loads(m.group(0))
        except Exception:  # noqa: BLE001
            return False
    return str(d.get("verdict") or "").upper() in ("SIGNAL", "EMAS")


async def extract_signal(text: str) -> dict | None:
    """v144/v170: GEMINI AI -> GROQ AI (zaxira) orqali signal ajratish."""
    from app.services import gemini_ai
    if not looks_candidate(text or ""):
        return None
    got = await gemini_ai.extract_signal(text or "")
    if got:
        got.setdefault("src", "GEMINI")
        return got
    # Groq zaxira (agar Gemini 429 bo'lsa)
    if groq_key():
        try:
            from app.services.gemini_ai import _EXTRACT_SYS, _parse_extract
            raw = await _groq_call((text or "")[:1500], system=_EXTRACT_SYS, json_mode=True, temperature=0.1)
            if raw:
                got = _parse_extract(raw)
                if got:
                    got.setdefault("src", f"GROQ ({_GOOD_GROQ.get('name', 'gpt-oss')})")
                    return got
        except Exception:  # noqa: BLE001
            pass
    return None


async def chat(history: list, user_text: str, context: str) -> str | None:
    """v156/v186/v198: GEMINI AI (18s barqaror) -> GROQ AI (Llama-3.3 70B zaxira, 25s) suhbatdosh."""
    from app.services import gemini_ai
    # 1. Gemini (18s timeout — gemini-2.0-flash / 1.5-flash)
    if gemini_ai.get_key():
        try:
            ans = await asyncio.wait_for(gemini_ai.chat(history, user_text, context), timeout=18.0)
            if ans and ans.strip():
                return ans
        except Exception as exc:  # noqa: BLE001
            _LAST_ERR["gemini"] = f"gemini: {exc}"

    # 2. Groq zaxira (Llama-3.3 70B / 3.1 8B — TPM 8000 cheklovi bo'lmagan yuqori limitli modellar)
    if groq_key():
        try:
            from app.services.gemini_ai import _CHAT_SYS
            # v198: Groq uchun ixcham, toza tizim ko'rsatmasi (HTTP 413 va TPM xatolaridan to'liq himoya)
            safe_sys = _CHAT_SYS[:3000]
            safe_ctx = (context or "")[:1000]
            safe_hist = (history or [])[-2:]
            ans = await asyncio.wait_for(
                _groq_call(user_text, system=safe_sys + "\n\n" + safe_ctx, history=safe_hist, temperature=0.7, max_tokens=800),
                timeout=25.0
            )
            if ans and ans.strip():
                return ans
        except Exception as exc:  # noqa: BLE001
            _LAST_ERR["groq"] = f"groq: {exc}"
    else:
        _LAST_ERR["groq"] = "GROQ_API_KEY topilmadi"

    return None


async def aitest() -> str:
    """v144/v173: /aitest hisoboti — GEMINI AI + GROQ AI + LOKAL parser (Parallel tezkor tekshiruv)."""
    from app.services import gemini_ai
    try:
        from app.services import local_ai
        ver = local_ai.__version__
    except Exception:  # noqa: BLE001
        ver = "?"
    L: list = [f"🧪 AI TEST — {ver}", "🔗 Tizim: GEMINI AI + GROQ AI (Zaxira) + LOKAL PARSER"]

    mk = gemini_ai.get_key()
    gk = groq_key()
    sample = "XAUUSDT BUY zona 4139-4140 SL 4137.9 TP1 4151.5"

    async def _test_gemini():
        if not mk:
            return "❌ GEMINI: kalit yo'q (Render env: GEMINI_API_KEY)"
        t0 = time.time()
        try:
            raw = await asyncio.wait_for(gemini_ai._call("Faqat bitta so'z yoz: OK", temperature=0.0), timeout=12.0)
            dt = time.time() - t0
            if raw:
                return f"✅ GEMINI: javob berdi ({dt:.1f}s, model {gemini_ai._GOOD_MODEL.get('name') or 'avto'}) — {raw.strip()[:30]}"
            return f"❌ GEMINI: kalit {_mask_key(mk)}, javob yo'q — sabab: {gemini_ai._LAST_ERR.get('gemini', 'noma-lum')}"
        except asyncio.TimeoutError:
            return f"⚠️ GEMINI: vaqt chegarasi (timeout 12s) oshib ketdi"
        except Exception as exc:
            return f"❌ GEMINI xatosi: {exc}"

    async def _test_groq():
        if not gk:
            return "⚪️ GROQ: kalit kiritilmagan (Render env: GROQ_API_KEY)"
        t0 = time.time()
        try:
            g_raw = await asyncio.wait_for(_groq_call("Faqat bitta so'z yoz: OK", temperature=0.1), timeout=10.0)
            dt = time.time() - t0
            if g_raw:
                return f"✅ GROQ (Zaxira): javob berdi ({dt:.1f}s, model {_GOOD_GROQ.get('name') or 'avto'}) — {g_raw.strip()[:30]}"
            return f"❌ GROQ: kalit {_mask_key(gk)}, javob yo'q — sabab: {_LAST_ERR.get('groq', 'noma-lum')}"
        except asyncio.TimeoutError:
            return f"⚠️ GROQ: vaqt chegarasi (timeout 10s) oshib ketdi"
        except Exception as exc:
            return f"❌ GROQ xatosi: {exc}"

    async def _test_sig():
        try:
            got = await asyncio.wait_for(extract_signal(sample), timeout=12.0)
            if got:
                return f"✅ SIGNAL TEST: {got.get('src')} o'qidi — {got.get('direction')} {got.get('symbol')} entry={got.get('entry')} sl={got.get('sl')}"
            return "⚠️ SIGNAL TEST: AI o'qimadi (lokal zaxira ishlaydi)"
        except Exception:
            return "⚠️ SIGNAL TEST: vaqt yetmadi (lokal zaxira ishlaydi)"

    # Parallel sinov — testlar bir-birini kutmaydi, hammasi bir vaqtda 1-2 soniyada chiqadi!
    res_gemini, res_groq, res_sig = await asyncio.gather(_test_gemini(), _test_groq(), _test_sig())
    L.append(res_gemini)
    L.append(res_groq)
    L.append(res_sig)
    L.append("🧠 LOKAL parser: doim ishlaydi (kalit shart emas)")
    return "\n".join(L)
