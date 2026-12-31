"""v138: Exness Direct WebSocket navbat-ijro aylanmasi.

Render yoki Linux muhitidagi bot to'g'ridan-to'g'ri Exness MT5 serveriga ulanib
Navbatdagi OPEN/CLOSE/MODIFY buyruqlarini bajaradi.
Kompyuter o'chiq bo'lsa ham, MetaApi bo'lmasa ham 24/7 ishlaydi.

Eskirgan-buyruq himoyasi: OPEN 5 daqiqadan oshib qolgan bo'lsa — bajarilmasdan
"eskirgan" deb rad etiladi.
"""
from __future__ import annotations

import asyncio
import time

from app.core.logging import get_logger
from app.services import broker as brk
from app.services.broker_exness import ExnessDirectBridge

logger = get_logger("broker_exness_exec")

OPEN_TTL_S = 300.0        # OPEN shu vaqtdan keyin bajarilmaydi (eskirgan deb rad etiladi)
POLL_S = 1.0              # v151: Har 1 soniyada navbat tekshiriladi (tezkor ijro)
REPORT_EVERY_S = 3.0      # v154: Har 3 soniyada balans va pozitsiyalar yangilanadi

_STATE: dict = {
    "bridge": None,
    "key": "",
    "last_report": 0.0,
    "last_balance": None,
    "seen_deal_tickets": set(),
    "last_pos_tickets": None,
}
_LAST_TRADE_TIME: float = 0.0


def note_trade_closed() -> None:
    global _LAST_TRADE_TIME
    _LAST_TRADE_TIME = time.time()


def _fresh_bridge(cfg: dict) -> ExnessDirectBridge | None:
    global _STATE
    login = cfg.get("login")
    password = brk.get_password(cfg)
    server = cfg.get("server") or "Exness-MT5Trial"
    if not login or not password:
        return None
    key = f"{login}|{password}|{server}"
    if _STATE.get("key") == key and _STATE.get("bridge"):
        return _STATE["bridge"]
    try:
        br = ExnessDirectBridge(int(login), str(password), str(server))
        if _STATE.get("key") != key:
            _STATE["last_balance"] = None
            _STATE["seen_deal_tickets"] = set()
            _STATE["last_pos_tickets"] = None
        _STATE["bridge"] = br
        _STATE["key"] = key
        _STATE["last_report"] = 0.0
        return br
    except Exception as exc:
        logger.warning("[EXNESS-EXEC] Bridge yaratishda xato: %s", exc)
        return None


async def _maybe_report(session, cfg: dict, bridge: ExnessDirectBridge, items_count: int) -> None:
    """Hisob holatini yangilash (balans, equity, marja, pozitsiyalar) va depozit/yechish monitoringi."""
    global _STATE, _LAST_TRADE_TIME
    now = time.time()
    if items_count == 0 and (now - float(_STATE.get("last_report") or 0.0)) < REPORT_EVERY_S:
        return
    try:
        info = await bridge.account_info()
        if not info:
            return
        poss = await bridge.positions()
        if poss is None:
            return

        new_bal = float(info.get("balance") or 0.0)
        if new_bal <= 0:
            return

        user_id = int(cfg.get("user_id") or 0)
        login_str = str(cfg.get("login") or "")
        server_str = str(cfg.get("server") or "Exness")

        # Ochiq pozitsiyalar tickets kuzatuvi (qo'lda yoki avto yopilganini bilish)
        curr_pos_tickets = {int(p.get("ticket") or 0) for p in poss if p.get("ticket")}
        last_pos_tickets = _STATE.get("last_pos_tickets")
        positions_closed_now = False
        if last_pos_tickets is not None:
            closed_tickets = last_pos_tickets - curr_pos_tickets
            if closed_tickets:
                positions_closed_now = True
                _LAST_TRADE_TIME = now
                logger.info("[EXNESS-EXEC] MT5 da pozitsiya(lar) yopildi: %s", closed_tickets)
        _STATE["last_pos_tickets"] = curr_pos_tickets

        # Deal tarixini olish
        deals = None
        deals_fetch_ok = False
        try:
            deals = await bridge.history_deals(limit=15)
            deals_fetch_ok = True
        except Exception as exc:
            logger.debug("[EXNESS-EXEC] deals history xatosi: %s", exc)
            deals = []

        # Ilk ishga tushish (startup initialization)
        if _STATE.get("last_balance") is None:
            db_bal = float(cfg.get("balance") or 0.0)
            _STATE["last_balance"] = db_bal if db_bal > 0 else new_bal
            if deals:
                _STATE["seen_deal_tickets"] = {d["ticket"] for d in deals if d.get("ticket")}
            else:
                _STATE["seen_deal_tickets"] = set()
            logger.info("[EXNESS-EXEC] Monitoring boshlandi: balans=%.2f$, deals=%d ta",
                        _STATE["last_balance"], len(_STATE["seen_deal_tickets"]))
        else:
            # 1-yo'l: MT5 Deals tarixi bo'yicha har bir depozit/yechishni aniqlash
            balance_deals_processed = 0
            if deals:
                seen = _STATE.setdefault("seen_deal_tickets", set())
                for d in reversed(deals):
                    ticket = d.get("ticket") or 0
                    if ticket and ticket not in seen:
                        seen.add(ticket)
                        sym = str(d.get("symbol") or "").strip()
                        profit = float(d.get("profit") or 0.0)
                        d_type = str(d.get("type") or "").upper()
                        comment = str(d.get("comment") or "")
                        c_low = comment.lower()

                        # AGAR SYMBOL BOR BO'LSA (masalan XAUUSD) — BU SAVDO BITIMI (TRADE), ASLO DEPOZIT EMAS!
                        if sym and len(sym) >= 2:
                            _LAST_TRADE_TIME = now
                            continue

                        # FAQAT symbol bo'lmagan (not sym) operatsiyalar depozit yoki yechish bo'ladi!
                        is_bal_op = (
                            not sym and (
                                d_type == "BALANCE" or
                                profit != 0.0 or
                                any(w in c_low for w in ("dep", "with", "cash", "trans", "inout", "popolnenie", "snyatie", "wire", "pay", "balance", "credit"))
                            )
                        )
                        if is_bal_op and abs(profit) >= 0.05:
                            kind = "deposit" if profit > 0 else "withdrawal"
                            balance_deals_processed += 1
                            await brk.notify_balance_change(
                                kind=kind,
                                amount=abs(profit),
                                new_balance=new_bal,
                                login=login_str,
                                server=server_str,
                                comment=comment,
                                ticket=ticket,
                                user_id=user_id,
                            )

            # 2-yo'l: Balans delta (farq) tekshiruvi — FAQAT deals yuklanmay qolganda zaxira
            last_bal = float(_STATE.get("last_balance") or new_bal)
            diff = round(new_bal - last_bal, 2)
            abs_diff = abs(diff)

            # Agar deals muvaffaqiyatli olingan bo'lsa va unda balance deal topilmagan bo'lsa,
            # demak hisobga depozit/yechish kirmagan (farq yopilgan savdodan bo'lgan)!
            if balance_deals_processed == 0 and abs_diff >= 0.50 and not deals_fetch_ok:
                is_trade_recent = (now - float(_LAST_TRADE_TIME or 0.0)) < 30.0
                if not is_trade_recent and not positions_closed_now:
                    kind = "deposit" if diff > 0 else "withdrawal"
                    await brk.notify_balance_change(
                        kind=kind,
                        amount=abs_diff,
                        new_balance=new_bal,
                        login=login_str,
                        server=server_str,
                        comment="Hisob balansi o'zgarishi",
                        ticket=0,
                        user_id=user_id,
                    )

            _STATE["last_balance"] = new_bal

        await brk.report(
            session, cfg.get("token") or "",
            balance=new_bal,
            equity=float(info.get("equity") or new_bal),
            free_margin=float(info.get("free_margin") or new_bal),
            leverage=info.get("leverage"),
            positions=poss,
            bridge_ver="exness-direct-v154",
        )
        _STATE["last_report"] = now
    except Exception as exc:  # noqa: BLE001
        logger.warning("[EXNESS-EXEC] report: %s", exc)


async def _ack_results(session, token: str, results: list[dict]) -> None:
    try:
        await brk.ack(session, token, results)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[EXNESS-EXEC] ack: %s", exc)


async def cycle_once(session) -> int:
    """Bitta aylana: navbatni tekshiradi, Exness'da buyruqlarni ijro etadi."""
    cfg = await brk.load_cfg(session)
    if not brk.is_exness(cfg) or not brk.is_ready(cfg):
        return 0

    bridge = _fresh_bridge(cfg)
    if bridge is None:
        return 0

    # v233: Noldan yozilgan ExnessTrader jonli MT5 kuzatuv va Breakeven (BE) sikli
    try:
        from app.services.exness_trader import ExnessTrader
        await ExnessTrader.track_cycle(session, bridge)
    except Exception as _et_err:
        logger.debug("[EXNESS-EXEC] ExnessTrader track_cycle xatosi: %s", _et_err)

    out = await brk._load_out(session)
    items = brk.pending_items(out)
    if not items:
        await _maybe_report(session, cfg, bridge, 0)
        return 0

    # Boshqa ko'priklar qayta olmasligi uchun 'sent' belgilanadi
    await brk.pull(session, cfg["token"])
    now = time.time()
    results: list[dict] = []
    n_done = 0

    for it in items:
        act = str(it.get("action") or "").upper()
        created = float(it.get("created_at") or 0.0)

        if act == "OPEN" and now - created > OPEN_TTL_S:
            results.append({"id": it["id"], "error": "ESKIRGAN (5 daqiqadan oshdi) — bajarilmadi"})
            logger.warning("[EXNESS-EXEC] OPEN #%s ESKIRGAN — rad", it["id"])
            continue

        if act == "OPEN":
            # v233: Agar signal ExnessTrader tomonidan ochilgan bo'lsa, navbatdagi buyruq bekor qilinadi (dublikat 4 lot bo'lmaydi)
            sig_id = int(it.get("signal_id") or 0)
            from app.services.exness_trader import _PROCESSED_SIGNALS
            if sig_id and sig_id in _PROCESSED_SIGNALS:
                logger.info("[EXNESS-EXEC] OPEN #%s rad: Signal #%s ExnessTrader orqali allaqachon ochilgan", it["id"], sig_id)
                results.append({"id": it["id"], "ok": True, "ticket": 0, "price": 0.0})
                continue

            res = await bridge.open_market(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("side") or "BUY"),
                float(it.get("lot") or 0.01),
                sl=float(it.get("sl") or 0.0),
                tp=float(it.get("tp") or 0.0),
                comment=str(it.get("comment") or "SINO"),
            )
            if res.get("ok"):
                results.append({
                    "id": it["id"],
                    "ok": True,
                    "ticket": int(res.get("ticket") or 0),
                    "price": float(res.get("price") or 0.0),
                })
                n_done += 1
            else:
                results.append({"id": it["id"], "error": str(res.get("error") or "Xatolik")})

        elif act == "CLOSE":
            note_trade_closed()
            res = await bridge.close_by_comment(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("comment") or "SINO"),
                lot=float(it.get("lot") or 0.0),
                price=float(it.get("price") or 0.0),
            )
            if res.get("ok"):
                results.append({"id": it["id"], "ok": True, "ticket": 0, "price": float(res.get("price") or 0.0)})
                n_done += 1
            else:
                results.append({"id": it["id"], "ok": False, "error": str(res.get("error") or "Xatolik")})

        elif act == "MODIFY":
            res = await bridge.modify_sl(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("comment") or "SINO Lot2"),
                lot=float(it.get("lot") or 0.0),
                sl=float(it.get("sl") or 0.0),
            )
            if res.get("ok"):
                results.append({"id": it["id"], "ok": True})
                n_done += 1
            else:
                results.append({"id": it["id"], "ok": False, "error": str(res.get("error") or "Xatolik")})
        else:
            results.append({"id": it["id"], "error": "noma'lum amal"})

    await _ack_results(session, cfg["token"], results)
    await _maybe_report(session, cfg, bridge, len(items))
    logger.info("[EXNESS-EXEC] yakun: %d/%d bajarildi", n_done, len(items))
    return n_done


async def loop(session_factory) -> None:
    """Exness ijro aylanmasi — har POLL_S soniyada fonda ishlaydi."""
    logger.info("[EXNESS-EXEC] aylana ishga tushdi (%s s)", POLL_S)
    while True:
        try:
            async with session_factory() as session:
                await cycle_once(session)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("[EXNESS-EXEC] sikl: %s", exc)
        await asyncio.sleep(POLL_S)
