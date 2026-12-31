"""Eski ExnessDirectBridge ni yangi mt5_engine BrokerPort interfeysiga moslaydi.

Eslatma: ExnessDirectBridge javob formatlari (dict kalitlari) mavjud kod asosida olingan.
Demo hisobda birinchi sinovda javoblarni loglardan tekshiring.
"""
from __future__ import annotations

from typing import Any, Optional

from app.mt5_engine.models import ClosedInfo, OrderResult, PositionInfo, Side

_ERR_INVALID_STOPS = ("10016", "INVALID_SLTP", "INVALID_STOPS")


_DEAL_REASON = {0: "MANUAL", 1: "MANUAL", 2: "MANUAL", 3: "OTHER", 4: "SL", 5: "TP", 6: "OTHER"}


def _reason_of(raw: Any) -> str:
    """v6: MT5 deal reason raqam (4=SL, 5=TP, 0=CLIENT) yoki matn bo'lishi mumkin."""
    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.strip().isdigit()):
        return _DEAL_REASON.get(int(raw), "OTHER")
    r = str(raw or "").upper()
    if "TP" in r:
        return "TP"
    if "SL" in r:
        return "SL"
    if any(k in r for k in ("CLIENT", "MANUAL", "MOBILE", "WEB")):
        return "MANUAL"
    return "OTHER"


def _side(v: Any) -> Side:
    return Side.BUY if str(v or "").upper().startswith("BUY") else Side.SELL


class ExnessBridgeBroker:
    def __init__(self, bridge) -> None:
        self._b = bridge

    async def market_order(self, symbol, side, volume, sl, tp, comment) -> OrderResult:
        res = await self._b.open_market(symbol, side.value, volume, sl=sl, tp=tp, comment=comment)
        if res.get("ok"):
            return OrderResult(ok=True, ticket=int(res.get("ticket") or 0), price=float(res.get("price") or 0.0))
        err = str(res.get("error") or "")
        if any(k in err for k in _ERR_INVALID_STOPS):
            return OrderResult(ok=False, invalid_stops=True, error=err)
        if "timeout" in err.lower() or "javob kelmadi" in err.lower() or "ulanib" in err.lower():
            return OrderResult(ok=False, unknown=True, error=err)
        return OrderResult(ok=False, error=err or "noma'lum xato")

    async def positions(self) -> Optional[dict[int, PositionInfo]]:
        raw = await self._b.positions()
        if raw is None:
            return None
        out: dict[int, PositionInfo] = {}
        for p in raw:
            t = int(p.get("ticket") or 0)
            if not t:
                continue
            out[t] = PositionInfo(
                ticket=t, symbol=str(p.get("symbol") or ""), side=_side(p.get("type")),
                volume=float(p.get("lot") or p.get("volume") or 0.0),
                price_open=float(p.get("price") or p.get("price_open") or 0.0),
                sl=float(p.get("sl") or 0.0), tp=float(p.get("tp") or 0.0),
                profit=float(p.get("profit") or 0.0), comment=str(p.get("comment") or ""),
            )
        return out

    async def find_by_comment(self, comment):
        pos = await self.positions() or {}
        for p in pos.values():
            if p.comment == comment:
                return p
        # Tarixda comment bo'yicha qidiruv: agar tarix yozuvida comment bo'lmasa topilmaydi
        # (bu holda leg UNKNOWN qoladi va qo'lda tekshiriladi — qayta buyurtma berilmaydi).
        for d in await self._b.history_deals(limit=200) or []:
            if str(d.get("comment") or "") == comment:
                pid = int(d.get("position_id") or d.get("ticket") or 0)
                info = await self.closed_info(pid)
                if info:
                    return info
        return None

    async def modify_sl(self, symbol, ticket, sl, tp) -> OrderResult:
        res = await self._b.modify_sl(symbol, sl=sl, ticket=ticket, tp=tp or 0.0)
        return OrderResult(ok=bool(res.get("ok")), error=str(res.get("error") or ""))

    async def close(self, symbol, ticket, volume, side) -> OrderResult:
        res = await self._b.close_position(ticket, symbol, side.value, lot=volume)
        return OrderResult(ok=bool(res.get("ok")), error=str(res.get("error") or ""))

    async def closed_info(self, ticket) -> Optional[ClosedInfo]:
        deals = await self._b.history_deals(limit=200) or []
        profit = 0.0
        exit_price = 0.0
        reason = "OTHER"
        found = False
        for d in deals:
            pid = int(d.get("position_id") or 0)
            if pid != ticket:
                continue
            found = True
            profit += float(d.get("profit") or 0.0) + float(d.get("commission") or 0.0) + float(d.get("swap") or 0.0)
            entry = str(d.get("entry") or "").upper()
            if entry in ("OUT", "1", "ENTRY_OUT", "OUT_BY"):
                exit_price = float(d.get("price") or 0.0)
                r = _reason_of(d.get("reason"))
                if r == "OTHER":  # v7: zaxira — MT5 deal izohi [tp] / [sl]
                    dc = str(d.get("deal_comment") or "").lower()
                    if "tp" in dc:
                        r = "TP"
                    elif "sl" in dc:
                        r = "SL"
                reason = r
        if not found or exit_price == 0.0:
            return None
        return ClosedInfo(ticket=ticket, exit_price=exit_price, profit=profit, reason=reason)

    async def balance(self) -> Optional[float]:
        """v7: hisob balansi (karta uchun). Noma'lum bo'lsa None."""
        info = await self._b.account_info()
        v = float((info or {}).get("balance") or 0.0)
        return v or None

    async def price(self, symbol, side) -> Optional[float]:
        px = await self._b.get_price(symbol)
        if not px:
            import logging
            logging.getLogger("mt5_engine_adapter").warning(
                "[EXNESS] narx olinmadi: symbol=%s ulangan=%s", symbol, getattr(self._b, "is_connected", None))
            return None
        v = px.get("ask") if side == Side.BUY else px.get("bid")
        return float(v or px.get("price") or 0.0) or None


def new_store_path() -> str:
    import os
    base = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    os.makedirs(base, exist_ok=True)
    return os.path.abspath(os.path.join(base, "mt5_engine.db"))

