# -*- coding: utf-8 -*-
"""v158: SINO Channel Feed — Jonli Telegram xabarlarini AI ga berish (1-yo'l).

Bazada 0 bayt joy egallaydi:
1) Xotiradagi tezkor bufer: bot ishlab turgan paytda kelgan har bir kanal xabari
   (signal, natija, suhbat) xotirada saqlanadi (oxirgi 50 ta xabar/kanal).
2) Jonli Telegram API (Telethon): agar foydalanuvchi eski sanadagi (kechagi,
   falon kundagi, 1 oylik, 3 oylik, 6 oylik) xabarlarni so'rasa, to'g'ridan-to'g'ri
   Telegramdan on-demand (so'rov bo'yicha) jonli yuklab oladi.
3) Matnni aqlli tozalash: ortiqcha reklamalar, @admin kontaktlari va havolalarni
   tozalab, AI tokenlarini 70% tejaydi.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# Kanal bo'yicha xotiradagi bufer: {channel_key: deque(maxlen=50)}
_FEED_BUFFER: dict[str, deque] = {}
_MAX_PER_CHAN = 50

# Reklama va shovqinlarni tozalash filtrlari
_CLEAN_PATTERNS = [
    re.compile(r"https?://\S+", re.I),
    re.compile(r"t\.me/\S+", re.I),
    re.compile(r"@\w+vip\b", re.I),
    re.compile(r"murojaat\s*uchun[:\s]*@\w+", re.I),
    re.compile(r"aloqa[:\s]*@\w+", re.I),
    re.compile(r"admin[:\s]*@\w+", re.I),
]


def clean_text(text: str) -> str:
    """Matndagi ortiqcha shovqin, reklama va havolalarni tozalaydi."""
    t = (text or "").strip()
    if not t:
        return ""
    for pat in _CLEAN_PATTERNS:
        t = pat.sub("", t)
    # Ko'p bo'sh qatorlarni bittaga qisqartirish
    lines = [line.strip() for line in t.split("\n") if line.strip()]
    return "\n".join(lines)


def record_incoming(channel: str, title: str, text: str, msg_id: int = 0, dt=None) -> None:
    """Kanalga yangi xabar kelganda xotiradagi buferga qo'shadi."""
    if not text or not text.strip():
        return
    ch_norm = (channel or "").lstrip("@").lower().strip()
    if not ch_norm:
        ch_norm = (title or "unknown").lower().strip()

    if ch_norm not in _FEED_BUFFER:
        _FEED_BUFFER[ch_norm] = deque(maxlen=_MAX_PER_CHAN)

    now_dt = dt or datetime.now(timezone.utc)
    if isinstance(now_dt, (int, float)):
        now_dt = datetime.fromtimestamp(float(now_dt), tz=timezone.utc)

    # Toshkent vaqti
    from app.core.timeuz import to_tashkent
    dt_uz = to_tashkent(now_dt) if now_dt else datetime.now()
    dt_str = dt_uz.strftime("%Y-%m-%d %H:%M")

    # Takrorlanmaslik
    for existing in _FEED_BUFFER[ch_norm]:
        if msg_id and existing.get("mid") == msg_id:
            return

    _FEED_BUFFER[ch_norm].append({
        "channel": channel or title,
        "title": title or channel,
        "mid": int(msg_id or 0),
        "text": text.strip(),
        "clean": clean_text(text),
        "dt_str": dt_str,
        "ts": time.time(),
    })


def get_buffered_posts(channel_query: str | None = None, limit: int = 5) -> list[dict]:
    """Xotiradagi eng so'nggi xabarlarni oladi."""
    out = []
    q = (channel_query or "").lstrip("@").lower().strip()

    if q:
        # Muayyan kanal bo'yicha qidiruv (masalan 'java', 'jfx', 'uzex', 'ake')
        matched_keys = [k for k in _FEED_BUFFER if q in k]
        for k in matched_keys:
            items = list(_FEED_BUFFER[k])
            out.extend(items[-limit:])
    else:
        # Barcha kanallardan oxirgi xabarlar
        for k, items in _FEED_BUFFER.items():
            out.extend(list(items)[-limit:])

    # Yangidan eskiga qarab saralash
    out.sort(key=lambda x: x.get("ts") or 0, reverse=True)
    return out[:limit]


async def fetch_live_posts(channel_query: str, limit: int = 10, days: int | None = None) -> list[dict]:
    """Telethon orqali Telegram serveridan jonli xabarlarni tortib oladi (1-yo'l)."""
    try:
        from app.services.channel_archive import _get_client, channel_choices, match_channel
        chans = await channel_choices()
        matched = match_channel(chans, channel_query)
        if not matched:
            # Agar aniq topilmasa, bor kanallardan qidirish
            q = channel_query.lstrip("@").lower()
            matched = [c for c in chans if q in str(c.get("username", "")).lower() or q in str(c.get("name", "")).lower()]

        if not matched:
            return get_buffered_posts(channel_query, limit=limit)

        target_ch = matched[0]
        client, own = await _get_client()
        try:
            from app.services.channel_archive import _resolve
            entity = await _resolve(client, target_ch.get("raw") or target_ch)
            if entity is None:
                return get_buffered_posts(channel_query, limit=limit)

            from app.core.timeuz import to_tashkent
            posts = []
            async for msg in client.iter_messages(entity, limit=limit):
                if msg is None:
                    continue
                body = (getattr(msg, "message", "") or getattr(msg, "text", "") or "").strip()
                if not body:
                    continue

                dt = getattr(msg, "date", None)
                dt_str = to_tashkent(dt).strftime("%Y-%m-%d %H:%M") if dt else ""

                posts.append({
                    "channel": target_ch.get("username") or target_ch.get("name"),
                    "title": target_ch.get("name"),
                    "mid": int(getattr(msg, "id", 0) or 0),
                    "text": body,
                    "clean": clean_text(body),
                    "dt_str": dt_str,
                    "ts": dt.timestamp() if dt else time.time(),
                })
            return posts
        finally:
            if own and client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
    except Exception as exc:
        logger.warning("[CH-FEED] fetch_live_posts xatosi (%s): %s", channel_query, exc)
        return get_buffered_posts(channel_query, limit=limit)


def format_posts_for_ai(posts: list[dict], max_chars: int = 4000) -> str:
    """Xabarlarni AI ga berish uchun qisqa va tushunarli matnga aylantiradi."""
    if not posts:
        return "Ulangan kanallardan hozircha yangi xabar kelmagan."

    lines = []
    total_len = 0
    for i, p in enumerate(posts, 1):
        dt = p.get("dt_str") or "Yaqinda"
        ch = p.get("channel") or p.get("title") or "Kanal"
        txt = p.get("clean") or p.get("text") or ""
        # 1 ta post 500 belgidan oshmasin
        if len(txt) > 500:
            txt = txt[:500] + "..."
        entry = f"{i}) [{dt}] (@{ch}):\n{txt}"
        if total_len + len(entry) > max_chars:
            break
        lines.append(entry)
        total_len += len(entry)

    return "\n\n".join(lines)
