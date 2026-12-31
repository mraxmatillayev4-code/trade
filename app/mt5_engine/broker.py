"""Broker qatlami: engine faqat shu interfeysni biladi.

- BrokerPort: engine kutadigan minimal interfeys (test uchun FakeBroker shu bilan ishlaydi).
- MT5Broker: mt5direct.MT5Client ustiga yozilgan adapter.
  ⚠️ Bu adapter jonli hisob bilan TASDIQLANMAGAN. Uni birinchi marta ishlatishdan oldin
  Exness demo hisobida tekshiring (test_adapter_contract.py ga qarang).
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional, Protocol

from .models import ClosedInfo, OrderResult, PositionInfo, Side

# MT5 retcode'lar
RETCODE_DONE = 10009
RETCODE_DONE_PARTIAL = 10010
RETCODE_INVALID_STOPS = 10016
SUCCESS_CODES = {RETCODE_DONE, RETCODE_DONE_PARTIAL}


class BrokerPort(Protocol):
    async def market_order(self, symbol: str, side: Side, volume: float,
                           sl: float, tp: float, comment: str) -> OrderResult: ...

    async def positions(self) -> Optional[dict[int, PositionInfo]]:
        """Ochiq pozitsiyalar (ticket -> info). Ulanish yo'q bo'lsa None."""

    async def find_by_comment(self, comment: str) -> Optional[PositionInfo | ClosedInfo]:
        """Shu comment bilan ochilgan pozitsiya yoki tarixdagi bitimni qidiradi."""

    async def modify_sl(self, symbol: str, ticket: int, sl: float, tp: float) -> OrderResult: ...

    async def close(self, symbol: str, ticket: int, volume: float, side: Side) -> OrderResult: ...

    async def closed_info(self, ticket: int) -> Optional[ClosedInfo]:
        """Pozitsiya yopilgandan keyin natija (tarix). Hali yo'q bo'lsa None."""

    async def price(self, symbol: str, side: Side) -> Optional[float]:
        """BUY uchun ask, SELL uchun bid."""


class MT5Broker:
    """mt5direct.MT5Client adapteri. Javob maydonlari getattr orqali o'qiladi,
    chunki kutubxona versiyasiga qarab nomlar farq qilishi mumkin."""

    def __init__(self, client, symbol_resolver=lambda s: s, timeout: float = 4.0):
        self._c = client
        self._resolve = symbol_resolver
        self._timeout = timeout

    async def market_order(self, symbol, side, volume, sl, tp, comment) -> OrderResult:
        sym = self._resolve(symbol)
        fn = self._c.buy if side == Side.BUY else self._c.sell
        try:
            res = await asyncio.wait_for(
                fn(sym, volume, sl=sl, tp=tp, comment=comment[:31]), timeout=self._timeout
            )
        except asyncio.TimeoutError:
            return OrderResult(ok=False, unknown=True, error="timeout")
        except Exception as exc:  # tarmoq uzilishi va h.k. — natija noma'lum
            return OrderResult(ok=False, unknown=True, error=f"exception: {exc}")

        retcode = int(getattr(res, "retcode", -1) or -1)
        if retcode in SUCCESS_CODES:
            ticket = int(getattr(res, "position", 0) or getattr(res, "order", 0) or getattr(res, "deal", 0) or 0)
            price = float(getattr(res, "price", 0.0) or 0.0)
            return OrderResult(ok=True, ticket=ticket, price=price)
        if retcode == RETCODE_INVALID_STOPS:
            return OrderResult(ok=False, invalid_stops=True, error="10016 invalid stops")
        return OrderResult(ok=False, error=f"retcode={retcode}")

    async def positions(self):
        try:
            raw = await asyncio.wait_for(self._c.get_positions(), timeout=self._timeout)
        except Exception:
            return None
        if raw is None:
            return None
        out: dict[int, PositionInfo] = {}
        for p in raw:
            t = int(_g(p, "ticket", 0))
            side = Side.BUY if str(_g(p, "type", "BUY")).upper() in ("BUY", "0") else Side.SELL
            out[t] = PositionInfo(
                ticket=t, symbol=str(_g(p, "symbol", "")), side=side,
                volume=float(_g(p, "volume", 0.0)), price_open=float(_g(p, "price_open", _g(p, "price", 0.0))),
                sl=float(_g(p, "sl", 0.0)), tp=float(_g(p, "tp", 0.0)),
                profit=float(_g(p, "profit", 0.0)), comment=str(_g(p, "comment", "")),
            )
        return out

    async def find_by_comment(self, comment):
        pos = await self.positions() or {}
        for p in pos.values():
            if p.comment == comment:
                return p
        # Tarixdan qidirish
        now = int(time.time())
        try:
            hist = await asyncio.wait_for(self._c.get_history(now - 86400, now + 60), timeout=self._timeout)
        except Exception:
            return None
        for d in hist or []:
            if str(_g(d, "comment", "")) == comment:
                return ClosedInfo(ticket=int(_g(d, "position_id", _g(d, "ticket", 0))),
                                  exit_price=float(_g(d, "price", 0.0)),
                                  profit=float(_g(d, "profit", 0.0)), reason="OTHER")
        return None

    async def modify_sl(self, symbol, ticket, sl, tp) -> OrderResult:
        try:
            res = await asyncio.wait_for(
                self._c.modify_sl_tp(self._resolve(symbol), ticket, sl=sl, tp=tp), timeout=self._timeout
            )
        except Exception as exc:
            return OrderResult(ok=False, error=str(exc), unknown=True)
        rc = int(getattr(res, "retcode", -1) or -1) if res is not None else -1
        return OrderResult(ok=rc in SUCCESS_CODES, error=f"retcode={rc}")

    async def close(self, symbol, ticket, volume, side) -> OrderResult:
        try:
            res = await asyncio.wait_for(
                self._c.close_position(self._resolve(symbol), ticket, lots=volume,
                                       pos_type=side.value), timeout=self._timeout
            )
        except Exception as exc:
            return OrderResult(ok=False, error=str(exc), unknown=True)
        rc = int(getattr(res, "retcode", -1) or -1) if res is not None else -1
        return OrderResult(ok=rc in SUCCESS_CODES, error=f"retcode={rc}")

    async def closed_info(self, ticket):
        now = int(time.time())
        try:
            hist = await asyncio.wait_for(self._c.get_history(now - 7 * 86400, now + 60), timeout=self._timeout)
        except Exception:
            return None
        exit_deal = None
        profit = 0.0
        for d in hist or []:
            if int(_g(d, "position_id", 0)) != ticket:
                continue
            profit += float(_g(d, "profit", 0.0)) + float(_g(d, "commission", 0.0)) + float(_g(d, "swap", 0.0))
            if str(_g(d, "entry", "")).upper() in ("OUT", "1", "ENTRY_OUT", "OUT_BY"):
                exit_deal = d
        if exit_deal is None:
            return None
        reason = str(_g(exit_deal, "reason", "OTHER")).upper()
        reason = "TP" if "TP" in reason else "SL" if "SL" in reason else "MANUAL" if "CLIENT" in reason or "MANUAL" in reason else "OTHER"
        return ClosedInfo(ticket=ticket, exit_price=float(_g(exit_deal, "price", 0.0)), profit=profit, reason=reason)

    async def price(self, symbol, side):
        try:
            px = await asyncio.wait_for(self._c.get_price(self._resolve(symbol)), timeout=self._timeout)
        except Exception:
            return None
        if not px:
            return None
        v = px.get("ask") if side == Side.BUY else px.get("bid")
        return float(v or px.get("price") or 0.0) or None


def _g(obj, name, default):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)
