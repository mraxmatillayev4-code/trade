"""Statistika menyusi."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards as kb
from app.core.symbols import full_label
from app.database.session import async_session_factory
from app.services.statistics import overall_statistics

router = Router(name="stats")


async def build_stats_text(user_id: int | None = None) -> str:
    async with async_session_factory() as session:
        s = await overall_statistics(session)

        # Kanallar bo'yicha yutuq/zarar hisobi
        ch_stats: dict[str, dict[str, int]] = {}
        try:
            from app.database.models.signal import Signal
            from sqlalchemy import select
            sigs = (await session.execute(select(Signal))).scalars().all()
            for sig in sigs:
                ch = str(getattr(sig, "source_channel", "") or "Boshqa").strip()
                if not ch:
                    ch = "Boshqa"
                ch = ch[:25]
                st = ch_stats.setdefault(ch, {"wins": 0, "losses": 0, "total": 0})
                st["total"] += 1
                res = str(getattr(sig, "result", "") or "").upper()
                s_stat = str(getattr(sig, "status", "") or "").upper()
                if res == "WIN" or s_stat.startswith("TP"):
                    st["wins"] += 1
                elif res == "LOSS" or s_stat == "SL_HIT":
                    st["losses"] += 1
        except Exception:
            pass

        # v139: Exness real hisob ma'lumotlari
        acc_info = ""
        try:
            import asyncio
            from app.services import broker as _brk
            bcfg = await _brk.load_cfg(session)
            if bcfg and _brk.is_ready(bcfg):
                bal = float(bcfg.get("balance") or 0.0)
                eq = float(bcfg.get("equity") or bal)
                srv = str(bcfg.get("server") or "Exness-MT5")
                login = str(bcfg.get("login") or "")

                if _brk.is_exness(bcfg):
                    try:
                        from app.services.broker_exness import ExnessDirectBridge
                        br = ExnessDirectBridge(int(bcfg["login"]), _brk.get_password(bcfg), srv)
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

                acc_info = (
                    f"⚡️ <b>EXNESS HISOB HOLATI:</b>\n"
                    f"• Login: <code>{login}</code> ({srv})\n"
                    f"• Joriy balans: <b>${bal:,.2f}</b>\n"
                    f"• Equity (moliya): <b>${eq:,.2f}</b>\n"
                )
        except Exception:
            pass

    # Hisob-kitoblar
    total_sig = s['total_signals']
    wins = s['wins']
    losses = s['losses']
    be = s['breakeven']
    decided = wins + losses + be
    unfilled = max(0, total_sig - decided)
    wr = (wins / (wins + losses) * 100.0) if (wins + losses) > 0 else 0.0

    lines = [
        "📈 <b>UMUMIY SAVDO STATISTIKASI</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━",
        "",
        "📊 <b>SIGNALLAR NATIJASI:</b>",
        f"• Jami signallar: <b>{total_sig} ta</b>",
        f"• ✅ Foyda bilan yopilgan: <b>{wins} ta</b>",
        f"• 🛑 Stop bilan yopilgan: <b>{losses} ta</b>",
    ]
    if be > 0:
        lines.append(f"• ➖ Zararsiz yopilgan: <b>{be} ta</b>")
    if unfilled > 0:
        lines.append(f"• 🚫 Kirilmagan / Bekor: <b>{unfilled} ta</b>")

    lines += [
        f"• 🎯 G'alaba ko'rsatkichi (Win Rate): <b>{wr:.1f}%</b>",
        f"• 📦 Jami R foyda: <b>{s['total_r']:+.2f}R</b>",
        f"• 💪 Profit Factor: <b>{s['profit_factor']:.2f}</b>",
        "",
    ]

    if acc_info:
        lines.append(acc_info)

    # Kanallar kesimida
    if ch_stats:
        ch_lines = ["📡 <b>KANALLAR SAMARADORLIGI:</b>"]
        for ch_name, c_data in sorted(ch_stats.items(), key=lambda x: x[1]["wins"], reverse=True)[:4]:
            c_decided = c_data["wins"] + c_data["losses"]
            c_wr = (c_data["wins"] / c_decided * 100.0) if c_decided > 0 else 0.0
            ch_lines.append(
                f"• <b>{ch_name}</b>: {c_data['wins']} yutuq / {c_data['losses']} stop ({c_wr:.0f}% WR)"
            )
        lines.extend(ch_lines)
        lines.append("")

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
    lines.append("<i>Natijalar signallar ijrosi va tracking asosida hisoblandi.</i>")
    return "\n".join(lines)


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
