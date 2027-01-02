"""Jonli kuzatuv va yopish uchun MT5 (Exness) ochiq bitimlari — mt5_engine store'dan.

Virtual (paper) pozitsiyalar bu yerda yo'q. Savdo holati faqat MT5 bo'yicha.
"""
from __future__ import annotations

from app.mt5_engine.store import Store
from app.services.mt5_engine_adapter import new_store_path


def open_trades_view() -> list[dict]:
    """Ochiq bitimlar, har biriga 'legs' ro'yxati bilan."""
    store = Store(new_store_path())
    try:
        trades = store.open_trades()
        for t in trades:
            t["legs"] = store.get_legs(int(t["signal_id"]))
        return trades
    finally:
        store.close()
