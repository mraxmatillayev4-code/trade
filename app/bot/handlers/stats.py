"""Statistika menyusi."""
from __future__ import annotations

import asyncio

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards as kb
from app.core.symbols import full_label
from app.database.session import async_session_factory
from app.bot.formatting import format_stats
from app.services.statistics import overall_statistics

router = Router(name="stats")


async def build_stats_text(user_id: int | None = None) -> str:
    # v31: statistika faqat MT5 (Exness) kvitansiyalaridan — virtual hisob ishtirok etmaydi.
    from app.services.mt5_stats import load_summary
    s = await asyncio.to_thread(load_summary)

    async with async_session_factory() as session:
        # Exness real hisob ma'lumotlari
        account = None
        try:
            from app.services import broker as _brk
            bcfg = await _brk.load_cfg(session)
            if bcfg and _brk.is_ready(bcfg):
                bal = float(bcfg.get("balance") or 0.0)
                eq = float(bcfg.get("equity") or bal)
                srv = str(bcfg.get("server") or "Exness-MT5")
                login = str(bcfg.get("login") or "")

                if _brk.is_exness(bcfg):
                    try:
                        from app.services.broker_exness_exec import _fresh_bridge
                        br = _fresh_bridge(bcfg)
                        info = await asyncio.wait_for(br.account_info(), timeout=2.5)
                        if info and info.get("balance") is not None:
                            bal = float(info["balance"])
                            eq = float(info.get("equity") or bal)
                            await _brk.report(
                                session, bcfg.get("token") or "",
                                balance=bal, equity=eq,
                                free_margin=float(info.get("free_margin") or bal),
                                leverage=info.get("leverage"),
                            )
                    except Exception:
                        pass
                account = {"login": login, "server": srv, "balance": bal, "equity": eq}
        except Exception:
            pass

    total_sig = s["total"]
    wins = s["wins"]
    losses = s["losses"]
    be = s["breakeven"]
    unfilled = max(0, total_sig - (wins + losses + be))
    wr = (wins / (wins + losses) * 100.0) if (wins + losses) > 0 else 0.0
    return format_stats({
        "total": total_sig, "wins": wins, "losses": losses, "breakeven": be,
        "unfilled": unfilled, "win_rate": wr, "total_usd": s["total_usd"],
        "profit_factor": s["profit_factor"], "account": account, "channels": [],
    })


@router.callback_query(F.data == "menu:stats")
async def show_stats(callback: CallbackQuery) -> None:
    text = await build_stats_text(callback.from_user.id if callback.from_user else None)
    await callback.message.edit_text(
        text, parse_mode="HTML"
    )
    await callback.answer()


@router.message(F.text == "📈 Statistika")
async def show_stats_message(message: Message) -> None:
    text = await build_stats_text(message.from_user.id if message.from_user else None)
    await message.answer(text, parse_mode="HTML")
