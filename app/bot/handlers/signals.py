"""Signallar menyusi."""
from __future__ import annotations

from aiogram import F, Router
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
    async with async_session_factory() as session:
        signals = await crud.get_recent_signals(
            session, limit=10,
            direction=filter_key if filter_key in ("BUY", "SELL") else None,
            strong_only=(filter_key == "STRONG"),
        )
    if not signals:
        return "🔥 <b>Signallar</b>\n━━━━━━━━━━━━━━━━\nHozircha signallar yo'q."
    lines = [
        "🔥 <b>SO'NGGI SIGNALLAR RO'YXATI</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━",
    ]
    digits = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    total_tp_pips = 0.0
    total_sl_pips = 0.0
    tp_count = 0
    sl_count = 0

    for idx, s in enumerate(signals):
        num_icon = digits[idx] if idx < len(digits) else f"{idx+1}."
        d_icon = "🟢" if (s.direction or "").upper() == "BUY" else "🔴"
        pair = full_label(s.symbol)
        no = f" — №{s.signal_no}" if getattr(s, "signal_no", None) else ""

        status_line, price_line, p_val, p_type = _signal_status_badge(s)
        if p_type == "TP":
            total_tp_pips += p_val
            tp_count += 1
        elif p_type == "SL":
            total_sl_pips += p_val
            sl_count += 1

        ch_src = str(getattr(s, "source_channel", "") or "").strip()
        ch_str = f" | 📡 {ch_src[:20]}" if ch_src else ""
        time_str = format_short(s.created_at)

        lines.append(f"{num_icon} {d_icon} <b>{pair} {s.direction}</b>{no}")
        lines.append(f"   {status_line}")
        lines.append(f"   {price_line}")
        lines.append(f"   📅 {time_str}{ch_str}")
        lines.append("")

    # v131 (USER TALABI): Xabar oxirida jami TP, jami SL va sof foyda pipsi jamlanmasi
    net_pips = total_tp_pips - total_sl_pips
    sign_net = "+" if net_pips >= 0 else ""
    icon_net = "🟢" if net_pips >= 0 else "🔴"

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
    lines.append("📊 <b>NATIJA (so'nggi signallar jamlanmasi):</b>")
    lines.append(f"• 🎯 Jami TP: <b>+{round(total_tp_pips)} pip</b> ({tp_count} ta yutuq)")
    lines.append(f"• 🛑 Jami SL: <b>-{round(total_sl_pips)} pip</b> ({sl_count} ta stop)")
    lines.append(f"• 💎 <b>SOF FOYDA:</b> <b>{sign_net}{round(net_pips)} pip</b> {icon_net}")

    return "\n".join(lines).strip()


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
async def _live_block(sig, positions: list, price: float | None) -> list[str]:
    from app.engine.risk import money_for_move, r_multiple_for_price, r_price
    from app.core.enums import Direction
    head = positions[0]
    d = str(head.direction or "BUY").upper()
    entry = float(head.entry or 0.0)
    sl = float(head.sl or 0.0)
    lot1 = [q for q in positions if int(getattr(q, "stage", 0) or 0) < 10]
    lot2 = [q for q in positions if int(getattr(q, "stage", 0) or 0) >= 10]
    out = [
        f"🪙 <b>{full_label(head.symbol)}</b> {d} · ⏱ {str(head.timeframe or '').upper()}"
        f"{' · №' + str(sig.signal_no) if getattr(sig, 'signal_no', None) else ''}",
        f"   📦 Ochiq lot: <b>{len(positions)}</b> "
        f"(Lot1 {'✅' if lot1 else '—'} · Lot2 {'✅' if lot2 else '—'})",
        f"   📥 Kirish: <b>{fmt_price(entry)}</b> · 🛑 Stop: <b>{fmt_price(sl)}</b>",
    ]
    # v77: HAR BIR LOT — qanchadan ochilgani aniq (narx bilan, alohida qator)
    for q in sorted(positions, key=lambda x: int(getattr(x, "stage", 0) or 0)):
        _runner = int(getattr(q, "stage", 0) or 0) >= 10
        _nom = "Lot 2 (+4R/+5R)" if _runner else "Lot 1 (+3R)"
        _qty = float(getattr(q, "qty_total", 0) or 0)
        _qlot = _qty / 100.0 if str(getattr(q, "symbol", "")).upper().startswith(
            ("XAU", "GOLD")) else _qty
        _qrem = float(getattr(q, "qty_remaining", 0) or 0)
        # v82: maqsad R bo'yicha (Lot1 +3R, Lot2 +5R) — tp maydoniga bog'liq emas
        from app.engine.risk import lot_target_price as _ltp
        _tgt = float(_ltp(q) or 0) or float(getattr(q, "tp3", 0) or
                                            getattr(q, "tp2", 0) or 0)
        # v79: foyda ham zarar kabi ANIQ hisoblanadi (qolgan hajm x narx farqi)
        _prof = ""
        if _tgt > 0 and _qrem > 0:
            _pm = money_for_move(d, float(getattr(q, "entry", 0) or 0), _tgt, _qrem)
            _prof = f" · 🎯 maqsad {fmt_price(_tgt)} · 🟢 +{_pm:,.2f}$"
        out.append(
            f"   📦 <b>{_nom}</b>: {_qlot:,.2f} lot · ochilish "
            f"<b>{fmt_price(float(getattr(q, 'entry', 0) or 0))}</b> · stop "
            f"{fmt_price(float(getattr(q, 'sl', 0) or 0))} · qolgan "
            f"{_qrem / 100.0:,.2f} lot" + _prof
        )
    if price is None:
        out.append("   ⚠️ Joriy narx olinmadi (birja javob bermadi) — keyingi tsiklda qayta olinadi.")
        return out
    r_now = r_multiple_for_price(
        Direction.BUY if d == "BUY" else Direction.SELL, entry, sl, price
    )
    out.append(f"   💹 Joriy narx: <b>{fmt_price(price)}</b> · hozirgi R: <b>{r_now:+.2f}R</b>")
    # v68: pul — terminaldagi kabi (hajm x narx farqi). 1 lot = 100 oz.
    try:
        _qty = sum(float(getattr(q, "qty_total", 0) or 0) for q in positions)
        _money = money_for_move(d, entry, price, _qty)
        _lots = _qty / 100.0
        out.append(f"   💵 <b>Hozirgi P/L: {_money:+,.2f}$</b> · hajm {_lots:,.2f} lot "
                   f"(1 lot = 100 oz)")
        # v79: maqsadga yetsa qancha bo'ladi (har lot o'z darajasi bo'yicha)
        _goal = 0.0
        _parts: list[str] = []
        for q in positions:
            _t = float(_ltp(q) or 0) or float(getattr(q, "tp3", 0) or
                                              getattr(q, "tp2", 0) or 0)
            _rq = float(getattr(q, "qty_remaining", 0) or 0)
            if _t <= 0 or _rq <= 0:
                continue
            _pm = money_for_move(d, float(getattr(q, "entry", 0) or 0), _t, _rq)
            _goal += _pm
            _nm = "Lot2" if int(getattr(q, "stage", 0) or 0) >= 10 else "Lot1"
            _parts.append(f"{_nm} +{_pm:,.2f}$")
        if _goal:
            out.append(f"   🎯 <b>Maqsadga yetsa: +{_goal:,.2f}$</b>"
                       + (" (" + " · ".join(_parts) + ")" if _parts else ""))
    except Exception:  # noqa: BLE001
        pass
    # Darajalar: +1R/+2R/+3R — signalning o'z narxlari, +4R/+5R — R dan hisoblanadi
    levels: dict = {}
    for n in (1, 2, 3):
        v = float(getattr(sig, f"tp{n}", 0.0) or 0.0)
        if v > 0:
            levels[n] = v
    for n in (4, 5):
        v = 0.0
        for q in lot2:
            v = float(getattr(q, "tp2" if n == 4 else "tp3", 0.0) or 0.0) or v
        levels[n] = v or r_price(d, entry, sl, n)
    marks = []
    for n, label in ((-1, "STOP"), (0, "KIRISH"), (1, "himoya"), (2, "foyda"),
                     (3, "LOT 1"), (4, "LOT 2"), (5, "LOT 2 momentum")):
        lvl = levels.get(n) if n > 0 else r_price(d, entry, sl, n)
        if n < 0:
            hit = (price <= lvl) if d == "BUY" else (price >= lvl)
        else:
            hit = (price >= lvl) if d == "BUY" else (price <= lvl)
        marks.append(f"      {'✅' if hit else '➖'} {n:+d}R {label}: {fmt_price(lvl)}")
    nxt = None
    for n in (1, 2, 3, 4, 5):
        lvl = levels[n]
        if (price < lvl) if d == "BUY" else (price > lvl):
            nxt = (n, lvl)
            break
    out.append("   📐 <b>Darajalar</b> (narx qaysi darajada):")
    out.extend(marks)
    if nxt:
        far = abs(nxt[1] - price)
        out.append(f"   ⏭ Keyingi daraja: <b>+{nxt[0]}R</b> {fmt_price(nxt[1])} "
                   f"— narx {fmt_price(far)} uzoqda")
    else:
        out.append("   🏆 Barcha darajalar bosib o'tilgan")
    if lot2:
        out.append(f"   🔒 Lot 2 stopi: {fmt_price(float(lot2[0].sl or 0))}")
    return out


@router.message(Command("kuzat"))
@router.message(F.text == "\U0001F50E Jonli kuzatuv")
async def live_track_button(message: Message) -> None:
    """v74: «🔎 Jonli kuzatuv» — asosiy menyudagi tugma (kanallar ichida emas)."""
    await cmd_live_track(message)


async def _track_view(uid: int) -> tuple[str, list[tuple[str, str]]]:
    """Jonli kuzatuv matni + qo'lda yopish tugmalari (v74)."""
    from app.core.timeuz import format_tashkent
    from app.database import crud as _crud
    from app.database.session import async_session_factory
    from app.paper_trading.engine import PaperEngine
    from app.services import live_state

    engine = PaperEngine()
    async with async_session_factory() as session:
        opens = await engine.open_positions(session, user_id=uid)
        sigs = {}
        for sid in {int(p.signal_id) for p in opens if p.signal_id}:
            sig = await _crud.get_signal_by_id(session, sid)
            if sig is not None:
                sigs[sid] = sig

    if not opens:
        chk_any = live_state.last_check_any()
        alive = ""
        if chk_any is not None:
            age = max(0, int((datetime.now(timezone.utc) - chk_any).total_seconds()))
            alive = f"\n\u23F1 Oxirgi sham tekshiruvi: {format_tashkent(chk_any)} \u00B7 {age} s oldin"
        _wd_lines: list[str] = []
        try:
            from app.core.config import get_settings as _gs2
            from app.services import watchdog as _wd2
            _st2 = _gs2()
            _wd_lines = ["\U0001F4E1 <b>Kuzatuv holati</b>"] + [
                "   " + x for x in _wd2.status_lines(symbols=_st2.symbol_list,
                                                     timeframes=["1m"])]
            _wd_lines.append("\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501")
        except Exception:  # noqa: BLE001
            _wd_lines = []
        return ("\U0001F50E <b>JONLI KUZATUV</b>\n\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
                + ("\n".join(_wd_lines) + "\n" if _wd_lines else "")
                + "Hozir ochiq bitim yo'q \u2014 yopadigan lot ham yo'q.\n"
                "Yangi signal kelganda shu yerga darajalar bilan chiqadi va shu yerda "
                "\u00AB\u2705 Yopish\u00BB tugmasi paydo bo'ladi.\n"
                "Kuzatuv har 1m sham yopilganda avtomatik tekshiriladi, "
                "xohlasangiz \u00AB\U0001F504 Yangilash\u00BB bilan qo'lda ham.\n" + alive, [])

    by_sig: dict = {}
    for p in opens:
        by_sig.setdefault(p.signal_id, []).append(p)

    lines = ["\U0001F50E <b>JONLI KUZATUV</b>", "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501"]
    # v81: bozor kuzatuvi holati (oqim tirikmi, sham kechikishi)
    try:
        from app.core.config import get_settings as _gs
        from app.services import watchdog as _wd
        _st = _gs()
        _open_syms = {str(getattr(s, "symbol", "") or "").upper() for s in sigs.values()}
        lines.append("\U0001F4E1 <b>Kuzatuv holati</b>")
        lines.extend("   " + x for x in _wd.status_lines(
            symbols=_st.symbol_list, timeframes=["1m"], open_symbols=_open_syms))
        lines.append("\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501")
    except Exception as exc:  # noqa: BLE001
        logger.info("[KUZAT] watchdog holati: %s", exc)
    buttons: list[tuple[str, str]] = []
    money_all = 0.0
    for sid, positions in by_sig.items():
        sig = sigs.get(sid)
        if sig is None:
            continue
        price = await live_state.get_price(sig.symbol)
        lines.extend(await _live_block(sig, positions, price))
        chk = live_state.last_check(sig.symbol, sig.timeframe)
        if chk is not None:
            age = max(0, int((datetime.now(timezone.utc) - chk).total_seconds()))
            lines.append(f"   \u23F1 Oxirgi tekshiruv: {format_tashkent(chk)} \u00B7 {age} s oldin")
        lines.append("\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501")
        no = getattr(sig, "signal_no", None) or sid
        side = str(sig.direction or "").upper()
        if price:
            try:
                from app.engine.risk import money_for_move
                qty = sum(float(getattr(q, "qty_total", 0) or 0) for q in positions)
                money_all += money_for_move(side, float(sig.entry or 0), float(price), qty)
            except Exception:  # noqa: BLE001
                pass
        buttons.append((f"\u2705 Yopish \u2014 foyda ol (\u2116{no} {side})", "kclose:%d" % int(sid)))
    if len(by_sig) > 1:
        buttons.append(("\U0001F6D1 Hammasini yopish (qo'lda)", "kclose:all"))
    buttons.append(("\U0001F504 Yangilash", "kreload"))
    lines.append(
        "<i>Qo'lda yopish: narx hozirgi holatda yopiladi va pul darhol hisobga "
        "o'tadi (inson omili). Avto-trade esa o'z qoidalarida davom etadi \u2014 "
        "kuzatuv har 1m sham yopilganda avtomatik yangilanadi.</i>"
    )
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
    """«✅ Yopish — foyda ol» — lotlar JORIY narxda qo'lda yopiladi (inson omili)."""
    uid = cb.from_user.id if cb.from_user else 0
    raw = (cb.data or "").split(":", 1)[1]
    sid = None if raw == "all" else (int(raw) if raw.isdigit() else None)
    from app.core.timeuz import format_tashkent
    from app.database.session import async_session_factory
    from app.paper_trading.engine import PaperEngine

    engine = PaperEngine()
    async with async_session_factory() as session:
        res = await engine.manual_close(session, user_id=uid, signal_id=sid,
                                        reason="QO'LDA (foyda)")
    if not res.get("closed"):
        await cb.answer("Yopadigan ochiq lot yo'q.", show_alert=True)
        return
    money = float(res.get("money") or 0)
    icon = "\U0001F7E2" if money >= 0 else "\U0001F534"
    prices = res.get("prices") or {}
    px_txt = " \u00B7 ".join(f"{fmt_price(v)}" for v in prices.values()) or "\u2014"
    head = (f"\u2705 <b>QO'LDA YOPILDI</b> ({res['closed']} lot)\n"
            f"{icon} Natija: <b>{money:+,.2f}$</b> \u00B7 narx: {px_txt} \u00B7 "
            f"\u00F8 {float(res.get('r_avg') or 0):+.2f}R\n"
            f"\u23F1 {format_tashkent()}")
    if sid is None:
        head += "\n<i>Barcha ochiq bitimlar yopildi — foyda hisobga o'tdi.</i>"
    else:
        head += "\n<i>Shu signalning lotlari yopildi; boshqa signallar ochiq qoldi.</i>"
    try:
        await cb.message.answer(head, parse_mode="HTML")
    except Exception:  # noqa: BLE001
        pass
    await cb.answer(("Yopildi: %+.2f$" % money))
    # kuzatuvni yangilab qo'yamiz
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


@router.callback_query(F.data.startswith("sig:filter:"))
async def filter_signals(callback: CallbackQuery) -> None:
    key = callback.data.split(":")[-1]
    text = await _render_signals(key)
    await callback.message.edit_text(
        text, reply_markup=kb.signals_menu(), parse_mode="HTML"
    )
    await callback.answer()


async def _finance_of(uid: int) -> tuple[float, float | None]:
    """v86: foydalanuvchi hisobidan balans va TANLANGAN LOT (karta hajmi uchun)."""
    try:
        from app.paper_trading.engine import PaperEngine
        from app.services import lot_settings as _LS
        async with async_session_factory() as s3:
            acc = await PaperEngine().get_account(s3, int(uid))
            lot = await _LS.get(s3, int(uid))
        return float(getattr(acc, "balance", 0) or 0), float(lot)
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
    """🛡 Bezubitok — Stop Lossni kirish narxiga surish (Exness MT5 + Baza)."""
    sid = int(cb.data.split(":")[-1])
    async with async_session_factory() as session:
        from app.services.exness_trader import ExnessTrader
        if await ExnessTrader.is_exness_active(session):
            ex_res = await ExnessTrader.manual_be(session, sid)
            if ex_res.get("ok"):
                new_sl = float(ex_res.get("sl") or 0.0)
                await cb.answer(
                    f"🛡 Stop Loss kirish narxiga ({new_sl:,.2f}) surildi!\n"
                    f"Exness MT5 da bitim endi 100% zararsiz (Bezubitok)!",
                    show_alert=True,
                )
                return

        sig = await crud.get_signal_by_id(session, sid)
        if not sig or not sig.is_active or not sig.entry:
            await cb.answer("Signal topilmadi yoki faol emas.", show_alert=True)
            return

        new_sl = float(sig.entry)
        sig.sl = new_sl

        # Ochiq paper pozitsiyalarni ham yangilaymiz
        from app.database.models.paper import PaperPosition
        from app.core.enums import PaperStatus
        from sqlalchemy import select
        positions = list((await session.execute(
            select(PaperPosition).where(
                PaperPosition.signal_id == sid,
                PaperPosition.status == PaperStatus.OPEN.value,
            )
        )).scalars().all())

        for p in positions:
            p.sl = new_sl

        await session.commit()

    await cb.answer(f"🛡 Stop Loss kirish narxiga ({new_sl:,.2f}) surildi!\nPozitsiya endi 100% zararsiz (Bezubitok)!", show_alert=True)


@router.callback_query(F.data.startswith("sig:part50:"))
async def cb_partial_close_50(cb: CallbackQuery) -> None:
    """💰 50% Yopish — Lot 1 ni MT5 da yopish va Lot 2 ni Bezubitok (BE) ga o'tkazish."""
    sid = int(cb.data.split(":")[-1])
    async with async_session_factory() as session:
        from app.services.exness_trader import ExnessTrader
        if await ExnessTrader.is_exness_active(session):
            ex_res = await ExnessTrader.manual_close_lot1(session, sid)
            if ex_res.get("ok"):
                await cb.answer(
                    "💰 Lot 1 MT5 da muvaffaqiyatli yopildi!\n"
                    "Foyda hisobga qulflanildi, Lot 2 Stop Lossi kirish narxiga surildi (Bezubitok)!",
                    show_alert=True,
                )
                return

    uid = cb.from_user.id if cb.from_user else 0
    from app.paper_trading.engine import PaperEngine
    from app.database.models.paper import PaperPosition
    from app.core.enums import PaperStatus
    from sqlalchemy import select

    engine = PaperEngine()
    async with async_session_factory() as session:
        positions = list((await session.execute(
            select(PaperPosition).where(
                PaperPosition.signal_id == sid,
                PaperPosition.status == PaperStatus.OPEN.value,
            )
        )).scalars().all())

        if not positions:
            await cb.answer("Ochiq pozitsiya topilmadi.", show_alert=True)
            return

        target_pos = positions[0]
        from app.services.channel_inbox import _last_px
        cur_px = _last_px(target_pos.symbol) or float(target_pos.entry)

        res = await engine.apply_fill(session, target_pos, cur_px, is_tp=True, tp_index=1)
        await session.commit()

    await cb.answer("💰 50% hajm muvaffaqiyatli yopildi!\nFoyda hisobga qulflanildi, qolgan pozitsiya ochiq qoldi.", show_alert=True)


@router.callback_query(F.data.startswith("sig:close:"))
async def cb_close_trade(cb: CallbackQuery) -> None:
    """❌ Bitimni to'liq yopish (Exness MT5 + Paper)."""
    sid = int(cb.data.split(":")[-1])
    async with async_session_factory() as session:
        from app.services.exness_trader import ExnessTrader
        if await ExnessTrader.is_exness_active(session):
            ex_res = await ExnessTrader.manual_close_all(session, sid)
            if ex_res.get("ok"):
                await cb.answer("❌ Bitim Exness MT5 da to'liq yopildi!", show_alert=True)
                return

    uid = cb.from_user.id if cb.from_user else 0
    from app.paper_trading.engine import PaperEngine

    engine = PaperEngine()
    async with async_session_factory() as session:
        res = await engine.manual_close(
            session, user_id=uid, signal_id=sid, reason="QO'LDA CHAT TUGMASI"
        )
    if not res.get("closed"):
        await cb.answer("Yopadigan ochiq lot yo'q.", show_alert=True)
        return
    money = float(res.get("money") or 0)
    await cb.answer(f"❌ Bitim to'liq yopildi!\nNatija: {money:+,.2f}$", show_alert=True)


@router.callback_query(F.data.startswith("sig:live:"))
async def cb_live_status(cb: CallbackQuery) -> None:
    """📊 Jonli holat — joriy narx, masofa va suzuvchi PnL (Exness MT5)."""
    sid = int(cb.data.split(":")[-1])
    async with async_session_factory() as session:
        from app.services.exness_trader import ExnessTrader
        if await ExnessTrader.is_exness_active(session):
            ex_res = await ExnessTrader.get_live_status(session, sid)
            if ex_res.get("ok"):
                await cb.answer(ex_res.get("text") or "Jonli holat olinmadi", show_alert=True)
                return

        from app.services.channel_inbox import _last_px
        sig = await crud.get_signal_by_id(session, sid)
        if not sig:
            await cb.answer("Signal topilmadi.", show_alert=True)
            return

        cur_px = _last_px(sig.symbol) or float(sig.entry or 0)
        entry = float(sig.entry or 0)
        sl = float(sig.sl or 0)
        tp1 = float(sig.tp1 or 0)
        is_buy = str(sig.direction).upper() == "BUY"

        from app.engine.sizing import pip_size as _ps_fn
        psz = float(_ps_fn(sig.symbol) or 0.1)
        pips = ((cur_px - entry) if is_buy else (entry - cur_px)) / psz if psz else 0.0

        from app.paper_trading.engine import PaperEngine
        engine = PaperEngine()
        pnl_data = await engine.signal_pnl(session, sid, mark_price=cur_px)
        tot_pnl = float(pnl_data.get("total_pnl") or 0.0)
        icon = "🟢" if tot_pnl >= 0 else "🔴"

    txt = (
        f"📊 Signal #{sid} Jonli Holati:\n\n"
        f"• Aktiv: {sig.symbol} ({sig.direction})\n"
        f"• Kirish narxi: {entry:,.2f}\n"
        f"• Joriy narx: {cur_px:,.2f} ({pips:+,.1f} pips)\n"
        f"• Stop Loss: {sl:,.2f}\n"
        f"• Take Profit: {tp1:,.2f}\n"
        f"• Holat: {'FAOL' if sig.is_active else 'YOPILGAN'}\n"
        f"• Suzuvchi PnL: {tot_pnl:+,.2f}$ {icon}"
    )
    await cb.answer(txt, show_alert=True)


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
    """Signal + shu signalning paper lotlari (natija kartasi uchun)."""
    from sqlalchemy import select

    from app.database.models.paper import PaperPosition
    from app.database.session import async_session_factory as _asf

    async with _asf() as s2:
        sig = await crud.get_signal_by_id(s2, signal_id)
        if sig is None:
            return None, []
        rows = list((await s2.execute(
            select(PaperPosition).where(PaperPosition.signal_id == signal_id)
            .order_by(PaperPosition.id)
        )).scalars().all())
    main_uid = rows[0].user_id if rows else None
    own = [p for p in rows if p.user_id == main_uid] if rows else []
    return sig, own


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
                    if ("XAU" in sig_canon and "XAU" in d_sym) or (sig_canon and sig_canon in d_sym) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(sig_canon, d_sym):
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
                    if ("XAU" in sig_canon and "XAU" in d_sym) or (sig_canon and sig_canon in d_sym) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(sig_canon, d_sym):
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
