"""MT5 da yopilgan bitimlarni Signal jadvaliga o'tkazadi (kartalar va tarix uchun).

Manba: mt5_engine store (trades/legs). Bir marta yoziladi: result bo'sh bo'lgan signallar.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.core.enums import SignalStatus
from app.core.logging import get_logger
from app.database.models.signal import Signal
from app.mt5_engine.store import Store
from app.services.mt5_engine_adapter import new_store_path

logger = get_logger("mt5_signal_sync")

_STATUS = {
    "WIN": SignalStatus.TP2_HIT,
    "LOSS": SignalStatus.SL_HIT,
    "BREAKEVEN": SignalStatus.BREAKEVEN,
}


def mt5_r_multiple(trade: dict) -> float:
    """Bitim natijasi R da: pips / (kirish-SL masofasi pips da). Sof funksiya."""
    entry = float(trade.get("entry") or 0.0)
    sl = float(trade.get("sl") or 0.0)
    pip = float(trade.get("pip_size") or 0.0)
    if not entry or not sl or pip <= 0:
        return 0.0
    risk_pips = abs(entry - sl) / pip
    if risk_pips <= 0:
        return 0.0
    return float(trade.get("pips") or 0.0) / risk_pips


def _last_exit(legs: list[dict]) -> float | None:
    prices = [float(l["exit_price"]) for l in legs if l.get("exit_price") is not None]
    return prices[-1] if prices else None


def _reason(legs: list[dict]) -> str:
    reasons = [str(l.get("close_reason") or "") for l in legs if l.get("close_reason")]
    return (reasons[-1] if reasons else "MT5 yopildi")[:24]


async def sync_closed_signals(session) -> int:
    """MT5 da yopilgan, lekin natijasi hali yozilmagan signallarni yangilaydi."""
    store = Store(new_store_path())
    try:
        closed = store.closed_trades()
        legs_by = {int(t["signal_id"]): store.get_legs(int(t["signal_id"])) for t in closed}
    finally:
        store.close()
    if not closed:
        return 0

    by_id = {int(t["signal_id"]): t for t in closed}
    sigs = (await session.execute(
        select(Signal).where(Signal.id.in_(list(by_id)), Signal.result.is_(None))
    )).scalars().all()

    now = datetime.now(timezone.utc)
    n = 0
    for sig in sigs:
        trade = by_id[int(sig.id)]
        legs = legs_by.get(int(sig.id), [])
        outcome = str(trade.get("outcome") or "BREAKEVEN")
        r = mt5_r_multiple(trade)
        sig.is_active = False
        sig.result = outcome
        sig.r_multiple = round(r, 3)
        sig.status = _STATUS.get(outcome, SignalStatus.BREAKEVEN).value
        px = _last_exit(legs)
        if px is not None:
            sig.close_price = px
        sig.close_reason = _reason(legs)
        sig.closed_at = now
        n += 1
    if n:
        await session.commit()
        logger.info("[MT5-SYNC] %d signal natijasi MT5 dan yozildi", n)
    return n
