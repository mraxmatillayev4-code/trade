"""Telegram kartochkalari (HTML). Barcha MT5 natijalari shu yerda formatlanadi.

v7: ochilish kartasi olib tashlandi (kanal kartasi yetarli). TP kartasi va yakuniy
karta MT5 kvitansiyasini (ticket, lot, foyda $, narx yo'li) o'z ichiga oladi.
"""
from __future__ import annotations

_LINE = "━━━━━━━━━━━━━━━━━━"


def _px(v) -> str:
    return f"{float(v or 0.0):,.2f}"


def _usd(v) -> str:
    return f"{float(v or 0.0):+.2f}$"


def _vol(v) -> str:
    return f"{float(v or 0.0):g}"


def _pip(v) -> str:
    v = float(v or 0.0)
    if abs(v - round(v)) < 0.05:
        return f"{round(v):+d} pip"
    return f"{v:+.1f} pip"


def _pip_short(v) -> str:
    v = float(v or 0.0)
    if abs(v - round(v)) < 0.05:
        return f"{round(v):+d}p"
    return f"{v:+.1f}p"


def _receipt_line(leg: int, ticket, volume, profit, open_px, exit_px) -> str:
    return (f"  • Lot {leg} [#{ticket} {_vol(volume)} lot]: {_usd(profit)} "
            f"({_px(open_px)} → {_px(exit_px)})")


def tp_card(sid: int, symbol: str, leg: int, grp: int, pips: float, profit: float,
            open_px, exit_px, ticket, volume, be: dict | None) -> str:
    """be: {"status": "ok"|"pending"|"failed", "target": float} yoki None (BE o'chirilgan/kerak emas)."""
    lines = [
        f"🎯 <b>№{sid} {symbol} — Exness: Lot {leg} TP{grp} da yopildi!</b>",
        _LINE,
        f"🎯 Natija: <b>{_pip(pips)}</b>",
        "🧾 Real Exness MT5 kvitansiyasi:",
        _receipt_line(leg, ticket, volume, profit, open_px, exit_px),
    ]
    if be:
        lines.append(_LINE)
        st = be.get("status")
        if st == "ok":
            lines.append(f"🛡 Lot 2 Stop Loss'i Breakeven (zararsiz: <b>{_px(be.get('target'))}</b>) "
                         "darajasiga o'tkazildi!")
            lines.append("📈 Lot 2 ochiq holda TP2 sari davom etmoqda.")
        elif st == "pending":
            lines.append("🛡 Lot 2 Breakeven: SL o'tkazilmoqda...")
        elif st == "closed":
            lines.append("ℹ️ Lot 2 BE dan oldin yopilgan — SL o'zgartirilmadi.")
        else:
            lines.append("⚠️ Lot 2 Breakeven o'rnatilmadi — <b>QO'LDA TEKSHIRING</b>")
    return "\n".join(lines)


def final_card(sid: int, symbol: str, side: str, outcome: str, reason: str, total_pips: float,
               net: float, legs: list[dict], balance: float | None) -> str:
    """legs: [{leg, ticket, volume, profit, pips, open, exit}]"""
    if outcome == "WIN":
        icon, word = "✅", "YUTDI"
    elif outcome == "LOSS":
        icon, word = "❌", "YUTQAZDI"
    else:
        icon, word = "🔵", "ZARARSIZ YOPILDI"
    side_txt = "🟢 BUY" if side == "BUY" else "🔴 SELL"
    per = ", ".join(f"Lot {l['leg']}: {_pip_short(l['pips'])}" for l in legs)
    lines = [
        f"{icon} <b>SIGNAL №{sid} — {word}</b>",
        _LINE,
        f"💰 <b>{symbol}</b> • {side_txt}",
        f"📌 Sabab: {reason}",
        f"🛑 Natija: <b>{_pip(total_pips)}</b> ({per})" if outcome == "LOSS"
        else f"🎯 Natija: <b>{_pip(total_pips)}</b> ({per})",
        _LINE,
        "🧾 Real Exness MT5 kvitansiyasi:",
    ]
    for l in legs:
        lines.append(_receipt_line(l["leg"], l["ticket"], l["volume"], l["profit"], l["open"], l["exit"]))
    lines.append(f"💵 Real Exness {'foydasi' if net >= 0 else 'zarari'}: <b>{_usd(net)}</b>")
    if balance is not None:
        lines.append(f"💳 Exness balansi: {balance:.2f}$")
    lines.append("⚡ <i>Real Exness MT5 savdosi bo'yicha hisoblandi.</i>")
    return "\n".join(lines)


def be_failed_card(sid: int, attempts: int, detail: str) -> str:
    return "\n".join([
        f"🛑 <b>№{sid} · BE bajarilmadi</b>", _LINE,
        f"{attempts} marta urinildi. <b>QO'LDA tekshiring</b> (MT5 da SL ni kirish narxiga qo'ying).",
        detail,
    ])
