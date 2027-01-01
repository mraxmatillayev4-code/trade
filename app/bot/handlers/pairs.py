# -*- coding: utf-8 -*-
"""v20: «📊 Juftliklar» — admin uchun kuzatiladigan juftliklarni qo'shish/o'chirish.

Oltin (XAUUSDT) o'chirilmaydi. Qo'shimcha juftliklar eng ko'pi 5 ta.
"""
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.access import is_admin
from app.services import pairs as P

router = Router(name="pairs")


class PairState(StatesGroup):
    adding = State()


_CANCEL = {"❌ Bekor", "/cancel", "bekor", "Bekor", "✖️ Bekor qilish"}


def _status_text() -> str:
    lines = ["📊 <b>Kuzatiladigan juftliklar</b>", ""]
    ok, _ = P.is_open(P.GOLD)
    lines.append(f"🥇 <b>XAUUSD</b> (asosiy, o'chirib bo'lmaydi) — {'🟢 ochiq' if ok else '🔴 yopiq'}")
    for s in P.extras():
        ok, _ = P.is_open(s)
        lines.append(f"• <b>{s}</b> — {'🟢 ochiq' if ok else '🔴 yopiq'}")
    if not P.extras():
        lines.append("• Qo'shimcha juftlik yo'q.")
    lines.append("")
    lines.append(f"Qo'shimcha: {len(P.extras())}/{P.MAX_EXTRA}")
    lines.append("Kripto (masalan BTC) doim ochiq. Boshqa juftliklar oltin jadvali bo'yicha.")
    return "\n".join(lines)


def _kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in P.extras():
        kb.button(text=f"➖ {s.replace('USDT', '')}", callback_data=f"pair:del:{s}")
    if len(P.extras()) < P.MAX_EXTRA:
        kb.button(text="➕ Yangi para qo'shish", callback_data="pair:add")
    kb.adjust(2)
    return kb.as_markup()


@router.message(F.text == "📊 Juftliklar")
async def pairs_menu(message: Message, state: FSMContext) -> None:
    uid = int(getattr(message.from_user, "id", 0) or 0)
    if not is_admin(uid):
        await message.answer("Bu bo'lim faqat admin uchun.")
        return
    await state.clear()
    await message.answer(_status_text(), parse_mode="HTML", reply_markup=_kb())


@router.callback_query(F.data == "pair:add")
async def pair_add_start(cb: CallbackQuery, state: FSMContext) -> None:
    if not is_admin(int(cb.from_user.id)):
        await cb.answer("Faqat admin", show_alert=True)
        return
    if len(P.extras()) >= P.MAX_EXTRA:
        await cb.answer(f"Eng ko'pi {P.MAX_EXTRA} ta", show_alert=True)
        return
    await state.set_state(PairState.adding)
    await cb.message.answer(
        "Qo'shmoqchi bo'lgan juftlik nomini yozing (masalan: <b>BTCUSDT</b>).\n"
        "Bekor qilish uchun: <b>❌ Bekor</b>",
        parse_mode="HTML",
    )
    await cb.answer()


@router.message(PairState.adding)
async def pair_add_input(message: Message, state: FSMContext) -> None:
    uid = int(getattr(message.from_user, "id", 0) or 0)
    if not is_admin(uid):
        await state.clear()
        return
    text = (message.text or "").strip()
    if text in _CANCEL:
        await state.clear()
        await message.answer("Bekor qilindi.", reply_markup=None)
        await message.answer(_status_text(), parse_mode="HTML", reply_markup=_kb())
        return
    ok, msg = await P.add(text)
    await state.clear()
    await message.answer(("✅ " if ok else "⚠️ ") + msg)
    await message.answer(_status_text(), parse_mode="HTML", reply_markup=_kb())


@router.callback_query(F.data.startswith("pair:del:"))
async def pair_delete(cb: CallbackQuery) -> None:
    if not is_admin(int(cb.from_user.id)):
        await cb.answer("Faqat admin", show_alert=True)
        return
    sym = cb.data.split(":", 2)[2]
    ok, msg = await P.remove(sym)
    await cb.answer(msg, show_alert=not ok)
    try:
        await cb.message.edit_text(_status_text(), parse_mode="HTML", reply_markup=_kb())
    except Exception:  # noqa: BLE001
        pass
