"""ExnessTrader — eski chaqiruv nuqtalari uchun yupqa qatlam.

Barcha savdo mantig'i endi app/mt5_engine/ modulida (ochish, kuzatish, BE, natija).
Bu fayl mavjud chaqiruvlarni (channel_inbox, tracker, bot handlers, broker_exness_exec)
o'zgartirmasdan yangi modulga yo'naltiradi. Eski implementatsiya git tarixida.
"""
from __future__ import annotations

import asyncio
from typing import Any

from app.core.logging import get_logger
from app.engine.sizing import pip_size as _calc_pip_size
from app.mt5_engine import EngineConfig, Side, SignalSpec, Store, TradeEngine
from app.services import broker as brk
from app.services import lot_settings as ls
from app.services.broker_exness_exec import _fresh_bridge
from app.services.mt5_engine_adapter import ExnessBridgeBroker, new_store_path

logger = get_logger("exness_trader")

# broker_exness_exec.py shu nomni import qiladi — saqlab qo'yamiz
_PROCESSED_SIGNALS: set[int] = set()

# Eski tracker (tracker.py) ning Exness BE/yopish/tekshiruv qismi. False = o'chirilgan:
# barcha Exness boshqaruvi faqat yangi mt5_engine orqali (ikki tizim bir vaqtda ishlamaydi).
LEGACY_EXNESS_TRACKER = False


def exness_owned(cfg) -> bool:
    """Exness hisobi ulangan bo'lsa, savdo faqat yangi mt5_engine boshqaradi."""
    try:
        from app.services import broker as _b
        return bool(cfg and _b.is_ready(cfg) and _b.is_exness(cfg))
    except Exception:
        return False


_ENGINE_CACHE: dict[str, Any] = {"key": None, "engine": None, "store": None}


async def _notify_text(text: str) -> None:
    try:
        from app.notifications.telegram import TelegramNotifier, get_bot
        b = get_bot()
        if b:
            await TelegramNotifier(b).send_event(text)
    except Exception as exc:  # bildirishnoma savdoni to'xtatmasin
        logger.warning("[EX-ENGINE] xabar yuborilmadi: %s", exc)


def _get_engine(bridge, cfg_dict: dict) -> TradeEngine:
    """Bitta engine (va bitta SQLite) — bridge o'zgarmaguncha qayta ishlatiladi."""
    key = f"{id(bridge)}"
    if _ENGINE_CACHE["key"] != key:
        if _ENGINE_CACHE["store"] is None:
            _ENGINE_CACHE["store"] = Store(new_store_path())
        engine = TradeEngine(
            ExnessBridgeBroker(bridge), _ENGINE_CACHE["store"],
            EngineConfig.from_settings(cfg_dict),
            notify=_notify_text,
        )
        _ENGINE_CACHE.update(key=key, engine=engine)
    else:
        _ENGINE_CACHE["engine"].cfg = EngineConfig.from_settings(cfg_dict)
    return _ENGINE_CACHE["engine"]


def _spec_from_signal(signal) -> SignalSpec:
    symbol = str(signal.symbol or "XAUUSD")
    direction = str(getattr(signal.direction, "value", signal.direction) or "BUY").upper()
    entry = float(signal.entry or 0.0) or None
    return SignalSpec(
        signal_id=int(signal.id),
        symbol=symbol,
        side=Side.BUY if direction == "BUY" else Side.SELL,
        sl=float(signal.sl or 0.0),
        entry_hint=entry,
        pip_size=float(_calc_pip_size(symbol) or 0.1),
        max_deviation_pips=15.0,
        display_no=int(getattr(signal, "signal_no", 0) or 0),
    )


class ExnessTrader:
    """Eski interfeys: channel_inbox / tracker / bot handlers shu metodlarni chaqiradi."""

    @staticmethod
    async def mark_failed(session, signal, reason: str) -> None:
        """Signalga 'MT5 ochilmadi' belgisini qo'yadi (KIRISH BAJARILDI deb yozilmasin)."""
        try:
            signal.entry_note = ("MT5 ochilmadi: " + str(reason))[:96]
            await session.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[EX-ENGINE] mark_failed: %s", exc)

    @staticmethod
    async def is_exness_active(session) -> bool:
        try:
            cfg = await brk.load_cfg(session)
            return bool(cfg and brk.is_ready(cfg) and brk.is_exness(cfg))
        except Exception:
            return False

    @staticmethod
    async def get_bridge(session):
        try:
            cfg = await brk.load_cfg(session)
            if not (cfg and brk.is_ready(cfg) and brk.is_exness(cfg)):
                return None
            bridge = _fresh_bridge(cfg)
            if not bridge:
                return None
            if not await bridge.ensure_connected():
                for _ in range(2):
                    await asyncio.sleep(0.5)
                    if await bridge.ensure_connected():
                        break
            return bridge
        except Exception as exc:
            logger.warning("[EX-ENGINE] get_bridge xatosi: %s", exc)
            return None

    @classmethod
    async def _engine(cls, session):
        bridge = await cls.get_bridge(session)
        if not bridge:
            return None, None
        cfg = await ls.get_parts_config(session, None)
        return _get_engine(bridge, cfg), bridge

    @classmethod
    async def execute_signal(cls, session, signal, notifier=None) -> dict[str, Any]:
        engine, _ = await cls._engine(session)
        if engine is None:
            await _notify_text(f"\u274c Signal #{signal.id}: MT5 OCHILMADI \u2014 Exness broker ulanmagan. Savdo ochilmadi.")
            return {"ok": False, "reason": "bridge_unavailable"}
        try:
            res = await engine.open_signal(_spec_from_signal(signal))
        except Exception as exc:
            logger.exception("[EX-ENGINE] open_signal xatosi: %s", exc)
            await _notify_text(f"\u274c Signal #{signal.id}: MT5 OCHILMADI \u2014 xato: {exc}. Savdo ochilmadi.")
            return {"ok": False, "reason": f"exception: {exc}"}
        if res.get("reason") == "duplicate":
            return {"ok": True, "already_executed": True}
        if res.get("ok"):
            _PROCESSED_SIGNALS.add(int(signal.id))
            # v7: kartada MT5 haqiqiy kirish narxi va TP lari ko'rinsin
            t = engine.store.get_trade(int(signal.id)) or {}
            return {"ok": True, "state": res.get("state"), "entry": t.get("entry"),
                    "tp1": t.get("tp1"), "tp2": t.get("tp2")}
        return {"ok": False, "reason": res.get("reason") or res.get("state") or "failed"}

    @classmethod
    async def track_cycle(cls, session, bridge, notifier=None) -> None:
        """Har 1–2 soniyada chaqiriladi (broker_exness_exec)."""
        try:
            cfg = await ls.get_parts_config(session, None)
        except Exception:
            cfg = {}
        engine = _get_engine(bridge, cfg)
        await engine.tick()
        try:
            from app.services.mt5_signal_sync import sync_closed_signals
            await sync_closed_signals(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[MT5-SYNC] natija yozilmadi: %s", exc)

    @classmethod
    async def manual_be(cls, session, signal_id: int) -> dict[str, Any]:
        engine, _ = await cls._engine(session)
        if engine is None:
            return {"ok": False, "error": "Exness aloqasi yo'q"}
        return await engine.manual_be(int(signal_id))

    @classmethod
    async def manual_close_lot1(cls, session, signal_id: int) -> dict[str, Any]:
        engine, _ = await cls._engine(session)
        if engine is None:
            return {"ok": False, "error": "Exness aloqasi yo'q"}
        return await engine.manual_close_group1(int(signal_id))

    @classmethod
    async def manual_close_all(cls, session, signal_id: int) -> dict[str, Any]:
        engine, _ = await cls._engine(session)
        if engine is None:
            return {"ok": False, "error": "Exness aloqasi yo'q"}
        return await engine.manual_close_all(int(signal_id))

    @classmethod
    async def get_live_status(cls, session, signal_id: int) -> dict[str, Any]:
        engine, _ = await cls._engine(session)
        if engine is None:
            return {"ok": False, "error": "Exness aloqasi yo'q"}
        st = await engine.status(int(signal_id))
        if not st.get("ok"):
            return st
        legs = ", ".join(f"Lot{n}(TP{g}): {s}" for n, g, s, _sl in st["legs"])
        text = (f"📊 Signal #{signal_id} jonli holati (Exness MT5):\n\n"
                f"• Holat: {st['state']}\n"
                f"• Kirish narxi: {st['entry']}\n"
                f"• Lotlar: {legs}\n"
                f"• Suzuvchi PnL: {st['floating_pnl']:+,.2f}$")
        return {"ok": True, "text": text, "pnl": st["floating_pnl"], "pips": None}
