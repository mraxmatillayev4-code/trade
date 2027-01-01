from aiogram import Router

from app.bot.handlers import (
    admin_panel,  # v121: adminlar boshqaruvi
    backtest,
    broker,
    calc,  # v108: kalkulyator
    channels,
    common,
    dbadmin,
    market,
    pairs,  # v20: juftliklar boshqaruvi
    paper,
    persist,
    reports,
    settings,
    signals,
    sniper,
    stats,
    strategies,
)


def get_main_router() -> Router:
    router = Router()
    router.include_router(common.router)
    router.include_router(persist.router)  # v128: ZAXIRA VA BAZA TIKLASH BIRINCHI O'RINDA
    router.include_router(settings.router)  # v136: SOZLAMALAR KANAL FILTRIDAN OLDIN BO'LISHI SHART!
    router.include_router(admin_panel.router)  # v121
    router.include_router(pairs.router)  # v20: juftliklar (AI suhbat yonida)
    router.include_router(calc.router)  # v108: kalkulyator
    router.include_router(channels.router)
    router.include_router(broker.router)
    router.include_router(dbadmin.router)
    router.include_router(signals.router)
    router.include_router(sniper.router)
    router.include_router(market.router)
    router.include_router(strategies.router)
    router.include_router(stats.router)
    router.include_router(backtest.router)
    router.include_router(paper.router)
    router.include_router(reports.router)
    return router
