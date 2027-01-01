# -*- coding: utf-8 -*-
"""v14: USD YUQORI TA'SIRLI YANGILIKLAR (ForexFactory kalendari) + bozor jadvali.

v14 o'zgarishlari:
  • Bu hafta VA keyingi hafta kalendari (JSON, bo'lmasa XML) olinadi.
  • Yuklash async (httpx) — bot siklini bloklamaydi.
  • Yuklash xatosi "yangilik yo'q" deb yashirilmaydi: holat ko'rsatiladi.
  • Oxirgi muvaffaqiyatli ma'lumot 48 soatgacha ishlatiladi; undan keyin
    (kalendar umuman yuklanmasa) yangi savdo ehtiyot uchun to'xtatiladi + admin xabari.
  • Yangiliklar ekranida bozor holati, ochilish/yopilish va bayramlar ko'rsatiladi.
"""
from __future__ import annotations

import json
import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

TASHKENT = timezone(timedelta(hours=5))
_BASE = "https://nfs.faireconomy.media"
# Avval JSON, bo'lmasa XML (ikkalasi ham ForexFactory kalendari)
_FEEDS = [
    f"{_BASE}/ff_calendar_thisweek.json",
    f"{_BASE}/ff_calendar_thisweek.xml",
    f"{_BASE}/ff_calendar_nextweek.json",
    f"{_BASE}/ff_calendar_nextweek.xml",
]
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
# v19: ASOSIY manba — xoomar.com (kalitsiz, AQSH rasmiy agentliklari: BLS, BEA, Fed, DOL).
# Zaxira — ForexFactory (429 beradi, shuning uchun ikkinchi o'rinda).
_PRIMARY = "https://xoomar.com/api/markets/calendar?importance=high"

OK_TTL = 3600.0          # muvaffaqiyatli yangilash: 1 soat
RETRY_TTL = 900.0        # xato (429 ham): 15 daqiqa kutib qayta urinish
RATE_LIMIT_TTL = 1200.0  # v18: 429 bo'lsa: 20 daqiqa kutish (avval 1 soat)
STORE_COMPONENT = "news_calendar_v14"  # bazada saqlanadi — restartdan keyin ham qoladi
MAX_STALE = 48 * 3600.0  # shu vaqtdan keyin kesh "eskirgan" hisoblanadi

_STATE: dict = {
    "events": [],        # [{title, dt_utc, impact, week}]
    "ok_at": 0.0,        # oxirgi muvaffaqiyatli yuklash (time.time)
    "tried_at": 0.0,
    "err": "",
    "weeks": set(),      # muvaffaqiyatli olingan haftalar: "this", "next"
    "next_try": 0.0,     # shu vaqtgacha qayta so'rov yuborilmaydi (backoff)
    "loaded_db": False,
}


def _et_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")
    except Exception:  # noqa: BLE001
        return timezone(timedelta(hours=-5))


def _parse_json(raw: str) -> list[dict]:
    out = []
    for item in json.loads(raw):
        if str(item.get("country", "")).upper() != "USD":
            continue
        if str(item.get("impact", "")).lower() != "high":
            continue
        try:
            dt = datetime.fromisoformat(str(item.get("date")))
        except Exception:  # noqa: BLE001
            continue
        out.append({"title": item.get("title") or "USD High Impact",
                    "dt_utc": dt.astimezone(timezone.utc), "impact": "High"})
    return out


def _parse_xml(raw: bytes) -> list[dict]:
    out = []
    root = ET.fromstring(raw)
    et = _et_tz()
    for e in root.iter("event"):
        if (e.findtext("country") or "").strip().upper() != "USD":
            continue
        if (e.findtext("impact") or "").strip().lower() != "high":
            continue
        d = (e.findtext("date") or "").strip()
        t = (e.findtext("time") or "").strip().lower()
        try:
            base = datetime.strptime(d, "%m-%d-%Y")
            if t and t[:1].isdigit():
                tm = datetime.strptime(t, "%I:%M%p")
                base = base.replace(hour=tm.hour, minute=tm.minute)
            else:
                continue            # "All Day"/"Tentative" — vaqtsiz, o'tkazib yuboriladi
            dt = base.replace(tzinfo=et).astimezone(timezone.utc)
        except Exception:  # noqa: BLE001
            continue
        out.append({"title": e.findtext("title") or "USD High Impact",
                    "dt_utc": dt, "impact": "High"})
    return out


def _parse_xoomar(doc: dict) -> list[dict]:
    """xoomar.com javobi: {"data":[{eventName, scheduledAt (UTC), importance, ...}]}."""
    out = []
    for item in (doc.get("data") or []):
        if str(item.get("importance", "")).lower() != "high":
            continue
        try:
            dt = datetime.fromisoformat(str(item.get("scheduledAt")).replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        out.append({"title": item.get("eventName") or "USD High Impact",
                    "dt_utc": dt.astimezone(timezone.utc), "impact": "High"})
    return out


async def _fetch_all() -> tuple[list[dict], set[str], str]:
    import httpx
    events: list[dict] = []
    weeks: set[str] = set()
    errs: list[str] = []
    async with httpx.AsyncClient(timeout=10.0, headers=_UA, follow_redirects=True) as cl:
        # 1) xoomar.com — asosiy (oxirgi 7 kun + keyingi 30 kun)
        try:
            r = await cl.get(_PRIMARY)
            if r.status_code == 200:
                ev = _parse_xoomar(r.json())
                if ev:
                    return ev, {"this", "next"}, ""
                errs.append("xoomar=bo'sh")
            else:
                errs.append(f"xoomar={r.status_code}")
        except Exception as exc:  # noqa: BLE001
            errs.append(f"xoomar={type(exc).__name__}")
        # 2) zaxira: ForexFactory
        for url in _FEEDS:
            week = "next" if "nextweek" in url else "this"
            if week in weeks:
                continue  # shu hafta allaqachon olindi (JSON yoki XML)
            try:
                r = await cl.get(url)
                if r.status_code == 429:
                    errs.append(f"{url.rsplit('/', 1)[-1]}=429")
                    break  # limit — qolgan so'rovlarni yubormaymiz
                if r.status_code != 200:
                    errs.append(f"{url.rsplit('/', 1)[-1]}={r.status_code}")
                    continue
                parsed = _parse_json(r.text) if url.endswith(".json") else _parse_xml(r.content)
                events.extend(parsed)
                weeks.add(week)
            except Exception as exc:  # noqa: BLE001
                errs.append(f"{url.rsplit('/', 1)[-1]}={type(exc).__name__}")
    return events, weeks, "; ".join(errs)


async def _load_from_db() -> None:
    """Restart/deploydan keyin oxirgi muvaffaqiyatli kalendarni tiklaydi (429 ni kamaytiradi)."""
    if _STATE["loaded_db"]:
        return
    _STATE["loaded_db"] = True
    try:
        from app.database.session import async_session_factory
        from app.services.channel_store import load_json_log
        async with async_session_factory() as db:
            d = await load_json_log(db, STORE_COMPONENT)
        if d and d.get("events") and not _STATE["events"]:
            _STATE["events"] = [{"title": e["title"], "impact": "High",
                                 "dt_utc": datetime.fromisoformat(e["dt"])} for e in d["events"]]
            _STATE["ok_at"] = float(d.get("ok_at") or 0.0)
            _STATE["weeks"] = set(d.get("weeks") or [])
            logger.info("[NEWS] bazadan %s ta yangilik tiklandi", len(_STATE["events"]))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[NEWS] bazadan o'qish: %s", exc)


async def _save_to_db() -> None:
    try:
        from app.database.session import async_session_factory
        from app.services.channel_store import save_json_log
        data = {"ok_at": _STATE["ok_at"], "weeks": sorted(_STATE["weeks"]),
                "events": [{"title": e["title"], "dt": e["dt_utc"].isoformat()}
                           for e in _STATE["events"]]}
        async with async_session_factory() as db:
            await save_json_log(db, STORE_COMPONENT, data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[NEWS] bazaga yozish: %s", exc)


async def refresh_news(force: bool = False) -> bool:
    """Kalendarni yangilaydi. True — muvaffaqiyatli yuklandi (kamida bitta hafta).

    Har so'rovda qayta yuklanmaydi: muvaffaqiyatli bo'lsa 1 soat, xatoda 15 daqiqa,
    429 (limit) bo'lsa 1 soat kutiladi.
    """
    await _load_from_db()
    now = time.time()
    if not force:
        if _STATE["ok_at"] and now - _STATE["ok_at"] < OK_TTL:
            return True
        if now < _STATE["next_try"]:
            return bool(_STATE["ok_at"])
    _STATE["tried_at"] = now
    try:
        events, weeks, errs = await _fetch_all()
    except Exception as exc:  # noqa: BLE001
        events, weeks, errs = [], set(), f"{type(exc).__name__}: {exc}"
    if weeks:
        _STATE["events"] = events
        _STATE["ok_at"] = now
        _STATE["weeks"] = weeks
        _STATE["err"] = errs
        _STATE["next_try"] = now + OK_TTL
        logger.info("[NEWS] kalendar yangilandi: %s ta USD High, haftalar=%s",
                    len(events), sorted(weeks))
        await _save_to_db()
        return True
    _STATE["err"] = errs or "noma'lum xato"
    _STATE["next_try"] = now + (RATE_LIMIT_TTL if "=429" in errs else RETRY_TTL)
    logger.warning("[NEWS] kalendar yuklanmadi: %s", _STATE["err"])
    return bool(_STATE["ok_at"])


async def get_high_impact_news() -> list[dict]:
    await refresh_news()
    return list(_STATE["events"])


def calendar_status() -> tuple[bool, str]:
    """(ishonchli, matn). Ishonchli = so'nggi 48 soat ichida muvaffaqiyatli yuklangan."""
    if not _STATE["ok_at"]:
        return False, "kalendar hali yuklanmadi"
    age = time.time() - _STATE["ok_at"]
    when = datetime.fromtimestamp(_STATE["ok_at"], TASHKENT).strftime("%d.%m %H:%M")
    weeks = _STATE["weeks"]
    wtxt = "bu hafta" + (" + keyingi hafta" if "next" in weeks else " (keyingi hafta hali chiqmagan)")
    txt = f"kalendar yangilangan: {when} ({wtxt})"
    if age > MAX_STALE:
        return False, txt + " — ESKIRGAN"
    return True, txt


async def is_news_blocked(symbol: str = "XAUUSDT", window_minutes: int = 15) -> tuple[bool, str]:
    """(bloklanganmi, sabab). Oltin uchun, USD High yangilikdan ±window daqiqa."""
    sym = (symbol or "").upper()
    if not (sym.startswith("XAU") or "GOLD" in sym or "USD" in sym):
        return False, ""
    await refresh_news()
    ok, status = calendar_status()
    if not ok:
        # v17: kalendar yuklanmasa savdo TO'XTATILMAYDI — faqat ogohlantirish (log + xabar)
        logger.warning("[NEWS] kalendar yo'q — yangilik filtri ishlamayapti (%s)", status)
        return False, ""
    now_utc = datetime.now(timezone.utc)
    for ev in _STATE["events"]:
        diff_s = (now_utc - ev["dt_utc"]).total_seconds()
        if abs(diff_s) <= window_minutes * 60:
            ev_uz = ev["dt_utc"].astimezone(TASHKENT)
            if diff_s < 0:
                reason = f"{ev['title']} (Toshkent: {ev_uz:%H:%M}, {int(-diff_s // 60)} daqiqa qoldi)"
            else:
                reason = f"{ev['title']} (Toshkent: {ev_uz:%H:%M}, {int(diff_s // 60)} daqiqa oldin chiqdi)"
            return True, reason
    return False, ""


def _fmt_rel(diff_s: float) -> str:
    if diff_s > 0:
        m = int(diff_s // 60)
        return f"⏳ {m // 60}s {m % 60}d qoldi" if m >= 60 else f"⏳ {m} daqiqa qoldi"
    if abs(diff_s) <= 900:
        return "⚡️ DIQQAT: hozir (±15 daqiqa)"
    m = int(-diff_s // 60)
    return f"✅ {m // 60}s oldin o'tdi" if m >= 60 else f"✅ {m} daqiqa oldin"


async def format_news_schedule() -> str:
    """📰 Yangiliklar tugmasi: yangiliklar + bozor holati + jadval + bayramlar."""
    from app.services import gold_schedule as gs

    await refresh_news()
    now_utc = datetime.now(timezone.utc)
    now_uz = now_utc.astimezone(TASHKENT)
    lines = [f"🗓 <i>Hozir: {now_uz:%d.%m.%Y %H:%M} (Toshkent)</i>", ""]

    # --- 1) BOZOR HOLATI ---
    lines.append("🏦 <b>OLTIN (XAUUSD) BOZORI</b>")
    if gs.is_open(now_utc):
        cl = gs.next_close(now_utc)
        lines.append("🟢 <b>Hozir OCHIQ</b>")
        if cl:
            lines.append(f"   Yopilish: <code>{gs.to_tashkent(cl):%d.%m %H:%M}</code> (Toshkent)")
    else:
        nxt = gs.next_open(now_utc)
        lines.append("🔴 <b>Hozir YOPIQ</b>")
        lines.append(f"   Sabab: {gs.closed_reason(now_utc)}")
        lines.append(f"   Ochilish: <code>{gs.to_tashkent(nxt):%d.%m %H:%M}</code> (Toshkent)")
    lines.append("<b>Haftalik jadval:</b>")
    lines.append(gs.weekly_text(now_utc))
    hol = gs.holidays_upcoming(now_utc)
    if hol:
        lines.append("🎉 <b>Bayram (butun kun yopiq):</b> " +
                     ", ".join(datetime.strptime(h, "%Y-%m-%d").strftime("%d.%m.%Y") for h in hol[:5]))
    lines.append("")

    # --- 2) YANGILIKLAR ---
    ok, status = calendar_status()
    lines.append("📰 <b>AQSH MUHIM YANGILIKLARI (USD High Impact)</b>")
    lines.append(f"<i>{status}</i>")
    events = [e for e in _STATE["events"] if e["dt_utc"] >= now_utc - timedelta(hours=12)]
    events.sort(key=lambda e: e["dt_utc"])
    if not ok and not _STATE["events"]:
        lines.append("⚠️ Kalendar yuklanmadi — yangilik filtri ishlamayapti. Savdo to'xtatilmaydi, "
                     "lekin yangiliklarni o'zingiz tekshiring.")
    elif not events:
        lines.append("🟢 Yaqin kunlarda USD High Impact yangilik yo'q.")
    else:
        for ev in events[:12]:
            lines.append(f"🔹 <b>{ev['title']}</b>\n   🕒 <code>{ev['dt_utc'].astimezone(TASHKENT):%d.%m %H:%M}</code> — "
                         f"<i>{_fmt_rel((ev['dt_utc'] - now_utc).total_seconds())}</i>")
    if "next" not in _STATE["weeks"]:
        lines.append("<i>Keyingi hafta kalendari hali chiqmagan (odatda yakshanba).</i>")
    lines.append("")
    lines.append("💡 <i>Yuqori ta'sirli yangilikdan 15 daqiqa oldin va 15 daqiqa keyin "
                 "oltin bo'yicha yangi savdolar ochilmaydi.</i>")
    return "\n".join(lines)
