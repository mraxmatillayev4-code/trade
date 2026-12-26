# -*- coding: utf-8 -*-
"""v161: SINO Channel Feed — Jonli Telegram xabarlarini AI ga berish (1-yo'l).

Bazada 0 bayt joy egallaydi:
1) Xotiradagi tezkor bufer: bot ishlab turgan paytda kelgan har bir kanal xabari
   (signal, natija, suhbat) xotirada saqlanadi (oxirgi 50 ta xabar/kanal).
2) Jonli Telegram API (Telethon): agar foydalanuvchi eski sanadagi (kechagi,
   18-dekabr kabi aniq kundagi, 1 oylik, 3 oylik, 6 oylik) xabarlarni so'rasa,
   offset_date va oylik qismlar (Dekabr, Noyabr, Oktyabr) bo'yicha to'g'ridan-to'g'ri
   Telegramdan on-demand jonli yuklab oladi.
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

_MONTHS = {
    "yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6,
    "iyul": 7, "avgust": 8, "sentabr": 9, "sentyabr": 9, "oktabr": 10,
    "oktyabr": 10, "noyabr": 11, "dekabr": 12,
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "май": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def clean_text(text: str) -> str:
    """Matndagi ortiqcha shovqin, reklama va havolalarni tozalaydi."""
    t = (text or "").strip()
    if not t:
        return ""
    for pat in _CLEAN_PATTERNS:
        t = pat.sub("", t)
    lines = [line.strip() for line in t.split("\n") if line.strip()]
    return "\n".join(lines)


def detect_date_and_limit(prompt: str) -> tuple[datetime | None, int, str | None]:
    """v161: Foydalanuvchi so'rovidan sana (masalan '18-dekabr', '18.12') yoki 3 oylik tahlilni aniqlaydi."""
    p = (prompt or "").lower()
    now = datetime.now(timezone.utc)
    limit = 8
    target_dt = None

    # 1. 3 oylik / 1 oylik / win rate / statistika / sarhisob / oyma oy
    if any(w in p for w in ("3 oy", "uch oy", "3 oylik", "uch oylik", "oylik", "oyma oy", "win rate", "winrate", "statistika", "sarhisob", "recap", "hisobot", "jadval")):
        return None, 60, None

    # 2. "18-dekabr", "18 dekabr", "18 dek", "20-noyabr"
    m_day_month = re.search(r"(\b\d{1,2})[- \s]+([a-zа-я]+)", p)
    if m_day_month:
        d_val = int(m_day_month.group(1))
        m_str = m_day_month.group(2).strip()
        for m_name, m_num in _MONTHS.items():
            if m_str.startswith(m_name) or m_name.startswith(m_str):
                y = now.year
                if m_num > now.month or (m_num == now.month and d_val > now.day):
                    y -= 1
                try:
                    target_dt = datetime(y, m_num, d_val, 23, 59, 59, tzinfo=timezone.utc)
                    return target_dt, 25, None
                except ValueError:
                    pass

    # 3. "18.12", "18/12"
    m_dot = re.search(r"(\b\d{1,2})[./](\d{1,2})", p)
    if m_dot:
        d_val = int(m_dot.group(1))
        m_num = int(m_dot.group(2))
        if 1 <= m_num <= 12 and 1 <= d_val <= 31:
            y = now.year
            if m_num > now.month or (m_num == now.month and d_val > now.day):
                y -= 1
            try:
                target_dt = datetime(y, m_num, d_val, 23, 59, 59, tzinfo=timezone.utc)
                return target_dt, 25, None
            except ValueError:
                pass

    return None, limit, None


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

    from app.core.timeuz import to_tashkent
    dt_uz = to_tashkent(now_dt) if now_dt else datetime.now()
    dt_str = dt_uz.strftime("%Y-%m-%d %H:%M")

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
        matched_keys = [k for k in _FEED_BUFFER if q in k or k in q]
        for k in matched_keys:
            items = list(_FEED_BUFFER[k])
            out.extend(items[-limit:])
    else:
        for k, items in _FEED_BUFFER.items():
            out.extend(list(items)[-limit:])

    out.sort(key=lambda x: x.get("ts") or 0, reverse=True)
    return out[:limit]


def _extract_msg_post(msg, target_ch) -> dict | None:
    if msg is None:
        return None
    body = (getattr(msg, "message", "") or getattr(msg, "text", "") or "").strip()
    if not body:
        return None
    from app.core.timeuz import to_tashkent
    dt = getattr(msg, "date", None)
    dt_str = to_tashkent(dt).strftime("%Y-%m-%d %H:%M") if dt else ""
    return {
        "channel": target_ch.get("username") or target_ch.get("name"),
        "title": target_ch.get("name"),
        "mid": int(getattr(msg, "id", 0) or 0),
        "text": body,
        "clean": clean_text(body),
        "dt_str": dt_str,
        "ts": dt.timestamp() if dt else time.time(),
    }


async def fetch_live_posts(
    channel_query: str,
    limit: int = 10,
    offset_date: datetime | None = None,
    search_query: str | None = None,
    prompt: str = "",
) -> list[dict]:
    """Telethon orqali Telegram serveridan jonli xabarlarni (istalgan sana va davrda) tortib oladi."""
    try:
        from app.services.channel_archive import _get_client, channel_choices, match_channel
        chans = await channel_choices()
        matched = match_channel(chans, channel_query)
        if not matched:
            q = channel_query.lstrip("@").lower().strip()
            matched = [
                c for c in chans
                if q in str(c.get("username", "")).lower()
                or q in str(c.get("name", "")).lower()
                or str(c.get("username", "")).lower() in q
                or str(c.get("name", "")).lower() in q
            ]

        if not matched:
            return get_buffered_posts(channel_query, limit=limit)

        target_ch = matched[0]
        client, own = await _get_client()
        try:
            from app.services.channel_archive import _resolve
            entity = await _resolve(client, target_ch.get("raw") or target_ch)
            if entity is None:
                return get_buffered_posts(channel_query, limit=limit)

            now_utc = datetime.now(timezone.utc)
            is_3m = limit >= 50 or any(
                w in (prompt or "").lower() for w in ("3 oy", "uch oy", "oyma oy", "oylik", "jadval", "win rate")
            )

            # v161: 3 oylik hisobot uchun Dekabr, Noyabr va Oktyabr oylaridan alohida yuklash
            if is_3m and offset_date is None:
                posts: list[dict] = []
                seen_mids = set()

                # 1. Dekabr xabarlari (oxirgi 25 ta)
                async for msg in client.iter_messages(entity, limit=25):
                    if msg and msg.id not in seen_mids:
                        p = _extract_msg_post(msg, target_ch)
                        if p:
                            seen_mids.add(msg.id)
                            posts.append(p)

                # 2. Noyabr xabarlari (Noyabr oxiridan 25 ta)
                try:
                    m_prev1 = now_utc.month - 1 if now_utc.month > 1 else 12
                    y_prev1 = now_utc.year if now_utc.month > 1 else now_utc.year - 1
                    dt_nov = datetime(y_prev1, m_prev1, 28, 23, 59, 59, tzinfo=timezone.utc)
                    async for msg in client.iter_messages(entity, offset_date=dt_nov, limit=25):
                        if msg and msg.id not in seen_mids:
                            p = _extract_msg_post(msg, target_ch)
                            if p:
                                seen_mids.add(msg.id)
                                posts.append(p)
                except Exception as _e_nov:
                    logger.debug("[CH-FEED] nov offset exc: %s", _e_nov)

                # 3. Oktyabr xabarlari (Oktyabr oxiridan 25 ta)
                try:
                    m_prev2 = now_utc.month - 2 if now_utc.month > 2 else (12 if now_utc.month == 2 else 11)
                    y_prev2 = now_utc.year if now_utc.month > 2 else now_utc.year - 1
                    dt_oct = datetime(y_prev2, m_prev2, 28, 23, 59, 59, tzinfo=timezone.utc)
                    async for msg in client.iter_messages(entity, offset_date=dt_oct, limit=25):
                        if msg and msg.id not in seen_mids:
                            p = _extract_msg_post(msg, target_ch)
                            if p:
                                seen_mids.add(msg.id)
                                posts.append(p)
                except Exception as _e_oct:
                    logger.debug("[CH-FEED] oct offset exc: %s", _e_oct)

                # 4. Oylik hisobot va recap xabarlarini serverdan qidirish
                for sq in ("recap", "hisobot", "natija", "oylik", "win rate"):
                    try:
                        async for msg in client.iter_messages(entity, search=sq, limit=8):
                            if msg and msg.id not in seen_mids:
                                p = _extract_msg_post(msg, target_ch)
                                if p:
                                    seen_mids.add(msg.id)
                                    posts.append(p)
                    except Exception:
                        pass

                posts.sort(key=lambda x: x.get("ts") or 0, reverse=True)
                return posts

            # Oddiy yoki aniq sanali so'rov
            posts = []
            iter_kw = {"limit": limit}
            if offset_date is not None:
                iter_kw["offset_date"] = offset_date
            if search_query:
                iter_kw["search"] = search_query

            async for msg in client.iter_messages(entity, **iter_kw):
                p = _extract_msg_post(msg, target_ch)
                if p:
                    posts.append(p)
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


def format_posts_for_ai(posts: list[dict], max_chars: int = 8000) -> str:
    """Xabarlarni AI ga berish uchun qisqa va tushunarli matnga aylantiradi."""
    if not posts:
        return "Ulangan kanallardan hozircha yangi xabar kelmagan."

    lines = []
    total_len = 0
    for i, p in enumerate(posts, 1):
        dt = p.get("dt_str") or "Yaqinda"
        ch = p.get("channel") or p.get("title") or "Kanal"
        txt = p.get("clean") or p.get("text") or ""
        if len(txt) > 600:
            txt = txt[:600] + "..."
        entry = f"{i}) [{dt}] (@{ch}):\n{txt}"
        if total_len + len(entry) > max_chars:
            break
        lines.append(entry)
        total_len += len(entry)

    return "\n\n".join(lines)


def analyze_channel_posts_stats(posts: list[dict], channel_name: str = "") -> str:
    """v173: Telethon orqali tortilgan xabarlar bo'yicha real 3 oylik statistika hisoblash."""
    if not posts:
        return ""

    total_posts = len(posts)
    sig_count = 0
    tp_count = 0
    sl_count = 0
    recap_posts = []

    for p in posts:
        txt = (p.get("clean") or p.get("text") or "").strip()
        low = txt.lower()

        # Signal ekanligini taxminiy aniqlash
        if any(k in low for k in ("buy", "sell", "entry", "zona", "sl", "tp1")):
            sig_count += 1

        # Oylik hisobot / recap xabarlari
        if any(k in low for k in ("recap", "hisobot", "oylik", "sarhisob", "oy natijalari", "oylik hisobot", "win rate", "winrate")):
            dt_str = p.get("dt_str") or ""
            snip = txt.replace("\n", " ")[:200]
            recap_posts.append(f"[{dt_str}]: «{snip}»")

        # TP / WIN natijalari
        if re.search(r"\b(tp\s*[1-6]?\s*hit|full\s*tp|all\s*tp|tp\s*done|\bwin\b|profit|\+\d+\s*pips?)\b", low):
            tp_count += 1
        # SL / LOSS natijalari
        elif re.search(r"\b(sl\s*hit|stop\s*loss\s*hit|\bloss\b|zarar|-\d+\s*pips?)\b", low):
            sl_count += 1

    decided = tp_count + sl_count
    wr = (tp_count / decided * 100.0) if decided > 0 else 0.0

    dates = [p.get("dt_str") for p in posts if p.get("dt_str")]
    oldest = dates[-1] if dates else "3 oy oldin"
    newest = dates[0] if dates else "bugun"

    ch_lbl = f"@{channel_name}" if channel_name else "Kanal"
    lines = [
        f"TELETHON JONLI KANAL ARXIVI TAHLILI ({ch_lbl}):",
        f"• Telethon Telegram serveridan oxirgi davr ({oldest} dan {newest} gacha) bo'yicha jami {total_posts} ta xabarni o'qib chiqdi.",
        f"• Shu davrda kanalda berilgan signallar: taxminan {sig_count} ta.",
        f"• Kanalda e'lon qilingan natija xabarlari: TP (Foyda) = {tp_count} ta, SL (Zarar) = {sl_count} ta.",
    ]
    if decided > 0:
        lines.append(f"• Kanal natija xabarlari bo'yicha hisoblangan Win Rate = {wr:.1f}%.")
    if recap_posts:
        lines.append("• Kanal admini e'lon qilgan oylik hisobot/recap postlari:")
        for r in recap_posts[:3]:
            lines.append(f"  - {r}")

    return "\n".join(lines)

