# -*- coding: utf-8 -*-
"""v189: RED FOLDER YANGILIKLAR FILTRI (High-Impact Economic News Filter).

Oltin (XAUUSD) uchun AQSHning eng muhim yangiliklari (CPI, NFP, FOMC, GDP,
Foiz stavkasi, Ishsizlik) oldidan va keyin 15 daqiqa davomida savdoni to'xtatadi.
ForexFactory rasmiy kalendaridan avtomatik olinadi va keshlanadi.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.request
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

# Kesh: soatiga 1 marta yangilanadi
_NEWS_CACHE: dict = {"events": [], "ts": 0.0}
CACHE_TTL = 3600.0  # 1 soat


async def get_high_impact_news() -> list[dict]:
    """Haftalik yuqori ta'sirli (High Impact) USD yangiliklari ro'yxati."""
    now_ts = time.time()
    if (now_ts - _NEWS_CACHE["ts"]) < CACHE_TTL and _NEWS_CACHE["ts"] > 0:
        return _NEWS_CACHE["events"]

    url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            high_usd = []
            for item in data:
                if str(item.get("country", "")).upper() == "USD" and str(item.get("impact", "")).lower() == "high":
                    # Sana formatini parse qilish: "2026-12-23T08:30:00-05:00"
                    raw_dt = item.get("date")
                    if raw_dt:
                        try:
                            # fromisoformat
                            dt_obj = datetime.fromisoformat(raw_dt)
                            high_usd.append({
                                "title": item.get("title") or "USD High Impact News",
                                "dt_utc": dt_obj.astimezone(timezone.utc),
                                "impact": item.get("impact"),
                            })
                        except Exception:
                            continue

            _NEWS_CACHE["events"] = high_usd
            _NEWS_CACHE["ts"] = now_ts
            logger.info("[NEWS-FILTER] ForexFactory dan %s ta USD High-Impact yangilik olindi", len(high_usd))
            return high_usd
    except Exception as exc:  # noqa: BLE001
        _NEWS_CACHE["ts"] = now_ts  # v5: xatoda ham TTL kutamiz (429 ni takrorlamaslik)
        logger.warning("[NEWS-FILTER] Yangiliklar kalendarini yuklash xatosi: %s", exc)
        return _NEWS_CACHE.get("events") or []


async def format_news_schedule() -> str:
    """v192: Iqtisodiy yangiliklar jadvalini chiroyli HTML formatida tayyorlaydi."""
    tashkent_tz = timezone(timedelta(hours=5))
    events = await get_high_impact_news()
    now_utc = datetime.now(timezone.utc)
    now_uz = now_utc.astimezone(tashkent_tz)

    lines = [
        "📰 <b>AQSHNING MUHIM IQTISODIY YANGILIKLARI (USD High Impact):</b>",
        f"🗓 <i>Joriy vaqt: {now_uz.strftime('%Y-%m-%d %H:%M')} (Toshkent vaqti)</i>\n",
    ]

    if not events:
        lines.append("🟢 Yaqin kunlarda Oltin (XAUUSD) uchun qizil papkali (High Impact) yangiliklar yo'q. Bozor tinch.")
    else:
        for ev in events:
            ev_dt = ev["dt_utc"]
            ev_uz = ev_dt.astimezone(tashkent_tz)
            diff_s = (ev_dt - now_utc).total_seconds()

            if diff_s > 0:
                mins_left = int(diff_s / 60)
                hours_left = mins_left // 60
                rem_mins = mins_left % 60
                time_str = f"⏳ {hours_left}s {rem_mins}d qoldi" if hours_left else f"⏳ {mins_left} daqiqa qoldi"
                icon = "🔴"
            elif abs(diff_s) <= 900:  # 15 daqiqa
                time_str = "⚡️ DIQQAT: Hozir yangilik vaqti (±15 daqiqa)!"
                icon = "⚠️"
            else:
                mins_ago = int(abs(diff_s) / 60)
                hours_ago = mins_ago // 60
                time_str = f"✅ {hours_ago}s oldin o'tdi" if hours_ago else f"✅ {mins_ago} daqiqa oldin"
                icon = "⚪️"

            lines.append(f"{icon} <b>{ev['title']}</b>\n   🕒 <code>{ev_uz.strftime('%d-%b %H:%M')}</code> — <i>{time_str}</i>")

    lines.append("\n💡 <i>Eslatma: Qizil papkali yangilik chiqishidan 15 daqiqa oldin va 15 daqiqa keyin bot Oltin (XAUUSD) bo'yicha yangi savdolarni xavfsizlik uchun avtomatik to'xtatib turadi.</i>")
    return "\n".join(lines)


async def is_news_blocked(symbol: str = "XAUUSDT", window_minutes: int = 15) -> tuple[bool, str]:
    """(bloklanganmi: bool, sabab: str).

    Agar Oltin (XAU) bo'lsa va 15 daqiqa oldin/keyin AQSHning kuchli yangiligi bo'lsa,
    bloklanadi va yangilik nomi qaytariladi.
    """
    sym = (symbol or "").upper()
    # Faqat Oltin (XAU) yoki USD ga bog'liq aktivlar uchun tekshiriladi
    if not (sym.startswith("XAU") or "GOLD" in sym or "USD" in sym):
        return False, ""

    events = await get_high_impact_news()
    if not events:
        return False, ""

    now_utc = datetime.now(timezone.utc)
    tashkent_tz = timezone(timedelta(hours=5))

    for ev in events:
        ev_dt = ev["dt_utc"]
        diff_s = (now_utc - ev_dt).total_seconds()
        # window_minutes oldin va window_minutes keyin
        # diff_s < 0 -> yangilikka hali vaqt bor (masalan -600s = 10 daqiqa qoldi)
        # diff_s > 0 -> yangilik chiqdi (masalan +300s = 5 daqiqa o'tdi)
        if abs(diff_s) <= (window_minutes * 60):
            ev_uz = ev_dt.astimezone(tashkent_tz)
            if diff_s < 0:
                mins_left = int(abs(diff_s) / 60)
                reason = f"{ev['title']} (Toshkent vaqti: {ev_uz.strftime('%H:%M')}, {mins_left} daqiqa qoldi)"
            else:
                mins_ago = int(diff_s / 60)
                reason = f"{ev['title']} (Toshkent vaqti: {ev_uz.strftime('%H:%M')}, {mins_ago} daqiqa oldin chiqdi)"
            return True, reason

    return False, ""
