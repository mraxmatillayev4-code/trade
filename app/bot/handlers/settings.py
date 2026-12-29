"""Sozlamalar menyusi — oddiy pastki (reply) tugmalar bilan."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

from app.bot import keyboards as kb
from app.core.enums import QualityMode
from app.database import crud
from app.database.session import async_session_factory

router = Router(name="settings")

_MODES = {"🟢 Aggressive": "AGGRESSIVE", "🟡 Balanced": "BALANCED", "🔴 Conservative": "CONSERVATIVE"}

# v86: LOT HAJMI — risk foizi OLIB TASHLANDI, foydalanuvchi o'zi tanlaydi.
# Tugma yozuvi "📦 X lot" ko'rinishida bo'ladi (qiymat = HAR BIR lot hajmi).
def _lot_buttons() -> dict:
    from app.services import lot_settings as _LS
    return {_LS.btn_label(c): c for c in _LS.LOT_CHOICES}


_LOTS = _lot_buttons()



class SettingsState(StatesGroup):
    menu = State()
    mode = State()
    lot = State()        # v86: lot hajmi (risk foizidan keyin)
    risk = State()       # eski nom saqlanadi (zaxira mosligi uchun)
    entry = State()      # v84: kirish nuqtasi sozlamalari
    tp_ratio = State()   # v130: TP nisbati (1:1.5 ... 1:5.0) sozlamasi
    parts_menu = State() # v136: 2 qismli lotlar va qisman yopilish menyusi
    p1_count = State()
    p1_lot = State()
    p1_pips = State()
    p2_count = State()
    p2_lot = State()
    p2_pips = State()


async def _get_us(session, uid: int):
    """UserSettings + tanlangan LOT hajmini birga oladi (v86)."""
    us = await crud.get_user_settings(session, uid)
    try:
        from app.services import lot_settings as _LS
        setattr(us, "lot_size", await _LS.get(session, uid))
    except Exception:  # noqa: BLE001
        pass
    return us


def _risk_pct(us) -> float:
    """v86: endi bu — foydalanuvchi tanlagan LOT hajmi (nomi eski qoldi)."""
    try:
        from app.services import lot_settings as _LS
        v = getattr(us, "lot_size", None) if us is not None else None
        return _LS.clean(v) if v else _LS.default_lot()
    except Exception:  # noqa: BLE001
        return 0.01


def _settings_text(us, cfg: dict | None = None) -> str:
    mode = us.quality_mode if us else "BALANCED"
    try:
        threshold = QualityMode[mode].value
    except Exception:  # noqa: BLE001
        threshold = "?"
    from app.services import lot_settings as _LS
    uid = getattr(us, "user_id", None) if us else None
    c = cfg or _LS.cached_parts_config(uid)
    tot_lots = c["p1_count"] + c["p2_count"]
    tot_vol = round(c["p1_count"] * c["p1_lot"] + c["p2_count"] * c["p2_lot"], 2)
    p1_p = float(c.get("p1_pips", 40.0) or 40.0)
    p2_p = float(c.get("p2_pips", 80.0) or 80.0)
    p1_usd = round(c["p1_count"] * c["p1_lot"] * p1_p * 10.0, 2)
    p2_usd = round(c["p2_count"] * c["p2_lot"] * p2_p * 10.0, 2)
    return (
        "⚙️ <b>SOZLAMALAR</b>\n"
        "━━━━━━━━━━━━━━━━\n"
        f"🎚 Joriy rejim: <b>{mode}</b> (chegara {threshold}+ ball)\n\n"
        "📦 <b>SAVDO QISMLARI VA LOTLAR:</b>\n"
        f"• 1-qism: <b>{c['p1_count']} ta {c['p1_lot']:,.2f} lot</b> (+{p1_p:,.0f} pipda +{p1_usd:,.2f}$ naqd) 💵\n"
        f"• 2-qism: <b>{c['p2_count']} ta {c['p2_lot']:,.2f} lot</b> (+{p2_p:,.0f} pipda +{p2_usd:,.2f}$ foyda) 🎯\n"
        f"• Bitta signal uchun jami: <b>{tot_lots} ta lot ({tot_vol:,.2f} lot)</b>\n\n"
        "Pastdagi tugmalar bilan o'zgartiring 👇\n"
        "• <b>📦 Lotlar va Qismlar</b> — soni, hajmi va pip masofasini sozlash\n"
        "• <b>🎚 Rejim</b> — Aggressive / Balanced / Conservative\n"
        "• <b>🎯 Take-Profit sozlamasi</b> — Lot 1 va Lot 2 TP larini sozlash\n"
        "• <b>Faqat kuchli signallar</b> — faqat yuqori sifatli signallar\n"
        "• <b>BUY / SELL xabarlari</b> — signallarni filtrlash"
    )


@router.message(F.text == "⚙️ Sozlamalar")
async def show_settings_message(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        await crud.get_or_create_user(
            session, message.from_user.id, message.from_user.username, message.from_user.full_name
        )
        us = await _get_us(session, message.from_user.id)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(
        _settings_text(us, cfg), parse_mode="HTML", reply_markup=kb.settings_reply(us, cfg=cfg)
    )


# ==============================================================
# v136: LOTLAR VA QISMLAR (PARTIAL TP + RUNNER) BOSHQARUVI
# ==============================================================
@router.message(Command("lot"))
@router.message(Command("qismlar"))
@router.message(Command("qisman"))
@router.message(Command("risk"))
@router.message(SettingsState.menu, F.text.startswith(("📦 Lotlar", "📦 Lot")))
async def choose_parts_menu(message: Message, state) -> None:
    """v136: 2 qismli lot sozlamalari asosiy menyusi."""
    async with async_session_factory() as session:
        from app.services import lot_settings as _LS
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("🔢 1-qism soni"))
@router.message(F.text.startswith("🔢 1-qism soni"))
async def ask_p1_count(message: Message, state) -> None:
    await state.set_state(SettingsState.p1_count)
    await message.answer(
        "🔢 <b>1-QISM LOTLAR SONI</b>\n"
        "1-qismda (qisman yopiladigan) nechta lot ochilsin?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>1</code>, <code>2</code>, <code>3</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_count_reply(),
    )


@router.message(SettingsState.p1_count)
async def set_p1_count_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean_count(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p1_count", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 1-qism lotlar soni: <b>{val} ta</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("📦 1-qism hajmi"))
@router.message(F.text.startswith("📦 1-qism hajmi"))
async def ask_p1_lot(message: Message, state) -> None:
    await state.set_state(SettingsState.p1_lot)
    await message.answer(
        "📦 <b>1-QISM HAR BIR LOT HAJMI</b>\n"
        "1-qismdagi har bir lot qancha hajmdan ochilsin?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>0.01</code>, <code>0.02</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_lot_reply(),
    )


@router.message(SettingsState.p1_lot)
async def set_p1_lot_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p1_lot", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 1-qism lot hajmi: <b>{val:,.2f} lot</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("📏 1-qism masofasi") | F.text.startswith("🎯 1-qism"))
@router.message(F.text.startswith("📏 1-qism masofasi") | F.text.startswith("🎯 1-qism"))
async def ask_p1_pips(message: Message, state) -> None:
    await state.set_state(SettingsState.p1_pips)
    await message.answer(
        "🎯 <b>1-QISM (LOT 1) YOPILISH MASOFASI (PIPLARDA)</b>\n"
        "Narx necha pip foydaga o'tganda Lot 1 yopilib, naqd foyda olinsin?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>30</code>, <code>40</code>, <code>50</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_pips_reply(),
    )


@router.message(SettingsState.p1_pips)
async def set_p1_pips_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean_pips(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p1_pips", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 1-qism (Lot 1) TP: <b>+{val:,.0f} pip</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("🎯 2-qism") | F.text.startswith("📏 2-qism"))
@router.message(F.text.startswith("🎯 2-qism") | F.text.startswith("📏 2-qism"))
async def ask_p2_pips(message: Message, state) -> None:
    await state.set_state(SettingsState.p2_pips)
    await message.answer(
        "🎯 <b>2-QISM (LOT 2) YOPILISH MASOFASI (PIPLARDA)</b>\n"
        "Narx necha pip foydaga o'tganda Lot 2 yopilsin (o'zimizning TP2)?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>60</code>, <code>80</code>, <code>100</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_pips_reply(),
    )


@router.message(SettingsState.p2_pips)
async def set_p2_pips_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean_pips(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p2_pips", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 2-qism (Lot 2) TP: <b>+{val:,.0f} pip</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("🔢 2-qism soni"))
@router.message(F.text.startswith("🔢 2-qism soni"))
async def ask_p2_count(message: Message, state) -> None:
    await state.set_state(SettingsState.p2_count)
    await message.answer(
        "🔢 <b>2-QISM LOTLAR SONI</b>\n"
        "2-qismda (TP gacha kutuvchi runner) nechta lot ochilsin?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>1</code>, <code>2</code>, <code>3</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_count_reply(),
    )


@router.message(SettingsState.p2_count)
async def set_p2_count_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean_count(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p2_count", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 2-qism lotlar soni: <b>{val} ta</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("📦 2-qism hajmi"))
@router.message(F.text.startswith("📦 2-qism hajmi"))
async def ask_p2_lot(message: Message, state) -> None:
    await state.set_state(SettingsState.p2_lot)
    await message.answer(
        "📦 <b>2-QISM HAR BIR LOT HAJMI</b>\n"
        "2-qismdagi har bir lot qancha hajmdan ochilsin?\n"
        "Pastdan tanlang yoki raqam yozing (masalan <code>0.01</code>, <code>0.02</code>):",
        parse_mode="HTML",
        reply_markup=kb.part_lot_reply(),
    )


@router.message(SettingsState.p2_lot)
async def set_p2_lot_val(message: Message, state) -> None:
    if message.text == "⬅️ Orqaga":
        return await choose_parts_menu(message, state)
    from app.services import lot_settings as _LS
    val = _LS.clean(message.text)
    async with async_session_factory() as session:
        await _LS.set_part_param(session, message.from_user.id, "p2_lot", val)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.parts_menu)
    await message.answer(
        f"✅ 2-qism lot hajmi: <b>{val:,.2f} lot</b> qilib belgilandi.\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text.startswith("🛡 Breakeven"))
@router.message(F.text.startswith("🛡 Breakeven"))
async def toggle_be(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        cfg = await _LS.get_parts_config(session, message.from_user.id)
        new_be = not cfg.get("be_enabled", True)
        await _LS.set_part_param(session, message.from_user.id, "be_enabled", new_be)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await message.answer(
        ("🛡 Breakeven <b>YOQILGAN</b>: 1-qism yopilgach, 2-qism Stop Loss'i kirish narxiga suriladi."
         if new_be else
         "⚠️ Breakeven <b>O'CHIRILDI</b>: 2-qism Stop Loss'i o'z joyida qoladi (retestga to'liq erkinlik).")
        + "\n\n" + _LS.summary_text(cfg),
        parse_mode="HTML",
        reply_markup=kb.lot_parts_reply(cfg),
    )


@router.message(SettingsState.parts_menu, F.text == "⬅️ Orqaga")
async def parts_menu_back(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us, cfg), parse_mode="HTML", reply_markup=kb.settings_reply(us, cfg=cfg))


@router.message(SettingsState.menu, F.text.startswith("🎚 Rejim"))
async def choose_mode(message: Message, state) -> None:
    await state.set_state(SettingsState.mode)
    await message.answer(
        "🎚 Signal rejimini tanlang:\n"
        "• <b>Aggressive</b> — 6.0+ ball (ko'proq signal)\n"
        "• <b>Balanced</b> — 7.0+ ball (tavsiya etiladi)\n"
        "• <b>Conservative</b> — 8.5+ ball (kam, lekin kuchli)",
        parse_mode="HTML",
        reply_markup=kb.mode_reply(),
    )


@router.message(SettingsState.mode, F.text.in_(_MODES))
async def set_mode(message: Message, state) -> None:
    mode = _MODES[message.text]
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
        if us:
            us.quality_mode = mode
            await session.commit()
        us = await _get_us(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(
        f"✅ Rejim <b>{mode}</b> ga o'zgartirildi.",
        parse_mode="HTML",
        reply_markup=kb.settings_reply(us),
    )


@router.message(SettingsState.menu, F.text.startswith(("✅ Faqat kuchli", "⬜ Faqat kuchli")))
async def toggle_strong(message: Message, state) -> None:
    await _toggle_flag(message, state, "strong_only")


@router.message(SettingsState.menu, F.text.startswith(("✅ BUY xabarlari", "⬜ BUY xabarlari")))
async def toggle_buy(message: Message, state) -> None:
    await _toggle_flag(message, state, "notify_buy")


@router.message(SettingsState.menu, F.text.startswith(("✅ SELL xabarlari", "⬜ SELL xabarlari")))
async def toggle_sell(message: Message, state) -> None:
    await _toggle_flag(message, state, "notify_sell")


async def _toggle_flag(message: Message, state, field: str) -> None:
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
        if us:
            setattr(us, field, not getattr(us, field))
            await session.commit()
        us = await _get_us(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us), parse_mode="HTML", reply_markup=kb.settings_reply(us))


@router.message(SettingsState.risk, F.text == "⬅️ Orqaga")
async def risk_back(message: Message, state) -> None:
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us), parse_mode="HTML",
                         reply_markup=kb.settings_reply(us))


@router.message(SettingsState.mode, F.text == "⬅️ Orqaga")
async def mode_back(message: Message, state) -> None:
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us), parse_mode="HTML", reply_markup=kb.settings_reply(us))


@router.message(SettingsState.menu, F.text == "⬅️ Orqaga")
async def settings_back(message: Message, state) -> None:
    await state.clear()
    await message.answer(
        "🏠 <b>Siz asosiy menyuga qaytdingiz.</b>\nPastdan bo'limni tanlang 👇",
        parse_mode="HTML",
        reply_markup=kb.main_menu_reply(message.from_user.id if message.from_user else None),
    )


# ================= v84: KIRISH NUQTASI (entry engine) =================
_ENTRY_WAIT = {f"\u23F1 Kutish {m} daqiqa": m for m in (15, 30, 60, 120)}
_ENTRY_COOL = {f"\U0001F6E1 Tanaffus {m} daqiqa": m for m in (0, 15, 30, 60)}


def _entry_text(vals: dict) -> str:
    on = bool(vals.get("entry_enabled", True))
    wait = int(vals.get("entry_wait_min", 60) or 60)   # v124: standart 60 daq
    cool = int(vals.get("entry_cool_min", 15) or 0)
    xato = "" if on else ""
    return (
        "\U0001F3AF <b>KIRISH NUQTASI</b> (entry engine)\n"
        "\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\u2501\n"
        f"Rejim: <b>{'YOQILGAN' if on else 'OCHIQ'}</b>\n"
        f"Kutish vaqti: <b>{wait} daqiqa</b>\n"
        f"Qarama-qarshi tomonga tanaffus: <b>{cool} daqiqa</b>\n"
        "\n<b>Nima qiladi:</b>\n"
        "\u2022 Signal kirish zonasini aytgan bo'lsa \u2014 bot hisoblamaydi, "
        "o'sha zona ishlatiladi.\n"
        "\u2022 Aytilmagan bo'lsa \u2014 bot bozor holatidan (5m/15m tayanch-"
        "qarshilik, EMA, diapazon) kirish nuqtasini o'zi hisoblaydi.\n"
        "\u2022 Narx o'sha zonaga KELGANDAGINA savdo ochiladi. Kelmasa \u2014 "
        "signal BEKOR, savdo ochilmaydi (0$ zarar, narx quvilmaydi).\n"
        "\u2022 Stop loss har doim qoladi (signal bersa o'sha, bermasa bot "
        "tuzilmadan hisoblaydi).\n"
        "\u2022 0.01 lot bilan ham risk balansning risk % idan oshsa \u2014 "
        "savdo ochilmaydi.\n"
        f"{xato}"
    )


@router.message(Command("kirish"))
async def cmd_entry(message: Message, state) -> None:
    """v84: /kirish — kirish nuqtasi rejimi va kutish muddati."""
    from app.services import entry_settings as ES
    async with async_session_factory() as session:
        vals = await ES.load(session)
    await state.set_state(SettingsState.entry)
    await message.answer(_entry_text(vals), parse_mode="HTML",
                         reply_markup=kb.entry_reply(vals))


@router.message(SettingsState.entry,
                F.text.startswith(("\U0001F535 Kirish rejimi", "\u26AA Kirish rejimi")))
async def toggle_entry_mode(message: Message, state) -> None:
    from app.services import entry_settings as ES
    async with async_session_factory() as session:
        vals = await ES.load(session)
        new = not bool(vals.get(ES.K_ENABLED, True))
        vals = await ES.save(session, **{ES.K_ENABLED: new})
    await state.set_state(SettingsState.entry)
    await message.answer(
        ("\U0001F3AF Kirish rejimi <b>YOQILGAN</b> \u2014 endi savdo faqat narx "
         "hisoblangan zonaga kelganda ochiladi."
         if new else
         "\u26A0\ufe0f Kirish rejimi <b>OCHIQ</b> \u2014 savdo signal kelishi "
         "bilan darhol bozordan ochiladi (eski xatti-harakat)."),
        parse_mode="HTML", reply_markup=kb.entry_reply(vals))


@router.message(SettingsState.entry, F.text.in_(tuple(_ENTRY_WAIT)))
async def set_entry_wait(message: Message, state) -> None:
    from app.services import entry_settings as ES
    m = _ENTRY_WAIT[message.text]
    async with async_session_factory() as session:
        vals = await ES.save(session, **{ES.K_WAIT: m})
    await message.answer(
        f"\u23F1 Kutish vaqti <b>{m} daqiqa</b>. Narx shu vaqt ichida kelmasa "
        "\u2014 signal bekor qilinadi (savdo ochilmaydi).",
        parse_mode="HTML", reply_markup=kb.entry_reply(vals))


@router.message(SettingsState.entry, F.text.in_(tuple(_ENTRY_COOL)))
async def set_entry_cool(message: Message, state) -> None:
    from app.services import entry_settings as ES
    m = _ENTRY_COOL[message.text]
    async with async_session_factory() as session:
        vals = await ES.save(session, **{ES.K_COOL: m})
    txt = (f"\U0001F6E1 Tanaffus <b>{m} daqiqa</b>: bir yo'nalishda STOP bo'lsa, "
           "shu vaqt ichida teskari yo'nalishdagi signal olinmaydi (flip-flop "
           "himoyasi)." if m else
           "\U0001F6E1 Flip-flop tanaffusi <b>o'chirildi</b> (0 daqiqa).")
    await message.answer(txt, parse_mode="HTML", reply_markup=kb.entry_reply(vals))


@router.message(SettingsState.entry, F.text == "\u2B05\uFE0F Orqaga")
async def entry_back(message: Message, state) -> None:
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us), parse_mode="HTML",
                         reply_markup=kb.settings_reply(us))


# ==============================================================
# ==============================================================
# v184: TAKE-PROFIT SOZLAMALARI (Lot 1 va Lot 2 uchun alohida)
# ==============================================================
@router.message(Command("tp"))
@router.message(Command("tp_nisbat"))
@router.message(SettingsState.menu, F.text.startswith("🎯 Take-Profit"))
@router.message(SettingsState.menu, F.text.startswith("🎯 TP nisbati"))
@router.message(SettingsState.menu, F.text.startswith("🎯 TP"))
async def open_tp_ratio_menu(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    p1_p = float(cfg.get("p1_pips", 40.0) or 40.0)
    p2_p = float(cfg.get("p2_pips", 80.0) or 80.0)
    await state.set_state(SettingsState.tp_ratio)
    await message.answer(
        "🎯 <b>TAKE-PROFIT SOZLAMALARI (LOT 1 VA LOT 2)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📌 <b>Joriy Take-Profit ko'rsatkichlari:</b>\n"
        f"• <b>1-qism (Lot 1) TP:</b> <code>+{p1_p:,.0f} pip</code> (birinchi foydani naqd qulflash)\n"
        f"• <b>2-qism (Lot 2) TP:</b> <code>+{p2_p:,.0f} pip</code> (asosiy trend foydasi)\n\n"
        "💡 <b>Qoidalar:</b>\n"
        "• <b>Stop Loss:</b> Faqat kanaldan kelgan signaldan olinadi (SL majburiy — sun'iy SL to'qilmaydi).\n"
        "• <b>Breakeven:</b> 1-qism yopilgach, 2-qism stopi darhol kirish narxiga suriladi.\n"
        "• <i>Eski TP nisbati (1:2.0, 1:2.5) bekor qilingan! Endi har bir lot o'zingiz sozlagan pipsda yopiladi.</i>\n\n"
        "O'zgartirish uchun pastdagi kerakli qismni tanlang 👇",
        parse_mode="HTML",
        reply_markup=kb.tp_parts_reply(p1_p, p2_p),
    )


@router.message(SettingsState.tp_ratio, F.text == "⬅️ Orqaga")
async def tp_ratio_back(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        us = await _get_us(session, message.from_user.id)
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    await state.set_state(SettingsState.menu)
    await message.answer(_settings_text(us, cfg), parse_mode="HTML",
                         reply_markup=kb.settings_reply(us, cfg=cfg))


@router.message(SettingsState.tp_ratio, F.text.startswith("🎯 1-qism"))
async def tp_ratio_choose_p1(message: Message, state) -> None:
    await ask_p1_pips(message, state)


@router.message(SettingsState.tp_ratio, F.text.startswith("🎯 2-qism"))
async def tp_ratio_choose_p2(message: Message, state) -> None:
    await ask_p2_pips(message, state)


@router.message(SettingsState.tp_ratio)
async def tp_ratio_invalid(message: Message, state) -> None:
    from app.services import lot_settings as _LS
    async with async_session_factory() as session:
        cfg = await _LS.get_parts_config(session, message.from_user.id)
    p1_p = float(cfg.get("p1_pips", 40.0) or 40.0)
    p2_p = float(cfg.get("p2_pips", 80.0) or 80.0)
    await message.answer(
        "⚠️ Iltimos, <b>1-qism (Lot 1)</b> yoki <b>2-qism (Lot 2)</b> TP tugmasini tanlang 👇",
        parse_mode="HTML",
        reply_markup=kb.tp_parts_reply(p1_p, p2_p),
    )
