"""Statistika va signal ro'yxatining chiroyli HTML matni (v30).

Bu modul aiogram yoki DB talab qilmaydi: faqat oddiy dict/list oladi va
Telegram HTML matnini qaytaradi. Shu sababli testlar uni to'g'ridan-to'g'ri
tekshira oladi. Telegram xabar limiti (4096 belgi) hisobga olingan.
"""
from __future__ import annotations

import html

TG_LIMIT = 4096
LINE = "━━━━━━━━━━━━━━━━━━━━━━━━"


def _esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


def progress_bar(pct: float, width: int = 10) -> str:
    """0..100 foizni █ / ░ belgilaridan iborat chiziq qiladi."""
    pct = max(0.0, min(100.0, float(pct or 0.0)))
    filled = round(pct / 100.0 * width)
    return "█" * filled + "░" * (width - filled)


def _table(rows: list[tuple[str, str]]) -> str:
    """Ikki ustunli tekislangan jadval (monospace <pre> ichida)."""
    if not rows:
        return ""
    kw = max(len(k) for k, _ in rows)
    vw = max(len(v) for _, v in rows)
    body = "\n".join(f"{k.ljust(kw)}  {v.rjust(vw)}" for k, v in rows)
    return f"<pre>{_esc(body)}</pre>"


def format_stats(data: dict) -> str:
    """Statistika matni.

    data kalitlari: total, wins, losses, breakeven, unfilled, win_rate (%),
    total_r, profit_factor, account (dict yoki None: login, server, balance,
    equity), channels (list: name, wins, losses).
    """
    wins = int(data.get("wins", 0))
    losses = int(data.get("losses", 0))
    be = int(data.get("breakeven", 0))
    unfilled = int(data.get("unfilled", 0))
    total = int(data.get("total", 0))
    wr = float(data.get("win_rate", 0.0))
    total_r = float(data.get("total_r", 0.0))
    pf = float(data.get("profit_factor", 0.0))

    out: list[str] = [
        "📈 <b>SAVDO STATISTIKASI</b>",
        LINE,
        "",
        f"🎯 <b>Win rate: {wr:.1f}%</b>",
        f"<code>{progress_bar(wr)}</code>  {wins} ✅  ·  {losses} 🛑",
        "",
    ]

    rows: list[tuple[str, str]] = [
        ("Jami signal", f"{total} ta"),
        ("Foyda (TP)", f"{wins} ta"),
        ("Stop (SL)", f"{losses} ta"),
    ]
    if be:
        rows.append(("Zararsiz", f"{be} ta"))
    if unfilled:
        rows.append(("Kirilmagan", f"{unfilled} ta"))
    if data.get("total_usd") is not None:
        rows.append(("Sof natija", f"{float(data['total_usd']):+.2f} $"))
    elif "total_r" in data:
        rows.append(("Jami R", f"{total_r:+.2f}R"))
    rows.append(("Profit factor", f"{pf:.2f}"))
    out.append(_table(rows))

    acc = data.get("account")
    if acc:
        out += [
            "",
            "💼 <b>EXNESS HISOB</b>",
            f"• Login: <code>{_esc(acc.get('login'))}</code> · {_esc(acc.get('server'))}",
            f"• Balans: <b>${float(acc.get('balance') or 0.0):,.2f}</b>"
            f"  ·  Equity: <b>${float(acc.get('equity') or 0.0):,.2f}</b>",
        ]

    channels = data.get("channels") or []
    if channels:
        out += ["", "📡 <b>KANALLAR</b>"]
        ch_rows = []
        for c in channels:
            w = int(c.get("wins", 0))
            l = int(c.get("losses", 0))
            decided = w + l
            c_wr = (w / decided * 100.0) if decided else 0.0
            name = str(c.get("name", ""))[:14]
            ch_rows.append((name, f"{w}W {l}L {c_wr:>3.0f}%"))
        out.append(_table(ch_rows))

    out += [
        "",
        LINE,
        "<i>Natijalar signallar ijrosi va tracking asosida hisoblandi.</i>",
    ]
    text = "\n".join(out)
    return text[:TG_LIMIT]


def format_signals(items: list[dict], totals: dict) -> str:
    """So'nggi signallar ro'yxati + oxirida jamlanma.

    items: har biri num_icon, d_icon, pair, direction, no, status_line,
           price_line, time_str, channel
    totals: tp_pips, tp_count, sl_pips, sl_count

    Limit oshsa, ro'yxatning oxirgi signallari tashlanadi (signal bloklari
    yarmidan kesilmaydi). Jamlanma (NATIJA) doim to'liq qoladi.
    """
    if not items:
        return f"🔥 <b>Signallar</b>\n{LINE}\nHozircha signallar yo'q."

    head = "\n".join(["🔥 <b>SO'NGGI SIGNALLAR</b>", LINE, ""])

    tp_pips = float(totals.get("tp_pips", 0.0))
    sl_pips = float(totals.get("sl_pips", 0.0))
    net = tp_pips - sl_pips
    sign = "+" if net >= 0 else ""
    icon = "🟢" if net >= 0 else "🔴"
    rows = [
        ("Jami TP", f"+{round(tp_pips)} pip ({int(totals.get('tp_count', 0))} ta)"),
        ("Jami SL", f"-{round(sl_pips)} pip ({int(totals.get('sl_count', 0))} ta)"),
        ("SOF FOYDA", f"{sign}{round(net)} pip"),
    ]
    footer = "\n".join([
        LINE,
        "📊 <b>NATIJA</b>",
        _table(rows),
        f"{icon} <b>Sof natija: {sign}{round(net)} pip</b>",
    ])

    blocks: list[str] = []
    for it in items:
        lines = [f"{it['num_icon']} {it['d_icon']} <b>{it['pair']} {_esc(it['direction'])}</b>"]
        if it.get("no"):
            lines[0] += f" · {it['no']}"
        lines.append(f"   {it['status_line']}")
        lines.append(f"   {it['price_line']}")
        meta = f"   📅 {_esc(it['time_str'])}"
        if it.get("channel"):
            meta += f"  ·  📡 {_esc(it['channel'])}"
        lines.append(meta)
        blocks.append("\n".join(lines))

    budget = TG_LIMIT - len(head) - len(footer) - 80
    kept: list[str] = []
    used = 0
    for b in blocks:
        if used + len(b) + 2 > budget:
            break
        kept.append(b)
        used += len(b) + 2
    dropped = len(blocks) - len(kept)

    body = "\n\n".join(kept)
    parts = [head + body]
    if dropped:
        parts.append(f"<i>… yana {dropped} ta signal ko'rsatilmadi</i>")
    parts.append(footer)
    return "\n\n".join(parts)
