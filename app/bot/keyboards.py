"""Klaviaturalar: inline (xabar osti) va reply (doimiy pastki tugmalar)."""
from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from app.core.config import get_settings


# v111: pastki menyu tugmalarining BARCHA matnlari — FSM holatida shu tugmalar
# bosilsa, handler xabar "kiri" deb ishlamaydi: holat tozalanib, tugma xabari
# qayta ishlovga o'tadi (aiogram SkipHandler orqali).
MENU_TEXTS: frozenset = frozenset({
    "\U0001F3AF Sniper (oltin)", "\U0001F4CA Mening hisobim",
    "\U0001F4DE Admin bilan bog'lanish", "\U0001F4E6 Lot hajmi (hammasi uchun)",
    "\U0001F50E Hoziroq tekshirish (skan)", "\U0001F534 Sniperni o'chirish",
    "\U0001F7E2 Sniperni yoqish", "\u267B\uFE0F Sniper hisobni 50$ ga qaytarish",
    "\u2B05\uFE0F Orqaga", "\u2139\uFE0F Ma'lumot", "\u2699\uFE0F Sozlamalar",
    "\u2795 Qo'shish", "\u2796 O'chirish", "\u2B05\uFE0F Orqaga",
    "\U0001F464 Akkaunt", "\U0001F465 Odamlar soni",
    "\U0001F4B0 Balansni o'rnatish", "\U0001F4BC Hisob (paper)",
    "\U0001F4C5 Kunlik hisobot", "\U0001F4C6 Oylik hisobot",
    "\U0001F4C8 Statistika", "\U0001F4CA Bozor", "\U0001F4DA Strategiyalar",
    "\U0001F4E1 Kanallar", "\U0001F4E2 Hammaga xabar", "\U0001F50E Holat",
    "\U0001F50E Jonli kuzatuv", "\U0001F50E Sana bo'yicha",
    "\U0001F510 Access (ro'yxat)", "\U0001F525 Signallar",
    "\U0001F534 Conservative", "\U0001F5D3 Haftalik hisobot",
    "\U0001F5D3 Hisobotlar", "\U0001F7E1 Balanced", "\U0001F7E2 Aggressive",
    "\U0001F916 AI suhbat", "\U0001F4CA Juftliklar", "\U0001F916 Avto-trade: yoqish/o'chirish",
    "\U0001F9EE Kalkulyator", "\u2716\uFE0F Bekor qilish",
    "\U0001F4B2 Narx",
    "\U0001F6E1 Adminlar",
    "⚡ Broker (Exness)",
    "🏦 Broker",
    "🔙 Asosiy menyu",
    "⏸ Suhbatni to'xtatib turish",
    "❌ Suhbatni tozalash",
    "🧹 Suhbatni tozalash",
    "📰 Yangiliklar",
    "Yangiliklar",
})


def is_menu_text(raw: str | None) -> bool:
    """v111: bu matn biror pastki menyu tugmasimi?"""
    return (raw or "").strip() in MENU_TEXTS


def main_menu_reply(user_id: int | None = None) -> ReplyKeyboardMarkup:
    """Doimiy pastki klaviatura — v139: faqat Exness va qulay tugmalar."""
    from app.core.access import is_admin
    admin = is_admin(user_id)
    kb = ReplyKeyboardBuilder()
    kb.row(
        KeyboardButton(text="🔥 Signallar"),
        KeyboardButton(text="⚡ Broker (Exness)"),
    )
    kb.row(
        KeyboardButton(text="📈 Statistika"),
        KeyboardButton(text="🗓 Hisobotlar"),
    )
    kb.row(
        KeyboardButton(text="🔎 Jonli kuzatuv"),
        KeyboardButton(text="🎯 Sniper (oltin)"),
    )
    kb.row(
        KeyboardButton(text="🤖 Avto-trade: yoqish/o'chirish"),
        KeyboardButton(text="⚙️ Sozlamalar"),
    )
    if admin:
        kb.row(
            KeyboardButton(text="📡 Kanallar"),
            KeyboardButton(text="📚 Strategiyalar"),
        )
        # v96: ACCESS boshqaruvi — tugma orqali (buyruq shart emas)
        kb.row(KeyboardButton(text="🔐 Access (ro'yxat)"))
        # v97: odamlar soni + hammaga xabar — tugmalarda
        # v20: juftliklar boshqaruvi — AI suhbat yoniga
        kb.row(
            KeyboardButton(text="🤖 AI suhbat"),
            KeyboardButton(text="📊 Juftliklar"),
        )
        # v108: LOT/PIP kalkulyatori — faqat admin ko'radi
        # v116: 💲 Narx — bot ko'rayotgan jonli narx (aniqlik tekshiruvi)
        kb.row(
            KeyboardButton(text="🧮 Kalkulyator"),
            KeyboardButton(text="💲 Narx"),
        )
        kb.row(
            KeyboardButton(text="👥 Odamlar soni"),
            KeyboardButton(text="📢 Hammaga xabar"),
        )
        # v121: ADMINLAR boshqaruvi (super-admin qo'shadi/o'chiradi)
        kb.row(KeyboardButton(text="🛡 Adminlar"))
    # v69: «☰ Menyu» tugmasi OLIB TASHLANDI. Klaviatura endi YASHIRINADIGAN:
    # is_persistent=False — pastga surilsa yig'iladi, kerak bo'lganda xabar
    # ostidagi «☰ Menyuni qayta ochish» tugmasi bilan qaytariladi.
    # v192: [ 📰 Yangiliklar ] tugmasi asosiy menyuga o'rnatildi.
    kb.row(
        KeyboardButton(text="📰 Yangiliklar"),
        KeyboardButton(text="ℹ️ Ma'lumot"),
    )
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Kerakli bo'limni tanlang 👇",
    )

def channels_reply(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Kanallar bo'limi — pastki tugmalar."""
    kb = ReplyKeyboardBuilder()
    if is_admin:
        kb.row(
            KeyboardButton(text="➕ Qo'shish"),
            KeyboardButton(text="➖ O'chirish"),
        )
        kb.row(
            KeyboardButton(text="👤 Akkaunt"),
            KeyboardButton(text="🔎 Holat"),
        )
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Kanal qo'shing yoki orqaga 👇",
    )


def reports_reply() -> ReplyKeyboardMarkup:
    """Hisobotlar bo'limi — oddiy pastki tugmalar (kunlik/haftalik/oylik + orqaga)."""
    kb = ReplyKeyboardBuilder()
    kb.row(
        KeyboardButton(text="📅 Kunlik hisobot"),
        KeyboardButton(text="🗓 Haftalik hisobot"),
    )
    kb.row(
        KeyboardButton(text="📆 Oylik hisobot"),
        KeyboardButton(text="🔎 Sana bo'yicha"),
    )
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Davrni tanlang yoki sanani kiriting (KK.OO.YYYY) 👇",
    )


def settings_reply(us, risk: float | None = None, cfg: dict | None = None) -> ReplyKeyboardMarkup:
    """Sozlamalar bo'limi — oddiy pastki tugmalar (lot, rejim, filtrlar + orqaga).

    v136: `Lotlar va Qismlar` (1-qism qisman yopish, 2-qism TP runner).
    """
    strong = "✅" if (us and us.strong_only) else "⬜"
    buy = "✅" if (us is None or us.notify_buy) else "⬜"
    sell = "✅" if (us is None or us.notify_sell) else "⬜"
    mode = us.quality_mode if us else "BALANCED"
    try:
        from app.services import lot_settings as _LS
        uid = getattr(us, "user_id", None) if us else None
        _cfg = cfg or _LS.cached_parts_config(uid)
        _tot_lots = _cfg["p1_count"] + _cfg["p2_count"]
        _p1_p = float(_cfg.get("p1_pips", 30.0) or 30.0)
        _p2_p = float(_cfg.get("p2_pips", 50.0) or 50.0)
    except Exception:  # noqa: BLE001
        _tot_lots = 2
        _p1_p, _p2_p = 40.0, 80.0
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text=f"📦 Lotlar va Qismlar ({_tot_lots} lot)"), KeyboardButton(text=f"🎚 Rejim: {mode}"))
    kb.row(KeyboardButton(text=f"🎯 Take-Profit sozlamasi (+{_p1_p:,.0f}p / +{_p2_p:,.0f}p)"))
    kb.row(KeyboardButton(text=f"{strong} Faqat kuchli signallar"))
    kb.row(
        KeyboardButton(text=f"{buy} BUY xabarlari"),
        KeyboardButton(text=f"{sell} SELL xabarlari"),
    )
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Sozlamani tanlang 👇",
    )


def lot_parts_reply(cfg: dict | None = None) -> ReplyKeyboardMarkup:
    """v136/v184: Lotlar va qismlar asosiy boshqaruv menyusi."""
    try:
        from app.services import lot_settings as _LS
        c = cfg or _LS.cached_parts_config()
    except Exception:  # noqa: BLE001
        c = {"p1_count": 1, "p1_lot": 0.01, "p1_pips": 30.0, "p2_count": 1, "p2_lot": 0.01, "p2_pips": 50.0, "be_enabled": True}

    be_txt = "✅ YOQILGAN" if c.get("be_enabled", True) else "⬜ O'CHIQ"
    p2_pips_val = float(c.get("p2_pips", 50.0) or 50.0)
    kb = ReplyKeyboardBuilder()
    kb.row(
        KeyboardButton(text=f"🔢 1-qism soni: {c['p1_count']} ta"),
        KeyboardButton(text=f"📦 1-qism hajmi: {c['p1_lot']:,.2f} lot"),
    )
    kb.row(KeyboardButton(text=f"🎯 1-qism (Lot 1) TP: +{c['p1_pips']:,.0f} pip"))
    kb.row(
        KeyboardButton(text=f"🔢 2-qism soni: {c['p2_count']} ta"),
        KeyboardButton(text=f"📦 2-qism hajmi: {c['p2_lot']:,.2f} lot"),
    )
    kb.row(KeyboardButton(text=f"🎯 2-qism (Lot 2) TP: +{p2_pips_val:,.0f} pip"))
    kb.row(KeyboardButton(text=f"🛡 Breakeven: {be_txt}"))
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="O'zgartirish uchun bo'limni tanlang 👇",
    )


def part_count_reply() -> ReplyKeyboardMarkup:
    """Lotlar soni (1 ta .. 5 ta)."""
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text="1 ta"), KeyboardButton(text="2 ta"), KeyboardButton(text="3 ta"))
    kb.row(KeyboardButton(text="4 ta"), KeyboardButton(text="5 ta"))
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Lot sonini tanlang yoki yozing 👇",
    )


def part_lot_reply() -> ReplyKeyboardMarkup:
    """Lot hajmi (0.01 .. 1.00)."""
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text="0.01 lot"), KeyboardButton(text="0.02 lot"), KeyboardButton(text="0.03 lot"), KeyboardButton(text="0.05 lot"))
    kb.row(KeyboardButton(text="0.10 lot"), KeyboardButton(text="0.20 lot"), KeyboardButton(text="0.50 lot"), KeyboardButton(text="1.00 lot"))
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Lot hajmini tanlang yoki yozing 👇",
    )


def part_pips_reply() -> ReplyKeyboardMarkup:
    """1-qism va 2-qism yopilish pip masofasi (+20 .. +120)."""
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text="+20 pip"), KeyboardButton(text="+30 pip"), KeyboardButton(text="+40 pip"))
    kb.row(KeyboardButton(text="+50 pip"), KeyboardButton(text="+60 pip"), KeyboardButton(text="+80 pip"))
    kb.row(KeyboardButton(text="+100 pip"), KeyboardButton(text="+120 pip"), KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Masofani tanlang yoki raqam yozing 👇",
    )


def tp_parts_reply(p1_pips: float = 30.0, p2_pips: float = 50.0) -> ReplyKeyboardMarkup:
    """v184: Take-Profit (Lot 1 va Lot 2) sozlash klaviaturasi."""
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text=f"🎯 1-qism (Lot 1) TP: +{p1_pips:,.0f} pip"))
    kb.row(KeyboardButton(text=f"🎯 2-qism (Lot 2) TP: +{p2_pips:,.0f} pip"))
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="O'zgartirish uchun qismni tanlang 👇",
    )


def entry_reply(vals: dict | None = None) -> ReplyKeyboardMarkup:
    """v84: «KIRISH NUQTASI» sozlamalari (rejim / kutish / tanaffus)."""
    v = dict(vals or {})
    on = bool(v.get("entry_enabled", True))
    wait = int(v.get("entry_wait_min", 30) or 30)
    cool = int(v.get("entry_cool_min", 15) or 0)
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(
        text=("\U0001F535 Kirish rejimi: YOQILGAN" if on
              else "\u26AA Kirish rejimi: OCHIQ")))
    kb.row(*[KeyboardButton(text=f"\u23F1 Kutish {m} daqiqa")
             for m in (15, 30, 60, 120)])
    kb.row(*[KeyboardButton(text=f"\U0001F6E1 Tanaffus {m} daqiqa")
             for m in (0, 15, 30, 60)])
    kb.row(KeyboardButton(text="\u2B05\uFE0F Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder=f"Kutish {wait} daq \u00B7 tanaffus {cool} daq",
    )


def risk_reply(per_lot: float | None = None) -> ReplyKeyboardMarkup:
    """v86: LOT hajmini tanlash (har bir lot uchun) — foiz Yo'Q."""
    try:
        from app.services import lot_settings as _LS
        choices = _LS.LOT_CHOICES
        cur = _LS.clean(per_lot or _LS.DEFAULT_LOT)
    except Exception:  # noqa: BLE001
        choices, cur = (0.01, 0.02, 0.05, 0.10), 0.01
    kb = ReplyKeyboardBuilder()
    marks = [(f"\U0001F4E6 {c:,.2f} lot", c) for c in choices]
    row: list = []
    for label, _c in marks:
        row.append(KeyboardButton(text=label))
        if len(row) == 4:
            kb.row(*row)
            row = []
    if row:
        kb.row(*row)
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder=f"Lot hajmi (hozir {cur:,.2f}) 👇",
    )


def tp_ratio_reply(cur_ratio: float = 3.5) -> ReplyKeyboardMarkup:
    """v130: TP nisbati (1:1.5 ... 1:5.0) tanlash pastki klaviaturasi."""
    kb = ReplyKeyboardBuilder()
    ratios = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0]
    btns = []
    for r in ratios:
        prefix = "✅ " if abs(r - cur_ratio) < 1e-4 else "🎯 "
        btns.append(KeyboardButton(text=f"{prefix}1:{r:.1f}"))
    kb.row(btns[0], btns[1], btns[2])
    kb.row(btns[3], btns[4], btns[5], btns[6])
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder=f"TP nisbati (hozir 1:{cur_ratio:.1f}) 👇",
    )


def mode_reply() -> ReplyKeyboardMarkup:
    """Rejim tanlash pastki klaviaturasi."""
    kb = ReplyKeyboardBuilder()
    kb.row(
        KeyboardButton(text="🟢 Aggressive"),
        KeyboardButton(text="🟡 Balanced"),
        KeyboardButton(text="🔴 Conservative"),
    )
    kb.row(KeyboardButton(text="⬅️ Orqaga"))
    return kb.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Rejimni tanlang 👇",
    )


def hide_reply_kb() -> ReplyKeyboardRemove:
    """Pastki klaviaturani butunlay yig'adi (Telegram'ga 'olib tashla' deydi)."""
    return ReplyKeyboardRemove()


def track_kb(rows: list[tuple[str, str]], extra: list[tuple[str, str]] | None = None
             ) -> InlineKeyboardMarkup:
    """v74: jonli kuzatuv tugmalari — lotni qo'lda yopish (inson omili).

    rows: [(matn, callback_data), ...] — har bir signal uchun «✅ Yopish» tugmasi.
    """
    kb = InlineKeyboardBuilder()
    for label, data in rows:
        kb.button(text=label, callback_data=data)
    for label, data in (extra or []):
        kb.button(text=label, callback_data=data)
    kb.adjust(1)
    return kb.as_markup()


def reopen_menu_kb() -> InlineKeyboardMarkup:
    """Klaviatura yig'ilgandan keyin xabar ostida 'Qayta ochish' tugmasi."""
    kb = InlineKeyboardBuilder()
    kb.button(text="☰ Menyuni qayta ochish", callback_data="menu:reopen")
    return kb.as_markup()


def menu_controls_kb() -> InlineKeyboardMarkup:
    """v69: pastdagi klaviaturani YASHIRISH yoki QAYTA OCHISH (xabar ostida)."""
    kb = InlineKeyboardBuilder()
    kb.button(text="⌨️ Klaviaturani yashirish", callback_data="menu:hide")
    kb.button(text="☰ Menyuni qayta ochish", callback_data="menu:reopen")
    kb.adjust(2)  # v114: yonma-yon
    return kb.as_markup()


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔥 Signallar", callback_data="menu:signals")
    kb.button(text="⚡ Broker (Exness)", callback_data="menu:broker")
    kb.button(text="📈 Statistika", callback_data="menu:stats")
    kb.button(text="⚙️ Sozlamalar", callback_data="menu:settings")
    kb.button(text="🗓 Hisobotlar", callback_data="menu:reports")
    kb.button(text="ℹ️ Ma'lumot", callback_data="menu:about")
    kb.adjust(2, 2, 2)
    return kb.as_markup()


def reports_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📅 Kunlik", callback_data="rep:daily")
    kb.button(text="🗓 Haftalik", callback_data="rep:weekly")
    kb.button(text="📆 Oylik", callback_data="rep:monthly")
    kb.button(text="⬅️ Menyu", callback_data="menu:main")
    kb.adjust(2, 2)  # v114: Oylik + Menyu bir qatorda
    return kb.as_markup()


def signals_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📋 Barchasi", callback_data="sig:filter:all")
    kb.button(text="🟢 BUY", callback_data="sig:filter:BUY")
    kb.button(text="🔴 SELL", callback_data="sig:filter:SELL")
    kb.button(text="🔥 Kuchlilar", callback_data="sig:filter:STRONG")
    kb.button(text="⬅️ Menyu", callback_data="menu:main")
    kb.adjust(3, 2)  # v114: yakka tugma qolmadi
    return kb.as_markup()


def signal_card_kb(signal_id: int, waiting: bool = False, is_active: bool = True) -> InlineKeyboardMarkup:
    """Qisqa signal kartasi ostidagi interaktiv boshqaruv tugmalari (v190).

    🛡 Bezubitok (BE) — Stop Lossni kirish narxiga surish.
    💰 50% Yopish — 1-lotni yoki 50% hajmni hozirgi narxda yopish.
    ❌ Bitimni yopish — barcha lotlarni darhol yopish.
    📊 Jonli holat — joriy narx, pips va PnL holatini ko'rish.
    📰 Yangiliklar — AQSH iqtisodiy yangiliklar vaqtini ko'rish.
    """
    kb = InlineKeyboardBuilder()
    if is_active and not waiting:
        kb.button(text="🛡 Bezubitok (BE)", callback_data=f"sig:be:{signal_id}")
        kb.button(text="💰 50% Yopish", callback_data=f"sig:part50:{signal_id}")
        kb.button(text="❌ Bitimni yopish", callback_data=f"sig:close:{signal_id}")
        kb.button(text="📊 Jonli holat", callback_data=f"sig:live:{signal_id}")
        kb.button(text="📰 Yangiliklar", callback_data=f"sig:news:{signal_id}")
    elif waiting:
        kb.button(text="⏹ Kutishni bekor qilish", callback_data=f"ent:stop:{signal_id}")
        kb.button(text="📊 Jonli holat", callback_data=f"sig:live:{signal_id}")
        kb.button(text="📰 Yangiliklar", callback_data=f"sig:news:{signal_id}")
    kb.button(text="❓ Nega bu signal?", callback_data=f"sig:why:{signal_id}")
    kb.button(text="🗑 Yopish", callback_data="msg:delete")
    kb.adjust(2, 2, 2, 1)
    return kb.as_markup()


def result_short_kb(signal_id: int) -> InlineKeyboardMarkup:
    """v82: qisqa natija kartasi ostidagi tugmalar."""
    kb = InlineKeyboardBuilder()
    kb.button(text="\U0001F4D6 To'liq tafsilot", callback_data=f"res:full:{int(signal_id)}")
    kb.button(text="\U0001F5D1 Yopish", callback_data="msg:delete")
    kb.adjust(2)  # v114
    return kb.as_markup()


def result_full_kb(signal_id: int) -> InlineKeyboardMarkup:
    """v82: to'liq natija sahifasi ostidagi tugmalar (orqaga qaytish)."""
    kb = InlineKeyboardBuilder()
    kb.button(text="\u2B05\uFE0F Qisqa kartaga qaytish",
              callback_data=f"res:card:{int(signal_id)}")
    kb.button(text="\U0001F5D1 Yopish", callback_data="msg:delete")
    kb.adjust(2)  # v114
    return kb.as_markup()


def signal_detail_kb(signal_id: int) -> InlineKeyboardMarkup:
    """To'liq tafsilot ('Nega?') sahifasi ostidagi tugmalar."""
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Signalga qaytish", callback_data=f"sig:card:{signal_id}")
    kb.button(text="🗑 Yopish", callback_data="msg:delete")
    kb.adjust(2)  # v114
    return kb.as_markup()


def signal_view_kb(signal_id: int) -> InlineKeyboardMarkup:
    """Eski nom — moslik uchun (signal kartasi bilan bir xil)."""
    return signal_card_kb(signal_id)


def report_summary_inline(token: str) -> InlineKeyboardMarkup:
    """Qisqa hisobot ostidagi inline tugma: to'liq hisobotga o'tish.
    token: 'daily' | 'weekly' | 'monthly' | 'date:YYYY-MM-DD'."""
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 To'liq hisobot", callback_data=f"rep:full:{token}")
    kb.button(text="🗑 Yopish", callback_data="msg:delete")  # v114: juftlab
    kb.adjust(2)
    return kb.as_markup()


def report_full_inline(token: str) -> InlineKeyboardMarkup:
    """To'liq hisobot ostidagi inline tugma: qisqa hisobotga qaytish."""
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Qisqa hisobotga qaytish", callback_data=f"rep:back:{token}")
    kb.button(text="🗑 Yopish", callback_data="msg:delete")
    kb.adjust(2)  # v114
    return kb.as_markup()


def collapse_kb() -> InlineKeyboardMarkup:
    """Xabarni yig'ishtirish (o'chirish) tugmasi."""
    kb = InlineKeyboardBuilder()
    kb.button(text="🗑 Yopish", callback_data="msg:delete")
    return kb.as_markup()


def back_to_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Asosiy menyu", callback_data="menu:main")
    return kb.as_markup()


def symbols_kb(prefix: str, back_cb: str = "menu:main") -> InlineKeyboardMarkup:
    """prefix: 'mkt:sym' yoki 'bt:sym' — oxiriga ':' qo'shiladi."""
    settings = get_settings()
    kb = InlineKeyboardBuilder()
    for sym in settings.symbol_list:  # v114: sikl ichidagi adjust olib tashlandi
        kb.button(text=sym.replace("USDT", ""), callback_data=f"{prefix}:{sym}")
    kb.button(text="⬅️", callback_data=back_cb)
    n = len(settings.symbol_list)
    rem = n % 3
    k = n // 3
    # v114: orqaga-tugma yakka qolmasin — oxirgi qatorlar juftlab taqsimlanadi
    if rem == 0:
        rows = ([3] * (k - 1) + [2, 2]) if k >= 1 else [1]
    elif rem == 1:
        rows = [3] * k + [2]
    else:  # rem == 2
        rows = [3] * (k + 1)
    kb.adjust(*rows)
    return kb.as_markup()


def timeframe_kb(prefix: str, symbol: str) -> InlineKeyboardMarkup:
    """prefix: 'mkt:tf' yoki 'bt:tf'."""
    settings = get_settings()
    kb = InlineKeyboardBuilder()
    for tf in settings.timeframe_list:
        kb.button(text=tf.upper(), callback_data=f"{prefix}:{symbol}:{tf}")
    kb.button(text="⬅️", callback_data="menu:back")
    kb.adjust(3, 3)  # v114: oxirgi qatorda 2 TF + orqaga (yakka qolmadi)
    return kb.as_markup()


def backtest_period_kb(symbol: str, tf: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for label, days in [("7 kun", "7d"), ("30 kun", "30d"), ("90 kun", "90d")]:
        kb.button(text=label, callback_data=f"bt:period:{symbol}:{tf}:{days}")
    kb.button(text="⬅️", callback_data="menu:backtest")
    kb.adjust(2, 2)  # v114: 90 kun + orqaga bir qatorda
    return kb.as_markup()


def backtest_strategy_kb(symbol: str, tf: str, period: str) -> InlineKeyboardMarkup:
    options = [
        ("🎯 Barcha strategiyalar", "ALL"),
        ("EMA+RSI+MACD", "ema_trend"),
        ("Supertrend", "supertrend"),
        ("VWAP+RSI", "vwap"),
        ("Breakout", "breakout"),
        ("Divergence", "divergence"),
        ("Squeeze", "squeeze"),
        ("Ichimoku", "ichimoku"),
        ("Price Action", "price_action"),
        ("Stochastic", "stochastic"),
        ("OBV hajm", "obv"),
    ]
    kb = InlineKeyboardBuilder()
    for label, key in options:
        kb.button(text=label, callback_data=f"bt:run:{symbol}:{tf}:{period}:{key}")
    kb.button(text="🧬 Walk-Forward", callback_data=f"bt:wf:{symbol}:{tf}:{period}:ALL")
    kb.adjust(2, 2, 2, 2, 3)  # v114: Walk-Forward yakka emas
    return kb.as_markup()


def paper_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💵 Hisob", callback_data="paper:account")
    kb.button(text="📂 Ochiq pozitsiyalar", callback_data="paper:open")
    kb.button(text="📜 Tarix", callback_data="paper:history")
    kb.button(text="⬅️ Menyu", callback_data="menu:main")
    kb.adjust(2, 2)  # v114: Tarix + Menyu bir qatorda
    return kb.as_markup()


def market_tf_kb(symbol: str, current_tf: str) -> InlineKeyboardMarkup:
    settings = get_settings()
    kb = InlineKeyboardBuilder()
    for tf in settings.timeframe_list:
        mark = "• " if tf == current_tf else ""
        kb.button(text=f"{mark}{tf.upper()}", callback_data=f"mkt:tf:{symbol}:{tf}")
    kb.button(text="🔄 Coin almashtirish", callback_data="menu:market")
    kb.button(text="⬅️ Menyu", callback_data="menu:main")
    kb.adjust(5, 2)  # v114: juftlab
    return kb.as_markup()


def settings_kb(us) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    mode = us.quality_mode if us else "BALANCED"
    kb.button(text=f"🎚 Rejim: {mode}", callback_data="set:mode")
    kb.button(text=f"{'✅' if (us and us.strong_only) else '⬜'} Faqat kuchli signallar",
              callback_data="set:strong")
    kb.button(text=f"{'✅' if (us is None or us.notify_buy) else '⬜'} BUY xabarlari",
              callback_data="set:buy")
    kb.button(text=f"{'✅' if (us is None or us.notify_sell) else '⬜'} SELL xabarlari",
              callback_data="set:sell")
    kb.button(text="⬅️ Menyu", callback_data="menu:main")
    kb.adjust(2, 2, 1)  # v114: Rejim+Kuchli, BUY+SELL juft; Menyu toq qoldi
    return kb.as_markup()


def mode_choice_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🟢 Aggressive", callback_data="set:mode:AGGRESSIVE")
    kb.button(text="🟡 Balanced", callback_data="set:mode:BALANCED")
    kb.button(text="🔴 Conservative", callback_data="set:mode:CONSERVATIVE")
    kb.button(text="⬅️", callback_data="menu:settings")
    kb.adjust(2, 2)  # v114: Conservative + orqaga bir qatorda
    return kb.as_markup()

def sniper_reply() -> ReplyKeyboardMarkup:
    """v86: Sniper (oltin) boshqaruv tugmalari."""
    from aiogram.types import ReplyKeyboardMarkup as _RKM
    kb = ReplyKeyboardBuilder()
    kb.row(KeyboardButton(text="\U0001F7E2 Sniperni yoqish"),
           KeyboardButton(text="\U0001F534 Sniperni o'chirish"))
    kb.row(KeyboardButton(text="\U0001F50E Hoziroq tekshirish (skan)"))
    kb.row(KeyboardButton(text="\U0001F4E6 Lot hajmi (hammasi uchun)"),
           KeyboardButton(text="\u267B\uFE0F Sniper hisobni 50$ ga qaytarish"))
    kb.row(KeyboardButton(text="\u2B05\uFE0F Orqaga"))
    return kb.as_markup(resize_keyboard=True, one_time_keyboard=False,
                        is_persistent=False,
                        input_field_placeholder="Sniper: yoqish / o'chirish / lot")


def contact_admin_kb() -> InlineKeyboardMarkup:
    """v95: yagona tugma — ADMIN BILAN BOG'LANISH (user qoidasi)."""
    from app.services import access as _ACC
    b = InlineKeyboardBuilder()
    b.button(text=_ACC.CONTACT_LABEL, url=_ACC.ADMIN_CONTACT_URL)
    return b.as_markup()


def access_menu_kb() -> InlineKeyboardMarkup:
    """v96: Access boshqaruvi — inline tugmalar (faqat admin)."""
    b = InlineKeyboardBuilder()
    # v114: hammasi 2 tadan — yakka qator yo'q
    b.row(InlineKeyboardButton(text="📋 Ro'yxat", callback_data="acc:list"),
          InlineKeyboardButton(text="➕ ID qo'shish", callback_data="acc:add"))
    b.row(InlineKeyboardButton(text="➖ O'chirish", callback_data="acc:del"),
          InlineKeyboardButton(text="✏️ Limit/muddat", callback_data="acc:limit"))
    b.row(InlineKeyboardButton(text="🔄 Kvotani yangilash", callback_data="acc:reset"),
          InlineKeyboardButton(text="❌ Yopish", callback_data="acc:close"))
    return b.as_markup()


def acc_mode_kb(prefix: str) -> InlineKeyboardMarkup:
    """v97: limit turi tanlovi — YOKI signal soni YOKI kun soni (ikkalasi emas).

    prefix: 'add' (qo'shish) yoki 'lim' (limit o'zgartirish).
    """
    b = InlineKeyboardBuilder()
    # v114: 2 x 2 — yakka qator yo'q
    b.row(InlineKeyboardButton(
        text="\U0001F522 Nechta signal", callback_data=f"acc:{prefix}:sig"),
        InlineKeyboardButton(
        text="\U0001F4C5 Necha kun", callback_data=f"acc:{prefix}:day"))
    b.row(InlineKeyboardButton(
        text="\u267E\uFE0F Cheksiz", callback_data=f"acc:{prefix}:none"),
        InlineKeyboardButton(text="\u274C Bekor", callback_data="acc:menu"))
    return b.as_markup()


def bc_confirm_kb() -> InlineKeyboardMarkup:
    """v98: hammaga xabar — tasdiqlash + inline tugma qo'shish."""
    b = InlineKeyboardBuilder()
    # v114: bitta qatorda 3 ta — yakka tugma yo'q
    b.row(
        InlineKeyboardButton(text="\u2705 Ha, yuborilsin", callback_data="bc:yes"),
        InlineKeyboardButton(text="\U0001F517 Tugma", callback_data="bc:btn"),
        InlineKeyboardButton(text="\u274C Bekor", callback_data="bc:no"),
    )
    return b.as_markup()


def user_menu_reply() -> ReplyKeyboardMarkup:
    """v98: ro'yxatdagi ODDIY user menyusi — admin tugmalari ko'rinmaydi.

    Faqat: shaxsiy hisob (limit + statistika), yangiliklar va admin bilan bog'lanish.
    """
    b = ReplyKeyboardBuilder()
    b.row(KeyboardButton(text="\U0001F4CA Mening hisobim"))
    b.row(KeyboardButton(text="📰 Yangiliklar"))
    b.row(KeyboardButton(text="\U0001F4DE Admin bilan bog'lanish"))
    return b.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=False,
        input_field_placeholder="Tugmadan foydalaning \U0001F447",
    )


def ai_chat_reply() -> ReplyKeyboardMarkup:
    """v151: AI suhbati rejimidagi klaviatura (Asosiy menyuga chiqish, to'xtatib turish va tozalash)."""
    b = ReplyKeyboardBuilder()
    b.row(
        KeyboardButton(text="🔙 Asosiy menyu"),
        KeyboardButton(text="⏸ Suhbatni to'xtatib turish"),
    )
    b.row(
        KeyboardButton(text="❌ Suhbatni tozalash"),
    )
    return b.as_markup(
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=True,
        input_field_placeholder="47_AI bilan erkin suhbatlashing yoki buyruq bering... ✍️",
    )
