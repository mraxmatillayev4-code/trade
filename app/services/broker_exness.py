"""v138: Exness MT5 to'g'ridan-to'g'ri WebSocket ulanish moduli.

MetaApi va kompyuterda mt5_bridge.py shart emas — bot to'g'ridan-to'g'ri
Linux/Render muhitidan Exness MT5 WebSocket serverlariga ulanadi.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from mt5direct import AsyncMT5Client, RETCODES
from mt5direct.models import TradeAck, TradeResult

from app.core.logging import get_logger
from app.services.broker import notify_broker_error

logger = get_logger("broker_exness")

_CACHED_PRICES: dict[str, tuple[float, float]] = {}


def get_cached_exness_price(symbol: str = "XAUUSD") -> float | None:
    """So'nggi keshdagi Exness narxini qaytaradi (XAUUSD, XAUUSDm, va boshqa prefiks/suffikslar)."""
    clean = (symbol or "XAUUSD").replace("/", "").replace("_", "").upper()
    if clean.endswith("USDT"):
        clean = clean[:-1]
    rec = _CACHED_PRICES.get(clean) or _CACHED_PRICES.get(clean + "M") or _CACHED_PRICES.get("XAUUSD") or _CACHED_PRICES.get("XAUUSDM")
    if not rec:
        for k, val in _CACHED_PRICES.items():
            if clean in k or k.startswith(clean) or ("XAU" in clean and "XAU" in k):
                rec = val
                break
    if not rec:
        return None
    px, ts = rec
    if (time.time() - ts < 600.0) and px > 0:
        return px
    return None

SUCCESS_RETCODES = {0, 1, 10008, 10009, 10011}  # DONE, DONE_PARTIAL, PLACED, OK


def normalize_exness_server(val: str, kind: str = "demo") -> str:
    """Foydalanuvchi kiritgan server nomini Exness formatiga moslashtirish.

    Masalan:
      '16' -> 'Exness-MT5Trial16' (demo) yoki 'Exness-MT5Real16' (real)
      'trial16' -> 'Exness-MT5Trial16'
      'mt5trial16' -> 'Exness-MT5Trial16'
      'real2' -> 'Exness-MT5Real2'
      'Exness-MT5Trial16' -> 'Exness-MT5Trial16'
    """
    s = (val or "").strip()
    k = (kind or "demo").lower()
    if not s:
        return "Exness-MT5Trial" if k == "demo" else "Exness-MT5Real"

    if s.isdigit():
        num = int(s)
        if k == "demo":
            return "Exness-MT5Trial" if num == 1 else f"Exness-MT5Trial{num}"
        return "Exness-MT5Real" if num == 1 else f"Exness-MT5Real{num}"

    import re
    s_clean = s.replace(" ", "").replace("_", "").replace("-", "")

    m_trial = re.search(r"trial(\d+)?", s_clean, re.IGNORECASE)
    if m_trial:
        num = m_trial.group(1)
        return f"Exness-MT5Trial{num}" if num and num != "1" else "Exness-MT5Trial"

    m_real = re.search(r"real(\d+)?", s_clean, re.IGNORECASE)
    if m_real:
        num = m_real.group(1)
        return f"Exness-MT5Real{num}" if num and num != "1" else "Exness-MT5Real"

    if not s.lower().startswith("exness"):
        prefix = "Exness-MT5Trial" if k == "demo" else "Exness-MT5Real"
        return f"{prefix}{s}"

    return s


async def check_exness_credentials(login: int, password: str, server: str) -> dict:
    """Tekshirish: ulanish, login va hisob ma'lumotlarini olish."""
    client = None
    try:
        from app.services.broker import get_password
        pwd = get_password({"password": password})
        srv = (server or "").strip() or "Exness-MT5Trial"
        client = AsyncMT5Client.from_server(srv)
        await asyncio.wait_for(client.connect(), timeout=15.0)
        await asyncio.wait_for(client.login(int(login), pwd), timeout=15.0)
        await asyncio.wait_for(client.init_trading(), timeout=12.0)

        info = None
        summary = None
        try:
            info = await asyncio.wait_for(client.get_account_info(), timeout=10.0)
        except Exception as e:
            logger.debug("[EXNESS-TEST] get_account_info: %s", e)
        try:
            summary = await asyncio.wait_for(client.get_account_summary(), timeout=10.0)
        except Exception as e:
            logger.debug("[EXNESS-TEST] get_account_summary: %s", e)

        bal = float(getattr(info, "balance", 0.0) or getattr(summary, "equity", 0.0) or 0.0)
        eq = float(getattr(summary, "equity", 0.0) or bal)
        free_m = float(getattr(summary, "free_margin", 0.0) or bal)
        lev = int(getattr(info, "leverage", 100) or 100)
        cur = str(getattr(info, "currency", "USD") or "USD")

        return {
            "ok": True,
            "balance": bal,
            "equity": eq,
            "free_margin": free_m,
            "leverage": lev,
            "currency": cur,
            "server": srv,
        }
    except Exception as exc:
        msg = str(exc)
        if "Login failed" in msg or "dd=3" in msg:
            msg = f"'{srv}' serverida hisob topilmadi yoki savdo paroli noto'g'ri (Server raqami to'g'ri ekanligini tekshiring)."
        elif "ServerNotFound" in msg:
            msg = f"'{server}' nomli Exness serveri topilmadi."
        elif isinstance(exc, asyncio.TimeoutError):
            msg = f"'{srv}' Exness serveriga ulanish vaqti tugadi (Timeout)."
        logger.warning("[EXNESS-TEST] xato: %s", exc)
        return {"ok": False, "error": msg}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


class ExnessDirectBridge:
    """Exness MT5 to'g'ridan-to'g'ri ulanuvchi savdo ko'prigi."""

    def __init__(self, login: int, password: str, server: str) -> None:
        self.login = int(login)
        from app.services.broker import get_password
        self.password = get_password({"password": password})
        self.server = str(server or "Exness-MT5Trial").strip()
        self.client: AsyncMT5Client | None = None
        self._lock = asyncio.Lock()
        self._last_ping = 0.0

    @property
    def is_connected(self) -> bool:
        """Soket va login aloqasi faol ekanligini bildiradi."""
        return bool(self.client is not None and getattr(self.client, "is_connected", False))

    async def connect(self) -> bool:
        """Exness serveriga ulanish va tizimga kirish."""
        async with self._lock:
            # v232: Agar boshqa coroutine ulanib bo'lgan bo'lsa — mavjud aloqani uzmaymiz!
            if self.client is not None and getattr(self.client, "is_connected", False):
                return True
            try:
                if self.client is not None:
                    try:
                        self.client.close()
                    except Exception:
                        pass
                self.client = AsyncMT5Client.from_server(self.server)
                await asyncio.wait_for(self.client.connect(), timeout=15.0)
                await asyncio.wait_for(self.client.login(self.login, self.password), timeout=15.0)
                await asyncio.wait_for(self.client.init_trading(), timeout=10.0)
                # Simvollarni fonda yuklab olish (connect ni kechiktirmaslik uchun)
                try:
                    asyncio.create_task(self._fetch_symbols_bg())
                except Exception:
                    pass
                try:
                    # v4: heartbeat — server bo'sh sessiyani uzmasin (har 20 s keep-alive)
                    self.client.start_heartbeat(interval=20)
                except Exception as _hb_err:  # noqa: BLE001
                    logger.debug("[EXNESS] heartbeat yoqilmadi: %s", _hb_err)
                self._last_ping = time.time()
                logger.info("[EXNESS] Ulanish muvaffaqiyatli: login=%s server=%s", self.login, self.server)
                return True
            except Exception as exc:
                logger.warning("[EXNESS] Ulanishda xatolik: %s", exc)
                return False

    async def _fetch_symbols_bg(self) -> None:
        try:
            if self.client:
                await asyncio.wait_for(self.client.get_symbols(), timeout=12.0)
        except Exception:
            pass

    async def ensure_connected(self) -> bool:
        """Aloqa uzilgan bo'lsa qayta tiklaydi."""
        if self.client and getattr(self.client, "is_connected", False):
            now = time.time()
            if now - self._last_ping > 60.0:
                # v18: bitta sekundlik uzilish uchun qayta ulanmaymiz — 12 s kutamiz, 1 marta qayta so'raymiz
                for _p in range(2):
                    try:
                        await asyncio.wait_for(self.client.ping(), timeout=12.0)
                        self._last_ping = time.time()
                        return True
                    except Exception:
                        if _p == 0:
                            await asyncio.sleep(3.0)
                logger.warning("[EXNESS] Ping ishlamadi (2 urinish), qayta ulanmoqda...")
            else:
                return True
        # v232: 3 marta qayta urinish
        for attempt in range(3):
            if await self.connect():
                return True
            if attempt < 2:
                await asyncio.sleep(1.0)
        return False

    def resolve_symbol(self, symbol: str) -> str:
        """Exness hisobidagi simvol suffiksini (m, c, +, .a) avtomatik aniqlash."""
        sym = (symbol or "XAUUSD").strip()
        if not sym:
            return "XAUUSDm"
        clean = sym.replace("/", "").replace("_", "").upper()
        if clean.endswith("USDT"):
            clean = clean[:-1]
        if self.client and hasattr(self.client, "symbol_map") and self.client.symbol_map:
            smap = self.client.symbol_map
            upper_map = {k.upper(): k for k in smap.keys()}
            if clean in upper_map:
                return upper_map[clean]
            for suf in ("M", "C", "+", ".A", ".R", "_I", "K"):
                cand = clean + suf
                if cand in upper_map:
                    return upper_map[cand]
            for k, actual in upper_map.items():
                if k.startswith(clean):
                    return actual
            return clean
        if clean == "XAUUSD":
            return "XAUUSDm"
        return clean

    async def get_price(self, symbol: str = "XAUUSD") -> dict[str, Any] | None:
        """Exness hisobidan oxirgi / jonli narxni oladi (sham yoki bozor tiklari)."""
        if not await self.ensure_connected():
            return None

        clean = (symbol or "XAUUSD").replace("/", "").replace("_", "").upper()
        if clean.endswith("USDT"):
            clean = clean[:-1]

        candidates = [clean + "m", clean, clean + "c", clean + "+"]
        if clean == "XAUUSD":
            candidates = ["XAUUSDm", "XAUUSD", "XAUUSDc", "XAUUSD+"]

        for s_cand in candidates:
            try:
                candles = await asyncio.wait_for(
                    self.client.get_candles(s_cand, timeframe="M1", count=2),
                    timeout=5.0,
                )
                if candles:
                    last = candles[-1]
                    close_px = float(last.close)
                    if close_px <= 0:
                        continue
                    spread = int(getattr(last, "spread", 20) or 20)
                    digits = 2
                    point = 0.01
                    spread_dollar = round(spread * point, digits)
                    bid = round(close_px, digits)
                    ask = round(close_px + spread_dollar, digits)
                    mid = round((bid + ask) / 2.0, digits)
                    _CACHED_PRICES[clean] = (mid, time.time())
                    if clean.startswith("XAU"):
                        _CACHED_PRICES["XAUUSD"] = (mid, time.time())
                        _CACHED_PRICES["XAUUSDM"] = (mid, time.time())
                    now = time.time()
                    candle_age = now - float(last.time)
                    is_closed = candle_age > 12 * 3600
                    open_px = float(getattr(last, "open", close_px))
                    high_px = float(getattr(last, "high", close_px))
                    low_px = float(getattr(last, "low", close_px))
                    return {
                        "ok": True,
                        "symbol": s_cand,
                        "price": close_px,
                        "open": open_px,
                        "high": high_px,
                        "low": low_px,
                        "close": close_px,
                        "bid": bid,
                        "ask": ask,
                        "mid": mid,
                        "spread": spread_dollar,
                        "time": last.time,
                        "is_closed": is_closed,
                        "server": self.server,
                        "src": f"Exness ({self.server})",
                    }
            except Exception as exc:
                logger.debug("[EXNESS] get_price candidate %s xato: %s", s_cand, exc)
                continue
        return None

    async def get_candles_df(self, symbol: str = "XAUUSD", timeframe: str = "1m", count: int = 30):
        """Exness hisobidan so'nggi shamlarni DataFrame ko'rinishida oladi."""
        if not await self.ensure_connected():
            return None
        actual_sym = self.resolve_symbol(symbol)
        tf_map = {"1m": "M1", "5m": "M5", "15m": "M15", "1h": "H1", "4h": "H4", "1d": "D1"}
        ex_tf = tf_map.get(str(timeframe or "1m").lower(), "M1")
        try:
            df = await asyncio.wait_for(
                self.client.get_candles_df(actual_sym, timeframe=ex_tf, count=count),
                timeout=6.0,
            )
            return df
        except Exception as exc:
            logger.debug("[EXNESS] get_candles_df xato: %s", exc)
            return None

    async def account_info(self) -> dict[str, Any]:
        """Hisob balansi, equity va erkin marja."""
        if not await self.ensure_connected():
            return {}
        try:
            info = None
            summary = None
            try:
                fn_info = getattr(self.client, "get_account_info", None)
                if fn_info:
                    r = fn_info()
                    info = await asyncio.wait_for(r, timeout=8.0) if asyncio.iscoroutine(r) else r
            except Exception:
                pass
            try:
                fn_sum = getattr(self.client, "get_account_summary", None)
                if fn_sum:
                    r = fn_sum()
                    summary = await asyncio.wait_for(r, timeout=8.0) if asyncio.iscoroutine(r) else r
            except Exception:
                pass

            if not info and not summary:
                return {}

            bal = float(getattr(info, "balance", 0.0) or getattr(summary, "balance", 0.0) or getattr(summary, "equity", 0.0) or 0.0)
            eq = float(getattr(summary, "equity", 0.0) or getattr(info, "balance", 0.0) or bal)
            free_m = float(getattr(summary, "free_margin", 0.0) or getattr(summary, "equity", 0.0) or bal)
            lev = int(getattr(info, "leverage", 100) or 100)
            cur = str(getattr(info, "currency", "USD") or "USD")

            return {
                "ok": True,
                "balance": bal,
                "equity": eq,
                "free_margin": free_m,
                "leverage": lev,
                "currency": cur,
                "server": self.server,
            }
        except Exception as exc:
            logger.warning("[EXNESS] account_info: %s", exc)
            return {}

    async def positions(self) -> list[dict[str, Any]] | None:
        """Ochiq pozitsiyalar ro'yxati (Aloqa bo'lmasa None qaytaradi — soxta yopilish oldini oladi)."""
        if not await self.ensure_connected():
            return None
        try:
            raw_pos = None
            for _try in range(2):  # v5: timeout bo'lsa bir marta qayta urinadi
                try:
                    raw_pos = await asyncio.wait_for(self.client.get_positions(), timeout=8.0)
                    break
                except asyncio.TimeoutError:
                    if _try == 1:
                        raise
                    await asyncio.sleep(0.5)
            res = []
            for p in raw_pos or []:
                p_type = getattr(p, "type", "BUY")
                type_str = "BUY" if str(p_type).upper().startswith("BUY") or p_type == 0 else "SELL"
                p_vol = float(getattr(p, "volume", 0.0) or getattr(p, "lot", 0.0) or 0.0)
                p_px = float(getattr(p, "price_open", 0.0) or getattr(p, "price", 0.0) or 0.0)
                p_prof = float(getattr(p, "profit", 0.0) or 0.0)
                res.append({
                    "ticket": int(getattr(p, "ticket", 0) or 0),
                    "symbol": str(getattr(p, "symbol", "") or ""),
                    "type": type_str,
                    "lot": p_vol,
                    "volume": p_vol,
                    "price": p_px,
                    "price_open": p_px,
                    "sl": float(getattr(p, "sl", 0.0) or 0.0),
                    "tp": float(getattr(p, "tp", 0.0) or 0.0),
                    "profit": p_prof,
                    "comment": str(getattr(p, "comment", "") or ""),
                })
            return res
        except Exception as exc:
            logger.warning("[EXNESS] positions: %s", exc)
            return None

    async def refresh_positions(self) -> list[dict[str, Any]] | None:
        """MT5 serveridan ochiq pozitsiyalarni to'liq qayta so'rab (re-seed) oladi."""
        if not await self.ensure_connected():
            return None
        try:
            if self.client and hasattr(self.client, "_run") and hasattr(self.client, "sync"):
                await asyncio.wait_for(
                    self.client._run(self.client.sync.positions.refresh),
                    timeout=5.0,
                )
        except Exception as exc:
            logger.debug("[EXNESS] refresh_positions xatosi: %s", exc)
        return await self.positions()

    async def _position_ticket(self, symbol: str, comment: str) -> int:
        """v7: comment bo'yicha ochiq pozitsiyaning haqiqiy ticketi (0 — topilmadi)."""
        for _ in range(3):
            try:
                live = await self.refresh_positions() or []
            except Exception:  # noqa: BLE001
                live = []
            for p in live:
                if comment and comment in str(p.get("comment") or "") and str(p.get("symbol") or "") == symbol:
                    return int(p.get("ticket") or 0)
            await asyncio.sleep(0.5)
        return 0

    async def history_deals(self, limit: int = 10) -> list[dict[str, Any]]:
        """v157/v223: Yopilgan bitimlar va hisob operatsiyalari (deals history)."""
        if not await self.ensure_connected():
            return []
        try:
            res_deals = []
            deals = []
            if hasattr(self.client, "get_history"):
                fn = getattr(self.client, "get_history")
                # v229: MT5 server to_ts=0 bo'lsa bo'sh tarix qaytaradi!
                # from_ts va to_ts (hozirgi vaqt + 1 kun) ikkalasi qat'iy beriladi
                _from_t = int(time.time() - 86400 * 7)
                _to_t = int(time.time() + 86400)
                try:
                    r = fn(from_ts=_from_t, to_ts=_to_t)
                except TypeError:
                    try:
                        r = fn(_from_t, _to_t)
                    except TypeError:
                        try:
                            r = fn(from_ts=_from_t)
                        except TypeError:
                            r = fn()
                out = await asyncio.wait_for(r, timeout=10.0) if asyncio.iscoroutine(r) else r
                if isinstance(out, (tuple, list)):
                    if len(out) > 0 and isinstance(out[0], (list, tuple)):
                        deals = out[0]
                    else:
                        deals = out

            if not deals and hasattr(self.client, "sync") and hasattr(self.client.sync, "account"):
                try:
                    acc_fn = getattr(self.client.sync.account, "get_history", None)
                    if acc_fn:
                        _from_t = int(time.time() - 86400 * 7)
                        _to_t = int(time.time() + 86400)
                        out2 = acc_fn(_from_t, _to_t)
                        if isinstance(out2, (tuple, list)) and len(out2) > 0:
                            deals = out2[0] if isinstance(out2[0], (list, tuple)) else out2
                except Exception:
                    pass

            if not deals and hasattr(self.client, "sync") and hasattr(self.client.sync, "deals"):
                d_obj = getattr(self.client.sync, "deals", None)
                if d_obj:
                    deals = list(d_obj.values() if isinstance(d_obj, dict) else d_obj)

            # Position ID lar bo'yicha kirish (IN) deal larini xaritalash.
            # MT5 da pozitsiyani yopishda (OUT) deal tipi teskari bo'ladi:
            # BUY pozitsiyani yopish uchun MT5 SELL deal (entry=OUT) bajaradi!
            # Shuning uchun OUT deal SELL bo'lsa, foydalanuvchining asl pozitsiyasi BUY bo'lgan!
            in_deals: dict[int, Any] = {}
            for d in deals or []:
                pos_id = int(getattr(d, "position_id", 0) or (d.get("position_id", 0) if isinstance(d, dict) else 0) or 0)
                entry = getattr(d, "entry", None) if not isinstance(d, dict) else d.get("entry")
                entry_str = str(entry or "").upper().strip()
                sym = str(getattr(d, "symbol", "") if not isinstance(d, dict) else d.get("symbol", "") or "").strip()
                prof = float(getattr(d, "profit", 0.0) if not isinstance(d, dict) else d.get("profit", 0.0) or 0.0)
                if pos_id > 0 and sym:
                    if entry_str in ("0", "IN", "ENTRY_IN") or (not entry_str and prof == 0.0):
                        in_deals[pos_id] = d

            for d in deals or []:
                _get = (lambda o, k, df=None: o.get(k, df) if isinstance(o, dict) else getattr(o, k, df))
                ticket = int(_get(d, "ticket", 0) or _get(d, "deal", 0) or _get(d, "id", 0) or _get(d, "deal_id", 0) or 0)
                pos_id = int(_get(d, "position_id", 0) or 0)
                
                symbol = str(_get(d, "symbol", "") or "").strip()
                profit = float(_get(d, "profit", 0.0) or _get(d, "amount", 0.0) or 0.0)
                comment = str(_get(d, "comment", "") or "").strip()
                entry = _get(d, "entry", None)
                entry_str = str(entry or "").upper().strip()
                is_out_deal = (entry_str in ("1", "OUT", "ENTRY_OUT")) or (profit != 0.0)

                d_act = str(_get(d, "action") or _get(d, "type") or _get(d, "deal_type") or "").upper().strip()

                # Type aniqlash: BUY, SELL yoki BALANCE (symbol bo'lmasa qat'iy BALANCE)
                if not symbol:
                    type_str = "BALANCE"
                else:
                    # Savdo bitimi (TRADE):
                    # MT5 qoidasi: BUY pozitsiyani yopish uchun MT5 SELL (OUT) deal bajaradi!
                    # Shuning uchun OUT deal action='SELL' bo'lsa, asl pozitsiya BUY bo'lgan!
                    if is_out_deal:
                        if d_act in ("SELL", "1"):
                            type_str = "BUY"
                        elif d_act in ("BUY", "0"):
                            type_str = "SELL"
                        elif pos_id in in_deals:
                            in_act = str(_get(in_deals[pos_id], "action") or _get(in_deals[pos_id], "type") or "").upper()
                            type_str = "BUY" if ("BUY" in in_act or in_act == "0") else "SELL"
                        else:
                            type_str = "BUY"
                    else:
                        type_str = "BUY" if ("BUY" in d_act or d_act == "0") else "SELL"

                d_time = _get(d, "time", 0) or _get(d, "time_msc", 0) or _get(d, "timestamp", 0) or 0
                if d_time > 1e11:
                    d_time = d_time / 1000.0

                open_px = float(_get(d, "price_position", 0.0) or 0.0)
                if open_px <= 0 and pos_id in in_deals:
                    open_px = float(_get(in_deals[pos_id], "price", 0.0) or 0.0)
                deal_px = float(_get(d, "price", 0.0) or 0.0)

                res_deals.append({
                    "ticket": ticket,
                    "order": int(_get(d, "order", 0) or 0),
                    "position_id": pos_id,
                    "symbol": symbol,
                    "type": type_str,
                    "lot": float(_get(d, "volume", 0.0) or _get(d, "lot", 0.0) or 0.0),
                    "price": deal_px,
                    "open_price": open_px if open_px > 0 else deal_px,
                    "close_price": deal_px if is_out_deal else 0.0,
                    "profit": profit,
                    "commission": float(_get(d, "commission", 0.0) or 0.0),
                    "swap": float(_get(d, "swap", 0.0) or 0.0),
                    "time": d_time,
                    "comment": comment,
                    "entry": entry_str or entry,
                    "reason": _get(d, "reason", None),          # v7: MT5 yopilish sababi (TP/SL/CLIENT...)
                    "deal_comment": str(_get(d, "comment", "") or ""),  # v7: masalan [tp] / [sl]
                })
            if res_deals:
                res_deals = sorted(res_deals, key=lambda x: x.get("time") or 0, reverse=True)
                return res_deals[:limit]
        except Exception as exc:
            logger.debug("[EXNESS] history_deals xatosi: %s", exc)
        return []

    async def open_market(self, symbol: str, side: str, lot: float,
                          sl: float = 0.0, tp: float = 0.0,
                          comment: str = "SINO") -> dict:
        """Bozor narxida bitim ochish (BUY yoki SELL)."""
        if not await self.ensure_connected():
            return {"ok": False, "error": "Exness serveriga ulanib bo'lmadi"}

        actual_sym = self.resolve_symbol(symbol)
        is_buy = str(side or "").upper() == "BUY"
        lot_val = max(0.01, round(float(lot or 0.01), 2))
        sl_val = float(sl or 0.0)
        tp_val = float(tp or 0.0)
        comm = str(comment or "SINO")[:31]

        logger.info("[EXNESS] Buyurtma yuborilmoqda: %s %s %.2f lot (sl=%.2f, tp=%.2f, comm=%s)",
                    actual_sym, "BUY" if is_buy else "SELL", lot_val, sl_val, tp_val, comm)

        # Joriy jonli narxni olish (slippage va requote larni oldini olish uchun)
        current_px = 0.0
        try:
            px_info = await asyncio.wait_for(self.get_price(actual_sym), timeout=3.0)
            if px_info and px_info.get("price"):
                current_px = float(px_info.get("ask" if is_buy else "bid") or px_info.get("price") or 0.0)
        except Exception:
            pass

        order_type = 0 if is_buy else 1  # ORDER_BUY=0, ORDER_SELL=1
        outcome = None

        # 1-yo'l: Standart client.buy / client.sell (mt5direct optimallashtirilgan tezkor usuli, ~0.2s)
        try:
            if is_buy:
                outcome = await asyncio.wait_for(
                    self.client.buy(actual_sym, lot_val, sl=sl_val, tp=tp_val, comment=comm),
                    timeout=4.0,
                )
            else:
                outcome = await asyncio.wait_for(
                    self.client.sell(actual_sym, lot_val, sl=sl_val, tp=tp_val, comment=comm),
                    timeout=4.0,
                )
        except Exception as exc:
            logger.debug("[EXNESS] client.buy/sell 1-usul: %s", exc)

        # 2-yo'l: Exness uchun moslashuvchan filling rejimlari bilan sinash (IOC -> RETURN -> FOK)
        if outcome is None:
            for filling_mode in (1, 2, 0):  # FILLING_IOC=1, FILLING_RETURN=2, FILLING_FOK=0
                try:
                    ack = await asyncio.wait_for(
                        self.client.trade(
                            order_type, actual_sym, lot_val, price=current_px,
                            sl=sl_val, tp=tp_val, comment=comm,
                            exec_mode=3, filling_ea=filling_mode, deviation=50,  # EXEC_MARKET=3
                        ),
                        timeout=4.0,
                    )
                    if ack and getattr(ack, "retcode", -1) == 0:
                        try:
                            outcome = await asyncio.wait_for(self.client.wait_trade_result(timeout=4.0), timeout=4.0)
                        except Exception:
                            outcome = None
                        if outcome is not None:
                            break
                    elif ack and getattr(ack, "retcode", -1) in SUCCESS_RETCODES:
                        outcome = ack
                        break
                    elif ack and getattr(ack, "retcode", -1) not in (10030, 10016, -1):
                        outcome = ack
                        break
                except Exception as exc:
                    logger.debug("[EXNESS] filling=%s trade xatosi: %s", filling_mode, exc)

        # 3-yo'l: Exness Market Execution hisoblarida SL/TP buyurtma ochishda rad etilsa (10016),
        # buyurtmani avval SL/TP siz ochib, darhol modify_sl_tp orqali SL/TP ni o'rnatamiz:
        if outcome is None or getattr(outcome, "retcode", -1) not in SUCCESS_RETCODES:
            try:
                ack_raw = await asyncio.wait_for(
                    self.client.trade(
                        order_type, actual_sym, lot_val, price=current_px,
                        sl=0.0, tp=0.0, comment=comm,
                        exec_mode=3, filling_ea=1, deviation=50,
                    ),
                    timeout=5.0,
                )
                if ack_raw and getattr(ack_raw, "retcode", -1) == 0:
                    try:
                        outcome = await asyncio.wait_for(self.client.wait_trade_result(timeout=5.0), timeout=5.0)
                    except Exception:
                        outcome = ack_raw
                elif ack_raw:
                    outcome = ack_raw
            except Exception as exc:
                logger.debug("[EXNESS] raw market without sltp: %s", exc)

        # 4-yo'l: Agar trade_result kechikkan bo'lsa, MT5 ochiq pozitsiyalarini bevosita tekshiramiz!
        # Ba'zan MT5 server deal ni ochadi, lekin WebSocket push kechikadi.
        ticket = 0
        price = 0.0
        if outcome is not None:
            retcode = int(getattr(outcome, "retcode", -1))
            retcode_str = getattr(outcome, "retcode_str", "") or RETCODES.get(retcode, str(retcode))
            if retcode in SUCCESS_RETCODES:
                ticket = int(getattr(outcome, "deal", 0) or getattr(outcome, "order", 0) or 0)
                price = float(getattr(outcome, "price", 0.0) or 0.0)

        if ticket <= 0:
            # Pozitsiyalarni qayta so'rab tekshiramiz
            try:
                live_poss = await self.refresh_positions()
                if live_poss:
                    for p in live_poss:
                        p_comm = str(p.get("comment") or "")
                        p_sym = str(p.get("symbol") or "")
                        if comm and comm in p_comm:
                            ticket = int(p.get("ticket") or 0)
                            price = float(p.get("price") or p.get("price_open") or current_px)
                            break
                        elif actual_sym in p_sym and not p_comm and (is_buy == (p.get("type") == "BUY")):
                            ticket = int(p.get("ticket") or 0)
                            price = float(p.get("price") or p.get("price_open") or current_px)
                            break
            except Exception:
                pass

        if ticket > 0:
            logger.info("[EXNESS] Bitim muvaffaqiyatli ochildi: ticket=%s price=%.2f", ticket, price)
            # Agar SL yoki TP bo'lsa va pozitsiyada hali o'rnatilmagan bo'lsa, zudlik bilan modify qilamiz
            if sl_val > 0 or tp_val > 0:
                try:
                    await asyncio.wait_for(
                        self.client.modify_sl_tp(actual_sym, ticket, sl=sl_val, tp=tp_val),
                        timeout=5.0,
                    )
                except Exception as mod_err:
                    logger.debug("[EXNESS] modify_sl_tp post-open: %s", mod_err)
            return {"ok": True, "ticket": ticket, "price": price}

        if outcome is None:
            return {"ok": False, "error": "Brokerdan javob kelmadi (timeout)"}

        retcode = int(getattr(outcome, "retcode", -1))
        retcode_str = getattr(outcome, "retcode_str", "") or RETCODES.get(retcode, str(retcode))

        if retcode in SUCCESS_RETCODES:
            ticket = int(getattr(outcome, "deal", 0) or getattr(outcome, "order", 0) or 0)
            price = float(getattr(outcome, "price", 0.0) or 0.0)
            # v7: deal/order ticket emas — haqiqiy POZITSIYA ticketini comment bo'yicha olamiz
            pos_t = await self._position_ticket(actual_sym, comm)
            if pos_t:
                ticket = pos_t
            logger.info("[EXNESS] Bitim muvaffaqiyatli ochildi: ticket=%s price=%.2f", ticket, price)
            return {"ok": True, "ticket": ticket, "price": price}

        # Xatolik yuz berdi — tahlil qilamiz va Telegramga xabar beramiz
        acc = await self.account_info()
        bal = acc.get("balance", 0.0)
        free_m = acc.get("free_margin", 0.0)

        if retcode == 10019 or "NO_MONEY" in retcode_str or "MARGIN" in retcode_str:
            err_uz = f"Hisobda mablag' (erkin marja) yetarli emas! Kod: {retcode_str}"
        elif retcode == 10018 or "MARKET_CLOSED" in retcode_str:
            err_uz = "Bozor yopiq (MARKET_CLOSED): savdo vaqti emas yoki bayram kuni"
        elif retcode == 10014 or "INVALID_VOLUME" in retcode_str:
            err_uz = f"Broker ushbu lot hajmini qabul qilmadi ({lot_val} lot)"
        elif retcode == 10016 or "INVALID_SLTP" in retcode_str:
            err_uz = f"Stop-loss ({sl_val}) yoki Take-profit ({tp_val}) darajasi noto'g'ri"
        elif retcode == 10021 or "OFF_QUOTES" in retcode_str:
            err_uz = "Bozor kotirovkasi yo'q (Off quotes)"
        else:
            err_uz = f"Broker rad etdi: {retcode_str} (kod: {retcode})"

        logger.warning("[EXNESS] Bitim rad etildi: %s", err_uz)

        # Telegramga tezkor ogohlantirish yuborish
        await notify_broker_error(
            err_uz,
            symbol=actual_sym,
            side="BUY" if is_buy else "SELL",
            lot=lot_val,
            balance=bal,
            free_margin=free_m,
            login=str(self.login),
            server=self.server,
        )

        return {"ok": False, "error": err_uz, "retcode": retcode}

    async def close_position(self, ticket: int, symbol: str, pos_type: str,
                             lot: float | None = None) -> dict:
        """Aynan bitta ticket bo'yicha pozitsiyani yopish."""
        if not await self.ensure_connected():
            return {"ok": False, "error": "Aloqa yo'q"}
        try:
            actual_sym = self.resolve_symbol(symbol)
            outcome = await asyncio.wait_for(
                self.client.close_position(actual_sym, ticket, lots=lot, pos_type=pos_type),
                timeout=15.0,
            )
            retcode = int(getattr(outcome, "retcode", -1)) if outcome else -1
            if retcode in SUCCESS_RETCODES:
                return {"ok": True, "price": float(getattr(outcome, "price", 0.0) or 0.0)}
            err = getattr(outcome, "retcode_str", "") or RETCODES.get(retcode, str(retcode))
            return {"ok": False, "error": f"Yopish rad etildi: {err}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def close_by_comment(self, symbol: str, comment: str,
                               lot: float = 0.0, price: float = 0.0) -> dict:
        """Izoh bo'yicha pozitsiyalarni yopish (masalan 'SINO Lot1' yoki 'SINO')."""
        if not await self.ensure_connected():
            return {"ok": False, "error": "Aloqa yo'q"}

        poss = await self.positions()
        if poss is None:
            return {"ok": False, "error": "Aloqa yo'q"}
        target_sym = (symbol or "").strip().upper()
        target_comm = (comment or "").strip()

        matched = []
        for p in poss:
            p_sym = str(p.get("symbol") or "").upper()
            if target_sym and not (target_sym in p_sym or p_sym in target_sym):
                continue
            p_comm = str(p.get("comment") or "")
            _matched = False
            if not target_comm:
                _matched = True
            elif target_comm in p_comm or p_comm in target_comm:
                _matched = True
            elif p_comm.startswith(target_comm) or target_comm.startswith(p_comm):
                _matched = True
            elif ("Lot2" in target_comm and "Lot2" in p_comm) or ("Lot1" in target_comm and "Lot1" in p_comm):
                _matched = True
            elif "SINO" in p_comm and len(poss) == 1:
                _matched = True

            if _matched:
                matched.append(p)

        if not matched:
            logger.info("[EXNESS] Yopish uchun pozitsiya topilmadi (sym=%s comm=%s)", symbol, comment)
            return {"ok": True, "closed": 0, "price": 0.0}

        closed_cnt = 0
        last_px = 0.0
        for p in matched:
            t = int(p["ticket"])
            s = str(p["symbol"])
            pos_type = str(p["type"])
            p_vol = float(p.get("lot") or 0.01)
            close_vol = lot if (lot > 0 and lot <= p_vol) else None
            res = await self.close_position(t, s, pos_type, lot=close_vol)
            if res.get("ok"):
                closed_cnt += 1
                last_px = float(res.get("price") or last_px)

        return {"ok": True, "closed": closed_cnt, "price": last_px}

    async def modify_sl(self, symbol: str, comment: str = "",
                        lot: float = 0.0, sl: float = 0.0,
                        ticket: int = 0, tp: float = 0.0) -> dict:
        """Ochiq pozitsiyaning Stop-Loss darajasini o'zgartirish (masalan Lot2 ni Breakeven ga o'tkazish)."""
        if not await self.ensure_connected():
            return {"ok": False, "error": "Aloqa yo'q"}

        poss = await self.positions()
        if poss is None:
            return {"ok": False, "error": "Aloqa yo'q"}
        target_sym = (symbol or "").strip().upper()
        target_comm = (comment or "").strip()

        from mt5direct.constants.orders import ORDER_BUY, TRADE_ACTION_SLTP, FILLING_RETURN

        for p in poss:
            _matched = False
            t_curr = int(p.get("ticket") or 0)
            if ticket:
                if t_curr != ticket:
                    continue  # v6: ticket berilsa boshqa pozitsiyaga tegmaymiz
                _matched = True
            else:
                p_sym = str(p.get("symbol") or "").upper()
                if target_sym and not (target_sym in p_sym or p_sym in target_sym or ("XAU" in target_sym and "XAU" in p_sym) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(target_sym, p_sym)):
                    continue
                p_comm = str(p.get("comment") or "")
                # v138: Izohni moslashuvchan tekshirish (SINO Lot2, SINO Lot2 BE, SINO...)
                if not target_comm:
                    _matched = True
                elif target_comm in p_comm or p_comm in target_comm:
                    _matched = True
                elif p_comm.startswith(target_comm) or target_comm.startswith(p_comm):
                    _matched = True
                elif ("Lot2" in target_comm and "Lot2" in p_comm) or ("Lot1" in target_comm and "Lot1" in p_comm):
                    _matched = True
                elif "SINO" in p_comm and len(poss) == 1:
                    _matched = True
                elif len(poss) == 1:
                    _matched = True

            if _matched:
                t = int(p["ticket"])
                actual_sym = self.resolve_symbol(str(p.get("symbol") or symbol or "XAUUSD"))
                tp_val = float(p.get("tp") or 0.0)
                if tp and tp > 0:  # v9: TP ni aniq belgilash (haqiqiy kirishdan hisoblangan)
                    tp_val = float(tp)
                sl_val = float(sl or 0.0)

                # Simvol aniqligiga (digits) moslab yaxlitlash
                _sym_obj = None
                if self.client and hasattr(self.client, "symbol_map") and self.client.symbol_map:
                    _sym_obj = self.client.symbol_map.get(actual_sym)
                _digits = getattr(_sym_obj, "digits", 2 if sl_val > 500 else 5) or (2 if sl_val > 500 else 5)
                sl_val = round(sl_val, _digits)
                tp_val = round(tp_val, _digits) if tp_val > 0 else 0.0

                try:
                    # 1-usul: mt5direct rasmiy modify_sl_tp API si (MT5 serverining TradeResult tasdig'ini to'liq kutadi)
                    outcome = await asyncio.wait_for(
                        self.client.modify_sl_tp(actual_sym, t, sl=sl_val, tp=tp_val),
                        timeout=12.0,
                    )
                    retcode = getattr(outcome, "retcode", None)
                    retcode_num = int(retcode) if retcode is not None else -1
                    retcode_str = str(getattr(outcome, "retcode_str", "") or "").upper()

                    if retcode_num in (10009, 10008, 0, 1) or "DONE" in retcode_str or "PLACED" in retcode_str:
                        logger.info("[EXNESS] SL muvaffaqiyatli surildi: ticket=%s sym=%s sl=%.2f retcode=%s", t, actual_sym, sl_val, retcode_num)
                        try:
                            await self.refresh_positions()
                        except Exception:
                            pass
                        return {"ok": True, "ticket": t, "sl": sl_val}

                    logger.warning("[EXNESS] modify_sl_tp rad etildi (kod %s, %s), 2-usul zaxirada sinovdan o'tkazilmoqda...", retcode_num, retcode_str)

                    # 2-usul: Zaxira raw trade buyrug'i + natijani kutish
                    outcome2 = await asyncio.wait_for(
                        self.client.trade(
                            ORDER_BUY, actual_sym, 0.0, sl=sl_val, tp=tp_val, position=t,
                            exec_mode=TRADE_ACTION_SLTP, filling_ea=FILLING_RETURN,
                        ),
                        timeout=10.0,
                    )
                    if hasattr(self.client, "_run") and hasattr(self.client, "sync"):
                        try:
                            await self.client._run(self.client.sync.wait_trade_result, 4.0)
                        except Exception:
                            pass
                    try:
                        await self.refresh_positions()
                    except Exception:
                        pass
                    return {"ok": True, "ticket": t, "sl": sl_val}
                except Exception as exc:
                    logger.warning("[EXNESS] modify_sl xatosi: %s", exc)
                    return {"ok": False, "error": str(exc)}

        return {"ok": False, "error": "Pozitsiya topilmadi"}

    async def close(self) -> None:
        """Ulanishni yopish."""
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None


async def get_exness_bridge(session=None) -> ExnessDirectBridge | None:
    """v177: Exness MT5 ga ulanuvchi faol broker ko'prigi (singleton yoki yangi)."""
    try:
        from app.services import broker as _brk
        if session is not None:
            b_cfg = await _brk.load_cfg(session)
        else:
            from app.database.session import async_session_factory
            async with async_session_factory() as s:
                b_cfg = await _brk.load_cfg(s)
        if not b_cfg or not _brk.is_ready(b_cfg) or not _brk.is_exness(b_cfg):
            return None
        from app.services.broker_exness_exec import _fresh_bridge
        return _fresh_bridge(b_cfg)
    except Exception as exc:
        logger.debug("[EXNESS] get_exness_bridge xatosi: %s", exc)
        return None

