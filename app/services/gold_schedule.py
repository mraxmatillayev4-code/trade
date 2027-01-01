# -*- coding: utf-8 -*-
"""v13: XAUUSD (Exness) BOZOR JADVALI — yagona manba.

Exness serverlari UTC. XAUUSDm jadvali (Exness MT5 spetsifikatsiyasi, 2-noyabr 2026):
  • Haftalik: yakshanba 23:01 UTC da ochiladi, juma 21:58 UTC da yopiladi.
  • Kunlik tanaffus: 21:58–23:00 UTC (dushanba–payshanba).
  • AQSH yozgi vaqti (DST, mart 2-yakshanba – noyabr 1-yakshanba) da hamma
    vaqt 1 soat oldinga: yakshanba 22:01 UTC, juma 20:58 UTC, tanaffus 20:58–22:00.
Bayram kunlari (Exness yordam markazi ro'yxati) — butun kun yopiq deb olinadi.
Qo'shimcha bayramlar MARKET_HOLIDAYS_EXTRA env orqali (YYYY-MM-DD, vergul bilan).

Bu modul BOT ichidagi barcha "bozor ochiqmi" savollariga yagona javob beradi.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
PRE_OPEN_MIN = 10  # bozor ochilishidan necha daqiqa oldin bot tayyor turadi

# Exness bayram kunlari (UTC sana) — butun kun yopiq
_HOLIDAYS = {
    "2026-12-25", "2026-12-28", "2026-12-31",
    "2027-01-01",
}


def _extra_holidays() -> set[str]:
    raw = os.getenv("MARKET_HOLIDAYS_EXTRA", "") or ""
    return {x.strip() for x in raw.split(",") if x.strip()}


def _nth_sunday(year: int, month: int, n: int) -> datetime:
    d = datetime(year, month, 1, tzinfo=UTC)
    while d.weekday() != 6:
        d += timedelta(days=1)
    return d + timedelta(days=7 * (n - 1))


def us_dst(dt: datetime) -> bool:
    """AQSH DST: mart 2-yakshanba <= sana < noyabr 1-yakshanba (sana darajasida)."""
    y = dt.year
    start = _nth_sunday(y, 3, 2).date()
    end = _nth_sunday(y, 11, 1).date()
    return start <= dt.date() < end


def _to_utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _hm(h: int, m: int) -> int:
    return h * 60 + m


def is_open(now: datetime | None = None) -> bool:
    dt = _to_utc(now)
    if dt.strftime("%Y-%m-%d") in (_HOLIDAYS | _extra_holidays()):
        return False
    dst = us_dst(dt)
    shift = -60 if dst else 0
    fri_close = _hm(21, 58) + shift      # juma yopilish
    sun_open = _hm(23, 1) + shift        # yakshanba ochilish
    brk_start = _hm(21, 58) + shift      # kunlik tanaffus boshlanishi
    brk_end = _hm(23, 0) + shift         # kunlik tanaffus tugashi
    wd = dt.weekday()                    # 0=Dushanba ... 6=Yakshanba
    t = dt.hour * 60 + dt.minute
    if wd == 5:                          # shanba — yopiq
        return False
    if wd == 4 and t >= fri_close:       # juma kechasi — yopiq
        return False
    if wd == 6 and t < sun_open:         # yakshanba — ochilishgacha yopiq
        return False
    if wd in (0, 1, 2, 3) and brk_start <= t < brk_end:
        return False                     # kunlik tanaffus
    return True


def next_open(now: datetime | None = None) -> datetime:
    """Keyingi ochilish vaqti (UTC). Minut aniqligida qidiradi (10 kun ichida)."""
    dt = _to_utc(now).replace(second=0, microsecond=0)
    if is_open(dt):
        return dt
    probe = dt
    for _ in range(14 * 24 * 60):
        probe += timedelta(minutes=1)
        if is_open(probe):
            return probe
    return dt + timedelta(days=14)


def gate(now: datetime | None = None) -> tuple[bool, str, float]:
    """(faol_oynami, izoh, necha_soniyadan_keyin_uyg'onish).

    Faol oyna = bozor ochiq YOKI ochilishga PRE_OPEN_MIN daqiqa qolgan.
    Faol bo'lmasa, bot so'rov yubormaydi — oyna boshlanishigacha uxlaydi.
    """
    dt = _to_utc(now)
    if is_open(dt):
        return True, "bozor ochiq", 0.0
    nxt = next_open(dt)
    left = (nxt - dt).total_seconds()
    if left <= PRE_OPEN_MIN * 60:
        return True, f"bozor ochilishiga {int(left // 60)} daqiqa qoldi — tayyor", 0.0
    wake = left - PRE_OPEN_MIN * 60
    tash = nxt + timedelta(hours=5)
    return False, (f"bozor yopiq — keyingi ochilish {tash:%d.%m %H:%M} (Toshkent)"), wake


def next_close(now: datetime | None = None) -> datetime | None:
    """Joriy ochiq sessiyaning keyingi yopilish vaqti (UTC). Yopiq bo'lsa None."""
    dt = _to_utc(now).replace(second=0, microsecond=0)
    if not is_open(dt):
        return None
    probe = dt
    for _ in range(14 * 24 * 60):
        probe += timedelta(minutes=1)
        if not is_open(probe):
            return probe
    return None


def holidays_upcoming(now: datetime | None = None) -> list[str]:
    """Kelgusi bayram kunlari (YYYY-MM-DD), saralangan."""
    today = _to_utc(now).strftime("%Y-%m-%d")
    return sorted(d for d in (_HOLIDAYS | _extra_holidays()) if d >= today)


def to_tashkent(dt: datetime) -> datetime:
    return dt.astimezone(timezone(timedelta(hours=5)))


def weekly_text(now: datetime | None = None) -> str:
    """Toshkent vaqtida haftalik jadval (AQSH DST holatiga qarab).

    Exness UTC: ochilish yakshanba 23:01 UTC (yozda 22:01), yopilish juma 21:58 UTC
    (yozda 20:58), kunlik tanaffus 21:58–23:00 UTC (yozda 20:58–22:00).
    Toshkent = UTC+5, shuning uchun kun nomi 1 ga siljiydi.
    """
    dt = _to_utc(now)
    shift = -60 if us_dst(dt) else 0

    def tk(utc_min: int) -> str:
        m = (utc_min + shift + 300) % (24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}"

    open_t = tk(23 * 60 + 1)       # UTC yakshanba 23:01 -> Toshkent dushanba
    close_t = tk(21 * 60 + 58)     # UTC juma 21:58 -> Toshkent shanba
    brk_s = tk(21 * 60 + 58)
    brk_e = tk(23 * 60)
    return ("🟢 Ochiladi: dushanba ertalab " + open_t + " (Toshkent)\n"
            "   (Exness: yakshanba " + _hm_utc(23 * 60 + 1 + shift) + " UTC)\n"
            "🔴 Yopiladi: shanba ertalab " + close_t + " (Toshkent)\n"
            "   (Exness: juma " + _hm_utc(21 * 60 + 58 + shift) + " UTC)\n"
            "⏸ Kunlik tanaffus: har kuni " + brk_s + "–" + brk_e + " (Toshkent)")


def _hm_utc(minutes: int) -> str:
    m = minutes % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def closed_reason(now: datetime | None = None) -> str:
    """Yopiq bo'lsa sababi (bayram / hafta oxiri / kunlik tanaffus)."""
    dt = _to_utc(now)
    if dt.strftime("%Y-%m-%d") in (_HOLIDAYS | _extra_holidays()):
        return "bayram kuni — butun kun yopiq"
    if dt.weekday() in (5, 6) or (dt.weekday() == 4):
        return "hafta oxiri"
    return "kunlik tanaffus"
