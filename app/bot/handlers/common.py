"""Asosiy menyu va /start."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, Filter
from aiogram.types import CallbackQuery, Message
from aiogram.dispatcher.event.bases import SkipHandler

from app.bot import keyboards as kb
from app.bot.texts import ABOUT, MENU_READY, WELCOME
from app.core.config import get_settings
from app.core.logging import get_logger
from sqlalchemy import select

logger = get_logger(__name__)

router = Router(name="common")

_SKIP_LOGIN = {
    "⬅️ Orqaga",
    "📡 Kanallar",
    "➕ Qo'shish",
    "➖ O'chirish",
    "🔎 Holat",
    "👤 Akkaunt",
    "🔥 Signallar",
    "📊 Bozor",
    "📚 Strategiyalar",
    "📈 Statistika",
    "💼 Hisob (paper)",
    "🔎 Jonli kuzatuv",
    "🏦 Broker",
    "🗓 Hisobotlar",
    "💰 Balansni o'rnatish",
    "🤖 Avto-trade: yoqish/o'chirish",
    "⚙️ Sozlamalar",
    "ℹ️ Ma'lumot",
    "☰ Menyu",
}


def _cancel_login(user_id: int | None) -> None:
    if not user_id:
        return
    try:
        from app.bot.handlers.channels import _login_tmp
        _login_tmp.pop(user_id, None)
    except Exception:  # noqa: BLE001
        pass




async def _menu_exit(message: Message, state: FSMContext) -> None:
    """v111: FSM holatida asosiy menyu tugmasi bosilsa — holatni yopib,
    ushbu xabar keyingi (menyu) handlerga o'tadi. Handler boshida chaqiriladi."""
    from app.bot.keyboards import is_menu_text
    if is_menu_text(getattr(message, "text", None)):
        try:
            await state.clear()
        finally:
            raise SkipHandler()


class _AccountFlow(Filter):
    """Faqat akkaunt wizard matni. /start, Orqaga, menyu tugmalari yutilmasin."""

    async def __call__(self, message: Message) -> bool:
        if message.from_user is None or not (message.text or "").strip():
            return False
        if getattr(message, "forward_origin", None) or getattr(message, "forward_from_chat", None):
            return False
        from app.core.access import is_admin
        if not is_admin(message.from_user.id):
            return False
        t = message.text.strip()
        low = t.lower()
        if t in _SKIP_LOGIN:
            return False
        if t.startswith("/") and not low.startswith("/akkaunt"):
            return False
        if "akkaunt" in low:
            return True
        try:
            from app.bot.handlers.channels import _login_tmp
            step = (_login_tmp.get(message.from_user.id) or {}).get("step")
        except Exception:  # noqa: BLE001
            step = None
        return bool(step)


@router.message(_AccountFlow())
async def account_flow_first(message: Message, state) -> None:
    from app.bot.handlers.channels import _login_tmp, account_start, account_wizard
    t = (message.text or "").strip()
    if "akkaunt" in t.lower():
        await account_start(message, state)
        return
    uid = message.from_user.id
    if not (_login_tmp.get(uid) or {}).get("step"):
        _login_tmp[uid] = {"step": "api_id"}
    await account_wizard(message, state)


@router.message(CommandStart())
async def cmd_start(message: Message, state) -> None:
    uid = message.from_user.id if message.from_user else None
    _cancel_login(uid)
    await state.clear()
    from app.core.access import claim_admin
    admin = await claim_admin(uid)
    if uid:
        try:
            from app.paper_trading.engine import PaperEngine
            from app.database.session import async_session_factory
            async with async_session_factory() as session:
                await PaperEngine().get_account(session, uid)
        except Exception:  # noqa: BLE001
            pass
    if not admin and uid:
        # v95: oddiy user — faqat kontakt tugma (ro'yxatda bo'lsa signal keladi)
        from app.services import access as _ACC
        from app.database.session import async_session_factory as _asf
        wl = False
        try:
            async with _asf() as session:
                wl = await _ACC.is_allowed(session, get_settings(), uid)
        except Exception:  # noqa: BLE001
            wl = False
        if wl:
            # v98: oddiy user — admin tugmalari YO'Q; faqat shaxsiy menyu
            _lim = ""
            try:
                from app.services import access as _ACC98
                from app.database.session import async_session_factory as _asf98
                async with _asf98() as session:
                    _rws = await _ACC98.rows(session)
                    _row = [r for r in _rws if int(r.user_id) == int(uid)]
                    if _row:
                        _lim = "\n" + _ACC98.row_text(_row[0])
            except Exception:  # noqa: BLE001
                _lim = ""
            _txt = ("\u2705 Siz signal ro\u2018yxatidasiz \u2014 yangi "
                    "signallar avtomatik keladi." + _lim +
                    "\n\nBoshqa buyruqlar yopiq. Siz uchun tugmalar:")
            await message.answer(_txt, parse_mode="HTML",
                                 reply_markup=kb.user_menu_reply())
            return
        _txt = ("\U0001F44B Siz <b>bepul rejimdasiz</b>: har 2 kunda 1 ta "
                "signal va uning natijasi keladi.\n\nTo\u2018liq signal "
                "olish uchun adminga yozing:")
        await message.answer(_txt, parse_mode="HTML",
                             reply_markup=kb.contact_admin_kb())
        return
    extra = ""
    if admin:
        extra = (
            "\n🔑 Siz <b>adminsiz</b>: 📡 Kanallar, akkaunt, holat, /access.\n"
            "Oddiy user faqat signal kartalarini ko'radi.\n"
        )
    await message.answer(
        MENU_READY + extra +
        "\n🤖 Avto-trade <b>yoqilgan</b> — yangi signallar virtual hisobda ochiladi.\n"
        "\n⌨️ Pastdagi klaviatura <b>yashirinadigan</b> — uni pastga surib yig'ib qo'ysangiz "
        "bo'ladi, xohlaganda qayta ochasiz.\n"
        "<i>Commandlar ro'yxati: input yonidagi ☰ (yoki «/» belgisi).</i>",
        parse_mode="HTML",
        reply_markup=kb.main_menu_reply(uid),
    )
    # v69: klaviaturani yashirish / qayta ochish tugmalari (xabar ostida)
    await message.answer(
        "⌨️ <b>Klaviatura boshqaruvi</b>",
        parse_mode="HTML", reply_markup=kb.menu_controls_kb(),
    )


@router.message(F.text == "☰ Menyu")
async def menu_button(message: Message, state) -> None:
    """v69: tugma klaviaturadan olib tashlandi, lekin eski klaviatura bilan
    yozganlar uchun handler qoldirilgan — xuddi /menu kabi ishlaydi."""
    await cmd_menu(message, state)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state) -> None:
    """Klaviatura yig'ilib qolgan bo'lsa: /menu qayta ochadi."""
    _cancel_login(message.from_user.id if message.from_user else None)
    await state.clear()
    uid = message.from_user.id if message.from_user else None
    await message.answer(
        "🏠 Siz asosiy menyuga qaytdingiz.\nPastdan bo'limni tanlang 👇",
        parse_mode="HTML",
        reply_markup=kb.main_menu_reply(uid),
    )
    await message.answer(
        "⌨️ <b>Klaviatura boshqaruvi</b>",
        parse_mode="HTML", reply_markup=kb.menu_controls_kb(),
    )


@router.callback_query(F.data == "menu:hide")
async def hide_menu(callback: CallbackQuery) -> None:
    """v69: pastdagi klaviaturani YASHIRADI (matn kiritish maydoni toza qoladi)."""
    try:
        await callback.message.edit_reply_markup(reply_markup=kb.reopen_menu_kb())
    except Exception:  # noqa: BLE001
        pass
    await callback.message.answer(
        "⌨️ Klaviatura yashirildi.\nQayta ochish: pastdagi <b>☰ Menyuni qayta ochish</b> "
        "yoki /menu.",
        parse_mode="HTML",
        reply_markup=kb.hide_reply_kb(),
    )
    await callback.answer("Klaviatura yashirildi")


@router.callback_query(F.data == "menu:reopen")
async def reopen_menu(callback: CallbackQuery) -> None:
    """Yig'ilgan klaviaturani qayta ochadi."""
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await callback.message.answer(
        "☰ Menyu ochildi. Bo'limni pastdan tanlang 👇",
        reply_markup=kb.main_menu_reply(callback.from_user.id if callback.from_user else None),
    )
    await callback.answer()


@router.message(F.text == "ℹ️ Ma'lumot")
async def about_message(message: Message) -> None:
    await message.answer(ABOUT, parse_mode="HTML")


@router.message(Command("news", "yangiliklar", ignore_case=True))
@router.message(F.text.in_(("📰 Yangiliklar", "Yangiliklar", "yangiliklar", "news", "News", "/news", "/yangiliklar")))
async def cmd_news(message: Message) -> None:
    """v192: /news va 📰 Yangiliklar tugmasi — AQSH iqtisodiy yangiliklar jadvali."""
    from app.services.news_filter import format_news_schedule
    try:
        txt = await format_news_schedule()
        await message.answer(txt, parse_mode="HTML")
    except Exception as exc:
        logger.warning("[CMD_NEWS] xato: %s", exc)
        await message.answer("⚠️ Yangiliklar jadvalini olishda xatolik yuz berdi. Iltimos keyinroq qayta urinib ko'ring.")


@router.callback_query(F.data == "msg:delete")
async def delete_message(callback: CallbackQuery) -> None:
    try:
        await callback.message.delete()
    except Exception:  # noqa: BLE001
        pass
    await callback.answer()


@router.callback_query(F.data == "menu:main")
async def show_main(callback: CallbackQuery) -> None:
    await callback.message.edit_text(WELCOME, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "menu:about")
async def show_about(callback: CallbackQuery) -> None:
    await callback.message.edit_text(ABOUT, reply_markup=kb.back_to_menu(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "menu:back")
async def generic_back(callback: CallbackQuery) -> None:
    await callback.message.edit_text(WELCOME, parse_mode="HTML")
    await callback.answer()


@router.message(Command("access"))
async def cmd_access(message: Message) -> None:
    """v97: signal ro'yxati.

    /access add ID                -> cheksiz
    /access add ID signal N       -> N ta signal limiti
    /access add ID kun N          -> N ta SIGNAL KUNI limiti
    /access limit ID signal N | kun N | cheksiz
    /access del ID  |  /access list  |  /access stat
    """
    from app.core.access import is_admin
    if message.from_user is None or not is_admin(message.from_user.id):
        await message.answer("\u26D4\uFE0F Faqat admin.", parse_mode="HTML",
                             reply_markup=kb.contact_admin_kb())
        return
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    parts = (message.text or "").split()
    act = (parts[1] if len(parts) > 1 else "list").lower()

    def _mode_val(ps: list[str]):
        """parts[3:]: ('signal'|'kun', N) yoki ('none', 0)."""
        if len(ps) > 4 and ps[3].lower() in ("signal", "kun") \
                and ps[4].lstrip("-").isdigit():
            return ("sig" if ps[3].lower() == "signal" else "day"), int(ps[4])
        return "none", 0

    async with _asf() as session:
        if act == "add" and len(parts) > 2:
            try:
                uid = int(parts[2])
            except (TypeError, ValueError):
                await message.answer(
                    "ID raqam bo'lsin: /access add 123456789 signal 5 "
                    "yoki /access add 123456789 kun 7")
                return
            mode, val = _mode_val(parts)
            ok = await _ACC.add_user(session, uid, message.from_user.id,
                                     mode=mode, value=val)
            lim = {"sig": f"{val} ta signal", "day": f"{val} signal kuni",
                   "none": "cheksiz"}[mode]
            await message.answer(
                ("\u2705 Qo'shildi: <code>%d</code> \u00b7 limit: %s"
                 % (uid, lim)) if ok
                else ("\u2139\uFE0F <code>%d</code> allaqachon ro'yxatda." % uid),
                parse_mode="HTML")
        elif act == "limit" and len(parts) > 2:
            try:
                uid = int(parts[2])
            except (TypeError, ValueError):
                await message.answer(
                    "ID raqam bo'lsin: /access limit 123456789 signal 5 "
                    "yoki /access limit 123456789 kun 7 yoki ... cheksiz")
                return
            if len(parts) > 3 and parts[3].lower() == "cheksiz":
                mode, val = "none", 0
            else:
                mode, val = _mode_val(parts)
            ok = await _ACC.set_limits(session, uid, mode=mode, value=val)
            lim = {"sig": f"{val} ta signal", "day": f"{val} signal kuni",
                   "none": "cheksiz"}[mode]
            await message.answer(
                ("\u2705 Limit: <code>%d</code> \u00b7 %s (hisob nolga tushdi)"
                 % (uid, lim)) if ok
                else ("\u2139\uFE0F <code>%d</code> ro'yxatda yo'q." % uid),
                parse_mode="HTML")
        elif act == "del" and len(parts) > 2:
            try:
                uid = int(parts[2])
            except (TypeError, ValueError):
                await message.answer("ID raqam bo'lsin: /access del 123456789")
                return
            ok = await _ACC.remove_user(session, uid)
            await message.answer(
                ("\u2705 O'chirildi: <code>%d</code> \u2014 signal to'xtadi." % uid)
                if ok else ("\u2139\uFE0F <code>%d</code> ro'yxatda yo'q edi." % uid),
                parse_mode="HTML")
        elif act == "stat":
            st = await _ACC.stats(session)
            await message.answer(_stats_text(st), parse_mode="HTML")
        else:
            rws = await _ACC.rows(session)
            if rws:
                lines = "\n".join("  \u2022 " + _ACC.row_text(r) for r in rws)
            else:
                lines = "  (bo'sh \u2014 hozircha faqat admin oladi)"
            await message.answer(
                "\U0001F4CB <b>Signal ro'yxati</b> (%d ta):\n%s\n\n"
                "Qo'shish: /access add ID signal N \u2014 yoki \u2014 "
                "/access add ID kun N\n"
                "Limit: /access limit ID signal N | kun N | cheksiz\n"
                "O'chirish: /access del ID  \u00b7  Soni: /access stat\n"
                "Menyu: \U0001F510 Access (ro'yxat) tugmasi"
                % (len(rws), lines), parse_mode="HTML")


# ============ v96/v97: ACCESS BOSHQARUVI (menyu tugmalari) ============
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup


class AccStates(StatesGroup):
    add_id = State()
    add_mode = State()      # tugmadan limit turi tanlanadi
    add_val = State()       # signal soni YOKI kun soni
    del_id = State()
    lim_id = State()
    lim_mode = State()
    lim_val = State()
    reset_id = State()
    bc_text = State()       # v98: hammaga xabar (matn/rasm/video/fayl)
    bc_btn = State()        # v98: inline tugma (MATN | URL)
    bc_confirm = State()


class AIChatState(StatesGroup):
    chatting = State()


def _acc_admin(message_from) -> bool:
    from app.core.access import is_admin
    return message_from is not None and is_admin(message_from.id)


async def _acc_list_text() -> str:
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        rows = await _ACC.rows(session)
    if not rows:
        return ("\U0001F4CB <b>Ro'yxat bo'sh</b> \u2014 hozircha signal faqat "
                "adminga boradi.\n\u2795 ID qo'shish tugmasi bilan qo'shing.")
    return ("\U0001F4CB <b>Signal ro'yxati</b> (%d ta):\n" % len(rows)
            + "\n".join(_ACC.row_text(r) for r in rows)
            + "\n\nLimit turi BITTA bo'ladi: signal soni YOKI kun soni. "
              "Kun limiti faqat signal berilgan kunlarni ayiradi.")


def _stats_text(st: dict) -> str:
    return ("\U0001F465 <b>Botdagi odamlar</b>\n"
            "  \u2022 Jami botga kirgan (/start bosgan): <b>%d</b>\n"
            "  \u2022 Signal ro'yxatida: <b>%d</b>\n"
            "  \u2022 Hozir signal oladi (limiti tugamagan): <b>%d</b>\n"
            "  \u2022 Limiti tugagan (signal to'xtagan): <b>%d</b>"
            % (int(st.get("db_users") or 0), int(st.get("list") or 0),
               int(st.get("active") or 0), int(st.get("stopped") or 0)))


@router.message(F.text == "\U0001F510 Access (ro'yxat)")
async def acc_menu_button(message: Message, state: FSMContext) -> None:
    if not _acc_admin(message.from_user):
        return
    await state.clear()
    await message.answer(await _acc_list_text(), parse_mode="HTML",
                         reply_markup=kb.access_menu_kb())


# ---------- v98: ODDIY USER — SHAXSIY HISOB ----------
@router.message(F.text == "\U0001F4CA Mening hisobim")
async def my_account_button(message: Message, state: FSMContext) -> None:
    """v98: limit + nechta signal olgan + g'alabalar + jami foyda (pip)."""
    if message.from_user is None:
        return
    uid = int(message.from_user.id)
    from app.services import access as _ACC
    from app.services import deliveries as _DLV
    from app.database.session import async_session_factory as _asf
    lim = None
    stats = {"received": 0, "closed": 0, "wins": 0, "pips": 0.0}
    try:
        async with _asf() as session:
            rws = await _ACC.rows(session)
            row = [r for r in rws if int(r.user_id) == uid]
            if row:
                lim = _ACC.row_text(row[0])
            stats = await _DLV.user_stats(session, uid)
    except Exception:  # noqa: BLE001
        pass
    wr = round(100.0 * stats["wins"] / stats["closed"]) if stats["closed"] else 0
    if lim:
        lim_line = "\U0001F511 Limit: " + lim
    else:
        lim_line = ("\U0001F511 Rejim: <b>bepul</b> \u2014 har 2 kunda "
                    "1 signal + natijasi")
    rec = int(stats["received"])
    wins = int(stats["wins"])
    pips = float(stats["pips"])
    wr_txt = f" ({wr}%)" if stats["closed"] else ""
    txt = ("\U0001F4CA <b>Mening hisobim</b>\n"
           + lim_line + "\n"
           + f"\U0001F4E8 Olingan signallar: <b>{rec}</b>\n"
           + f"\U0001F3C6 G\u2018alaba: <b>{wins}</b>{wr_txt}\n"
           + f"\U0001F4B0 Jami foyda: <b>{pips:+,.1f} pip</b>")
    await message.answer(txt, parse_mode="HTML",
                         reply_markup=kb.user_menu_reply())


@router.message(F.text == "\U0001F4DE Admin bilan bog'lanish")
async def contact_admin_button(message: Message, state: FSMContext) -> None:
    await message.answer(
        "\U0001F4DE Admin bilan bog\u2018lanish \u2014 quyidagi tugmani "
        "bosing:", reply_markup=kb.contact_admin_kb())


# ---------- v97: ODAMLAR SONI ----------
@router.message(F.text == "\U0001F465 Odamlar soni")
async def people_count_button(message: Message, state: FSMContext) -> None:
    if not _acc_admin(message.from_user):
        return
    await state.clear()
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        st = await _ACC.stats(session)
    await message.answer(_stats_text(st), parse_mode="HTML")


# ---------- v98: HAMMAGA XABAR (matn/rasm/video/fayl + inline tugma) ----------
@router.message(F.text == "\U0001F4E2 Hammaga xabar")
async def bc_start_button(message: Message, state: FSMContext) -> None:
    if not _acc_admin(message.from_user):
        return
    await state.set_state(AccStates.bc_text)
    await message.answer(
        "\U0001F4E2 <b>Hammaga xabar</b>\nNima yubormoqchisiz? <b>Matn, "
        "rasm, video yoki fayl</b> \u2014 shunchaki yuboring, bot uni "
        "BARCHA userlarga yetkazadi (start bosgan hamma + ro\u2018yxat + "
        "admin). Matnli xabarga <b>inline tugma</b> (havola) ham qo\u2018shsa "
        "bo\u2018ladi. Bekor: /start", parse_mode="HTML")


@router.message(AccStates.bc_text)
async def bc_text_in(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    is_media = bool(message.photo or message.video or message.document
                    or message.animation or message.audio or message.voice
                    or message.video_note or message.sticker)
    if message.text and message.text.strip():
        txt = message.text.strip()
        await state.update_data(bc_kind="text", bc=txt)
        prev = txt if len(txt) <= 400 else txt[:400] + "\u2026"
    elif is_media:
        await state.update_data(bc_kind="media",
                                bc_chat=message.chat.id,
                                bc_mid=message.message_id)
        cap = (message.caption or "").strip()
        prev = "\U0001F4CE Media xabar" + (f": {cap[:200]}" if cap else "")
    else:
        await message.answer("Matn, rasm, video yoki fayl yuboring.")
        return
    await state.set_state(AccStates.bc_confirm)
    from app.database import crud as _CRUD
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    n = 0
    try:
        from app.core.config import get_settings
        async with _asf() as session:
            ids = set(int(x) for x in await _ACC.allowed_ids(session))
            ids |= set(int(x) for x in await _CRUD.get_all_active_users(session))
            ids |= set(int(a) for a in (get_settings().admin_id_list or []))
            n = len(ids)
    except Exception:  # noqa: BLE001
        pass
    await message.answer(
        f"Quyidagi xabar <b>{n}</b> ta manzilga yuboriladi:\n\n{prev}",
        parse_mode="HTML", reply_markup=kb.bc_confirm_kb())


@router.callback_query(F.data == "bc:btn")
async def bc_btn_start(cb: CallbackQuery, state: FSMContext) -> None:
    if not _acc_admin(cb.from_user):
        await cb.answer("\u26D4\uFE0F")
        return
    st = await state.get_data()
    if st.get("bc_kind") != "text":
        await cb.answer("Tugma faqat MATNLI xabarga qo'shiladi.")
        return
    await state.set_state(AccStates.bc_btn)
    await cb.message.answer(
        "Inline tugma: <b>MATN | HAVOLA</b> ko\u2018rinishida yuboring.\n"
        "Masalan: <code>Bizning kanal | https://t.me/xxxx</code>",
        parse_mode="HTML")
    await cb.answer()


@router.message(AccStates.bc_btn)
async def bc_btn_in(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    raw = (message.text or "").strip()
    if "|" not in raw:
        await message.answer("Format: <code>MATN | https://havola</code>",
                             parse_mode="HTML")
        return
    a, b = raw.split("|", 1)
    a, b = a.strip(), b.strip()
    if not a or not b.startswith("http"):
        await message.answer("Havola http(s) bilan boshlansin.")
        return
    await state.update_data(bc_btn=a, bc_url=b)
    await state.set_state(AccStates.bc_confirm)
    st = await state.get_data()
    prev = str(st.get("bc") or "")
    prev = prev if len(prev) <= 300 else prev[:300] + "\u2026"
    await message.answer(
        f"Xabar + tugma «{a}» \u2192 {b}\n\n{prev}",
        reply_markup=kb.bc_confirm_kb())


@router.callback_query(F.data == "bc:yes")
async def bc_yes(cb: CallbackQuery, state: FSMContext) -> None:
    if not _acc_admin(cb.from_user):
        await cb.answer("\u26D4\uFE0F Faqat admin.")
        return
    st = await state.get_data()
    kind = str(st.get("bc_kind") or "text")
    txt = str(st.get("bc") or "")
    btn = str(st.get("bc_btn") or "")
    url = str(st.get("bc_url") or "")
    chat = st.get("bc_chat")
    mid = st.get("bc_mid")
    await state.clear()
    import asyncio as _aio
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from app.database import crud as _CRUD
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    targets: list[int] = []
    try:
        from app.core.config import get_settings
        async with _asf() as session:
            ids = set(int(x) for x in await _ACC.allowed_ids(session))
            ids |= set(int(x) for x in await _CRUD.get_all_active_users(session))
            ids |= set(int(a) for a in (get_settings().admin_id_list or []))
        targets = sorted(ids)
    except Exception:  # noqa: BLE001
        targets = []
    markup = None
    if kind == "text" and btn and url:
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=btn, url=url)]])
    sent = 0
    failed = 0
    for t in targets:
        try:
            if kind == "media" and chat is not None and mid is not None:
                await cb.bot.copy_message(chat_id=int(t),
                                          from_chat_id=int(chat),
                                          message_id=int(mid))
            elif kind == "text" and txt:
                await cb.bot.send_message(int(t), txt, reply_markup=markup)
            else:
                failed += 1
                continue
            sent += 1
        except Exception:  # noqa: BLE001
            failed += 1
        await _aio.sleep(0.05)
    await cb.message.edit_text(
        "\u2705 Xabar yuborildi: <b>%d</b> ta manzil \u00b7 xato: %d"
        % (sent, failed), parse_mode="HTML")
    await cb.answer("Yuborildi: %d" % sent)


@router.callback_query(F.data == "bc:no")
async def bc_no(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    try:
        await cb.message.edit_text("\u274C Xabar yuborish bekor qilindi.")
    except Exception:  # noqa: BLE001
        pass
    await cb.answer("Bekor")


# ---------- ACCESS inline menyu ----------
@router.callback_query(F.data == "acc:menu")
@router.callback_query(F.data == "acc:list")
async def acc_cb_list(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.edit_text(await _acc_list_text(), parse_mode="HTML",
                               reply_markup=kb.access_menu_kb())
    await cb.answer()


@router.callback_query(F.data == "acc:close")
async def acc_cb_close(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    try:
        await cb.message.delete_reply_markup()
    except Exception:  # noqa: BLE001
        pass
    await cb.answer("Yopildi")


@router.callback_query(F.data == "acc:add")
async def acc_cb_add(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AccStates.add_id)
    await cb.message.answer("\u2795 <b>User ID</b> yuboring (raqam):",
                            parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:del")
async def acc_cb_del(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AccStates.del_id)
    await cb.message.answer("\u2796 O'chiriladigan <b>User ID</b> ni yuboring:",
                            parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:limit")
async def acc_cb_limit(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AccStates.lim_id)
    await cb.message.answer("\u270F\uFE0F Limit qo'yiladigan <b>User ID</b> "
                            "ni yuboring:", parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:reset")
async def acc_cb_reset(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AccStates.reset_id)
    await cb.message.answer("\U0001F504 Ishlatilgan hisobni nolga qo'yiladigan "
                            "<b>User ID</b> ni yuboring:", parse_mode="HTML")
    await cb.answer()


def _parse_int(txt: str | None):
    try:
        return int(str(txt or "").strip())
    except (TypeError, ValueError):
        return None


# ---- QO'SHISH: ID -> limit turi -> son ----
@router.message(AccStates.add_id)
async def acc_add_id(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    uid = _parse_int(message.text)
    if not uid:
        await message.answer("Raqam yuboring, masalan: <code>123456789</code>",
                             parse_mode="HTML")
        return
    await state.update_data(uid=uid)
    await state.set_state(AccStates.add_mode)
    await message.answer(
        "ID <code>%d</code>: limit turini tanlang \u2014 YOKI signal soni "
        "YOKI kun soni (ikkalasi bir vaqtda bo'lmaydi):" % uid,
        parse_mode="HTML", reply_markup=kb.acc_mode_kb("add"))


@router.callback_query(F.data == "acc:add:sig")
async def acc_add_mode_sig(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    if not st.get("uid"):
        await cb.answer("Avval \u2795 ID qo'shish dan boshlang.")
        return
    await state.update_data(mode="sig")
    await state.set_state(AccStates.add_val)
    await cb.message.answer("<b>Nechta signal</b> beriladi? (musbat raqam)",
                            parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:add:day")
async def acc_add_mode_day(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    if not st.get("uid"):
        await cb.answer("Avval \u2795 ID qo'shish dan boshlang.")
        return
    await state.update_data(mode="day")
    await state.set_state(AccStates.add_val)
    await cb.message.answer(
        "<b>Necha kun</b>? (musbat raqam) \u2014 faqat signal BERILGAN kunlar "
        "hisoblanadi, signal bo'lmagan kun ayirilmaydi.", parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:add:none")
async def acc_add_mode_none(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    uid = st.get("uid")
    if not uid:
        await cb.answer("Avval \u2795 ID qo'shish dan boshlang.")
        return
    await state.clear()
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.add_user(session, int(uid), cb.from_user.id,
                                 mode="none", value=0)
    await cb.message.answer(
        ("\u2705 Qo'shildi: <code>%s</code> \u00b7 limit: cheksiz" % uid)
        if ok else ("\u2139\uFE0F <code>%s</code> allaqachon ro'yxatda." % uid),
        parse_mode="HTML", reply_markup=kb.access_menu_kb())
    await cb.answer()


@router.message(AccStates.add_mode)
async def acc_add_mode_wait(message: Message, state: FSMContext) -> None:
    await message.answer("Limit turini pastdagi TUGMALARDAN tanlang.",
                         reply_markup=kb.acc_mode_kb("add"))


@router.message(AccStates.add_val)
async def acc_add_val(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    n = _parse_int(message.text)
    if n is None or n <= 0:
        await message.answer("Musbat raqam yuboring (masalan: 5). Cheksiz "
                             "bo'lsa \u2014 bekor qilib, \u267E\uFE0F tanlang.")
        return
    st = await state.get_data()
    await state.clear()
    mode = str(st.get("mode") or "sig")
    uid = int(st.get("uid") or 0)
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.add_user(session, uid, message.from_user.id,
                                 mode=mode, value=n)
    lim = (f"{n} ta signal" if mode == "sig" else f"{n} signal kuni")
    if ok:
        await message.answer(f"\u2705 Qo'shildi: <code>{uid}</code> \u00b7 "
                             f"limit: {lim}", parse_mode="HTML",
                             reply_markup=kb.access_menu_kb())
    else:
        await message.answer(f"\u2139\uFE0F <code>{uid}</code> allaqachon "
                             "ro'yxatda \u2014 \u270F\uFE0F Limit bilan "
                             "o'zgartiring.", parse_mode="HTML",
                             reply_markup=kb.access_menu_kb())


# ---- O'CHIRISH ----
@router.message(AccStates.del_id)
async def acc_del_id(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    uid = _parse_int(message.text)
    await state.clear()
    if not uid:
        await message.answer("Raqam yuboring.")
        return
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.remove_user(session, uid)
    await message.answer(
        (f"\u2705 O'chirildi: <code>{uid}</code> \u2014 signal to'xtadi." if ok
         else f"\u2139\uFE0F <code>{uid}</code> ro'yxatda yo'q edi."),
        parse_mode="HTML", reply_markup=kb.access_menu_kb())


# ---- LIMIT: ID -> tur -> son ----
@router.message(AccStates.lim_id)
async def acc_lim_id(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    uid = _parse_int(message.text)
    if not uid:
        await message.answer("Raqam yuboring.")
        return
    await state.update_data(uid=uid)
    await state.set_state(AccStates.lim_mode)
    await message.answer(
        "ID <code>%d</code>: yangi limit turi \u2014 YOKI signal soni YOKI kun "
        "soni (eskisi tozalanadi, hisob nolga tushadi):" % uid,
        parse_mode="HTML", reply_markup=kb.acc_mode_kb("lim"))


@router.message(AccStates.lim_mode)
async def acc_lim_mode_wait(message: Message, state: FSMContext) -> None:
    await message.answer("Limit turini pastdagi TUGMALARDAN tanlang.",
                         reply_markup=kb.acc_mode_kb("lim"))


@router.callback_query(F.data == "acc:lim:sig")
async def acc_lim_mode_sig(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    if not st.get("uid"):
        await cb.answer("Avval \u270F\uFE0F Limit dan boshlang.")
        return
    await state.update_data(mode="sig")
    await state.set_state(AccStates.lim_val)
    await cb.message.answer("Yangi <b>signal soni</b>? (musbat raqam)",
                            parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:lim:day")
async def acc_lim_mode_day(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    if not st.get("uid"):
        await cb.answer("Avval \u270F\uFE0F Limit dan boshlang.")
        return
    await state.update_data(mode="day")
    await state.set_state(AccStates.lim_val)
    await cb.message.answer("Yangi <b>kun soni</b>? (faqat signal berilgan "
                            "kunlar hisoblanadi)", parse_mode="HTML")
    await cb.answer()


@router.callback_query(F.data == "acc:lim:none")
async def acc_lim_mode_none(cb: CallbackQuery, state: FSMContext) -> None:
    st = await state.get_data()
    uid = st.get("uid")
    if not uid:
        await cb.answer("Avval \u270F\uFE0F Limit dan boshlang.")
        return
    await state.clear()
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.set_limits(session, int(uid), mode="none")
    await cb.message.answer(
        (f"\u2705 <code>{uid}</code> limiti olib tashlandi \u2014 cheksiz.")
        if ok else (f"\u2139\uFE0F <code>{uid}</code> ro'yxatda yo'q."),
        parse_mode="HTML", reply_markup=kb.access_menu_kb())
    await cb.answer()


@router.message(AccStates.lim_val)
async def acc_lim_val(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    n = _parse_int(message.text)
    if n is None or n <= 0:
        await message.answer("Musbat raqam yuboring (masalan: 5).")
        return
    st = await state.get_data()
    await state.clear()
    mode = str(st.get("mode") or "sig")
    uid = int(st.get("uid") or 0)
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.set_limits(session, uid, mode=mode, value=n)
    lim = (f"{n} ta signal" if mode == "sig" else f"{n} signal kuni")
    await message.answer(
        (f"\u2705 Limit yangilandi: <code>{uid}</code> \u00b7 {lim} "
         "(hisob nolga tushdi)") if ok
        else (f"\u2139\uFE0F <code>{uid}</code> ro'yxatda yo'q."),
        parse_mode="HTML", reply_markup=kb.access_menu_kb())


# ---- HISOBNI NOLGA ----
@router.message(AccStates.reset_id)
async def acc_reset_id(message: Message, state: FSMContext) -> None:
    await _menu_exit(message, state)
    uid = _parse_int(message.text)
    await state.clear()
    if not uid:
        await message.answer("Raqam yuboring.")
        return
    from app.services import access as _ACC
    from app.database.session import async_session_factory as _asf
    async with _asf() as session:
        ok = await _ACC.set_limits(session, uid, reset_used=True)
    await message.answer(
        (f"\u2705 <code>{uid}</code> hisobi nolga tushdi (signal va kun)." if ok
         else f"\u2139\uFE0F <code>{uid}</code> ro'yxatda yo'q."),
        parse_mode="HTML", reply_markup=kb.access_menu_kb())


# ================= v102: AI BILAN SUHBAT (admin) =================
_AI_MEM: dict = {}


async def _ai_context(session, uid: int | None = None, prompt: str = "") -> str:
    """Botning HOZIRGI holati — Gemini javobi shunga asoslansin."""
    if uid is None:
        try:
            from app.core.config import get_settings
            admin_ids = get_settings().admin_id_list
            uid = int(admin_ids[0]) if admin_ids else 0
        except Exception:
            uid = 0
    parts = []
    try:
        from app.services import local_ai
        v_info = getattr(local_ai, "VERSION_INFO", None)
        if v_info:
            ch_list = " | ".join(v_info.get("changes", []))
            parts.append(
                f"Oxirgi rasmiy tizim yangilanishi: {v_info.get('version')} "
                f"(Sana: {v_info.get('date')}, Nomi: '{v_info.get('title')}'). "
                f"Ushbu yangilanishda kiritilgan HAQIQIY o'zgarishlar ro'yxati: [{ch_list}]"
            )
        else:
            parts.append(f"versiya: {local_ai.__version__}")
    except Exception:  # noqa: BLE001
        pass

    # 1.1 Sana va Vaqt (Toshkent vaqti)
    try:
        from datetime import datetime, timedelta
        try:
            from app.core.timeuz import LOCAL_TZ
        except ImportError:
            from app.core.timeuz import TASHKENT as LOCAL_TZ
        now_uz = datetime.now(LOCAL_TZ)
        weekdays_uz = {
            0: "Dushanba",
            1: "Seshanba",
            2: "Chorshanba",
            3: "Payshanba",
            4: "Juma",
            5: "Shanba",
            6: "Yakshanba",
        }
        w_idx = now_uz.weekday()
        weekday_uz = weekdays_uz.get(w_idx, "")
        today_str = now_uz.strftime("%Y-%m-%d")
        yesterday_str = (now_uz - timedelta(days=1)).strftime("%Y-%m-%d")
        parts.append(
            f"Joriy Toshkent vaqti: {now_uz.strftime('%Y-%m-%d %H:%M:%S')}, "
            f"Bugungi sana: {today_str} ({weekday_uz}), Kechagi sana: {yesterday_str}, "
            f"Hafta kuni: BUGUN {weekday_uz.upper()}!"
        )

        # Xalqaro bozor taqvimi va bayramlar (v195)
        if now_uz.month == 12 and now_uz.day == 25:
            parts.append(
                "BOZOR TAQVIMI VA HOLATI: Bugun 25-dekabr — XALQARO ROJDESTVO (CHRISTMAS DAY) BAYRAMI! "
                "Butun dunyo moliya birjalari (Forex, Oltin / XAUUSD, banklar, Exness va brokerlar) "
                "Rojdestvo bayrami sababli 100% DAM OLISH KUNIDA (YOPILGAN). Shanba va yakshanba ham hafta oxiri bo'lgani sababli, "
                "bozor DUSHANBA kuni tongda qayta ochiladi. "
                "Foydalanuvchi 'nega bozor yopildi', 'juma kuni bozor nega ishlamayapti' deb so'rasa, "
                "aynan bugun 25-dekabr Rojdestvo bayrami sababli barcha xalqaro birjalar dam olayotganini va bozor dushanbagacha yopiqligini to'liq tushuntir!"
            )
        elif now_uz.month == 1 and now_uz.day == 1:
            parts.append(
                "BOZOR TAQVIMI VA HOLATI: Bugun 1-yanvar — YANGI YIL BAYRAMI! Barcha xalqaro birjalar va Forex/Oltin bozorlari yopiq."
            )
        elif w_idx in (5, 6):
            parts.append(
                f"BOZOR TAQVIMI VA HOLATI: Bugun {weekday_uz} — dam olish kuni (Weekend). Forex va Oltin bozorlari yopiq, dushanba tongda ochiladi."
            )
        elif w_idx == 4:
            parts.append(
                "BOZOR TAQVIMI VA HOLATI: Bugun JUMA — haftaning so'nggi savdo kuni. Kechasi bozor weekend'ga yopiladi."
            )
    except Exception:
        pass

    # 1.15 Jonli Ob-havo ma'lumotlari (Open-Meteo API)
    if prompt:
        try:
            from app.services.weather import fetch_live_weather_for_prompt
            w_info = await fetch_live_weather_for_prompt(prompt)
            if w_info:
                parts.append(w_info)
        except Exception as _w_err:
            logger.debug("[AI CONTEXT] weather err: %s", _w_err)

    # 1.2 Bot Adminlari va Ruxsatlar (v177/v179)
    try:
        from app.core import access as _core_acc
        from app.database.models.user import User
        user_rows = list((await session.scalars(select(User))).all())
        u_map = {u.id: (u.full_name, u.username) for u in user_rows if u.id}

        sup_id = _core_acc.super_admin_id()
        adm_list = _core_acc.list_admins()
        adm_str_list = []
        for a in adm_list:
            aid = a['id']
            nm, un = u_map.get(aid, (None, None))
            u_tag = f" (@{un})" if un else ""
            adm_str_list.append(
                f"ID:{aid}{u_tag} ({'👑 SUPER-ADMIN' if a.get('role') == 'super' else '🛡 ADMIN'})"
            )
        parts.append(
            f"Bot Adminlari: Asosiy Super-Admin (Xo'jayin): {sup_id} (👑 Super-Admin — asosiy xo'jayin, o'chirilmaydi); "
            f"Barcha adminlar ro'yxati: [{', '.join(adm_str_list)}]"
        )

        from app.database.models.access import AccessUser
        w_users = list((await session.scalars(
            select(AccessUser).order_by(AccessUser.added_at.desc())
        )).all())
        if w_users:
            w_strs = []
            for u in w_users[:10]:
                nm, un = u_map.get(u.user_id, (None, None))
                u_tag = f" (@{un})" if un else ""
                w_strs.append(f"ID:{u.user_id}{u_tag}")
            parts.append(f"Signal oluvchi whitelist foydalanuvchilar ({len(w_users)} ta): [{', '.join(w_strs)}]")
        else:
            parts.append("Signal oluvchi whitelist foydalanuvchilar: hozircha qo'shimcha kiritilmagan (asosiy signal oluvchi Super-Admin)")
    except Exception:
        pass

    # 2. XAUUSD Jonli Narxi (v159: Exness MT5 va spot kesh kafolatlangan)
    try:
        from app.services.broker_exness import get_cached_exness_price
        px = get_cached_exness_price("XAUUSD")
        if not px or px <= 0:
            from app.services.broker import get_live_broker_price
            _lp = await get_live_broker_price(session, "XAUUSD")
            if _lp and _lp.get("mid"):
                px = float(_lp["mid"])
        if not px or px <= 0:
            from app.market import spot_quote as _SQ
            _sp = _SQ.last_spot(60.0)
            if _sp and _sp.get("mid"):
                px = float(_sp["mid"])
        if px and px > 0:
            parts.append(f"Hozirgi XAUUSD (Oltin) MT5 jonli narxi: {px:,.2f}$ (Exness real narxi — foydalanuvchiga faqat shu narxni ayt!)")
    except Exception:
        pass

    # 3. Real Exness broker hisobi va to'liq ma'lumotlari (v174: asosiy hisob)
    _has_real_broker = False
    try:
        from app.services import broker as _brk
        b_cfg = await _brk.load_cfg(session)
        if _brk.is_ready(b_cfg):
            _has_real_broker = True
            login_num = str(b_cfg.get("login") or "").strip()
            b_bal = float(b_cfg.get("balance") or 0.0)
            b_eq = float(b_cfg.get("equity") or b_bal)
            b_free = float(b_cfg.get("free_margin") or b_bal)
            b_lev = b_cfg.get("leverage") or 100
            b_srv = str(b_cfg.get("server") or "Exness-MT5")
            b_poss = b_cfg.get("positions") or []
            mt5_history = []

            if _brk.is_exness(b_cfg):
                try:
                    from app.services.broker_exness_exec import _fresh_bridge
                    _br = _fresh_bridge(b_cfg)
                    if _br:
                        import asyncio
                        # v208: Ulanishni tekshirish (5s gacha kutish)
                        try:
                            await asyncio.wait_for(_br.ensure_connected(), timeout=5.0)
                        except Exception as conn_err:
                            logger.debug("[AI_CTX] Exness ensure_connected: %s", conn_err)

                        # Parallel tarzda jonli hisob, ochiq pozitsiyalar va bitimlar tarixini olish
                        async def _get_acc():
                            try:
                                return await asyncio.wait_for(_br.account_info(), timeout=4.0)
                            except Exception:
                                return None

                        async def _get_poss():
                            try:
                                return await asyncio.wait_for(_br.positions(), timeout=4.0)
                            except Exception:
                                return None

                        async def _get_hist():
                            try:
                                return await asyncio.wait_for(_br.history_deals(limit=100), timeout=6.0)
                            except Exception:
                                return None

                        _res_acc, _res_poss, _res_hist = await asyncio.gather(
                            _get_acc(), _get_poss(), _get_hist()
                        )

                        if _res_acc and _res_acc.get("balance") is not None and float(_res_acc["balance"]) > 0:
                            b_bal = float(_res_acc["balance"])
                            b_eq = float(_res_acc.get("equity") or b_bal)
                            b_free = float(_res_acc.get("free_margin") or b_free)

                        if _res_poss is not None and isinstance(_res_poss, list):
                            b_poss = _res_poss

                        if _res_hist is not None and isinstance(_res_hist, list):
                            mt5_history = _res_hist
                except Exception:
                    pass

            # v208: Agar mt5_history bo'sh bo'lsa, davr bo'yicha deallarni sinab ko'ramiz
            if not mt5_history and _brk.is_exness(b_cfg):
                try:
                    from app.services.reports import _exness_deals_for_period
                    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                    now_utc = _dt.now(_tz.utc)
                    start_today_utc = (now_utc - _td(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
                    _period_deals = await asyncio.wait_for(
                        _exness_deals_for_period(session, start_today_utc, now_utc), timeout=4.0
                    )
                    if _period_deals:
                        mt5_history = _period_deals
                except Exception:
                    pass

            # Bazadagi oxirgi yopilgan bitimlar (PaperPosition - FAQAT alohida virtual qism uchun!)
            db_closed = []
            try:
                from app.database.models.paper import PaperPosition
                from app.core.enums import PaperStatus
                db_closed = list((await session.scalars(
                    select(PaperPosition)
                    .where(PaperPosition.status == PaperStatus.CLOSED.value)
                    .order_by(PaperPosition.id.desc())
                    .limit(6)
                )).all())
            except Exception:
                pass

            # Ochiq bitimlar
            if b_poss:
                tot_floating = sum(float(p.get("profit") or 0.0) for p in b_poss)
                poss_str = f"Ochiq MT5 bitimlari ({len(b_poss)} ta, JAMI SUZUVCHI PnL={tot_floating:+.2f}$, Equity={b_eq:.2f}$): " + "; ".join(
                    f"#{p.get('ticket')} {p.get('symbol')} {p.get('type')} {p.get('lot')} lot (kirish={p.get('price')}, PnL={p.get('profit', 0):+.2f}$)"
                    for p in b_poss[:8]
                )
            else:
                poss_str = "Ochiq MT5 bitimlari: hozirda ochiq bitim yo'q (bo'sh, 0 ta)"

            # v208: Real Exness MT5 bitimlar tarixini BUGUNGI va OLDINGI kunlarga ajratish
            today_deals_parts = []
            past_deals_parts = []
            today_pnl = 0.0
            today_wins = 0
            today_losses = 0

            from datetime import datetime
            from app.core.timeuz import TASHKENT
            today_d = datetime.now(TASHKENT).date()

            if mt5_history:
                for h in mt5_history:
                    sym = str(h.get('symbol') or "").strip()
                    lot = float(h.get('lot') or 0.0)
                    profit = float(h.get('profit', 0.0) or 0.0)
                    h_type = str(h.get('type') or "").upper()
                    h_entry = str(h.get('entry') or "").upper().strip()

                    # Kirish (IN) buyruqlarini (0.00$) yopilgan bitim deb hisoblamaslik!
                    if h_entry in ("0", "IN", "ENTRY_IN") and profit == 0.0:
                        continue

                    t_ts = float(h.get('time') or 0.0)
                    deal_d = None
                    time_str = ""
                    if t_ts > 0:
                        try:
                            dt_local = datetime.fromtimestamp(t_ts, TASHKENT)
                            deal_d = dt_local.date()
                            time_str = dt_local.strftime("[%H:%M] ")
                        except Exception:
                            pass

                    tkt = h.get('ticket') or h.get('order') or ""
                    tkt_str = f"#{tkt} " if tkt else ""

                    if sym and lot > 0 and h_type in ("BUY", "SELL"):
                        open_p = float(h.get('open_price') or 0.0)
                        close_p = float(h.get('close_price') or h.get('price') or 0.0)
                        px_txt = f"kirish={open_p:.2f}, chiqish={close_p:.2f}" if open_p > 0 and close_p > 0 else (f"chiqish={close_p:.2f}" if close_p > 0 else "")
                        px_str = f" ({px_txt})" if px_txt else ""
                        status_emo = "🟢 Yutuq" if profit > 0.01 else ("🔴 Zarar" if profit < -0.01 else "⚪️ BE")
                        deal_line = f"{time_str}{tkt_str}{sym} {h_type} {lot} lot{px_str} -> {profit:+.2f}$ ({status_emo})"

                        if deal_d == today_d:
                            today_deals_parts.append(deal_line)
                            today_pnl += profit
                            if profit > 0.01:
                                today_wins += 1
                            elif profit < -0.01:
                                today_losses += 1
                        else:
                            past_deals_parts.append(deal_line)
                    elif h_type == "BALANCE" or not sym:
                        # Demo boshlang'ich balans resetlarini filtrlash (+-1,000,000,000$)
                        if 0.05 <= abs(profit) < 10_000_000:
                            bal_line = f"{time_str}Depozit/Yechish: {profit:+.2f}$"
                            if deal_d == today_d:
                                today_deals_parts.append(bal_line)
                            else:
                                past_deals_parts.append(bal_line)

            if today_deals_parts:
                today_str = (
                    f"BUGUNGI YOPILGAN REAL EXNESS BITIMLARI (Jami: {len(today_deals_parts)} ta bitim, "
                    f"Bugungi sof PnL: {today_pnl:+.2f} USD | Yutuq: {today_wins} ta, Zarar: {today_losses} ta): "
                    + "; ".join(today_deals_parts[:25])
                )
            else:
                today_str = f"BUGUNGI YOPILGAN REAL EXNESS BITIMLARI: Bugun ({today_d}) Exness hisobida hali birorta ham yopilgan bitim yo'q (0 ta)."

            if past_deals_parts:
                past_str = " | Oldingi kunlardagi yopilgan bitimlar: " + "; ".join(past_deals_parts[:10])
            else:
                past_str = " | Oldingi kunlardagi bitimlar tarixi bo'sh"

            parts.append(
                f"Ulangan REAL Exness hisobi ma'lumotlari: login={login_num}, server={b_srv}, "
                f"balans={b_bal:,.2f} USD, equity={b_eq:,.2f} USD, erkin marja={b_free:,.2f} USD, yelkasi (leverage)=1:{b_lev} | "
                f"{poss_str} | {today_str}{past_str}"
            )

            # v208: Virtual paper trading bitimlari FAQAT alohida qism sifatida ko'rsatiladi (Exness ga aralashtirilmaydi!)
            if db_closed:
                p_parts = []
                for p in db_closed[:4]:
                    lot_sz = round(float(p.qty_total or 0.0) / 100.0, 2)
                    pnl_val = float(p.realized_pnl or 0.0)
                    p_parts.append(
                        f"{p.symbol} {p.direction} {lot_sz} lot -> {pnl_val:+.2f}$ ({p.close_reason or 'yopildi'})"
                    )
                parts.append(
                    "Botning ichki VIRTUAL Paper Trading (Demo test) tarixi (DIQQAT: Bu REAL Exness hisobi EMAS, botning ichki test simulyatsiyasi!): "
                    + "; ".join(p_parts)
                )
        else:
            parts.append("Ulangan Exness hisobi: broker ulanmagan yoki sozlanmagan")
    except Exception:
        pass

    # 4. Lot sozlamalari (jonli bazadan)
    try:
        from app.services.lot_settings import get_parts_config
        cfg = await get_parts_config(session, uid)
        p2_pips_val = float(cfg.get("p2_pips", 80.0) or 80.0)
        parts.append(
            f"Yangi Savdo va TP sozlamalari: 1-qism (Lot 1) = {cfg['p1_count']}x {cfg['p1_lot']:,.2f} lot (TP1 = +{cfg['p1_pips']:,.0f} pip), "
            f"2-qism (Lot 2) = {cfg['p2_count']}x {cfg['p2_lot']:,.2f} lot (TP2 = +{p2_pips_val:,.0f} pip), "
            f"Breakeven = {'YOQILGAN' if cfg.get('be_enabled', True) else 'O`CHIQ'}, "
            "Stop Loss = Faqat kanaldan kelgan signaldan olinadi (SL majburiy, SL aytilmagan signallarda savdo ochilmaydi!), "
            "Eski TP nisbati (1:2.0, R:R) butunlay bekor qilingan va unutilgan — har bir lot o'z pipsi bo'yicha mustaqil yopiladi!"
        )
    except Exception:
        pass

    # 4.1. Kirish va limit sozlamalari (jonli bazadan)
    try:
        from app.services import entry_settings as _ES
        es_vals = await _ES.load(session)
        entry_wait = int(es_vals.get(_ES.K_WAIT, 60))
        entry_cool = int(es_vals.get(_ES.K_COOL, 15))
        entry_on = bool(es_vals.get(_ES.K_ENABLED, True))
        parts.append(
            f"Kirish sozlamalari: Kirishni kutish vaqti = {entry_wait} daqiqa, Cooldown = {entry_cool} daqiqa, "
            f"Limit kirish rejimi = {'YOQILGAN' if entry_on else 'OCHIQ'}"
        )
    except Exception:
        pass

    # 4.2. Xavfsizlik va filtr sozlamalari
    try:
        from app.services import user_settings as _US
        from app.database.models.paper import PaperAccount
        us = await _US.get(session, uid)
        acc = await session.scalar(select(PaperAccount).where(PaperAccount.user_id == uid))
        r_pct = float(acc.risk_percent or 1.0) if acc else 1.0
        auto_tr = bool(acc.auto_trade_enabled) if acc else False
        parts.append(
            f"Xavfsizlik va rejim sozlamalari: Avto-savdo = {'YOQILGAN 🟢 (faol)' if auto_tr else 'TO\'XTATILGAN 🔴'}, "
            f"Risk foizi = {r_pct}%, Rejim = {us.mode}, "
            f"Faqat kuchli signallar = {us.strong_only}, Faqat BUY = {us.buy_only}, Faqat SELL = {us.sell_only}"
        )
    except Exception:
        pass

    # 4.3. Tizim diagnostikasi va Render loglari
    try:
        from app.database.models.system import SystemLog
        sys_logs = list((await session.scalars(
            select(SystemLog).order_by(SystemLog.id.desc()).limit(5)
        )).all())
        if sys_logs:
            log_lines = [f"• [{l.created_at.strftime('%H:%M:%S')}] {l.level}: {l.component} — {l.message[:120]}" for l in sys_logs]
            parts.append("Oxirgi tizim/Render loglari:\n" + "\n".join(log_lines))
        else:
            parts.append("Oxirgi tizim/Render loglari: xatoliklar yo'q, barcha xizmatlar sog'lom ishlamoqda.")
    except Exception:
        pass

    # 5. Ulangan kanallar va ulardan jonli olingan xabarlar (v158 — 1-yo'l)
    channels = []
    try:
        from app.services.channel_store import list_channels, display_name
        channels = await list_channels(session)
        if channels:
            ch_names = [display_name(c) for c in channels]
            parts.append(f"Ulangan kanallar ({len(channels)} ta): " + ", ".join(ch_names))
        else:
            parts.append("Ulangan kanallar: hech qanday kanal ulanmagan")
    except Exception:
        pass

    try:
        from app.services import channel_feed as _cf
        matched_channel = None
        p_low = (prompt or "").lower()
        p_words = [w.strip() for w in re.findall(r"[a-zA-Z0-9_]+", p_low) if len(w) >= 3]
        if channels:
            for c in channels:
                u = (c.get("username") or "").lstrip("@").lower()
                n = (c.get("title") or "").lower()
                if (u and u in p_low) or (u and any(w in u for w in p_words)):
                    matched_channel = u
                    break
                if (n and any(w in n for w in p_words)):
                    matched_channel = u or n
                    break
            if not matched_channel and any(w in p_low for w in ("java", "jfx")):
                for c in channels:
                    t_low = (c.get("title") or "").lower()
                    u_low = (c.get("username") or "").lower()
                    if "java" in t_low or "jfx" in t_low or "java" in u_low or "jfx" in u_low:
                        matched_channel = c.get("username") or c.get("title") or "java"
                        break
                if not matched_channel:
                    matched_channel = "java"
            elif not matched_channel and any(w in p_low for w in ("old money", "oldmoney", "charts")):
                for c in channels:
                    t_low = (c.get("title") or "").lower()
                    u_low = (c.get("username") or "").lower()
                    if "old" in t_low or "money" in t_low or "chart" in t_low:
                        matched_channel = c.get("username") or c.get("title")
                        break
            elif not matched_channel and "uzex" in p_low:
                for c in channels:
                    t_low = (c.get("title") or "").lower()
                    u_low = (c.get("username") or "").lower()
                    if "uzex" in t_low or "uzex" in u_low:
                        matched_channel = c.get("username") or c.get("title")
                        break
            elif not matched_channel and "ake" in p_low:
                for c in channels:
                    t_low = (c.get("title") or "").lower()
                    u_low = (c.get("username") or "").lower()
                    if "ake" in t_low or "ake" in u_low:
                        matched_channel = c.get("username") or c.get("title")
                        break

        target_dt, fetch_limit, search_q = _cf.detect_date_and_limit(prompt)
        needs_feed = bool(matched_channel or target_dt is not None or fetch_limit > 10 or any(w in p_low for w in (
            "kanal", "xabar", "post", "signal", "ake", "uzex", "java", "jfx", "tahlil", "oylik", "recap", "hisobot", "natija", "nima dedi", "oxirgi"
        )))
        posts = []
        if needs_feed:
            if matched_channel:
                if target_dt is not None or fetch_limit > 10:
                    posts = await _cf.fetch_live_posts(matched_channel, limit=fetch_limit, offset_date=target_dt, search_query=search_q, prompt=prompt)
                else:
                    posts = _cf.get_buffered_posts(matched_channel, limit=6)
                    if not posts or len(posts) < 2:
                        posts = await _cf.fetch_live_posts(matched_channel, limit=8, prompt=prompt)
            else:
                if target_dt is not None or fetch_limit > 10:
                    ch_target = channels[0].get("username") if channels else "java_jfx"
                    posts = await _cf.fetch_live_posts(ch_target, limit=fetch_limit, offset_date=target_dt, search_query=search_q, prompt=prompt)
                else:
                    posts = _cf.get_buffered_posts(None, limit=6)

        if posts:
            max_ch = 10000 if fetch_limit > 10 else 3500
            formatted_posts = _cf.format_posts_for_ai(posts, max_chars=max_ch)
            parts.append(f"Ulangan Telegram kanallaridan olingan haqiqiy xabarlar:\n{formatted_posts}")

            # v173: Telethon xabarlaridan real statistika va recaplarni tahlil qilish
            telethon_stats = _cf.analyze_channel_posts_stats(posts, matched_channel or (channels[0].get("username") if channels else ""))
            if telethon_stats:
                parts.append(telethon_stats)
    except Exception as exc:
        logger.debug("[AI CONTEXT] channel feed exc: %s", exc)

    # 5.1. Kanal yoki umumiy signallar bo'yicha HAQIQIY BAZA STATISTIKASI (v172)
    try:
        from app.database.models.signal import Signal
        p_low = (prompt or "").lower()
        needs_stats = any(w in p_low for w in (
            "win rate", "winrate", "statistika", "sarhisob", "recap", "hisobot",
            "aniqlik", "nechta", "oylik", "3 oy", "uch oy", "oyma oy", "foyda", "loss"
        ))
        
        stmt = select(Signal)
        if matched_channel:
            stmt = stmt.where(
                (Signal.source_username.ilike(f"%{matched_channel}%")) |
                (Signal.source_channel.ilike(f"%{matched_channel}%"))
            )
        all_sigs = list((await session.scalars(stmt.order_by(Signal.id.asc()))).all())
        
        if all_sigs:
            tot = len(all_sigs)
            wins = [s for s in all_sigs if (s.r_multiple or 0) > 0.05 or (s.result or "").upper() in ("TP1", "TP2", "TP3", "WIN", "TARGET")]
            losses = [s for s in all_sigs if (s.r_multiple or 0) < -0.05 or (s.result or "").upper() in ("SL", "LOSS", "STOP")]
            be_s = [s for s in all_sigs if -0.05 <= (s.r_multiple or 0) <= 0.05 or (s.result or "").upper() == "BE"]
            active_s = [s for s in all_sigs if s.is_active or s.status in ("CREATED", "WAIT")]
            decided = len(wins) + len(losses)
            wr = (len(wins) / decided * 100.0) if decided > 0 else (100.0 if len(wins) > 0 else 0.0)
            
            valid_d = [s.created_at for s in all_sigs if s.created_at]
            d_min = min(valid_d).strftime("%Y-%m-%d") if valid_d else "noma'lum"
            d_max = max(valid_d).strftime("%Y-%m-%d") if valid_d else "noma'lum"
            days_span = (max(valid_d) - min(valid_d)).days + 1 if valid_d else 1
            
            ch_label = f"@{matched_channel}" if matched_channel else "Barcha kanallar"
            parts.append(
                f"HAQIQIY BAZA STATISTIKASI ({ch_label}): "
                f"Bazada jami {tot} ta signal qayd etilgan (Yutilgan WIN: {len(wins)} ta, Zarar LOSS: {len(losses)} ta, Breakeven BE: {len(be_s)} ta, Hozir faol: {len(active_s)} ta). "
                f"Aniq hisoblangan Win Rate = {wr:.1f}%. "
                f"Tarix davri: {d_min} dan {d_max} gacha (jami {days_span} kunlik ma'lumot). "
                f"ESLATMA: Bot bazasida faqat shu {days_span} kunlik ma'lumot bor. Agar foydalanuvchi 3 oylik yoki undan oldingi davrni so'rasa, "
                f"'Botimiz bazasida faqat oxirgi {days_span} kungi ({tot} ta) signal qayd etilgan, 3 oylik to'liq tarix hali yig'ilmagan' deb haqiqatni ayt! ASLO xayoliy ~120 ta signal yoki 68% win rate to'qima!"
            )
        elif matched_channel:
            parts.append(
                f"HAQIQIY BAZA STATISTIKASI (@{matched_channel}): "
                f"Bazada ushbu kanal bo'yicha hali birorta ham yozilgan signal yo'q (kanal yangi ulangan va signallar endi kutilmoqda). "
                f"Foydalanuvchiga buni ochiq ayt, aslo o'zingdan xayoliy statistika to'qima!"
            )
    except Exception as exc:
        logger.debug("[AI CONTEXT] stats build exc: %s", exc)

    # 6. Oxirgi signallar va kelgan xabarlar tarixi
    try:
        from app.database.models.signal import Signal
        sigs = list((await session.scalars(
            select(Signal).order_by(Signal.id.desc()).limit(6)
        )).all())
        if sigs:
            s_list = []
            for s in sigs:
                st = "FAOL" if s.is_active else (s.result or s.status)
                ch = s.source_username or s.source_channel or "noma'lum"
                post_snip = f" '{s.source_text[:50]}...'" if s.source_text else ""
                s_list.append(f"#{s.id} {s.symbol} {s.direction} ({ch} dan, holati={st}){post_snip}")
            parts.append("Oxirgi signallar va xabarlar: " + "; ".join(s_list))
    except Exception:
        pass

    # 7. v181: Dinamik kanal xabarlari (Foydalanuvchi kanal haqida so'raganda uning xabarlarini kontekstga kiritish)
    try:
        from app.services.channel_archive import TABLE, ensure_table
        from sqlalchemy import text as sa_text
        p_low = (prompt or "").lower()
        target_kw = None
        for alias in ("old money", "oldmoney", "charts", "a_s_trade", "astrade", "vip"):
            if alias in p_low:
                target_kw = alias.replace(" ", "").replace("@", "")
                break
        if target_kw:
            await ensure_table(session)
            q = sa_text(
                f"SELECT msg_id, msg_date, body, ocr FROM {TABLE} "
                "WHERE LOWER(ch_key) LIKE :k OR LOWER(username) LIKE :k OR LOWER(title) LIKE :k "
                "ORDER BY msg_id DESC LIMIT 6"
            )
            rows = (await session.execute(q, {"k": f"%{target_kw}%"})).fetchall()
            if rows:
                p_msgs = []
                for mid, mdt, mbody, mocr in rows[:4]:
                    dt_str = str(mdt or "")[:16].replace("T", " ")
                    txt_clean = (mbody or "").strip() or (str(mocr or "").strip() if mocr else "") or "(rasm/media)"
                    p_msgs.append(f"[Post #{mid} {dt_str}]: {txt_clean[:120]}")
                parts.append(f"So'ralgan kanalning ({target_kw}) bazadagi eng oxirgi xabarlari: " + " | ".join(p_msgs))
    except Exception:
        pass

    try:
        from app.services import gemini_ai as _g
        parts.append(f"AI: Gemini ({_g._GOOD_MODEL.get('name') or 'avto-aniqlash'})")
    except Exception:
        pass
    return "; ".join(parts) or "holat noma'lum"


async def explain_channel_post(channel_title: str, post_dt: str, post_text: str, user_prompt: str = "") -> str:
    """v194: Telegram kanalining haqiqiy posti bo'yicha professional 47_AI tahlili va tushuntirishi."""
    import re
    import asyncio
    clean_p = (post_text or "").strip()
    if not clean_p:
        return ""

    sys_prompt = (
        "Siz 47_AI — universal yordamchi treydersiz.\n"
        "Foydalanuvchi Telegram kanalining postini ko'rmoqda.\n"
        "VAZIFA: Taqdim etilgan HAQIQIY xabar matnini samimiy, do'stona va professional tahlil qilib bering.\n"
        "Qat'iy qoidalar:\n"
        "- Matnda yo'q narsalarni to'qimang (soxta signal, soxta narx, soxta Stop Loss kiritmang)!\n"
        "- Faqat va faqat ushbu xabar mazmuni, admin maqsadi va treyder uchun amaliy ma'nosini yoritib bering!\n"
        "- Javobni Telegram HTML formatida (<b>qalin</b>, <i>kursiv</i>) 3 ta chiroyli punktda yozing:\n"
        "  • 📌 <b>Xabar mazmuni:</b> ...\n"
        "  • 📊 <b>Bozor konteksti:</b> ...\n"
        "  • 🛡 <b>Treyderga tavsiya:</b> ..."
    )

    query = (
        f"Kanal: {channel_title}\n"
        f"Sana va vaqt: {post_dt}\n"
        f"Xabar matni: «{clean_p}»\n"
        "Iltimos, ushbu post bo'yicha tahlil va xulosangizni bering."
    )

    try:
        from app.services import ai_chain as _ac
        ans = await asyncio.wait_for(_ac.chat([], query, sys_prompt), timeout=12.0)
        if ans and ans.strip():
            ans = re.sub(r"\[ACTION:[^\]]+\]", "", ans).strip()
            ans = re.sub(r"^(?:💡\s*)?(?:47_AI\s*)?(?:Tahlili\s*va\s*Xulosasi[:\s]*)?", "", ans, flags=re.IGNORECASE).strip()
            return ans
    except Exception as exc:
        logger.debug("[EXPLAIN_POST] AI call exc: %s", exc)

    # Aqlli lokal fallback (agar AI offline bo'lsa yoki vaqt yetmasa):
    low = clean_p.lower()
    if any(k in low for k in ("dushanba", "dam olish", "yopiladi", "ochiladi", "nasb", "nasib")):
        return (
            "• 📌 <b>Xabar mazmuni:</b> Kanal admini navbatdagi savdolar va signallar dushanba kunidan davom etishini ma'lum qilmoqda.\n"
            "• 📊 <b>Bozor konteksti:</b> Hafta yakunida moliya bozorlari dam olish kunlariga yopiladi. Shu sababli yangi xatarli savdolarga kirmaslik ma'qul ko'rilgan.\n"
            "• 🛡 <b>Treyderga tavsiya:</b> Dushanba kuni yangi bozor sessiyasi ochilguncha yangi signallar kutilmaydi. Ochiq bitimlarni xavfsiz holatga keltirib qo'yish tavsiya etiladi."
        )
    elif any(k in low for k in ("buy", "sell", "entry", "sl", "tp")):
        return (
            "• 📌 <b>Xabar mazmuni:</b> Kanalda Oltin (XAUUSD) bo'yicha savdo signali e'lon qilingan.\n"
            "• 📊 <b>Bozor konteksti:</b> Kanal admini joriy narx darajalaridan foydalanib kirish zonasini belgilagan.\n"
            "• 🛡 <b>Treyderga tavsiya:</b> Bot qoidalariga ko'ra, risk menejmentga qat'iy amal qiling va Stop Loss himoyasini unutmang."
        )
    elif any(k in low for k in ("pips", "win", "profit", "tp hit", "foyda")):
        return (
            "• 📌 <b>Xabar mazmuni:</b> Kanal admini berilgan signal bo'yicha olingan foyda (pips) natijasini sarhisob qilmoqda.\n"
            "• 📊 <b>Bozor konteksti:</b> Harakat muvaffaqiyatli yakunlangan yoki birinchi maqsadlarga yetgan.\n"
            "• 🛡 <b>Treyderga tavsiya:</b> Qisman foydani naqdlashtirib, qolgan pozitsiyalarni Breakeven (zararsiz) holatiga surish maqsadga muvofiq."
        )
    else:
        return (
            "• 📌 <b>Xabar mazmuni:</b> Kanal adminining joriy kuzatuv va e'lon xabari.\n"
            "• 📊 <b>Bozor konteksti:</b> Kanal faol kuzatuvda, admin yangi yangilanishlarni ulashib bormoqda.\n"
            "• 🛡 <b>Treyderga tavsiya:</b> Bot kanaldan keladigan har bir yangi signalni avtomatik filtrlab, hisobingizda xavfsiz tarzda ochib boradi."
        )


async def _execute_ai_actions(session, uid: int, text: str, prompt: str = "", message: Message | None = None) -> tuple[str, list[str]]:
    """v150/v168/v176: AI tomonidan buyurilgan bot boshqaruv amallarini xavfsiz bajarish."""
    import re

    def _safe_flt(val) -> float | None:
        if val is None:
            return None
        s = str(val).replace(",", ".").strip().rstrip(".")
        if not s or s in ("...", "xxx", "none", "null", "?"):
            return None
        try:
            return float(s)
        except (ValueError, TypeError):
            return None

    def _safe_int(val) -> int | None:
        if val is None:
            return None
        s = str(val).strip().rstrip(".")
        if not s or s in ("...", "xxx", "none", "null", "?"):
            return None
        try:
            return int(float(s))
        except (ValueError, TypeError):
            return None

    actions = re.findall(r"\[ACTION:([A-Z_]+)\s*([^\]]*)\]", text)
    if prompt:
        p_low = prompt.lower()
        no_file = any(neg in p_low for neg in (
            "tashlama", "yuborma", "kerakmas", "chatda", "chatda yoz", "chatda ko'rsat", "emas", "o'zing yoz", "o'zing ko'rsat"
        ))

        if any(k in p_low for k in ("arxiv", "damp", "txt")) and any(k in p_low for k in ("tashla", "ber", "yukla", "yubor", "chiqar", "qilib")) and not no_file:
            has_exp = any(a[0] in ("EXPORT_TXT", "EXPORT_CHANNEL", "EXPORT_LOG") for a in actions)
            if not has_exp:
                actions.append(("EXPORT_TXT", f"channel={p_low} count=1000"))

        # v181/v188: Kanal xabarlarini chatda to'g'ridan-to'g'ri ko'rsatish (faylsiz!) auto-detection
        if any(k in p_low for k in (
            "xabarini ko'rsat", "signalini ko'rsat", "xabarlarini top", "xabarlarini ko'rsat",
            "postini ko'rsat", "chatda yoz", "chatda ko'rsat", "shundayligicha ko'rsat", "orasidan top", "orasidan ayt",
            "oxirgi posti", "oxirgi xabari", "oxirgi signal", "oxirgi post", "oxirgi xabar",
            "dagi posti", "dagi post", "dagi xabari", "dagi signal", "dagi xabar"
        )) or (
            any(k in p_low for k in ("old money", "oldmoney", "java", "jfx", "kanal")) and any(k in p_low for k in ("ko'rsat", "ayt", "top", "qara", "posti", "xabari", "signal")) and not any(k in p_low for k in ("fayl", ".txt"))
        ):
            has_show = any(a[0] in ("SHOW_MESSAGES", "SHOW_CHANNEL", "GET_CHANNEL_MESSAGES", "GET_CHANNEL_POSTS", "READ_CHANNEL") for a in actions)
            if not has_show:
                cnt_m = re.findall(r"\b([1-9]|10)\s*ta\b", p_low)
                cnt = int(cnt_m[0]) if cnt_m else 1
                actions.append(("SHOW_MESSAGES", f"channel={p_low} count={cnt}"))
                actions = [a for a in actions if a[0] not in ("EXPORT_TXT", "EXPORT_CHANNEL", "EXPORT_LOG")]

        if no_file:
            actions = [a for a in actions if a[0] not in ("EXPORT_TXT", "EXPORT_CHANNEL", "EXPORT_LOG")]

        # v179: Telegram ID yoki signal oluvchini qidirish auto-detection
        if (
            any(k in p_low for k in ("idi", " id ", "idisi", "id:", "akk", "akki", "akkaunt", "profil"))
            and any(k in p_low for k in ("top", "ber", "kim", "ko'rsat", "chiqar", "qaysi", "tashlab"))
        ) or any(k in p_low for k in ("signal oluvchi", "signalchi", "signal oluvchini", "whitelist")):
            has_find = any(a[0] in ("FIND_USER", "GET_USER", "CHECK_USER", "USER_INFO", "FIND_ACCOUNT") for a in actions)
            if not has_find:
                p_digits = re.findall(r"\b\d{6,12}\b", prompt)
                target = p_digits[0] if p_digits else ""
                actions.append(("FIND_USER", f"id={target}"))

        # v190: Yangiliklar jadvalini so'rash auto-detection
        if any(k in p_low for k in ("yangiliklar vaqti", "news vaqti", "yangilik vaqti", "qanday yangilik bor", "bugungi yangiliklar", "iqtisodiy yangilik")):
            has_news = any(a[0] in ("GET_NEWS", "SHOW_NEWS") for a in actions)
            if not has_news:
                actions.append(("GET_NEWS", ""))

    if not actions:
        return text, []

    report = []
    for act, param_str in actions:
        params = dict(re.findall(r"([a-zA-Z0-9_]+)=([^\s]+)", param_str))
        try:
            if act == "SET_LOT":
                from app.services.lot_settings import set_lot, set_part_param
                if "lot" in params:
                    val = _safe_flt(params["lot"])
                    if val is not None and val > 0:
                        await set_lot(session, uid, val)
                        report.append(f"Lot hajmi: <b>{val:,.2f} lot</b> qilib o'rnatildi")
                if "p1_lot" in params:
                    v = _safe_flt(params["p1_lot"])
                    if v is not None and v > 0:
                        await set_part_param(session, uid, "p1_lot", v)
                if "p2_lot" in params:
                    v = _safe_flt(params["p2_lot"])
                    if v is not None and v > 0:
                        await set_part_param(session, uid, "p2_lot", v)
                if "p1_count" in params:
                    v = _safe_int(params["p1_count"])
                    if v is not None and v > 0:
                        await set_part_param(session, uid, "p1_count", v)
                if "p2_count" in params:
                    v = _safe_int(params["p2_count"])
                    if v is not None and v > 0:
                        await set_part_param(session, uid, "p2_count", v)

            elif act == "SET_PARTS":
                from app.services.lot_settings import set_part_param
                c_p1 = _safe_int(params.get("p1_count"))
                l_p1 = _safe_flt(params.get("p1_lot"))
                d_p1 = _safe_flt(params.get("p1_pips"))
                c_p2 = _safe_int(params.get("p2_count"))
                l_p2 = _safe_flt(params.get("p2_lot"))
                d_p2 = _safe_flt(params.get("p2_pips"))
                be = params.get("be_enabled") or params.get("be")
                if c_p1 is not None:
                    await set_part_param(session, uid, "p1_count", c_p1)
                if l_p1 is not None:
                    await set_part_param(session, uid, "p1_lot", l_p1)
                if d_p1 is not None:
                    await set_part_param(session, uid, "p1_pips", d_p1)
                if c_p2 is not None:
                    await set_part_param(session, uid, "p2_count", c_p2)
                if l_p2 is not None:
                    await set_part_param(session, uid, "p2_lot", l_p2)
                if d_p2 is not None:
                    await set_part_param(session, uid, "p2_pips", d_p2)
                if be is not None:
                    await set_part_param(session, uid, "be_enabled", be.lower() in ("true", "1", "yes", "yoq"))
                report.append("Qismli lot sozlamalari yangilandi ⚙️")

            elif act in ("SET_LOT1_TP", "SET_P1_PIPS", "SET_PIPS"):
                from app.services.lot_settings import set_part_param
                p_val = _safe_flt(params.get("pips") or params.get("p1_pips") or params.get("val"))
                if p_val is not None and p_val > 0:
                    await set_part_param(session, uid, "p1_pips", p_val)
                    report.append(f"1-qism (Lot 1) Take-Profit: <b>+{p_val:,.0f} pip</b> ga o'rnatildi 🎯")

            elif act in ("SET_LOT2_TP", "SET_P2_PIPS"):
                from app.services.lot_settings import set_part_param
                p2_val = _safe_flt(params.get("pips") or params.get("p2_pips") or params.get("val"))
                if p2_val is not None and p2_val > 0:
                    await set_part_param(session, uid, "p2_pips", p2_val)
                    report.append(f"2-qism (Lot 2) Take-Profit: <b>+{p2_val:,.0f} pip</b> ga o'rnatildi 🎯")

            elif act == "SET_TP_RATIO":
                report.append("Eski TP nisbati bekor qilingan. Take-Profit endi Lot 1 va Lot 2 uchun mustaqil pipsda boshqariladi 🎯")

            elif act == "SET_ENTRY_WAIT":
                from app.services import entry_settings as _ES
                w_val = _safe_int(params.get("wait") or params.get("minutes") or params.get("min"))
                if w_val is not None and w_val > 0:
                    await _ES.save(session, entry_wait_min=w_val)
                    report.append(f"Kirishni kutish vaqti: <b>{w_val} daqiqa</b> ga o'rnatildi ⏳")

            elif act == "SET_ENTRY_COOL":
                from app.services import entry_settings as _ES
                c_val = _safe_int(params.get("cool") or params.get("minutes") or params.get("min"))
                if c_val is not None and c_val >= 0:
                    await _ES.save(session, entry_cool_min=c_val)
                    report.append(f"Cooldown (sovush) vaqti: <b>{c_val} daqiqa</b> ga o'rnatildi ❄️")

            elif act == "SET_ENTRY_MODE":
                from app.services import entry_settings as _ES
                en = params.get("enable", "true").lower() in ("true", "1", "yes", "yoq")
                await _ES.save(session, entry_enabled=en)
                report.append(f"Limit kirish rejimi: <b>{'YOQILDI 🟢' if en else 'OCHILDI ⚪️'}</b>")

            elif act == "AUTO_TRADE":
                from app.database.models.paper import PaperAccount
                acc = await session.scalar(select(PaperAccount).where(PaperAccount.user_id == uid))
                if acc:
                    en = params.get("enable", "true").lower() in ("true", "1", "yes", "yoq")
                    acc.auto_trade_enabled = en
                    if en:
                        acc.consecutive_losses = 0
                        acc.paused_by_circuit = False
                    await session.commit()
                    report.append(f"Avto-savdo: <b>{'YOQILDI 🟢' if en else 'TO\'XTATILDI 🔴'}</b>")

            elif act == "SET_RISK":
                from app.database.models.paper import PaperAccount
                acc = await session.scalar(select(PaperAccount).where(PaperAccount.user_id == uid))
                r_val = _safe_flt(params.get("risk"))
                if acc and r_val is not None:
                    acc.risk_percent = r_val
                    await session.commit()
                    report.append(f"Risk darajasi: <b>{r_val}%</b> ga o'rnatildi")

            elif act == "SET_MODE":
                from app.services import user_settings as _US
                m_val = str(params.get("mode") or "").strip().lower()
                if m_val in ("auto", "signal", "paused", "off"):
                    await _US.save(session, uid, mode=m_val)
                    report.append(f"Bot savdo rejimi: <b>{m_val.upper()}</b> ga o'rnatildi")

            elif act == "SET_FILTER":
                from app.services import user_settings as _US
                kw = {}
                if "strong" in params:
                    kw["strong_only"] = params["strong"].lower() in ("true", "1", "yes", "yoq")
                if "buy" in params:
                    kw["buy_only"] = params["buy"].lower() in ("true", "1", "yes", "yoq")
                if "sell" in params:
                    kw["sell_only"] = params["sell"].lower() in ("true", "1", "yes", "yoq")
                if kw:
                    await _US.save(session, uid, **kw)
                    report.append("Signallar filtri yangilandi 🔍")

            elif act == "GET_REPORT":
                from app.services.reports import report_on_demand, parse_date_input
                from app.bot import keyboards as kb
                from datetime import datetime, timedelta
                try:
                    from app.core.timeuz import LOCAL_TZ
                except ImportError:
                    from app.core.timeuz import TASHKENT as LOCAL_TZ

                p_val = params.get("period", "daily").lower()
                d_val = parse_date_input(params.get("date", ""))

                p_low = (prompt or "").lower()
                # v229: Faqat foydalanuvchi ANIQ hisobot so'ragandagina hisobot kartasi yuboriladi!
                # Oddiy suhbatda ("exness bitimlarimni ko'rchi", "soqqani qilyapman") uning ruxsatisiz hisobot yubormaslik!
                user_asked_report = any(w in p_low for w in (
                    "hisobot", "hisobotni", "hisobotim", "hisoboti", "otchet", "report", "kunlik hisobot",
                    "haftalik hisobot", "oylik hisobot", "hisobot ber", "hisobot chiqar", "hisobot ko'rsat"
                ))
                if user_asked_report:
                    if p_val in ("yesterday", "kecha", "kechagi") or (
                        d_val is None and any(w in p_low for w in ("kecha", "kechagi", "yesterday", "o'tgan kun"))
                    ):
                        d_val = (datetime.now(LOCAL_TZ) - timedelta(days=1)).date()
                        p_val = "yesterday"

                    rep_txt = await report_on_demand(session, p_val, user_id=uid, target_date=d_val)
                    if rep_txt and message is not None:
                        await message.answer(rep_txt, parse_mode="HTML", reply_markup=kb.reports_reply())
                        report.append(f"Rasmiy {p_val} hisoboti yuborildi 📊")

            elif act in ("ADD_ADMIN", "ADMIN_ADD"):
                from app.core import access as _core_acc
                new_adm = _safe_int(params.get("id"))
                if new_adm:
                    ok = await _core_acc.add_admin(new_adm)
                    if ok:
                        report.append(f"Yangi admin muvaffaqiyatli qo'shildi: <code>{new_adm}</code> 👑")
                    else:
                        report.append(f"ID <code>{new_adm}</code> allaqachon admin yoki saqlanmadi.")

            elif act in ("DEL_ADMIN", "ADMIN_DEL", "REMOVE_ADMIN"):
                from app.core import access as _core_acc
                del_adm = _safe_int(params.get("id"))
                if del_adm:
                    res = await _core_acc.remove_admin(del_adm)
                    if res == "super":
                        report.append("👑 SUPER-ADMIN (Xo'jayin) o'chirilmaydi — u doimiy himoyada!")
                    elif res == "ok":
                        report.append(f"Admin o'chirildi: <code>{del_adm}</code> 🗑")
                    else:
                        report.append(f"ID <code>{del_adm}</code> adminlar ro'yxatida topilmadi.")

            elif act in ("LIST_ADMINS", "GET_ADMINS", "ADMINLAR"):
                from app.core import access as _core_acc
                adms = _core_acc.list_admins()
                sup_id = _core_acc.super_admin_id()
                adm_lines = []
                for i, a in enumerate(adms, 1):
                    sup = (a["id"] == sup_id)
                    icon = "👑" if sup else "🛡"
                    tag = " <b>(SUPER-ADMIN — Xo'jayin)</b>" if sup else " (qo'shimcha admin)"
                    adm_lines.append(f"{i}. {icon} <code>{a['id']}</code>{tag}")
                report.append("👥 <b>Bot Adminlari ro'yxati:</b>\n" + "\n".join(adm_lines))

            elif act in ("FIND_USER", "GET_USER", "CHECK_USER", "USER_INFO", "FIND_ACCOUNT"):
                from app.core import access as _core_acc
                from app.database.models.access import AccessUser
                from app.database.models.user import User

                target_id = _safe_int(params.get("id"))
                if not target_id and prompt:
                    p_digits = re.findall(r"\b\d{6,12}\b", prompt)
                    if p_digits:
                        target_id = _safe_int(p_digits[0])

                target_ids: list[int] = []
                if target_id:
                    target_ids = [target_id]
                else:
                    p_low = (prompt or "").lower()
                    if any(w in p_low for w in ("signal oluvchi", "signalchi", "signal oluvchini", "whitelist", "user")):
                        w_users = list((await session.scalars(select(AccessUser).order_by(AccessUser.added_at.desc()))).all())
                        if w_users:
                            target_ids = [u.user_id for u in w_users[:5]]
                        else:
                            sup_id = _core_acc.super_admin_id() or 7983784061
                            target_ids = [sup_id]

                if not target_ids:
                    report.append("🔍 <b>Telegram Akkaunt Qidiruvi:</b>\nTelegram ID aniqlanmadi. Iltimos, qidirayotgan shaxsingizning Telegram ID raqamini yozing (masalan: <code>7983784061</code>).")
                else:
                    bot_inst = message.bot if message is not None else None
                    for tid in target_ids:
                        # 1. DB User
                        db_u = (await session.execute(select(User).where(User.id == tid))).scalar_one_or_none()
                        db_name = db_u.full_name if db_u else None
                        db_uname = db_u.username if db_u else None

                        # 2. Telegram Bot get_chat
                        tg_name = None
                        tg_uname = None
                        if bot_inst:
                            try:
                                chat_obj = await bot_inst.get_chat(tid)
                                if chat_obj:
                                    fn = chat_obj.first_name or ""
                                    ln = chat_obj.last_name or ""
                                    tg_name = f"{fn} {ln}".strip() or None
                                    tg_uname = chat_obj.username or None
                            except Exception:
                                pass

                        # 3. Telethon MTProto
                        tel_name = None
                        tel_uname = None
                        try:
                            from app.services.channel_watcher import get_client
                            cl = get_client()
                            if cl and cl.is_connected():
                                ent = await cl.get_entity(tid)
                                if ent:
                                    fn = getattr(ent, "first_name", "") or ""
                                    ln = getattr(ent, "last_name", "") or ""
                                    tel_name = f"{fn} {ln}".strip() or None
                                    tel_uname = getattr(ent, "username", None)
                        except Exception:
                            pass

                        final_name = tg_name or tel_name or db_name or "Telegram Foydalanuvchisi"
                        final_uname = tg_uname or tel_uname or db_uname

                        # Maqomi
                        sup_id = _core_acc.super_admin_id()
                        is_sup = (tid == sup_id)
                        is_adm = any(a["id"] == tid for a in _core_acc.list_admins()) or is_sup
                        acc_row = (await session.execute(select(AccessUser).where(AccessUser.user_id == tid))).scalar_one_or_none()

                        if is_sup:
                            role_str = "👑 SUPER-ADMIN (Asosiy Xo'jayin)"
                        elif is_adm:
                            role_str = "🛡 Qo'shimcha Admin"
                        elif acc_row:
                            role_str = "📨 Signal oluvchi (Whitelist a'zosi)"
                        else:
                            role_str = "👤 Telegram Foydalanuvchisi"

                        card_lines = [
                            f"🔍 <b>Telegram Akkaunt Ma'lumotlari:</b>",
                            f"• 👤 <b>Ism / Profil:</b> <b>{final_name}</b>",
                            f"• 🆔 <b>Telegram ID:</b> <code>{tid}</code>",
                            f"• 📋 <b>Tizimdagi maqomi:</b> {role_str}",
                        ]
                        if final_uname:
                            card_lines.append(f"• 🔗 <b>Username:</b> @{final_uname} (<a href='https://t.me/{final_uname}'>https://t.me/{final_uname}</a>)")
                        else:
                            card_lines.append("• 🔗 <b>Username:</b> <i>Ochiq username o'rnatilmagan</i>")

                        card_lines.append(f"• 🚀 <b>Profilga havola:</b> <a href='tg://user?id={tid}'>Telegram hisobini ochish ↗️</a>")
                        report.append("\n".join(card_lines))

            elif act in ("SHOW_MESSAGES", "SHOW_CHANNEL", "GET_CHANNEL_MESSAGES", "GET_CHANNEL_POSTS", "READ_CHANNEL"):
                from app.services.channel_store import list_channels, display_name
                from app.services.channel_archive import TABLE, ensure_table, _get_client, _resolve
                from app.services import channel_feed as _cf
                from sqlalchemy import text as sa_text
                from datetime import datetime, timezone, timedelta

                tashkent_tz = timezone(timedelta(hours=5))
                now_uz = datetime.now(timezone.utc).astimezone(tashkent_tz)

                ch_arg = str(params.get("channel") or params.get("username") or params.get("name") or "").strip()
                p_l = (prompt or "").lower()

                # Aniq sonni aniqlash: agar foydalanuvchi "oxirgi posti" yoki "dagi posti" (birlikda) so'ragan bo'lsa, count=1 bo'ladi
                cnt_m = re.findall(r"\b([1-9]|10)\s*ta\b", p_l)
                if cnt_m:
                    cnt = int(cnt_m[0])
                elif any(k in p_l for k in ("posti", "xabari", "signalini", "oxirgi post", "oxirgi xabar", "oxirgi signal", "oxirgisi", "bitta", "1 ta", "dagi post", "dagi xabar", "dagi signal", "dagi")):
                    cnt = 1
                else:
                    cnt = _safe_int(params.get("count")) or 1
                cnt = max(1, min(cnt, 10))

                # Aniq vaqt va sanani promptdan aniqlash (masalan: "24 dekabr 18:39", "18:39", "kecha 16:51")
                t_hour = t_min = None
                tm = re.search(r"\b(\d{1,2}):(\d{2})\b", p_l)
                if tm:
                    t_hour, t_min = int(tm.group(1)), int(tm.group(2))

                t_day = t_month = None
                months = {
                    "yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6,
                    "iyul": 7, "avgust": 8, "sentabr": 9, "oktabr": 10, "noyabr": 11, "dekabr": 12,
                    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "май": 5, "июн": 6,
                    "июл": 7, "август": 8, "сентабр": 9, "октабр": 10, "ноябр": 11, "декабр": 12,
                    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12
                }
                for m_name, m_num in months.items():
                    dm = re.search(rf"\b(\d{{1,2}})[- ]*(?:chi|si)?\s*{m_name}\b", p_l)
                    if dm:
                        t_day, t_month = int(dm.group(1)), m_num
                        break
                    dm2 = re.search(rf"\b{m_name}\s*(\d{{1,2}})\b", p_l)
                    if dm2:
                        t_day, t_month = int(dm2.group(1)), m_num
                        break

                if "kecha" in p_l:
                    yd = now_uz - timedelta(days=1)
                    t_day, t_month = yd.day, yd.month
                elif "bugun" in p_l:
                    t_day, t_month = now_uz.day, now_uz.month

                all_chans = await list_channels(session)
                target_ch = None
                q_clean = ch_arg.lstrip("@").lower().strip()

                # 1. Aliaslar va qidiruv orqali kanalni aniqlash (JAVA_FX, Old Money, UZEX, Ake7 va h.k.)
                if any(k in q_clean or k in p_l for k in ("java", "jfx", "javafx")):
                    for c in all_chans:
                        t_low = (c.get("title") or "").lower()
                        u_low = (c.get("username") or "").lower()
                        if "java" in t_low or "jfx" in t_low or "java" in u_low or "jfx" in u_low:
                            target_ch = c
                            break

                if not target_ch and any(k in q_clean or k in p_l for k in ("old money", "oldmoney", "charts")):
                    for c in all_chans:
                        t_low = (c.get("title") or "").lower()
                        u_low = (c.get("username") or "").lower()
                        if "old" in t_low or "money" in t_low or "chart" in t_low:
                            target_ch = c
                            break

                if not target_ch and any(k in q_clean or k in p_l for k in ("uzex", "invest")):
                    for c in all_chans:
                        t_low = (c.get("title") or "").lower()
                        u_low = (c.get("username") or "").lower()
                        if "uzex" in t_low or "uzex" in u_low:
                            target_ch = c
                            break

                if not target_ch and any(k in q_clean or k in p_l for k in ("ake", "ake7")):
                    for c in all_chans:
                        t_low = (c.get("title") or "").lower()
                        u_low = (c.get("username") or "").lower()
                        if "ake" in t_low or "ake" in u_low:
                            target_ch = c
                            break

                if not target_ch and all_chans:
                    p_tokens = [w for w in re.findall(r"[a-zA-Z0-9_]+", p_l) if len(w) >= 3]
                    q_tokens = [w for w in re.findall(r"[a-zA-Z0-9_]+", q_clean) if len(w) >= 2]
                    for c in all_chans:
                        u_low = (c.get("username") or "").lstrip("@").lower()
                        t_low = (c.get("title") or "").lower()
                        if q_clean and (q_clean == u_low or q_clean in u_low or u_low in q_clean or q_clean in t_low):
                            target_ch = c
                            break
                        if any(tok in t_low or (u_low and tok in u_low) for tok in q_tokens + p_tokens):
                            target_ch = c
                            break

                ch_title = target_ch.get("title") if target_ch else (ch_arg or "Kanal")
                target_u = (target_ch.get("username") or "").lstrip("@").lower() if target_ch else q_clean
                target_cid = target_ch.get("chat_id") if target_ch else None
                clean_k = target_u or q_clean

                rows = []

                # 1-YO'L: Telethon klienti orqali Telegram serveridan JONLI xabarlarni yuklash (ENG ASOSIY MANBA!)
                try:
                    cl, own = await _get_client()
                    if cl:
                        try:
                            ent = None
                            if target_ch:
                                ent = await _resolve(cl, target_ch)
                            if ent is None and clean_k:
                                try:
                                    ent = await cl.get_entity(clean_k)
                                except Exception:
                                    ent = None
                            if ent is not None:
                                fetch_lim = 60 if (t_day or t_hour) else max(cnt * 3, 20)
                                t_msgs = await cl.get_messages(ent, limit=fetch_lim)
                                if t_msgs:
                                    cand_list = []
                                    for m in t_msgs:
                                        if m is None:
                                            continue
                                        dt_m = getattr(m, "date", None)
                                        if not dt_m:
                                            continue
                                        dt_uz = dt_m.astimezone(tashkent_tz)

                                        # Matn, rasm izohi yoki media turini aniqlash
                                        body_txt = (getattr(m, "message", None) or getattr(m, "text", None) or "").strip()
                                        if not body_txt:
                                            if getattr(m, "photo", None):
                                                body_txt = "[Rasm 📷]"
                                            elif getattr(m, "voice", None) or getattr(m, "audio", None):
                                                body_txt = "[Ovozli xabar 🎙]"
                                            elif getattr(m, "video", None):
                                                body_txt = "[Video 📹]"
                                            elif getattr(m, "document", None):
                                                fname = getattr(getattr(m, "file", None), "name", "")
                                                body_txt = f"[Hujjat / Fayl 📁 {fname}]".strip()
                                            else:
                                                body_txt = "[Media xabari]"
                                        elif getattr(m, "photo", None):
                                            body_txt = f"📷 {body_txt}"

                                        cand_list.append({
                                            "id": int(getattr(m, "id", 0) or 0),
                                            "dt": dt_uz,
                                            "dt_str": dt_uz.strftime("%Y-%m-%d %H:%M:%S"),
                                            "text": body_txt,
                                        })
                                        # Buferga va DB ga yozib boramiz
                                        try:
                                            _cf.record_incoming(target_u or ch_title, ch_title, body_txt, m.id, dt_uz)
                                        except Exception:
                                            pass

                                    # 1) Aniq sana va vaqt filtri
                                    matched = []
                                    for c in cand_list:
                                        c_dt = c["dt"]
                                        if t_day is not None and t_month is not None:
                                            if c_dt.day != t_day or c_dt.month != t_month:
                                                continue
                                        if t_hour is not None and t_min is not None:
                                            diff_min = abs((c_dt.hour * 60 + c_dt.minute) - (t_hour * 60 + t_min))
                                            if diff_min > 2:
                                                continue
                                        matched.append((c["id"], c["dt_str"], c["text"], "", ch_title))
                                        if len(matched) >= cnt:
                                            break

                                    # 2) Agar vaqt 2 daqiqada topilmasa, lekin shu kunda xabarlar bo'lsa — eng yaqinini olamiz
                                    if not matched and t_day is not None and t_month is not None:
                                        day_cand = [c for c in cand_list if c["dt"].day == t_day and c["dt"].month == t_month]
                                        if day_cand:
                                            if t_hour is not None:
                                                day_cand.sort(key=lambda x: abs((x["dt"].hour * 60 + x["dt"].minute) - (t_hour * 60 + (t_min or 0))))
                                            for c in day_cand[:cnt]:
                                                matched.append((c["id"], c["dt_str"], c["text"], "", ch_title))

                                    # 3) Agar sana/vaqt so'ralmagan bo'lsa — eng oxirgi cnt ta
                                    if not matched and t_day is None and t_hour is None:
                                        for c in cand_list[:cnt]:
                                            matched.append((c["id"], c["dt_str"], c["text"], "", ch_title))

                                    if matched:
                                        rows = matched
                        finally:
                            if own:
                                try:
                                    await cl.disconnect()
                                except Exception:
                                    pass
                except Exception as _tel_err:
                    logger.warning("[SHOW_MESSAGES] Telethon live fetch error: %s", _tel_err)

                # 2-YO'L: Xotiradagi channel_feed buferidan olish (agar Telethon ishlamasa)
                if not rows:
                    buf_posts = _cf.get_buffered_posts(target_u or ch_title or q_clean, limit=50)
                    if buf_posts:
                        for p in buf_posts:
                            dt_str = p.get("dt_str") or ""
                            if t_day and t_month and f"-{t_month:02d}-{t_day:02d}" not in dt_str:
                                continue
                            if t_hour and t_min and f"{t_hour:02d}:{t_min:02d}" not in dt_str:
                                continue
                            rows.append((
                                p.get("mid") or 0,
                                dt_str,
                                p.get("text") or "",
                                "",
                                p.get("title") or ch_title,
                            ))
                            if len(rows) >= cnt:
                                break

                # 3-YO'L: Baza jadvalidan (channel_messages) qidirish (oxirgi zaxira)
                if not rows:
                    await ensure_table(session)
                    date_filter = ""
                    q_params = {"k": f"%{clean_k}%", "lim": cnt}
                    if t_day and t_month:
                        date_filter += " AND msg_date LIKE :dfilter"
                        q_params["dfilter"] = f"%-{t_month:02d}-{t_day:02d}%"
                    if t_hour and t_min:
                        date_filter += " AND msg_date LIKE :tfilter"
                        q_params["tfilter"] = f"%{t_hour:02d}:{t_min:02d}%"

                    q = sa_text(
                        f"SELECT msg_id, msg_date, body, ocr, title FROM {TABLE} "
                        f"WHERE (LOWER(ch_key) LIKE :k OR LOWER(username) LIKE :k OR LOWER(title) LIKE :k){date_filter} "
                        "ORDER BY msg_id DESC LIMIT :lim"
                    )
                    db_rows = (await session.execute(q, q_params)).fetchall()
                    if not db_rows and date_filter:
                        q_fb = sa_text(
                            f"SELECT msg_id, msg_date, body, ocr, title FROM {TABLE} "
                            "WHERE LOWER(ch_key) LIKE :k OR LOWER(username) LIKE :k OR LOWER(title) LIKE :k "
                            "ORDER BY msg_id DESC LIMIT :lim"
                        )
                        db_rows = (await session.execute(q_fb, {"k": f"%{clean_k}%", "lim": cnt})).fetchall()
                    if db_rows:
                        rows = list(db_rows)

                if rows:
                    m_blocks = []
                    last_content = ""
                    last_dt = ""
                    for i, r in enumerate(rows, 1):
                        mid, dt, body, ocr = r[0], r[1], r[2], r[3]
                        dt_str = str(dt or "")[:16].replace("T", " ")
                        content = (body or "").strip() or (str(ocr or "").strip() if ocr else "") or "(Rasm / media xabari)"
                        m_blocks.append(f"{i}️⃣ <b>[Xabar #{mid}]</b> 🗓 <i>{dt_str}</i>:\n<code>{content[:800]}</code>")
                        if not last_content and content != "(Rasm / media xabari)":
                            last_content = content
                            last_dt = dt_str

                    if t_day and t_hour:
                        rep_hdr = f"📢 <b>{ch_title} kanalining {t_day}-dekabr {t_hour:02d}:{t_min:02d} dagi posti:</b>"
                    elif t_day:
                        rep_hdr = f"📢 <b>{ch_title} kanalining {t_day}-dekabrdagi posti:</b>"
                    elif len(rows) == 1:
                        rep_hdr = f"📢 <b>{ch_title} kanalining eng oxirgi posti:</b>"
                    else:
                        rep_hdr = f"📢 <b>{ch_title} kanalining oxirgi {len(rows)} ta xabari:</b>"

                    full_card = rep_hdr + "\n\n" + "\n\n".join(m_blocks)

                    # v194: Post + AI tahlili va izohi (boy va to'liq format)
                    try:
                        explain_txt = await explain_channel_post(ch_title, last_dt or str(rows[0][1]), last_content or str(rows[0][2]), prompt)
                        if explain_txt:
                            full_card += f"\n\n---\n💡 <b>47_AI Tahlili va Xulosasi:</b>\n{explain_txt}"
                    except Exception as _exp_err:
                        logger.debug("[SHOW_MESSAGES] explain error: %s", _exp_err)

                    report.append(full_card)
                else:
                    con_names = [display_name(c) for c in all_chans]
                    con_str = ", ".join(con_names) if con_names else "hech qanday kanal ulanmagan"
                    report.append(
                        f"⚠️ <b>{ch_title}</b> kanali bo'yicha ko'rsatilgan vaqtga oid xabarlar topilmadi.\n"
                        f"📡 <i>Ulangan kanallar ro'yxati:</i> <b>{con_str}</b>\n"
                        "💡 <i>Kanalni qayta tekshirish uchun: /kanallar yoki /akkaunt buyrug'idan foydalaning.</i>"
                    )

            elif act in ("GET_LOGS", "GET_SYSTEM_LOGS"):
                from app.database.models.system import SystemLog
                lim = _safe_int(params.get("limit")) or 10
                logs = list((await session.scalars(
                    select(SystemLog).order_by(SystemLog.id.desc()).limit(lim)
                )).all())
                if logs:
                    log_text = "\n".join(f"• [{l.created_at.strftime('%H:%M:%S')}] {l.level}: {l.component} — {l.message[:100]}" for l in logs)
                    report.append(f"Tizim loglari ({len(logs)} ta):\n<code>{log_text}</code>")
                else:
                    report.append("Tizim loglari toza, xatoliklar yo'q ✅")

            elif act in ("WIPE_TRADES", "TOZALASH"):
                from app.services import wipe_service
                st = await wipe_service.wipe_trades_and_history()
                try:
                    from app.services import channel_watcher
                    await channel_watcher.sync_watermarks_to_latest()
                except Exception:
                    pass
                report.append(f"Baza tozalandi ({st.get('signals', 0)} signal, {st.get('paper_positions', 0)} bitim o'chirildi, suv belgisi surildi) 🧹")

            elif act == "ADD_CHANNEL":
                from app.services.channel_store import add_channel
                uname = params.get("username") or params.get("channel") or ""
                if uname:
                    ok, msg, _ = await add_channel(session, username=uname)
                    report.append(f"Kanal qo'shish ({uname}): {msg}")

            elif act == "DEL_CHANNEL":
                from app.services.channel_store import remove_channel
                key = params.get("key") or params.get("username") or params.get("channel") or ""
                if key:
                    ok, msg = await remove_channel(session, key)
                    report.append(f"Kanal o'chirish: {msg}")

            elif act == "CLOSE_ALL":
                from app.database.models.paper import PaperPosition
                from datetime import datetime, timezone
                positions = list((await session.scalars(
                    select(PaperPosition).where(PaperPosition.status == "OPEN")
                )).all())
                now_dt = datetime.now(timezone.utc)
                count = len(positions)
                for p in positions:
                    p.status = "CLOSED"
                    p.closed_at = now_dt
                    p.close_reason = "AI_CLOSE"
                await session.commit()
                report.append(f"Barcha ochiq bitimlar yopildi: <b>{count} ta bitim</b>")

            elif act in ("GET_NEWS", "SHOW_NEWS"):
                from app.services.news_filter import format_news_schedule
                news_card = await format_news_schedule()
                report.append(news_card)

            elif act in ("EXPORT_TXT", "EXPORT_CHANNEL", "EXPORT_LOG"):
                if prompt and any(neg in prompt.lower() for neg in ("tashlama", "yuborma", "kerakmas", "chatda", "chatda yoz", "fayl emas")):
                    continue
                from app.services.channel_archive import export_txt
                from app.services.channel_store import list_channels
                from aiogram.types import BufferedInputFile
                ch_arg = params.get("channel") or params.get("username") or params.get("name") or ""
                ch_clean = ch_arg.lstrip("@").lower().strip()
                chans = await list_channels(session)
                target_key = None
                if ch_clean:
                    for c in chans:
                        u = (c.get("username") or "").lstrip("@").lower()
                        n = (c.get("title") or "").lower()
                        if ch_clean in u or ch_clean in n or u in ch_clean or n in ch_clean:
                            target_key = c.get("username") or c.get("raw") or c.get("title")
                            break
                fname, data = await export_txt(only=target_key)
                if data:
                    doc = BufferedInputFile(data, filename=fname or "kanal_xabarlari.txt")
                    try:
                        sent = False
                        if message is not None:
                            try:
                                await message.answer_document(doc, caption=f"📁 {ch_arg or 'Kanal'} xabarlari arxivi (.txt)")
                                sent = True
                            except Exception:
                                sent = False
                        if not sent:
                            from app.notifications.telegram import get_bot
                            bot = get_bot()
                            if bot:
                                await bot.send_document(uid, doc, caption=f"📁 {ch_arg or 'Kanal'} xabarlari arxivi (.txt)")
                                sent = True
                        if sent:
                            report.append(f"Kanal xabarlari (.txt) yuborildi: <b>{fname}</b>")
                        else:
                            report.append("Fayl yuborilmadi: bot ulanmagan")
                    except Exception as _doc_err:
                        report.append(f"Fayl yuborishda xato: {_doc_err}")
                else:
                    report.append(f"Kanal bo'yicha xabarlar topilmadi: {ch_arg}")

        except Exception as exc:
            if "could not convert" in str(exc) or "invalid literal" in str(exc):
                logger.debug("[AI ACTION] placeholder parse skip: %s", exc)
            else:
                report.append(f"Xatolik ({act}): {exc}")

    clean_text = re.sub(r"\[ACTION:[^\]]+\]", "", text).strip()
    clean_text = re.sub(r"^\s*(🤖\s*)?(<[bi]>)?47_AI\s*o[\x27\x60\u2018\u2019]?ylayapti[\.\s]*(</[bi]>)?\s*", "", clean_text, flags=re.IGNORECASE).strip()
    clean_text = re.sub(r"^\s*(🤖\s*)?(<[bi]>)?AI\s*tahlil\s*qilmoqda[\.\s]*(</[bi]>)?\s*", "", clean_text, flags=re.IGNORECASE).strip()
    if any("Telegram Akkaunt" in r for r in report):
        bad_phrases = (
            "huquqiga ega emasman",
            "kirish huquqiga",
            "kvant tizimlari",
            "maxfiylik va xavfsizlik",
            "profil qidira olmayman",
            "cheklovlari va bizning",
            "faqat id'lar bilan ishlaydi",
            "shaxsiy ma'lumotlarni esa oshkor qila olmaydi",
        )
        if any(bad in clean_text.lower() for bad in bad_phrases):
            clean_text = "Telegram ID bo'yicha qidiruv natijalari muvaffaqiyatli olindi! Akkaunt ma'lumotlari va profilga to'g'ridan-to'g'ri havola quyida taqdim etilmoqda: 🔍"

    if any("kanalining" in r for r in report):
        # v193: Kanal xabarlari muvaffaqiyatli olinganda AI ning soxta to'qigan matnlarini butunlay o'chiramiz
        p_l = (prompt or "").lower()
        if (
            any(k in p_l for k in ("oxirgi posti", "oxirgi xabari", "oxirgi signal", "oxirgi post", "oxirgi xabar", "posti", "xabari", "signalini", "postini ko'rsat", "xabarini ko'rsat"))
            or any(bad in clean_text.lower() for bad in ("xabar matni", "gold sell", "gold buy", "signal #", "yig'lo", "bismillah", "sl 3", "sl 2"))
        ):
            clean_text = ""
        elif any(b in clean_text.lower() for b in ("signal xabarlari topilmadi", "signal yozuvi yo'q", "ko'rsatish imkoni yo'q", "ko'rsatish imkoniyati yo'q", "xabar yozuvi yo'q")):
            clean_text = "So'ralgan kanal xabarlari muvaffaqiyatli olindi va quyida chatda to'liq taqdim etilmoqda:"
    return clean_text, report


def _balance_html_tags(html: str) -> str:
    """Telegram HTML dagi juft teglarni to'g'ri yopish (parse xatolarini oldini oladi)."""
    import re
    tags = ["b", "strong", "i", "em", "u", "s", "strike", "del", "code", "pre", "blockquote", "tg-spoiler", "a"]
    stack = []
    tokens = re.split(r"(</?[a-zA-Z0-9_-]+(?:\s+[^>]*)?>)", html)
    for token in tokens:
        m_open = re.match(r"^<([a-zA-Z0-9_-]+)(?:\s+[^>]*)?>$", token)
        m_close = re.match(r"^</([a-zA-Z0-9_-]+)>$", token)
        if m_open:
            tag_name = m_open.group(1).lower()
            if tag_name in tags and not token.endswith("/>"):
                stack.append(tag_name)
        elif m_close:
            tag_name = m_close.group(1).lower()
            if stack and stack[-1] == tag_name:
                stack.pop()
            elif tag_name in stack:
                while stack and stack[-1] != tag_name:
                    stack.pop()
                if stack:
                    stack.pop()

    if stack:
        for tag_name in reversed(stack):
            html += f"</{tag_name}>"
    return html


def _format_ai_response(text: str, prompt: str = "") -> str:
    """v186: Markdown va mavjud HTML teglarni Telegram HTML ga toza va xatosiz o'girish.

    Tuzatilgan:
    1) AI o'zi yozgan <b>, <i>, <code> teglarini &lt;b&gt; ga aylantirib yubormaslik (himoyalash);
    2) Matndagi 'x < y' yoki 'A & B' kabi xom belgilarni xavfsiz qilish;
    3) Markdown (###, **bold**, *italic*, `code`, bullets) ni to'liq HTML ga o'girish;
    4) Ochiq qolgan teglarni avto-balanslash;
    5) v196: Takroriy salomlashishlarni tozalash (agar user salom deb yozmagan bo'lsa).
    """
    import re

    t = (text or "").strip()
    t = re.sub(r"^\s*(🤖\s*)?(<[bi]>)?47_AI\s*o[\x27\x60\u2018\u2019]?ylayapti[\.\s]*(</[bi]>)?\s*", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"^\s*(🤖\s*)?(<[bi]>)?AI\s*tahlil\s*qilmoqda[\.\s]*(</[bi]>)?\s*", "", t, flags=re.IGNORECASE).strip()
    if not t:
        return ""

    # v196: Doimiy suhbatda har bir xabarda qayta-qayta salomlashishni tozalash
    user_greeted = bool(re.search(r"\b(salom|assalom|privet|hello|hi|hey|qaleysiz|qandaysiz)\b", (prompt or "").lower()))
    if not user_greeted:
        t = re.sub(
            r"(?:^|\n\n?)\s*(?:assalomu\s+al[ae]y?kum[!,\.]*|salom[,\s]+do[\x27\x60\u2018\u2019]?stim[!,\.]*|salom[!,\.]*|privet[!,\.]*)\s*",
            "\n\n",
            t,
            flags=re.IGNORECASE
        ).strip()

    # 1. Kod bloklarini xavfsiz saqlash: ```...``` -> <pre>...</pre>
    code_blocks = []
    def _save_code_block(m):
        code = m.group(1)
        code = code.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        idx = len(code_blocks)
        code_blocks.append(f"<pre>{code.strip()}</pre>")
        return f"@@CODEBLOCK_{idx}@@"

    t = re.sub(r"```(?:[a-zA-Z0-9_-]+)?\n?(.*?)```", _save_code_block, t, flags=re.DOTALL)

    # 2. Mavjud qonuniy Telegram HTML teglarini vaqtincha himoyalash
    tag_pattern = re.compile(
        r"</?(?:b|strong|i|em|u|s|strike|del|code|pre|blockquote|tg-spoiler|a(?:\s+href=\"[^\"]*\")?)\s*>",
        re.IGNORECASE
    )
    saved_tags = []
    def _save_tag(m):
        idx = len(saved_tags)
        saved_tags.append(m.group(0))
        return f"@@HTMLTAG_{idx}@@"

    t = tag_pattern.sub(_save_tag, t)

    # 3. Noqonuniy & < > larni xavfsiz qilish (himoyalangan belgilar saqlanadi)
    parts = re.split(r"(@@(?:HTMLTAG|CODEBLOCK)_\d+@@)", t)
    for i in range(len(parts)):
        if not re.match(r"^@@(?:HTMLTAG|CODEBLOCK)_\d+@@$", parts[i]):
            p = parts[i]
            p = p.replace("&", "&amp;")
            p = re.sub(r"&amp;(amp|lt|gt|quot);", r"&\1;", p)
            p = p.replace("<", "&lt;").replace(">", "&gt;")
            parts[i] = p
    t = "".join(parts)

    lines = []
    for raw_line in t.splitlines():
        line = raw_line.rstrip()

        # Markdown sarlavhalari: ### Sarlavha -> <b>Sarlavha</b>
        m_head = re.match(r"^\s*#{1,6}\s*(.+)$", line)
        if m_head:
            title = m_head.group(1).strip()
            title = title.replace("**", "").replace("__", "")
            lines.append(f"<b>{title}</b>")
            continue

        # Markdown ro'yxat bandlari: * / - / + -> •
        m_bullet = re.match(r"^(\s*)[\*\+\-]\s+(.+)$", line)
        if m_bullet:
            indent = m_bullet.group(1)
            content = m_bullet.group(2)
            line = f"{indent}• {content}"

        # Markdown bold: **so'z** yoki __so'z__ -> <b>so'z</b>
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        line = re.sub(r"__(.+?)__", r"<b>\1</b>", line)

        # Markdown italic: *so'z* -> <i>so'z</i>
        line = re.sub(r"(?<!\w)\*([^*\n]+?)\*(?!\w)", r"<i>\1</i>", line)

        # Inline code: `kod` -> <code>kod</code>
        line = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", line)

        # Qolgan ortiqcha yulduzchalarni tozalash
        line = line.replace("***", "").replace("**", "")

        lines.append(line)

    result = "\n".join(lines)

    # Saqlangan teglarni qaytarish
    for idx, tag in enumerate(saved_tags):
        result = result.replace(f"@@HTMLTAG_{idx}@@", tag)
    for idx, block in enumerate(code_blocks):
        result = result.replace(f"@@CODEBLOCK_{idx}@@", block)

    return _balance_html_tags(result)


def _clean_plain_fallback(text: str, prompt: str = "") -> str:
    """v186: Barcha HTML teglari va Markdown tozalangan toza oddiy matn (fallback)."""
    import re
    t = (text or "").strip()
    # Barcha HTML teglarini tozalash (<b>, </b>, <code> va h.k.)
    t = re.sub(r"</?[a-zA-Z][^>]*>", "", t)

    # v196: Takroriy salomlashishlarni tozalash (agar user salom deb yozmagan bo'lsa)
    user_greeted = bool(re.search(r"\b(salom|assalom|privet|hello|hi|hey|qaleysiz|qandaysiz)\b", (prompt or "").lower()))
    if not user_greeted:
        t = re.sub(
            r"(?:^|\n\n?)\s*(?:assalomu\s+al[ae]y?kum[!,\.]*|salom[,\s]+do[\x27\x60\u2018\u2019]?stim[!,\.]*|salom[!,\.]*|privet[!,\.]*)\s*",
            "\n\n",
            t,
            flags=re.IGNORECASE
        ).strip()

    lines = []
    for raw_line in t.splitlines():
        line = re.sub(r"^\s*#{1,6}\s*", "", raw_line)
        line = re.sub(r"^\s*[\*\+\-]\s+", "• ", line)
        line = line.replace("**", "").replace("__", "").replace("***", "")
        line = re.sub(r"[\*_`]", "", line)
        lines.append(line)
    return "\n".join(lines).strip()


async def _ai_suhbat(message: Message, text: str) -> None:
    import asyncio
    from app.core.access import is_admin
    from app.database.session import async_session_factory
    from app.services.channel_store import load_json_log, save_json_log
    uid = int(getattr(message.from_user, "id", 0) or 0)
    if not is_admin(uid):
        await message.answer("Bu buyruq faqat admin uchun.")
        return
    from app.bot.keyboards import ai_chat_reply
    try:
        await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    except Exception:
        pass
    from app.services import ai_chain as _ac

    # Doimiy xotiradan yuklash
    hist = _AI_MEM.get(uid)
    if hist is None:
        try:
            async with async_session_factory() as session:
                h_data = await load_json_log(session, f"ai_chat:{uid}")
                hist = h_data.get("history") or []
        except Exception:
            hist = []
        _AI_MEM[uid] = hist

    p_low = (text or "").lower().strip()
    has_analysis = any(k in p_low for k in ("tahlil", "fikr", "strategiya", "nima deysan", "qanday o'ylaysan", "recap", "oylik", "win rate", "winrate", "statistika"))
    is_direct_post_req = (not has_analysis) and (
        any(k in p_low for k in (
            "oxirgi posti", "oxirgi xabari", "oxirgi signal", "oxirgi post", "oxirgi xabar",
            "postini ko'rsat", "xabarini ko'rsat", "signalini ko'rsat", "xabarlarini ko'rsat",
            "postlarini ko'rsat", "chatda ko'rsat", "shundayligicha ko'rsat",
            "dagi posti", "dagi post", "dagi xabari", "dagi signal", "dagi xabar"
        )) or (
            any(k in p_low for k in ("java", "jfx", "old money", "oldmoney", "uzex", "ake", "kanal"))
            and any(k in p_low for k in ("posti", "xabari", "signalini", "post", "xabar"))
        )
    )

    if is_direct_post_req:
        try:
            async with async_session_factory() as session:
                _, actions_report = await _execute_ai_actions(session, uid, "", prompt=text, message=message)
                if actions_report:
                    rep_html = "\n\n".join(actions_report)
                    hist.append({"role": "user", "text": text})
                    hist.append({"role": "model", "text": rep_html})
                    while len(hist) > 20:
                        hist.pop(0)
                    try:
                        await save_json_log(session, f"ai_chat:{uid}", {"history": hist})
                    except Exception:
                        pass
                    try:
                        await message.answer(rep_html, parse_mode="HTML", reply_markup=ai_chat_reply())
                    except Exception:
                        await message.answer(_clean_plain_fallback(rep_html), reply_markup=ai_chat_reply())
                    return
        except Exception as _dir_err:
            logger.warning("[AI CHAT] direct post fetch error: %s", _dir_err)

    try:
        async with async_session_factory() as session:
            ctx = await _ai_context(session, uid, prompt=text)
            ans = await asyncio.wait_for(_ac.chat(hist, text, ctx), timeout=45.0)
            if not ans:
                from app.services import local_ai as _lai
                from app.services import gemini_ai as _gai
                from app.services import ai_chain as _ac_chain
                diag_parts = []
                if _gai._LAST_ERR.get("gemini"):
                    diag_parts.append(f"Gemini: {_gai._LAST_ERR.get('gemini')}")
                if _ac_chain._LAST_ERR.get("groq"):
                    diag_parts.append(f"Groq: {_ac_chain._LAST_ERR.get('groq')}")
                ans = await _lai.fallback_chat_reply(text, ctx)
                if diag_parts and is_admin(uid):
                    ans += f"\n\n🔍 <b>Diagnostika:</b> <code>{' | '.join(diag_parts)[:250]}</code>"
                try:
                    await message.answer(ans[:4000], parse_mode="HTML", reply_markup=ai_chat_reply())
                except Exception:
                    await message.answer(ans[:4000], reply_markup=ai_chat_reply())
            else:
                # v150/v168: Bot boshqaruv amallarini bajarish (AI o'zi buyurgan harakatlar)
                ans_clean, actions_report = await _execute_ai_actions(session, uid, ans, prompt=text, message=message)

                hist.append({"role": "user", "text": text})
                hist.append({"role": "model", "text": ans_clean or (actions_report[0] if actions_report else "")})
                while len(hist) > 20:
                    hist.pop(0)

                # Doimiy xotiraga saqlash
                try:
                    await save_json_log(session, f"ai_chat:{uid}", {"history": hist})
                except Exception as exc:
                    logger.debug("[AI MEMORY] save err: %s", exc)

                # v193: Agar javob to'g'ridan-to'g'ri kanal posti, akkaunt ma'lumoti yoki yangiliklar bo'lsa
                has_content_deliverable = any(
                    r.startswith("📢") or r.startswith("🔍 <b>Telegram Akkaunt") or r.startswith("📰 <b>AQSHNING")
                    for r in actions_report
                )
                if has_content_deliverable:
                    ans_html = "\n\n".join(actions_report)
                    if ans_clean:
                        ans_html = _format_ai_response(ans_clean, prompt=text) + "\n\n" + ans_html
                else:
                    ans_html = _format_ai_response(ans_clean[:4000], prompt=text)
                    if actions_report:
                        ans_html += "\n\n⚙️ <b>Bajarilgan tizim amallari:</b>\n• " + "\n• ".join(actions_report)

                try:
                    await message.answer(ans_html, parse_mode="HTML", reply_markup=ai_chat_reply())
                except Exception:
                    clean = _clean_plain_fallback(ans_html, prompt=text)
                    try:
                        await message.answer(clean, reply_markup=ai_chat_reply())
                    except Exception:
                        await message.answer(clean[:4000], reply_markup=ai_chat_reply())
    except Exception as exc:
        err_name = type(exc).__name__
        err_msg = str(exc) or err_name
        fallback = ""
        try:
            async with async_session_factory() as session:
                fallback = await _ai_context(session, uid, prompt=text)
        except Exception:
            pass
        from app.services import local_ai as _lai
        from app.services import gemini_ai as _gai
        last_err = _gai._LAST_ERR.get("gemini") or err_msg
        rep = await _lai.fallback_chat_reply(text, fallback)
        if last_err and is_admin(uid):
            rep += f"\n\n🔍 <b>Diagnostika:</b> <code>{last_err[:200]}</code>"
        try:
            await message.answer(rep[:4000], parse_mode="HTML", reply_markup=ai_chat_reply())
        except Exception:
            await message.answer(rep[:4000], reply_markup=ai_chat_reply())


@router.message(Command("narx"))
@router.message(F.text == "💲 Narx")
async def cmd_narx(message: Message) -> None:
    """v116: /narx va 💲 Narx tugmasi — bot hozir KO'RAYOTgan oltin narxi."""
    from app.services import price_now
    from app.core.config import get_settings
    sym = "XAUUSDT"
    try:
        syms = list(getattr(get_settings(), "symbol_list", []) or [])
        for s in syms:
            if str(s).upper().startswith("XAU"):
                sym = str(s)
                break
    except Exception:
        pass
    try:
        txt = await price_now.build_price_card(sym)
    except Exception as exc:
        txt = f"⚠️ Narx olinmadi: {type(exc).__name__}"
    await message.answer(txt, parse_mode="HTML")


@router.message(F.text == "🤖 AI suhbat")
@router.message(Command("ai"))
async def btn_ai(message: Message, state: FSMContext) -> None:
    """v203: AI suhbatga kirish yoki to'xtatilgan suhbatni qolgan joyidan davom ettirish."""
    from app.core.access import is_admin
    uid = int(getattr(message.from_user, "id", 0) or 0)
    if not is_admin(uid):
        await message.answer("Bu buyruq faqat admin uchun.")
        return

    await state.set_state(AIChatState.chatting)

    raw = (message.text or "").strip()
    if raw.lower().startswith("/ai") and len(raw) > 3:
        query = raw[3:].strip()
        if query:
            await _ai_suhbat(message, query)
            return

    # Xotirani tekshirish
    hist = _AI_MEM.get(uid)
    if hist is None:
        try:
            from app.database.session import async_session_factory
            from app.services.channel_store import load_json_log
            async with async_session_factory() as session:
                h_data = await load_json_log(session, f"ai_chat:{uid}")
                hist = h_data.get("history") or []
        except Exception:
            hist = []
        _AI_MEM[uid] = hist

    from app.bot.keyboards import ai_chat_reply
    if hist:
        # Avvalgi suhbat bor — sun'iy "Salom" yuborilmaydi, qolgan joyidan davom etadi
        await message.answer(
            "▶️ <b>AI suhbati davom ettirilmoqda.</b>\n\n"
            "Suhbat xotirasi to'liq saqlangan — bemalol qolgan joyidan savolingizni yoki xabaringizni yozishingiz mumkin! 💬🚀",
            reply_markup=ai_chat_reply(),
            parse_mode="HTML",
        )
    else:
        # Yangi toza suhbat — AI o'zi tabiiy salomlashib kutib oladi
        await _ai_suhbat(message, "Salom")


@router.message(AIChatState.chatting, F.text.in_((
    "⏸ Suhbatni to'xtatib turish", "⏸ To'xtatib turish", "/pause", "pauza", "to'xtatish",
    "❌ Suhbatni tugatish", "/exit", "🔙 Asosiy menyu", "Asosiy menyu", "chiqish", "menyu",
    "🔙 Orqaga", "Orqaga"
)))
@router.message(F.text.in_((
    "⏸ Suhbatni to'xtatib turish", "⏸ To'xtatib turish", "/pause", "pauza", "to'xtatish",
    "❌ Suhbatni tugatish", "/exit", "🔙 Asosiy menyu", "Asosiy menyu", "chiqish", "menyu",
    "🔙 Orqaga", "Orqaga"
)))
async def ai_chat_pause(message: Message, state: FSMContext) -> None:
    """v151: AI suhbatni vaqtincha to'xtatish (xotirani to'liq saqlab qolgan holda) va asosiy menyuga qaytish."""
    await state.clear()
    uid = int(getattr(message.from_user, "id", 0) or 0)
    hist = _AI_MEM.get(uid) or []
    if hist:
        try:
            from app.database.session import async_session_factory
            from app.services.channel_store import save_json_log
            async with async_session_factory() as session:
                await save_json_log(session, f"ai_chat:{uid}", {"history": hist[-20:]})
        except Exception as exc:
            logger.debug("[AI PAUSE] save err: %s", exc)
    from app.bot.keyboards import main_menu_reply
    await message.answer(
        "⏸ <b>AI suhbati vaqtincha to'xtatildi.</b>\n\n"
        "Asosiy menyuga qaytdingiz. Suhbat xotirasi to'liq saqlandi — "
        "istalgan vaqt <b>🤖 AI suhbat</b> orqali qolgan joyidan davom ettirishingiz mumkin! 🚀",
        reply_markup=main_menu_reply(uid),
        parse_mode="HTML",
    )


@router.message(AIChatState.chatting, F.text.in_((
    "❌ Suhbatni tozalash", "Suhbatni tozalash", "🧹 Suhbatni tozalash", "❌ Suhbatni tozalash va chiqish",
    "🔄 Yangi suhbat", "/clear", "tozalash"
)))
@router.message(F.text.in_((
    "❌ Suhbatni tozalash", "Suhbatni tozalash", "🧹 Suhbatni tozalash", "❌ Suhbatni tozalash va chiqish",
    "🔄 Yangi suhbat", "/clear", "tozalash"
)))
async def ai_chat_clear(message: Message, state: FSMContext) -> None:
    """v151: AI suhbat xotirasini tozalash va asosiy menyuga qaytish."""
    await state.clear()
    uid = int(getattr(message.from_user, "id", 0) or 0)
    _AI_MEM[uid] = []
    try:
        from app.database.session import async_session_factory
        from app.services.channel_store import save_json_log
        async with async_session_factory() as session:
            await save_json_log(session, f"ai_chat:{uid}", {"history": []})
    except Exception as exc:
        logger.debug("[AI CLEAR] save err: %s", exc)
    from app.bot.keyboards import main_menu_reply
    await message.answer(
        "🧹 <b>Suhbat xotirasi to'liq tozalandi!</b>\n\n"
        "Asosiy menyuga qaytdingiz. Keyingi safar yangi toza varaqdan savol berishingiz yoki suhbatlashishingiz mumkin. 🤖✨",
        reply_markup=main_menu_reply(uid),
        parse_mode="HTML",
    )


@router.message(AIChatState.chatting, F.text)
async def ai_chat_ongoing(message: Message, state: FSMContext) -> None:
    """v150: AI suhbat rejimida xabarlarga javob berish va menyuga chiqishda xotirani saqlash."""
    text = (message.text or "").strip()
    if not text:
        return
    from app.bot.keyboards import is_menu_text, main_menu_reply
    if is_menu_text(text):
        await state.clear()
        uid = int(getattr(message.from_user, "id", 0) or 0)
        hist = _AI_MEM.get(uid) or []
        if hist:
            try:
                from app.database.session import async_session_factory
                from app.services.channel_store import save_json_log
                async with async_session_factory() as session:
                    await save_json_log(session, f"ai_chat:{uid}", {"history": hist[-20:]})
            except Exception:
                pass
        await message.answer(f"Menyuga o'tildi: {text}", reply_markup=main_menu_reply(uid))
        return
    await _ai_suhbat(message, text)


@router.message(Command("aitest"))
async def cmd_aitest(message: Message) -> None:
    """v104: /aitest — AI zanjirining JONLI tekshiruvi (Gemini/lokal).

    Deploy haqiqatan yangilanganmi shu buyruqdan ham ko'rinadi: hisobot
    boshida versiya (SINO-LAI-144+) chiqadi.
    """
    from app.core.access import is_admin
    uid = int(getattr(message.from_user, "id", 0) or 0)
    if not is_admin(uid):
        await message.answer("Bu buyruq faqat admin uchun.")
        return
    wait = await message.answer("🧪 AI zanjiri tekshirilyapti (5-15 soniya)...")
    try:
        from app.services import ai_chain as _ac
        rep = await _ac.aitest()
    except Exception as exc:  # noqa: BLE001
        rep = f"❌ AI test xatosi: {exc}"
    try:
        await wait.edit_text(rep[:4000])
    except Exception:  # noqa: BLE001
        await message.answer(rep[:4000])
