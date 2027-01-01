"""Telegram xabarlar: signallar, grafik, natija (YUTDI/YUTQAZDI), hisobotlar."""
from __future__ import annotations

import json
from datetime import timezone

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.symbols import full_label, pair_display
from app.core.timeuz import format_tashkent
from app.database import crud
from app.database.models.signal import Signal
from app.engine.risk import format_r_map
from app.notifications.charts import render_signal_chart

logger = get_logger(__name__)


def fmt_price(p: float | None) -> str:
    if p is None:
        return "—"
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:,.4f}"
    return f"{p:.6f}"


def risk_label(score: float) -> str:
    if score >= 8.5:
        return "Past (juda kuchli tasdiq)"
    if score >= 7:
        return "Past-o'rta"
    if score >= 6:
        return "O'rtacha"
    return "Yuqori"


def strategy_vote_line(signal: Signal) -> list[str]:
    """Strategiyalarning ovozini chiroyli chiqaradi."""
    try:
        checks = json.loads(signal.checks_json or "[]")
    except json.JSONDecodeError:
        checks = []
    lines = []
    for item in checks:
        label = item.get("label", "")
        if any(mark in label for mark in ("✅", "❌", "➖")):
            lines.append(label)
        elif item.get("source") in ("ai", "channel"):
            mark = "✅" if item.get("passed") else "➖"
            lines.append(f"{mark} {label}")
    return lines


def _source_line(signal: Signal) -> str:
    """Manba: SINO AI yoki Telegram kanal (nomi bilan)."""
    mode = (signal.quality_mode or "").upper()
    channel = ""
    try:
        checks = json.loads(signal.checks_json or "[]")
        for item in checks:
            if not isinstance(item, dict):
                continue
            if item.get("source") == "channel" or item.get("channel"):
                channel = str(item.get("channel") or item.get("label") or "")
                break
            lab = str(item.get("label") or "")
            if lab.upper().startswith("KANAL:"):
                channel = lab.split(":", 1)[-1].strip()
                break
    except json.JSONDecodeError:
        channel = ""
    if mode == "CHANNEL" or channel:
        name = channel if channel else "ulangan kanal"
        if name.upper().startswith("KANAL"):
            name = name.split(":", 1)[-1].strip() or name
        return f"📡 <b>Kanal:</b> {name}"
    return "📡 <b>Manba:</b> signal kanali"


def _esc81(v) -> str:
    """HTML uchun xavfsiz matn (kanal matni foydalanuvchi tomonidan yozilgan)."""
    import html as _html
    return _html.escape(str(v or ""), quote=False)


def source_block(signal: Signal, *, full: bool = True, text_limit: int = 700) -> list[str]:
    """v81: SIGNAL QAYSI KANALNING QAYSI XABARIDAN — post, vaqt, asl matn, rasm matni.

    full=True  -> «Nega bu signal?» uchun to'liq matn
    full=False -> qisqa karta uchun (matn qisqartiriladi)
    """
    ch = str(getattr(signal, "source_channel", "") or "").strip()
    un = str(getattr(signal, "source_username", "") or "").strip().lstrip("@")
    mid = int(getattr(signal, "source_msg_id", 0) or 0)
    posted = getattr(signal, "source_posted_at", None)
    body = str(getattr(signal, "source_text", "") or "").strip()
    ocr = str(getattr(signal, "source_ocr", "") or "").strip()
    if not (ch or un or mid or body or ocr):
        return []
    lim = text_limit if full else 240
    out = ["━━━━━━━━━━━━━━━━", "📡 <b>MANBA — qaysi xabardan olingan</b>"]
    name = ch or (("@" + un) if un else "noma'lum kanal")
    if un and un.lower() not in name.lower():
        name = f"{name} (@{un})"
    out.append(f"   📣 Kanal: <b>{_esc81(name)}</b>")
    if mid:
        out.append(f"   🆔 Post: <b>#{mid}</b>")
        if un:
            out.append(f"   🔗 <a href=\"https://t.me/{un}/{mid}\">"
                       f"Bu signalga ko'chir</a>")
    if posted is not None:
        out.append(f"   🕐 Post vaqti: <b>{format_tashkent(posted)}</b>")
    err = _age_text(getattr(signal, "created_at", None), posted)
    if err:
        out.append(f"   ⚡ Bot o'qigan: {format_tashkent(signal.created_at)} ({err} keyin)")
    if body:
        cut = "" if len(body) <= lim else " …"
        out.append("   📝 <b>Kanal xabari (asl holda):</b>")
        out.append(f"   <blockquote>{_esc81(body[:lim])}{cut}</blockquote>")
    if ocr:
        cut = "" if len(ocr) <= lim else " …"
        out.append("   🖼 <b>Rasmda yozilgan (OCR):</b>")
        out.append(f"   <blockquote>{_esc81(ocr[:lim])}{cut}</blockquote>")
    else:
        out.append("   🖼 Rasm: <i>rasm matni yo'q (yoki rasm yo'q)</i>")
    return out


def _age_text(created, posted) -> str:
    """Post tashlangandan keyin bot qancha vaqt o'tib o'qigan."""
    try:
        from datetime import timezone as _tz
        if created is None or posted is None:
            return ""
        a = created if created.tzinfo else created.replace(tzinfo=_tz.utc)
        b = posted if posted.tzinfo else posted.replace(tzinfo=_tz.utc)
        d = abs((a - b).total_seconds())
        if d < 90:
            return f"{int(d)} soniya"
        if d < 5400:
            return f"{int(d // 60)} daqiqa"
        return f"{d / 3600:.1f} soat"
    except Exception:  # noqa: BLE001
        return ""


def _expiry_text(signal: Signal) -> str:
    """'4 soat' / '36 daqiqa' — signal qancha vaqt amal qiladi."""
    try:
        from app.core.config import get_settings
        mins = int(get_settings().expiry_minutes_for(
            str(signal.timeframe or "1m"),
            str(getattr(signal, "quality_mode", "") or ""),
        ))
    except Exception:  # noqa: BLE001
        mins = 240
    if mins % 60 == 0 and mins >= 60:
        return f"{mins // 60} soat"
    return f"{mins} daqiqa"


def _duration_text(start, end) -> str:
    try:
        if start is None or end is None:
            return "—"
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        sec = max(0, int((end - start).total_seconds()))
    except Exception:  # noqa: BLE001
        return "—"
    if sec < 3600:
        return f"{sec // 60} daqiqa"
    h, m = divmod(sec // 60, 60)
    return f"{h} soat {m} daqiqa" if m else f"{h} soat"


_REASON_WORDS = {
    "SL": "STOP LOSS (−1R)",
    "BE": "ZARARSIZGA SURILGAN STOP (BREAKEVEN 0.00$)",
    "TP1": "TP1 (+1R himoya)",
    "TP2": "TP2",
    "TP3": "TP3 (Lot 1 yopildi)",
    "TP4": "TP4 (Lot 2 yopildi)",
    "TP5": "TP5 (Lot 2 momentum)",
    "VAQT TUGADI": "VAQT TUGADI (muddat tugadi)",
    "BEKOR": "BEKOR QILINDI",
    "BREAKEVEN": "ZARARSIZGA SURILGAN STOP (BREAKEVEN 0.00$)",
}


_LOT_REASON = {
    "TP1": "TP1 (+1R himoya)", "TP2": "TP2 (+2R)", "TP3": "TP3 (Lot 1 +3R)",
    "TP4": "TP4 (Lot 2 +4R)", "TP5": "TP5 (Lot 2 +5R)",
    "SL": "STOP (−1R)", "BE": "STOP (himoya)", "VAQT TUGADI": "VAQT TUGADI",
    "BEKOR": "BEKOR QILINDI", "BREAKEVEN": "ZARARSIZ",
    "RAD_DARAJA": "RAD: darajalar mos emas (v99)",
}


def lot_money_line(balance: float = 0.0, risk_percent: float = 1.0, *,
                   lot: float = 1.0, risk_distance: float = 0.0) -> str:
    """v68: hajm va shu hajmdagi pul — terminaldagi formulada (1 lot = 100 oz).

    «💵 Hajm: 0.50 + 0.50 lot (jami 1.00 lot · 1 lot = 100 oz) · SL gacha ~331.00$»
    """
    total = float(lot or 1.0)
    half = total / 2.0
    d = abs(float(risk_distance or 0.0))
    risk_total = d * 100.0 * total
    txt = (f"\U0001F4B5 <b>Hajm: {half:,.2f} + {half:,.2f} lot</b> "
           f"(jami {total:,.2f} lot \u00B7 1 lot = 100 oz)")
    if risk_total > 0:
        txt += f" \u00B7 SL gacha ~{risk_total:,.2f}$"
    if balance:
        txt += f" \u00B7 hisob {float(balance):,.2f}$"
    return txt


def lots_entry_lines(signal, *, lot: float = 1.0, contract: float = 100.0) -> list[str]:
    """v77/v79: HAR BIR LOT - qanchadan ochilgani va maqsadga yetsa qancha foyda.

    «📥 Lot 1: 0.50 lot · ochilish 4,348.68 · stop 4,351.08 · maqsad 4,345.00 (+3R)
      · risk 119.85$ · foyda +359.55$»
    Foyda ham, risk ham bitta formulada: hajm(oz) x narx farqi.
    """
    from app.engine.risk import lot_position_size, money_for_move, r_price
    d = str(getattr(signal, "direction", "") or "").upper()
    entry = float(getattr(signal, "entry", 0) or 0)
    sl = float(getattr(signal, "sl", 0) or 0)
    if entry <= 0 or sl <= 0 or d not in ("BUY", "SELL"):
        return []
    qty, risk_all = lot_position_size(abs(entry - sl), lot, contract)
    if qty <= 0:
        return []
    half_q = qty / 2.0
    half_lot = half_q / (contract or 100.0)
    half_risk = risk_all / 2.0
    risk_dist = abs(entry - sl)
    tp1 = float(getattr(signal, "tp1", 0) or 0)
    tp2 = float(getattr(signal, "tp2", 0) or 0)
    tp3 = float(getattr(signal, "tp3", 0) or 0)
    t1 = tp3 or tp2 or tp1
    t2 = r_price(d, entry, sl, 4)      # Lot 2 asosiy maqsadi (+4R)
    t2m = r_price(d, entry, sl, 5)     # Lot 2 momentum maqsadi (+5R)
    p1 = money_for_move(d, entry, t1, half_q) if t1 > 0 else risk_dist * half_q * 3.0
    p2 = money_for_move(d, entry, t2, half_q)
    p2m = money_for_move(d, entry, t2m, half_q)
    out = [
        f"\U0001F4E5 <b>Lot 1</b>: {half_lot:,.2f} lot \u00B7 ochilish <b>{fmt_price(entry)}</b> "
        f"\u00B7 stop {fmt_price(sl)} \u00B7 maqsad {fmt_price(t1)} (+3R)",
        f"      \u26A0\uFE0F risk {half_risk:,.2f}$ \u00B7 \U0001F7E2 foyda +{p1:,.2f}$ (+3R)",
        f"\U0001F4E5 <b>Lot 2</b>: {half_lot:,.2f} lot \u00B7 ochilish <b>{fmt_price(entry)}</b> "
        f"\u00B7 stop {fmt_price(sl)} (keyin +1R da {fmt_price(entry)}) "
        f"\u00B7 maqsad {fmt_price(t2)} (+4R) \u00B7 momentum {fmt_price(t2m)} (+5R)",
        f"      \u26A0\uFE0F risk {half_risk:,.2f}$ \u00B7 \U0001F7E2 foyda +{p2:,.2f}$ (+4R) "
        f"\u00B7 momentumda +{p2m:,.2f}$ (+5R)",
    ]
    out.append(lots_profit_line(signal, lot=lot, contract=contract))
    out.append(
        "\U0001F512 <b>Lot 2 qoidasi</b>: +4R da stop +4R ga qulflanadi \u2014 momentum "
        "kuchli bo'lsa +5R gacha boradi, so'nsa +4R da yopiladi "
        "(foyda 4R dan pastga tushmaydi)."
    )
    return out


def lots_profit_line(signal, *, lot: float = 1.0, contract: float = 100.0) -> str:
    """v79: «🎯 Maqsadga yetsa: +838.95$ (Lot 1 +359.55$ · Lot 2 +479.40$)»."""
    from app.engine.risk import lot_position_size, money_for_move, r_price
    d = str(getattr(signal, "direction", "") or "").upper()
    entry = float(getattr(signal, "entry", 0) or 0)
    sl = float(getattr(signal, "sl", 0) or 0)
    if entry <= 0 or sl <= 0 or d not in ("BUY", "SELL"):
        return ""
    qty, risk_all = lot_position_size(abs(entry - sl), lot, contract)
    if qty <= 0:
        return ""
    half_q, half_risk = qty / 2.0, risk_all / 2.0
    dist = abs(entry - sl)
    tp3 = float(getattr(signal, "tp3", 0) or 0) or float(getattr(signal, "tp2", 0) or 0) \
        or float(getattr(signal, "tp1", 0) or 0)
    t1 = tp3 or r_price(d, entry, sl, 3)
    t2 = r_price(d, entry, sl, 4)
    p1 = money_for_move(d, entry, t1, half_q) if t1 > 0 else dist * half_q * 3.0
    p2 = money_for_move(d, entry, t2, half_q)
    p2m = money_for_move(d, entry, r_price(d, entry, sl, 5), half_q)
    total = p1 + p2
    if total <= 0:
        return ""
    r_avg = (total / risk_all) if risk_all > 0 else 0.0
    tot_m = total + (p2m - p2)
    return (f"\U0001F3AF <b>Maqsadga yetsa: +{total:,.2f}$</b> "
            f"(Lot 1 +{p1:,.2f}$ \u00B7 Lot 2 +{p2:,.2f}$ \u00B7 "
            f"risk {half_risk * 2:,.2f}$ \u00B7 o'rtacha +{r_avg:,.2f}R)\n"
            f"\U0001F680 Momentum bo'lsa (Lot 2 +5R): <b>+{tot_m:,.2f}$</b>")


def lot_profit_text(pos) -> str:
    """v79: bitta LOT uchun foyda — hozirgi hajm bo'yicha (qolgan lot bilan).

    «maqsad 4,345.00 (+3R) · foyda +359.55$»
    """
    from app.engine.risk import lot_target_price, lot_target_r, money_for_move
    d = str(getattr(pos, "direction", "") or "BUY").upper()
    entry = float(getattr(pos, "entry", 0) or 0)
    qty = float(getattr(pos, "qty_remaining", 0) or getattr(pos, "qty_total", 0) or 0)
    target = float(getattr(pos, "tp3", 0) or getattr(pos, "tp2", 0) or 0)
    _r = lot_target_r(getattr(pos, "stage", 0))
    _tp = lot_target_price(pos)
    if _tp > 0:
        target = _tp                      # v82: maqsad R bo'yicha (Lot1 +3R, Lot2 +5R)
    if entry <= 0 or qty <= 0 or target <= 0:
        return ""
    money = money_for_move(d, entry, target, qty)
    return (f"maqsad {fmt_price(target)} (+{_r:.0f}R) \u00B7 "
            f"\U0001F7E2 foyda {money:+,.2f}$")


def lot_money_text(pos) -> str:
    """v68: HAJM va shu hajmdagi pul — «0.50 lot · SL gacha 165.50$».

    Terminaldagi kabi: 1 lot = 100 oz, pul = narx farqi x hajm.
    (v62 talabi ham saqlanadi: lot necha dollarlik ekani ko'rinadi.)
    """
    qty = float(getattr(pos, "qty_total", 0) or 0)
    sym = str(getattr(pos, "symbol", "") or "").upper()
    risk = abs(float(getattr(pos, "risk_amount", 0) or 0))
    if qty <= 0:
        return "hajm —"
    lot = (qty / 100.0) if sym.startswith(("XAU", "GOLD")) else qty
    txt = f"{lot:,.2f} lot"
    if risk > 0:
        txt += f" · SL gacha {risk:,.2f}$"
    return txt


def lot_reason_text(reason: str | None, r: float | None = None) -> str:
    """Lot yopilish sababi. Himoya stopida FOYDA bilan yopilgan bo'lsa — aniq yozamiz."""
    raw = str(reason or "").strip().upper()
    txt = _LOT_REASON.get(raw, raw or "yopilgan")
    try:
        rr = float(r) if r is not None else None
    except (TypeError, ValueError):
        rr = None
    if raw in ("BE", "SL") and rr is not None and rr > 0.5:
        txt = f"himoya stopi (+{rr:.2f}R)"
    return txt


def _reason_text(signal: Signal) -> str:
    res = str(getattr(signal, "result", "") or "").upper()
    raw = str(getattr(signal, "close_reason", "") or "").strip()
    r_val = float(getattr(signal, "r_multiple", 0.0) or 0.0)
    if "1-QISM" in raw.upper() and "BREAKEVEN" in raw.upper():
        return "1-QISM +50 PIP OLINDI, 2-QISM BREAKEVEN (0.00$)"
    if "1-QISM" in raw.upper() and "TP" in raw.upper():
        return "1-QISM +50 PIP OLINDI, 2-QISM TO'LIQ TP GA YETDI"
    if res == "BREAKEVEN" or (raw.upper() in ("BE", "BREAKEVEN") and abs(r_val) <= 0.1) or (abs(r_val) < 0.05 and res not in ("WIN", "LOSS")):
        return "ZARARSIZGA SURILGAN STOP (BREAKEVEN 0.00$)"
    if raw:
        return _REASON_WORDS.get(raw.upper(), raw)
    st = str(getattr(signal, "status", "") or "").upper()
    st_map = {
        "SL_HIT": "SL", "TP1_HIT": "TP1", "TP2_HIT": "TP2",
        "TP3_HIT": "TP3", "TP4_HIT": "TP4", "TP5_HIT": "TP5",
        "EXPIRED": "VAQT TUGADI", "CANCELLED": "BEKOR",
    }
    return _REASON_WORDS.get(st_map.get(st, ""), "—")


def signal_risk_line(signal, *, balance: float | None = None,
                     risk_percent: float | None = None,
                     lot: float | None = None) -> str:
    """v86: HAJM qatori. `lot` berilsa — qo'lda tanlangan hajm ($ risk bilan).

    `risk_percent` esa eski usul (faqat zaxira uchun qoldirilgan).
    """
    try:
        from app.core.config import get_settings as _gs
        from app.engine import sizing as _sz
        st = _gs()
        _c = float(getattr(st, "contract_size", 100.0) or 100.0)
        if lot is None:
            from app.services import lot_settings as _LS3
            lot = _LS3.cached()          # v86: umumiy lot (hammasi uchun)
        if lot:
            return _sz.fixed_line(float(lot), float(signal.entry or 0),
                                  float(signal.sl or 0), float(balance or 0.0))
        _rp = risk_percent if risk_percent else getattr(st, "risk_percent", 0.5)
        return _sz.risk_line(float(balance or 0.0),
                             float(_rp or 0.5),
                             float(signal.entry or 0), float(signal.sl or 0),
                             contract=_c,
                             max_lot=float(getattr(st, "lot_size", 1.0) or 1.0))
    except Exception:  # noqa: BLE001
        return ""


def tps_of(signal: Signal) -> list[float]:
    """v109: signalning TP lari ro'yxati — tps_extra (≤6, v110) → tp1..tp3 (dedup)."""
    import json as _j
    out: list[float] = []
    try:
        raw = (getattr(signal, "tps_extra", "") or "").strip()
        if raw:
            for x in (_j.loads(raw) or []):
                try:
                    fx = float(x)
                    if fx > 0:
                        out.append(fx)
                except (TypeError, ValueError):
                    continue
    except Exception:  # noqa: BLE001
        out = []
    if not out:
        seen: set[float] = set()
        for v in (signal.tp1, signal.tp2, signal.tp3):
            try:
                fv = float(v or 0)
                if fv > 0 and fv not in seen:
                    seen.add(fv)
                    out.append(fv)
            except (TypeError, ValueError):
                continue
    return out


def _format_tp_card_line(signal: Signal, tp_val: float | None, bold_label: bool = True) -> str:
    """v131: Kanal aytgan TP bo'lsa '📡 (kanal TP)', bot hisoblagan bo'lsa '🤖 (bot hisobladi · 1:X)' chiqaradi.
    Shuningdek TP masofasini (+X pip · 2 lot) ko'rsatadi."""
    if not tp_val or float(tp_val or 0) <= 0:
        return "🎯 <b>TP:</b> aytilmagan (kanal bo'yicha)" if bold_label else "🎯 TP: <b>aytilmagan</b>"

    tp_val = float(tp_val)
    src = str(getattr(signal, "entry_tps_src", "") or "").upper()
    entry_val = float(getattr(signal, "entry", 0) or 0)
    sl_val = float(getattr(signal, "sl", 0) or 0)
    elo = float(getattr(signal, "entry_low", 0) or 0)
    ehi = float(getattr(signal, "entry_high", 0) or 0)
    ref_e = entry_val if entry_val > 0 else (((elo + ehi) / 2.0) if (elo > 0 and ehi > 0) else 0.0)

    if src == "CHANNEL":
        tag = " 📡 (kanal TP)"
    else:
        # v133: Haqiqiy R:R nisbatini aniq hisoblash (yolg'on 1:2.5 chiqmasin)
        if ref_e > 0 and sl_val > 0 and tp_val > 0:
            sl_dist = abs(ref_e - sl_val)
            tp_dist = abs(tp_val - ref_e)
            actual_rr = (tp_dist / sl_dist) if sl_dist > 0 else 1.0
            tag = f" 🤖 (bot hisobladi · 1:{actual_rr:.1f})"
        else:
            tag = " 🤖 (bot hisobladi)"

    pips_str = ""
    try:
        from app.engine.sizing import pip_size
        pip = float(pip_size(getattr(signal, "symbol", "XAUUSD")) or 0.1)
        if ref_e > 0 and tp_val > 0:
            diff_pips = abs(tp_val - ref_e) / pip
            pips_str = f" (+{round(diff_pips)} pip)"
    except Exception:
        pass

    if bold_label:
        return f"🎯 <b>TP:</b> {fmt_price(tp_val)}{pips_str}{tag}"
    else:
        return f"🎯 TP: <b>{fmt_price(tp_val)}</b>{pips_str}{tag}"


def _format_sl_card_line(signal: Signal, bold_label: bool = True) -> str:
    """v131: SL narxidan keyin risk masofasini (-X pip) ko'rsatadi."""
    sl_val = float(getattr(signal, "sl", 0) or 0)
    if sl_val <= 0:
        return "🛑 <b>SL:</b> aytilmagan" if bold_label else "🛑 SL: <b>aytilmagan</b>"

    pips_str = ""
    try:
        from app.engine.sizing import pip_size
        pip = float(pip_size(getattr(signal, "symbol", "XAUUSD")) or 0.1)
        entry_val = float(getattr(signal, "entry", 0) or 0)
        elo = float(getattr(signal, "entry_low", 0) or 0)
        ehi = float(getattr(signal, "entry_high", 0) or 0)
        ref_e = ((elo + ehi) / 2.0) if (elo > 0 and ehi > 0 and abs(ehi - elo) > 1e-4) else entry_val
        if ref_e > 0 and sl_val > 0:
            diff_pips = abs(ref_e - sl_val) / pip
            pips_str = f" (-{round(diff_pips)} pip)"
    except Exception:
        pass

    if bold_label:
        return f"🛑 <b>SL:</b> {fmt_price(sl_val)}{pips_str}"
    else:
        return f"🛑 SL: <b>{fmt_price(sl_val)}</b>{pips_str}"


def format_signal_short(signal: Signal, balance: float | None = None,
                        risk_percent: float | None = None,
                        lot: float | None = None) -> str:
    """v184: QISQA, TOZA signal kartasi — ortiqcha R xaritalarisiz va balanslarsiz.
    Faqat kirish, Stop Loss (kanal bo'yicha) va Lot1/Lot2 TP ko'rsatiladi."""
    is_buy = signal.direction == "BUY"
    emoji = "🟢" if is_buy else "🔴"
    pair = full_label(signal.symbol)
    no = f" №{signal.signal_no}" if signal.signal_no else ""
    _src_name = str(getattr(signal, "source_channel", "") or "").strip()
    _tag = f"📡 <b>Manba:</b> {_src_name[:35]}" if _src_name else ""

    lines = [f"{emoji} <b>{signal.direction} SIGNALI</b>{no} — <b>{pair}</b>"]
    if _tag:
        lines.append(_tag)

    _is_wait = str(getattr(signal, "entry_status", "") or "").upper() == "WAIT"
    _elo = float(getattr(signal, "entry_low", 0) or 0)
    _ehi = float(getattr(signal, "entry_high", 0) or 0)
    if _is_wait and _elo > 0 and _ehi > 0 and abs(_ehi - _elo) > 1e-4:
        lines.append(f"▶️ <b>Kirish:</b> {fmt_price(min(_elo, _ehi))} – {fmt_price(max(_elo, _ehi))} (Zonaga kirishi bilan)")
    else:
        lines.append(f"▶️ <b>Kirish:</b> {fmt_price(float(signal.entry or 0))}")

    _ent_val = float(signal.entry or 0)
    _sl_val = float(signal.sl or 0)
    _tp1_val = float(signal.tp1 or 0)
    _tp2_val = float(signal.tp2 or signal.tp3 or 0)

    from app.engine.sizing import pip_size as _PSZ_N
    _pip = float(_PSZ_N(signal.symbol) or 0.1)

    _sl_pips = abs(_ent_val - _sl_val) / _pip if (_pip > 0 and _ent_val > 0 and _sl_val > 0) else 0.0
    _tp1_pips = abs(_tp1_val - _ent_val) / _pip if (_pip > 0 and _ent_val > 0 and _tp1_val > 0) else 0.0
    _tp2_pips = abs(_tp2_val - _ent_val) / _pip if (_pip > 0 and _ent_val > 0 and _tp2_val > 0) else 0.0

    lines.append(f"🛑 <b>Stop Loss:</b> {fmt_price(_sl_val)} (-{_sl_pips:,.0f} pip · kanal bo'yicha)")
    if _tp1_val > 0:
        lines.append(f"🎯 <b>Lot 1 TP:</b> {fmt_price(_tp1_val)} (+{_tp1_pips:,.0f} pip)")
    if _tp2_val > 0:
        lines.append(f"🎯 <b>Lot 2 TP:</b> {fmt_price(_tp2_val)} (+{_tp2_pips:,.0f} pip)")

    try:
        from app.engine import entry as _ENT
        _ep = _ENT.plan_lines(signal)
        if _ep:
            lines += _ep[:2]
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines)



def format_signal_full(signal: Signal, balance: float | None = None,
                       risk_percent: float | None = None,
                       lot: float | None = None) -> str:
    """TO'LIQ signal tafsiloti — 'Nega bu signal?' bosilganda chiqadi.

    v82: manba bloki va hajm/risk tafsiloti SHU YERDA (qisqa kartada emas).
    """
    is_buy = signal.direction == "BUY"
    emoji = "🟢" if is_buy else "🔴"
    title = "SOTIB OLISH (BUY) SIGNALI" if is_buy else "SOTISH (SELL) SIGNALI"
    pair = full_label(signal.symbol)
    no = f"№{signal.signal_no}" if signal.signal_no else ""

    lines = [
        f"{emoji} <b>{title}</b>  {no}",
        "━━━━━━━━━━━━━━━━",
        f"💰 <b>{pair}</b>   ⏱ {signal.timeframe.upper()}",
        f"🕐 <b>Kirish vaqti:</b> {format_tashkent(signal.created_at)}",
    ]
    _sb_top = source_block(signal)      # v82: MANBA signal tafsilotidan TEPADA
    if _sb_top:
        lines += _sb_top
    lines += [
        "",
        "📍 <b>KIRISH (Entry):</b>",
        f"   <b>{fmt_price(signal.entry)}</b>",
        f"   (zona: {fmt_price(signal.entry_low)} – {fmt_price(signal.entry_high)})",
        "",
        format_r_map(signal.entry, signal.sl, signal.tp1, signal.tp2,
                       signal.tp3, direction=signal.direction,
                       src=signal.entry_tps_src),
        "",
        "━━━━━━━━━━━━━━━━",
        f"📊 Signal kuchi: <b>{signal.score:.1f} / 10</b>",
        f"🎯 G'alaba ehtimoli: <b>{signal.win_probability:.0f}%</b>",
        f"🔐 Ishonch darajasi: {signal.confidence:.0f}%",
        f"⚠️ Risk: {risk_label(signal.score)}",
        "",
        "📡 <b>Manba:</b>",
    ]
    lines.extend(f"   {l}" for l in strategy_vote_line(signal))

    lines += [
        "",
        f"📈 Bozor rejimi: {signal.regime or '—'}",
        f"🔗 Yuqori TF mosligi: {signal.mtf_alignment}",
    ]

    if signal.explanation:
        lines += ["", "🧠 <b>Nega bu signal?</b>", signal.explanation]

    # v86: HAJM — foydalanuvchi o'zi tanlagan lot (risk foizi YO'Q)
    try:
        from app.core.config import get_settings as _gs2
        from app.engine import sizing as _sz2
        from app.services import lot_settings as _LS2
        _st2 = _gs2()
        _ctr = float(getattr(_st2, "contract_size", 100.0) or 100.0)
        _bal2 = float(balance or 0.0)
        _dist2 = abs(float(signal.entry or 0) - float(signal.sl or 0))
        _per = float(lot) if lot else _LS2.cached()   # v86: umumiy lot
        _s2 = _sz2.size_fixed(_per, _dist2, contract=_ctr)
        _rmoney2 = float(_s2["risk_money"])
        lines += [
            "", "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501",
            "\U0001F4E6 <b>HAJM (siz tanlagan lot)</b>",
            f"   Lot 1 = <b>{_s2['half_lot']:,.2f}</b> \u00b7 "
            f"Lot 2 = <b>{_s2['half_lot']:,.2f}</b> "
            f"(jami {_s2['lot']:,.2f} lot \u00b7 1 lot = {_ctr:,.0f} oz)",
            f"   🛑 SL urilsa: <b>−{_rmoney2:,.2f}$</b> (ikkala lot jami)",
            f"   Lot1 +3R da, Lot2 +4R/+5R da yopiladi \u00b7 stop {fmt_price(signal.sl)}",
        ]
        lines += lots_entry_lines(signal, lot=float(_s2["lot"]), contract=_ctr)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[NOTIFY] to'liq karta lotlari: %s", exc)

    # v84: KIRISH REJASI — qanday aniqlandi, kutish muddati, manba
    try:
        from app.engine import entry as _E4
        _st = _E4.state_of(signal)
        if _st != "NONE":
            _mode = str(getattr(signal, "entry_mode", "") or "")
            _src = ("kanal aytgan zona (bot hisoblamadi)" if _mode == "SIGNAL"
                    else ("bot bozor holatidan hisobladi" if _mode == "COMPUTED"
                          else "kirish rejimi o'chiq (darhol bozordan)"))
            lines += [
                "", "\u2501" * 16,
                "\U0001F3AF <b>KIRISH REJASI (v84)</b>",
                f"   Manba: <b>{_src}</b>",
                f"   Zona: <b>{fmt_price(signal.entry_low)} \u2013 "
                f"{fmt_price(signal.entry_high)}</b> \u00B7 holat: <b>{_st}</b>",
            ]
            if getattr(signal, "entry_note", ""):
                lines.append(f"   \U0001F9E0 {signal.entry_note}")
            if _st == "WAIT" and getattr(signal, "entry_expires_at", None):
                lines.append(f"   \u23F0 Muddat: {format_tashkent(signal.entry_expires_at)} "
                             f"(Toshkent) \u00B7 qoldi "
                             f"{_E4.minutes_left(signal.entry_expires_at)} daqiqa")
            if getattr(signal, "entry_skip", ""):
                lines.append(f"   \u2757\uFE0F {signal.entry_skip}")
            lines.append("   <i>Narx zonaga kelmasa savdo OCHILMAYDI \u2014 narx "
                         "orqasidan quvish yo'q, SL esa har doim qoladi.</i>")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[NOTIFY] kirish rejasi bloki: %s", exc)

    lines += [
        "",
        "━━━━━━━━━━━━━━━━",
        "⚠️ Signal faqat <b>tahliliy maqsadda</b>. Moliyaviy tavsiya emas.",
    ]
    return "\n".join(lines)


def format_signal(signal: Signal) -> str:
    """Eski chaqiruvlar uchun — to'liq format."""
    return format_signal_full(signal)


def format_result_short(signal: Signal, paper_rows: list | None = None,
                        exness_deals: list | None = None, is_exness: bool = False,
                        exness_bal: float = 0.0) -> str:
    """v184/v208: QISQA, TOZA natija kartasi — dinamik TP pips va real Exness MT5 integratsiyasi bilan."""
    won = (signal.result == "WIN")
    be = (signal.result == "BREAKEVEN")
    icon = "✅" if won else ("🔵" if be else "❌")
    word = "YUTDI" if won else ("ZARARSIZ YOPILDI" if be else "YUTQAZDI")
    pair = full_label(signal.symbol)
    no = f"№{signal.signal_no}" if signal.signal_no else "№-"
    d = signal.direction or ""

    from app.engine.sizing import pip_size as _PSZ_R
    from app.services import lot_settings as _LS_R
    _pip = float(_PSZ_R(signal.symbol) or 0.1)
    _cfg = _LS_R.cached_parts_config()
    p1_pips = float(_cfg.get("p1_pips", 30.0) or 30.0)
    p2_pips = float(_cfg.get("p2_pips", 50.0) or 50.0)

    _ent = float(signal.entry or 0.0)
    _sl = float(signal.sl or 0.0)
    _sl_pips = abs(_ent - _sl) / _pip if (_pip > 0 and _ent > 0 and _sl > 0) else 0.0

    lines = [
        f"{icon} <b>SIGNAL {no} — {word}</b>",
        "━━━━━━━━━━━━━━━━",
        f"💰 <b>{pair}</b>  •  ⏱ {str(signal.timeframe or '').upper()}  •  {'🟢 BUY' if d == 'BUY' else '🔴 SELL'}",
    ]

    real_pnl = None
    deal_pips: list[float] = []
    if is_exness and exness_deals:
        real_pnl = round(sum(float(x.get("profit") or 0.0) for x in exness_deals), 2)
        _is_buy = (str(signal.direction or "BUY").upper() == "BUY")
        for d in exness_deals[:2]:
            op = float(d.get("open_price") or d.get("price_position") or signal.entry or 0.0)
            cp = float(d.get("close_price") or d.get("price") or 0.0)
            prof = float(d.get("profit") or 0.0)
            lot = float(d.get("lot") or d.get("volume") or 0.01)
            if op > 0 and cp > 0 and _pip > 0:
                p_diff = (cp - op) if _is_buy else (op - cp)
                deal_pips.append(round(p_diff / _pip, 1))
            elif lot > 0 and _pip > 0:
                deal_pips.append(round(prof / (lot * 10.0), 1))
            else:
                deal_pips.append(0.0)

    tot_pips = sum(deal_pips) if deal_pips else 0.0

    if won:
        if deal_pips:
            p_details = ", ".join(f"Lot {i}: {p:+,.0f}p" for i, p in enumerate(deal_pips, 1))
            lines.append(f"🎯 <b>Natija:</b> {tot_pips:+,.0f} pip ({p_details})")
        else:
            _tot_tp = p1_pips + p2_pips
            lines.append(f"🎯 <b>Natija:</b> +{_tot_tp:,.0f} pip (Lot 1: +{p1_pips:,.0f}p, Lot 2: +{p2_pips:,.0f}p)")
        if real_pnl is not None:
            lines.append("────────────────")
            lines.append("🧾 <b>Real Exness MT5 kvitansiyasi:</b>")
            for idx, d in enumerate(exness_deals[:2], 1):
                p_val = float(d.get("profit") or 0.0)
                vol = float(d.get("volume") or d.get("lot") or 0.01)
                op = float(d.get("open_price") or d.get("price_position") or signal.entry or 0.0)
                cp = float(d.get("close_price") or d.get("price") or 0.0)
                tkt = d.get("ticket") or d.get("position_id") or ""
                tkt_str = f"#{tkt} " if tkt else ""
                px_flow = f"({op:,.2f} ➔ {cp:,.2f})" if (op > 0 and cp > 0) else ""
                lines.append(f"   • Lot {idx} [{tkt_str}{vol} lot]: <b>{p_val:+,.2f}$</b> {px_flow}".rstrip())
            lines.append(f"💵 <b>Jami sof foyda:</b> <b>{real_pnl:+,.2f}$</b>")
            if exness_bal and float(exness_bal) > 0:
                lines.append(f"💳 <b>Exness balansi:</b> <b>{float(exness_bal):,.2f}$</b>")
    elif be:
        if deal_pips:
            p_details = ", ".join(f"Lot {i}: {p:+,.0f}p" for i, p in enumerate(deal_pips, 1))
            lines.append(f"🔵 <b>Natija:</b> {tot_pips:+,.0f} pip ({p_details})")
        else:
            lines.append(f"🔵 <b>Natija:</b> +{p1_pips:,.0f} pip (Lot 1: +{p1_pips:,.0f}p, Lot 2: 0p BE)")
        if real_pnl is not None:
            lines.append("────────────────")
            lines.append("🧾 <b>Real Exness MT5 kvitansiyasi:</b>")
            for idx, d in enumerate(exness_deals[:2], 1):
                p_val = float(d.get("profit") or 0.0)
                vol = float(d.get("volume") or d.get("lot") or 0.01)
                op = float(d.get("open_price") or d.get("price_position") or signal.entry or 0.0)
                cp = float(d.get("close_price") or d.get("price") or 0.0)
                tkt = d.get("ticket") or d.get("position_id") or ""
                tkt_str = f"#{tkt} " if tkt else ""
                px_flow = f"({op:,.2f} ➔ {cp:,.2f})" if (op > 0 and cp > 0) else ""
                lines.append(f"   • Lot {idx} [{tkt_str}{vol} lot]: <b>{p_val:+,.2f}$</b> {px_flow}".rstrip())
            lines.append(f"💵 <b>Jami sof natija:</b> <b>{real_pnl:+,.2f}$</b>")
            if exness_bal and float(exness_bal) > 0:
                lines.append(f"💳 <b>Exness balansi:</b> <b>{float(exness_bal):,.2f}$</b>")
    else:
        # v223: Sababni haqiqiy holatga qarab aniqlash (soxta Kanal stopi emas!)
        _cp = float(signal.close_price or 0.0)
        _sl_p = float(signal.sl or 0.0)
        _is_buy = str(signal.direction or "BUY").upper() == "BUY"
        _hit_channel_sl = (_cp <= _sl_p + 0.3) if _is_buy else (_cp >= _sl_p - 0.3) if (_cp > 0 and _sl_p > 0) else False

        if _hit_channel_sl:
            lines.append("📌 <b>Sabab:</b> STOP LOSS (Kanal stopi)")
        elif any(abs(p) > 10.0 for p in deal_pips) and not _hit_channel_sl:
            lines.append("📌 <b>Sabab:</b> Qo'lda / Bozor narxida yopildi (Stopgacha bormadi)")
        elif any(abs(p) <= 5.0 for p in deal_pips):
            lines.append("📌 <b>Sabab:</b> STOP LOSS (Breakeven / Kirish narxida)")
        else:
            lines.append("📌 <b>Sabab:</b> Qo'lda / Bozor narxida yopildi (Stopgacha bormadi)")

        if deal_pips:
            p_details = ", ".join(f"Lot {i}: {p:+,.0f}p" for i, p in enumerate(deal_pips, 1))
            lines.append(f"🛑 <b>Natija:</b> {tot_pips:+,.0f} pip ({p_details})")
        else:
            _tot_sl = _sl_pips * 2.0
            lines.append(f"🛑 <b>Natija:</b> -{_tot_sl:,.0f} pip (Lot 1: -{_sl_pips:,.0f}p, Lot 2: -{_sl_pips:,.0f}p)")

        if real_pnl is None and is_exness and _sl_pips > 0:
            real_pnl = -round(_sl_pips * _pip * 2.0, 2)
        if real_pnl is not None:
            lines.append("────────────────")
            if exness_deals and len(exness_deals) >= 1:
                lines.append("🧾 <b>Real Exness MT5 kvitansiyasi:</b>")
                for idx, d in enumerate(exness_deals[:2], 1):
                    p_val = float(d.get("profit") or 0.0)
                    vol = float(d.get("volume") or d.get("lot") or 0.01)
                    op = float(d.get("open_price") or d.get("price_position") or signal.entry or 0.0)
                    cp = float(d.get("close_price") or d.get("price") or 0.0)
                    tkt = d.get("ticket") or d.get("position_id") or ""
                    tkt_str = f"#{tkt} " if tkt else ""
                    px_flow = f"({op:,.2f} ➔ {cp:,.2f})" if (op > 0 and cp > 0) else ""
                    lines.append(f"   • Lot {idx} [{tkt_str}{vol} lot]: <b>{p_val:+,.2f}$</b> {px_flow}".rstrip())
            lines.append(f"💵 <b>Real Exness zarari:</b> <b>{real_pnl:+,.2f}$</b>")
            if exness_bal and float(exness_bal) > 0:
                lines.append(f"💳 <b>Exness balansi:</b> <b>{float(exness_bal):,.2f}$</b>")

    if is_exness:
        lines.append("⚡️ <i>Real Exness MT5 savdosi bo'yicha hisoblandi.</i>")
    else:
        lines.append("<i>Batafsil hisobot va balansni /broker yoki /hisobot menyusidan ko'rishingiz mumkin.</i>")
    return "\n".join(lines)


def format_result(signal: Signal, paper_rows: list | None = None,
                  exness_deals: list | None = None, is_exness: bool = False) -> str:
    """v208: Keng natija — dinamik TP pips va real Exness MT5 kvitansiyasi bilan."""
    from app.engine.sizing import pip_size as _PSZ_R
    from app.services import lot_settings as _LS_R
    _cfg = _LS_R.cached_parts_config()
    p1_pips = float(_cfg.get("p1_pips", 30.0) or 30.0)
    p2_pips = float(_cfg.get("p2_pips", 50.0) or 50.0)
    pip = float(_PSZ_R(signal.symbol) or 0.1)

    won = (signal.result == "WIN")
    be = signal.result == "BREAKEVEN"
    icon = "✅" if won else ("🔵" if be else "❌")
    word = "YUTDI" if won else ("ZARARSIZ YOPILDI" if be else "YUTQAZDI")
    pair = full_label(signal.symbol)
    no = f"№{signal.signal_no}" if signal.signal_no else "№-"
    d = (signal.direction or "BUY").upper()
    buy = (d == "BUY")

    entry = float(signal.entry or 0)
    sl = float(signal.sl or 0)
    close = float(signal.close_price) if signal.close_price else entry

    # Dinamik TP narxlari
    tp1_price = round(entry + p1_pips * pip if buy else entry - p1_pips * pip, 2 if entry > 500 else 5)
    tp2_price = round(entry + p2_pips * pip if buy else entry - p2_pips * pip, 2 if entry > 500 else 5)

    story: list[str] = []
    lot_lines: list[str] = []
    jami_lines: list[str] = []

    # Real Exness deallari mavjud bo'lsa
    if is_exness and exness_deals:
        tot_prof = sum(float(x.get("profit") or 0.0) for x in exness_deals)
        for i, deal in enumerate(exness_deals, 1):
            d_prof = float(deal.get("profit") or 0.0)
            d_lot = float(deal.get("lot") or 0.01)
            d_px = float(deal.get("close_price") or deal.get("price") or 0.0)
            emo = "🟢" if d_prof > 0.01 else ("🔴" if d_prof < -0.01 else "⚪️")
            px_txt = f" @ {d_px:.2f}" if d_px > 0 else ""
            lot_lines.append(f"   {emo} <b>Lot {i}:</b> {d_lot} lot{px_txt} -> <b>{d_prof:+,.2f}$</b>")

        if won:
            story.append(f"Lot 1 <b>+{p1_pips:,.0f} pip</b> (TP1) da to'liq foyda bilan yopildi.")
            story.append(f"Lot 2 <b>+{p2_pips:,.0f} pip</b> (TP2) marrasiga yetib yopildi.")
        elif be:
            story.append(f"Lot 1 <b>+{p1_pips:,.0f} pip</b> da foyda olindi.")
            story.append(f"Lot 2 Breakeven (kirish narxida) zararsiz yopildi.")
        else:
            _cp = float(signal.close_price or 0.0)
            _sl_p = float(signal.sl or 0.0)
            _hit_sl = (_cp <= _sl_p + 0.3) if buy else (_cp >= _sl_p - 0.3) if (_cp > 0 and _sl_p > 0) else False
            if _hit_sl:
                story.append("Narx kanal Stop Loss darajasiga tegdi va bitim yopildi.")
            else:
                story.append("Bitim bozor narxida / qo'lda yopildi (kanal stopiga bormadi).")

        natija_icon = "🟢 FOYDA" if tot_prof > 0.05 else ("🔵 ZARARSIZ" if abs(tot_prof) <= 0.05 else "🔴 ZARAR")
        jami_lines.append(f"🏷 Holat: <b>{natija_icon}</b>")
        jami_lines.append(f"📦 Exness lotlari: <b>{len(exness_deals)} ta</b>")
        jami_lines.append(f"💵 <b>Jami sof pul:</b> <b>{tot_prof:+,.2f}$</b>")
    elif paper_rows:
        # Paper lotlar bo'lsa
        cash = 0.0
        rows_sorted = sorted(paper_rows, key=lambda q: int(getattr(q, "stage", 0) or 0))
        for i, pos in enumerate(rows_sorted, 1):
            pnl_p = float(getattr(pos, "realized_pnl", 0) or 0)
            cash += pnl_p
            runner = int(getattr(pos, "stage", 0) or 0) >= 10
            nom = f"Lot 2 (+{p2_pips:,.0f} pip)" if runner else f"Lot 1 (+{p1_pips:,.0f} pip)"
            lot_lines.append(f"   📦 {nom}: <b>{pnl_p:+,.2f}$</b> ({getattr(pos, 'close_reason', '') or 'yopildi'})")

        if won:
            story.append(f"Ikkala lot ham Take Profit darajalarida yopildi (+{p1_pips:,.0f} pip / +{p2_pips:,.0f} pip).")
        elif be:
            story.append("Lot 1 da foyda olindi, Lot 2 zararsiz (0.00$) yopildi.")
        else:
            story.append("Stop Loss darajasiga urildi.")

        natija_icon = "🟢 FOYDA" if cash > 0.05 else ("🔵 ZARARSIZ" if abs(cash) <= 0.05 else "🔴 ZARAR")
        jami_lines.append(f"🏷 Holat: <b>{natija_icon}</b>")
        jami_lines.append(f"💵 <b>Jami pul:</b> <b>{cash:+,.2f}$</b>")
    else:
        lot_lines.append(f"   📦 Lot 1: +{p1_pips:,.0f} pip")
        lot_lines.append(f"   📦 Lot 2: +{p2_pips:,.0f} pip")
        story.append("Signal belgilangan TP/SL qoidasi bo'yicha yakunlandi.")
        jami_lines.append(f"🏷 Holat: <b>{'🟢 FOYDA' if won else ('🔵 ZARARSIZ' if be else '🔴 ZARAR')}</b>")

    lines = [
        f"{icon} <b>SIGNAL {no} — {word}</b>",
        "━━━━━━━━━━━━━━━━",
        f"💰 <b>{pair}</b>  •  ⏱ {str(signal.timeframe or '').upper()}  •  {'🟢 BUY' if buy else '🔴 SELL'}",
        f"🕐 Berilgan: {format_tashkent(signal.created_at)}",
        f"🏁 Yopilgan: {format_tashkent(signal.closed_at) if getattr(signal, 'closed_at', None) else '—'}",
        f"⏳ Davomiylik: {_duration_text(getattr(signal, 'created_at', None), getattr(signal, 'closed_at', None))}",
        f"📌 Sabab: <b>{_reason_text(signal)}</b>",
        _source_line(signal),
        "━━━━━━━━━━━━━━━━",
        "📖 <b>QANDAY BO‘LDI</b>",
        *[f"   {s}" for s in story],
        "━━━━━━━━━━━━━━━━",
        "📦 <b>LOTLAR NATIJASI</b>:",
        *lot_lines,
        "━━━━━━━━━━━━━━━━",
        "📐 <b>SAVDO VA TP DARAJALARI</b>",
        f"   🛑 STOP LOSS: <b>{fmt_price(sl)}</b> (Kanal signali)",
        f"   📍 KIRISH: <b>{fmt_price(entry)}</b>",
        f"   {'✅' if won or (be) else '➖'} LOT 1 TP (+{p1_pips:,.0f} pip): <b>{fmt_price(tp1_price)}</b>",
        f"   {'✅' if won else '➖'} LOT 2 TP (+{p2_pips:,.0f} pip): <b>{fmt_price(tp2_price)}</b>",
        f"   {'🛡' if be else '➖'} LOT 2 BREAKEVEN: <b>{fmt_price(entry)}</b> (Zararsiz)",
        "━━━━━━━━━━━━━━━━",
        "💵 <b>JAMI NATIJA</b>",
        *jami_lines,
        f"📥 Kirish: <b>{fmt_price(entry)}</b>   🏁 Chiqish: <b>{fmt_price(close)}</b>\n━━━━━━━━━━━━━━━━",
        "⚡️ <b>Real Exness MT5 savdosi — kvitansiya tasdiqlangan.</b>" if is_exness else "<i>Paper (virtual) natija — moliyaviy tavsiya emas.</i>",
    ]
    return "\n".join(lines)


def format_signal_simple(signal: Signal) -> str:
    """v207: ODDIY karta — yo'nalish №, juftlik, kirish, SL, Lot 1 TP va Lot 2 TP."""
    d = (signal.direction or "").upper()
    icon = "\U0001F7E2" if d == "BUY" else "\U0001F534"
    try:
        sym = pair_display(signal.symbol)
    except Exception:  # noqa: BLE001
        sym = str(signal.symbol or "—")
    no = f" \u2116{signal.signal_no}" if getattr(signal, "signal_no", None) else ""
    lines = [
        f"{icon} <b>{d} SIGNALI</b>{no} \u2014 <b>{sym}</b>",
        "",
    ]
    _is_wait = str(getattr(signal, "entry_status", "") or "").upper() == "WAIT"
    _elo = float(getattr(signal, "entry_low", 0) or 0)
    _ehi = float(getattr(signal, "entry_high", 0) or 0)
    if _is_wait and _elo > 0 and _ehi > 0 and abs(_ehi - _elo) > 1e-4:
        lines.append(f"\U0001F4B5 Kirish: <b>{fmt_price(min(_elo, _ehi))} \u2013 {fmt_price(max(_elo, _ehi))} (Zonaga kirishi bilan)</b>")
    else:
        lines.append(f"\U0001F4B5 Kirish: <b>{fmt_price(float(signal.entry or 0.0))}</b>")

    _ent_val = float(signal.entry or 0)
    _sl_val = float(signal.sl or 0)
    _tp1_val = float(signal.tp1 or 0)
    _tp2_val = float(signal.tp2 or signal.tp3 or 0)
    if _tp2_val <= 0 and _tp1_val > 0:
        _all_tps = [float(x) for x in tps_of(signal) if float(x or 0) > 0]
        if len(_all_tps) > 1:
            _tp2_val = _all_tps[1]

    from app.engine.sizing import pip_size as _PSZ_S
    _pip = float(_PSZ_S(signal.symbol) or 0.1)

    _sl_pips = abs(_ent_val - _sl_val) / _pip if (_pip > 0 and _ent_val > 0 and _sl_val > 0) else 0.0
    _tp1_pips = abs(_tp1_val - _ent_val) / _pip if (_pip > 0 and _ent_val > 0 and _tp1_val > 0) else 0.0
    _tp2_pips = abs(_tp2_val - _ent_val) / _pip if (_pip > 0 and _ent_val > 0 and _tp2_val > 0) else 0.0

    lines.append(f"🛑 SL: <b>{fmt_price(_sl_val)}</b> (-{_sl_pips:,.0f} pip)")
    if _tp1_val > 0:
        lines.append(f"🎯 Lot 1 TP: <b>{fmt_price(_tp1_val)}</b> (+{_tp1_pips:,.0f} pip)")
    if _tp2_val > 0:
        lines.append(f"🎯 Lot 2 TP: <b>{fmt_price(_tp2_val)}</b> (+{_tp2_pips:,.0f} pip)")

    return "\n".join(lines)


def signal_pips_pair(signal: Signal) -> tuple[float | None, float | None, bool | None]:
    """v128 (X5): IKKALA pips ko'rinishi alohida:
      1) pips_move  — TP-harakat (1 lot o'lchovi): kirishdan chiqishgacha
         narx yurgan masofa. Kanal statistikasi BUNI ko'rsatadi.
      2) pips_netto — JAMI (v120 regli): 2 ta lot netting yig'indisi
         (2 * o'rtacha). Bizning 2-lot tizim netto foydasi shu.
    close_price = avg_exit bo'lgan uchun ikkalasi bir o'lchovdan hisoblanadi."""
    try:
        close = signal.close_price
        entry = float(signal.entry or 0.0)
        if close is None or entry <= 0:
            return None, None, None
        from app.engine.sizing import pip_size
        pip = float(pip_size(signal.symbol) or 0.1)
        d = 1.0 if (signal.direction or "").upper() == "BUY" else -1.0
        pips_avg = (float(close) - entry) / pip * d
        return round(pips_avg, 1), round(pips_avg * 2.0, 1), bool(pips_avg > 0)
    except Exception:  # noqa: BLE001
        return None, None, None


def signal_pips(signal: Signal) -> tuple[float | None, bool | None]:
    """v120: JAMI (summanachij) foyda — ikkala lotning pip yig'indisi.

    Eskidan ortacha pip (Lot1+Lot2)/2 qaytarilgan edi; hozir tizim signallarni
    2 lotga bo'lgani uchun JAMI qaytaramiz: o'rtacha * 2.
    close_price = avg_exit (har ikki lotning o'rtacha chiqish narxi) bo'lgani
    uchun to'g'ridan-to'g'ri 2 ga ko'paytiramiz.
    (v128: hisob signal_pips_pair da — TP-harakat 1-lot va JAMI 2-lot alohida.)"""
    _mv, netto, win = signal_pips_pair(signal)
    return netto, win


def format_result_simple(signal: Signal, pips: float | None = None) -> str:
    """v98: ODDIY natija kartasi (userlar uchun)."""
    d = (signal.direction or "").upper()
    icon = "\U0001F7E2" if d == "BUY" else "\U0001F534"
    try:
        sym = pair_display(signal.symbol)
    except Exception:  # noqa: BLE001
        sym = str(signal.symbol or "—")
    tf = str(signal.timeframe or "").strip() or "\u2014"
    _move = None
    try:
        _mv, _nt, _wn = signal_pips_pair(signal)
        _move = _mv
    except Exception:  # noqa: BLE001
        _move = None
    if pips is None:
        pips, _win = signal_pips(signal)
    lines = [
        f"\U0001F4CC <b>NATIJA</b> \u2014 {icon} <b>{d}</b> \u00b7 <b>{sym}</b> \u00b7 {tf}",
        f"\U0001F4B5 Kirish: {fmt_price(float(signal.entry or 0.0))}"
        + (f"  \u2192 Yopilish: {fmt_price(float(signal.close_price))}"
           if signal.close_price else ""),
    ]
    try:
        close = float(signal.close_price or 0.0)
        if close > 0:
            hits = []
            for i, tp in enumerate((signal.tp1, signal.tp2, signal.tp3), 1):
                if not tp:
                    continue
                hit = (close >= float(tp)) if d == "BUY" else (close <= float(tp))
                mark = "\u2705" if hit else "\u274C"
                hits.append(f"TP{i} {mark}")
            if hits:
                lines.append("\U0001F3AF " + " \u00b7 ".join(hits))
    except Exception:  # noqa: BLE001
        pass
    if pips is not None:
        mark = "\U0001F4B0" if pips >= 0 else "\U0001F4C9"
        lines.append(f"{mark} Jami foyda — netto (2 lot): <b>{pips:+,.1f} pip</b>")
    return "\n".join(lines)


_global_bot: Bot | None = None


def get_bot() -> Bot | None:
    """v168: Global Bot instansiyasini olish (hujjat, fayl va bildirishnomalar uchun)."""
    global _global_bot
    if _global_bot is not None:
        return _global_bot
    try:
        settings = get_settings()
        if settings.bot_token:
            from aiogram.client.default import DefaultBotProperties
            _global_bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
            return _global_bot
    except Exception:  # noqa: BLE001
        pass
    return None


class TelegramNotifier:
    def __init__(self, bot: Bot | None = None) -> None:
        global _global_bot
        self._bot = bot
        if bot is not None:
            _global_bot = bot
        self._settings = get_settings()
        self._recent_sent: dict[str, float] = {}
        self._sent_result_signals: set[int] = set()

    @property
    def bot(self):
        """v5: persist/send_document uchun bot obyekti (ilgari yo'q edi)."""
        return self._bot

    def bind_bot(self, bot: Bot) -> None:
        global _global_bot
        self._bot = bot
        _global_bot = bot

    def _is_duplicate(self, chat_id: int | str, text: str, ttl_sec: float = 6.0) -> bool:
        """v131: Oxirgi ttl_sec soniya ichida bir xil matn shu chatga ketgan bo'lsa bloklaydi."""
        import hashlib
        import time
        now = time.time()
        if len(self._recent_sent) > 500:
            self._recent_sent = {k: v for k, v in self._recent_sent.items() if (now - v) < 60.0}
        norm = " ".join((text or "").strip().split())
        h = hashlib.md5(norm.encode("utf-8", errors="ignore")).hexdigest()
        key = f"{chat_id}:{h}"
        last = self._recent_sent.get(key)
        if last is not None and (now - last) < ttl_sec:
            return True
        self._recent_sent[key] = now
        return False

    # ---------- Qabul qiluvchilar ----------
    async def _recipients(self) -> list[int]:
        """v95: FAQAT signal ro'yxatidagi ID lar + admin.
        (user qoidasi: ID si ro'yxatda yo'q odamga signal KETMAYDI.)"""
        ids: list[int] = []
        try:
            from app.services import access as _ACC
            async with _session() as session:
                wl = await _ACC.active_ids(session)   # v96: kvota/muddat bilan
            ids = [int(x) for x in wl]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NOTIFY] access ro'yxati: %s", exc)
        for aid in self._settings.admin_id_list or []:
            if aid not in ids:
                ids.append(aid)
        return ids

    async def _send(self, text: str, chat_ids: list[int] | None = None,
                    photo: bytes | None = None, caption: str | None = None,
                    reply_markup: InlineKeyboardMarkup | None = None) -> None:
        if self._bot is None:
            logger.warning("Bot yo'q — xabar yuborilmadi: %.60s", text[:60])
            return
        raw_targets = chat_ids if chat_ids is not None else await self._recipients()
        # v131 (HIMOYA): bitta ro'yxatda bir xil chat_id takrorlanmasligi shart
        targets: list[int] = []
        for c in raw_targets:
            try:
                cid = int(c)
                if cid not in targets:
                    targets.append(cid)
            except (TypeError, ValueError):
                continue

        for chat_id in targets:
            # v131 (HIMOYA): oxirgi 6 soniya ichidagi bir xil dublikat xabarni bloklash
            msg_check = caption if photo is not None else text
            if self._is_duplicate(chat_id, msg_check):
                logger.warning("[NOTIFY] Takroriy (dublikat) xabar bloklandi [chat=%s]: %.50s",
                               chat_id, (msg_check or "")[:50])
                continue
            try:
                if photo is not None:
                    await self._bot.send_photo(
                        chat_id,
                        BufferedInputFile(photo, filename="signal.png"),
                        caption=caption or text[:1000],
                        parse_mode=ParseMode.HTML,
                        reply_markup=reply_markup,
                    )
                else:
                    await self._bot.send_message(
                        chat_id, text, parse_mode=ParseMode.HTML,
                        reply_markup=reply_markup, disable_web_page_preview=True,
                    )
            except TelegramAPIError as exc:
                logger.error("Telegram yuborish xatosi %s: %s", chat_id, exc)
                try:
                    import re as _re
                    clean_text = _re.sub(r"<[^>]+>", "", text)
                    await self._bot.send_message(
                        chat_id, clean_text, parse_mode=None, reply_markup=reply_markup,
                        disable_web_page_preview=True,
                    )
                except Exception as exc2:  # noqa: BLE001
                    logger.error("Telegram qayta yuborish %s: %s", chat_id, exc2)

    # ---------- Signal ----------
    async def send_signal(self, signal: Signal, decision=None,
                          chart_png: bytes | None = None,
                          reply_markup: InlineKeyboardMarkup | None = None) -> None:
        """v98: uch xil yetkazish.

        * ADMIN — DOIM va hech qaysi signal qolmaydi, hozirgidek TO'LIQ karta;
        * ro'yxatdagi faol userlar — ODDIY karta (BUY/SELL, coin, TF, kirish,
          SL, TP1..TP5);
        * start bosgan, lekin ro'yxatda yo'q/limiti tugagan userlar — har 2
          kunda 1 BEPUL signal (TRIAL), hammasi bazada bir marta yozilgan.
        Rad etilgan signallar BU YERGA UMUMAN KELMAYDI (hech kimga bormaydi).
        """
        _bal = 0.0
        if reply_markup is None:
            from app.bot.keyboards import signal_card_kb
            is_wait = str(getattr(signal, "entry_status", "") or "").upper() == "WAIT"
            reply_markup = signal_card_kb(signal.id, waiting=is_wait, is_active=True)
        admins: list[int] = []
        for aid in self._settings.admin_id_list or []:
            try:
                aid = int(aid)
            except (TypeError, ValueError):
                continue
            if aid not in admins:
                admins.append(aid)
        wl: list[int] = []
        trial: list[int] = []
        try:
            from app.services import access as _ACC96
            from app.services import deliveries as _DLV
            async with _session() as session:
                _alive96 = set(int(x) for x in await _ACC96.active_ids(session))
                for uid in await crud.get_all_active_users(session):
                    uid = int(uid)
                    if uid not in _alive96:
                        continue
                    us = await crud.get_user_settings(session, uid)
                    is_ch = (signal.quality_mode or "").upper() == "CHANNEL"
                    if not is_ch:
                        if us and us.strong_only and signal.strength != "STRONG":
                            continue
                        if us and signal.direction == "BUY" and not us.notify_buy:
                            continue
                        if us and signal.direction == "SELL" and not us.notify_sell:
                            continue
                    if uid not in wl:
                        wl.append(uid)
                trial = [int(x) for x in await _DLV.eligible_trial(
                    session, exclude=_alive96 | set(admins))]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NOTIFY] v98 targetlar: %s", exc)

        # Admin kartasi uchun balans/lot — admin hisobidan
        _lot = None
        _ref = admins[0] if admins else (wl[0] if wl else None)
        if _ref is not None:
            try:
                from app.paper_trading.engine import PaperEngine
                from app.services import lot_settings as _LS
                async with _session() as s2:
                    acc = await PaperEngine().get_account(s2, _ref)
                    _bal = float(getattr(acc, "balance", 0) or 0)
                    _lot = await _LS.get(s2, _ref)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[NOTIFY] hisob/lot o'qilmadi: %s", exc)

        text_full = format_signal_short(signal, balance=_bal, lot=_lot)
        text_simple = format_signal_simple(signal)
        actual_wl = [u for u in wl if u not in admins]
        # 1) ADMIN — doim, to'liq karta (bitta ham signal qolmaydi)
        if admins:
            await self._send(text_full, admins, reply_markup=reply_markup)
        # 2) ro'yxatdagi faol userlar — oddiy karta
        if actual_wl:
            await self._send(text_simple, actual_wl)
        # 3) trial (har 2 kunda 1 bepul) — oddiy karta
        if trial:
            await self._send(text_simple, trial)
        if not (admins or actual_wl or trial):
            logger.error("[NOTIFY] recipients 0 — #%s yuborilmadi", signal.id)
            return
        # jurnal + kvota hisobi
        try:
            from app.services import access as _ACC96b
            from app.services import deliveries as _DLV2
            async with _session() as session:
                if actual_wl:
                    await _DLV2.log(session, actual_wl, int(signal.id), "FULL")
                if trial:
                    await _DLV2.log(session, trial, int(signal.id), "TRIAL")
                if actual_wl:
                    await _ACC96b.consume(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NOTIFY] jurnal/kvota: %s", exc)
        logger.info("[NOTIFY] signal #%s %s → admin:%d user:%d trial:%d",
                    signal.id, signal.symbol, len(admins), len(actual_wl), len(trial))

    async def send_result(self, signal: Signal, exness_deals: list | None = None) -> None:
        sig_id = int(getattr(signal, "id", 0) or 0)
        if sig_id and sig_id in self._sent_result_signals:
            logger.warning("[NOTIFY] Signal #%s natija kartasi allaqachon yuborilgan, dublikat bloklandi!", sig_id)
            return
        if sig_id:
            self._sent_result_signals.add(sig_id)

        from sqlalchemy import select
        from app.bot.keyboards import collapse_kb
        from app.database.models.paper import PaperPosition
        rows = []
        try:
            async with _session() as session:
                stmt = (
                    select(PaperPosition)
                    .where(PaperPosition.signal_id == signal.id)
                    .order_by(PaperPosition.id)
                )
                rows = list((await session.execute(stmt)).scalars().all())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NOTIFY] paper natija: %s", exc)
        # v128 FIX: xabar ADMIN ga yuboriladi, shuning uchun "Virtual hisob"
        # va karta raqamlari qat'iy ADMIN ning hisobi bo'yicha bo'lishi SHART!
        # Aks holda bazadagi boshqa birinchi qatorning 10,000$ balansi ko'rsatilib qolardi.
        admin_id_candidates = [int(a) for a in (self._settings.admin_id_list or []) if str(a).isdigit()]
        main_uid = admin_id_candidates[0] if admin_id_candidates else (rows[0].user_id if rows else None)
        own = [p for p in rows if p.user_id == main_uid] if rows else []
        if not own and rows:
            # Agar adminga alohida pozitsiya ochilmagan bo'lsa, mavjud birinchi pozitsiyadan foydalanamiz
            own = [p for p in rows if p.user_id == rows[0].user_id]

        # v174/v223: REAL EXNESS HISOBI INTEGRATSIYASI (Virtual hisob uzilgan!)
        _exness_active = False
        _exness_deals = list(exness_deals) if exness_deals else []
        _b_bal = 0.0
        _b_eq = 0.0
        _bcfg = None
        try:
            import asyncio
            from app.services import broker as _brk
            async with _session() as _s:
                _bcfg = await _brk.load_cfg(_s)
            if _bcfg and _brk.is_ready(_bcfg) and _brk.is_exness(_bcfg):
                _exness_active = True
                _b_bal = float(_bcfg.get("balance") or 0.0)
                _b_eq = float(_bcfg.get("equity") or _b_bal)
                from app.services.broker_exness_exec import _fresh_bridge
                _br = _fresh_bridge(_bcfg)
                if _br:
                    try:
                        _info = await asyncio.wait_for(_br.account_info(), timeout=4.0)
                        if _info and _info.get("balance") is not None and float(_info["balance"]) > 0:
                            _b_bal = float(_info["balance"])
                            _b_eq = float(_info.get("equity") or _b_bal)
                            async with _session() as _s2:
                                await _brk.report(
                                    _s2, _bcfg.get("token") or "",
                                    balance=_b_bal,
                                    equity=_b_eq,
                                    free_margin=float(_info.get("free_margin") or _b_bal),
                                    leverage=_info.get("leverage"),
                                )
                    except Exception as _e_inf:
                        logger.debug("[NOTIFY] live balance error: %s", _e_inf)

                    if not _exness_deals:
                        try:
                            _recent_deals = await asyncio.wait_for(_br.history_deals(limit=15), timeout=8.0) or []
                            sig_canon = str(signal.symbol or "").upper().replace("/", "").replace("_", "").replace("-", "")
                            for d in _recent_deals:
                                d_sym = str(d.get("symbol") or "").upper().replace("/", "").replace("_", "").replace("-", "")
                                d_entry = str(d.get("entry") or "").upper().strip()
                                if ("XAU" in sig_canon and "XAU" in d_sym) or (sig_canon and sig_canon in d_sym) or (d_sym and d_sym in sig_canon) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(sig_canon, d_sym):
                                    if d_entry in ("1", "OUT", "ENTRY_OUT") or float(d.get("profit") or 0.0) != 0.0:
                                        _exness_deals.append(d)
                            if _exness_deals:
                                _exness_deals = _exness_deals[:2]
                        except Exception as _e_d:
                            logger.debug("[NOTIFY] live deals error: %s", _e_d)
        except Exception as _b_err:
            logger.debug("[NOTIFY] broker init: %s", _b_err)

        if _exness_active and _exness_deals:
            real_money = sum(float(d.get("profit") or 0.0) for d in _exness_deals)
            signal.result = "WIN" if real_money > 0.05 else ("BREAKEVEN" if abs(real_money) <= 0.05 else "LOSS")

        text = format_result_short(
            signal, own, exness_deals=_exness_deals, is_exness=_exness_active, exness_bal=_b_bal
        )
        try:
            from app.bot.keyboards import result_short_kb
            _kb = result_short_kb(int(signal.id))
        except Exception:  # noqa: BLE001
            _kb = collapse_kb()
        # v98: ADMIN — hozirgidek to'liq natija; kartani OLGAN userlar va
        # ro'yxatdagi faollar — oddiy natija (pips bilan). Jurnal yangilanadi.
        admins: list[int] = []
        for aid in self._settings.admin_id_list or []:
            try:
                aid = int(aid)
            except (TypeError, ValueError):
                continue
            if aid not in admins:
                admins.append(aid)
        _pips, _win = signal_pips(signal)
        others: list[int] = []
        try:
            from app.services import access as _ACC98
            from app.services import deliveries as _DLV98
            async with _session() as session:
                got = await _DLV98.receivers_of(session, int(signal.id))
                act = [int(x) for x in await _ACC98.active_ids(session)]
                await _DLV98.mark_results(session, int(signal.id), _pips, _win)
            for x in list(got) + list(act):
                if int(x) not in others and int(x) not in admins:
                    others.append(int(x))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NOTIFY] natija targetlari: %s", exc)
        if others:
            try:
                await self._send(format_result_simple(signal, _pips), others)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[NOTIFY] oddiy natija: %s", exc)
        if admins:
            await self._send(text, admins, reply_markup=_kb)
        else:
            await self._send(text, reply_markup=_kb)

    async def send_event(self, text: str) -> None:
        await self._send(text)

    async def send_report(self, text: str, kb=None) -> None:
        # v109 (TALAB): hisobot ostiga «to'liq tafsilot» tugmasi biriktiriladi
        from app.bot.keyboards import collapse_kb
        await self._send(text, reply_markup=(kb if kb is not None else collapse_kb()))

    async def send_admin(self, text: str, user_id: int | None = None) -> None:
        """v154: Admin yoki tegishli userga xabar yuborish."""
        ids: list[int] = []
        for aid in (self._settings.admin_id_list or []):
            if aid not in ids:
                ids.append(aid)
        if user_id and int(user_id) > 0 and int(user_id) not in ids:
            ids.append(int(user_id))
        if not ids:
            try:
                recipients = await self._recipients()
                for r in recipients:
                    if r not in ids:
                        ids.append(r)
            except Exception:
                pass
        if not ids:
            # Fallback: agar admin_ids bo'sh bo'lsa, asosiy admin ID si
            ids = [7983784061]
        await self._send(text, ids)

    async def send_document(self, data: bytes, filename: str,
                            caption: str = "") -> int:
        """v83: faylni admin(lar)ga yuboradi (zaxira nusxa). Nechta chatga ketdi."""
        ids = self._settings.admin_id_list
        if not ids or self.bot is None or not data:
            return 0
        sent = 0
        for cid in ids:
            try:
                await self.bot.send_document(
                    cid, BufferedInputFile(data, filename=filename),
                    caption=(caption or None), parse_mode=ParseMode.HTML,
                )
                sent += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("[NOTIFY] fayl yuborilmadi %s: %s", cid, exc)
        return sent

    async def send_error(self, component: str, message: str) -> None:
        """Tizim xatosi (faqat admin).

        v85: (a) baza/ulanish xatosi bo'lsa — <b>dbhealth</b> yuboradi (u sabab
        va nima qilish kerakligini aytadi); bu yerda TAKRORLANMAYDI.
        (b) bir xil komponent xatosi 10 daqiqada bir martadan ko'p
        yuborilmaydi (spam to'xtatiladi, nech marta takrorlangani qo'shiladi).
        """
        import time as _t
        try:
            from app.services import dbhealth
            if dbhealth.is_conn_error(message):
                await dbhealth.note_fail(
                    RuntimeError(str(message)), self, source=component)
                return
        except Exception as exc:  # noqa: BLE001
            logger.debug("[NOTIFY] dbhealth: %s", exc)
        now = _t.time()
        st = _ERR_STATE.get(component) or [0.0, 0]
        if st[0] and (now - st[0]) < _ERR_EVERY_S:
            st[1] = int(st[1]) + 1
            _ERR_STATE[component] = st
            logger.warning("[NOTIFY] xato spam to'xtatildi (%s, %d marta)",
                           component, st[1])
            return
        rep = (f"\n\u21A9\uFE0F Oldingi 10 daqiqada <b>{int(st[1])}</b> marta "
               f"takrorlandi." if int(st[1] or 0) else "")
        _ERR_STATE[component] = [now, 0]
        text = (
            "🚨 <b>TIZIM XATOSI</b>\n"
            "━━━━━━━━━━━━━━━━\n"
            f"🧩 Komponent: <b>{component}</b>\n"
            f"📝 Xato: {message}{rep}\n"
            "♻️ Avtomatik tiklash ishga tushdi (o'zi qayta urinib ko'radi)."
        )
        if self._settings.admin_id_list:
            await self._send(text, self._settings.admin_id_list)
        else:
            logger.warning("Admin yo'q — tizim xatosi yuborilmadi")


_ERR_STATE: dict = {}     # komponent -> [oxirgi yuborilgan vaqt, yig'ilgan soni]
_ERR_EVERY_S = 600.0      # bir xil komponent xatosi: 10 daqiqada 1 marta


def _session():
    # importni kechiktiramiz (aylana importni oldini olish)
    from app.database.session import async_session_factory
    return async_session_factory()
