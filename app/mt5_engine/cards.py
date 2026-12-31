"""v6: Telegram kartochkalari (HTML). Engine hodisalari shu yerda formatlanadi."""
from __future__ import annotations

_REASON_UZ = {"TP": "TP da", "SL": "SL da", "MANUAL": "qo'lda", "OTHER": "boshqa sabab"}
_LINE = "━━━━━━━━━━━━━━━"


def _money(v: float) -> str:
    return f"{float(v or 0.0):+.2f}$"


def _pip(v: float) -> str:
    return f"{float(v or 0.0):+.1f} pip"


def open_card(sid: int, symbol: str, side: str, entry, sl, legs: list[dict]) -> str:
    lines = [f"📥 <b>Signal #{sid} · {symbol} {side}</b>", _LINE,
             f"Kirish: <b>{entry}</b> | SL: <b>{sl}</b>"]
    for l in legs:
        lines.append(f"• Lot {l['leg']} (TP{l['grp']}): {l['volume']} lot → TP {l['tp']}")
    return "\n".join(lines)


def leg_close_card(sid: int, leg: int, grp: int, reason: str, profit: float,
                   pips: float, exit_price, ticket) -> str:
    icon = {"TP": "✅", "SL": "🛑"}.get(reason, "ℹ️")
    return "\n".join([
        f"{icon} <b>Signal #{sid} · Lot {leg} (TP{grp})</b>",
        f"Lot {leg} — {_REASON_UZ.get(reason, reason)} yopildi",
        _LINE,
        f"Foyda: <b>{_money(profit)}</b> | {_pip(pips)}",
        f"Chiqish: {exit_price} | MT5 ticket #{ticket}",
    ])


def be_card(sid: int, target, tickets: list) -> str:
    return "\n".join([
        f"🛡 <b>Signal #{sid} · Breakeven</b>", _LINE,
        f"TP2 guruhi SL kirish narxiga ko'chirildi: <b>{target}</b>",
        "Tickets: " + ", ".join(f"#{t}" for t in tickets),
    ])


def be_failed_card(sid: int, attempts: int, detail: str) -> str:
    return "\n".join([
        f"🛑 <b>Signal #{sid} · BE bajarilmadi</b>", _LINE,
        f"{attempts} marta urinildi. QO'LDA tekshiring (MT5 da SL ni kirish narxiga qo'ying).",
        detail,
    ])


def result_card(sid: int, outcome: str, net: float, total_pips: float, legs: list[dict]) -> str:
    icon = {"WIN": "✅", "LOSS": "🛑"}.get(outcome, "➖")
    lines = [f"{icon} <b>Signal #{sid} natija · {outcome}</b>", _LINE]
    for l in legs:
        lines.append(f"• Lot {l['leg']} (TP{l['grp']}): {_REASON_UZ.get(l['reason'], l['reason'])} · "
                     f"{_pip(l['pips'])} · {_money(l['profit'])}")
    lines += [_LINE, f"Jami: <b>{_pip(total_pips)}</b> · <b>{_money(net)}</b>"]
    return "\n".join(lines)
