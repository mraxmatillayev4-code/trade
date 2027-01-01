"""Savdo engine: ochish → kuzatish → TP1 dan keyin BE → yakuniy natija.

Lotlar ikki TP guruhiga bo'linadi (sozlamalardan):
  TP1 guruhi: tp1.count ta lot, har biri tp1.lot hajmida, tp1.pips masofada TP.
  TP2 guruhi: tp2.count ta lot, har biri tp2.lot hajmida, tp2.pips masofada TP.
Hammasining SL — signal SL.

Asosiy qoidalar
---------------
1. Holat faqat SQLite da. Restart bo'lsa tick() o'sha joydan davom etadi.
2. Buyurtma yuborishdan OLDIN lot yozuvi PENDING qilib saqlanadi.
3. Javob noaniq bo'lsa (timeout) QAYTA BUYURTMA BERILMAYDI — avval broker'da shu comment bor-yo'qligi tekshiriladi.
4. TP1 guruhidan biror lot TP da yopilsa va BE yoqilgan bo'lsa, TP2 guruhidagi ochiq lotlarning SL
   kirish narxiga (+be_buffer) suriladi. TP1 guruhi SL bilan yopilsa — BE yo'q.
5. BE dan keyin brokerdagi haqiqiy SL o'qilib tasdiqlanadi.
6. Natija faqat hamma lotlar yopilgandan keyin, broker tarixidagi real foyda bilan yoziladi.
7. SL/TP o'rnatilmagan pozitsiya qoldirilmaydi: o'rnatib bo'lmasa darhol yopiladi.
8. TP narxi signaldan emas, sozlamadagi pip masofasidan hisoblanadi (joriy bozor narxidan).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from .broker import BrokerPort
from .models import (
    ClosedInfo, EngineConfig, LegState, Outcome, PositionInfo, Side, SignalSpec, TradeState,
)
from .store import Store
from . import cards

log = logging.getLogger("mt5_engine")

Notify = Callable[[str], Awaitable[None] | None]
_OPEN_STATES = (TradeState.OPEN.value, TradeState.NEEDS_REVIEW.value)


class TradeEngine:
    def __init__(self, broker: BrokerPort, store: Store, config: EngineConfig | None = None,
                 notify: Optional[Notify] = None) -> None:
        self.broker = broker
        self.store = store
        self.cfg = config or EngineConfig()
        self.cfg.validate()
        self._notify_cb = notify
        self._lock = asyncio.Lock()

    # ================================================================ utils
    async def _say(self, text: str) -> None:
        log.info(text.replace("\n", " | "))
        if self._notify_cb is None:
            return
        try:
            r = self._notify_cb(text)
            if asyncio.iscoroutine(r):
                await r
        except Exception as exc:  # bildirishnoma xatosi savdoni to'xtatmasin
            log.warning("notify xatosi: %s", exc)

    def _comment(self, sid: int, leg: int) -> str:
        # v6: har bitim uchun unikal token — eski tarixdagi bir xil comment bilan adashmaslik
        if not self.cfg.comment_token:
            return f"{self.cfg.comment_prefix}-{sid}-L{leg}"
        t = self.store.get_trade(sid)
        token = format(int(t["created_at"]) % 65536, "04x") if t else "0000"
        return f"{self.cfg.comment_prefix}-{sid}-{token}-L{leg}"

    @staticmethod
    def _dir(side: str) -> int:
        return 1 if side == Side.BUY.value else -1

    def _be_target(self, trade: dict) -> float:
        d = self._dir(trade["side"])
        return round(trade["entry"] + d * self.cfg.be_buffer_pips * trade["pip_size"], 5)

    @staticmethod
    def _sl_improves(trade: dict, current_sl: float, target: float) -> bool:
        """SL faqat foydali tomonga suriladi (zararni kattalashtirmaslik)."""
        if not current_sl:
            return True
        d = 1 if trade["side"] == Side.BUY.value else -1
        return (target - current_sl) * d > 0

    def _pips_of(self, trade: dict, leg: dict) -> float:
        if leg["exit_price"] is None or leg["open_price"] is None:
            return 0.0
        d = self._dir(trade["side"])
        return (leg["exit_price"] - leg["open_price"]) * d / trade["pip_size"]

    def _plan(self, sig: SignalSpec, market: float) -> list[tuple[int, int, float, float]]:
        """Lotlar rejasi: [(leg_no, grp, volume, tp)]. TP sozlamadagi pipdan hisoblanadi."""
        d = self._dir(sig.side.value)
        plan: list[tuple[int, int, float, float]] = []
        n = 0
        for grp, g in ((1, self.cfg.tp1), (2, self.cfg.tp2)):
            for _ in range(g.count):
                n += 1
                tp = round(market + d * g.pips * sig.pip_size, 5)
                plan.append((n, grp, g.lot, tp))
        return plan

    # ===================================================== 1. OCHISH
    async def open_signal(self, sig: SignalSpec) -> dict:
        async with self._lock:
            return await self._open_signal(sig)

    async def _open_signal(self, sig: SignalSpec) -> dict:
        sid = sig.signal_id
        if not self.store.insert_trade(
            signal_id=sid, symbol=sig.symbol, side=sig.side.value, sl=sig.sl, pip_size=sig.pip_size,
        ):
            return {"ok": False, "reason": "duplicate"}

        px = await self.broker.price(sig.symbol, sig.side)
        if px is None:
            return await self._fail(sid, "narx olinmadi (MT5 ulanmagan)")
        if sig.entry_hint:
            dev = abs(px - sig.entry_hint) / sig.pip_size
            if dev > sig.max_deviation_pips:
                return await self._fail(sid, f"narx signaldan {dev:.1f} pip uzoq (limit {sig.max_deviation_pips})")

        plan = self._plan(sig, px)
        if not plan:
            return await self._fail(sid, "lotlar soni 0")
        tp1 = next((p[3] for p in plan if p[1] == 1), None)
        tp2 = next((p[3] for p in plan if p[1] == 2), None)
        self.store.update_trade(sid, tp1=tp1, tp2=tp2, display_no=int(sig.display_no or 0))

        for leg_no, grp, volume, tp in plan:
            self.store.insert_leg(sid, leg_no, grp, self._comment(sid, leg_no), volume, tp, sig.sl)
            await self._send_leg(sig, leg_no, grp, volume, tp)

        legs = self.store.get_legs(sid)
        states = {l["state"] for l in legs}
        if LegState.UNKNOWN.value in states:
            new_state = TradeState.NEEDS_REVIEW
        elif states & {LegState.OPEN.value, LegState.CLOSED.value}:
            new_state = TradeState.OPEN
        else:
            new_state = TradeState.FAILED

        entry = next((l["open_price"] for l in legs if l["open_price"]), None)
        self.store.update_trade(sid, state=new_state.value, entry=entry)
        # v7: ochilish kartasi yo'q — kanal kartasi bilan dublikat bo'lmasin
        log.info("Signal #%s ochildi: holat=%s kirish=%s", sid, new_state.value, entry)
        return {"ok": new_state != TradeState.FAILED, "state": new_state.value}

    async def _fail(self, sid: int, why: str) -> dict:
        self.store.update_trade(sid, state=TradeState.FAILED.value, note=why)
        await self._say(f"\u274c Signal #{sid}: MT5 OCHILMADI \u2014 {why}. Savdo ochilmadi (paper/virtual emas).")
        return {"ok": False, "reason": why}

    async def _send_leg(self, sig: SignalSpec, leg: int, grp: int, volume: float, tp: float) -> None:
        sid = sig.signal_id
        comment = self._comment(sid, leg)

        r = await self.broker.market_order(sig.symbol, sig.side, volume, sig.sl, tp, comment)

        if r.invalid_stops:
            # Broker SL/TP ni bir vaqtda qabul qilmadi: SL/TP siz ochib, keyin o'rnatamiz.
            r = await self.broker.market_order(sig.symbol, sig.side, volume, 0.0, 0.0, comment)
            if r.ok:
                await self._protect(sig, leg, grp, volume, r.ticket, tp, r.price)
                return
            if r.unknown:
                return await self._resolve_unknown(sig, leg, grp, volume, tp)
            return self._leg_failed(sid, leg, f"invalid stops, fallback ham rad: {r.error}")

        if r.unknown:
            return await self._resolve_unknown(sig, leg, grp, volume, tp)

        if not r.ok:
            return self._leg_failed(sid, leg, r.error or "rad etildi")

        ticket = r.ticket
        if not ticket:
            found = await self.broker.find_by_comment(comment)
            ticket = found.ticket if isinstance(found, PositionInfo) else 0
        if not ticket:
            self.store.update_leg(sid, leg, state=LegState.UNKNOWN.value, open_price=r.price or None)
            await self._say(f"⚠️ Signal #{sid} L{leg}: ochildi, lekin ticket noma'lum — tekshiriladi")
            return

        self.store.update_leg(sid, leg, state=LegState.OPEN.value, ticket=ticket,
                              open_price=r.price or None, sl=sig.sl, tp=tp, missing_ticks=0)
        await self._retarget_tp(sig, leg, grp, ticket, r.price)

    async def _retarget_tp(self, sig: SignalSpec, leg: int, grp: int, ticket: int, fill: float) -> None:
        """v9: TP ni HAQIQIY kirish narxidan qayta hisoblaydi (+30 / +50 pip aniq bo'ladi)."""
        if not fill or not ticket:
            return
        positions = await self.broker.positions() or {}
        if ticket not in positions:  # v10: haqiqiy pozitsiya ticketi comment bo'yicha
            t = self._ticket_by_comment(positions, self._comment(sig.signal_id, leg))
            if t:
                ticket = t
                self.store.update_leg(sig.signal_id, leg, ticket=t)
        g = self.cfg.tp1 if grp == 1 else self.cfg.tp2
        real = round(fill + self._dir(sig.side.value) * g.pips * sig.pip_size, 5)
        cur = next((x["tp"] for x in self.store.get_legs(sig.signal_id) if x["leg"] == leg), None)
        if cur is not None and abs(real - cur) < sig.pip_size * 0.5:
            return
        r = await self.broker.modify_sl(sig.symbol, ticket, sig.sl, real)
        if r.ok:
            self.store.update_leg(sig.signal_id, leg, tp=real)
        else:
            log.warning("Signal #%s L%s: TP qayta hisoblanmadi (%s) — rejadagi TP qoldi", sig.signal_id, leg, r.error)
        # bitim darajasidagi TP1/TP2 — birinchi lotlardan
        legs = self.store.get_legs(sig.signal_id)
        tp1 = next((x["tp"] for x in legs if x["grp"] == 1), None)
        tp2 = next((x["tp"] for x in legs if x["grp"] == 2), None)
        self.store.update_trade(sig.signal_id, tp1=tp1, tp2=tp2)

    async def _protect(self, sig: SignalSpec, leg: int, grp: int, volume: float,
                       ticket: int, tp: float, price: float) -> None:
        """SL/TP siz ochilgan pozitsiyaga SL/TP qo'yadi. Qo'ya olmasa — yopadi."""
        sid = sig.signal_id
        self.store.update_leg(sid, leg, state=LegState.OPEN.value, ticket=ticket,
                              open_price=price or None, sl=sig.sl, tp=tp, missing_ticks=0)
        r = await self.broker.modify_sl(sig.symbol, ticket, sig.sl, tp)
        if r.ok:
            return
        c = await self.broker.close(sig.symbol, ticket, volume, sig.side)
        self.store.update_leg(sid, leg, state=LegState.CLOSED.value if c.ok else LegState.UNKNOWN.value,
                              close_reason="OTHER", profit=0.0 if c.ok else None)
        await self._say(f"🛑 Signal #{sid} L{leg}: SL/TP o'rnatilmadi ({r.error}) — pozitsiya "
                        f"{'yopildi' if c.ok else 'YOPILMADI, QO`LDA YOPING'} (#{ticket})")

    def _leg_failed(self, sid: int, leg: int, why: str) -> None:
        self.store.update_leg(sid, leg, state=LegState.FAILED.value, close_reason=why[:200])

    async def _resolve_unknown(self, sig: SignalSpec, leg: int, grp: int, volume: float, tp: float) -> None:
        """Javob noaniq: qayta buyurtma BERMAYMIZ. Broker'da bor-yo'qligini tekshiramiz."""
        sid = sig.signal_id
        comment = self._comment(sid, leg)
        found = await self.broker.find_by_comment(comment)
        if isinstance(found, PositionInfo):
            if found.sl == 0 or found.tp == 0:
                await self._protect(sig, leg, grp, volume, found.ticket, tp, found.price_open)
            else:
                self.store.update_leg(sid, leg, state=LegState.OPEN.value, ticket=found.ticket,
                                      open_price=found.price_open, sl=sig.sl, tp=tp, missing_ticks=0)
            await self._say(f"✅ Signal #{sid} L{leg}: javob noaniq edi, lekin pozitsiya topildi (#{found.ticket})")
        elif isinstance(found, ClosedInfo):
            self.store.update_leg(sid, leg, state=LegState.CLOSED.value, ticket=found.ticket,
                                  exit_price=found.exit_price, profit=found.profit,
                                  close_reason=found.reason)
        else:
            self.store.update_leg(sid, leg, state=LegState.UNKNOWN.value)
            await self._say(f"🛑 Signal #{sid} L{leg}: buyurtma holati noaniq. Qayta buyurtma BERILMADI. "
                            f"Brokerda qo'lda tekshiring (comment={comment}).")

    # ============================================= 2. KUZATISH (tick)
    async def tick(self) -> None:
        """Har 1–2 soniyada chaqiriladi. Xato bo'lsa keyingi tick da qayta urinadi."""
        async with self._lock:
            positions = await self.broker.positions()
            if positions is None:
                # v5: pozitsiya o'qilmadi — lekin yopilgan lotlarni tarixdan baribir aniqlaymiz
                # (ilgari shu holatda engine butunlay to'xtardi: TP, BE, kvitansiya yo'q edi).
                for trade in self.store.open_trades():
                    try:
                        await self._process(trade["signal_id"], None)
                    except Exception as exc:
                        log.exception("signal #%s tick xatosi (pozitsiyasiz): %s", trade["signal_id"], exc)
                return
            for trade in self.store.open_trades():
                try:
                    await self._process(trade["signal_id"], positions)
                except Exception as exc:
                    log.exception("signal #%s tick xatosi: %s", trade["signal_id"], exc)

    async def _process(self, sid: int, positions: dict[int, PositionInfo]) -> None:
        await self._refresh_legs(sid, positions)

        trade = self.store.get_trade(sid)
        legs = self.store.get_legs(sid)
        g1 = [l for l in legs if l["grp"] == 1]
        g2_open = [l for l in legs if l["grp"] == 2 and l["state"] == LegState.OPEN.value]

        # A. TP1 guruhi holati
        if g1 and trade["state"] in _OPEN_STATES:
            tp_hit = [l for l in g1 if l["state"] == LegState.CLOSED.value and self._is_tp_hit(trade, l)]
            all_g1_closed = all(l["state"] == LegState.CLOSED.value for l in g1)
            if tp_hit and self.cfg.be_enabled:
                self.store.update_trade(sid, state=TradeState.TP1_HIT.value)
                pass  # v6: TP1 kartochkasi lot yopilish kartasi bilan birga keladi (takror xabar yo'q)
            elif all_g1_closed:
                self.store.update_trade(sid, state=TradeState.BE_SKIPPED.value)
                pass  # v11: 'TP dan tashqari' xabari olib tashlandi — yakuniy karta sababni ko'rsatadi
            trade = self.store.get_trade(sid)

        # B. BE: TP2 guruhi lotlarining SL ini kirish narxiga surish / tasdiqlash
        if positions is None:
            pass  # BE/tasdiqlash faqat pozitsiya ma'lum bo'lganda
        elif trade["state"] == TradeState.TP1_HIT.value:
            await self._apply_be(trade, g2_open, positions)
        elif trade["state"] == TradeState.BE_SET.value:
            await self._verify_be(trade, g2_open, positions)

        # B2. TP1 lot kartasi: MT5 kvitansiyasi + BE holati bitta kartada
        await self._send_tp_cards(sid)

        # C. Yakuniy natija
        legs_now = self.store.get_legs(sid)
        states = [l["state"] for l in legs_now]
        if LegState.UNKNOWN.value in states:
            return  # qo'lda tekshiruv kerak — yopilgan deb hisoblamaymiz
        if all(s in (LegState.CLOSED.value, LegState.FAILED.value) for s in states) \
                and LegState.CLOSED.value in states:
            self._finalize(trade, legs_now)
            await self._say_receipt(sid)

    async def _refresh_legs(self, sid: int, positions: dict[int, PositionInfo]) -> None:
        for leg in self.store.get_legs(sid):
            state, n = leg["state"], leg["leg"]
            if state == LegState.OPEN.value:
                leg = self._fix_ticket(sid, leg, positions)  # v10
                if positions is not None and leg["ticket"] in positions:
                    if leg["missing_ticks"]:
                        self.store.update_leg(sid, n, missing_ticks=0)
                    continue
                # Pozitsiya ko'rinmayapti: avval tarixda yopilish bormi, shuni tekshiramiz.
                info = await self.broker.closed_info(leg["ticket"])
                if info is not None:
                    await self._store_closed_notify(sid, n, info)
                    continue
                if positions is None:
                    continue  # pozitsiya ham, tarix ham noma'lum — hech narsa o'zgarmaydi
                # Tarix hali yo'q: qisqa uzilish bo'lishi mumkin — grace davrida kutamiz
                missing = leg["missing_ticks"] + 1
                if missing < self.cfg.missing_grace_ticks:
                    self.store.update_leg(sid, n, missing_ticks=missing)
                elif missing >= self.cfg.missing_grace_ticks * 4:
                    self.store.update_leg(sid, n, state=LegState.UNKNOWN.value)
                    log.warning("Signal #%s L%s (#%s): yopilish tarixi topilmadi", sid, n, leg["ticket"])
                else:
                    self.store.update_leg(sid, n, missing_ticks=missing)
            elif state == LegState.UNKNOWN.value:
                found = await self.broker.find_by_comment(leg["comment"])
                if isinstance(found, PositionInfo):
                    self.store.update_leg(sid, n, state=LegState.OPEN.value, ticket=found.ticket,
                                          open_price=found.price_open, missing_ticks=0)
                elif isinstance(found, ClosedInfo):
                    await self._store_closed_notify(sid, n, found)

    async def _store_closed_notify(self, sid: int, leg: int, info: ClosedInfo) -> None:
        """v7: lot yopilishi faqat saqlanadi. Kartalar _send_tp_cards va _say_receipt da."""
        self._store_closed(sid, leg, info)
        log.info("Signal #%s L%s yopildi: sabab=%s foyda=%.2f", sid, leg, info.reason, info.profit)

    def _store_closed(self, sid: int, leg: int, info: ClosedInfo) -> None:
        reason = info.reason
        if reason == "OTHER":  # v8: MT5 sabab bermadi — chiqish narxini TP/SL bilan solishtiramiz
            trade = self.store.get_trade(sid)
            l = next((x for x in self.store.get_legs(sid) if x["leg"] == leg), None)
            if trade and l:
                tol = 3 * trade["pip_size"]
                ex = info.exit_price
                if l["tp"] is not None and abs(ex - l["tp"]) <= tol:
                    reason = "TP"
                elif l["sl"] is not None and abs(ex - l["sl"]) <= tol:
                    reason = "SL"
                elif l["grp"] == 2 and trade["entry"] is not None and abs(ex - trade["entry"]) <= tol:
                    reason = "SL"  # BE
                else:
                    reason = "MANUAL"
        self.store.update_leg(sid, leg, state=LegState.CLOSED.value, exit_price=info.exit_price,
                              profit=info.profit, close_reason=reason, ticket=info.ticket)

    def _is_tp_hit(self, trade: dict, leg: dict) -> bool:
        if leg["close_reason"] == "TP":
            return True
        if leg["close_reason"] in ("SL", "MANUAL"):
            return False
        # Sabab noma'lum: faqat chiqish narxi TP ga yaqin va foyda musbat bo'lsa TP deb olamiz
        if leg["tp"] is None or leg["exit_price"] is None:
            return False
        tol = trade["pip_size"] * 2
        return (leg["profit"] or 0.0) > 0 and abs(leg["exit_price"] - leg["tp"]) <= tol

    async def _apply_be(self, trade: dict, g2_open: list[dict], positions: dict[int, PositionInfo]) -> None:
        sid = trade["signal_id"]
        # v10: faqat holat bo'yicha (yopilmagan lotlar). Ticket noto'g'ri bo'lsa comment bo'yicha tuzatiladi.
        g2_open = [self._fix_ticket(sid, l, positions) for l in g2_open]
        if not g2_open:
            self.store.update_trade(sid, state=TradeState.BE_SKIPPED.value,
                                    note="TP2 lotlari BE dan oldin yopilgan — BE qo'yilmadi")
            return
        todo = []
        for l in g2_open:
            target = self._leg_be_target(trade, l)
            pos = positions.get(l["ticket"])
            current_sl = pos.sl if pos is not None else l["sl"]  # brokerdagi haqiqiy SL
            if self._sl_improves(trade, current_sl, target):
                todo.append((l, target))
            else:
                log.info("Signal #%s L%s: SL allaqachon BE da (sl=%s)", sid, l["leg"], current_sl)
        if not todo:  # SL allaqachon kirish narxida (tasdiqlangan)
            self.store.update_trade(sid, state=TradeState.BE_SET.value)
            return

        attempts = trade["be_attempts"] + 1
        self.store.update_trade(sid, be_attempts=attempts)
        errors = []
        for l, target in todo:
            r = await self.broker.modify_sl(trade["symbol"], l["ticket"], target, l["tp"])
            log.info("Signal #%s L%s BE urinish %s: ticket=%s sl->%s ok=%s %s",
                     sid, l["leg"], attempts, l["ticket"], target, r.ok, r.error or "")
            if r.ok:
                self.store.update_leg(sid, l["leg"], sl=target)
            else:
                errors.append(f"L{l['leg']}: {r.error}")

        if not errors:
            self.store.update_trade(sid, state=TradeState.BE_SET.value)
            pass  # v7: BE haqida alohida karta yo'q — TP kartasi ichida ko'rsatiladi
        elif attempts >= self.cfg.modify_max_attempts:
            self.store.update_trade(sid, state=TradeState.NEEDS_REVIEW.value,
                                    note=f"BE {attempts} marta bajarilmadi: {errors}")
            await self._say(cards.be_failed_card(sid, attempts, "; ".join(errors)))
        else:
            pass  # v6: urinish xabari yo'q — chegaraga yetganda yuqoridagi karta chiqadi

    async def _verify_be(self, trade: dict, g2_open: list[dict], positions: dict[int, PositionInfo]) -> None:
        """BE haqiqatan broker'da o'rnatilganini pozitsiya ma'lumotidan tasdiqlaymiz."""
        sid = trade["signal_id"]
        tol = trade["pip_size"] * 0.5
        for l in g2_open:
            l = self._fix_ticket(sid, l, positions)
            target = self._leg_be_target(trade, l)
            pos = positions.get(l["ticket"])
            if pos is None:
                continue
            if abs(pos.sl - target) > tol:
                if trade["be_attempts"] >= self.cfg.modify_max_attempts:
                    self.store.update_trade(sid, state=TradeState.NEEDS_REVIEW.value, note="BE tasdiqlanmadi")
                    await self._say(cards.be_failed_card(sid, trade["be_attempts"],
                                                         f"Broker SL={pos.sl}, kutilgan={target}"))
                    return
                # v6: xabar yo'q — qayta urinish _apply_be da bitta xabar bilan
                self.store.update_trade(sid, state=TradeState.TP1_HIT.value, note="BE tasdiqlanmadi, qayta")
                return

    # ================================================ 3. NATIJA
    def _finalize(self, trade: dict, legs: list[dict]) -> None:
        sid = trade["signal_id"]
        closed = [l for l in legs if l["state"] == LegState.CLOSED.value]
        net = sum((l["profit"] or 0.0) for l in closed)
        vol = sum(l["volume"] for l in closed) or 1.0
        pips = sum(self._pips_of(trade, l) for l in closed)  # v6: jami pip (o'rtacha emas)
        if net > 0.01:
            outcome = Outcome.WIN
        elif net < -0.01:
            outcome = Outcome.LOSS
        else:
            outcome = Outcome.BREAKEVEN
        self.store.update_trade(sid, state=TradeState.CLOSED.value, outcome=outcome.value,
                                net_profit=round(net, 2), pips=round(pips, 1))

    async def _send_tp_cards(self, sid: int) -> None:
        """v7: TP1 lot yopilganda BIR karta: natija + MT5 kvitansiyasi + BE holati. Har lot uchun bir marta."""
        trade = self.store.get_trade(sid)
        legs = self.store.get_legs(sid)
        g2_open = any(x["grp"] == 2 and x["state"] == LegState.OPEN.value for x in legs)
        for l in legs:
            if l["grp"] != 1 or l["state"] != LegState.CLOSED.value or l["notified"]:
                continue
            if not self._is_tp_hit(trade, l):
                continue
            be = None
            if self.cfg.be_enabled and g2_open and trade["entry"] is not None:
                st = trade["state"]
                status = ("ok" if st == TradeState.BE_SET.value
                          else "failed" if st == TradeState.NEEDS_REVIEW.value else "pending")
                g2 = next((x for x in legs if x["grp"] == 2 and x["state"] == LegState.OPEN.value), None)
                target = self._leg_be_target(trade, g2) if g2 else self._be_target(trade)  # v11: lot 2 kirishi
                be = {"status": status, "target": target}
            elif self.cfg.be_enabled and trade["state"] == TradeState.BE_SKIPPED.value:
                be = {"status": "closed"}
            await self._say(cards.tp_card(
                self._label(trade), trade["symbol"], l["leg"], l["grp"], self._pips_of(trade, l), l["profit"] or 0.0,
                l["open_price"], l["exit_price"], l["ticket"], l["volume"], be))
            self.store.update_leg(sid, l["leg"], notified=1)

    @staticmethod
    def _ticket_by_comment(positions: dict, comment: str) -> int:
        """v10: broker pozitsiyalaridan comment bo'yicha haqiqiy ticket (0 — topilmadi)."""
        if not positions or not comment:
            return 0
        for p in positions.values():
            if p.comment == comment or comment in (p.comment or ""):
                return int(p.ticket)
        return 0

    def _fix_ticket(self, sid: int, leg: dict, positions: dict) -> dict:
        """v10: saqlangan ticket pozitsiyada yo'q bo'lsa, comment bo'yicha to'g'rilaydi."""
        if positions is None or leg["ticket"] in positions:
            return leg
        t = self._ticket_by_comment(positions, leg["comment"])
        if t and t != leg["ticket"]:
            log.warning("Signal #%s L%s: ticket tuzatildi %s -> %s", sid, leg["leg"], leg["ticket"], t)
            self.store.update_leg(sid, leg["leg"], ticket=t)
            return {**leg, "ticket": t}
        return leg

    def _leg_be_target(self, trade: dict, leg: dict) -> float:
        """v10: har lot o'z kirish narxiga BE (lot 2 fill lot 1 dan farq qilishi mumkin)."""
        if leg.get("open_price"):
            d = self._dir(trade["side"])
            return round(leg["open_price"] + d * self.cfg.be_buffer_pips * trade["pip_size"], 5)
        return self._be_target(trade)

    @staticmethod
    def _label(trade: dict) -> int:
        """v8: kartada ko'rinadigan raqam — kanal raqami (bo'lmasa bot ID)."""
        return int(trade.get("display_no") or trade["signal_id"])

    def _leg_reason(self, trade: dict, leg: dict) -> str:
        r = leg["close_reason"]
        if r == "TP":
            return f"TP{leg['grp']}"
        if r == "SL":
            if leg["grp"] == 2 and self._is_be_exit(trade, leg):
                return "BE"
            return "STOP LOSS"
        if r == "MANUAL":
            return "QO'LDA"
        return "BOSHQA"

    def _is_be_exit(self, trade: dict, leg: dict) -> bool:
        if trade["entry"] is None or leg["exit_price"] is None:
            return False
        return abs(leg["exit_price"] - trade["entry"]) <= 3 * trade["pip_size"]

    async def _say_receipt(self, sid: int) -> None:
        """v7: yakuniy karta — sabab, lotlar (ticket, $, narx yo'li), jami pip va $, balans."""
        t = self.store.get_trade(sid)
        legs = self.store.get_legs(sid)
        closed = [l for l in legs if l["state"] == LegState.CLOSED.value]
        reasons: list[str] = []
        for l in closed:
            r = self._leg_reason(t, l)
            if r not in reasons:
                reasons.append(r)
        reason = " + ".join(reasons) or "—"
        if "STOP LOSS" in reasons:
            reason += " (Kanal stopi)"
        rows = [{"leg": l["leg"], "ticket": l["ticket"], "volume": l["volume"], "profit": l["profit"] or 0.0,
                 "pips": self._pips_of(t, l), "open": l["open_price"], "exit": l["exit_price"]} for l in closed]
        balance = None
        fn = getattr(self.broker, "balance", None)
        if fn is not None:
            try:
                balance = await fn()
            except Exception:  # noqa: BLE001 — balans karta uchun ixtiyoriy
                balance = None
        total = sum(x["pips"] for x in rows)
        await self._say(cards.final_card(self._label(t), t["symbol"], t["side"], t["outcome"], reason, total,
                                         t["net_profit"] or 0.0, rows, balance))

    # ============================================ 4. QO'LDA TUGMALAR
    async def manual_be(self, sid: int) -> dict:
        """[ Bezubitok ] — hamma ochiq lotlarning SL ini kirish narxiga suradi."""
        async with self._lock:
            trade = self.store.get_trade(sid)
            if not trade or trade["entry"] is None:
                return {"ok": False, "error": "bitim topilmadi"}
            positions = await self.broker.positions() or {}
            target = self._be_target(trade)
            done = 0
            for l in self.store.get_legs(sid):
                if l["state"] != LegState.OPEN.value:
                    continue
                pos = positions.get(l["ticket"])
                cur = pos.sl if pos is not None else l["sl"]
                if not self._sl_improves(trade, cur, target):
                    done += 1
                    continue
                r = await self.broker.modify_sl(trade["symbol"], l["ticket"], target, l["tp"])
                if r.ok:
                    self.store.update_leg(sid, l["leg"], sl=target)
                    done += 1
            if done:
                self.store.update_trade(sid, state=TradeState.BE_SET.value)
            return {"ok": done > 0, "modified": done, "sl": target}

    async def manual_close_group1(self, sid: int) -> dict:
        """[ 50% Yopish ] — TP1 guruhining ochiq lotlarini yopadi, TP2 ga BE qo'yadi."""
        async with self._lock:
            trade = self.store.get_trade(sid)
            if not trade:
                return {"ok": False, "error": "bitim topilmadi"}
            g1_open = [l for l in self.store.get_legs(sid)
                       if l["grp"] == 1 and l["state"] == LegState.OPEN.value]
            if not g1_open:
                return {"ok": False, "error": "TP1 guruhida ochiq lot yo'q"}
            closed = 0
            for l in g1_open:
                r = await self.broker.close(trade["symbol"], l["ticket"], l["volume"], Side(trade["side"]))
                if r.ok:
                    closed += 1
            if closed == 0:
                return {"ok": False, "error": "yopib bo'lmadi"}
            g2_open = [l for l in self.store.get_legs(sid)
                       if l["grp"] == 2 and l["state"] == LegState.OPEN.value]
            if self.cfg.be_enabled and g2_open:
                self.store.update_trade(sid, state=TradeState.TP1_HIT.value)
                positions = await self.broker.positions() or {}
                await self._apply_be(self.store.get_trade(sid), g2_open, positions)
            return {"ok": True, "closed": closed}

    async def manual_close_all(self, sid: int) -> dict:
        """[ Bitimni yopish ] — hamma ochiq lotlarni bozor narxida yopadi."""
        async with self._lock:
            trade = self.store.get_trade(sid)
            if not trade:
                return {"ok": False, "error": "bitim topilmadi"}
            closed = 0
            for l in self.store.get_legs(sid):
                if l["state"] == LegState.OPEN.value:
                    r = await self.broker.close(trade["symbol"], l["ticket"], l["volume"], Side(trade["side"]))
                    closed += 1 if r.ok else 0
            return {"ok": True, "closed": closed}

    async def status(self, sid: int) -> dict:
        trade = self.store.get_trade(sid)
        if not trade:
            return {"ok": False, "error": "bitim topilmadi"}
        positions = await self.broker.positions() or {}
        legs = self.store.get_legs(sid)
        floating = sum(positions[l["ticket"]].profit for l in legs
                       if l["state"] == LegState.OPEN.value and l["ticket"] in positions)
        return {"ok": True, "state": trade["state"], "entry": trade["entry"],
                "legs": [(l["leg"], l["grp"], l["state"], l["sl"]) for l in legs],
                "floating_pnl": round(floating, 2)}
