"""Signallar menyusi."""
from __future__ import annotations

from aiogram import F, Router

from app.database.models.signal import Signal
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards as kb
from datetime import datetime, timezone

from app.core.symbols import full_label
from app.core.logging import get_logger
from app.core.timeuz import format_short
from app.database import crud
from app.database.session import async_session_factory
from app.notifications.telegram import (
    fmt_price,
    format_result,
    format_result_short,
    format_signal_full,
    format_signal_short,
)

logger = get_logger(__name__)

router = Router(name="signals")

STATUS_UZ = {
    "ACTIVE": "✅ Faol", "CREATED": "✅ Faol",
    "TP1_HIT": "🎯 TP1", "TP2_HIT": "🎯 TP2",
    "TP3_HIT": "🏁 TP3 (yutuq)", "SL_HIT": "🛑 SL",
    "EXPIRED": "⏳ Tugagan", "CANCELLED": "❌ Bekor",
}


def _signal_status_badge(s: Signal) -> tuple[str, str, float, str]:
    """v131: Har bir signalning aniq holati (TP pip / SL pip / Aktiv / Kutilmoqda / Bekor).
    Qaytaradi: (status_text, price_detail, pips_amount, 'TP' | 'SL' | 'OTHER')"""
    from app.engine.sizing import pip_size
    pip = float(pip_size(s.symbol) or 0.1)
    entry_px = float(s.entry or 0.0)
    close_px = float(s.close_price or 0.0)
    sl_px = float(s.sl or 0.0)
    tp1_px = float(s.tp1 or 0.0)
    d_mult = 1.0 if (s.direction or "").upper() == "BUY" else -1.0
    st = str(s.status or "").upper()
    res = str(s.result or "").upper()
    est = str(getattr(s, "entry_status", "") or "").upper()

    # 1. Bekor qilingan / kirilmagan
    if st in ("CANCELLED", "EXPIRED") or est == "CANCELLED":
        elo = float(getattr(s, "entry_low", 0) or 0)
        ehi = float(getattr(s, "entry_high", 0) or 0)
        if elo > 0 and ehi > 0 and abs(ehi - elo) > 1e-4:
            detail = f"📍 Zona: {fmt_price(min(elo, ehi))} – {fmt_price(max(elo, ehi))}"
        else:
            detail = f"📍 Mo'ljal: {fmt_price(entry_px)}"
        return ("🚫 Holati: <b>KIRILMAGAN (Zona kelmadi / Bekor)</b>", detail, 0.0, "OTHER")

    # 2. Hali kutilayotgan (WAIT)
    if s.is_active and est == "WAIT":
        elo = float(getattr(s, "entry_low", 0) or 0)
        ehi = float(getattr(s, "entry_high", 0) or 0)
        if elo > 0 and ehi > 0 and abs(ehi - elo) > 1e-4:
            detail = f"📍 Zona: {fmt_price(min(elo, ehi))} – {fmt_price(max(elo, ehi))}"
        else:
            detail = f"📍 Kutilmoqda: {fmt_price(entry_px)}"
        if sl_px > 0:
            ref_e = ((elo + ehi) / 2.0) if (elo > 0 and ehi > 0 and abs(ehi - elo) > 1e-4) else entry_px
            if ref_e > 0:
                p_diff = abs(ref_e - sl_px) / pip * 2.0
                detail += f" · Stop: {fmt_price(sl_px)} (-{round(p_diff)} pip · 2 lot)"
        return ("⏳ Holati: <b>ZONA KUTILMOQDA</b> ⏱", detail, 0.0, "OTHER")

    # 3. Yopilgan — TP tegdi
    if st.startswith("TP") or res == "WIN":
        pips = 0.0
        if close_px > 0 and entry_px > 0:
            pips = max(0.0, (close_px - entry_px) * d_mult / pip) * 2.0
        elif tp1_px > 0 and entry_px > 0:
            pips = abs(tp1_px - entry_px) / pip * 2.0
        detail = f"📥 Kirish: {fmt_price(entry_px)}"
        if close_px > 0:
            detail += f" ➔ Chiqish: {fmt_price(close_px)}"
        return (f"🎯 Holati: <b>TP TEGDI (+{round(pips)} pip · 2 lot)</b> ✅", detail, pips, "TP")

    # 4. Yopilgan — SL urildi
    if st == "SL_HIT" or res == "LOSS":
        pips = 0.0
        if close_px > 0 and entry_px > 0:
            pips = max(0.0, (entry_px - close_px) * d_mult / pip) * 2.0
        elif sl_px > 0 and entry_px > 0:
            pips = abs(entry_px - sl_px) / pip * 2.0
        detail = f"📥 Kirish: {fmt_price(entry_px)}"
        if close_px > 0:
            detail += f" ➔ Chiqish: {fmt_price(close_px)}"
        return (f"🛑 Holati: <b>STOP LOSS (-{round(pips)} pip · 2 lot)</b> ❌", detail, pips, "SL")

    # 5. Yopilgan — Zararsiz
    if res == "BREAKEVEN":
        detail = f"📥 Kirish: {fmt_price(entry_px)}"
        if close_px > 0:
            detail += f" ➔ Chiqish: {fmt_price(close_px)}"
        return ("➖ Holati: <b>ZARARSIZ YOPILDI (0 pip)</b> 🔵", detail, 0.0, "OTHER")

    # 6. Hali ochiq (FILLED va is_active)
    if s.is_active:
        detail = f"📥 Kirish: {fmt_price(entry_px)}"
        if sl_px > 0:
            detail += f" · Stop: {fmt_price(sl_px)}"
        return ("⚡️ Holati: <b>AKTIV (Savdo davom etmoqda)</b> 🔄", detail, 0.0, "OTHER")

    return (f"ℹ️ Holati: <b>{STATUS_UZ.get(st, st)}</b>", f"📥 Kirish: {fmt_price(entry_px)}", 0.0, "OTHER")


async def _render_signals(filter_key: str) -> str:
    from app.bot.formatting import format_signals
    async with async_session_factory() as session:
        signals = await crud.get_recent_signals(
            session, limit=10,
            direction=filter_key if filter_key in ("BUY", "SELL") else None,
            strong_only=(filter_key == "STRONG"),
        )
    digits = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    items: list[dict] = []
    totals = {"tp_pips": 0.0, "sl_pips": 0.0, "tp_count": 0, "sl_count": 0}
    for idx, s in enumerate(signals):
        status_line, price_line, p_val, p_type = _signal_status_badge(s)
        if p_type == "TP":
            totals["tp_pips"] += p_val
            totals["tp_count"] += 1
        elif p_type == "SL":
            totals["sl_pips"] += p_val
            totals["sl_count"] += 1
        items.append({
            "num_icon": digits[idx] if idx < len(digits) else f"{idx + 1}.",
            "d_icon": "🟢" if (s.direction or "").upper() == "BUY" else "🔴",
            "pair": full_label(s.symbol),
            "direction": s.direction or "",
            "no": f"№{s.signal_no}" if getattr(s, "signal_no", None) else "",
            "status_line": status_line,
            "price_line": price_line,
            "time_str": format_short(s.created_at),
            "channel": str(getattr(s, "source_channel", "") or "").strip()[:20],
        })
    return format_signals(items, totals)


@router.callback_query(F.data == "menu:signals")
async def show_signals(callback: CallbackQuery) -> None:
    text = await _render_signals("all")
    await callback.message.edit_text(
        text, reply_markup=kb.signals_menu(), parse_mode="HTML"
    )
    await callback.answer()


@router.message(F.text == "🔥 Signallar")
async def show_signals_message(message: Message) -> None:
    text = await _render_signals("all")
    await message.answer(text, parse_mode="HTML")


# =========================================================================== #
#  v61: JONLI KUZATUV — bot bozorni hozir qanday kuzatayotganini ko'rsatadi
# =========================================================================== #



@router.message(Command("kuzat"))
@router.message(F.text == "\U0001F50E Jonli kuzatuv")
async def live_track_button(message: Message) -> None:
    """v74: «🔎 Jonli kuzatuv» — asosiy menyudagi tugma (kanallar ichida emas)."""
    await cmd_live_track(message)


async def _track_view(uid: int) -> tuple[str, list[tuple[str, str]]]:
    """Jonli kuzatuv — faqat Exness MT5 ochiq bitimlari (v31)."""
    from app.database import crud as _crud
    from app.database.session import async_session_factory
    from app.services.exness_trader import ExnessTrader
    from app.services.mt5_view import open_trades_view

    LINE = "\u2501" * 16
    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            return ("\U0001F50E <b>JONLI KUZATUV</b>\n" + LINE + "\n"
                    "Exness MT5 ulanmagan. \u00ABBroker (Exness)\u00BB bo'limidan ulang.", [])
        trades = open_trades_view()
        if not trades:
            return ("\U0001F50E <b>JONLI KUZATUV</b>\n" + LINE + "\n"
                    "Hozir MT5 da ochiq bitim yo'q.", [("\U0001F504 Yangilash", "kreload")])
        lines = ["\U0001F50E <b>JONLI KUZATUV (Exness MT5)</b>", LINE]
        buttons: list[tuple[str, str]] = []
        for t in trades:
            sid = int(t["signal_id"])
            sig = await _crud.get_signal_by_id(session, sid)
            no = getattr(sig, "signal_no", None) or sid
            live = await ExnessTrader.get_live_status(session, sid)
            lines.append(f"\U0001FA99 <b>{t['symbol']}</b> {t['side']} \u00B7 \u2116{no}")
            lines.append(f"   \U0001F4E5 Kirish: <b>{t.get('entry') or '\u2014'}</b> \u00B7 "
                         f"\U0001F6D1 SL: <b>{t.get('sl') or '\u2014'}</b>")
            for lg in t["legs"]:
                lines.append(f"   \U0001F4E6 Lot{lg['leg']} (TP{lg['grp']}): {lg['volume']:.2f} \u00B7 {lg['state']}")
            if live.get("ok"):
                lines.append("   " + str(live.get("text", "")).split("\n\n", 1)[-1].replace("\n", "\n   "))
            else:
                lines.append("   \u26A0\uFE0F MT5 holati olinmadi: " + str(live.get("error") or "xato"))
            lines.append(LINE)
            buttons.append((f"\u2705 Yopish \u2014 \u2116{no} {t['side']}", f"kclose:{sid}"))
        if len(trades) > 1:
            buttons.append(("\U0001F6D1 Hammasini yopish (MT5)", "kclose:all"))
        buttons.append(("\U0001F504 Yangilash", "kreload"))
        lines.append("<i>Yopish MT5 da bozor narxida bajariladi. Kuzatuv avtomatik yangilanadi.</i>")
    return ("\n".join(lines), buttons)



async def cmd_live_track(message: Message) -> None:
    """🔎 Bot bozorni hozir qanday kuzatayotgani + QO'LDA YOPISH tugmalari (v74)."""
    uid = message.from_user.id if message.from_user else None
    text, buttons = await _track_view(uid)
    await message.answer(text, parse_mode="HTML",
                         reply_markup=kb.track_kb(buttons))


@router.callback_query(F.data == "kreload")
async def cb_track_reload(cb: CallbackQuery) -> None:
    """«🔄 Yangilash» — jonli kuzatuvni qayta hisoblaydi."""
    uid = cb.from_user.id if cb.from_user else None
    text, buttons = await _track_view(uid)
    try:
        await cb.message.edit_text(text, parse_mode="HTML",
                                   reply_markup=kb.track_kb(buttons))
    except Exception:  # noqa: BLE001
        try:
            await cb.message.answer(text, parse_mode="HTML",
                                    reply_markup=kb.track_kb(buttons))
        except Exception:  # noqa: BLE001
            pass
    await cb.answer("Yangilandi")


@router.callback_query(F.data.startswith("kclose:"))
async def cb_manual_close(cb: CallbackQuery) -> None:
    """«✅ Yopish» — MT5 da bitim(lar) bozor narxida yopiladi."""
    uid = cb.from_user.id if cb.from_user else 0
    raw = (cb.data or "").split(":", 1)[1]
    from app.database.session import async_session_factory
    from app.services.exness_trader import ExnessTrader
    from app.services.mt5_view import open_trades_view

    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            await cb.answer("Exness MT5 ulanmagan.", show_alert=True)
            return
        if raw == "all":
            sids = [int(t["signal_id"]) for t in open_trades_view()]
        else:
            sids = [int(raw)] if raw.isdigit() else []
        if not sids:
            await cb.answer("Yopadigan ochiq bitim yo'q.", show_alert=True)
            return
        ok = []
        for sid in sids:
            res = await ExnessTrader.manual_close_all(session, sid)
            if res.get("ok"):
                ok.append(sid)
    if not ok:
        await cb.answer("MT5 da yopish bajarilmadi.", show_alert=True)
        return
    await cb.answer(f"MT5 da yopildi: {len(ok)} ta bitim.", show_alert=True)
    text, buttons = await _track_view(uid)
    try:
        await cb.message.edit_text(text, parse_mode="HTML", reply_markup=kb.track_kb(buttons))
    except Exception:  # noqa: BLE001
        try:
            await cb.message.answer(text, parse_mode="HTML", reply_markup=kb.track_kb(buttons))
        except Exception:  # noqa: BLE001
            pass



@router.callback_query(F.data.startswith("sig:filter:"))
async def filter_signals(callback: CallbackQuery) -> None:
    key = callback.data.split(":")[-1]
    text = await _render_signals(key)
    await callback.message.edit_text(
        text, reply_markup=kb.signals_menu(), parse_mode="HTML"
    )
    await callback.answer()


async def _finance_of(uid: int) -> tuple[float, float | None]:
    """v86: Exness MT5 balansi va TANLANGAN LOT (karta hajmi uchun)."""
    try:
        from app.services import broker as _brk
        from app.services import lot_settings as _LS
        async with async_session_factory() as s3:
            cfg = await _brk.load_cfg(s3)
            lot = await _LS.get(s3, int(uid))
        return float((cfg or {}).get("balance") or 0), float(lot)
    except Exception:  # noqa: BLE001
        return 0.0, None



@router.callback_query(F.data.startswith("sig:why:"))
async def explain(callback: CallbackQuery) -> None:
    signal_id = int(callback.data.split(":")[-1])
    async with async_session_factory() as session:
        signal = await crud.get_signal_by_id(session, signal_id)
        if signal is None:
            await callback.answer("Signal topilmadi", show_alert=True)
            return
    # v81: manba to'liq bo'lmasa arxivdan (channel_messages) to'ldiramiz
    try:
        if not (getattr(signal, "source_text", "") or getattr(signal, "source_ocr", "")):
            from app.services import channel_archive
            row = await channel_archive.fetch_msg(
                int(getattr(signal, "source_msg_id", 0) or 0),
                username=getattr(signal, "source_username", "") or None,
            )
            if row:
                if row.get("body") and not getattr(signal, "source_text", ""):
                    signal.source_text = str(row["body"])[:1500]
                if row.get("ocr") and not getattr(signal, "source_ocr", ""):
                    signal.source_ocr = str(row["ocr"])[:900]
                if row.get("date") and not getattr(signal, "source_posted_at", None):
                    signal.source_posted_at = row["date"]
                if row.get("username") and not getattr(signal, "source_username", ""):
                    signal.source_username = str(row["username"])
                if row.get("title") and not getattr(signal, "source_channel", ""):
                    signal.source_channel = str(row["title"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[SIG] arxiv manbasi: %s", exc)
    # To'liq tafsilot sahifasi; "Signalga qaytish" tugmasi qisqa kartaga qaytaradi
    _bal, _rp = await _finance_of(callback.from_user.id)
    await callback.message.edit_text(
        format_signal_full(signal, balance=_bal, lot=_rp),
        reply_markup=kb.signal_detail_kb(signal_id),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()


# ---------------- v189: INTERAKTIV BOSHQARUV TUGMALARI ---------------- #

@router.callback_query(F.data.startswith("sig:be:"))
async def cb_move_breakeven(cb: CallbackQuery) -> None:
    """🛡 Bezubitok — MT5 da Stop Lossni kirish narxiga surish."""
    sid = int(cb.data.split(":")[-1])
    from app.services.exness_trader import ExnessTrader
    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            await cb.answer("Exness MT5 ulanmagan.", show_alert=True)
            return
        ex_res = await ExnessTrader.manual_be(session, sid)
    if ex_res.get("ok"):
        new_sl = float(ex_res.get("sl") or 0.0)
        await cb.answer(
            f"🛡 Stop Loss kirish narxiga ({new_sl:,.2f}) surildi!\n"
            f"MT5 da bitim endi zararsiz (Bezubitok).",
            show_alert=True,
        )
    else:
        await cb.answer(f"Bezubitok bajarilmadi: {ex_res.get('error') or ex_res.get('reason') or 'xato'}", show_alert=True)



@router.callback_query(F.data.startswith("sig:part50:"))
async def cb_partial_close_50(cb: CallbackQuery) -> None:
    """💰 50% Yopish — MT5 da Lot 1 yopiladi, Lot 2 bezubitokka o'tadi."""
    sid = int(cb.data.split(":")[-1])
    from app.services.exness_trader import ExnessTrader
    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            await cb.answer("Exness MT5 ulanmagan.", show_alert=True)
            return
        ex_res = await ExnessTrader.manual_close_lot1(session, sid)
    if ex_res.get("ok"):
        await cb.answer(
            "💰 Lot 1 MT5 da yopildi!\nFoyda qulflandi, Lot 2 Stop Lossi kirish narxiga surildi.",
            show_alert=True,
        )
    else:
        await cb.answer(f"Yopish bajarilmadi: {ex_res.get('error') or ex_res.get('reason') or 'xato'}", show_alert=True)



@router.callback_query(F.data.startswith("sig:close:"))
async def cb_close_trade(cb: CallbackQuery) -> None:
    """❌ Bitimni to'liq yopish — MT5 da."""
    sid = int(cb.data.split(":")[-1])
    from app.services.exness_trader import ExnessTrader
    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            await cb.answer("Exness MT5 ulanmagan.", show_alert=True)
            return
        ex_res = await ExnessTrader.manual_close_all(session, sid)
    if ex_res.get("ok"):
        await cb.answer("❌ Bitim MT5 da to'liq yopildi!", show_alert=True)
    else:
        await cb.answer(f"Yopish bajarilmadi: {ex_res.get('error') or ex_res.get('reason') or 'xato'}", show_alert=True)



@router.callback_query(F.data.startswith("sig:live:"))
async def cb_live_status(cb: CallbackQuery) -> None:
    """📊 Jonli holat — MT5 dagi bitim holati va suzuvchi PnL."""
    sid = int(cb.data.split(":")[-1])
    from app.services.exness_trader import ExnessTrader
    async with async_session_factory() as session:
        if not await ExnessTrader.is_exness_active(session):
            await cb.answer("Exness MT5 ulanmagan.", show_alert=True)
            return
        ex_res = await ExnessTrader.get_live_status(session, sid)
    if ex_res.get("ok"):
        await cb.answer(ex_res.get("text") or "Jonli holat olinmadi", show_alert=True)
    else:
        await cb.answer(f"Jonli holat olinmadi: {ex_res.get('error') or 'xato'}", show_alert=True)



@router.callback_query(F.data.startswith("sig:news:"))
async def cb_show_news(cb: CallbackQuery) -> None:
    """📰 Yangiliklar — AQSH iqtisodiy yangiliklar vaqtini ko'rish."""
    from app.services.news_filter import format_news_schedule
    try:
        card_txt = await format_news_schedule()
        await cb.message.answer(card_txt, parse_mode="HTML")
    except Exception:
        pass
    await cb.answer("📰 Yangiliklar jadvali chatga yuborildi!")


async def _result_payload(session, signal_id: int):
    """Signal (natija kartasi uchun). Lotlar MT5 deal'laridan olinadi."""
    from app.database.session import async_session_factory as _asf

    async with _asf() as s2:
        sig = await crud.get_signal_by_id(s2, signal_id)
    if sig is None:
        return None, []
    return sig, []


@router.callback_query(F.data.startswith("res:full:"))
async def result_full_view(callback: CallbackQuery) -> None:
    """v82/v208: natijaning TO'LIQ tafsiloti (dinamik TP xarita, lotlar, real Exness $ kvitansiyasi)."""
    signal_id = int(callback.data.split(":")[-1])
    async with async_session_factory() as session:
        sig, own = await _result_payload(session, signal_id)
    if sig is None:
        await callback.answer("Signal topilmadi", show_alert=True)
        return

    _ex_active = False
    _ex_deals = []
    _b_bal = 0.0
    _b_lbl = "Exness"
    try:
        from app.services import broker as _brk
        _bcfg = await _brk.load_cfg(session)
        if _bcfg and _brk.is_ready(_bcfg) and _brk.is_exness(_bcfg):
            _ex_active = True
            _b_bal = float(_bcfg.get("balance") or 0.0)
            from app.services.broker_exness_exec import _fresh_bridge
            _br = _fresh_bridge(_bcfg)
            if _br:
                import asyncio
                _deals_all = await asyncio.wait_for(_br.history_deals(limit=25), timeout=3.0) or []
                sig_ts = sig.created_at.timestamp() if getattr(sig, "created_at", None) else 0.0
                sig_canon = str(sig.symbol or "").upper().replace("/", "").replace("_", "")
                for d in _deals_all:
                    d_sym = str(d.get("symbol") or "").upper().replace("/", "").replace("_", "")
                    d_time = float(d.get("time") or 0.0)
                    if ("XAU" in sig_canon and "XAU" in d_sym) or (sig_canon and sig_canon in d_sym):
                        if d_time >= (sig_ts - 300):
                            _ex_deals.append(d)
    except Exception:
        pass

    txt = format_result(sig, own, exness_deals=_ex_deals, is_exness=_ex_active)
    if _b_bal > 0 and _ex_active:
        txt += f"\n\n⚡️ <b>{_b_lbl} balansingiz:</b> <b>{_b_bal:,.2f}$</b>"

    await callback.message.edit_text(
        txt,
        reply_markup=kb.result_full_kb(signal_id),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("res:card:"))
async def result_short_view(callback: CallbackQuery) -> None:
    """v82/v208: qisqa natija kartasiga qaytish."""
    signal_id = int(callback.data.split(":")[-1])
    async with async_session_factory() as session:
        sig, own = await _result_payload(session, signal_id)
    if sig is None:
        await callback.answer("Signal topilmadi", show_alert=True)
        return

    _ex_active = False
    _ex_deals = []
    _b_bal = 0.0
    _b_lbl = "Exness"
    try:
        from app.services import broker as _brk
        _bcfg = await _brk.load_cfg(session)
        if _bcfg and _brk.is_ready(_bcfg) and _brk.is_exness(_bcfg):
            _ex_active = True
            _b_bal = float(_bcfg.get("balance") or 0.0)
            from app.services.broker_exness_exec import _fresh_bridge
            _br = _fresh_bridge(_bcfg)
            if _br:
                import asyncio
                _deals_all = await asyncio.wait_for(_br.history_deals(limit=25), timeout=3.0) or []
                sig_ts = sig.created_at.timestamp() if getattr(sig, "created_at", None) else 0.0
                sig_canon = str(sig.symbol or "").upper().replace("/", "").replace("_", "")
                for d in _deals_all:
                    d_sym = str(d.get("symbol") or "").upper().replace("/", "").replace("_", "")
                    d_time = float(d.get("time") or 0.0)
                    if ("XAU" in sig_canon and "XAU" in d_sym) or (sig_canon and sig_canon in d_sym):
                        if d_time >= (sig_ts - 300):
                            _ex_deals.append(d)
    except Exception:
        pass

    text = format_result_short(sig, own, exness_deals=_ex_deals, is_exness=_ex_active, exness_bal=_b_bal)
    if _b_bal > 0 and _ex_active:
        text += f"\n\n⚡️ <b>{_b_lbl} balansingiz:</b> <b>{_b_bal:,.2f}$</b>"

    await callback.message.edit_text(
        text,
        reply_markup=kb.result_short_kb(signal_id),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ent:stop:"))
async def entry_stop(cb: CallbackQuery) -> None:
    """v84: narx kutilishini qo'lda to'xtatish (savdo ochilmaydi)."""
    from datetime import datetime, timezone

    signal_id = int(cb.data.split(":")[-1])
    async with async_session_factory() as session:
        signal = await crud.get_signal_by_id(session, signal_id)
        if signal is None:
            await cb.answer("Signal topilmadi", show_alert=True)
            return
        cur = str(getattr(signal, "entry_status", "") or "")
        if cur != "WAIT":
            await cb.answer("Bu signal endi kutmayapti", show_alert=True)
            return
        signal.entry_status = "CANCELLED"
        signal.status = "CANCELLED"
        signal.is_active = False
        signal.close_reason = "QO'LDA BEKOR"
        signal.closed_at = datetime.now(timezone.utc)
        signal.entry_skip = ("foydalanuvchi kutishni to'xtatdi "
                             "(savdo ochilmadi)")[:160]
        await session.commit()
    _bal, _rp = await _finance_of(cb.from_user.id)
    await cb.message.edit_text(
        format_signal_short(signal, balance=_bal, lot=_rp),
        reply_markup=kb.signal_card_kb(signal_id),
        parse_mode="HTML", disable_web_page_preview=True,
    )
    await cb.answer("Kutish to'xtatildi — savdo ochilmadi")


@router.callback_query(F.data.startswith("sig:card:"))
async def back_to_card(callback: CallbackQuery) -> None:
    signal_id = int(callback.data.split(":")[-1])
    async with async_session_factory() as session:
        signal = await crud.get_signal_by_id(session, signal_id)
        if signal is None:
            await callback.answer("Signal topilmadi", show_alert=True)
            return
    # To'liq sahifadan qisqa signal kartasiga qaytamiz
    _bal, _rp = await _finance_of(callback.from_user.id)
    from app.engine import entry as _EN2
    await callback.message.edit_text(
        format_signal_short(signal, balance=_bal, lot=_rp),
        reply_markup=kb.signal_card_kb(signal_id, waiting=_EN2.is_waiting(signal)),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await callback.answer()
