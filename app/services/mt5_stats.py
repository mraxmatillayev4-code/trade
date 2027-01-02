"""Statistika — faqat MT5 (Exness) kvitansiyalaridan (mt5_engine trades jadvali).

Virtual (paper) hisob bu yerda ishtirok etmaydi.
"""
from __future__ import annotations

from app.mt5_engine.models import Outcome
from app.mt5_engine.store import Store
from app.services.mt5_engine_adapter import new_store_path


def summarize(rows: list[dict]) -> dict:
    """Yopilgan MT5 savdolaridan statistika. Sof funksiya — testlanadi."""
    wins = [r for r in rows if r.get("outcome") == Outcome.WIN.value]
    losses = [r for r in rows if r.get("outcome") == Outcome.LOSS.value]
    be = [r for r in rows if r.get("outcome") == Outcome.BREAKEVEN.value]
    decided = len(wins) + len(losses)
    gross_win = sum(float(r.get("net_profit") or 0.0) for r in wins)
    gross_loss = abs(sum(float(r.get("net_profit") or 0.0) for r in losses))
    net = sum(float(r.get("net_profit") or 0.0) for r in rows)
    return {
        "total": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": len(be),
        "win_rate": round(len(wins) / decided * 100.0, 2) if decided else 0.0,
        "total_usd": round(net, 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else 0.0,
        "total_pips": round(sum(float(r.get("pips") or 0.0) for r in rows), 1),
    }


def load_summary() -> dict:
    """MT5 store'dan statistikani o'qiydi."""
    store = Store(new_store_path())
    try:
        return summarize(store.closed_trades())
    finally:
        store.close()


def trade_money_map(signal_ids: list[int]) -> dict[int, float]:
    """signal_id -> MT5 sof natija ($). Faqat yopilgan bitimlar."""
    wanted = {int(i) for i in signal_ids}
    store = Store(new_store_path())
    try:
        return {
            int(r["signal_id"]): float(r.get("net_profit") or 0.0)
            for r in store.closed_trades()
            if int(r["signal_id"]) in wanted
        }
    finally:
        store.close()
