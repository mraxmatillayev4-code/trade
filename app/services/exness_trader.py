"""app/services/exness_trader.py - UNIFIED EXNESS MT5 TRADING & TRACKING ENGINE.

Foydalanuvchi talabi bo'yicha NOLDAN YAXLIT qilib yozilgan tizim:
1. LOT OCHILISHI (Order Execution):
   - Qat'iy dublikatsiz (atomic deduplication).
   - Sozlamalardagi qismlar bo'yicha (standart: 1 ta Lot 1 + 1 ta Lot 2, jami 2 ta lot).
   - Hech qachon 4 ta lot yoki takroriy buyruq ochilmaydi.
2. TP VA STOP LOSS QO'YILISHI (SL/TP Placement & Enforcement):
   - Lot 1: Mustaqil TP1 (+30 pip) va Stop Loss.
   - Lot 2: Mustaqil TP2 (+50 pip) va Stop Loss.
   - MT5 serverida darhol tasdiqlanadi va mustahkamlanadi.
3. KUZATILISHI (Live MT5 Tracking):
   - MT5 dagi ochiq pozitsiyalarni ticketlar bo'yicha jonli kuzatadi.
4. STOP LOSSNI KO'CHIRILISHI (Auto Breakeven / BE):
   - Lot 1 yopilishi (TP1 ga yetishi) bilan Lot 2 Stop Lossi MT5 da zudlik bilan
     kirish narxiga (+10 pip BE) suriladi. Xavf 0.00$ bo'ladi.
5. NATIJASINI KUZATILISHI VA KVITANSIYA (Deals History & Official Result):
   - Lot 2 ham yopilganda MT5 deals tarixidan haqiqiy naqd $ va pips olinib,
     yakuniy natija kartasi (kvitansiya) Telegramga chiqariladi.
6. INTERAKTIV TUGMALAR:
   - [ 🛡 Bezubitok (BE) ]: Stop Lossni MT5 da zudlik bilan kirish narxiga suradi.
   - [ 💰 50% Yopish ]: Lot 1 ni MT5 da yopadi va Lot 2 ni BE ga o'tkazadi.
   - [ ❌ Bitimni yopish ]: Barcha ochiq lotlarni MT5 da bozor narxida yopadi.
   - [ 📊 Jonli holat ]: Real Exness MT5 suzuvchi PnL va pipsni ko'rsatadi.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from sqlalchemy import select

from app.core.logging import get_logger
from app.database import crud
from app.database.models.paper import PaperPosition
from app.database.models.signal import Signal
from app.engine.sizing import pip_size as _calc_pip_size
from app.services import broker as brk
from app.services import lot_settings as ls
from app.services.broker_exness import ExnessDirectBridge
from app.services.broker_exness_exec import _fresh_bridge

logger = get_logger("exness_trader")

# Global holat va atomik qulflar
_EXEC_LOCK = asyncio.Lock()
_PROCESSED_SIGNALS: set[int] = set()
_ACTIVE_TRADES: dict[int, dict[str, Any]] = {}  # signal_id -> trade_info


class ExnessTrader:
    """Exness MT5 yagona va bog'liq savdo menejeri."""

    @staticmethod
    async def is_exness_active(session) -> bool:
        """Exness brokeri sozlangan va faol ekanligini tekshirish."""
        try:
            cfg = await brk.load_cfg(session)
            return bool(cfg and brk.is_ready(cfg) and brk.is_exness(cfg))
        except Exception:
            return False

    @staticmethod
    async def get_bridge(session) -> ExnessDirectBridge | None:
        """Faol Exness ko'prigini olish va ulanishini kafolatlash."""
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
            return bridge if bridge.is_connected else None
        except Exception as exc:
            logger.warning("[EX-TRADER] get_bridge xatosi: %s", exc)
            return None

    # =========================================================================
    # 1. LOT OCHILISHI VA TP/SL O'RNATILISHI (Order Execution)
    # =========================================================================
    @classmethod
    async def execute_signal(
        cls,
        session,
        signal: Signal,
        notifier: Callable | None = None,
    ) -> dict[str, Any]:
        """Signal bo'yicha Exness MT5 da qat'iy belgilangan lotlarni ochish.
        
        Dublikatga qarshi atomik himoya mavjud: ayni bir signal hech qachon
        2 marta yoki 4 ta lot bo'lib ochilmaydi. Faqat belgilangan Lot 1 va Lot 2.
        """
        sid = int(signal.id)

        async with _EXEC_LOCK:
            # 1. Dublikat tekshiruvi (xotira va baza orqali)
            if sid in _PROCESSED_SIGNALS or sid in _ACTIVE_TRADES:
                logger.warning("[EX-TRADER] Signal #%s allaqachon bajarilgan, qayta ochish bloklandi!", sid)
                return {"ok": True, "already_executed": True}

            # Baza tekshiruvi: ushbu signalga tegishli broker_ticket li pozitsiya bormi?
            existing_pos = (await session.execute(
                select(PaperPosition).where(
                    PaperPosition.signal_id == sid,
                    PaperPosition.broker_ticket.isnot(None),
                )
            )).scalars().first()
            if existing_pos:
                logger.warning("[EX-TRADER] Signal #%s bazada ticketga ega, qayta ochilmaydi!", sid)
                _PROCESSED_SIGNALS.add(sid)
                return {"ok": True, "already_executed": True}

            bridge = await cls.get_bridge(session)
            if not bridge:
                logger.warning("[EX-TRADER] Exness ko'prigi faol emas (#%s)", sid)
                return {"ok": False, "reason": "bridge_unavailable"}

            # Sozlamalarni olish (Lot 1, Lot 2 parametrlari)
            parts = await ls.get_parts_config(session, None)
            p1_count = max(1, int(parts.get("p1_count", 1) or 1))
            p2_count = max(1, int(parts.get("p2_count", 1) or 1))
            p1_lot = max(0.01, round(float(parts.get("p1_lot", 0.01) or 0.01), 2))
            p2_lot = max(0.01, round(float(parts.get("p2_lot", 0.01) or 0.01), 2))
            p1_pips = float(parts.get("p1_pips", 30.0) or 30.0)
            p2_pips = float(parts.get("p2_pips", 50.0) or 50.0)
            be_enabled = bool(parts.get("be_enabled", True))

            symbol_raw = str(signal.symbol or "XAUUSD")
            actual_sym = bridge.resolve_symbol(symbol_raw)
            direction_str = str(signal.direction or "BUY").upper()
            is_buy = (direction_str == "BUY")

            # Jonli bozor narxi va pip o'lchami
            px_info = await bridge.get_price(actual_sym) or {}
            live_px = float(px_info.get("ask" if is_buy else "bid") or px_info.get("price") or signal.entry or 0.0)
            pip_sz = float(_calc_pip_size(symbol_raw) or 0.1)

            entry_px = live_px if live_px > 0 else float(signal.entry or 0.0)
            sl_px = float(signal.sl or 0.0)

            # TP1 va TP2 hisoblash (kanal signali yoki qismlar sozlamasi bo'yicha)
            if is_buy:
                tp1_calc = entry_px + (p1_pips * pip_sz)
                tp2_calc = entry_px + (p2_pips * pip_sz)
            else:
                tp1_calc = entry_px - (p1_pips * pip_sz)
                tp2_calc = entry_px - (p2_pips * pip_sz)

            tp1_px = float(signal.tp1 or tp1_calc)
            tp2_px = float(signal.tp2 or signal.tp3 or tp2_calc)

            logger.info(
                "[EX-TRADER] Signal #%s MT5 ga yuborilmoqda: %s %s | Entry=%.2f SL=%.2f TP1=%.2f TP2=%.2f | L1=%.2f L2=%.2f",
                sid, actual_sym, direction_str, entry_px, sl_px, tp1_px, tp2_px, p1_lot, p2_lot
            )

            opened_tickets: list[int] = []
            opened_prices: list[float] = []
            lot1_tickets: list[int] = []
            lot2_tickets: list[int] = []

            # --- LOT 1 OCHISH (TP1 bilan) ---
            for _ in range(p1_count):
                res1 = await bridge.open_market(
                    actual_sym, direction_str, p1_lot,
                    sl=sl_px, tp=tp1_px,
                    comment=f"SINO #{sid} L1",
                )
                if res1.get("ok"):
                    t1 = int(res1.get("ticket") or 0)
                    if t1 > 0:
                        opened_tickets.append(t1)
                        lot1_tickets.append(t1)
                    p1 = float(res1.get("price") or 0.0)
                    if p1 > 0:
                        opened_prices.append(p1)

            # --- LOT 2 OCHISH (TP2 bilan) ---
            for _ in range(p2_count):
                res2 = await bridge.open_market(
                    actual_sym, direction_str, p2_lot,
                    sl=sl_px, tp=tp2_px,
                    comment=f"SINO #{sid} L2",
                )
                if res2.get("ok"):
                    t2 = int(res2.get("ticket") or 0)
                    if t2 > 0:
                        opened_tickets.append(t2)
                        lot2_tickets.append(t2)
                    p2 = float(res2.get("price") or 0.0)
                    if p2 > 0:
                        opened_prices.append(p2)

            if not opened_tickets:
                logger.error("[EX-TRADER] Signal #%s: MT5 da hech qanday lot ochilmadi!", sid)
                return {"ok": False, "reason": "mt5_open_failed"}

            # Haqiqiy ochilish narxi
            real_entry = opened_prices[0] if opened_prices else entry_px
            signal.entry = real_entry
            signal.is_active = True
            await session.commit()

            # 2. Xotirada kuzatuv kartotekasini ro'yxatdan o'tkazish
            _PROCESSED_SIGNALS.add(sid)
            _ACTIVE_TRADES[sid] = {
                "signal_id": sid,
                "symbol": actual_sym,
                "direction": direction_str,
                "is_buy": is_buy,
                "entry": real_entry,
                "sl": sl_px,
                "tp1": tp1_px,
                "tp2": tp2_px,
                "p1_pips": p1_pips,
                "p2_pips": p2_pips,
                "pip_size": pip_sz,
                "be_enabled": be_enabled,
                "be_applied": False,
                "lot1_tickets": lot1_tickets,
                "lot2_tickets": lot2_tickets,
                "all_tickets": set(opened_tickets),
                "lot1_closed": False,
                "lot2_closed": False,
                "opened_at": time.time(),
            }

            # 3. Ichki PaperPosition yozuvlarini yaratish (stats va hisobotlar uchun)
            # Muhim: skip_broker_queue=True bilan yaratiladi, broker navbatiga qayta tushib dublikat ochilmaydi!
            try:
                from app.paper_trading.engine import PaperEngine
                db_ids = await crud.get_all_active_users(session)
                pe = PaperEngine()
                await pe.open_for_signal(session, signal, db_ids, skip_broker_queue=True)
                # Baza yozuvlariga broker_ticket ni bog'lab qo'yamiz
                user_positions = list((await session.execute(
                    select(PaperPosition).where(
                        PaperPosition.signal_id == sid,
                    ).order_by(PaperPosition.id)
                )).scalars().all())
                for idx, pos in enumerate(user_positions):
                    if idx < len(opened_tickets):
                        pos.broker_ticket = int(opened_tickets[idx])
                await session.commit()
            except Exception as pe_err:
                logger.debug("[EX-TRADER] PaperPosition bog'lash xatosi: %s", pe_err)

            logger.info(
                "[EX-TRADER] Signal #%s MT5 da MUVAFFAQYATLI OCHILDI! Tickets: %s (L1=%s, L2=%s)",
                sid, opened_tickets, lot1_tickets, lot2_tickets
            )

            # 4. Telegram orqali rasmiy interaktiv signal kartasini yuborish
            if notifier:
                try:
                    if callable(notifier):
                        await notifier(signal)
                    elif hasattr(notifier, "send_signal"):
                        await notifier.send_signal(signal)
                except Exception as notif_err:
                    logger.warning("[EX-TRADER] Notifier xatosi: %s", notif_err)

            return {
                "ok": True,
                "tickets": opened_tickets,
                "lot1_tickets": lot1_tickets,
                "lot2_tickets": lot2_tickets,
                "entry": real_entry,
            }

    # =========================================================================
    # 2. JONLI KUZATUV, BREAKEVEN (BE) VA NATIJANI QAYD ETISH
    # =========================================================================
    @classmethod
    async def track_cycle(cls, session, bridge: ExnessDirectBridge, notifier=None) -> None:
        """Har 1-2 soniyada fonda ishlovchi jonli MT5 kuzatuv sikli.
        
        - Pozitsiyalarni ticketlar bo'yicha kuzatadi.
        - Lot 1 yopilganda Lot 2 ni avtomatik Breakeven (kirish narxiga) suradi.
        - Barcha lotlar yopilganda MT5 deals tarixidan aniq natijani olib kvitansiya chiqaradi.
        """
        if not _ACTIVE_TRADES:
            return

        try:
            live_poss = await bridge.positions()
        except Exception:
            return

        if live_poss is None:
            return

        open_tickets = {int(p["ticket"]): p for p in live_poss}
        finished_signals: list[int] = []

        for sid, trade in list(_ACTIVE_TRADES.items()):
            l1_tickets = trade.get("lot1_tickets", [])
            l2_tickets = trade.get("lot2_tickets", [])
            all_tkts = trade.get("all_tickets", set())

            # A. Lot 1 tekshiruvi: hali ochiqmi?
            l1_still_open = any(t in open_tickets for t in l1_tickets)
            if not l1_still_open and not trade.get("lot1_closed"):
                trade["lot1_closed"] = True
                logger.info("[EX-TRADER] Signal #%s: Lot 1 yopildi! (tickets=%s)", sid, l1_tickets)

                # --- 4. STOP LOSSNI KO'CHIRILISHI (Auto Breakeven / BE) ---
                if trade.get("be_enabled", True) and not trade.get("be_applied"):
                    # Lot 2 hali ochiq bo'lsa, uning Stop Lossini kirish narxiga suramiz
                    l2_open_now = [t for t in l2_tickets if t in open_tickets]
                    if l2_open_now:
                        is_buy = trade["is_buy"]
                        pip_sz = trade["pip_size"]
                        # Kichik +10 pip kafolatlangan foyda bilan BE
                        be_sl = trade["entry"] + (10.0 * pip_sz if is_buy else -10.0 * pip_sz)
                        be_sl = round(be_sl, 2 if be_sl > 500 else 5)

                        be_success = False
                        for t2 in l2_open_now:
                            mod_res = await bridge.modify_sl(trade["symbol"], sl=be_sl, ticket=t2)
                            if mod_res.get("ok"):
                                be_success = True

                        if be_success:
                            trade["be_applied"] = True
                            logger.info("[EX-TRADER] Signal #%s: Lot 2 BE ga surildi! (SL=%.2f)", sid, be_sl)
                            # Telegramga BE bildirishnomasi
                            try:
                                pair_lbl = trade["symbol"].replace("m", "").replace("c", "").replace("/", "")
                                be_msg = (
                                    f"🎯 <b>{pair_lbl} — Lot 1 TP1 (+{trade['p1_pips']:.0f} pip) da yopildi!</b> 💵\n\n"
                                    f"🛡 <b>Breakeven faollashtirildi:</b>\n"
                                    f"Lot 2 Stop Lossi kirish narxiga (<code>{be_sl:,.2f}</code>) surildi.\n"
                                    f"Xavf: <b>0.00$</b> (bitim to'liq zararsiz)!"
                                )
                                from app.notifications.telegram import TelegramNotifier, get_bot
                                _b = get_bot()
                                if _b:
                                    await TelegramNotifier(_b).send_event(be_msg)
                                elif notifier and hasattr(notifier, "send_event"):
                                    await notifier.send_event(be_msg)
                            except Exception as be_notif_err:
                                logger.debug("[EX-TRADER] BE bildirishnoma xatosi: %s", be_notif_err)

            # B. Lot 2 tekshiruvi: hali ochiqmi?
            l2_still_open = any(t in open_tickets for t in l2_tickets)
            if not l2_still_open and not trade.get("lot2_closed"):
                trade["lot2_closed"] = True
                logger.info("[EX-TRADER] Signal #%s: Lot 2 yopildi! (tickets=%s)", sid, l2_tickets)

            # C. BARCHA LOTLAR YOPILDIMI? (Yakuniy natija)
            if not l1_still_open and not l2_still_open:
                finished_signals.append(sid)

        # Yakunlangan signallarning rasmiy kvitansiyasini chiqarish
        for sid in finished_signals:
            trade_done = _ACTIVE_TRADES.pop(sid, None)
            if trade_done:
                await cls._finalize_trade(session, trade_done, bridge, notifier)

    # =========================================================================
    # 3. YAKUNIY NATIJA VA KVITANSIYA (Deals History)
    # =========================================================================
    @classmethod
    async def _finalize_trade(
        cls,
        session,
        trade: dict[str, Any],
        bridge: ExnessDirectBridge,
        notifier=None,
    ) -> None:
        """Bitim to'liq yopilganda MT5 deals tarixidan aniq netto foyda va pipsni hisoblab e'lon qilish."""
        sid = int(trade["signal_id"])
        sig = await crud.get_signal_by_id(session, sid)
        if not sig:
            return

        sig.is_active = False
        sig.closed_at = sig.closed_at or time.strftime("%Y-%m-%d %H:%M:%S")

        # MT5 deals tarixidan kvitansiya olish
        deals = await bridge.history_deals(limit=40) or []
        sig_tickets = trade.get("all_tickets", set())

        matched_deals: list[dict] = []
        for d in deals:
            d_pos = int(d.get("position_id") or d.get("order") or 0)
            d_entry = str(d.get("entry") or "").upper().strip()
            # Faqat bizning ticketlarga tegishli chiqish (OUT) deal lari
            if (d_pos in sig_tickets or int(d.get("ticket") or 0) in sig_tickets):
                if d_entry in ("1", "OUT", "ENTRY_OUT") or float(d.get("profit") or 0.0) != 0.0:
                    matched_deals.append(d)

        # Agar ticket bo'yicha topilmasa, vaqt va simvol bo'yicha oxirgi 2 ta deal ni olamiz
        if not matched_deals:
            sym_clean = trade["symbol"].upper().replace("/", "").replace("M", "")
            for d in deals:
                d_sym = str(d.get("symbol") or "").upper().replace("/", "").replace("M", "")
                if sym_clean in d_sym:
                    d_entry = str(d.get("entry") or "").upper().strip()
                    if d_entry in ("1", "OUT", "ENTRY_OUT") or float(d.get("profit") or 0.0) != 0.0:
                        matched_deals.append(d)
                        if len(matched_deals) >= 2:
                            break

        net_profit = sum(float(d.get("profit") or 0.0) for d in matched_deals)
        sig.result = "WIN" if net_profit > 0.05 else ("BREAKEVEN" if abs(net_profit) <= 0.05 else "LOSS")
        await session.commit()

        # Paper pozitsiyalarni ham yopilgan deb belgilaymiz
        try:
            from app.core.enums import PaperStatus
            user_positions = list((await session.execute(
                select(PaperPosition).where(
                    PaperPosition.signal_id == sid,
                    PaperPosition.status == PaperStatus.OPEN.value,
                )
            )).scalars().all())
            for p in user_positions:
                p.status = PaperStatus.CLOSED.value
                p.closed_pnl = net_profit / max(1, len(user_positions))
            await session.commit()
        except Exception:
            pass

        logger.info("[EX-TRADER] Signal #%s YAKUNLANDI: Result=%s, Profit=%.2f$", sid, sig.result, net_profit)

        # Telegram natija kartasini yuborish
        try:
            from app.notifications.telegram import TelegramNotifier, get_bot
            _b = get_bot()
            _tn = TelegramNotifier(_b) if _b else (notifier if hasattr(notifier, "send_result") else None)
            if _tn:
                await _tn.send_result(sig, session=session)
        except Exception as res_err:
            logger.warning("[EX-TRADER] Natija yuborish xatosi: %s", res_err)

    # =========================================================================
    # 4. INTERAKTIV TUGMALAR (Chatdagi tugmalar bilan to'g'ridan-to'g'ri boshqaruv)
    # =========================================================================
    @classmethod
    async def manual_be(cls, session, signal_id: int) -> dict[str, Any]:
        """[ 🛡 Bezubitok (BE) ] tugmasi: Stop Lossni MT5 da zudlik bilan kirish narxiga suradi."""
        sig = await crud.get_signal_by_id(session, signal_id)
        if not sig or not sig.entry:
            return {"ok": False, "error": "Signal topilmadi"}

        bridge = await cls.get_bridge(session)
        if not bridge:
            return {"ok": False, "error": "Exness aloqasi yo'q"}

        new_sl = round(float(sig.entry), 2 if float(sig.entry) > 500 else 5)
        sig.sl = new_sl

        # Ochiq pozitsiyalarni topamiz
        poss = await bridge.positions() or []
        mod_count = 0
        trade = _ACTIVE_TRADES.get(signal_id)
        target_tickets = trade.get("all_tickets", set()) if trade else set()

        for p in poss:
            t = int(p.get("ticket") or 0)
            p_comm = str(p.get("comment") or "")
            if t in target_tickets or f"#{signal_id}" in p_comm or str(signal_id) in p_comm:
                res = await bridge.modify_sl(str(p.get("symbol")), sl=new_sl, ticket=t)
                if res.get("ok"):
                    mod_count += 1

        if trade:
            trade["be_applied"] = True

        await session.commit()
        return {"ok": True, "sl": new_sl, "modified": mod_count}

    @classmethod
    async def manual_close_lot1(cls, session, signal_id: int) -> dict[str, Any]:
        """[ 💰 50% Yopish ] tugmasi: Lot 1 ni MT5 da yopadi va Lot 2 ni BE ga o'tkazadi."""
        bridge = await cls.get_bridge(session)
        if not bridge:
            return {"ok": False, "error": "Exness aloqasi yo'q"}

        poss = await bridge.positions() or []
        trade = _ACTIVE_TRADES.get(signal_id)
        l1_tickets = trade.get("lot1_tickets", []) if trade else []

        closed_any = False
        for p in poss:
            t = int(p.get("ticket") or 0)
            p_comm = str(p.get("comment") or "")
            if t in l1_tickets or (f"#{signal_id}" in p_comm and "L1" in p_comm):
                c_res = await bridge.close_position(t, str(p.get("symbol")), str(p.get("type")))
                if c_res.get("ok"):
                    closed_any = True

        if trade:
            trade["lot1_closed"] = True

        # Lot 2 ni zudlik bilan BE ga suramiz
        await cls.manual_be(session, signal_id)
        return {"ok": True, "closed": closed_any}

    @classmethod
    async def manual_close_all(cls, session, signal_id: int) -> dict[str, Any]:
        """[ ❌ Bitimni yopish ] tugmasi: Signalning barcha lotlarini MT5 da bozor narxida yopadi."""
        bridge = await cls.get_bridge(session)
        if not bridge:
            return {"ok": False, "error": "Exness aloqasi yo'q"}

        poss = await bridge.positions() or []
        trade = _ACTIVE_TRADES.get(signal_id)
        all_tkts = trade.get("all_tickets", set()) if trade else set()

        closed_count = 0
        for p in poss:
            t = int(p.get("ticket") or 0)
            p_comm = str(p.get("comment") or "")
            if t in all_tkts or f"#{signal_id}" in p_comm or str(signal_id) in p_comm:
                c_res = await bridge.close_position(t, str(p.get("symbol")), str(p.get("type")))
                if c_res.get("ok"):
                    closed_count += 1

        if trade:
            trade["lot1_closed"] = True
            trade["lot2_closed"] = True

        return {"ok": True, "closed_count": closed_count}

    @classmethod
    async def get_live_status(cls, session, signal_id: int) -> dict[str, Any]:
        """[ 📊 Jonli holat ] tugmasi: MT5 dan real suzuvchi foyda ($) va pipsni o'qib beradi."""
        sig = await crud.get_signal_by_id(session, signal_id)
        if not sig:
            return {"ok": False, "error": "Signal topilmadi"}

        bridge = await cls.get_bridge(session)
        if not bridge:
            return {"ok": False, "error": "Exness aloqasi yo'q"}

        poss = await bridge.positions() or []
        trade = _ACTIVE_TRADES.get(signal_id)
        all_tkts = trade.get("all_tickets", set()) if trade else set()

        matched_positions: list[dict] = []
        for p in poss:
            t = int(p.get("ticket") or 0)
            p_comm = str(p.get("comment") or "")
            if t in all_tkts or f"#{signal_id}" in p_comm or str(signal_id) in p_comm:
                matched_positions.append(p)

        cur_px = 0.0
        try:
            actual_sym = bridge.resolve_symbol(str(sig.symbol or "XAUUSD"))
            p_info = await bridge.get_price(actual_sym) or {}
            cur_px = float(p_info.get("price") or p_info.get("bid") or sig.entry or 0.0)
        except Exception:
            cur_px = float(sig.entry or 0.0)

        entry = float(sig.entry or 0.0)
        pip_sz = float(_calc_pip_size(sig.symbol or "XAUUSD") or 0.1)
        is_buy = (str(sig.direction).upper() == "BUY")

        pips = ((cur_px - entry) if is_buy else (entry - cur_px)) / pip_sz if pip_sz else 0.0
        tot_profit = sum(float(p.get("profit") or 0.0) for p in matched_positions)
        icon = "🟢" if tot_profit >= 0 else "🔴"

        status_txt = "FAOL (MT5)" if matched_positions else ("FAOL" if sig.is_active else "YOPILGAN")
        open_lots_info = f"{len(matched_positions)} ta lot ochiq" if matched_positions else "Lotlar yopilgan"

        txt = (
            f"📊 Signal #{signal_id} Jonli Holati (Exness MT5):\n\n"
            f"• Aktiv: {sig.symbol} ({sig.direction})\n"
            f"• Kirish narxi: {entry:,.2f}\n"
            f"• Joriy narx: {cur_px:,.2f} ({pips:+,.1f} pips)\n"
            f"• Stop Loss: {float(sig.sl or 0):,.2f}\n"
            f"• Take Profit: {float(sig.tp1 or 0):,.2f}\n"
            f"• Holat: {status_txt} ({open_lots_info})\n"
            f"• Suzuvchi PnL: {tot_profit:+,.2f}$ {icon}"
        )
        return {"ok": True, "text": txt, "pnl": tot_profit, "pips": pips}
